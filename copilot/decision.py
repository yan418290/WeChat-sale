"""M3+M4 决策、M4 温度与 mode、M5 十阶段动作调度。"""

from __future__ import annotations

import copy
import re
from datetime import datetime, timedelta
from typing import Any

from .config import Config
from .llm.base import LLMError, LLMProvider
from .llm.prompts import JUDGE_SYSTEM, build_judge_user
from .models import (
    CONFIDENCES,
    FLAG_CLOSING,
    INTENTS,
    MODES,
    STAGE_CADENCE_DAYS,
    STAGES,
    SIGNAL_DELTAS,
    ActionPlan,
    CommitmentAssessment,
    DecisionResult,
)
from .store import Store


class DecisionError(RuntimeError):
    """决策层连续失败，需要降级为人工。"""


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


_SUB_SCORE_RULES: dict[str, tuple[str, float]] = {
    "urgency": ("紧迫度", 2.0),
    "specificity": ("具体度", 2.0),
    "engagement": ("互动度", 2.0),
    "authority": ("决策权", 2.0),
}


def _sub_score_adjust(sub_scores: dict[str, Any] | None) -> tuple[float, list[str]]:
    """把四个解释维度换算成有界温度修正（每维 ±2 分），返回修正值与说明标签。"""
    if not sub_scores:
        return 0.0, []
    total = 0.0
    labels: list[str] = []
    for key, (label, cap) in _SUB_SCORE_RULES.items():
        if key not in sub_scores:
            continue
        try:
            value = float(sub_scores[key])
        except (TypeError, ValueError):
            continue
        scale = 10.0 if value <= 10 else 100.0
        normalized = max(0.0, min(1.0, value / scale))
        total += (normalized - 0.5) * 2 * cap
        labels.append(f"{label}{value:g}")
    return total, labels


class Decider:
    def __init__(self, config: Config, provider: LLMProvider):
        self.config = config
        self.provider = provider
        self.last_tokens = 0
        self.last_temperature_note = ""

    # ---------------- M3+M4 ----------------
    def decide(
        self,
        session: dict[str, Any],
        history: list[dict[str, Any]],
        new_text: str,
        m6: CommitmentAssessment,
        now: datetime,
        pack: str = "",
    ) -> DecisionResult:
        user = build_judge_user(self.config.business, session, history, new_text, m6, pack)
        last_error = ""
        for _ in range(2):  # 单次调用失败自动重试一次
            try:
                raw, tokens = self.provider.complete_json(
                    JUDGE_SYSTEM,
                    user,
                    max_tokens=self.config.models.judge_max_tokens,
                    temperature=self.config.models.judge_temperature,
                )
                self.last_tokens = int(tokens or 0)
                decision = normalize_decision(raw, session)
                return decision
            except (LLMError, ValueError, KeyError, TypeError) as exc:
                last_error = str(exc)
        raise DecisionError(f"决策层调用失败: {last_error}")

    # ---------------- M4 温度 ----------------
    def apply_temperature(
        self,
        session: dict[str, Any],
        decision: DecisionResult,
        m6: CommitmentAssessment,
        store: Store,
        now: datetime,
    ) -> float:
        cfg = self.config.thresholds
        signals: list[tuple[str, str]] = [
            (s.get("type", ""), s.get("topic", "")) for s in decision.signals
        ]
        for s in m6.signals:
            if s.type in SIGNAL_DELTAS:
                signals.append((s.type, s.topic))

        base = float(session.get("temperature") or cfg.base_temp)
        updated = _parse_dt(session.get("temp_updated_at")) or _parse_dt(
            session.get("last_contact_at")
        )
        gap_days = max(0, (now.date() - updated.date()).days) if updated else 0
        temp = base - gap_days * cfg.decay_per_day

        added: list[float] = []
        for sig_type, topic in signals:
            delta = SIGNAL_DELTAS.get(sig_type, 0.0)
            if delta == 0.0:
                continue
            if store.add_signal(
                session["customer_id"], sig_type, topic or "", delta,
                window_days=cfg.signal_window_days, now=now,
            ):
                added.append(delta)
        temp += sum(added)

        notes: list[str] = []
        if gap_days:
            notes.append(f"时间衰减 -{gap_days * cfg.decay_per_day:g}")
        if added:
            notes.append("信号 " + "、".join(f"{d:+g}" for d in added))
            # sub_scores 仅作为本轮新增信号的温度解释，避免重复累加
            adjust, labels = _sub_score_adjust(decision.sub_scores)
            if adjust:
                temp += adjust
                notes.append(f"维度解释 {adjust:+.1f}（{'、'.join(labels)}）")

        if any(t == "opted_out" for t, _ in signals):
            temp = 0.0
            notes.append("客户明确拒绝，温度归零")
        if any(t == "not_interested" for t, _ in signals):
            temp = min(temp, 20.0)
            notes.append("明确不感兴趣，温度封顶 20")
        self.last_temperature_note = "；".join(notes) or "本轮无温度变化"
        return clamp(temp)

    # ---------------- M4 mode ----------------
    def resolve_mode(
        self,
        session: dict[str, Any],
        decision: DecisionResult,
        temperature: float,
        m6: CommitmentAssessment,
        now: datetime,
    ) -> str:
        cfg = self.config.thresholds
        current = session.get("mode") or "nurture"
        if any(s.type == "opted_out" for s in m6.signals):
            return "dead"
        if session.get("won"):
            # 成交不是终点：客户再来消息按售后/复购继续服务，而不是停止跟进
            return "won"

        last_inbound = _parse_dt(session.get("last_inbound_at"))
        days_since = (now - last_inbound).days if last_inbound else 0
        if days_since >= cfg.recovery_days and current in ("sales", "closing"):
            return "recovery"

        if temperature < cfg.sales_temp:
            mode = "nurture"
        elif temperature < cfg.closing_temp:
            mode = "sales"
        else:
            mode = "closing"

        # 意图覆盖：比价/探路不得进入 closing；真买至少 sales
        if decision.intent in ("比价", "探路"):
            mode = "nurture" if mode == "closing" else mode
            mode = _cap_mode(mode, "sales")
        if decision.intent == "真买":
            mode = _raise_mode(mode, "sales")
        if decision.intent == "风险":
            mode = "nurture" if current in ("nurture", "recovery") else current
            mode = "nurture" if mode == "closing" else mode

        if mode == "closing":
            if decision.intent != "真买" or temperature < cfg.closing_temp:
                mode = "sales"

        # 本轮没有任何有效正向信号，不允许自动进入 closing
        positive = any(SIGNAL_DELTAS.get(s.get("type", ""), 0) > 0 for s in decision.signals)
        if mode == "closing" and not positive and temperature < cfg.closing_temp + 10:
            mode = "sales"

        return mode if mode in MODES else "nurture"

    # ---------------- M5 动作调度 ----------------
    def plan_action(
        self,
        session: dict[str, Any],
        decision: DecisionResult,
        m6: CommitmentAssessment,
        temperature: float,
        mode: str,
        conversation_text: str,
        now: datetime,
    ) -> ActionPlan:
        cfg = self.config.thresholds
        flags_all = all(getattr(decision, f) for f in FLAG_CLOSING)

        if mode == "dead":
            return ActionPlan("停止跟进", False, "P3", "客户已明确拒绝", None)

        if decision.intent == "风险":
            return ActionPlan("转人工", True, "🚩", "高风险诉求，禁止自动回复", None)

        if mode == "won":
            return ActionPlan(
                "售后跟进", True, "P1",
                "已成交客户发来新消息：先解决售后问题，再视情况推进复购", None,
            )

        if decision.stage in ("疑似成交", "成交"):
            return ActionPlan(
                "转人工", True, "🚩", "疑似成交/成交阶段，必须人工确认收款与订单", None
            )

        missing = quote_missing(self.config, conversation_text, session)
        if missing >= self.config.business.quote_prerequisite_threshold and _asks_price(conversation_text):
            return ActionPlan(
                "转人工", True, "P1",
                f"报价前置信息缺失 {missing} 项，不允许自动报价",
                now + timedelta(days=1),
            )

        if flags_all and decision.intent == "真买":
            return ActionPlan(
                "触发逼单", False, "P1", "三面旗帜全亮，进入逼单窗口",
                now + timedelta(days=1),
            )

        if (
            temperature >= cfg.closing_temp
            and mode == "closing"
            and decision.intent == "真买"
            and STAGES.index(decision.stage) >= STAGES.index("报价谈判")
        ):
            return ActionPlan(
                "触发逼单", False, "P1", "温度进入 closing 区间且意图明确",
                now + timedelta(days=1),
            )

        if decision.intent == "比价" and _asks_price(conversation_text):
            return ActionPlan(
                "转人工", False, "P1", "比价客户问价，需人工选择报价口径",
                now + timedelta(days=1),
            )

        gaps = [q for q in decision.four_questions.values() if (q or {}).get("gap")]
        if len(gaps) >= 2 and STAGES.index(decision.stage) <= STAGES.index("需求确认"):
            return ActionPlan(
                "发文字", False, "P2", "关键信息缺口较多，先追问再推进",
                _next_followup(decision.stage, now),
            )

        if decision.objections:
            prio = "P1" if decision.intent == "真买" else "P2"
            return ActionPlan(
                "发文字", False, prio,
                f"存在异议：{'、'.join(decision.objections)}",
                _next_followup(decision.stage, now),
            )

        if decision.intent == "探路":
            return ActionPlan(
                "发文字", False, "P3", "探路客户，低成本维持互动",
                _next_followup(decision.stage, now),
            )

        return ActionPlan(
            "发文字", False, "P2", "正常推进", _next_followup(decision.stage, now)
        )

    # ---------------- 综合状态更新 ----------------
    def update_state(
        self,
        session: dict[str, Any],
        decision: DecisionResult,
        m6: CommitmentAssessment,
        store: Store,
        now: datetime,
    ) -> dict[str, Any]:
        temperature = self.apply_temperature(session, decision, m6, store, now)
        mode = self.resolve_mode(session, decision, temperature, m6, now)
        stage = decision.stage
        if all(getattr(decision, f) for f in FLAG_CLOSING) and decision.intent == "真买":
            if STAGES.index(stage) < STAGES.index("批量决策"):
                stage = "批量决策"
        if mode == "dead" and stage not in ("成交",):
            # 明确拒绝仍保留业务阶段，便于复盘，但不再自动动作
            pass
        data = dict(session.get("data") or {})
        data["m6"] = {
            "highest_currency": m6.highest_currency,
            "earlyvangelist": m6.earlyvangelist,
            "anti_patterns": m6.anti_patterns,
            "closing_triggers": m6.closing_triggers,
            "notes": m6.notes,
        }
        data["last_signals"] = decision.signals
        data["confidence_risk"] = decision.confidence_risk
        data["sub_scores"] = decision.sub_scores
        data["temperature_note"] = self.last_temperature_note
        updates = {
            "stage": stage,
            "intent": decision.intent,
            "confidence": decision.confidence,
            "temperature": temperature,
            "mode": mode,
            "four_questions": decision.four_questions,
            "objections": decision.objections,
            # gaps 落库必须是可读文本：只存 gap 字段本身的字符串，
            # 不能把整个四问 dict 塞进去（否则界面/上下文会出现 {'gap': ...} 原始串）
            "gaps": [txt for txt in (
                str((q or {}).get("gap") or "").strip()
                for q in decision.four_questions.values()
            ) if txt],
            "decision_chain": decision.decision_chain,
            "data": data,
            "temp_updated_at": now,
            "last_contact_at": now,
        }
        # 三面旗帜落在 data 里，便于工作台展示
        data["flags"] = {
            "budget": decision.budget_flag,
            "timeline": decision.timeline_flag,
            "authority": decision.authority_flag,
        }
        return updates


def normalize_decision(raw: dict[str, Any], session: dict[str, Any]) -> DecisionResult:
    if not isinstance(raw, dict):
        raise ValueError("决策输出不是 JSON 对象")

    stage = str(raw.get("stage") or session.get("stage") or "新客接入").strip()
    if stage not in STAGES:
        stage = session.get("stage") if session.get("stage") in STAGES else "新客接入"
    intent = str(raw.get("intent") or "探路").strip()
    if intent not in INTENTS:
        intent = "探路"
    confidence = str(raw.get("confidence") or "低").strip()
    if confidence not in CONFIDENCES:
        confidence = "低"

    four_raw = raw.get("four_questions") or {}
    if not isinstance(four_raw, dict):
        four_raw = {}
    four: dict[str, Any] = {}
    for key in ("q1_problem", "q2_decision", "q3_budget", "q4_timeline"):
        item = four_raw.get(key) or {}
        if not isinstance(item, dict):
            item = {"answer": str(item)}
        four[key] = {
            "answer": str(item.get("answer", "")),
            "evidence": str(item.get("evidence", "")),
            "confidence": str(item.get("confidence", "低")),
            "gap": str(item.get("gap", "")),
            "next_question": str(item.get("next_question", "")),
        }

    objections = raw.get("objections") or []
    if not isinstance(objections, list):
        objections = [str(objections)]
    objections = [str(o) for o in objections if str(o).strip()][:6]

    chain = raw.get("decision_chain") or {}
    if not isinstance(chain, dict):
        chain = {}
    chain = {
        "decision_maker": str(chain.get("decision_maker", "")),
        "influencers": [str(x) for x in (chain.get("influencers") or [])][:6],
        "process": str(chain.get("process", "")),
        "known": _as_bool(chain.get("known")),
    }

    signals_raw = raw.get("signals") or []
    if not isinstance(signals_raw, list):
        signals_raw = []
    signals: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in signals_raw:
        if not isinstance(item, dict):
            continue
        sig_type = str(item.get("type", "")).strip()
        if sig_type not in SIGNAL_DELTAS:
            continue
        topic = str(item.get("topic", "")).strip()
        key = (sig_type, topic)
        if key in seen:
            continue
        seen.add(key)
        signals.append(
            {"type": sig_type, "topic": topic, "quote": str(item.get("quote", "")).strip()}
        )

    sub_scores = raw.get("sub_scores") or {}
    if not isinstance(sub_scores, dict):
        sub_scores = {}

    return DecisionResult(
        stage=stage,
        intent=intent,
        confidence=confidence,
        four_questions=four,
        objections=objections,
        decision_chain=chain,
        budget_flag=_as_bool(raw.get("budget_flag")),
        timeline_flag=_as_bool(raw.get("timeline_flag")),
        authority_flag=_as_bool(raw.get("authority_flag")),
        next_move=str(raw.get("next_move", "")),
        now_should_not=str(raw.get("now_should_not", "")),
        confidence_risk=str(raw.get("confidence_risk", "")),
        signals=signals,
        sub_scores={k: float(v) for k, v in sub_scores.items() if _is_number(v)},
        raw=copy.deepcopy(raw),
    )


QUOTE_ALIASES: dict[str, list[str]] = {
    "产品型号": ["型号", "规格", "model", "spec"],
    "目标数量": ["数量", "件", "套", "吨", "pcs", "moq", "采购量"],
    "交期要求": ["交期", "多久", "到货", "lead", "发货时间"],
    "收货地区": ["收货", "城市", "地区", "省", "上海", "深圳", "浙江", "江苏", "广东", "北京"],
    "认证要求": ["认证", "ce", "ul", "rohs", "检测报告"],
}


def quote_status(
    config: Config, conversation_text: str, session: dict[str, Any]
) -> dict[str, list[str]]:
    """拆出已具备/缺失的报价前置信息，供报价助手与门控共用一套别名规则。"""
    text = (conversation_text or "").lower()
    present: list[str] = []
    missing: list[str] = []
    for item in config.business.quote_prerequisites:
        words = QUOTE_ALIASES.get(item, [item])
        if any(w in text for w in words):
            present.append(item)
        else:
            missing.append(item)
    return {"present": present, "missing": missing}


def quote_missing(config: Config, conversation_text: str, session: dict[str, Any]) -> int:
    """统计报价前置信息缺失项，规则固定，便于测试与审计。"""
    return len(quote_status(config, conversation_text, session)["missing"])


def _asks_price(text: str) -> bool:
    return bool(re.search(r"(价格|多少钱|报价|怎么卖|什么价|price|quote)", text or "", re.I))


def _next_followup(stage: str, now: datetime) -> datetime | None:
    cadence = STAGE_CADENCE_DAYS.get(stage)
    if not cadence:
        return None
    return now + timedelta(days=cadence[0])


def _raise_mode(mode: str, floor: str) -> str:
    order = ["nurture", "recovery", "sales", "closing"]
    if order.index(mode) < order.index(floor):
        return floor
    return mode


def _cap_mode(mode: str, ceiling: str) -> str:
    order = ["nurture", "recovery", "sales", "closing"]
    if order.index(mode) > order.index(ceiling):
        return ceiling
    return mode


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "y", "是")
    return False


def _is_number(value: Any) -> bool:
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None
