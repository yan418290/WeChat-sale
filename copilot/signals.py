"""M6 承诺信号与反模式（规则实现，不依赖模型）。

参考 commitment-signal-evaluator：真正的成交信号是「用时间、名誉或金钱做出承诺」，
纯夸奖没有下一步动作是最典型的伪信号。
"""

from __future__ import annotations

import re

from .models import RISK_WORDS, CommitmentAssessment, CommitmentSignal

MONEY_WORDS = ["定金", "订金", "预付", "首付", "付款", "打款", "合同", "下单", "采购订单", "保证金", "样品费", "po", "deposit", "purchase order"]
TIME_WORDS = ["下周", "明天", "周一", "周二", "周三", "周四", "周五", "这个月", "月底", "下午", "上午", "3点", "三点", "会议", "约个", "拜访", "电话", "demo", "演示", "walkthrough"]
REPUTATION_WORDS = ["引荐", "介绍给", "转介绍", "我们老板", "采购经理", "技术负责", "总监", "负责人", "同事", "intro", "refer"]
PRAISE_WORDS = ["专业", "厉害", "不错", "很好", "靠谱", "优秀", "impressive", "great", "good"]
NEXT_STEP_WORDS = ["下一步", "怎么推进", "流程", "接下来", "发我", "安排", "麻烦", "能否", "可以发"]
STALL_WORDS = ["再看看", "再考虑", "以后再说", "暂时不需要", "有需要联系", "再想想"]
NEGATIVE_WORDS = ["不感兴趣", "别发了", "不要再联系", "拉黑"]
# 「不需要」要分语境：去掉某项要求（不需要发票）或在问条件（不需要定金吗）都不是拒绝
_BENIGN_NOT_NEED = re.compile(
    r"不需要(?:了|的)?(?:发票|开票|包装|送货|安装|修改|更改|定制|样品|打样|加急|换|更换|物流|运费|"
    r"质保|保修|说明书|标签|贴牌|认证|检测|模具|定金|预付|着急|急|税|礼盒|分装|印刷|打标|改)"
)
# 「暂时/目前不需要」是拖延而非明确拒绝，走 soft_no 即可，不能直接判死
_SOFT_NOT_NEED = re.compile(r"(?:暂时|目前|现在|近期|先|今年|这季|这一批|这次)(?:都|还|先)?不需要")
COMPETITOR_WORDS = ["别家", "其他家", "竞品", "同行", "对比", "compare"]
BUDGET_WORDS = ["预算"]
TIMELINE_WORDS = ["紧急", "月底", "尽快", "这个月", "deadline", "urgent", "下周"]
AUTHORITY_WORDS = ["我决定", "我负责", "我说了算", "老板拍板", "采购是我", "我们老板", "采购经理"]


def assess(text: str, days_since_inbound: int | None = None) -> CommitmentAssessment:
    text = (text or "").lower()
    has = lambda words: any(w in text for w in words)  # noqa: E731
    signals: list[CommitmentSignal] = []
    anti: list[str] = []

    if has(RISK_WORDS):
        anti.append("risk_request")

    if is_explicit_rejection(text):
        signals.append(CommitmentSignal("opted_out", quote=_quote(text, ["不需要", *NEGATIVE_WORDS])))
        anti.append("explicit_rejection")
    elif _SOFT_NOT_NEED.search(text):
        signals.append(CommitmentSignal("not_interested", quote=_quote(text, ["不需要"])))

    if has(MONEY_WORDS):
        signals.append(CommitmentSignal("commitment_money", "成交条件", _quote(text, MONEY_WORDS), "money"))
    if has(TIME_WORDS) and (has(NEXT_STEP_WORDS) or has(["约", "会议", "demo", "演示"])):
        signals.append(CommitmentSignal("commitment_time", "时间", _quote(text, TIME_WORDS), "time"))
    if has(REPUTATION_WORDS):
        signals.append(CommitmentSignal("commitment_reputation", "决策链", _quote(text, REPUTATION_WORDS), "reputation"))
    if has(NEXT_STEP_WORDS):
        signals.append(CommitmentSignal("next_step_ask", "推进", _quote(text, NEXT_STEP_WORDS)))
    if has(["定金", "订金", "预付"]):
        signals.append(CommitmentSignal("deposit_offer", "付款", _quote(text, ["定金", "订金", "预付"]), "money"))
    if has(["试单", "小批量", "试用"]):
        signals.append(CommitmentSignal("trial_request", "试单", _quote(text, ["试单", "小批量", "试用"])))
    if has(["下单", "采购", "签合同"]):
        signals.append(CommitmentSignal("purchase_intent", "采购", _quote(text, ["下单", "采购", "签合同"])))
    if has(["引荐", "介绍给", "转介绍"]):
        signals.append(CommitmentSignal("intro_offer", "决策链", _quote(text, ["引荐", "介绍给", "转介绍"]), "reputation"))

    compliments = has(PRAISE_WORDS)
    if compliments:
        signals.append(CommitmentSignal("compliment", "夸奖", _quote(text, PRAISE_WORDS)))
        if not (has(NEXT_STEP_WORDS) or has(TIME_WORDS) or has(MONEY_WORDS) or has(REPUTATION_WORDS)):
            anti.append("compliment_without_next_step")

    if has(STALL_WORDS):
        anti.append("stalling")
        if not (has(TIME_WORDS) or has(MONEY_WORDS)):
            anti.append("soft_no")

    if days_since_inbound is not None:
        if days_since_inbound >= 7:
            anti.append("zombie_7d")
        elif days_since_inbound >= 3:
            anti.append("ghosted_3d")

    highest = "none"
    for level in ("money", "time", "reputation"):
        if any(s.currency == level for s in signals):
            highest = level
            break

    if highest == "money":
        early = "high"
    elif highest == "time":
        early = "potential"
    elif anti and "compliment_without_next_step" in anti:
        early = "unlikely"
    else:
        early = "unknown"

    triggers: list[str] = []
    if has(BUDGET_WORDS):
        triggers.append("预算确认")
    if has(AUTHORITY_WORDS) or has(REPUTATION_WORDS):
        triggers.append("决策人出现")
    if has(TIMELINE_WORDS):
        triggers.append("时间紧迫")
    if has(COMPETITOR_WORDS):
        triggers.append("竞品对比")
    if has(["合同", "定金", "订金", "下单", "付款"]):
        triggers.append("成交条件出现")

    notes = []
    if "compliment_without_next_step" in anti:
        notes.append("客户只是夸奖，未给出时间/名誉/金钱承诺")
    if "soft_no" in anti:
        notes.append("出现拖延话术，需要低成本跟进")
    if "risk_request" in anti:
        notes.append("出现高风险诉求，禁止自动回复")

    return CommitmentAssessment(
        highest_currency=highest,
        signals=signals,
        anti_patterns=anti,
        earlyvangelist=early,
        closing_triggers=triggers,
        notes="；".join(notes),
    )


def is_explicit_rejection(text: str) -> bool:
    """客户明确表示不要再联系，才算拒绝。

    「不需要发票」「不需要修改」只是去掉某项要求；「暂时不需要」是拖延（soft_no）；
    这些都不能把客户判死。
    """
    low = (text or "").lower()
    if any(w in low for w in NEGATIVE_WORDS):
        return True
    if _SOFT_NOT_NEED.search(low):
        return False
    # 逐处检查：只要有一处是明确拒绝（不需要了 / 不需要，谢谢），就算拒绝
    for m in re.finditer("不需要", low):
        if not _BENIGN_NOT_NEED.match(low, m.start()):
            return True
    return False


def is_price_negotiation(text: str) -> bool:
    return bool(re.search(r"(便宜|优惠|折扣|底价|最低价|让价|再降|discount)", text or "", re.I))


def _quote(text: str, words: list[str], width: int = 18) -> str:
    for w in words:
        idx = text.find(w)
        if idx >= 0:
            return text[max(0, idx - 8) : idx + width].replace("\n", " ").strip()
    return ""
