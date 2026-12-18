"""L3 编排层：把渠道、决策、门控、话术、人工确认串成一条闭环。

职责：
- 消息聚合防抖（客户连发多条合并为一次判断）
- 客户身份匹配（渠道键 → narad 客户，首次匹配需人工确认）
- 双边对话上下文、非文本消息策略
- 调用 M3+M4+M5+M6+M7，三态门控后一律产出「待人工确认」话术
- 不自动采集、不自动发送：消息由人工导入或悬浮窗手动采集，话术由人工复制粘贴
- 24h 触达上限、发送时段（仅用于跟进任务建议时间）
- 熔断、审计、报价台账、narad 回写
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any, Iterable

from .agent import AgentBrain
from .channels.base import ChannelAdapter
from .backup import backup_databases
from .config import Config
from .contextpack import build_context_pack, pack_for_judge, pack_for_script
from .customer_analysis import CustomerAnalyzer
from .decision import DecisionError, Decider, quote_status
from .guard import Guard, extract_money, is_formal_quote
from .knowledge import KnowledgeBase
from .llm import create_provider
from .models import (
    GUARD_LOW_RISK,
    GUARD_PASS,
    ActionPlan,
    DecisionResult,
    GuardResult,
    HandlingResult,
    IncomingMessage,
)
from .narad_adapter import NaradAdapter
from .roleplay import RoleplayCoach
from .scripts import ScriptEngine
from .signals import assess
from .store import Store

NON_TEXT_LABELS = {
    "voice": "语音",
    "image": "图片",
    "file": "文件",
    "link": "链接",
}


class Orchestrator:
    def __init__(
        self,
        config: Config,
        store: Store | None = None,
        narad: NaradAdapter | None = None,
        provider: Any = None,
        channels: dict[str, ChannelAdapter] | None = None,
        notifier: Any = None,
    ):
        self.config = config
        self.config.ensure_dirs()
        self.store = store or Store(config.state_db)
        self.narad = narad or NaradAdapter(config.narad_path)
        self.provider = provider or create_provider(config.models)
        self.decider = Decider(config, self.provider)
        self.guard = Guard(config)
        self.scripts = ScriptEngine(config, self.provider)
        self.knowledge = KnowledgeBase(self.store)
        self.roleplay = RoleplayCoach(config, self.provider)
        self.agent = AgentBrain(self.store, config, self.provider)
        self.analyzer = CustomerAnalyzer(self.store, config, self.provider, self.agent)
        self.channels: dict[str, ChannelAdapter] = channels or {}
        self.notifier = notifier
        self._breaker: dict[int, int] = {}

    def reload_provider(self) -> None:
        """配置变更后重建 LLM 连接，并挂到所有依赖它的组件上。"""
        self.provider = create_provider(self.config.models)
        self.decider.provider = self.provider
        self.scripts.provider = self.provider
        self.roleplay.provider = self.provider
        self.agent.llm = self.provider
        self.analyzer.llm = self.provider

    # ================= 渠道 =================
    def register_channel(self, adapter: ChannelAdapter) -> None:
        self.channels[adapter.name] = adapter

    # ================= 采集与身份 =================
    def resolve_customer(self, msg: IncomingMessage, now: datetime | None = None) -> tuple[int, bool]:
        now = now or datetime.now()
        channel = msg.channel or "wecom"
        key = msg.customer_key or msg.customer_name or f"{channel}:unknown"
        mapping = self.store.get_mapping(channel, key)
        if mapping:
            cid = int(mapping["customer_id"])
            confirmed = bool(mapping.get("confirmed"))
            if msg.customer_name and msg.customer_name != mapping.get("display_name"):
                # 同一渠道键改昵称：直接自愈，保留会话状态
                self.store.upsert_mapping(
                    channel,
                    key,
                    cid,
                    msg.customer_name,
                    confirmed=confirmed,
                    now=now,
                    match_basis="昵称变更自愈",
                )
            else:
                self.store.touch_mapping(channel, key, now)
            return cid, confirmed

        name = (msg.customer_name or "").strip()
        # 身份按渠道隔离：只认同渠道来源的同名客户，别的渠道同名不算同一个人
        matches = self.narad.find_contacts_by_name(name, source=channel) if name else []
        if len(matches) == 1:
            cid = int(matches[0]["id"])
            confirmed = False
        elif len(matches) > 1:
            # 同渠道已有多个同名客户，不能替人随便挑一个：新建并交给人工确认
            cid = self.narad.create_contact(name or key, source=channel, now=now)
            confirmed = False
            self.store.upsert_mapping(
                channel, key, cid, name or key, confirmed=False, now=now, match_basis="同渠道重名新建"
            )
            self.store.add_task(
                cid,
                "identity",
                f"渠道 {channel} 已有多个同名客户「{name}」，请确认「{name}」归属哪一位（新建 #{cid}）",
                _day_start(now),
                now=now,
            )
            return cid, confirmed
        else:
            # 新昵称：先看是否与已有会话高度相似，疑似昵称变更 → 人工确认合并
            similar = self._find_similar_session(name, channel)
            if similar is not None:
                cid = similar
                confirmed = False
                self.store.upsert_mapping(
                    channel,
                    key,
                    cid,
                    name or key,
                    confirmed=False,
                    now=now,
                    match_basis="疑似昵称变更",
                )
                self.store.add_task(
                    cid,
                    "identity_merge",
                    f"疑似昵称变更：新昵称「{name or key}」是否就是该客户？确认后合并（渠道 {channel}）",
                    _day_start(now),
                    now=now,
                )
                return cid, confirmed
            cid = self.narad.create_contact(name or key, source=channel, now=now)
            confirmed = True

        basis = "narad 同名匹配" if matches else "新建客户"
        self.store.upsert_mapping(
            channel, key, cid, name or key, confirmed=confirmed, now=now, match_basis=basis
        )
        if not confirmed:
            self.store.add_task(
                cid,
                "identity",
                f"确认客户身份：{name or key} 是否已有客户（渠道 {channel}）",
                _day_start(now),
                now=now,
            )
        return cid, confirmed

    def find_same_name_customers(self, name: str, channel: str) -> list[int]:
        """同渠道已有同名客户（最近活跃在前），供手动采集时弹窗询问合并或分拆。"""
        target = _normalize_name(name)
        if not target:
            return []
        ids: list[int] = []
        for session in self.store.list_sessions(include_won=True):
            if str(session.get("channel") or "") != channel:
                continue
            if _normalize_name(str(session.get("display_name") or "")) != target:
                continue
            cid = int(session["customer_id"])
            if cid not in ids:
                ids.append(cid)
        for contact in self.narad.find_contacts_by_name(name, source=channel):
            cid = int(contact["id"])
            if cid not in ids:
                ids.append(cid)
        return ids

    def bind_customer(
        self,
        channel: str,
        key: str,
        display_name: str,
        customer_id: int,
        confirmed: bool = True,
        basis: str = "",
        now: datetime | None = None,
    ) -> int:
        """把渠道会话键绑定到指定客户（人工确认合并时使用）。"""
        now = now or datetime.now()
        cid = int(customer_id)
        name = (display_name or key).strip()
        self.store.upsert_mapping(
            channel, key, cid, name or key, confirmed=confirmed, now=now, match_basis=basis
        )
        self.store.ensure_session(cid, channel, key, name or key, now)
        return cid

    def create_customer(
        self,
        channel: str,
        key: str,
        display_name: str,
        basis: str = "",
        now: datetime | None = None,
    ) -> int:
        """新建独立客户并绑定会话键（人工确认同名分拆时使用）。"""
        now = now or datetime.now()
        name = (display_name or key).strip() or key
        cid = self.narad.create_contact(name, source=channel, now=now)
        self.store.upsert_mapping(
            channel, key, cid, name, confirmed=True, now=now,
            match_basis=basis or "人工确认新建独立客户",
        )
        self.store.ensure_session(cid, channel, key, name, now)
        return cid

    def _find_similar_session(self, name: str, channel: str) -> int | None:
        """昵称变更自愈：同渠道内找名称高度相似的存量会话。"""
        target = _normalize_name(name)
        if len(target) < 2:
            return None
        for session in self.store.list_sessions(include_won=True):
            if str(session.get("channel") or "") != channel:
                continue
            candidate = _normalize_name(str(session.get("display_name") or ""))
            if candidate and _similar_name(target, candidate):
                return int(session["customer_id"])
        return None

    def ingest(self, msg: IncomingMessage, now: datetime | None = None) -> HandlingResult:
        now = now or datetime.now()
        channel = msg.channel or "wecom"
        key = msg.customer_key or msg.customer_name or f"{channel}:unknown"
        cid, _confirmed = self.resolve_customer(msg, now)

        session = self.store.ensure_session(cid, channel, key, msg.customer_name, now)
        data = dict(session.get("data") or {})
        if data.get("last_channel") != channel:
            data["last_channel"] = channel
            self.store.update_session(cid, data=data, now=now)

        body = (msg.text or "").strip() or str((msg.meta or {}).get("ocr_text") or "").strip()
        if not body:
            body = f"[{NON_TEXT_LABELS.get(msg.msg_type, msg.msg_type)}]"
        self.store.add_message(
            cid,
            channel,
            "inbound",
            body,
            msg_type=msg.msg_type,
            meta=msg.meta,
            occurred_at=msg.occurred_at or now,
            processed=False,
            now=now,
            sender=str((msg.meta or {}).get("sender") or "").strip(),
        )
        return HandlingResult("buffered", customer_id=cid, message="已入队，等待防抖窗口")

    # ================= 调度 =================
    def process_pending(self, now: datetime | None = None, force: bool = False) -> list[HandlingResult]:
        now = now or datetime.now()
        grouped: dict[int, list[dict[str, Any]]] = {}
        for row in self.store.unprocessed_messages():
            grouped.setdefault(int(row["customer_id"]), []).append(row)
        results: list[HandlingResult] = []
        for cid, rows in grouped.items():
            if not force:
                latest = _parse_dt(rows[-1].get("occurred_at")) or now
                if (now - latest).total_seconds() < self.config.send.debounce_seconds:
                    results.append(
                        HandlingResult("buffered", customer_id=cid, message="防抖窗口未结束")
                    )
                    continue
            results.append(self.handle_customer(cid, now=now, force=force))
        return results

    def handle_customer(
        self, customer_id: int, now: datetime | None = None, force: bool = False
    ) -> HandlingResult:
        now = now or datetime.now()
        started_at = now
        rows = self.store.unprocessed_messages(customer_id)
        if not rows:
            return HandlingResult("decided", customer_id=customer_id, message="暂无待处理消息")

        session = self.store.get_session(customer_id)
        if not session:
            self.store.mark_processed([r["id"] for r in rows])
            return HandlingResult("ignored", customer_id=customer_id, message="会话不存在")

        channel = (session.get("data") or {}).get("last_channel") or session.get("channel") or "wecom"

        if session.get("takeover"):
            self.store.mark_processed([r["id"] for r in rows])
            return HandlingResult("ignored", customer_id=customer_id, message="人工接管中")
        # 已成交客户再来消息（售后、返单）同样进入分析 → 门控 → 待确认，不再直接忽略

        text_rows = [r for r in rows if _has_text(r)]
        if not text_rows:
            return self._handle_non_text(customer_id, session, channel, rows, now)

        conversation_text = "\n".join(str(r["body"]) for r in text_rows)
        recent = self.store.recent_messages(customer_id, limit=24)
        batch_ids = {int(r["id"]) for r in rows}
        history = [m for m in recent if int(m["id"]) not in batch_ids]
        days_silent = _days_since_last_inbound(history, now)
        m6 = assess(conversation_text, days_since_inbound=days_silent)
        pack = self._context_pack(customer_id, now)

        try:
            decision = self.decider.decide(
                session, history, conversation_text, m6, now, pack=pack_for_judge(pack)
            )
        except DecisionError as exc:
            return self._handle_decision_error(
                customer_id, session, channel, rows, conversation_text, str(exc), now
            )
        self._breaker.pop(customer_id, None)
        self.store.add_usage(customer_id, self.decider.last_tokens, now=now)

        updates = self.decider.update_state(session, decision, m6, self.store, now)
        self.store.update_session(customer_id, now=now, **updates)
        session = self.store.get_session(customer_id) or session

        plan = self.decider.plan_action(
            session,
            decision,
            m6,
            float(session.get("temperature") or 0.0),
            str(session.get("mode") or "nurture"),
            conversation_text,
            now,
        )
        if plan.next_followup_at:
            self.store.update_session(
                customer_id, next_followup=plan.next_followup_at, now=now
            )

        self._sync_narad(customer_id, session, channel, conversation_text, now)

        if plan.action_type == "停止跟进":
            self.store.update_session(customer_id, action_type=plan.action_type, now=now)
            self._log(customer_id, decision, session, plan, "n/a", [], now)
            self.store.mark_processed([r["id"] for r in rows])
            return HandlingResult(
                "decided", customer_id=customer_id, decision=decision, plan=plan,
                message=plan.reason,
            )

        # 判断期间客户又发来新消息：本轮作废，留给下一轮合并处理，不再花时间生成话术
        if self.store.last_inbound_after(customer_id, started_at):
            return _stale_result(customer_id, decision, plan)

        advice, retrieval = self._generate_advice(
            session, decision, plan, conversation_text, self._context_pack(customer_id, now)
        )
        variants = advice.get("variants") or []
        chosen, guard = _pick_variant(
            variants,
            conversation_text,
            session,
            self.guard,
            materials=retrieval.get("texts") or [],
            retrieval_score=retrieval.get("score"),
        )
        # 生成话术也要时间：入队前再确认一次，避免把过时的判断交给人
        if self.store.last_inbound_after(customer_id, started_at):
            return _stale_result(customer_id, decision, plan)

        needs_human = plan.needs_human or plan.action_type in ("转人工", "建议打电话")
        if needs_human:
            return self._to_pending(
                customer_id, session, channel, conversation_text, decision, plan,
                chosen, guard, variants,
                [plan.reason] + guard.reasons, now,
                rows=rows, advice=advice,
            )

        if not variants or chosen is None:
            guard = GuardResult(GUARD_LOW_RISK, ["话术生成失败或为空"], [])
            return self._to_pending(
                customer_id, session, channel, conversation_text, decision, plan,
                None, guard, [],
                guard.reasons, now, rows=rows, advice=advice,
            )

        if guard.decision != GUARD_PASS:
            return self._to_pending(
                customer_id, session, channel, conversation_text, decision, plan,
                chosen, guard, variants, guard.reasons, now, rows=rows, advice=advice,
            )

        since = now - timedelta(hours=24)
        if self.store.outbound_count_since(customer_id, since) >= self.config.send.max_touch_24h:
            return self._to_pending(
                customer_id, session, channel, conversation_text, decision, plan,
                chosen, guard, variants, ["24h 内主动触达已达上限"], now,
                rows=rows, advice=advice,
            )

        # 本版本不做任何自动发送：话术一律进入「待人工确认」，由人工复制后手动粘贴发送
        return self._to_pending(
            customer_id, session, channel, conversation_text, decision, plan,
            chosen, guard, variants, [], now, rows=rows, advice=advice,
        )

    # ================= 悬浮助手话术 =================
    def suggest(self, customer_id: int, now: datetime | None = None) -> dict[str, Any]:
        """按需生成：基于最近待处理消息给出建议回复。不发消息；草稿经风险门控后进入待确认队列。"""
        now = now or datetime.now()
        cid = int(customer_id)
        session = self.store.get_session(cid)
        if not session:
            return {"ok": False, "error": "尚未同步该客户的任何消息"}
        channel = (session.get("data") or {}).get("last_channel") or session.get("channel") or "wecom"

        rows = self.store.unprocessed_messages(cid)
        text_rows = [r for r in rows if _has_text(r)]
        synced = len(text_rows)
        if text_rows:
            conversation_text = "\n".join(str(r["body"]) for r in text_rows)
            recent = self.store.recent_messages(cid, limit=24)
            batch_ids = {int(r["id"]) for r in rows}
            history = [m for m in recent if int(m["id"]) not in batch_ids]
        else:
            recent = self.store.recent_messages(cid, limit=24)
            # 只有卖家自己的出站记录时，不能把卖家的话当成客户消息来分析
            use = [m for m in recent if str(m.get("direction") or "") == "inbound"]
            conversation_text = "\n".join(str(m.get("body") or "") for m in use[-8:])
            history = recent
        if not conversation_text.strip():
            return {"ok": False, "error": "当前会话没有可分析的客户消息"}

        days_silent = _days_since_last_inbound(history, now)
        m6 = assess(conversation_text, days_since_inbound=days_silent)
        pack = self._context_pack(cid, now)
        try:
            decision = self.decider.decide(
                session, history, conversation_text, m6, now, pack=pack_for_judge(pack)
            )
        except DecisionError as exc:
            return {"ok": False, "error": f"判断失败：{exc}"}
        self.store.add_usage(cid, self.decider.last_tokens, now=now)
        updates = self.decider.update_state(session, decision, m6, self.store, now)
        self.store.update_session(cid, now=now, **updates)
        session = self.store.get_session(cid) or session
        plan = self.decider.plan_action(
            session,
            decision,
            m6,
            float(session.get("temperature") or 0.0),
            str(session.get("mode") or "nurture"),
            conversation_text,
            now,
        )
        advice, retrieval = self._generate_advice(
            session, decision, plan, conversation_text, self._context_pack(cid, now)
        )
        variants = advice.get("variants") or []
        # 与后台链路保持一致：草稿必须经过风险门控，并进入待确认队列供工作台回看
        chosen, guard = _pick_variant(
            variants,
            conversation_text,
            session,
            self.guard,
            materials=retrieval.get("texts") or [],
            retrieval_score=retrieval.get("score"),
        )
        needs_human = plan.needs_human or plan.action_type in ("转人工", "建议打电话")
        reasons = ([plan.reason] if needs_human else []) + list(guard.reasons)
        result = self._to_pending(
            cid, session, channel, conversation_text, decision, plan,
            chosen, guard, variants, reasons, now, rows=rows, advice=advice,
        )
        return {
            "ok": True,
            "customer": {
                "customer_id": cid,
                "display_name": session.get("display_name") or "",
                "channel": channel,
                "stage": decision.stage,
                "intent": decision.intent,
                "temperature": round(float(session.get("temperature") or 0)),
            },
            "pending_id": result.pending_id,
            "chosen": (chosen or {}).get("text", ""),
            "guard": {"decision": guard.decision, "reasons": list(guard.reasons)},
            "variants": variants,
            "conclusion": advice.get("conclusion") or {},
            "diagnosis": advice.get("diagnosis") or {},
            "questions": advice.get("questions") or [],
            "followup_plan": advice.get("followup_plan") or [],
            "stage": decision.stage,
            "action_type": plan.action_type,
            "synced": synced,
            "errors": retrieval.get("errors") or [],
        }

    def inspect_customer(
        self,
        customer_id: int,
        tier: str = "high",
        reasons: list[str] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """客户分层巡检：按分层生成跟进方案与多套话术草稿入待确认队列。

        只判断不改会话状态（不推进温度/阶段），高意向强制走逼单方案，
        中意向沿用在当前会话状态上的下一步动作；草稿必须经过风险门控，绝不自动发送。
        """
        now = now or datetime.now()
        cid = int(customer_id)
        session = self.store.get_session(cid)
        if not session:
            return {"ok": False, "error": "尚未同步该客户的任何消息"}
        if (
            session.get("takeover")
            or session.get("won")
            or session.get("lost")
            or session.get("mode") in ("dead", "won")
        ):
            return {"ok": False, "error": "当前会话不参与分层巡检"}
        channel = (session.get("data") or {}).get("last_channel") or session.get("channel") or "wecom"

        recent = self.store.recent_messages(cid, limit=24)
        use = [m for m in recent if str(m.get("direction") or "") == "inbound" and _has_text(m)]
        conversation_text = "\n".join(str(m.get("body") or "") for m in use[-8:])
        if not conversation_text.strip():
            return {"ok": False, "error": "当前会话没有可分析的客户消息"}
        history = recent

        days_silent = _days_since_last_inbound(history, now)
        m6 = assess(conversation_text, days_since_inbound=days_silent)
        pack = self._context_pack(cid, now)
        try:
            decision = self.decider.decide(
                session, history, conversation_text, m6, now, pack=pack_for_judge(pack)
            )
        except DecisionError as exc:
            return {"ok": False, "error": f"判断失败：{exc}"}
        self.store.add_usage(cid, self.decider.last_tokens, now=now)
        if decision.intent == "风险":
            return {"ok": False, "error": "客户存在风险诉求，请人工直接处理"}

        tier_reason = "；".join(reasons or [])
        if tier == "high":
            plan = ActionPlan(
                "触发逼单",
                False,
                "🚩",
                f"客户分层巡检：高意向客户，生成逼单方案与多套话术草稿（{tier_reason or '温度/阶段达标'}）",
                now + timedelta(days=1),
            )
        else:
            plan = self.decider.plan_action(
                session,
                decision,
                m6,
                float(session.get("temperature") or 0.0),
                str(session.get("mode") or "nurture"),
                conversation_text,
                now,
            )
            if plan.action_type == "停止跟进":
                return {"ok": False, "error": "当前策略为停止跟进，不生成话术"}
            priority = "P1" if (plan.needs_human or plan.action_type in ("转人工", "建议打电话")) else "P2"
            plan = ActionPlan(
                plan.action_type,
                plan.needs_human,
                priority,
                f"客户分层巡检：中意向客户 — {tier_reason or plan.reason}",
                plan.next_followup_at,
            )

        advice, retrieval = self._generate_advice(
            session, decision, plan, conversation_text, pack
        )
        variants = advice.get("variants") or []
        chosen, guard = _pick_variant(
            variants,
            conversation_text,
            session,
            self.guard,
            materials=retrieval.get("texts") or [],
            retrieval_score=retrieval.get("score"),
        )
        if chosen is None:
            return {
                "ok": False,
                "error": "未生成可用话术",
                "errors": retrieval.get("errors") or [],
            }

        pending_reasons = _unique_list(
            ([plan.reason] if tier == "high" else []) + list(guard.reasons)
        )
        complete_advice = dict(advice)
        complete_advice["tier"] = {
            "tier": tier,
            "reasons": list(reasons or []),
            "source": "客户分层巡检",
        }
        priority = plan.priority if plan.priority in ("🚩", "P1", "P2", "P3") else "P2"
        pending_id = self.store.add_pending(
            cid,
            channel,
            session.get("display_name") or "",
            conversation_text,
            (chosen or {}).get("text", ""),
            variants,
            guard.decision,
            pending_reasons,
            decision.confidence,
            priority,
            now,
            complete_advice,
        )
        self.store.update_session(cid, action_type=plan.action_type, pending_human=1, now=now)
        self._log_raw(
            cid, "tier_inspect", plan.action_type, guard.decision, pending_reasons, session, now
        )
        return {
            "ok": True,
            "customer_id": cid,
            "pending_id": pending_id,
            "tier": tier,
            "action_type": plan.action_type,
            "priority": priority,
            "chosen": (chosen or {}).get("text", ""),
            "guard": {"decision": guard.decision, "reasons": list(guard.reasons)},
            "variants": variants,
            "conclusion": advice.get("conclusion") or {},
            "followup_plan": advice.get("followup_plan") or [],
            "errors": retrieval.get("errors") or [],
        }

    def regenerate_variant(
        self,
        customer_id: int,
        avoid: list[str] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """换一版：对当前会话重新生成一条话术，避开已展示过的文本。

        只生成不落队列（避免换一版刷屏待确认列表）；该文本发送后由 /api/send
        以 customer_id+text 单独记账，审计仍在。判断只读不改客户状态，
        防止一次「换一版」重复推进温度/阶段。
        """
        now = now or datetime.now()
        cid = int(customer_id)
        session = self.store.get_session(cid)
        if not session:
            return {"ok": False, "error": "尚未同步该客户的任何消息"}
        avoid_set = {str(t or "").strip() for t in (avoid or []) if str(t or "").strip()}

        rows = self.store.unprocessed_messages(cid)
        text_rows = [r for r in rows if _has_text(r)]
        if text_rows:
            conversation_text = "\n".join(str(r["body"]) for r in text_rows)
            recent = self.store.recent_messages(cid, limit=24)
            batch_ids = {int(r["id"]) for r in rows}
            history = [m for m in recent if int(m["id"]) not in batch_ids]
        else:
            recent = self.store.recent_messages(cid, limit=24)
            use = [m for m in recent if str(m.get("direction") or "") == "inbound"]
            conversation_text = "\n".join(str(m.get("body") or "") for m in use[-8:])
            history = recent
        if not conversation_text.strip():
            return {"ok": False, "error": "当前会话没有可分析的客户消息"}

        days_silent = _days_since_last_inbound(history, now)
        m6 = assess(conversation_text, days_since_inbound=days_silent)
        pack = self._context_pack(cid, now)
        try:
            decision = self.decider.decide(
                session, history, conversation_text, m6, now, pack=pack_for_judge(pack)
            )
        except DecisionError as exc:
            return {"ok": False, "error": f"判断失败：{exc}"}
        self.store.add_usage(cid, self.decider.last_tokens, now=now)
        plan = self.decider.plan_action(
            session,
            decision,
            m6,
            float(session.get("temperature") or 0.0),
            str(session.get("mode") or "nurture"),
            conversation_text,
            now,
        )
        advice, retrieval = self._generate_advice(
            session, decision, plan, conversation_text, self._context_pack(cid, now)
        )
        variants = advice.get("variants") or []
        fresh = [
            v
            for v in variants
            if str(v.get("text") or "").strip() and str(v.get("text")).strip() not in avoid_set
        ]
        if not fresh:
            if variants:
                return {"ok": False, "error": "这轮没有更多备选话术了，换个方向或接入真实模型再试"}
            return {"ok": False, "error": "换一版失败：没有生成可用话术"}
        picked, guard = _pick_variant(
            fresh,
            conversation_text,
            session,
            self.guard,
            materials=retrieval.get("texts") or [],
            retrieval_score=retrieval.get("score"),
        )
        if picked is None:
            return {"ok": False, "error": "换一版失败：没有生成可用话术"}
        channel = (session.get("data") or {}).get("last_channel") or session.get("channel") or "wecom"
        return {
            "ok": True,
            "customer": {
                "customer_id": cid,
                "display_name": session.get("display_name") or "",
                "channel": channel,
                "stage": decision.stage,
                "temperature": round(float(session.get("temperature") or 0)),
            },
            "variant": {
                "label": str(picked.get("label") or "换一版"),
                "style": str(picked.get("style") or picked.get("label") or "换一版"),
                "text": str(picked.get("text") or ""),
            },
            "guard": {"decision": guard.decision, "reasons": list(guard.reasons)},
            "errors": retrieval.get("errors") or [],
        }

    # ================= 客户分析 =================
    def customer_analysis(self, customer_id: int, *, now: datetime | None = None) -> dict[str, Any]:
        """读取（必要时首次生成）客户分析结论。"""
        return self.analyzer.view(int(customer_id), now=now)

    def refresh_analysis(
        self, customer_id: int, *, note: str = "", reason: str = "manual",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        return self.analyzer.refresh(
            int(customer_id), note=note, reason=reason, now=now or datetime.now()
        )

    def add_customer_note(
        self, customer_id: int, body: str, *, kind: str = "info",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """登记人工补充信息，并立即用于增量修订分析结论。"""
        now = now or datetime.now()
        cid = int(customer_id)
        text = (body or "").strip()
        if not text:
            return {"ok": False, "error": "补充信息不能为空"}
        if not self.store.get_session(cid):
            return {"ok": False, "error": "客户不存在"}
        note_id = self.store.add_note(cid, text, kind=kind, now=now)
        result = self.refresh_analysis(cid, note=text, reason="note", now=now)
        return {
            "ok": True,
            "note_id": note_id,
            "summary": result.get("summary") or "",
            "detail": result.get("detail") or {},
            "labels": result.get("labels") or {},
            "notes": self.store.list_notes(cid),
            "updated_at": result.get("updated_at") or "",
        }

    def run_once(self, now: datetime | None = None) -> dict[str, Any]:
        """无自动采集的巡检：处理已入库待办消息 + 心跳提醒。"""
        now = now or datetime.now()
        errors: list[str] = []
        try:
            backup_errors = self._daily_backup(now)
            errors.extend(backup_errors)
        except Exception as exc:  # noqa: BLE001 - 备份异常不阻断巡检
            errors.append(f"backup: {exc}")
        handled = self.process_pending(now)
        return {
            "handled": [r.status for r in handled],
            "errors": errors,
        }

    def _daily_backup(self, now: datetime) -> list[str]:
        """执行当日备份（同日只做一次），返回错误列表。"""
        result = backup_databases(self.config, now=now)
        return [f"backup {item}" for item in result.get("errors") or []]

    # ================= 人工操作 =================
    def approve_pending(
        self,
        pending_id: int,
        text: str = "",
        now: datetime | None = None,
        variant: str = "",
    ) -> HandlingResult:
        """记录「用户已把该话术手动复制粘贴发送」，本程序不代替用户发送消息。"""
        now = now or datetime.now()
        pending = self.store.get_pending(pending_id)
        if not pending or pending["status"] != "pending":
            return HandlingResult("ignored", message="待确认项不存在或已处理")
        cid = int(pending["customer_id"])
        session = self.store.get_session(cid)
        if not session:
            return HandlingResult("ignored", customer_id=cid, message="会话不存在")
        channel = pending["channel"]
        reply = (text or pending.get("ai_reply") or "").strip()
        if not reply and pending.get("variants"):
            reply = str(pending["variants"][0].get("text") or "").strip()
        if not reply:
            return HandlingResult("ignored", customer_id=cid, message="没有可记录的话术内容")

        # A/B 归因：记录人工最终采纳的候选话术标签，供成交率统计使用
        variant_label = (variant or "").strip()
        if not variant_label and pending.get("variants"):
            for item in pending["variants"]:
                if isinstance(item, dict) and str(item.get("text") or "").strip() == reply:
                    variant_label = str(item.get("label") or "").strip()
                    break
        if variant_label:
            self.store.update_session(cid, script_variant=variant_label, now=now)

        # AD 差异回流：记录 AI 原稿与人工最终发送稿的相似度，用于统计采纳率与改写样本
        ai_text = str(pending.get("ai_reply") or "").strip()
        if not ai_text and pending.get("variants"):
            ai_text = str(pending["variants"][0].get("text") or "").strip()
        if ai_text:
            ratio = SequenceMatcher(None, ai_text, reply).ratio()
            self.store.add_edit_diff(
                cid, variant_label or "-", ai_text, reply, ratio, now=now
            )

        self.store.resolve_pending(pending_id, "approved", note=reply, now=now)
        self._record_outbound(cid, session, channel, reply, now)
        self._refresh_pending_flag(cid, now)
        return HandlingResult("sent", customer_id=cid, pending_id=pending_id, reply_text=reply)

    def reject_pending(
        self, pending_id: int, note: str = "", now: datetime | None = None
    ) -> HandlingResult:
        now = now or datetime.now()
        pending = self.store.get_pending(pending_id)
        if not pending or pending["status"] != "pending":
            return HandlingResult("ignored", message="待确认项不存在或已处理")
        cid = int(pending["customer_id"])
        self.store.resolve_pending(pending_id, "rejected", note=note, now=now)
        self._refresh_pending_flag(cid, now)
        return HandlingResult("decided", customer_id=cid, pending_id=pending_id, message="已驳回")

    def send_text(
        self, customer_id: int, text: str, now: datetime | None = None
    ) -> HandlingResult:
        """记录「用户已手动发送这段文字」，本程序不代替用户发送消息。"""
        now = now or datetime.now()
        session = self.store.get_session(customer_id)
        if not session:
            return HandlingResult("ignored", customer_id=customer_id, message="会话不存在")
        channel = (session.get("data") or {}).get("last_channel") or session.get("channel") or "wecom"
        self._record_outbound(customer_id, session, channel, text, now)
        return HandlingResult("sent", customer_id=customer_id, reply_text=text)

    def takeover(self, customer_id: int, on: bool, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        self.store.update_session(
            customer_id, takeover=on, pending_human=on, now=now
        )
        self.store.add_task(
            customer_id, "takeover",
            f"人工{'接管' if on else '解除接管'}：请接管后手动回复客户",
            _day_start(now), now=now,
        )
        return on

    def mark_won(
        self,
        customer_id: int,
        amount: float = 0,
        deal_date: str = "",
        note: str = "",
        now: datetime | None = None,
    ) -> None:
        now = now or datetime.now()
        session = self.store.get_session(customer_id) or {}
        deal_date = deal_date or now.date().isoformat()
        self.store.update_session(
            customer_id,
            won=1,
            lost=0,
            deal_amount=float(amount or 0),
            deal_date=deal_date,
            lost_reason="",
            stage="成交",
            mode="won",
            action_type="复购回访",
            next_followup=now + timedelta(days=30),
            now=now,
        )
        self.store.add_outcome(
            customer_id,
            "won",
            amount=float(amount or 0),
            deal_date=deal_date,
            channel=str(session.get("channel") or ""),
            script_variant=str(session.get("script_variant") or ""),
            note=note,
            now=now,
        )
        detail = f"标记成交：金额 {float(amount or 0):g} 元，成交日 {deal_date}"
        if note:
            detail += f"，备注：{note}"
        try:
            self.narad.replace_auto_tags(customer_id, "stage:", ["成交"])
            self.narad.add_interaction(customer_id, detail, channel="system")
        except Exception:
            pass
        name = str(session.get("display_name") or f"客户 #{customer_id}")
        self._notify(
            "🎉 成交",
            f"{name} 已成交，金额 {float(amount or 0):g} 元（{deal_date}）。",
            "info",
        )

    def mark_lost(
        self,
        customer_id: int,
        reason: str = "",
        note: str = "",
        now: datetime | None = None,
    ) -> None:
        now = now or datetime.now()
        session = self.store.get_session(customer_id) or {}
        self.store.update_session(
            customer_id,
            lost=1,
            won=0,
            lost_reason=reason or note or "未说明",
            stage="战败",
            mode="dead",
            action_type="停止跟进",
            now=now,
        )
        self.store.add_outcome(
            customer_id,
            "lost",
            reason=reason or note,
            channel=str(session.get("channel") or ""),
            script_variant=str(session.get("script_variant") or ""),
            note=note,
            now=now,
        )
        detail = f"标记战败：{reason or note or '未说明原因'}"
        try:
            self.narad.replace_auto_tags(customer_id, "stage:", ["战败"])
            self.narad.add_interaction(customer_id, detail, channel="system")
        except Exception:
            pass
        name = str(session.get("display_name") or f"客户 #{customer_id}")
        self._notify(
            "客户战败",
            f"{name} 已标记战败：{reason or note or '未说明原因'}。",
            "warn",
        )

    def merge_customers(
        self, source_id: int, target_id: int, now: datetime | None = None
    ) -> bool:
        """M2：人工确认后的跨渠道/昵称合并，共用一个 customer_id。"""
        now = now or datetime.now()
        ok = self.store.merge_customers(source_id, target_id, now)
        if not ok:
            return False
        for task in self.store.list_tasks():
            if int(task.get("customer_id") or 0) == int(target_id) and str(
                task.get("kind") or ""
            ) in ("identity", "identity_merge"):
                self.store.complete_task(int(task["id"]))
        try:
            self.narad.add_interaction(
                target_id,
                f"身份合并：客户 {source_id} 已并入当前客户（跨渠道/昵称变更）",
                channel="system",
                occurred_at=now,
            )
        except Exception:
            pass
        return True

    def opening(self, customer_id: int) -> str:
        session = self.store.get_session(customer_id) or {}
        from .scripts import detect_language

        recent = self.store.recent_messages(customer_id, limit=6)
        inbound = [str(m.get("body") or "") for m in recent if m.get("direction") == "inbound"]
        language = detect_language(" ".join(inbound)) if inbound else "zh"
        return self.scripts.opening(
            session.get("display_name") or "",
            self.config.business.sources[0] if self.config.business.sources else "",
            channel=str(session.get("channel") or ""),
            business_type=self.config.business.business_type,
            language=language,
        )

    def quote_assist(self, customer_id: int, now: datetime | None = None) -> dict[str, Any] | None:
        """AF 报价助手：核对报价前置信息，给出档位与下一步建议（仅建议，不代发）。"""
        session = self.store.get_session(int(customer_id))
        if not session:
            return None
        messages = self.store.recent_messages(int(customer_id), 200)
        conversation = "\n".join(str(m.get("body") or "") for m in messages)
        status = quote_status(self.config, conversation, session)
        biz = self.config.business
        threshold = int(getattr(biz, "quote_prerequisite_threshold", 3) or 3)
        missing = status["missing"]
        can_quote = len(missing) < threshold
        if can_quote and not missing:
            next_step = "报价前置信息已齐全，可按下方档位人工报价；发送前请核对报价政策与底线。"
        elif can_quote:
            next_step = "前置信息接近齐全，可先补齐剩余项再报价，或按已确认项给区间价并注明有效期。"
        else:
            next_step = "报价前置信息缺失较多，先只提问不报价：" + "、".join(missing)
        basis = f"参考最近 {len(messages)} 条消息"
        return {
            "customer_id": int(customer_id),
            "can_quote": can_quote,
            "present": status["present"],
            "missing": missing,
            "missing_count": len(missing),
            "threshold": threshold,
            "tiers": [
                {"name": str(k), "detail": str(v)}
                for k, v in (biz.price_tiers or {}).items()
            ],
            "price_policy": str(getattr(biz, "price_policy", "") or ""),
            "bottom_line": str(getattr(biz, "bottom_line", "") or ""),
            "payment_terms": str(getattr(biz, "payment_terms", "") or ""),
            "moq": str(getattr(biz, "moq", "") or ""),
            "lead_time": str(getattr(biz, "lead_time", "") or ""),
            "last_quote": session.get("last_quote") or "",
            "questions": [f"关于「{item}」，方便确认一下吗？" for item in missing],
            "next_step": next_step,
            "basis": basis,
        }

    def resolve_customer_ref(self, ref: str | int) -> int | None:
        """按 customer_id / 姓名 / 电话找到客户，用于电话回写等外部入口。"""
        text = str(ref).strip()
        if not text:
            return None
        if text.isdigit():
            return int(text)
        for session in self.store.list_sessions(include_won=True):
            name = str(session.get("display_name") or "")
            if name and name == text:
                return int(session["customer_id"])
        matches = self.narad.find_contacts_by_name(text)
        if len(matches) == 1:
            return int(matches[0]["id"])
        return None

    def call_script(
        self, customer_id: int, reason: str = "", now: datetime | None = None
    ) -> dict[str, Any]:
        """M9：生成电话逐字稿，并缓存到会话 data.call_script。"""
        now = now or datetime.now()
        session = self.store.get_session(customer_id) or {}
        recent = self.store.recent_messages(customer_id, limit=10)
        lines = []
        for m in recent:
            who = "客户" if m.get("direction") == "inbound" else "我方"
            lines.append(f"{who}：{m.get('body') or ''}")
        script = self.scripts.call_script(
            session, customer_text="\n".join(lines), reason=reason
        )
        data = dict(session.get("data") or {})
        data["call_script"] = script
        self.store.update_session(customer_id, data=data, now=now)
        return script

    def log_call(
        self,
        customer_id: int,
        summary: str,
        outcome: str = "",
        duration_min: int = 0,
        occurred_at: datetime | None = None,
        now: datetime | None = None,
    ) -> None:
        """M9：通话后把结论写回会话与 narad（channel=call，客户不变）。"""
        now = now or datetime.now()
        ts = occurred_at or now
        summary = (summary or "").strip()
        if not summary:
            raise ValueError("通话纪要不能为空")
        meta = {
            "outcome": outcome,
            "duration_min": int(duration_min or 0),
            "summary": summary,
        }
        self.store.add_message(
            customer_id,
            "call",
            "inbound",
            f"[电话] {summary}",
            msg_type="call",
            meta=meta,
            occurred_at=ts,
            processed=True,
            now=now,
        )
        self.store.update_session(
            customer_id, last_inbound_at=ts, last_contact_at=ts, now=now
        )
        data = dict((self.store.get_session(customer_id) or {}).get("data") or {})
        data["last_channel"] = "call"
        self.store.update_session(customer_id, data=data, now=now)
        detail = f"电话沟通（{outcome or '已通话'}，{int(duration_min or 0)} 分钟）：{summary}"
        try:
            self.narad.add_interaction(
                customer_id, detail, channel="call", kind="call", occurred_at=ts
            )
        except Exception:
            pass

    def stats(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now()
        return {
            "pending": self.store.pending_count(),
            "tasks_open": len(self.store.list_tasks()),
            "sessions": len(self.store.list_sessions(include_won=True)),
            "guard": self.store.guard_distribution(now=now),
            "intent": self.store.intent_distribution(now=now),
            "usage_today": self.store.usage_today(now),
            "outcome": self.store.outcome_summary(days=30, now=now),
            "variants": self.store.script_variant_stats(),
            "objections": self.store.objection_stats(),
            "edit": self.store.edit_stats(now=now),
            "funnel": self.store.funnel_stats(),
        }

    # ================= 内部 =================
    def _context_pack(self, customer_id: int, now: datetime | None = None) -> dict[str, Any]:
        """客户上下文包：全历史节奏 + 渠道特征 + 生命周期 + 人工补充 + 已有分析结论。"""
        try:
            return build_context_pack(self.store, self.config, customer_id, now=now)
        except Exception:
            return {}

    def _generate_advice(
        self,
        session: dict[str, Any],
        decision: DecisionResult,
        plan: ActionPlan,
        conversation_text: str,
        pack: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        errors: list[str] = []
        try:
            snippets = self.knowledge.search(conversation_text, limit=3)
        except Exception as exc:  # noqa: BLE001
            snippets = []
            errors.append(f"知识库检索失败：{exc}")
        retrieval = {
            "score": max(
                (float(item.get("coverage") or 0.0) for item in snippets), default=0.0
            ),
            "texts": [str(item.get("body") or "") for item in snippets if item.get("body")],
        }
        ctx = pack_for_script(pack or {})
        try:
            scene = f"{session.get('stage') or ''} {session.get('mode') or ''}".strip()
            brief = self.agent.digest(conversation_text, scene=scene)
        except Exception as exc:  # noqa: BLE001
            brief = ""
            errors.append(f"智能体摘要失败：{exc}")
        try:
            advice = self.scripts.advice(
                session, decision, plan, conversation_text, snippets,
                pack=ctx, agent_brief=brief,
            )
        except Exception as exc:  # noqa: BLE001
            advice = {"variants": []}
            errors.append(f"话术生成失败：{exc}")
        if advice.get("error"):
            errors.append(f"模型调用失败：{advice['error']}")
        if errors:
            retrieval["errors"] = errors
            advice.setdefault("errors", errors)
        return advice, retrieval

    def _handle_non_text(
        self,
        customer_id: int,
        session: dict[str, Any],
        channel: str,
        rows: list[dict[str, Any]],
        now: datetime,
    ) -> HandlingResult:
        kinds = {str(r["msg_type"]) for r in rows}
        customer_message = "、".join(NON_TEXT_LABELS.get(k, k) for k in kinds)
        if "voice" in kinds:
            suggestion = "不好意思，语音这边不太方便听，麻烦您发一下文字？我马上帮您看。"
            reason = "客户发送语音，请转写文字后再判断（不自动解析语音）"
        elif "image" in kinds:
            suggestion = "图片我收到了，方便说下您主要想了解哪一部分吗？我按您关注的来介绍。"
            reason = "客户发送图片，请确认图片内容后判断"
        elif "file" in kinds:
            suggestion = "文件收到了，方便说下这份文件主要是想了解哪方面？我帮您对应到方案。"
            reason = "客户发送文件，不解析内容，先询问用途"
        else:
            suggestion = "链接我看到了，方便说下您主要想了解里面哪部分内容吗？"
            reason = "客户发送链接，不直接抓取，先询问用途"

        self.store.add_task(customer_id, f"non_text:{customer_message}", reason, _day_start(now), now=now)
        guard = GuardResult(GUARD_LOW_RISK, [reason], [])
        pending_id = self.store.add_pending(
            customer_id,
            channel,
            session.get("display_name") or "",
            f"[{customer_message}]",
            suggestion,
            [{"label": "推荐", "text": suggestion}],
            GUARD_LOW_RISK,
            [reason],
            "中",
            "P2",
            now,
        )
        self.store.update_session(customer_id, action_type="转人工", now=now)
        self._log_raw(customer_id, f"non_text:{customer_message}", "转人工", GUARD_LOW_RISK, [reason], session, now)
        self.store.mark_processed([r["id"] for r in rows])
        return HandlingResult(
            "pending", customer_id=customer_id, pending_id=pending_id,
            reply_text=suggestion, guard=guard,
            message=reason,
        )

    def _handle_decision_error(
        self,
        customer_id: int,
        session: dict[str, Any],
        channel: str,
        rows: list[dict[str, Any]],
        conversation_text: str,
        error: str,
        now: datetime,
    ) -> HandlingResult:
        fails = self._breaker.get(customer_id, 0) + 1
        self._breaker[customer_id] = fails
        breaker = fails >= self.config.thresholds.breaker_failures
        reason = (
            f"决策层连续失败 {fails} 次，已熔断，请人工处理"
            if breaker
            else "决策层调用失败，转人工处理"
        )
        pending_id = self.store.add_pending(
            customer_id,
            channel,
            session.get("display_name") or "",
            conversation_text,
            "",
            [],
            GUARD_LOW_RISK,
            [reason],
            "低",
            "🚩" if breaker else "P1",
            now,
        )
        self.store.update_session(customer_id, action_type="转人工", now=now)
        self._log_raw(customer_id, "decision_error", "转人工", GUARD_LOW_RISK, [reason], session, now)
        self.store.mark_processed([r["id"] for r in rows])
        self._notify("决策层异常", f"{session.get('display_name') or customer_id}：{reason}\n{error}", "🚩")
        return HandlingResult(
            "pending", customer_id=customer_id, pending_id=pending_id,
            message=reason,
        )

    def _to_pending(
        self,
        customer_id: int,
        session: dict[str, Any],
        channel: str,
        conversation_text: str,
        decision: DecisionResult,
        plan: ActionPlan,
        chosen: dict[str, str] | None,
        guard: GuardResult,
        variants: list[dict[str, str]],
        reasons: list[str],
        now: datetime,
        rows: list[dict[str, Any]],
        advice: dict[str, Any] | None = None,
    ) -> HandlingResult:
        ai_reply = (chosen or {}).get("text", "")
        priority = plan.priority if plan.priority in ("🚩", "P1", "P2", "P3") else "P2"
        pending_id = self.store.add_pending(
            customer_id,
            channel,
            session.get("display_name") or "",
            conversation_text,
            ai_reply,
            variants,
            guard.decision,
            reasons,
            decision.confidence,
            priority,
            now,
            advice,
        )
        self.store.update_session(
            customer_id, action_type=plan.action_type, pending_human=1, now=now
        )
        self._log(customer_id, decision, session, plan, guard.decision, reasons, now)
        self.store.mark_processed([r["id"] for r in rows])
        if priority in ("🚩", "P1"):
            self._notify(
                f"[{priority}] 需人工确认",
                f"{session.get('display_name') or customer_id}：{plan.reason}",
                priority,
            )
        return HandlingResult(
            "pending", customer_id=customer_id, pending_id=pending_id,
            reply_text=ai_reply, decision=decision, guard=guard, plan=plan,
            message="；".join(reasons) or plan.reason,
        )

    def _record_outbound(
        self,
        customer_id: int,
        session: dict[str, Any],
        channel: str,
        text: str,
        now: datetime,
    ) -> None:
        self.store.add_message(
            customer_id, channel, "outbound", text, processed=True, now=now
        )
        # 只有明确给出价格的回复才算一次报价，问预算 / 确认数字不算
        amounts = extract_money(text) if is_formal_quote(text) else []
        if amounts:
            quote = {
                "amount": amounts[0],
                "amounts": amounts,
                "text": text,
                "at": now.isoformat(timespec="seconds"),
            }
            self.store.update_session(customer_id, last_quote=quote, now=now)
        try:
            self.narad.add_interaction(customer_id, f"我方：{text}", channel=channel, occurred_at=now)
        except Exception:
            pass
        self.store.update_session(
            customer_id,
            followup_count=int(session.get("followup_count") or 0) + 1,
            now=now,
        )

    def _refresh_pending_flag(self, customer_id: int, now: datetime) -> None:
        remaining = [
            p for p in self.store.list_pending() if int(p["customer_id"]) == customer_id
        ]
        self.store.update_session(customer_id, pending_human=bool(remaining), now=now)

    def _sync_narad(
        self,
        customer_id: int,
        session: dict[str, Any],
        channel: str,
        conversation_text: str,
        now: datetime,
    ) -> None:
        if _is_filler(conversation_text):
            # 写入缓冲：纯水话不落 narad，避免跟进记录被「好的/嗯嗯」淹没
            return
        try:
            self.narad.add_interaction(
                customer_id, f"客户：{conversation_text}", channel=channel, occurred_at=now
            )
            temp = float(session.get("temperature") or 0.0)
            bucket = (
                "hot" if temp >= self.config.thresholds.closing_temp
                else "warm" if temp >= self.config.thresholds.sales_temp
                else "cold"
            )
            self.narad.replace_auto_tags(customer_id, "stage:", [str(session.get("stage") or "")])
            self.narad.replace_auto_tags(customer_id, "temp:", [bucket])
        except Exception:
            pass

    def _log(
        self,
        customer_id: int,
        decision: DecisionResult,
        session: dict[str, Any],
        plan: ActionPlan,
        guard_decision: str,
        reasons: list[str],
        now: datetime,
    ) -> None:
        self.store.log_decision(
            customer_id,
            trigger="inbound",
            raw=decision.raw,
            stage=str(session.get("stage") or ""),
            intent=str(session.get("intent") or ""),
            temperature=float(session.get("temperature") or 0.0),
            mode=str(session.get("mode") or ""),
            action_type=plan.action_type,
            guard_decision=guard_decision,
            guard_reasons=reasons,
            prompt_version=self.config.prompt_version,
            script_variant=str(session.get("script_variant") or ""),
            now=now,
        )

    def _log_raw(
        self,
        customer_id: int,
        trigger: str,
        action_type: str,
        guard_decision: str,
        reasons: list[str],
        session: dict[str, Any],
        now: datetime,
    ) -> None:
        self.store.log_decision(
            customer_id,
            trigger=trigger,
            raw={},
            stage=str(session.get("stage") or ""),
            intent=str(session.get("intent") or ""),
            temperature=float(session.get("temperature") or 0.0),
            mode=str(session.get("mode") or ""),
            action_type=action_type,
            guard_decision=guard_decision,
            guard_reasons=reasons,
            prompt_version=self.config.prompt_version,
            script_variant=str(session.get("script_variant") or ""),
            now=now,
        )

    def _notify(self, title: str, text: str, level: str = "info") -> None:
        if not self.notifier:
            return
        try:
            self.notifier.send(title, text, level)
        except Exception:
            pass


def _stale_result(
    customer_id: int, decision: DecisionResult, plan: ActionPlan
) -> HandlingResult:
    return HandlingResult(
        "stale", customer_id=customer_id, decision=decision, plan=plan,
        message="判断期间客户又发来新消息，本轮作废",
    )


def _pick_variant(
    variants: Iterable[dict[str, str]],
    customer_text: str,
    session: dict[str, Any],
    guard: Guard,
    materials: list[str] | None = None,
    retrieval_score: float | None = None,
) -> tuple[dict[str, str] | None, GuardResult]:
    best: dict[str, str] | None = None
    best_guard = GuardResult(GUARD_LOW_RISK, ["未生成可用话术"], [])
    for item in variants:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        result = guard.check(
            text,
            customer_text,
            session,
            materials=materials,
            retrieval_score=retrieval_score,
        )
        if best is None or result.severity < best_guard.severity:
            best, best_guard = item, result
        if result.decision == GUARD_PASS:
            return item, result
    return best, best_guard


def _unique_list(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out


def _has_text(row: dict[str, Any]) -> bool:
    body = str(row.get("body") or "").strip()
    if not body:
        return False
    label = NON_TEXT_LABELS.get(str(row.get("msg_type") or ""), "")
    return not (label and body == f"[{label}]")


def _days_since_last_inbound(history: list[dict[str, Any]], now: datetime) -> int:
    for msg in reversed(history):
        if msg.get("direction") == "inbound":
            ts = _parse_dt(msg.get("occurred_at"))
            if ts:
                return max(0, (now - ts).days)
    return 0


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


FILLER_WORDS = {
    "好的", "好", "好嘞", "嗯", "嗯嗯", "哦", "哦哦", "收到", "行", "可以",
    "谢谢", "谢谢你", "多谢", "ok", "okay", "哈哈", "好的谢谢", "知道了",
}


def _is_filler(text: str) -> bool:
    """判断整段是否只有寒暄/确认词（多行都为水话才算）。"""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    if not lines:
        return True
    for line in lines:
        clean = re.sub(r"[\s。，、！!？?~～.]+", "", line).lower()
        if clean and clean not in FILLER_WORDS:
            return False
    return True


def _normalize_name(name: str) -> str:
    return re.sub(r"[\s\-_·.，,。()（）\[\]【】]+", "", (name or "").strip()).lower()


def _similar_name(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) >= 2 and (a in b or b in a):
        return True
    return SequenceMatcher(None, a, b).ratio() >= 0.8
