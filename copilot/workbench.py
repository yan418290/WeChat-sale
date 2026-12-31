"""人工工作台：待确认队列、接管与悬浮助手。

消息只来自人工导入或悬浮窗手动采集，话术只由人工复制后自行发送。
只用标准库 ThreadingHTTPServer，默认绑定 127.0.0.1，避免暴露到公网。
"""

from __future__ import annotations

import base64
import difflib
import json
import re
import shutil
import tempfile
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from .ask_agent import AskAgent
from .channels import build_channels
from .chatscan import (
    message_key,
    normalize_body,
    resolve_capture_times,
    should_skip_conversation,
)
from .config import (
    AGENT_SCENARIOS,
    ASSIST_COLLAPSED_HEIGHT,
    ASSIST_EXPANDED_HEIGHT,
    AgentConfig,
    Config,
    clamp_assist_size,
)
from .extract import ExtractError, ExtractManager
from .importer import Importer, ImporterError
from .knowledge import TOPICS, KnowledgeError, read_file_text, read_url_text
from .models import ACTION_TYPES, CONFIDENCES, INTENTS, MODES, STAGES, IncomingMessage
from .notify import desktop_alert, desktop_confirm
from .orchestration import Orchestrator
from .roleplay import RoleplayError
from .webui import INDEX_HTML as HTML

__all__ = ["Workbench"]


class Workbench:
    def __init__(
        self,
        config: Config,
        orchestrator: Orchestrator,
        host: str = "127.0.0.1",
        port: int = 8787,
        config_path: str | None = None,
        identity_confirm: Callable[[str, str], bool | None] | None = None,
    ):
        self.config = config
        self.orchestrator = orchestrator
        self.host = host
        self.port = port
        self.config_path = config_path
        self._server: ThreadingHTTPServer | None = None
        self.identity_confirm = identity_confirm or desktop_confirm
        self._assist_theme = ""  # 主界面最近一次主题（dark/light），供悬浮窗中转
        # 渠道健康状态只由用户手动「测试连接」更新，读取状态接口时不自动探测窗口
        self._channel_health_cache: dict[str, dict[str, Any]] = {}
        self.ask_agent = AskAgent(self)
        self.extractor = ExtractManager(config, self.store, orchestrator)

    @property
    def store(self):
        return self.orchestrator.store

    # ---------------- 状态 ----------------
    def _session_rows(self, sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        msg_counts = self.store.message_counts()
        rows = []
        for s in sessions:
            recent = self.store.recent_messages(int(s["customer_id"]), 1)
            rows.append(
                {
                    "customer_id": int(s["customer_id"]),
                    "display_name": s.get("display_name") or "",
                    "channel": (s.get("data") or {}).get("last_channel") or s.get("channel"),
                    "account": s.get("account") or (s.get("data") or {}).get("account") or "",
                    "customer_key": s.get("customer_key") or "",
                    "customer_source": s.get("customer_source")
                    or (s.get("data") or {}).get("customer_source")
                    or "",
                    "stage": s.get("stage") or "",
                    "temperature": round(float(s.get("temperature") or 0)),
                    "mode": s.get("mode") or "",
                    "intent": s.get("intent") or "",
                    "takeover": bool(s.get("takeover")),
                    "won": bool(s.get("won")),
                    "lost": bool(s.get("lost")),
                    "deal_amount": float(s.get("deal_amount") or 0),
                    "deal_date": s.get("deal_date") or "",
                    "lost_reason": s.get("lost_reason") or "",
                    "script_variant": s.get("script_variant") or "",
                    "pending_human": bool(s.get("pending_human")),
                    "next_followup": s.get("next_followup") or "",
                    "last_inbound_at": s.get("last_inbound_at") or "",
                    "messages": int(msg_counts.get(int(s["customer_id"]), 0)),
                    "last_message": (recent[-1]["body"][:80] if recent else ""),
                }
            )
        return rows

    def search_sessions(self, query: str) -> dict[str, Any]:
        """按名称 / 阶段 / 客户键在全量客户里搜索（状态接口只带前 50 位）。"""
        q = _str(query).lower()
        hits: list[dict[str, Any]] = []
        for s in self.store.list_sessions(include_won=True):
            if q and q not in (
                f"{s.get('display_name') or ''} {s.get('stage') or ''} "
                f"{s.get('customer_key') or ''} {s.get('account') or ''}"
            ).lower():
                continue
            hits.append(s)
            if len(hits) >= 200:
                break
        return {"sessions": self._session_rows(hits), "total": len(hits)}

    def today_view(self, now: datetime | None = None) -> dict[str, Any]:
        """AG 今日待办：今日到期/已逾期任务、今日该跟进客户与待确认数。"""
        now = now or datetime.now()
        today = now.date()
        tasks: list[dict[str, Any]] = []
        overdue = 0
        for task in self.store.list_tasks():
            due = _due_day(task.get("due_at"))
            if due is None:
                tasks.append(dict(task, overdue=False))
            elif due < today:
                overdue += 1
                tasks.append(dict(task, overdue=True))
            elif due == today:
                tasks.append(dict(task, overdue=False))
        followups: list[dict[str, Any]] = []
        for s in self.store.list_sessions(include_won=False):
            due = _due_day(s.get("next_followup"))
            if due is not None and due <= today:
                followups.append(
                    {
                        "customer_id": int(s["customer_id"]),
                        "display_name": s.get("display_name") or "",
                        "stage": s.get("stage") or "",
                        "next_followup": s.get("next_followup") or "",
                        "overdue": due < today,
                    }
                )
        followups.sort(key=lambda x: x.get("next_followup") or "")
        return {
            "date": today.isoformat(),
            "tasks": tasks[:50],
            "task_total": len(tasks),
            "overdue": overdue,
            "followups": followups[:20],
            "followup_total": len(followups),
            "pending": self.store.pending_count(),
        }

    def objection_library(self, limit: int = 30) -> list[dict[str, Any]]:
        """AE 异议库：统计客户异议出现次数与成交转化，并附话术库应对素材。"""
        library = self.orchestrator.scripts.library
        rows: list[dict[str, Any]] = []
        for row in self.store.objection_stats(limit):
            count = int(row.get("count") or 0)
            won = int(row.get("won") or 0)
            snippets = library.select(
                [str(row.get("objection") or "")], "跟进", "需求确认", limit=2
            )
            rows.append(
                {
                    "objection": row.get("objection") or "",
                    "count": count,
                    "won": won,
                    "rate": round(won / count * 100, 1) if count else 0.0,
                    "snippets": [
                        {
                            "file": s.get("file") or "",
                            "heading": s.get("heading") or "",
                            "body": (s.get("body") or "")[:300],
                        }
                        for s in snippets
                    ],
                }
            )
        return rows

    def state(self) -> dict[str, Any]:
        all_sessions = self.store.list_sessions(include_won=True)
        account_by_cid = {
            int(s["customer_id"]): (s.get("account") or (s.get("data") or {}).get("account") or "")
            for s in all_sessions
        }
        imports = []
        for rec in self.store.list_imports("pending")[:50]:
            summary = rec.get("summary") or {}
            imports.append(
                {
                    "id": rec["id"],
                    "name": rec.get("name") or "",
                    "channel": rec.get("channel") or "",
                    "account": rec.get("account") or "",
                    "source": rec.get("source") or "",
                    "customer_source": rec.get("customer_source") or "",
                    "messages": rec.get("messages") or 0,
                    "created_at": rec.get("created_at") or "",
                    "stage": summary.get("stage") or "",
                    "intent": summary.get("intent") or "",
                    "temperature": round(float(summary.get("temperature") or 0)),
                }
            )
        knowledge = []
        for rec in self.store.list_knowledge("pending")[:50]:
            knowledge.append(
                {
                    "id": rec["id"],
                    "topic": rec.get("topic") or "",
                    "title": rec.get("title") or "",
                    "body": (rec.get("body") or "")[:200],
                    "source": rec.get("source") or "",
                }
            )
        pending = self.store.list_pending()
        sessions_by_cid = {int(s["customer_id"]): s for s in all_sessions}
        for item in pending:
            s = sessions_by_cid.get(int(item.get("customer_id") or 0)) or {}
            item["account"] = s.get("account") or ""
            item["channel"] = item.get("channel") or s.get("channel") or ""
        tasks = []
        for rec in self.store.list_tasks()[:50]:
            task = dict(rec)
            s = sessions_by_cid.get(int(task.get("customer_id") or 0)) or {}
            task["account"] = s.get("account") or ""
            task["customer_name"] = s.get("display_name") or ""
            tasks.append(task)
        accounts = sorted({a for a in account_by_cid.values() if a})
        with_account = [s for s in all_sessions if s.get("account")]
        return {
            "stats": self.orchestrator.stats(),
            "today": self.today_view(),
            "pending": pending,
            "imports": imports,
            "accounts": accounts,
            "accounts_with_data": len(with_account),
            "knowledge": knowledge,
            "customer_sources": self.store.list_customer_sources(),
            "roleplay": self.orchestrator.roleplay.view(),
            "tasks": tasks,
            "sessions": self._session_rows(all_sessions[:50]),
            "customers": self._session_rows(all_sessions),
            "session_total": len(all_sessions),
            "extract_runs": self.store.list_extract_runs(limit=10),
            "stages": STAGES,
            "intents": INTENTS,
            "confidences": CONFIDENCES,
            "modes": MODES,
            "action_types": ACTION_TYPES,
            "demo": bool(self.config.models.use_fake),
            "llm": self.llm_status(),
            "channel_health": {
                name: dict(item) for name, item in self._channel_health_cache.items()
            },
        }

    def assist_quick(self) -> dict[str, Any]:
        """悬浮窗折叠态速览：只读取待确认队列，不做全量状态聚合与任何探测。"""
        rows: list[dict[str, Any]] = []
        for item in self.store.list_pending():
            cid = int(item.get("customer_id") or 0)
            session = self.store.get_session(cid) if cid else None
            name = str((session or {}).get("display_name") or item.get("customer_name") or "")
            rows.append(
                {
                    "id": item.get("id"),
                    "customer_id": cid,
                    "customer_name": name,
                    "name": name,
                }
            )
        return {"pending": rows}

    def llm_status(self) -> dict[str, Any]:
        """当前实际生效的模型通道：名字 + 是否回退到 Fake + 回退原因。"""
        provider = self.orchestrator.provider
        name = str(getattr(provider, "name", type(provider).__name__))
        reason = str(getattr(provider, "fallback_reason", "") or "")
        fake = name == "fake"
        if fake and not reason:
            reason = "配置 models.use_fake=true（演示模式）"
        return {
            "provider": name,
            "fake": fake,
            "fallback_reason": reason,
            "model": "" if fake else str(self.config.models.judge_model or ""),
        }

    # ---------------- 会话详情 ----------------
    def session_detail(self, customer_id: int) -> dict[str, Any] | None:
        session = self.store.get_session(int(customer_id))
        if not session:
            return None
        session["customer_id"] = int(customer_id)
        session["temperature"] = round(float(session.get("temperature") or 0))
        if not session.get("channel"):
            session["channel"] = (session.get("data") or {}).get("last_channel") or ""
        messages = self.store.recent_messages(int(customer_id), 200)
        # 采集是整屏落库，插入顺序未必等于消息在微信里的先后，按发生时间排一次
        messages.sort(
            key=lambda m: (
                str(m.get("occurred_at") or m.get("created_at") or ""),
                int(m.get("id") or 0),
            )
        )
        tasks = [
            t for t in self.store.list_tasks()
            if int(t.get("customer_id") or 0) == int(customer_id)
        ]
        return {"session": session, "messages": messages, "tasks": tasks}

    # ---------------- 设置 ----------------
    def settings_view(self) -> dict[str, Any]:
        c = self.config
        return {
            "models": {
                "base_url": c.models.base_url,
                "api_key_set": bool(c.models.api_key),
                "judge_model": c.models.judge_model,
                "writer_model": c.models.writer_model,
                "timeout": c.models.timeout,
                "use_fake": bool(c.models.use_fake),
            },
            # 业务画像只暴露 5 类自由输入，其余字段留给配置文件与内部策略
            "business": {
                "brand": c.business.brand,
                "offer": c.business.offer or "、".join(c.business.products),
                "icp": c.business.icp,
                "price_policy": c.business.price_policy,
                "extra": c.business.extra,
            },
            "send": {
                "debounce_seconds": c.send.debounce_seconds,
                "max_touch_24h": c.send.max_touch_24h,
            },
            "notify": {
                "webhook_url": c.notify.webhook_url,
                "dry_run": bool(c.notify.dry_run),
            },
            "thresholds": {
                "base_temp": c.thresholds.base_temp,
                "sales_temp": c.thresholds.sales_temp,
                "closing_temp": c.thresholds.closing_temp,
            },
            "channels": {
                "wecom": {
                    "backend": c.wecom.backend,
                    "window_class": c.wecom.window_class,
                    "window_title_hint": c.wecom.window_title_hint,
                    "verify_mode": c.wecom.verify_mode,
                    "ocr_min_confidence": c.wecom.ocr_min_confidence,
                },
                "wechat": {
                    "backend": c.wechat.backend,
                    "watch_sessions": list(c.wechat.watch_sessions),
                },
            },
            "assist": {
                "enabled": bool(c.assist.enabled),
                "channel": c.assist.channel,
                "close_action": c.assist.close_action,
                "width": c.assist.width,
                "height": c.assist.height,
            },
            "agent": self.agent_config_view(),
        }

    # ---------------- 客户来源字典 ----------------
    def save_customer_source(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = _str(payload.get("name")).strip()
        if not name:
            return {"ok": False, "error": "来源名称不能为空"}
        try:
            items = self.store.save_customer_source(
                name,
                _str(payload.get("note")),
                old_name=_str(payload.get("old_name")),
            )
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "customer_sources": items}

    def delete_customer_source(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = _str(payload.get("name")).strip()
        if not name:
            return {"ok": False, "error": "来源名称不能为空"}
        items = self.store.delete_customer_source(name)
        return {"ok": True, "customer_sources": items}

    # ---------------- 智能体 ----------------
    def _save_agent_fields(self, agent: Any, payload: dict[str, Any]) -> None:
        for key in ("name", "scenario", "role", "goals", "style", "rules", "avoid"):
            if key in payload:
                setattr(agent, key, _str(payload.get(key)))
        if not _str(getattr(agent, "scenario", "")).strip():
            agent.scenario = "通用"
        if "enabled" in payload:
            agent.enabled = _bool(payload.get("enabled"))
        if "auto_learn" in payload:
            agent.auto_learn = _bool(payload.get("auto_learn"))
        if "max_items" in payload:
            agent.max_items = max(1, _int(payload.get("max_items"), agent.max_items))

    def agent_config_view(self, agent_id: str = "") -> dict[str, Any]:
        return self.orchestrator.agent.profile(agent_id)

    def agent_configs_view(self) -> list[dict[str, Any]]:
        return self.orchestrator.agent.profiles()

    def agent_view(self, agent_id: str = "") -> dict[str, Any]:
        agents = self.orchestrator.agent.profiles()
        current = agent_id or _str(self.store.get_flag("agent_current")) or ""
        if current and not any(a["id"] == current for a in agents):
            current = ""
        if not current and agents:
            current = agents[0]["id"]
        return {
            "agent": next((a for a in agents if a["id"] == current), agents[0] if agents else {}),
            "agents": agents,
            "items": (
                self.orchestrator.agent.items(limit=200, agent_id=current)
                if current
                else self.orchestrator.agent.items(limit=200)
            ),
            "stats": self.orchestrator.agent.stats(current),
            "scenarios": list(AGENT_SCENARIOS),
        }

    def agent_select(self, payload: dict[str, Any]) -> dict[str, Any]:
        agent_id = _str(payload.get("agent_id")) or _str(payload.get("id"))
        agents = self.orchestrator.agent.profiles()
        if agent_id and not any(a["id"] == agent_id for a in agents):
            return {"ok": False, "error": "智能体不存在"}
        self.store.set_flag("agent_current", agent_id)
        return {"ok": True, **self.agent_view(agent_id)}

    def agent_save(self, payload: dict[str, Any]) -> dict[str, Any]:
        agents = self.config.ensure_agents()
        agent_id = _str(payload.get("agent_id")) or _str(payload.get("id"))
        target = next((a for a in agents if a.id == agent_id), None)
        if target is None:
            # 新增智能体
            used = {a.id for a in agents}
            idx = 1
            while f"agent-{idx}" in used:
                idx += 1
            target = AgentConfig(
                id=f"agent-{idx}",
                name=_str(payload.get("name")).strip() or "新智能体",
            )
            agents.append(target)
        self._save_agent_fields(target, payload)
        self.config.agent = agents[0]
        if self.config_path:
            self.config.save(self.config_path)
        self.store.set_flag("agent_current", target.id)
        return {"ok": True, **self.agent_view(target.id)}

    def agent_delete(self, payload: dict[str, Any]) -> dict[str, Any]:
        agents = self.config.ensure_agents()
        agent_id = _str(payload.get("agent_id")) or _str(payload.get("id"))
        target = next((a for a in agents if a.id == agent_id), None)
        if target is None:
            return {"ok": False, "error": "智能体不存在"}
        if len(agents) <= 1:
            return {"ok": False, "error": "至少保留一个智能体"}
        self.config.agents = [a for a in agents if a.id != agent_id]
        self.config.agent = self.config.agents[0]
        if self.config_path:
            self.config.save(self.config_path)
        if _str(self.store.get_flag("agent_current")) == agent_id:
            self.store.set_flag("agent_current", self.config.agents[0].id)
        return {"ok": True, **self.agent_view(self.config.agents[0].id)}

    def agent_feed(self, payload: dict[str, Any]) -> dict[str, Any]:
        """投喂内容 → 蒸馏成打法条目；可同时写入知识库。"""
        text = _str(payload.get("text")) or _str(payload.get("body"))
        if not text.strip():
            return {"ok": False, "error": "投喂内容不能为空"}
        agent_id = _str(payload.get("agent_id"))
        result = self.orchestrator.agent.feed(
            text, source=_str(payload.get("source")) or "manual", agent_id=agent_id
        )
        if result.get("error"):
            return {"ok": False, "error": result["error"]}
        if _bool(payload.get("to_knowledge")):
            try:
                self.orchestrator.knowledge.preview_text(
                    text,
                    source="智能体投喂",
                    confirm=True,
                    topic=_str(payload.get("topic")),
                    origin="feed",
                )
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, **result, **self.agent_view(agent_id)}

    def agent_add(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = _str(payload.get("body")) or _str(payload.get("text"))
        if not body.strip():
            return {"ok": False, "error": "打法内容不能为空"}
        agent_id = _str(payload.get("agent_id"))
        item_id = self.orchestrator.agent.add(
            body,
            kind=_str(payload.get("kind")) or "rule",
            topic=_str(payload.get("topic")),
            source=_str(payload.get("source")) or "manual",
            agent_id=agent_id,
        )
        return {"ok": True, "id": item_id, **self.agent_view(agent_id)}

    def agent_disable(self, payload: dict[str, Any]) -> dict[str, Any]:
        item_id = int(payload.get("id") or 0)
        status = _str(payload.get("status")) or "disabled"
        if not item_id:
            return {"ok": False, "error": "id 必填"}
        ok = self.orchestrator.agent.disable(item_id, status=status)
        return {"ok": ok, **self.agent_view(_str(payload.get("agent_id")))}

    # ---------------- 知识库（投喂与沉淀 / AI 自动沉淀） ----------------
    def knowledge_view(self) -> dict[str, Any]:
        feed_rows = self.store.list_knowledge("", origin="feed")
        auto_rows = self.store.list_knowledge("", origin="ai")
        return {
            "ok": True,
            "feed": feed_rows[:200],
            "auto": auto_rows[:300],
            "pending": [r for r in auto_rows if r.get("status") == "pending"][:100],
            "playbook": self.orchestrator.agent.items(limit=300),
            "agents": self.orchestrator.agent.profiles(),
            "topics": list(TOPICS),
        }

    def knowledge_feed(self, payload: dict[str, Any]) -> dict[str, Any]:
        """主动投喂：文本 / 文件 / 链接 → 写入知识库（origin=feed）并沉淀为打法。"""
        kind = _str(payload.get("kind")).lower()
        topic = _str(payload.get("topic"))
        if topic not in TOPICS:
            topic = ""
        agent_id = _str(payload.get("agent_id"))
        url = _str(payload.get("url")).strip()
        filename = _str(payload.get("filename")).strip()
        raw = _str(payload.get("file")) or _str(payload.get("content"))
        text = _str(payload.get("text"))
        tmp_dir: Path | None = None
        try:
            if kind == "url" or (not kind and url):
                if not url:
                    return {"ok": False, "error": "请输入要投喂的链接"}
                extracted = read_url_text(url)
                source = url
            elif kind == "file" or (not kind and raw and filename):
                if not raw:
                    return {"ok": False, "error": "未收到文件内容"}
                if "," in raw[:200]:
                    raw = raw.split(",", 1)[1]
                try:
                    blob = base64.b64decode(raw)
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": f"文件数据解析失败：{exc}"}
                if not blob:
                    return {"ok": False, "error": "文件内容为空"}
                filename = filename or "upload.txt"
                suffix = Path(filename).suffix.lower() or ".txt"
                if suffix == ".txt" and not Path(filename).suffix:
                    # 无后缀文本文件
                    extracted = blob.decode("utf-8", errors="replace")
                else:
                    tmp_dir = Path(tempfile.mkdtemp(prefix="copilot-feed-"))
                    tmp = tmp_dir / f"upload{suffix}"
                    tmp.write_bytes(blob)
                    try:
                        extracted = read_file_text(tmp)
                    except KnowledgeError as exc:
                        return {"ok": False, "error": str(exc)}
                source = filename
            else:
                if not text.strip():
                    return {"ok": False, "error": "投喂内容不能为空"}
                extracted = text
                source = "手动投喂"
            extracted = (extracted or "").strip()
            if not extracted:
                return {"ok": False, "error": "投喂内容为空"}
            try:
                res = self.orchestrator.knowledge.preview_text(
                    extracted,
                    source=source,
                    confirm=True,
                    topic=topic,
                    origin="feed",
                )
            except KnowledgeError as exc:
                return {"ok": False, "error": str(exc)}
            learned = 0
            if _bool(payload.get("distill", True)):
                try:
                    learned = int(
                        self.orchestrator.agent.feed(
                            extracted[:8000], source="投喂", agent_id=agent_id
                        ).get("added")
                        or 0
                    )
                except Exception:  # noqa: BLE001
                    learned = 0
            if res.get("status") == "duplicate" and not learned:
                return {
                    "ok": False,
                    "error": "内容已存在于知识库中，未重复添加",
                    **self.knowledge_view(),
                }
            return {"ok": True, "result": res, "learned": learned, **self.knowledge_view()}
        finally:
            if tmp_dir is not None:
                shutil.rmtree(tmp_dir, ignore_errors=True)

    def knowledge_delete(self, knowledge_id: int) -> dict[str, Any]:
        ok = self.orchestrator.knowledge.delete(int(knowledge_id))
        return {"ok": ok, **self.knowledge_view()}

    # ---------------- 客户雷达：全维度编辑 ----------------
    _SESSION_EDITABLE = {
        "display_name",
        "channel",
        "account",
        "customer_key",
        "customer_source",
        "stage",
        "temperature",
        "mode",
        "intent",
        "confidence",
        "pending_human",
        "takeover",
        "won",
        "lost",
        "deal_amount",
        "deal_date",
        "lost_reason",
        "script_variant",
        "next_followup",
        "action_type",
        "objections",
        "gaps",
        "four_questions",
        "decision_chain",
        "last_quote",
        "data",
    }
    _SESSION_JSON_KEYS = {
        "objections",
        "gaps",
        "four_questions",
        "decision_chain",
        "last_quote",
        "data",
    }

    def session_update(self, customer_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        cid = int(customer_id)
        session = self.store.get_session(cid)
        if not session:
            return {"ok": False, "error": "客户不存在"}
        fields: dict[str, Any] = {}
        for key in self._SESSION_EDITABLE:
            if key not in payload:
                continue
            value = payload.get(key)
            if key == "temperature":
                value = max(0, min(100, _int(value, 0)))
            elif key == "deal_amount":
                value = max(0.0, _float(value, 0.0))
            elif key in ("pending_human", "takeover", "won", "lost"):
                value = _bool(value)
            elif key in self._SESSION_JSON_KEYS:
                if isinstance(value, str):
                    try:
                        parsed = json.loads(value) if value.strip() else {}
                    except json.JSONDecodeError:
                        parsed = {}
                    value = parsed
                value = value if isinstance(value, (dict, list)) else {}
            else:
                value = _str(value)
            fields[key] = value
        if not fields:
            return {"ok": False, "error": "没有可更新的字段"}
        old_channel = str(session.get("channel") or "")
        old_account = str(session.get("account") or "")
        old_key = str(session.get("customer_key") or "")
        self.store.update_session(cid, **fields)
        # 账号 / 渠道 / 客户标识被人工改写时，同步客户映射，避免后续导入按旧映射串号
        new_channel = str(fields.get("channel", old_channel))
        new_account = str(fields.get("account", old_account))
        new_key = str(fields.get("customer_key", old_key))
        new_name = str(fields.get("display_name", session.get("display_name") or ""))
        if (old_channel, old_account, old_key) != (new_channel, new_account, new_key):
            self.store.conn.execute(
                "DELETE FROM customer_map WHERE channel=? AND account=? AND customer_key=? AND customer_id=?",
                (old_channel, old_account, old_key, cid),
            )
            self.store.conn.commit()
        if new_key:
            self.store.upsert_mapping(
                new_channel,
                new_key,
                cid,
                display_name=new_name,
                confirmed=True,
                match_basis="人工编辑客户资料",
                account=new_account,
            )
        detail = self.session_detail(cid) or {}
        return {"ok": True, **detail}

    def session_delete(self, customer_id: int) -> dict[str, Any]:
        """删除客户及其所有关联信息（本库 + narad 长期库）。"""
        cid = int(customer_id)
        if not self.store.get_session(cid):
            return {"ok": False, "error": "客户不存在"}
        try:
            self.orchestrator.narad.delete_contact(cid)
        except Exception:  # noqa: BLE001 - narad 清理失败不阻断本库删除
            pass
        self.store.delete_customer(cid)
        return {"ok": True, "customer_id": cid}

    def message_update(self, message_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        """人工编辑单条会话消息正文。"""
        mid = int(message_id)
        body = _str(payload.get("body")).strip()
        if not body:
            return {"ok": False, "error": "消息内容不能为空"}
        if not self.store.update_message_body(mid, body):
            return {"ok": False, "error": "消息不存在"}
        return {"ok": True, "message_id": mid, "body": body}

    def message_delete(self, message_id: int) -> dict[str, Any]:
        """删除单条会话消息。"""
        mid = int(message_id)
        if not self.store.delete_message(mid):
            return {"ok": False, "error": "消息不存在"}
        return {"ok": True, "message_id": mid}

    # ---------------- 客户分析 ----------------
    @staticmethod
    def _slim_analysis(result: dict[str, Any]) -> dict[str, Any]:
        """去掉原始对话串，页面用会话详情看消息，这里只回统计与结论。"""
        out = dict(result or {})
        pack = out.get("pack")
        if isinstance(pack, dict):
            out["pack"] = {
                k: v for k, v in pack.items() if k not in ("transcript", "compressed_head")
            }
        return out

    def analysis_view(self, customer_id: int) -> dict[str, Any]:
        cid = int(customer_id)
        session = self.store.get_session(cid)
        if not session:
            return {"ok": False, "error": "客户不存在"}
        result = self.orchestrator.customer_analysis(cid)
        result = self._slim_analysis(result)
        result["ok"] = True
        result["customer_id"] = cid
        result["account"] = session.get("account") or (session.get("data") or {}).get("account") or ""
        return result

    def analysis_refresh(self, customer_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        cid = int(customer_id)
        if not self.store.get_session(cid):
            return {"ok": False, "error": "客户不存在"}
        note = _str(payload.get("note"))
        if note.strip():
            res = self.orchestrator.add_customer_note(cid, note)
            if not res.get("ok"):
                return res
            reason = "note"
        else:
            reason = _str(payload.get("reason")) or "manual"
            res = self.orchestrator.refresh_analysis(cid, reason=reason)
        out = self.analysis_view(cid)
        out["reason"] = res.get("reason") or reason
        out["notes"] = self.store.list_notes(cid)
        out["added_note"] = bool(note.strip())
        return out

    def delete_note(self, note_id: int) -> dict[str, Any]:
        return {"ok": self.store.delete_note(int(note_id)), "note_id": int(note_id)}

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        c = self.config

        models = payload.get("models")
        if isinstance(models, dict):
            if "base_url" in models:
                c.models.base_url = _str(models.get("base_url"))
            api_key = _str(models.get("api_key"))
            if api_key and api_key != "***" and api_key != "已保存":
                c.models.api_key = api_key
            if "judge_model" in models:
                c.models.judge_model = _str(models.get("judge_model"))
            if "writer_model" in models:
                c.models.writer_model = _str(models.get("writer_model"))
            if "timeout" in models:
                c.models.timeout = _int(models.get("timeout"), c.models.timeout)
            if "use_fake" in models:
                c.models.use_fake = _bool(models.get("use_fake"))

        business = payload.get("business")
        if isinstance(business, dict):
            # 业务画像五类（设置页只暴露这些）
            if "brand" in business:
                c.business.brand = _str(business.get("brand"))
            if "offer" in business:
                offer = _str(business.get("offer"))
                c.business.offer = offer
                # products 仍被内部策略与提示词使用，从「产品和服务」同步拆分
                c.business.products = [
                    p.strip() for p in re.split(r"[、,，;；\n]+", offer) if p.strip()
                ]
            if "extra" in business:
                c.business.extra = _str(business.get("extra"))
            if "business_type" in business:
                c.business.business_type = _str(business.get("business_type"))
            if "products" in business:
                c.business.products = _list(business.get("products"))
            if "sources" in business:
                c.business.sources = _list(business.get("sources"))
            if "icp" in business:
                c.business.icp = _str(business.get("icp"))
            if "price_policy" in business:
                c.business.price_policy = _str(business.get("price_policy"))
            if "bottom_line" in business:
                c.business.bottom_line = _str(business.get("bottom_line"))
            if "levers" in business:
                c.business.levers = _str(business.get("levers"))
            if "batna" in business:
                c.business.batna = _str(business.get("batna"))
            if "payment_terms" in business:
                c.business.payment_terms = _str(business.get("payment_terms"))
            if "moq" in business:
                c.business.moq = _str(business.get("moq"))
            if "lead_time" in business:
                c.business.lead_time = _str(business.get("lead_time"))
            if "persona" in business:
                c.business.persona = _str(business.get("persona"))
            if "quote_prerequisites" in business:
                c.business.quote_prerequisites = _list(business.get("quote_prerequisites"))

        send = payload.get("send")
        if isinstance(send, dict):
            if "debounce_seconds" in send:
                c.send.debounce_seconds = _int(send.get("debounce_seconds"), c.send.debounce_seconds)
            if "max_touch_24h" in send:
                c.send.max_touch_24h = _int(send.get("max_touch_24h"), c.send.max_touch_24h)

        notify = payload.get("notify")
        if isinstance(notify, dict):
            if "webhook_url" in notify:
                c.notify.webhook_url = _str(notify.get("webhook_url"))
            if "dry_run" in notify:
                c.notify.dry_run = _bool(notify.get("dry_run"))

        thresholds = payload.get("thresholds")
        if isinstance(thresholds, dict):
            if "base_temp" in thresholds:
                c.thresholds.base_temp = _float(thresholds.get("base_temp"), c.thresholds.base_temp)
            if "sales_temp" in thresholds:
                c.thresholds.sales_temp = _float(thresholds.get("sales_temp"), c.thresholds.sales_temp)
            if "closing_temp" in thresholds:
                c.thresholds.closing_temp = _float(thresholds.get("closing_temp"), c.thresholds.closing_temp)

        channels = payload.get("channels")
        if isinstance(channels, dict):
            wecom = channels.get("wecom")
            if isinstance(wecom, dict):
                if "backend" in wecom:
                    backend = _str(wecom.get("backend"))
                    if backend in ("auto", "filebridge"):
                        c.wecom.backend = backend
                for key in ("window_class", "window_title_hint", "verify_mode"):
                    if key in wecom:
                        setattr(c.wecom, key, _str(wecom.get(key)) or getattr(c.wecom, key))
                if "ocr_min_confidence" in wecom:
                    c.wecom.ocr_min_confidence = _float(
                        wecom.get("ocr_min_confidence"), c.wecom.ocr_min_confidence
                    )
            wechat = channels.get("wechat")
            if isinstance(wechat, dict):
                if "backend" in wechat:
                    backend = _str(wechat.get("backend"))
                    if backend in ("auto", "wxauto", "ocr", "filebridge"):
                        c.wechat.backend = backend
                if "watch_sessions" in wechat:
                    c.wechat.watch_sessions = _list(wechat.get("watch_sessions"))

        agent = payload.get("agent")
        if isinstance(agent, dict):
            for key in ("name", "role", "goals", "style", "rules", "avoid"):
                if key in agent:
                    setattr(c.agent, key, _str(agent.get(key)))
            if "enabled" in agent:
                c.agent.enabled = _bool(agent.get("enabled"))
            if "auto_learn" in agent:
                c.agent.auto_learn = _bool(agent.get("auto_learn"))
            if "max_items" in agent:
                c.agent.max_items = max(1, _int(agent.get("max_items"), c.agent.max_items))

        assist = payload.get("assist")
        if isinstance(assist, dict):
            if "enabled" in assist:
                c.assist.enabled = _bool(assist.get("enabled"))
            channel = _str(assist.get("channel"))
            if channel in ("wecom", "wechat"):
                c.assist.channel = channel
            close_action = _str(assist.get("close_action")).strip().lower()
            if close_action in ("tray", "exit"):
                c.assist.close_action = close_action

        c.ensure_dirs()
        if self.config_path:
            c.save(self.config_path)
        applied = False
        try:
            from .assist_window import apply_visibility

            applied = bool(apply_visibility(bool(c.assist.enabled)))
        except Exception:  # noqa: BLE001
            applied = False
        # 渠道配置变更后立即生效，无需重启；热重载失败不应让整次保存被判为失败
        try:
            self.orchestrator.channels = {adapter.name: adapter for adapter in build_channels(c)}
            self.orchestrator.reload_provider()
        except Exception:  # noqa: BLE001
            pass
        view = self.settings_view()
        view["assist"]["applied"] = applied
        return view

    # ---------------- 存量导入 ----------------
    def _importer(self) -> Importer:
        return Importer(self.config, store=self.store, provider=self.orchestrator.provider)

    def import_text(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = _str(payload.get("name")) or "导入客户"
        transcript = _str(payload.get("transcript"))
        if not transcript.strip():
            raise ImporterError("聊天记录不能为空")
        result = self._importer().import_text(
            name,
            transcript,
            channel=_str(payload.get("channel")),
            source=_str(payload.get("source")) or "工作台粘贴",
            customer_source=_str(payload.get("customer_source")),
        )
        return {"ok": True, "import": result}

    def import_image(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw = _str(payload.get("image"))
        if not raw:
            raise ImporterError("未收到图片数据")
        if "," in raw[:200]:
            raw = raw.split(",", 1)[1]
        try:
            blob = base64.b64decode(raw)
        except Exception as exc:  # noqa: BLE001
            raise ImporterError("图片数据解析失败") from exc
        if not blob:
            raise ImporterError("图片内容为空")
        suffix = Path(_str(payload.get("filename")) or "shot.png").suffix or ".png"
        name = _str(payload.get("name")) or "截图导入"
        tmp_dir = Path(tempfile.mkdtemp(prefix="copilot-shot-"))
        tmp = tmp_dir / f"shot{suffix}"
        tmp.write_bytes(blob)
        try:
            result = self._importer().import_file(
                name,
                tmp,
                confirm=False,
                channel=_str(payload.get("channel")),
                source="截图导入",
                customer_source=_str(payload.get("customer_source")),
            )
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return {"ok": True, "import": result}

    # ---------------- 本机一键导入 ----------------
    def extract_info(self, payload: dict[str, Any]) -> dict[str, Any]:
        refresh = bool(payload.get("refresh"))
        return self.extractor.info(refresh=refresh)

    def extract_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        channel = _str(payload.get("channel"))
        account = _str(payload.get("account"))
        mode = _str(payload.get("mode")) or "full"
        added_since = _str(payload.get("added_since"))
        return self.extractor.run(channel, account, mode, added_since=added_since or None)

    # ---------------- 渠道连通性 ----------------
    def test_channel(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = _str(payload.get("channel"))
        adapter = self.orchestrator.channels.get(name)
        if adapter is None:
            return {"ok": False, "channel": name, "detail": "未注册该渠道"}
        if hasattr(adapter, "selftest"):
            ok, detail = adapter.selftest()
        else:
            ok = adapter.healthy()
            detail = "文件桥可用" if ok else "文件桥不可用"
        backend = str(getattr(adapter, "backend", type(adapter).__name__))
        self._channel_health_cache[name] = {
            "backend": backend,
            "detail": str(detail or ""),
            "healthy": bool(ok),
        }
        return {
            "ok": bool(ok),
            "channel": name,
            "backend": backend,
            "detail": detail,
        }

    # ---------------- 悬浮助手 ----------------
    def assist_settings(self) -> dict[str, Any]:
        a = self.config.assist
        visible = None
        try:
            from .assist_window import current_visibility

            visible = current_visibility()
        except Exception:  # noqa: BLE001
            visible = None
        return {
            "ok": True,
            "enabled": bool(a.enabled),
            "visible": visible,
            "channel": a.channel,
            "x": a.x,
            "y": a.y,
            "width": a.width,
            "height": a.height,
            "collapsed_height": ASSIST_COLLAPSED_HEIGHT,
            "expanded_height": ASSIST_EXPANDED_HEIGHT,
        }

    def update_assist_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        a = self.config.assist
        if "enabled" in payload:
            a.enabled = _bool(payload.get("enabled"))
        channel = _str(payload.get("channel"))
        if channel in ("wecom", "wechat"):
            a.channel = channel
        for key in ("x", "y", "width"):
            if key in payload:
                setattr(a, key, _int(payload.get(key), getattr(a, key)))
        # 高度只在悬浮窗内按折叠/展开态临时变化，不作为持久配置写回
        a.height = ASSIST_COLLAPSED_HEIGHT
        a.width, a.height = clamp_assist_size(a.width, a.height)
        if self.config_path:
            self.config.save(self.config_path)
        applied = False
        try:
            from .assist_window import apply_visibility

            applied = bool(apply_visibility(bool(a.enabled)))
        except Exception:  # noqa: BLE001
            applied = False
        out = self.assist_settings()
        out["applied"] = applied or out.get("visible") is None
        return out

    def assist_theme_get(self) -> dict[str, Any]:
        """悬浮窗轮询用：返回主界面当前主题；未上报过时为空串。"""
        theme = self._assist_theme
        return {"theme": theme if theme in ("dark", "light") else ""}

    def assist_theme_set(self, payload: dict[str, Any]) -> dict[str, Any]:
        """主界面切换主题时上报；空串表示清除（回到悬浮窗自身默认）。"""
        theme = _str(payload.get("theme"))
        self._assist_theme = theme if theme in ("dark", "light") else ""
        return self.assist_theme_get()

    def _assist_fail(self, message: str, title: str = "采集失败") -> dict[str, Any]:
        """采集/生成失败：弹出原生提示，并返回错误结构给悬浮窗。"""
        try:
            desktop_alert(title, message)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "error": message}

    def _capture_screen(self, channel: str) -> tuple[list[dict[str, str]], str, dict[str, Any] | None]:
        """抓当前聊天窗口并整理成待比对的消息项；失败时第三项为错误返回结构。"""
        if not self.config.assist.enabled:
            return [], "", {"ok": False, "error": "悬浮窗已关闭，请先在主界面开启 AI 悬浮助手"}
        if channel not in ("wecom", "wechat"):
            return [], "", self._assist_fail("不支持的采集渠道")
        adapter = self.orchestrator.channels.get(channel)
        if adapter is None or not hasattr(adapter, "capture_current"):
            return [], "", self._assist_fail("该渠道暂不支持采集，请检查渠道配置")
        captured = adapter.capture_current()
        if not captured.get("ok"):
            return [], "", self._assist_fail(captured.get("error") or "采集失败")

        conversation = _str(captured.get("conversation"))
        if not conversation:
            return [], "", self._assist_fail("未能识别当前会话名称，请确认已打开客户聊天窗口")
        if captured.get("is_group") or should_skip_conversation(conversation):
            return [], conversation, self._assist_fail(
                f"「{conversation}」是群聊或系统会话（文件传输助手/公众号/服务通知等），不采集话术",
                title="不支持采集",
            )
        items: list[dict[str, str]] = []
        for item in captured.get("messages") or []:
            text = normalize_body(item.get("text"))
            if not text:
                continue
            side = "out" if str(item.get("side") or "") == "out" else "in"
            items.append({
                "direction": "outbound" if side == "out" else "inbound",
                "text": text,
                "sender": normalize_body(item.get("sender")),
                "time": _str(item.get("time")),
            })
        if not items:
            return [], conversation, self._assist_fail("未采集到任何消息，请确认客户聊天窗口已打开且可见")
        return items, conversation, None

    def _sync_captured(
        self, cid: int, channel: str, conversation: str, captured_items: list[dict[str, str]]
    ) -> tuple[int, int, int]:
        """把整屏采集结果与已有消息对齐：纠正识别错误、只插入未入库的新消息。"""
        store = self.orchestrator.store
        # 判重只对照「本屏最早时间往前几小时」内的消息：页顶的消息会因时间条滚出屏幕
        # 而被估算得偏晚，留足余量；更早的同名短回复（如昨天的「好的」）不算本屏旧消息
        screen_stamps = resolve_capture_times([item["time"] for item in captured_items])
        since = None
        if any(item["time"] for item in captured_items):
            since = min(screen_stamps) - timedelta(hours=6)
        existing = store.recent_messages(cid, 80, since=since)
        fresh, corrections = _reconcile_capture(existing, captured_items)
        updated = 0
        for message_id, body in corrections:
            if store.update_message_body(message_id, body):
                updated += 1
        stamps = resolve_capture_times([item["time"] for item in fresh])
        inbound = outbound = 0
        for item, occurred_at in zip(fresh, stamps):
            if item["direction"] == "inbound":
                self.orchestrator.ingest(
                    IncomingMessage(
                        channel=channel,
                        customer_key=conversation,
                        text=item["text"],
                        customer_name=conversation,
                        msg_type="text",
                        occurred_at=occurred_at,
                        meta={"source": "assist_capture", "sender": item["sender"]},
                    )
                )
                inbound += 1
                continue
            # 我方自己发出的消息也要落库：会话展示和话术都依赖完整上下文
            store.add_message(
                cid,
                channel,
                "outbound",
                item["text"],
                meta={"source": "assist_capture", "sender": item["sender"]},
                occurred_at=occurred_at,
                sender=item["sender"] or "我",
            )
            outbound += 1
        return inbound, outbound, updated

    def assist_capture(self, payload: dict[str, Any]) -> dict[str, Any]:
        channel = _str(payload.get("channel")) or self.config.assist.channel or "wecom"
        captured_items, conversation, err = self._capture_screen(channel)
        if err is not None:
            return err

        probe = IncomingMessage(
            channel=channel,
            customer_key=conversation,
            text="",
            customer_name=conversation,
            msg_type="text",
            meta={"source": "assist"},
        )
        store = self.orchestrator.store
        if store.get_mapping(channel, conversation):
            cid, _confirmed = self.orchestrator.resolve_customer(probe)
            store.ensure_session(cid, channel, conversation, conversation)
        else:
            same_name = self.orchestrator.find_same_name_customers(conversation, channel)
            if not same_name:
                cid, _confirmed = self.orchestrator.resolve_customer(probe)
                store.ensure_session(cid, channel, conversation, conversation)
            else:
                existing_id = int(same_name[0])
                more = (
                    f"（同渠道同名客户共 {len(same_name)} 个，合并将归到最近活跃的 #{existing_id}）"
                    if len(same_name) > 1 else ""
                )
                message = (
                    f"已有同名客户「{conversation}」（客户编码 #{existing_id}）。{more}\n\n"
                    f"点击「是」：合并到已有客户 #{existing_id}（共用同一客户编码）\n"
                    "点击「否」：分成两个客户（新建独立客户编码）"
                )
                try:
                    choice = self.identity_confirm("同名客户处理", message)
                except Exception:  # noqa: BLE001
                    choice = None
                if choice is True:
                    cid = self.orchestrator.bind_customer(
                        channel, conversation, conversation, existing_id,
                        confirmed=True, basis="同名人工确认合并",
                    )
                elif choice is False:
                    cid = self.orchestrator.create_customer(
                        channel, conversation, conversation, basis="同名人工确认分拆",
                    )
                else:
                    return self._assist_fail(
                        "已取消采集：同名客户尚未确认「合并」或「分成两个客户」",
                        title="已取消采集",
                    )
        # 判重只对照「本屏最早时间往前几小时」内的消息：页顶的消息会因时间条滚出屏幕
        # 而被估算得偏晚，留足余量；更早的同名短回复（如昨天的「好的」）不算本屏旧消息
        try:
            inbound, outbound, updated = self._sync_captured(cid, channel, conversation, captured_items)
        except Exception as exc:  # noqa: BLE001
            return self._assist_fail(f"会话消息入库失败：{exc}")
        synced = inbound + outbound

        # 采集只做「识别当前会话 + 同步未入库消息」，不调模型；
        # 话术由悬浮窗上的「生成话术」按需触发，避免每次采集都消耗一次 LLM 调用。
        return {
            "ok": True,
            "customer_id": cid,
            "customer": {
                "customer_id": cid,
                "display_name": conversation,
                "channel": channel,
                "account": (store.get_session(cid) or {}).get("account") or "",
            },
            "synced": synced,
            "updated": updated,
            "captured": len(captured_items),
            "inbound": inbound,
            "outbound": outbound,
            "conversation": conversation,
            "channel": channel,
        }

    def recapture_customer(self, customer_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        """客户雷达「重新采集」：重新识别当前窗口并与已有消息对齐纠正、增量补录。"""
        cid = int(customer_id)
        store = self.orchestrator.store
        session = store.get_session(cid)
        if not session:
            return {"ok": False, "error": "客户不存在"}
        data = session.get("data") or {}
        channel = (
            _str(payload.get("channel"))
            or _str(session.get("channel"))
            or _str(data.get("last_channel"))
            or self.config.assist.channel
            or "wecom"
        )
        captured_items, conversation, err = self._capture_screen(channel)
        if err is not None:
            return err
        expected = {
            normalize_body(session.get("display_name")),
            normalize_body(session.get("customer_key")),
        }
        expected.discard("")
        if normalize_body(conversation) not in expected:
            name = session.get("display_name") or session.get("customer_key") or f"#{cid}"
            return self._assist_fail(
                f"当前聊天窗口是「{conversation}」，与客户「{name}」不一致，"
                "请先打开该客户的聊天窗口再重新采集",
                title="客户不匹配",
            )
        try:
            inbound, outbound, updated = self._sync_captured(cid, channel, conversation, captured_items)
        except Exception as exc:  # noqa: BLE001
            return self._assist_fail(f"会话消息入库失败：{exc}")
        return {
            "ok": True,
            "customer_id": cid,
            "customer": {
                "customer_id": cid,
                "display_name": session.get("display_name") or conversation,
                "channel": channel,
                "account": session.get("account") or "",
            },
            "synced": inbound + outbound,
            "updated": updated,
            "captured": len(captured_items),
            "inbound": inbound,
            "outbound": outbound,
            "conversation": conversation,
            "channel": channel,
        }

    def assist_suggest(self, payload: dict[str, Any]) -> dict[str, Any]:
        """按需生成话术：基于上一次采集同步进来的客户消息产出 3 条建议回复。"""
        if not self.config.assist.enabled:
            return {"ok": False, "error": "悬浮窗已关闭，请先在主界面开启 AI 悬浮助手"}
        cid = _int(payload.get("customer_id"), 0)
        if cid <= 0:
            return {"ok": False, "error": "请先点击「采集」识别当前客户会话"}
        result = self.orchestrator.suggest(cid)
        if not result.get("ok"):
            return self._assist_fail(result.get("error") or "话术生成失败")
        result["customer_id"] = cid
        result["channel"] = _str(payload.get("channel")) or self.config.assist.channel
        session = self.store.get_session(cid) or {}
        if isinstance(result.get("customer"), dict):
            result["customer"]["account"] = session.get("account") or ""
        result["llm"] = self.llm_status()
        return result

    # ---------------- 路由 ----------------
    def handle_post(self, path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        o = self.orchestrator

        match = re.fullmatch(r"/api/pending/(\d+)/(approve|reject)", path)
        if match:
            pending_id = int(match.group(1))
            if match.group(2) == "approve":
                # 仅记录「人工已把该话术复制发送」，本程序不代替用户发消息
                result = o.approve_pending(
                    pending_id,
                    str(payload.get("text") or ""),
                    variant=str(payload.get("variant") or ""),
                )
            else:
                result = o.reject_pending(pending_id, str(payload.get("note") or ""))
            return 200, _result(result)

        match = re.fullmatch(r"/api/import/(\d+)/(approve|reject)", path)
        if match:
            import_id = int(match.group(1))
            importer = Importer(self.config, store=self.store, provider=o.provider)
            try:
                if match.group(2) == "approve":
                    result = importer.commit(import_id)
                else:
                    importer.reject(import_id)
                    result = {"import_id": import_id, "status": "rejected"}
            except ImporterError as exc:
                return 400, {"error": str(exc)}
            return 200, result

        match = re.fullmatch(r"/api/knowledge/(\d+)/(approve|reject)", path)
        if match:
            kid = int(match.group(1))
            learned = 0
            if match.group(2) == "approve":
                ok = o.knowledge.approve(kid)
                # 知识库审核通过 → 开启 auto_learn 的智能体自动吸收为打法
                if ok:
                    row = next(
                        (r for r in o.store.list_knowledge("approved") if int(r["id"]) == kid),
                        None,
                    )
                    if row:
                        body = f"{row.get('title') or ''}。{row.get('body') or ''}"
                        for agent_cfg in o.config.ensure_agents():
                            if getattr(agent_cfg, "auto_learn", False) and getattr(
                                agent_cfg, "enabled", True
                            ):
                                try:
                                    learned += int(
                                        o.agent.learn_from_knowledge(
                                            body,
                                            topic=str(row.get("topic") or ""),
                                            agent_id=agent_cfg.id,
                                        )
                                        or 0
                                    )
                                except Exception:  # noqa: BLE001
                                    continue
            else:
                ok = o.knowledge.reject(kid)
            return 200, {"ok": ok, "knowledge_id": kid, "learned": learned}

        match = re.fullmatch(r"/api/knowledge/(\d+)/delete", path)
        if match:
            return 200, self.knowledge_delete(int(match.group(1)))

        if path == "/api/knowledge/feed":
            try:
                return 200, self.knowledge_feed(payload)
            except Exception as exc:  # noqa: BLE001
                return 400, {"ok": False, "error": f"投喂失败：{exc}"}

        if path == "/api/customer-sources/save":
            return 200, self.save_customer_source(payload)

        if path == "/api/customer-sources/delete":
            return 200, self.delete_customer_source(payload)

        match = re.fullmatch(r"/api/session/(\d+)/update", path)
        if match:
            return 200, self.session_update(int(match.group(1)), payload)

        match = re.fullmatch(r"/api/session/(\d+)/delete", path)
        if match:
            return 200, self.session_delete(int(match.group(1)))

        match = re.fullmatch(r"/api/message/(\d+)/update", path)
        if match:
            return 200, self.message_update(int(match.group(1)), payload)

        match = re.fullmatch(r"/api/message/(\d+)/delete", path)
        if match:
            return 200, self.message_delete(int(match.group(1)))

        match = re.fullmatch(r"/api/session/(\d+)/recapture", path)
        if match:
            return 200, self.recapture_customer(int(match.group(1)), payload)

        if path == "/api/roleplay/start":
            try:
                view = o.roleplay.start(
                    str(payload.get("scenario") or ""),
                    str(payload.get("difficulty") or "基础"),
                )
            except RoleplayError as exc:
                return 400, {"error": str(exc)}
            return 200, {"ok": True, "roleplay": view}

        if path == "/api/roleplay/reply":
            try:
                view = o.roleplay.reply(str(payload.get("text") or ""))
            except RoleplayError as exc:
                return 400, {"error": str(exc)}
            return 200, {"ok": True, "roleplay": view}

        if path == "/api/roleplay/finish":
            try:
                view = o.roleplay.finish()
            except RoleplayError as exc:
                return 400, {"error": str(exc)}
            return 200, {"ok": True, "roleplay": view}

        match = re.fullmatch(r"/api/takeover/(\d+)", path)
        if match:
            on = bool(payload.get("on"))
            o.takeover(int(match.group(1)), on)
            return 200, {"ok": True, "on": on}

        match = re.fullmatch(r"/api/won/(\d+)", path)
        if match:
            o.mark_won(
                int(match.group(1)),
                amount=float(payload.get("amount") or 0),
                deal_date=str(payload.get("deal_date") or ""),
                note=str(payload.get("note") or ""),
            )
            return 200, {"ok": True}

        match = re.fullmatch(r"/api/lost/(\d+)", path)
        if match:
            o.mark_lost(
                int(match.group(1)),
                reason=str(payload.get("reason") or ""),
                note=str(payload.get("note") or ""),
            )
            return 200, {"ok": True}

        match = re.fullmatch(r"/api/call-script/(\d+)", path)
        if match:
            cid = int(match.group(1))
            script = o.call_script(cid, reason=str(payload.get("reason") or ""))
            return 200, {"ok": True, "customer_id": cid, "script": script}

        match = re.fullmatch(r"/api/log-call/(\d+)", path)
        if match:
            cid = int(match.group(1))
            summary = str(payload.get("summary") or "").strip()
            if not summary:
                return 400, {"error": "summary 必填"}
            o.log_call(
                cid,
                summary,
                outcome=str(payload.get("outcome") or ""),
                duration_min=int(payload.get("duration") or 0),
            )
            return 200, {"ok": True, "customer_id": cid}

        if path == "/api/send":
            # 仅记录人工已手动发送的文本，本程序不代发任何消息
            cid = int(payload.get("customer_id") or 0)
            text = str(payload.get("text") or "").strip()
            if not cid or not text:
                return 400, {"error": "customer_id 与 text 必填"}
            return 200, _result(o.send_text(cid, text))

        match = re.fullmatch(r"/api/opening/(\d+)", path)
        if match:
            cid = int(match.group(1))
            if not self.store.get_session(cid):
                return 404, {"error": "会话不存在"}
            return 200, {"ok": True, "opening": o.opening(cid)}

        if path == "/api/channels/test":
            return 200, self.test_channel(payload)

        if path == "/api/assist/theme":
            return 200, self.assist_theme_set(payload)

        if path == "/api/assist/settings":
            return 200, self.update_assist_settings(payload)

        if path == "/api/assist/capture":
            return 200, self.assist_capture(payload)

        if path == "/api/assist/suggest":
            return 200, self.assist_suggest(payload)

        if path == "/api/assist/regenerate":
            cid = int(payload.get("customer_id") or 0)
            avoid = payload.get("avoid") if isinstance(payload.get("avoid"), list) else []
            if not cid:
                return 400, {"error": "customer_id 必填"}
            return 200, self.orchestrator.regenerate_variant(cid, avoid=avoid)

        if path == "/api/settings":
            try:
                return 200, self.update_settings(payload)
            except Exception as exc:  # noqa: BLE001
                return 400, {"error": f"设置保存失败：{exc}"}

        if path == "/api/import/text":
            try:
                return 200, self.import_text(payload)
            except ImporterError as exc:
                return 400, {"error": str(exc)}

        if path == "/api/import/image":
            try:
                return 200, self.import_image(payload)
            except ImporterError as exc:
                return 400, {"error": str(exc)}

        if path == "/api/extract/info":
            try:
                return 200, self.extract_info(payload)
            except Exception as exc:  # noqa: BLE001
                return 200, {"platform": "", "error": str(exc), "channels": {}}

        if path == "/api/extract/run":
            try:
                return 200, self.extract_run(payload)
            except ExtractError as exc:
                return 400, {"ok": False, "code": exc.code, "error": str(exc), "hint": exc.hint}
            except Exception as exc:  # noqa: BLE001
                return 400, {"ok": False, "code": "extract_failed", "error": f"一键导入失败：{exc}"}

        # ---------------- 智能体 ----------------
        if path == "/api/agent/settings":
            return 200, self.agent_save(payload)

        if path == "/api/agent/select":
            return 200, self.agent_select(payload)

        if path == "/api/agent/delete":
            return 200, self.agent_delete(payload)

        if path == "/api/agent/feed":
            return 200, self.agent_feed(payload)

        if path == "/api/agent/add":
            return 200, self.agent_add(payload)

        if path == "/api/agent/item":
            return 200, self.agent_disable(payload)

        # ---------------- 客户分析 ----------------
        match = re.fullmatch(r"/api/customer/(\d+)/analysis", path)
        if match:
            return 200, self.analysis_refresh(int(match.group(1)), payload)

        match = re.fullmatch(r"/api/customer/(\d+)/notes", path)
        if match:
            return 200, self.orchestrator.add_customer_note(
                int(match.group(1)), str(payload.get("body") or payload.get("note") or "")
            )

        match = re.fullmatch(r"/api/note/(\d+)/delete", path)
        if match:
            return 200, self.delete_note(int(match.group(1)))

        match = re.fullmatch(r"/api/task/(\d+)/done", path)
        if match:
            ok = self.store.complete_task(int(match.group(1)))
            return 200, {"ok": ok, "error": None if ok else "任务不存在"}

        if path == "/api/ask":
            return 200, self.ask_agent.ask(payload)

        return 404, {"error": "未知接口"}

    # ---------------- 服务 ----------------
    def make_server(self) -> ThreadingHTTPServer:
        server = ThreadingHTTPServer((self.host, self.port), _make_handler(self))
        self._server = server
        return server

    def serve_forever(self) -> None:
        server = self._server or self.make_server()
        print(f"人工工作台已启动：http://{self.host}:{self.port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()

    def shutdown(self) -> None:
        if self._server is not None:
            self._server.shutdown()


def _result(result: Any) -> dict[str, Any]:
    return {
        "status": result.status,
        "customer_id": result.customer_id,
        "pending_id": result.pending_id,
        "reply_text": result.reply_text,
        "message": result.message,
    }


def _str(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _incremental(existing_counts: dict[str, int], captured: list[dict[str, str]]) -> list[dict[str, str]]:
    """整屏采集结果与数据库比对，只留下还没入库的消息。

    采集拿到的是「当前窗口可见的一屏」，里面既有刚进来的新消息，也有一再被
    重复带回的历史消息，而且客户和我方两边的发言都在其中。按「方向+正文」
    的出现次数逐条抵扣：数据库里已经存了几条，同一文本就只算几条旧的，
    多出来的部分才是本次新增，重复点击「采集会话」不会写出重复行。
    """
    remaining = dict(existing_counts)
    fresh: list[dict[str, str]] = []
    for item in captured:
        key = message_key(item["direction"], item["text"])
        if remaining.get(key, 0) > 0:
            remaining[key] -= 1
            continue
        fresh.append(item)
    return fresh


def _meta_source(row: dict[str, Any]) -> str:
    meta = row.get("meta")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except (TypeError, ValueError):
            meta = {}
    return _str(meta.get("source")) if isinstance(meta, dict) else ""


def _capture_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _reconcile_capture(
    existing_rows: list[dict[str, Any]], captured: list[dict[str, str]]
) -> tuple[list[dict[str, str]], list[tuple[int, str]]]:
    """整屏重新采集：与已有消息做保序对齐。

    返回 (新增消息列表, [(旧消息id, 纠正后正文)])：
    - 方向一致且高度相似的视为同一条消息（OCR 可能有局部识别误差）；
      旧消息若来自悬浮窗采集（source=assist_capture）而正文不一致，则按本次识别纠正；
      其他来源（手工/导入）的旧消息不覆盖；
    - 未对齐到任何旧消息的采集项，才是需要增量入库的新消息；
    - 本屏之外的历史旧消息保持不动。
    """
    norm_existing: list[tuple[str, str]] = []
    for row in existing_rows:
        direction = "outbound" if row.get("direction") == "outbound" else "inbound"
        norm_existing.append((direction, normalize_body(row.get("body")).lower()))
    norm_captured = [normalize_body(item.get("text")).lower() for item in captured]
    n, m = len(existing_rows), len(captured)

    sims = [[0.0] * m for _ in range(n)]
    for i in range(n):
        direction, eb = norm_existing[i]
        if not eb:
            continue
        for j in range(m):
            item = captured[j]
            if ("outbound" if item.get("direction") == "outbound" else "inbound") != direction:
                continue
            cb = norm_captured[j]
            if not cb:
                continue
            threshold = 0.75 if min(len(eb), len(cb)) <= 4 else 0.55
            sim = _capture_similarity(eb, cb)
            if sim >= threshold:
                sims[i][j] = sim

    # 保序最大权匹配：对齐同一批消息，避免靠前的新消息抢占后面的旧消息
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        prev = dp[i - 1]
        cur = dp[i]
        srow = sims[i - 1]
        for j in range(1, m + 1):
            best = prev[j] if prev[j] >= cur[j - 1] else cur[j - 1]
            sim = srow[j - 1]
            if sim > 0:
                cand = prev[j - 1] + sim
                if cand > best:
                    best = cand
            cur[j] = best
    matched: dict[int, int] = {}
    i, j = n, m
    while i > 0 and j > 0:
        sim = sims[i - 1][j - 1]
        if sim > 0 and abs(dp[i][j] - (dp[i - 1][j - 1] + sim)) < 1e-9:
            matched[i - 1] = j - 1
            i -= 1
            j -= 1
        elif dp[i - 1][j] >= dp[i][j - 1]:
            i -= 1
        else:
            j -= 1

    matched_captured: set[int] = set()
    corrections: list[tuple[int, str]] = []
    for i, j in matched.items():
        matched_captured.add(j)
        if norm_existing[i][1] == norm_captured[j]:
            continue
        row = existing_rows[i]
        if _meta_source(row) != "assist_capture":
            continue
        try:
            message_id = int(row.get("id"))
        except (TypeError, ValueError):
            continue
        new_text = _str(captured[j].get("text"))
        if new_text:
            corrections.append((message_id, new_text))
    fresh = [captured[j] for j in range(m) if j not in matched_captured]
    return fresh, corrections


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on", "是")


def _int(value: Any, default: int) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    text = _str(value)
    if not text:
        return []
    parts = re.split(r"[,，;；\n]+", text)
    return [p.strip() for p in parts if p.strip()]


_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _due_day(value: Any) -> date | None:
    text = str(value or "").strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _host_of(value: str) -> str:
    """从 Host / Origin 头里取出主机名（去掉端口），取不到返回空串。

    Host 头不带协议（127.0.0.1:8765），Origin 带协议（http://127.0.0.1:8765），
    前者要补 ``//`` 才能按 URL 解析，后者直接解析。
    """
    value = value.strip()
    try:
        return (urlsplit(value if "//" in value else "//" + value).hostname or "").lower()
    except ValueError:
        return ""


def _safe_healthy(adapter: Any) -> bool:
    """渠道健康检查可能抛异常或卡住，这里只取布尔结果。"""
    try:
        return bool(adapter.healthy())
    except Exception:  # noqa: BLE001 - 健康检查失败视为未连接
        return False


def _make_handler(workbench: Workbench) -> type[BaseHTTPRequestHandler]:
    # 只接受本机页面发起的请求：拦截 DNS 重绑定与跨站表单提交
    check_host = workbench.host not in ("", "0.0.0.0", "::")

    class Handler(BaseHTTPRequestHandler):
        server_version = "CopilotWorkbench/0.1"

        def do_GET(self) -> None:  # noqa: N802
            if not self._trusted():
                self._send_json({"error": "拒绝非本机页面的请求"}, 403)
                return
            path = urlsplit(self.path).path
            if path in ("/", "/index.html"):
                self._send(200, HTML.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/assist":
                from .assist_ui import ASSIST_HTML

                self._send(200, ASSIST_HTML.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/api/assist/theme":
                self._send_json(workbench.assist_theme_get())
            elif path == "/api/assist/settings":
                self._send_json(workbench.assist_settings())
            elif path == "/api/assist/quick":
                self._send_json(workbench.assist_quick())
            elif path == "/api/state":
                self._send_json(workbench.state())
            elif path == "/api/sessions":
                query = parse_qs(urlsplit(self.path).query).get("q", [""])[0]
                self._send_json(workbench.search_sessions(query))
            elif path.startswith("/api/import/"):
                try:
                    rec = workbench.store.get_import(int(path.rsplit("/", 1)[-1]))
                except ValueError:
                    rec = None
                if not rec:
                    self._send_json({"error": "导入记录不存在"}, 404)
                else:
                    self._send_json({"import": rec})
            elif path == "/api/settings":
                self._send_json(workbench.settings_view())
            elif path == "/api/agent":
                query = parse_qs(urlsplit(self.path).query)
                aid = (query.get("agent_id") or [""])[0]
                self._send_json(workbench.agent_view(aid))
            elif path == "/api/knowledge":
                self._send_json(workbench.knowledge_view())
            elif path.startswith("/api/customer/") and path.endswith("/analysis"):
                try:
                    cid = int(path.split("/")[3])
                except (ValueError, IndexError):
                    cid = 0
                self._send_json(workbench.analysis_view(cid) if cid else {"ok": False, "error": "客户不存在"})
            elif path.startswith("/api/customer/") and path.endswith("/notes"):
                try:
                    cid = int(path.split("/")[3])
                except (ValueError, IndexError):
                    cid = 0
                self._send_json({
                    "ok": True,
                    "customer_id": cid,
                    "notes": workbench.store.list_notes(cid) if cid else [],
                })
            elif path == "/api/objections":
                self._send_json({"ok": True, "objections": workbench.objection_library()})
            elif path.startswith("/api/customer/") and path.endswith("/quote"):
                try:
                    cid = int(path.split("/")[3])
                except (ValueError, IndexError):
                    cid = 0
                data = workbench.orchestrator.quote_assist(cid) if cid else None
                if data is None:
                    self._send_json({"ok": False, "error": "客户不存在"}, 404)
                else:
                    self._send_json({"ok": True, "quote": data})
            elif path.startswith("/api/session/"):
                try:
                    cid = int(path.rsplit("/", 1)[-1])
                except ValueError:
                    cid = 0
                detail = workbench.session_detail(cid) if cid else None
                if detail is None:
                    self._send_json({"error": "会话不存在"}, 404)
                else:
                    self._send_json(detail)
            elif path == "/healthz":
                self._send_json({"ok": True})
            else:
                self._send_json({"error": "not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if not self._trusted():
                self._drain_body()
                self._send_json({"error": "拒绝非本机页面的请求"}, 403)
                return
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if content_type != "application/json":
                self._drain_body()
                self._send_json({"error": "请求内容必须为 application/json"}, 415)
                return
            try:
                payload = self._read_json()
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            try:
                status, body = workbench.handle_post(path, payload)
            except Exception as exc:  # 工作台不应因单个请求崩溃
                status, body = 500, {"error": str(exc)}
            self._send_json(body, status)

        # ---------------- 工具 ----------------
        def _trusted(self) -> bool:
            host = _host_of(self.headers.get("Host") or "")
            if check_host and host not in _LOCAL_HOSTS:
                return False
            origin = self.headers.get("Origin")
            if origin:
                origin_host = _host_of(origin)
                if origin_host != host and origin_host not in _LOCAL_HOSTS:
                    return False
            return True

        def _drain_body(self) -> None:
            """拒绝请求前把请求体读完，否则关闭连接时会对端报连接被中止。"""
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length > 0:
                self.rfile.read(length)

        def _read_json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0:
                return {}
            if length > 12 * 1024 * 1024:
                raise ValueError("请求体过大")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"JSON 解析失败：{exc}") from exc
            return data if isinstance(data, dict) else {}

        def _send_json(self, body: dict[str, Any], status: int = 200) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self._send(status, data, "application/json; charset=utf-8")

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:  # 保持终端干净
            return

    return Handler


