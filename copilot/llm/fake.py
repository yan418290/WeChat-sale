"""确定性 Fake 模型：用于沙盒演示与自动化测试。

它不是产品运行时的决策来源；生产环境由 OpenAI 兼容模型承担。这里用规则
模拟一个「比较像样的判断」，保证全链路可离线跑通。
"""

from __future__ import annotations

import json
import random

from ..models import RISK_WORDS
from .base import LLMError
PRICE_WORDS = ["价格", "多少钱", "报价", "怎么卖", "什么价", "价=", "price", "quote", "报价单"]
SPEC_WORDS = ["型号", "规格", "参数", "尺寸", "功率", "规格书", "spec", "材质"]
LEAD_WORDS = ["交期", "多久", "几天", "发货", "delivery", "lead time", "什么时候到"]
PAY_WORDS = ["付款", "账期", "预付", "定金", "payment", "月结"]
SAMPLE_WORDS = ["样品", "sample", "打样"]
CERT_WORDS = ["认证", "ce", "ul", "rohs", "certificate", "检测报告"]
COMPETITOR_WORDS = ["别家", "其他家", "竞品", "同行", "对比", "compare"]
EXPENSIVE_WORDS = ["贵", "价格高", "便宜点", "优惠", "折扣", "discount", "expensive"]
INTRO_WORDS = ["我们老板", "采购经理", "技术负责", "引荐", "介绍我们"]
BUDGET_WORDS = ["预算"]
TIMELINE_WORDS = ["紧急", "月底", "尽快", "这个月", "deadline", "urgent", "下周"]
AUTHORITY_WORDS = ["我决定", "我负责", "我说了算", "老板拍板", "采购是我"]
ORDER_WORDS = ["下单", "签合同", "付款了", "已付", "打款", "po", "订单确认"]
STALL_WORDS = ["再看看", "再考虑", "以后再说", "暂时不需要", "有需要联系"]
NEGATIVE_WORDS = ["不感兴趣", "别发了", "不要再联系", "拉黑"]


class FakeProvider:
    name = "fake"
    # 由 create_provider 回退创建时写入回退原因；手工构造时为空
    fallback_reason = ""

    def __init__(self, fail_times: int = 0, fail_always: bool = False):
        self.fail_times = fail_times
        self.fail_always = fail_always
        self.calls = 0

    def _maybe_fail(self) -> None:
        self.calls += 1
        if self.fail_always:
            raise LLMError("fake: 模拟模型持续失败")
        if self.fail_times > 0:
            self.fail_times -= 1
            raise LLMError("fake: 模拟模型临时失败")

    def complete_json(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 1200,
        temperature: float = 0.2,
        model: str = "",
    ) -> tuple[dict, int]:
        self._maybe_fail()
        if "M11-客户" in system:
            return self._roleplay_customer(user), 90
        if "M11-评分" in system:
            return {"scores": {}, "retraining": []}, 180
        if "话术" in system or "M7" in system:
            return self._scripts(user), 180
        if "M3+M4" in system or "客户状态" in system:
            return self._judge(user), 320
        if "聊天记录" in system or "导入" in system:
            return self._import_summary(user), 260
        return self._scripts(user), 180

    def complete_text(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 800,
        temperature: float = 0.5,
        model: str = "",
    ) -> tuple[str, int]:
        self._maybe_fail()
        return "好的，我整理一下后回复您。", 40

    # ---------------- M3+M4 ----------------
    def _judge(self, user: str) -> dict:
        text = _customer_text(user).lower()
        has = lambda words: any(w in text for w in words)  # noqa: E731

        signals: list[dict[str, str]] = [{"type": "replied", "topic": "", "quote": ""}]
        if has(PRICE_WORDS):
            signals.append({"type": "asked_pricing", "topic": "价格", "quote": _find(text, PRICE_WORDS)})
        if has(SPEC_WORDS):
            signals.append({"type": "asked_spec", "topic": "规格", "quote": _find(text, SPEC_WORDS)})
        if has(LEAD_WORDS):
            signals.append({"type": "asked_leadtime", "topic": "交期", "quote": _find(text, LEAD_WORDS)})
        if has(PAY_WORDS):
            signals.append({"type": "asked_payment", "topic": "付款", "quote": _find(text, PAY_WORDS)})
        if has(SAMPLE_WORDS):
            signals.append({"type": "asked_sample", "topic": "样品", "quote": _find(text, SAMPLE_WORDS)})
        if has(CERT_WORDS):
            signals.append({"type": "asked_cert", "topic": "认证", "quote": _find(text, CERT_WORDS)})
        if has(INTRO_WORDS):
            signals.append({"type": "contact_intro", "topic": "决策人", "quote": _find(text, INTRO_WORDS)})
        if has(EXPENSIVE_WORDS):
            signals.append({"type": "too_expensive", "topic": "价格", "quote": _find(text, EXPENSIVE_WORDS)})
        if has(COMPETITOR_WORDS):
            signals.append({"type": "competitor", "topic": "竞品", "quote": _find(text, COMPETITOR_WORDS)})
        if has(STALL_WORDS):
            signals.append({"type": "bad_timing", "topic": "时机", "quote": _find(text, STALL_WORDS)})
        if has(NEGATIVE_WORDS):
            signals.append({"type": "not_interested", "topic": "", "quote": _find(text, NEGATIVE_WORDS)})

        risk = has(RISK_WORDS)
        if risk:
            intent = "风险"
            signals = [s for s in signals if s["type"] not in ("asked_pricing", "asked_spec")]
        elif has(NEGATIVE_WORDS):
            intent = "比价" if has(PRICE_WORDS + EXPENSIVE_WORDS) else "探路"
        elif has(PRICE_WORDS + COMPETITOR_WORDS + EXPENSIVE_WORDS):
            intent = "比价"
        elif has(PRICE_WORDS + SPEC_WORDS + LEAD_WORDS + PAY_WORDS + SAMPLE_WORDS + ORDER_WORDS):
            intent = "真买"
        elif len(text) > 40 and has(SPEC_WORDS):
            intent = "真买"
        else:
            intent = "探路"

        budget = has(BUDGET_WORDS)
        timeline = has(TIMELINE_WORDS)
        authority = has(AUTHORITY_WORDS + ["老板", "采购经理", "技术负责"])
        if has(ORDER_WORDS):
            stage = "疑似成交"
        elif authority and budget and timeline:
            stage = "批量决策"
        elif has(SAMPLE_WORDS):
            stage = "样品验证"
        elif has(PRICE_WORDS):
            stage = "报价谈判" if has(SPEC_WORDS + LEAD_WORDS) else "方案匹配"
        elif has(SPEC_WORDS + LEAD_WORDS):
            stage = "需求确认"
        elif len(text.strip()) <= 8 and not signals[1:]:
            stage = "新客接入"
        else:
            stage = "需求确认"
        if risk:
            stage = "需求确认"

        objections = []
        if has(EXPENSIVE_WORDS):
            objections.append("价格")
        if has(COMPETITOR_WORDS):
            objections.append("竞品对比")
        if has(LEAD_WORDS + ["太慢", "来不及"]):
            objections.append("交期")
        if has(["质量", "靠谱", "信任", "售后"]):
            objections.append("质量/信任")
        if has(["账期", "月结", "赊账"]):
            objections.append("付款条款")
        if has(STALL_WORDS):
            objections.append("拖延")

        gaps = []
        if not has(SPEC_WORDS + ["用在", "场景"]):
            gaps.append("客户要解决的具体问题/使用场景")
        if not (authority or has(INTRO_WORDS)):
            gaps.append("决策人是谁")
        if not budget:
            gaps.append("预算范围")
        if not timeline:
            gaps.append("期望时间")
        if has(PRICE_WORDS) and not has(["数量", "pcs", "件", "套", "吨"]):
            gaps.append("目标数量")

        four = {
            "q1_problem": {
                "answer": "客户在比较价格与规格" if intent == "比价" else "客户初步了解产品",
                "evidence": _find(text, PRICE_WORDS + SPEC_WORDS) or "首条消息",
                "confidence": "中",
                "gap": "" if "客户要解决的具体问题/使用场景" not in gaps else "使用场景未确认",
                "next_question": "您主要用在什么场景？对哪项参数最在意？",
            },
            "q2_decision": {
                "answer": "已出现决策相关角色" if authority else "决策人未确认",
                "evidence": _find(text, AUTHORITY_WORDS + INTRO_WORDS) or "无",
                "confidence": "中" if authority else "低",
                "gap": "" if authority else "不知道谁拍板",
                "next_question": "这个项目除了您，还需要哪位同事一起确认？",
            },
            "q3_budget": {
                "answer": "已提及预算" if budget else "预算未确认",
                "evidence": _find(text, BUDGET_WORDS) or "无",
                "confidence": "中" if budget else "低",
                "gap": "" if budget else "预算未知",
                "next_question": "这个项目的预算区间大概是多少？",
            },
            "q4_timeline": {
                "answer": "已有关键时间点" if timeline else "时间要求未确认",
                "evidence": _find(text, TIMELINE_WORDS) or "无",
                "confidence": "中" if timeline else "低",
                "gap": "" if timeline else "时间未知",
                "next_question": "您希望什么时候到货/上线？",
            },
        }

        next_move = "先补齐关键信息，不主动报价"
        if risk:
            next_move = "转人工核实对方身份与交易风险"
        elif intent == "真买" and (budget or timeline):
            next_move = "围绕已确认需求给出下一步方案与样品安排"
        elif has(PRICE_WORDS):
            next_move = "先确认数量与交期，再给出报价口径"
        elif objections:
            next_move = f"先处理「{objections[0]}」顾虑"

        return {
            "stage": stage,
            "intent": intent,
            "confidence": "中" if intent in ("真买", "比价") else "低",
            "four_questions": four,
            "objections": objections,
            "decision_chain": {
                "decision_maker": "疑似客户本人" if authority else "未确认",
                "influencers": ["采购"] if authority else [],
                "process": "未确认" if not authority else "客户可主导",
                "known": bool(authority),
            },
            "budget_flag": bool(budget),
            "timeline_flag": bool(timeline),
            "authority_flag": bool(authority),
            "next_move": next_move,
            "now_should_not": "不要主动报底价或承诺账期" if not authority else "不要跨过客户直接找老板",
            "confidence_risk": "如果误判，可能把比价客当真买客，过早报价",
            "signals": signals,
            "sub_scores": {"need": 3 if len(gaps) < 3 else 1, "capability": 2},
        }

    # ---------------- M7 话术 ----------------

    # 人设池：每次随机抽 3 个组合，保证不同批次给出的组合不固定。
    # key 是人设标签，value 是该人设下各异议场景的文案模板。
    def _scripts(self, user: str) -> dict:
        text = _customer_text(user).lower()
        has = lambda words: any(w in text for w in words)  # noqa: E731
        if has(["太贵", "贵", "价格高", "折扣", "优惠"]):
            pool = {
                "老友直说": "别急，先别比价格。您要多少个？量大了这事好商量。",
                "专业顾问": "价格高低取决于您对比的配置。您现在看的竞品是什么规格？我们按同口径给您算总成本，通常交付稳定性能省下后面一截维护费用。",
                "干脆收口": "价格要谈就先把数量定下来。您报个数，我明天给您两个可选方案，选一个就能走。",
                "直脾气": "实话实说，光砍价没意义。您到底卡在单价还是总价？我直接给您拆开算。",
                "过来人": "干这行这么多年，我见过太多光图便宜最后返工的。咱先看配置对不对，价格我给您个实在的。",
                "数据控": "单看报价容易踩坑。同等规格下我们返修率低 3 个点，按您的用量算，一年省下的售后成本比差价还多。",
            }
        elif has(["交期", "发货", "多久"]):
            pool = {
                "老友直说": "好说，您几号要？我先帮您占产能，到点给您。",
                "专业顾问": "交期和数量、规格强相关。按您目前的用量，常规排产是稳定的；先把规格和数量锁住，我可以帮您争取优先排产。",
                "干脆收口": "把数量和到货日期发我，我今天下班前给您一个能写进合同的节点。",
                "直脾气": "别绕，您最晚哪天必须到货？我按这个倒排产期，行就是行，不行我马上告诉您。",
                "过来人": "交期这东西，口头保证没用。咱们把节点写死：锁定规格当天起算，我给您盯排产。",
                "数据控": "同类订单我们平均一周内交付，您的量加急还能再快。先把数量定下来，我给您一个准确日期。",
            }
        elif has(["样品", "打样"]):
            pool = {
                "老友直说": "可以寄，您收货地址发我，我先安排一份过去，您上手看看再说。",
                "专业顾问": "先打样是稳妥的做法，能提前验证参数，降低批量风险。把您最在意的两三项指标告诉我，我按这个标准准备样品。",
                "干脆收口": "型号加地址发我，今天就走样品流程，三天内到。",
                "直脾气": "看一百张图不如上手摸一次。地址给我，样我出，您就说行不行。",
                "过来人": "我以前也吃过没打样的亏。先把关键指标列出来对样，省得批量了才发现对不上。",
                "数据控": "样品验收盯三个指标：尺寸公差、材质、耐用次数。我随样附检测数据，您对着验收。",
            }
        elif has(["再看看", "考虑", "以后"]):
            pool = {
                "老友直说": "行，不催您。您还在纠结哪一点？我给您补份资料就撤。",
                "专业顾问": "决策谨慎是对的。建议先验证风险最高的一项——比如先小批量试，验证不过您也不损失什么，我们把这个先安排了。",
                "干脆收口": "那这样：我下周二给您一版方案，您看一眼，行就推，不行就停，不再打扰。",
                "直脾气": "说白了您是哪里不放心？直接讲，我一次给您说透，省得来回耗。",
                "过来人": "这种时候拖着最耽误事。我以前都是先把最小的一步走完，风险小、决策也快。",
                "数据控": "拖一周的成本往往比试错高。同类客户小步试单的复购率明显更高，先试一批怎么样？",
            }
        elif has(["回扣", "返点", "账户", "水单", "免费样品"]):
            variants = [{"label": "合规回复", "text": "这个情况我需要和负责人确认后再回复您，请稍等。"}]
            return {"variants": variants, "conclusion": {}, "diagnosis": {}, "questions": [], "followup_plan": {}}
        else:
            pool = {
                "老友直说": "您这货主要用在哪儿？我跟您说个最对路的搭配。",
                "专业顾问": "基于您所在的场景，我整理了两条最相关的要点，帮您先把判断依据摆清楚，避免信息太杂影响决策。",
                "干脆收口": "约个 15 分钟通话吧，您定今天还是明天，我直接把方案给您过一遍。",
                "直脾气": "咱别客气了，您到底想解决什么问题？一句话，我直接给您答案。",
                "过来人": "我服务过不少和您情况像的客户，第一步都是先把场景摸清，我给您讲讲他们的走法。",
                "数据控": "先把三个数定下来：用量、预算区间、时间点。有这三个数，方案立刻能出。",
            }
        keys = random.sample(list(pool), 3)
        variants = [{"label": k, "text": pool[k]} for k in keys]
        return {"variants": variants, "followup_plan": {"next": "等待客户回复", "wait_hours": 24}}

    # ---------------- M11 销售陪练 ----------------
    def _roleplay_customer(self, user: str) -> dict:
        payload = _payload_after(user, "请基于以下陪练上下文输出 JSON：")
        text = str(payload.get("销售新回复") or "") if isinstance(payload, dict) else user
        has = lambda words: any(w in text for w in words)  # noqa: E731
        if has(["保证", "百分百", "最低价", "底价", "回扣", "返点"]):
            reply = "你别把话说太满，我最怕这种保证。你先说清楚做不到怎么办。"
        elif has(["便宜", "优惠", "价格高", "折扣", "贵"]):
            reply = "价格还是偏高，别家给我报得更低，你能给到什么价位？"
        elif has(["案例", "效果", "客户", "实测"]):
            reply = "案例可以发我看看，不过我还是要和别家对比一下。"
        elif has(["交期", "发货", "什么时候到", "多久"]):
            reply = "交期能保证吗？我这边时间很紧，拖不起。"
        elif "?" in text or "？" in text or has(["吗", "什么", "多少", "怎么", "哪"]):
            reply = "这个我得再确认一下。你先说说，你们和别家比到底有什么优势？"
        elif has(["下一步", "确认", "约", "方案", "发您", "资料"]):
            reply = "可以，那你先把方案发我，我看完再回复你。"
        else:
            reply = "嗯，你继续说。"
        return {"reply": reply, "revealed": "", "objection": ""}

    # ---------------- 存量导入 ----------------
    def _import_summary(self, user: str) -> dict:
        text = user.lower()
        has = lambda words: any(w in text for w in words)  # noqa: E731
        stage = "报价谈判" if has(["价格", "报价"]) else "需求确认"
        intent = "比价" if has(["贵", "别家"]) else ("真买" if has(["数量", "交期"]) else "探路")
        temp = 55 if intent == "真买" else (45 if intent == "比价" else 30)
        return {
            "profile": {
                "company_or_person": "未识别",
                "role": "未识别",
                "needs": "客户关注产品规格与价格" if has(["规格", "价格"]) else "需求待确认",
                "budget": "已提及预算" if has(["预算"]) else "未知",
                "timeline": "已提及时间" if has(["交期", "月底"]) else "未知",
                "decision_role": "未识别",
            },
            "timeline": [
                {"date": "历史记录", "event": "客户首次咨询产品"},
                {"date": "历史记录", "event": "双方围绕规格与价格沟通"},
            ],
            "objections": ["价格"] if has(["贵"]) else [],
            "key_quotes": [_find(text, ["价格", "交期", "数量"]) or "历史聊天记录"],
            "stage": stage,
            "intent": intent,
            "temperature": temp,
            "summary": "从历史聊天看，客户已有明确产品关注点，需补齐决策人和时间信息后推进。",
        }


def _payload_after(user: str, marker: str) -> dict:
    if marker not in user:
        return {}
    try:
        payload = json.loads(user.split(marker, 1)[1])
    except (ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _customer_text(user: str) -> str:
    """只取客户原话，避免提示词模板里的枚举值干扰规则匹配。"""
    lines = user.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("本次客户新消息："):
            _, _, first = line.partition("：")
            collected = [first]
            for nxt in lines[i + 1 :]:
                if nxt.strip() == "请输出 JSON。":
                    break
                collected.append(nxt)
            return "\n".join(collected)
    marker = "请基于以下上下文生成话术 JSON："
    if marker in user:
        try:
            payload = json.loads(user.split(marker, 1)[1])
        except (ValueError, TypeError):
            return ""
        if isinstance(payload, dict):
            return str(payload.get("客户消息") or "")
        return ""
    return user


def _find(text: str, words: list[str]) -> str:
    for w in words:
        idx = text.find(w)
        if idx >= 0:
            start = max(0, idx - 12)
            return text[start : idx + len(w) + 8].replace("\n", " ").strip()
    return ""
