"""领域模型、枚举常量与判定规则常量。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

# ---- 十阶段（M5）----
STAGES: list[str] = [
    "新客接入",
    "需求确认",
    "方案匹配",
    "报价谈判",
    "样品验证",
    "小批量试单",
    "批量决策",
    "疑似成交",
    "成交",
    "复购推荐",
]

INTENTS = ["真买", "比价", "探路", "风险"]
CONFIDENCES = ["高", "中", "低"]
MODES = ["nurture", "sales", "closing", "recovery", "dead", "won"]
CHANNELS = ["wecom", "wechat"]
ACTION_TYPES = ["发文字", "转人工", "触发逼单", "停止跟进", "售后跟进", "复购回访", "建议打电话"]

# M5 阶段默认跟进节奏（键为阶段名，值为需要跟进的间隔天数）
STAGE_CADENCE_DAYS: dict[str, list[int]] = {
    "新客接入": [1],
    "需求确认": [3],
    "方案匹配": [2],
    "报价谈判": [2],
    "样品验证": [3],
    "小批量试单": [3],
    "批量决策": [3],
    "疑似成交": [1],
    "成交": [30],
    "复购推荐": [7, 30],
}

# M4 信号 → 温度增量。只允许这些信号影响温度，避免模型随意加分。
SIGNAL_DELTAS: dict[str, float] = {
    "asked_pricing": 15.0,       # 强正向：问价
    "asked_spec": 10.0,          # 问参数/型号
    "asked_leadtime": 10.0,      # 问交期
    "asked_payment": 12.0,       # 问付款方式
    "asked_sample": 15.0,        # 要样品
    "asked_cert": 8.0,           # 问认证
    "booked_demo": 20.0,         # 约了演示/看厂
    "viewed_content": 3.0,       # 看过资料
    "replied": 2.0,              # 有效回复
    "clicked_link": 3.0,
    "contact_intro": 12.0,       # 引荐决策人
    "commitment_time": 8.0,      # 承诺时间（下次会议等）
    "commitment_reputation": 12.0,
    "commitment_money": 25.0,    # 承诺金钱（订金/预付款）
    "too_expensive": -15.0,
    "competitor": -10.0,
    "bad_timing": -10.0,
    "not_interested": -30.0,
    "ghosted_3_days": -10.0,
    "ghosted_7_days": -20.0,
    "opted_out": -100.0,
    "compliment_only": 0.0,      # 纯夸奖不加分
}

# 允许进入逼单的温度门槛之外的「三面旗帜」
FLAG_CLOSING = ("budget_flag", "timeline_flag", "authority_flag")

GUARD_PASS = "pass"
GUARD_LOW_RISK = "low_risk"
GUARD_BLOCK = "block"
GUARD_SEVERITY = {GUARD_PASS: 0, GUARD_LOW_RISK: 1, GUARD_BLOCK: 2}

# ---- 合规词表单一来源：门控、信号规则、提示词与 Fake 模型共用，避免各处各写一份 ----
# 客户消息里的高风险交易请求（回扣 / 私账 / 水单 / 样品 / 走私避税）
RISK_WORDS: list[str] = [
    "回扣", "返点", "私人账户", "个人账户", "水单", "免费样品", "走私", "避税",
]
# 话术里不能出现的绝对化/夸大表述（SCRIPT / CALL 提示词与陪练共用基础集）
OVERCLAIM_WORDS: list[str] = ["保证", "百分百", "最低价", "底价", "免费"]
SCRIPT_FORBIDDEN_WORDS: list[str] = OVERCLAIM_WORDS + ["成本价", "赠品"]
CALL_FORBIDDEN_WORDS: list[str] = list(OVERCLAIM_WORDS)
PLAYBOOK_RISK_WORDS: list[str] = OVERCLAIM_WORDS + ["回扣", "返点", "走私", "避税"]
# 门控敏感词：命中即降级为低风险，必须人工确认
DRAFT_SENSITIVE_WORDS: list[str] = [
    "底价", "成本价", "最低价", "保证", "百分百", "100%", "承诺",
    "免费", "赠品", "竞品", "别家", "同行", "官网价", "内部价",
]


@dataclass
class IncomingMessage:
    channel: str
    customer_key: str
    text: str
    customer_name: str = ""
    msg_type: str = "text"  # text/voice/image/file/link
    meta: dict[str, Any] = field(default_factory=dict)
    occurred_at: datetime | None = None
    external_id: str = ""


@dataclass
class SendResult:
    success: bool
    error: str = ""
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class CommitmentSignal:
    type: str
    topic: str = ""
    quote: str = ""
    currency: Literal["none", "time", "reputation", "money"] = "none"


@dataclass
class CommitmentAssessment:
    """M6 承诺信号评估结果。"""

    highest_currency: str = "none"
    signals: list[CommitmentSignal] = field(default_factory=list)
    anti_patterns: list[str] = field(default_factory=list)
    earlyvangelist: str = "unknown"  # high/potential/unlikely/unknown
    closing_triggers: list[str] = field(default_factory=list)
    notes: str = ""


@dataclass
class DecisionResult:
    """M3+M4 合并输出（已通过 schema 校验）。"""

    stage: str
    intent: str
    confidence: str
    four_questions: dict[str, Any]
    objections: list[str]
    decision_chain: dict[str, Any]
    budget_flag: bool
    timeline_flag: bool
    authority_flag: bool
    next_move: str
    now_should_not: str
    confidence_risk: str
    signals: list[dict[str, str]]
    sub_scores: dict[str, float] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class GuardResult:
    decision: str
    reasons: list[str] = field(default_factory=list)
    matched: list[str] = field(default_factory=list)

    @property
    def severity(self) -> int:
        return GUARD_SEVERITY[self.decision]


@dataclass
class ActionPlan:
    action_type: str
    needs_human: bool
    priority: str  # 🚩 / P1 / P2 / P3
    reason: str
    next_followup_at: datetime | None = None


@dataclass
class HandlingResult:
    status: str  # buffered/decided/sent/pending/collected_only/stale/ignored
    customer_id: int | None = None
    pending_id: int | None = None
    reply_text: str = ""
    decision: DecisionResult | None = None
    guard: GuardResult | None = None
    plan: ActionPlan | None = None
    message: str = ""
