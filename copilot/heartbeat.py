"""L3 心跳：把「时间」变成动作。

覆盖规则：
- 沉默 3 天 / 7 天（ghost）
- 报价后沉默（quote_silence_days）
- 承诺未兑现（M6 时间/金钱承诺）
- 逼单窗口（温度达到 closing 线）
- 跟进到期 / 跟进上限
- 成交后 30 天复购
- 渠道身份待确认
- 客户分层巡检（高意向：逼单方案 + 多套话术草稿入待确认队列；中意向：下一步动作 + 话术建议）
- 每日摘要（按 digest_hour 只发一次）

任务按「客户 + 类型 + 当天」去重，不会重复刷屏。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .config import Config
from .models import STAGE_CADENCE_DAYS
from .store import Store

__all__ = ["Heartbeat", "classify_tier", "summarize_tiers"]

# 进入推进/收口阶段的客户优先纳入分层巡检
LATE_STAGES = ("报价谈判", "样品验证", "小批量试单", "批量决策", "疑似成交")


class Heartbeat:
    def __init__(
        self,
        config: Config,
        store: Store,
        notifier: Any = None,
        orchestrator: Any = None,
    ):
        self.config = config
        self.store = store
        self.notifier = notifier
        # 分层巡检需要复用编排层生成跟进方案与话术草稿；测试可不传
        self.orchestrator = orchestrator

    def run(self, now: datetime | None = None, digest: bool = True) -> list[dict[str, Any]]:
        now = now or datetime.now()
        created: list[dict[str, Any]] = []
        tier_rows: list[dict[str, Any]] = []
        for session in self.store.list_sessions(include_won=True):
            created.extend(self._check_session(session, now, tier_rows))
        self._maybe_tier_summary(tier_rows, now)
        if digest:
            self._maybe_digest(now)
        return created

    # ---------------- 单会话规则 ----------------
    def _check_session(
        self,
        s: dict[str, Any],
        now: datetime,
        tier_rows: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        cid = int(s["customer_id"])
        if s.get("takeover"):
            return []

        day = _day_start(now)
        created: list[dict[str, Any]] = []

        def add(kind: str, title: str, notify: bool = False) -> bool:
            if not self.store.add_task(cid, kind, title, day, now=now):
                return False
            created.append({"customer_id": cid, "kind": kind, "title": title})
            if notify and self.notifier is not None:
                who = str(s.get("display_name") or cid)
                if s.get("account"):
                    who += f"（账号 {s.get('account')}）"
                self.notifier.alert(f"🚩 {title}", f"客户：{who}")
            return True

        last_in = _parse_dt(s.get("last_inbound_at")) or _parse_dt(s.get("last_contact_at"))
        # 没有最后来信时间时视为「无法判断沉默」，不触发沉默类规则；时钟漂移导致负值按 0 处理
        days_silent = max(0.0, (now - last_in).total_seconds() / 86400) if last_in else 0.0
        cfg = self.config.thresholds

        # 明确拒绝 / 战败：不再生成任何跟进任务（成交后明确拒绝的也一样）
        if s.get("mode") == "dead":
            return created

        # 成交后生命周期
        if s.get("won"):
            last_contact = _parse_dt(s.get("last_contact_at")) or _parse_dt(s.get("updated_at"))
            if last_contact and (now - last_contact).days >= 30:
                add("repurchase", "成交满 30 天：回访复购与转介绍")
            return created

        # 客户分层巡检（成交后生命周期与明确拒绝的客户不参与）
        self._inspect_tier(s, now, add, tier_rows, day)

        # 渠道身份待人工确认
        mapping = self.store.get_mapping_by_id(cid)
        if mapping and not int(mapping.get("confirmed") or 0):
            add(
                "identity",
                "渠道身份待确认：{} / {}".format(
                    mapping.get("channel"),
                    mapping.get("display_name") or mapping.get("customer_key"),
                ),
            )

        if last_in is not None:
            if days_silent >= cfg.ghost_7d:
                add("ghost:7", f"客户已 {int(days_silent)} 天未回复：发最后一问或转电话")
            elif days_silent >= cfg.ghost_3d:
                add("ghost:3", f"客户已 {int(days_silent)} 天未回复：换角度跟进一次")

        # 长期无互动自动降级
        if days_silent >= cfg.recovery_days and s.get("mode") in ("sales", "closing"):
            self.store.update_session(cid, mode="recovery", now=now)

        # 报价后沉默
        quote = s.get("last_quote") or {}
        quote_at = _parse_dt(quote.get("at"))
        if quote_at:
            silent_days = (now - quote_at).total_seconds() / 86400
            if silent_days >= cfg.quote_silence_days and not self.store.last_inbound_after(cid, quote_at):
                add("quote_followup", f"报价后 {int(silent_days)} 天无回复：确认客户卡点")

        # 承诺未兑现
        m6 = (s.get("data") or {}).get("m6") or {}
        if m6.get("highest_currency") in ("money", "time") and last_in and days_silent >= 2:
            add("commitment_check", "客户给过时间/金钱承诺但 2 天无互动：确认承诺是否兑现")

        # 逼单窗口
        if float(s.get("temperature") or 0) >= cfg.closing_temp:
            add(
                "closing_window",
                f"温度 {round(float(s.get('temperature') or 0))} 已达逼单线：安排逼单动作",
                notify=True,
            )

        # 跟进到期
        due = _parse_dt(s.get("next_followup"))
        if due and due <= now:
            add("followup_due", f"跟进到期：{s.get('last_followup_reason') or '按计划跟进'}")

        # 跟进上限
        if int(s.get("followup_count") or 0) >= cfg.max_followups and days_silent >= cfg.ghost_7d:
            add(
                "followup_limit",
                f"已连续跟进 {s.get('followup_count')} 次无回复：建议电话或暂停",
            )

        # 通话时机（M9）：文字跟进无效 / 紧急决策人 / 关键节点卡住时转电话
        call_reason = _call_timing(s, days_silent)
        if call_reason:
            add("call", f"建议电话沟通：{call_reason}", notify=True)

        # 阶段节奏兜底（没有明确 next_followup 时）
        if not due and last_in is not None and days_silent < cfg.ghost_3d:
            interval = STAGE_CADENCE_DAYS.get(s.get("stage") or "新客接入", [3])[0]
            if days_silent >= interval:
                add("cadence", f"按阶段节奏跟进（{s.get('stage')}，每 {interval} 天）")

        return created

    # ---------------- 客户分层巡检 ----------------
    def _inspect_tier(
        self,
        s: dict[str, Any],
        now: datetime,
        add: Any,
        tier_rows: list[dict[str, Any]] | None,
        day: datetime,
    ) -> None:
        tier, reasons = classify_tier(s, self.config.thresholds)
        if not tier:
            return
        cid = int(s["customer_id"])
        name = str(s.get("display_name") or cid)
        key = f"inspect:{cid}:{tier}:{day:%Y-%m-%d}"
        # 同一客户同一分层每天只生成一次草稿，避免巡检线程重复刷待确认队列
        result: dict[str, Any] = {"ok": False, "error": ""}
        if not self.store.get_flag(key):
            if self.orchestrator is not None:
                try:
                    result = self.orchestrator.inspect_customer(
                        cid, tier=tier, reasons=reasons, now=now
                    )
                except Exception as exc:  # noqa: BLE001 - 单客户生成失败不影响巡检
                    result = {"ok": False, "error": f"巡检生成异常：{exc}"}
            self.store.set_flag(key, True)

        reason_text = "；".join(reasons)
        if tier == "high":
            if result.get("ok"):
                count = len(result.get("variants") or [])
                title = (
                    f"高意向客户巡检：{reason_text} — 已生成逼单方案与 {count} 套话术草稿"
                    f"（待确认 #{result.get('pending_id')}）"
                )
            else:
                title = f"高意向客户巡检：{reason_text} — 请人工制定逼单方案"
        else:
            if result.get("ok"):
                action = result.get("action_type") or "发文字"
                title = (
                    f"中意向客户巡检：{reason_text} — 下一步：{action}，"
                    f"已生成话术建议（待确认 #{result.get('pending_id')}）"
                )
            else:
                title = f"中意向客户巡检：{reason_text} — 请人工跟进"

        if add(f"tier:{tier}", title, notify=False) and tier_rows is not None:
            tier_rows.append(
                {
                    "customer_id": cid,
                    "name": name,
                    "tier": tier,
                    "reasons": reasons,
                    "ok": bool(result.get("ok")),
                    "pending_id": result.get("pending_id"),
                    "action_type": result.get("action_type") or "",
                    "variants": len(result.get("variants") or []),
                    "error": result.get("error") or "",
                }
            )

    def _maybe_tier_summary(self, rows: list[dict[str, Any]], now: datetime) -> None:
        """把本轮分层巡检汇总成一条提醒/摘要，每天只发一次。"""
        if self.notifier is None or not rows:
            return
        key = f"tier_digest:{now:%Y-%m-%d}"
        if self.store.get_flag(key):
            return
        high = [r for r in rows if r.get("tier") == "high"]
        mid = [r for r in rows if r.get("tier") == "mid"]
        lines: list[str] = []
        for row in high:
            tail = (
                f"已生成逼单方案与 {row['variants']} 套话术草稿（待确认 #{row['pending_id']}）"
                if row.get("ok")
                else "请人工制定逼单方案"
            )
            lines.append(
                f"🔴 高意向｜{row['name']}：{'；'.join(row.get('reasons') or [])} → {tail}"
            )
        for row in mid:
            tail = (
                f"下一步：{row.get('action_type') or '发文字'}，"
                f"已生成话术建议（待确认 #{row['pending_id']}）"
                if row.get("ok")
                else "请人工跟进"
            )
            lines.append(
                f"🟡 中意向｜{row['name']}：{'；'.join(row.get('reasons') or [])} → {tail}"
            )
        if not lines:
            return
        title = f"🧭 客户分层巡检：高意向 {len(high)} 位 / 中意向 {len(mid)} 位"
        if high:
            self.notifier.send(title, "\n".join(lines), level="alert")
        else:
            self.notifier.send(title, "\n".join(lines), level="info")
        self.store.set_flag(key, True)

    # ---------------- 每日摘要 ----------------
    def _maybe_digest(self, now: datetime) -> None:
        if self.notifier is None:
            return
        if now.hour < self.config.notify.digest_hour:
            return
        key = f"digest:{now:%Y-%m-%d}"
        if self.store.get_flag(key):
            return

        stats = {
            "pending": self.store.pending_count(),
            "tasks_open": len(self.store.list_tasks()),
            "sessions": len(self.store.list_sessions(include_won=True)),
            "guard": self.store.guard_distribution(now=now),
            "intent": self.store.intent_distribution(now=now),
            "usage_today": self.store.usage_today(now),
            "tiers": summarize_tiers(
                self.store.list_sessions(include_won=True), self.config.thresholds
            ),
        }
        tasks = [t for t in self.store.list_tasks() if _is_due(t.get("due_at"), now)]
        self.notifier.send_digest(stats, tasks, self.store.list_pending(), now)
        self.store.set_flag(key, True)


def classify_tier(s: dict[str, Any], cfg: Any) -> tuple[str, list[str]]:
    """按温度/意向/阶段/承诺把客户分为高意向、中意向；不参与巡检的返回空。

    高意向：温度达逼单线、真买且进入推进窗口、已有金钱承诺、试单/批量阶段温度达标。
    中意向：温度进入温热区间、真买但尚未进入高意向、处于推进阶段、出现预算/时间/决策人信号。
    """
    if (
        s.get("takeover")
        or s.get("won")
        or s.get("lost")
        or s.get("mode") in ("dead", "won")
    ):
        return "", []
    temp = float(s.get("temperature") or 0.0)
    intent = str(s.get("intent") or "")
    stage = str(s.get("stage") or "")
    data = s.get("data") or {}
    m6 = data.get("m6") or {}

    high: list[str] = []
    if temp >= cfg.closing_temp:
        high.append(f"温度 {round(temp)} 已达逼单线 {round(cfg.closing_temp)}")
    if intent == "真买" and (temp >= cfg.sales_temp or stage in LATE_STAGES):
        high.append("意向为真买且已进入推进窗口")
    if m6.get("highest_currency") == "money":
        high.append("客户已给出金钱承诺")
    if stage in ("小批量试单", "批量决策") and temp >= cfg.sales_temp:
        high.append(f"处于{stage}阶段且温度达标")
    if high:
        return "high", _unique(high)

    mid: list[str] = []
    if temp >= cfg.sales_temp:
        mid.append(f"温度 {round(temp)} 进入温热区间")
    if intent == "真买":
        mid.append("意向明确（真买），需持续推进")
    if stage in LATE_STAGES:
        mid.append(f"处于{stage}阶段，有成交可能")
    if any(bool(data.get(flag)) for flag in ("budget_flag", "timeline_flag", "authority_flag")):
        mid.append("已出现预算/时间/决策人信号")
    if mid:
        return "mid", _unique(mid)
    return "", []


def summarize_tiers(sessions: list[dict[str, Any]], cfg: Any) -> dict[str, int]:
    counts = {"high": 0, "mid": 0}
    for session in sessions:
        tier, _reasons = classify_tier(session, cfg)
        if tier in counts:
            counts[tier] += 1
    return counts


def _unique(items: list[str]) -> list[str]:
    out: list[str] = []
    for item in items:
        if item not in out:
            out.append(item)
    return out


def _call_timing(s: dict[str, Any], days_silent: float) -> str:
    """M9 通话时机：返回转电话的原因，空串表示暂不建议。

    触发条件（任一）：
    - 文字跟进 2 次以上仍无回复（跟进疲劳）
    - 决策人 + 时间紧迫（有决策权、时间明确，但文字推进停滞）
    - 谈判卡在关键节点（报价谈判/批量决策/样品验证 且已沉默）
    """
    if s.get("mode") == "dead" or s.get("takeover"):
        return ""
    count = int(s.get("followup_count") or 0)
    data = s.get("data") or {}
    m6 = data.get("m6") or {}
    stage = s.get("stage") or ""

    if count >= 2 and days_silent >= 2:
        return f"已文字跟进 {count} 次无回复，语音确认真实卡点"

    decision_chain = data.get("decision_chain") or {}
    authority = bool(decision_chain.get("decision_maker")) or bool(
        data.get("authority_flag")
    )
    urgent = bool(data.get("timeline_flag")) or m6.get("highest_currency") in (
        "money",
        "time",
    )
    if authority and urgent and days_silent >= 1:
        return "对接人有决策权且时间紧迫，电话确认拍板节奏"

    if stage in ("报价谈判", "批量决策", "样品验证") and days_silent >= 2:
        return f"{stage}阶段停滞，电话推进关键条款"
    return ""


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


def _is_due(value: Any, now: datetime) -> bool:
    due = _parse_dt(value)
    return due is None or due <= now
