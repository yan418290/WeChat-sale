"""M7 话术生成与 M8 首接开场白。

话术库直接读取参考项目 trade-chat-coach 的 references/*.md，不复制内容，
保证上游更新后本系统自动生效。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .config import Config
from .llm.base import LLMError, LLMProvider
from .llm.prompts import CALL_SYSTEM, SCRIPT_SYSTEM, build_call_user, build_script_user
from .models import ActionPlan, DecisionResult

# 异议/场景 → 话术库文件名（关键字匹配）
LIBRARY_HINTS: dict[str, list[str]] = {
    "价格": ["phrasebank-price", "phrasebank-objections-cn"],
    "交期": ["phrasebank-objections-cn", "playbook"],
    "质量/信任": ["phrasebank-objections-cn", "signals"],
    "付款条款": ["phrasebank-objections-cn", "negotiation"],
    "竞品对比": ["phrasebank-objections-cn", "negotiation"],
    "拖延": ["phrasebank-followup", "phrasebank-closing"],
    "触发逼单": ["phrasebank-bidan", "phrasebank-closing"],
    "新客接入": ["playbook", "templates", "phrasebank-eq-cn"],
    "跟进": ["phrasebank-followup"],
    "默认": ["playbook", "templates"],
}


class PhraseLibrary:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.sections: list[dict[str, str]] = []
        self._loaded = False

    def load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        base = self.root / "trade-chat-coach" / "references"
        files = sorted(base.glob("*.md")) if base.exists() else []
        for path in files:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            for heading, body in _split_sections(text):
                body = body.strip()
                if len(body) < 30:
                    continue
                self.sections.append(
                    {
                        "file": path.stem,
                        "heading": heading,
                        "body": body[:900],
                    }
                )

    def select(
        self,
        objections: list[str],
        action_type: str,
        stage: str,
        limit: int = 5,
    ) -> list[dict[str, str]]:
        self.load()
        wanted: list[str] = []
        if action_type == "触发逼单":
            wanted.extend(LIBRARY_HINTS["触发逼单"])
        for obj in objections:
            wanted.extend(LIBRARY_HINTS.get(obj, []))
        if stage == "新客接入":
            wanted.extend(LIBRARY_HINTS["新客接入"])
        if not wanted:
            wanted.extend(LIBRARY_HINTS["默认"])

        picked: list[dict[str, str]] = []
        seen: set[str] = set()
        for name in wanted:
            for sec in self.sections:
                if sec["file"] != name:
                    continue
                key = f"{sec['file']}#{sec['heading']}"
                if key in seen:
                    continue
                seen.add(key)
                picked.append(sec)
                if len(picked) >= limit:
                    return picked
        if picked:
            return picked
        return self.sections[:limit]

    def names(self) -> list[str]:
        self.load()
        return sorted({s["file"] for s in self.sections})


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def detect_language(text: str) -> str:
    """粗略判断客户使用语言：英文字母明显多于汉字时按英文处理。"""
    body = str(text or "")
    letters = len(re.findall(r"[A-Za-z]", body))
    cjk = len(_CJK_RE.findall(body))
    if letters >= 8 and letters > cjk * 2:
        return "en"
    return "zh"


class ScriptEngine:
    def __init__(self, config: Config, provider: LLMProvider):
        self.config = config
        self.provider = provider
        self.library = PhraseLibrary(config.phrases_dir)

    def advice(
        self,
        session: dict[str, Any],
        decision: DecisionResult,
        plan: ActionPlan,
        customer_text: str,
        knowledge_snippets: list[dict[str, Any]] | None = None,
        pack: str = "",
        agent_brief: str = "",
        language: str = "",
    ) -> dict[str, Any]:
        """M7 输出形态：结论先行 / 诊断卡 / 三问 / 回复草稿 / 跟进节奏。"""
        lang = (language or detect_language(customer_text)).strip().lower() or "zh"
        snippets = self.library.select(
            decision.objections, plan.action_type, decision.stage
        )
        user = build_script_user(
            session,
            decision,
            plan.action_type,
            customer_text,
            snippets,
            knowledge_snippets,
            business=self.config.business,
            pack=pack,
            agent_brief=agent_brief,
            language=lang,
        )
        raw: dict[str, Any] = {}
        error = ""
        try:
            data, _ = self.provider.complete_json(
                SCRIPT_SYSTEM,
                user,
                max_tokens=self.config.models.writer_max_tokens,
                temperature=self.config.models.writer_temperature,
                model=self.config.models.writer_model,
            )
            if isinstance(data, dict):
                raw = data
        except LLMError as exc:
            error = str(exc)
        variants = _clean_variants(raw.get("variants"))
        result = {
            "variants": variants,
            "language": lang,
            "conclusion": _conclusion(raw.get("conclusion"), decision),
            "diagnosis": _diagnosis(raw.get("diagnosis"), decision),
            "questions": _questions(raw.get("questions"), decision),
            "followup_plan": _followup(raw.get("followup_plan")),
        }
        if error:
            result["error"] = error
        return result

    def opening(
        self,
        customer_name: str = "",
        source: str = "",
        channel: str = "",
        business_type: str = "",
        language: str = "",
    ) -> str:
        """M8：按「来源渠道 × 业务类型」生成差异化开场白（支持英文客户）。"""
        name = customer_name.strip()
        src = source or (self.config.business.sources[0] if self.config.business.sources else "线上")
        biz = (business_type or self.config.business.business_type or "").strip()
        lang = (language or detect_language(name)).strip().lower()

        if lang == "en":
            who = {
                "wecom": "I'm the consultant handling this account.",
                "wechat": "I'm the sales rep looking after this for you.",
            }.get(channel, "")
            origin = f"Saw your inquiry on {src}." if src else "Thanks for reaching out."
            question = "Could you share which model you need, where it will be used, and roughly what quantity?"
            return f"Hi{', ' + name if name else ''}, {origin}{(' ' + who) if who else ''} {question}"

        greet = f"您好{('，' + name) if name else ''}"
        channel_line = _channel_intro(channel)
        source_line = _source_intro(src)
        question = _business_question(biz)
        return f"{greet}，{source_line}{channel_line}{question}"

    def call_script(
        self,
        session: dict[str, Any],
        decision: DecisionResult | None = None,
        customer_text: str = "",
        reason: str = "",
        language: str = "",
    ) -> dict[str, Any]:
        """M9：生成电话逐字稿（开场 → 确认需求 → 处理异议 → 收口约下一步）。"""
        lang = (language or detect_language(customer_text)).strip().lower() or "zh"
        user = build_call_user(session, decision, customer_text, reason, language=lang)
        raw: dict[str, Any] = {}
        error = ""
        try:
            data, _ = self.provider.complete_json(
                CALL_SYSTEM,
                user,
                max_tokens=self.config.models.writer_max_tokens,
                temperature=self.config.models.writer_temperature,
                model=self.config.models.writer_model,
            )
            if isinstance(data, dict):
                raw = data
        except LLMError as exc:
            error = str(exc)
        name = str(session.get("display_name") or "").strip()
        en = lang == "en"
        result = {
            "language": lang,
            "opening": str(raw.get("opening") or "").strip()
            or (
                f"Hi{', ' + name if name else ''}, this is the consultant who has been in touch on WeChat. Is now a good time for a quick call?"
                if en
                else f"您好{('，' + name) if name else ''}，我是之前和您在微信上对接的顾问，现在方便简单聊两句吗？"
            ),
            "confirm_needs": _string_list(raw.get("confirm_needs"), 3)
            or (
                ["What matters most to you?", "When do you need it?", "Anything else I should confirm?"]
                if en
                else ["您这边最看重的是哪一点？", "大概什么时间要用？", "还需要我补充哪些信息？"]
            ),
            "objection_handling": _objection_handling(raw.get("objection_handling"), session),
            "next_step": str(raw.get("next_step") or "").strip()
            or (
                "I'll send over the proposal and follow up with you tomorrow afternoon."
                if en
                else "那我把方案整理好发您，明天下午再和您确认一下。"
            ),
            "tips": _string_list(raw.get("tips"), 4)
            or (
                ["Confirm the customer is free to talk first", "Ask needs before quoting", "Note any time the customer commits to"]
                if en
                else ["先确认对方是否方便通话", "不主动报价，先问需求", "记下客户承诺的时间点"]
            ),
            "reason": reason,
        }
        if error:
            result["error"] = error
        return result


def _string_list(items: Any, limit: int) -> list[str]:
    if not isinstance(items, list):
        return []
    result = [str(x).strip() for x in items if str(x).strip()]
    return result[:limit]


def _objection_handling(raw: Any, session: dict[str, Any]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            objection = str(item.get("objection") or "").strip()
            response = str(item.get("response") or "").strip()
            if objection and response:
                result.append({"objection": objection, "response": response})
            if len(result) >= 3:
                break
    if result:
        return result
    objections = session.get("objections") or []
    if isinstance(objections, list):
        for obj in objections[:3]:
            result.append(
                {
                    "objection": str(obj),
                    "response": f"理解您对{obj}的顾虑，我先确认下具体是哪方面，再给您一个明确的答复。",
                }
            )
    return result


def _clean_variants(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    cleaned: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text", "")).strip()
        label = str(item.get("label", "")).strip() or "推荐"
        if not text:
            continue
        cleaned.append({"label": label, "text": text[:300]})
        if len(cleaned) >= 3:
            break
    return cleaned


def _conclusion(raw: Any, decision: DecisionResult) -> dict[str, str]:
    data = raw if isinstance(raw, dict) else {}
    return {
        "judgment": str(data.get("judgment") or f"{decision.intent}（置信度 {decision.confidence}）"),
        "what_thinking": str(data.get("what_thinking") or decision.now_should_not or "以收集信息为主"),
        "next_action": str(data.get("next_action") or decision.next_move or "先补齐关键信息"),
        "avoid": str(data.get("avoid") or decision.now_should_not or "不要急于报价"),
    }


def _diagnosis(raw: Any, decision: DecisionResult) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    facts = data.get("facts")
    if not isinstance(facts, list) or not facts:
        facts = [f"{k}：{v.get('answer') or '未知'}" for k, v in decision.four_questions.items()]
    gaps = [v.get("gap") for v in decision.four_questions.values() if v.get("gap")]
    return {
        "facts": [str(x) for x in facts][:6],
        "gaps": [str(x) for x in gaps][:6],
        "need_translation": str(data.get("need_translation") or "把客户说的需求翻译成规格、数量、时间三件事"),
        "basis": str(data.get("basis") or "依据客户原话与已确认信息"),
    }


def _questions(raw: Any, decision: DecisionResult) -> list[str]:
    if isinstance(raw, list) and raw:
        return [str(x).strip() for x in raw if str(x).strip()][:3]
    derived = []
    for value in decision.four_questions.values():
        q = str(value.get("next_question") or "").strip()
        if q and q not in derived:
            derived.append(q)
    return derived[:3]


def _followup(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    try:
        hours = int(data.get("wait_hours") or 24)
    except (TypeError, ValueError):
        hours = 24
    return {
        "next": str(data.get("next") or "等待客户回复"),
        "wait_hours": max(1, hours),
        "escalate": str(data.get("escalate") or "超过约定时间未回复，换由头再跟进一次"),
        "stop": str(data.get("stop") or "连续 3 次无回复转低频池"),
    }


def _channel_intro(channel: str) -> str:
    if channel == "wecom":
        return "我是负责这块业务的顾问，"
    if channel == "wechat":
        return "我是对接这块的销售，"
    return ""


def _source_intro(source: str) -> str:
    s = source or ""
    if any(w in s for w in ("1688", "阿里", "国际站", "询盘")):
        return f"看到您在{s}上咨询过我们的产品。"
    if any(w in s for w in ("抖音", "小红书", "视频号", "公众号")):
        return f"看到您是通过{s}找到我们的。"
    if any(w in s for w in ("展会", "名片")):
        return "我们之前在展会上见过，这次专门跟进一下您的需求。"
    if any(w in s for w in ("转介绍", "朋友", "推荐")):
        return "是朋友介绍您过来的，感谢信任。"
    return f"看到您是从{s}过来的。"


def _business_question(business_type: str) -> str:
    b = business_type or ""
    if any(w in b for w in ("工业", "B2B", "机械", "设备", "批发", "外贸")):
        return "方便说下您主要想了解哪款产品、用在什么场景、大概需要多少量吗？"
    if any(w in b for w in ("电商", "零售", "消费品", "美妆", "服装", "食品")):
        return "方便说下您主要看中哪一类、打算用在什么场合吗？我按您的需求给您推荐。"
    if any(w in b for w in ("服务", "咨询", "软件", "SaaS")):
        return "方便说下您现在遇到的主要问题、希望达到什么效果吗？我先帮您判断适不适合。"
    return "方便说下您主要想了解哪款产品、用在什么场景吗？"


def _split_sections(text: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    current = "概述"
    buf: list[str] = []
    for line in text.splitlines():
        if re.match(r"^#{2,3}\s+", line):
            if buf:
                sections.append((current, "\n".join(buf)))
            current = re.sub(r"^#{2,3}\s+", "", line).strip()
            buf = []
        else:
            buf.append(line)
    if buf:
        sections.append((current, "\n".join(buf)))
    return sections
