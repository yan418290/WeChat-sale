"""三态门控：pass / low_risk / block。

pass 话术可直接呈现；low_risk 带风险提示；block 判定话术不可用并转人工。
门控只做话术质量与合规判定，本程序不代发任何消息。
"""

from __future__ import annotations

import json
import re
from typing import Any

from .config import Config
from .models import GUARD_BLOCK, GUARD_LOW_RISK, GUARD_PASS, GuardResult
from .signals import is_price_negotiation

MONEY_RE = re.compile(
    r"(?:[¥￥$]\s*\d[\d,]*(?:\.\d+)?)|(?:\d[\d,]*(?:\.\d+)?\s*(?:元|块|万|美元|美金|usd|rmb|人民币))"
    r"|(?:(?:价格|报价|单价)[^。；，,\n]{0,8}?\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)
UNCERTAIN_WORDS = ["可能", "大概", "应该是", "好像", "不确定", "估计", "也许", "或许", "应该是"]

# 带单位的数字才算「事实性断言」，避免把「第 3 点」「早上 9 点」误判为幻觉
FACT_NUMBER_RE = re.compile(
    r"\d[\d,]*(?:\.\d+)?\s*"
    r"(?:%|％|元|块|万元|万|美元|美金|usd|rmb|人民币|天|个工作日|工作日|个月|小时|分钟|"
    r"个|件|台|套|箱|吨|公斤|千克|kg|克|米|厘米|毫米|cm|mm|年|周|折|件起|起订)",
    re.IGNORECASE,
)
# 草稿里的参数/事实类断言，命中才需要检查知识库检索覆盖率
FACT_CLAIM_WORDS = (
    "型号", "规格", "参数", "材质", "认证", "标准", "交期", "货期", "质保", "保修",
    "起订量", "库存", "现货", "含税", "开票", "折扣", "优惠", "运费", "包装",
)


class Guard:
    def __init__(self, config: Config):
        self.config = config

    def check(
        self,
        draft: str,
        customer_text: str,
        session: dict[str, Any],
        materials: list[str] | None = None,
        retrieval_score: float | None = None,
    ) -> GuardResult:
        reasons: list[str] = []
        matched: list[str] = []
        decision = GUARD_PASS

        def raise_to(level: str, reason: str, word: str = "") -> None:
            nonlocal decision
            order = {GUARD_PASS: 0, GUARD_LOW_RISK: 1, GUARD_BLOCK: 2}
            if order[level] > order[decision]:
                decision = level
            if reason not in reasons:
                reasons.append(reason)
            if word and word not in matched:
                matched.append(word)

        # 1. 客户上下文命中高风险议题：退款/投诉/订单状态等
        ctx_hits = _hits(customer_text, self.config.guard.block_keywords)
        if ctx_hits:
            raise_to(GUARD_BLOCK, f"客户议题涉及高风险事项：{ctx_hits[0]}", ctx_hits[0])

        # 2. 草稿命中硬拦截词
        draft_blocks = _hits(draft, self.config.guard.block_keywords)
        if draft_blocks:
            raise_to(GUARD_BLOCK, f"草稿命中禁用词：{draft_blocks[0]}", draft_blocks[0])

        # 3. 草稿命中敏感词，必须人工确认
        sensitive = _hits(draft, self.config.guard.sensitive_keywords)
        if sensitive:
            raise_to(GUARD_LOW_RISK, f"草稿含敏感表述：{sensitive[0]}", sensitive[0])

        # 4. 竞品名称
        competitors = _hits(draft, self.config.guard.competitor_names)
        if competitors:
            raise_to(GUARD_LOW_RISK, f"草稿提及竞品：{competitors[0]}", competitors[0])

        # 5. 报价口径一致性（问预算、确认数字的句子不算报价）
        amounts = extract_money(draft) if is_formal_quote(draft) else []
        last_quote = (session.get("last_quote") or {}).get("amount")
        if amounts:
            if last_quote is None:
                raise_to(GUARD_LOW_RISK, "草稿包含金额，但客户档案中没有已确认报价")
            else:
                normalized = {round(float(a), 2) for a in amounts}
                quoted = round(float(last_quote), 2)
                if quoted not in normalized:
                    raise_to(
                        GUARD_LOW_RISK,
                        f"草稿金额 {sorted(normalized)} 与已确认报价 {quoted} 不一致",
                    )

        # 6. 客户在议价却出现让价类表述
        if is_price_negotiation(customer_text) and re.search(
            r"(可以再降|给您优惠|最低|让价|便宜给你|特殊价)", draft
        ):
            raise_to(GUARD_LOW_RISK, "客户正在议价，草稿出现让价承诺")

        # 7. 不确定表述
        uncertain = _hits(draft, UNCERTAIN_WORDS)
        if uncertain:
            raise_to(GUARD_LOW_RISK, f"草稿含不确定表述：{uncertain[0]}", uncertain[0])

        # 8. 长度与格式
        if len(draft.strip()) < 2:
            raise_to(GUARD_LOW_RISK, "草稿为空或过短")
        if len(draft) > self.config.guard.max_draft_chars:
            raise_to(GUARD_LOW_RISK, f"草稿过长（{len(draft)} 字），不适合即时聊天")

        # 9. 语言一致性：客户中文但草稿几乎全英文
        if _is_chinese(customer_text) and _is_mostly_ascii(draft):
            raise_to(GUARD_LOW_RISK, "客户使用中文，但草稿主要是英文")

        # 10. 幻觉检测：草稿中的数字必须能在资料/客户原话/业务画像中找到
        if self.config.guard.check_numbers:
            unknown = _unsupported_numbers(
                draft, materials or [], customer_text, session, self.config
            )
            if unknown:
                raise_to(
                    GUARD_LOW_RISK,
                    f"草稿数字未在资料中找到（疑似幻觉）：{unknown[0]}",
                    unknown[0],
                )

        # 11. 检索低分：草稿含参数/价格等事实断言，但知识库命中覆盖率不足 → 转人工
        if (
            retrieval_score is not None
            and retrieval_score < self.config.guard.min_retrieval_score
            and _has_fact_claim(draft)
        ):
            raise_to(
                GUARD_LOW_RISK,
                f"知识库命中不足（覆盖率 {retrieval_score:.2f}），转人工确认",
            )

        return GuardResult(decision=decision, reasons=reasons, matched=matched)


def extract_money(text: str) -> list[float]:
    out: list[float] = []
    for m in MONEY_RE.finditer(text or ""):
        digits = re.findall(r"\d[\d,]*(?:\.\d+)?", m.group(0))
        for d in digits:
            try:
                out.append(float(d.replace(",", "")))
            except ValueError:
                continue
    return out


# 问预算、确认数字、说范围的句子不算报价；带明确价格引导词的仍算（即便句尾是「您看可以吗」）
_QUOTE_QUESTION_RE = re.compile(r"[?？]|吗|多少|几块钱|预算|以内|左右|范围|是不是|对吧")
_QUOTE_HEAD_RE = re.compile(
    r"报价|单价|总价|合计|共计|价格为?|价格是|费用|每(?:个|件|套|台|公斤|吨|米|箱)|[一两三四五六七八九十]?(?:个|件|套|台)(?:是为)?\s*\d"
)


def is_formal_quote(text: str) -> bool:
    """文本是否在明确给出价格（而不是询问预算、确认数字）。

    只有正式报价才写入客户档案的「上次报价」，否则「您预算大概多少？50 以内吗」
    也会被当成已报价，触发报价后沉默跟进。
    """
    text = text or ""
    if not extract_money(text):
        return False
    if _QUOTE_HEAD_RE.search(text):
        return True
    return not _QUOTE_QUESTION_RE.search(text)


def _hits(text: str, words: list[str]) -> list[str]:
    text_l = (text or "").lower()
    return [w for w in words if w and w.lower() in text_l]


def _is_chinese(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _is_mostly_ascii(text: str) -> bool:
    stripped = re.sub(r"\s+", "", text or "")
    if not stripped:
        return False
    ascii_chars = sum(1 for ch in stripped if ord(ch) < 128)
    return ascii_chars / len(stripped) > 0.9


def _number_tokens(text: str) -> list[tuple[str, str]]:
    """抽取带单位的数字，返回 (原文, 归一化数值)。"""
    out: list[tuple[str, str]] = []
    for match in FACT_NUMBER_RE.finditer(text or ""):
        raw = match.group(0).strip()
        digits = re.match(r"\d[\d,]*(?:\.\d+)?", raw)
        if not digits:
            continue
        out.append((raw, _normalize_number(digits.group(0))))
    return out


def _normalize_number(raw: str) -> str:
    value = raw.replace(",", "").strip()
    try:
        number = float(value)
    except ValueError:
        return value
    if number == int(number):
        return str(int(number))
    return f"{number:.6f}".rstrip("0").rstrip(".")


def _unsupported_numbers(
    draft: str,
    materials: list[str],
    customer_text: str,
    session: dict[str, Any],
    config: Config | None = None,
) -> list[str]:
    """返回草稿中无法在资料/客户原话/业务画像里找到的数字。"""
    tokens = _number_tokens(draft)
    if not tokens:
        return []
    corpus_parts = list(materials) + [customer_text or "", _session_facts(session)]
    if config is not None:
        corpus_parts.append(_business_facts(config))
    known = {key for _raw, key in _number_tokens("\n".join(corpus_parts))}
    # 会话里常存的是裸数值（如 last_quote.amount=100），不带单位，
    # 这里补一轮纯数字，避免把已确认报价误判成幻觉。
    known.update(
        _normalize_number(digits)
        for digits in re.findall(r"\d[\d,]*(?:\.\d+)?", "\n".join(corpus_parts))
    )
    return [raw for raw, key in tokens if key not in known]


def _session_facts(session: dict[str, Any]) -> str:
    parts: list[str] = []
    quote = session.get("last_quote") or {}
    if isinstance(quote, dict):
        parts.append(str(quote.get("amount") or ""))
    four = session.get("four_questions") or {}
    if isinstance(four, dict):
        for item in four.values():
            if isinstance(item, dict):
                parts.append(str(item.get("answer") or ""))
    deal = session.get("deal_amount")
    if deal:
        parts.append(str(deal))
    return "\n".join(parts)


def _business_facts(config: Config) -> str:
    business = config.business
    parts: list[str] = [str(p) for p in business.products]
    parts += [business.moq, business.lead_time, business.payment_terms,
              business.price_policy, business.bottom_line]
    parts += [f"{k} {v}" for k, v in (business.price_tiers or {}).items()]
    return "\n".join(p for p in parts if p)


def _has_fact_claim(text: str) -> bool:
    if FACT_NUMBER_RE.search(text or ""):
        return True
    return any(word in (text or "") for word in FACT_CLAIM_WORDS)
