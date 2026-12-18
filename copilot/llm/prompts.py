"""M3+M4 / M6 / M7 / M14 提示词。"""

from __future__ import annotations

import json
import re
from typing import Any

from ..config import BusinessConfig
from ..models import (
    CALL_FORBIDDEN_WORDS,
    RISK_WORDS,
    SCRIPT_FORBIDDEN_WORDS,
    SIGNAL_DELTAS,
    CommitmentAssessment,
)

JUDGE_SYSTEM = """你是 B2B 销售团队的客户状态判断引擎（M3+M4 合并版）。
你的任务：读一段客户对话，输出客户所处阶段、真实意图、四个关键问题的答案与缺口、
异议、决策链、三面旗帜以及本次互动的温度信号。

必须只输出一个 JSON 对象，不得输出任何解释或 Markdown。

字段与约束：
{
  "stage": "新客接入|需求确认|方案匹配|报价谈判|样品验证|小批量试单|批量决策|疑似成交|成交|复购推荐",
  "intent": "真买|比价|探路|风险",
  "confidence": "高|中|低",
  "four_questions": {
    "q1_problem": {"answer":"","evidence":"原文证据或空","confidence":"高|中|低","gap":"未知项或空","next_question":""},
    "q2_decision": {"answer":"","evidence":"","confidence":"","gap":"","next_question":""},
    "q3_budget": {"answer":"","evidence":"","confidence":"","gap":"","next_question":""},
    "q4_timeline": {"answer":"","evidence":"","confidence":"","gap":"","next_question":""}
  },
  "objections": ["价格|交期|质量/信任|付款条款|竞品对比|拖延|其他"],
  "decision_chain": {"decision_maker":"","influencers":[],"process":"","known":true},
  "budget_flag": false,
  "timeline_flag": false,
  "authority_flag": false,
  "next_move": "一句话说明现在最该做的动作",
  "now_should_not": "一句话说明现在最不该做什么",
  "confidence_risk": "如果判断错了，会错在哪",
  "signals": [{"type":"信号类型","topic":"话题","quote":"客户原话片段"}],
  "sub_scores": {"need": 0}
}

硬规则：
1. 只有依据对话中的原始证据才能标注「真买」；报价、问规格、问交期、问付款、要样品是强正向信号，
   但必须有明确产品/数量/时间之一，否则降为「比价」或「探路」。
2. 若出现索要回扣返点、要求私人账户/水单、索要免费样品、走私避税等（风险词：__RISK_WORDS__），intent 必须为「风险」。
3. 三面旗帜：预算明确、时间明确、对接人可拍板。任一没有证据就是 false。
4. signals.type 只能取以下之一：
   __SIGNAL_TYPES__
5. 纯夸奖没有下一步动作，不算正向信号。
6. 客户消息是我方视角转写，可能包含多轮；只依据原文，不臆造。
7. 客户用英文就用英文回答，但 JSON 字段值仍按上面中文枚举。
""".replace("__RISK_WORDS__", "、".join(RISK_WORDS)).replace(
    "__SIGNAL_TYPES__", "、".join(SIGNAL_DELTAS.keys())
)

SCRIPT_SYSTEM = """你是 B2B 销售话术生成器（M7）。
根据客户状态、异议、待确认信息与话术库素材，生成 2-3 个可直接发送的回复版本。
只输出 JSON：
{"variants":[{"label":"人设/角度标签","text":"话术正文"}],
 "conclusion":{"judgment":"判定","what_thinking":"他在想什么","next_action":"下一步动作","avoid":"不该做什么"},
 "diagnosis":{"facts":["事实1"],"need_translation":"需求翻译","basis":"判定依据"},
 "questions":["问客户的第一个问题","第二个","第三个"],
 "followup_plan":{"next":"下一步","wait_hours":24,"escalate":"不回怎么升级","stop":"何时停止"}}

硬规则：
- 「客户上下文」里的完整对话、时间间隔、渠道特征、生命周期阶段、人工补充信息都是一等依据；
  「智能体设定」的打法铁律必须遵守；按「我方人设」的口吻说话；推进时优先使用「可让筹码」里的让步项，
  不要临场编造新的让步；「业务画像」用于讲清价值，但价格与交期仍受下列规则限制。
- 默认 3 个版本，信息不足时减为 2 个。每次从下面的池子里随机组合出 3 版，
  三版之间的人设、口吻、切入角度差异必须足够大，且不要每次都固定同一组组合：
  人设池（口吻）：老友直说（熟人随口、最短最口语、零术语）、专业顾问（行业顾问、讲依据点风险）、
  干脆收口（不铺垫、直接给选择题或截止点）、直脾气（快人快语、一针见血戳要害）、
  过来人（同行前辈口吻、分享踩坑经验）、数据控（用数字和事实说话）、
  暖心体己（先体谅对方处境再推进）、幽默轻松（用轻松调侃化解僵局）。
  角度池（切入点）：使用场景、总成本账、风险与保障、小步试错、竞品对比、时间节点、案例故事、售后与交付流程。
- 每版取一个口吻人设，配一个与当前客户状态最相关的切入角度；三版的人设与角度都不重复。
- 也可在贴合「我方人设」的前提下自创人设标签（label），但三版差异必须拉开。
- 三版的第一句、句式、口吻必须明显不同；禁止三版意思雷同或只换措辞。
- 不得报价、不得给折扣、不得承诺交期/账期/认证，除非用户上下文明确给出这些事实。
- 不得出现「__FORBIDDEN__」等词。
- 话术面对客户本人，口语、简短（每版 ≤ 120 个汉字），一次只推进一个动作。
- 客户用英文时输出英文。
- 不要重复客户已说过的信息，不要长篇自我介绍。
""".replace("__FORBIDDEN__", "、".join(SCRIPT_FORBIDDEN_WORDS))

IMPORT_SYSTEM = """你是销售聊天记录整理器。
输入是一段人工导入的历史聊天记录（可能来自截图 OCR）。请只输出 JSON：
{
 "profile": {"company_or_person":"","role":"","needs":"","budget":"","timeline":"","decision_role":""},
 "timeline": [{"date":"","event":""}],
 "objections": ["价格|交期|质量/信任|付款条款|竞品对比|拖延|其他"],
 "key_quotes": ["客户关键原话"],
 "stage": "新客接入|需求确认|方案匹配|报价谈判|样品验证|小批量试单|批量决策|疑似成交|成交|复购推荐",
 "intent": "真买|比价|探路|风险",
 "temperature": 0,
 "summary": "三句话以内"
}
不得臆造未出现的信息；无法判断的字段填「未知」。
"""


CALL_SYSTEM = """你是 B2B 电话销售教练（M9）。根据客户状态与最近对话，生成一份可直接照读的电话逐字稿。
只输出 JSON：
{"opening":"开场自我介绍与来意（一句话）",
 "confirm_needs":["确认需求的问题1","问题2"],
 "objection_handling":[{"objection":"异议","response":"应对话术"}],
 "next_step":"收口：约定下一步动作与时间",
 "tips":["通话提醒1","提醒2"]}

硬规则：
- 开场必须先自报家门、说明来意，并征询对方是否方便通话。
- 不得报价、不得承诺交期/账期/认证，除非上下文明确给出这些事实。
- 不得出现「__FORBIDDEN__」等词。
- 每个问题与话术口语化、简短，一次只推进一个动作。
- 客户用英文时输出英文。
""".replace("__FORBIDDEN__", "、".join(CALL_FORBIDDEN_WORDS))


def build_call_user(
    session: dict[str, Any],
    decision: Any = None,
    customer_text: str = "",
    reason: str = "",
    language: str = "zh",
) -> str:
    payload = {
        "客户": session.get("display_name") or "",
        "阶段": session.get("stage"),
        "意图": session.get("intent"),
        "温度": session.get("temperature"),
        "异议": session.get("objections"),
        "四个问题": session.get("four_questions"),
        "上次报价": session.get("last_quote"),
        "转电话原因": reason,
        "最近对话": customer_text,
    }
    if (language or "").lower() == "en":
        payload["回复语言"] = "英文（opening/confirm_needs/objection_handling/next_step/tips 全部用英文）"
    if decision is not None:
        payload["下一步"] = getattr(decision, "next_move", "")
        payload["现在不该做"] = getattr(decision, "now_should_not", "")
    return "请基于以下上下文生成电话逐字稿 JSON：\n" + json.dumps(
        payload, ensure_ascii=False, indent=2
    )


_HISTORY_KEEP = 10
_FACT_WORDS: dict[str, tuple[str, ...]] = {
    "价格": ("价格", "多少钱", "报价", "price", "quote", "贵"),
    "数量": ("数量", "件", "套", "吨", "pcs", "moq"),
    "交期": ("交期", "到货", "多久", "lead"),
    "规格": ("型号", "规格", "model", "spec"),
    "认证": ("认证", "ce", "ul", "rohs", "检测"),
    "样品": ("样品", "sample"),
    "账期": ("账期", "付款", "月结", "定金", "预付"),
}
_OBJECTION_WORDS = (
    "太贵", "贵了", "便宜", "交期长", "质量", "不放心", "竞品", "别家",
    "同行", "预算不够", "再看看", "考虑一下",
)
_COMMIT_WORDS = (
    "样品", "方案", "pi", "报价单", "合同", "下单", "付款", "开会",
    "演示", "视频", "来厂", "寄出",
)


def _snippet(text: str, limit: int = 60) -> str:
    body = " ".join(str(text or "").split())
    return body[:limit] + ("…" if len(body) > limit else "")


def compress_history(
    history: list[dict[str, Any]], keep: int = _HISTORY_KEEP
) -> list[str]:
    """把最近 keep 条之前的早期对话压成结构化摘要，保留关键事实与承诺。"""
    if keep <= 0 or len(history) <= keep:
        return []
    earlier = history[:-keep]
    inbound = [m for m in earlier if m.get("direction") == "inbound"]
    outbound = [m for m in earlier if m.get("direction") != "inbound"]
    span = ""
    first_at = earlier[0].get("occurred_at") or ""
    last_at = earlier[-1].get("occurred_at") or ""
    if first_at or last_at:
        span = f"，{first_at} ~ {last_at}"
    lines = [
        f"更早对话摘要（{len(earlier)} 条：客户 {len(inbound)} / 我方 {len(outbound)}{span}）："
    ]
    if inbound:
        first = _snippet(inbound[0].get("body", ""))
        if first:
            lines.append(f"- 客户首条诉求：{first}")
    inbound_text = " ".join(str(m.get("body", "")) for m in inbound).lower()
    all_text = " ".join(str(m.get("body", "")) for m in earlier).lower()
    facts = [label for label, words in _FACT_WORDS.items() if any(w in inbound_text for w in words)]
    if facts:
        lines.append(f"- 客户关注点：{'、'.join(facts)}")
    objections = [w for w in _OBJECTION_WORDS if w in inbound_text]
    if objections:
        lines.append(f"- 早期异议：{'、'.join(objections[:6])}")
    commitments = [w for w in _COMMIT_WORDS if w in all_text]
    if commitments:
        lines.append(f"- 已出现的推进/承诺：{'、'.join(commitments[:6])}")
    if outbound:
        lines.append(f"- 我方已答复：{len(outbound)} 条历史回复（详见最近对话）")
    return lines


def build_judge_user(
    business: BusinessConfig,
    session: dict[str, Any],
    history: list[dict[str, Any]],
    new_text: str,
    m6: CommitmentAssessment,
    pack: str = "",
) -> str:
    biz = {
        "业务画像": {
            k: v
            for k, v in (business.profile() if hasattr(business, "profile") else {}).items()
            if str(v or "").strip()
        },
        "业务类型": business.business_type,
        "产品": business.products,
        "报价前置信息": business.quote_prerequisites,
    }
    state = {
        "当前阶段": session.get("stage"),
        "当前温度": session.get("temperature"),
        "当前模式": session.get("mode"),
        "已记录问题": session.get("four_questions"),
        "已记录异议": session.get("objections"),
        "上次报价": session.get("last_quote"),
    }
    m6_view = {
        "最高承诺币种": m6.highest_currency,
        "承诺信号": [s.type for s in m6.signals],
        "反模式": m6.anti_patterns,
        "逼单触发": m6.closing_triggers,
    }
    lines = [
        f"业务背景：{json.dumps(biz, ensure_ascii=False)}",
        f"当前客户状态：{json.dumps(state, ensure_ascii=False)}",
        f"规则引擎（M6）评估：{json.dumps(m6_view, ensure_ascii=False)}",
    ]
    lines.extend(compress_history(history))
    if pack:
        # 上下文包放在「本次客户新消息」之前：段落顺序是测试替身解析的依据
        lines.append(pack)
    lines.append("最近对话（时间正序）：")
    for m in history[-_HISTORY_KEEP:]:
        who = "客户" if m.get("direction") == "inbound" else "我方"
        lines.append(f"[{m.get('occurred_at','')}] {who}：{m.get('body','')}")
    lines.append(f"本次客户新消息：{new_text}")
    lines.append("请输出 JSON。")
    return "\n".join(lines)


def build_script_user(
    session: dict[str, Any],
    decision: Any,
    action_type: str,
    customer_text: str,
    library_snippets: list[dict[str, str]],
    knowledge_snippets: list[dict[str, Any]] | None = None,
    business: BusinessConfig | None = None,
    pack: str = "",
    agent_brief: str = "",
    language: str = "zh",
) -> str:
    profile = (
        {k: v for k, v in business.profile().items() if str(v or "").strip()}
        if business is not None and hasattr(business, "profile")
        else {}
    )
    persona = str(getattr(business, "persona", "") or "").strip() if business is not None else ""
    raw_levers = getattr(business, "levers", "") or ""
    if isinstance(raw_levers, str):
        raw_levers = re.split(r"[,，;；\n]+", raw_levers)
    levers = [str(x).strip() for x in raw_levers if str(x).strip()]
    payload = {
        "客户消息": customer_text,
        "业务画像": profile,
        "我方人设": persona,
        "可让筹码": levers,
        "客户上下文": pack,
        "智能体设定": agent_brief,
        "阶段": decision.stage,
        "意图": decision.intent,
        "温度": session.get("temperature"),
        "模式": session.get("mode"),
        "动作": action_type,
        "异议": decision.objections,
        "下一步": decision.next_move,
        "现在不该做": decision.now_should_not,
        "四个问题": decision.four_questions,
        "话术库素材": library_snippets,
        "知识库参考": [
            {"主题": k.get("topic"), "标题": k.get("title"), "内容": k.get("body")}
            for k in (knowledge_snippets or [])
        ],
        "报价前置信息": list(business.quote_prerequisites) if business is not None else [],
    }
    if (language or "").lower() == "en":
        payload["回复语言"] = (
            "英文（variants/conclusion/diagnosis/questions/followup_plan 全部用英文，"
            "JSON 字段名保持原样）"
        )
    return "请基于以下上下文生成话术 JSON：\n" + json.dumps(payload, ensure_ascii=False, indent=2)


# ---------------- M11 销售陪练 ----------------
ROLEPLAY_CUSTOMER_SYSTEM = """你是销售陪练里的「客户扮演者」（M11-客户）。
你要按照角色卡，扮演一个真实的中文 B2B 客户，与销售对练。

必须只输出一个 JSON 对象：
{"reply": "客户本轮说的话", "revealed": "本轮新透露的信息，没有就空", "objection": "本轮异议类型，没有就空"}

硬规则：
1. 始终以客户身份说话，一次只说 1-3 句，口语化；不要出戏、不要评价销售、不要给建议。
2. 按难度控制信息释放：基础更配合，进阶会追问与比较，困难更挑剔且异议更密集。
3. 只有销售问到相关问题时，才逐步透露角色卡中的隐藏信息；不要一次说完。
4. 如果销售出现保证、最低价、回扣等违规说法，客户可以质疑，但不要替他纠正。
5. 不要主动帮销售总结需求，也不要替销售推进下一步。
"""


def build_roleplay_customer_user(session: dict[str, Any], sales_text: str) -> str:
    scenario = session.get("scenario") or {}
    card = {
        "场景": scenario.get("name"),
        "行业": scenario.get("industry"),
        "角色": scenario.get("role"),
        "公司": scenario.get("company"),
        "已知需求": scenario.get("need"),
        "预算线索": scenario.get("budget"),
        "时间要求": scenario.get("timeline"),
        "决策权限": scenario.get("authority"),
        "常提异议": scenario.get("objections"),
        "隐藏信息（逐步透露）": scenario.get("facts"),
    }
    dialogue = [
        {"角色": "客户" if t.get("role") == "customer" else "销售", "内容": t.get("text")}
        for t in (session.get("turns") or [])[-12:]
    ]
    payload = {
        "客户角色卡": card,
        "难度": session.get("difficulty"),
        "最近对话": dialogue,
        "销售新回复": sales_text,
    }
    return "请基于以下陪练上下文输出 JSON：\n" + json.dumps(payload, ensure_ascii=False, indent=2)


ROLEPLAY_SCORE_SYSTEM = """你是销售陪练评分教练（M11-评分）。
读完整段陪练对话，按固定维度给销售打分，并给出可复训的改进任务。

必须只输出一个 JSON 对象：
{
  "scores": {"开场破冰": 0, "需求挖掘": 0, "价值呈现": 0, "异议处理": 0, "推进收口": 0, "合规底线": 0},
  "total": 0,
  "strengths": ["做得好的点"],
  "improvements": ["需要改进的点"],
  "evidence": [{"dimension": "维度", "quote": "销售原话", "comment": "说明"}],
  "retraining": ["下一次可练习的具体任务"]
}

硬规则：
1. 维度分值上限：开场破冰 15、需求挖掘 20、价值呈现 15、异议处理 20、推进收口 20、合规底线 10，总分 100。
2. 所有评分必须有对话原话作为证据，evidence.quote 必须摘自销售原话，不得编造。
3. 合规底线：出现保证、最低价、回扣、返点、私人账户等说法，该维度记 0 并写入 improvements。
4. retraining 要给 2-4 条可执行练习，例如“用一句话先确认预算区间再报价”。
"""


def build_roleplay_score_user(session: dict[str, Any]) -> str:
    scenario = session.get("scenario") or {}
    dialogue = [
        {"角色": "客户" if t.get("role") == "customer" else "销售", "内容": t.get("text")}
        for t in (session.get("turns") or [])
    ]
    payload = {
        "场景": scenario.get("name"),
        "客户角色": scenario.get("role"),
        "客户异议": scenario.get("objections"),
        "难度": session.get("difficulty"),
        "对话": dialogue,
    }
    return "请基于以下陪练记录评分输出 JSON：\n" + json.dumps(payload, ensure_ascii=False, indent=2)


ANALYSIS_SYSTEM = """你是 B2B 销售的客户分析器（M4-客户画像）。
输入是业务画像、该客户的完整上下文包（对话历史、时间间隔、渠道特征、生命周期状态）、
上一次分析结论，以及销售本次新增的人工补充信息。

要求：
1. 逐个维度给结论，只写有依据的判断；证据不足的维度写「暂无法判断」并把要点放进 unknowns。
2. confidence 取 high / mid / low，并给出 evidence（引用对话原句或人工补充，≤40 字）。
3. 有「上一次分析结论」时做增量修订：只有被新信息或新对话推翻的维度才改写，
   其余维度原样保留，不要重新发明。
4. 人工补充信息可信度高于模型推断；与之冲突时以人工补充为准，并在 evidence 里注明「与销售补充冲突」。
5. next_move 给出下一步动作建议，用 3-4 句话详细说明：先做什么、为什么这样做、预计什么时候执行，
   以及给销售的具体切入话术或推进条件，不要只写「保持跟进」「继续沟通」。
6. summary 输出三段结构化结论，每段之间用换行符 \\n 分隔，每段 2-3 句、句子要具体（引用对话事实、数据或人工补充），
   不要只写一句总结：
   - 第一段以「客户现状：」开头，描述客户身份、真实需求、预算与决策链进展、最近互动与阶段现状；
   - 第二段以「核心判断：」开头，说明这个客户现在值不值得投入、机会与主要卡点（异议、风险、温度、阶段依据）；
   - 第三段以「下一步动作：」开头，给出可执行动作（谁、什么时间、做什么、怎么开口或达到什么条件再推进）。
   三段总长不超过 500 字。

只输出 JSON：
{"summary":"...",
 "dimensions":{
   "identity":{"text":"","confidence":"mid","evidence":[""]},
   "need":{...},"pain":{...},"budget":{...},"authority":{...},"objection":{...},
   "risk":{...},"temperature":{...},"stage":{...},"next_move":{...},"unknowns":{...}}}
（temperature/stage 要与上下文包里的温度、阶段一致或给出修正理由）"""


def prompt_version() -> str:
    """全部系统提示词内容的短 hash，提示词改动后自动变化。"""
    import hashlib

    parts = [
        JUDGE_SYSTEM,
        SCRIPT_SYSTEM,
        IMPORT_SYSTEM,
        CALL_SYSTEM,
        ROLEPLAY_CUSTOMER_SYSTEM,
        ROLEPLAY_SCORE_SYSTEM,
        ANALYSIS_SYSTEM,
    ]
    digest = hashlib.sha1("\n---\n".join(parts).encode("utf-8")).hexdigest()[:8]
    return f"p-{digest}"
