"""客户上下文包（Context Pack）。

把散落在 messages / sessions / customer_notes / customer_analysis / customer_map
里的信息汇总成一份结构化上下文，供决策层（M3）与写手层（M7）共用，覆盖：

- 历史全部上下文消息（近期全文 + 更早压缩，受 token 预算约束）
- 上下文时间间隔（静默天数、客户响应间隔、我方响应间隔、最长空档）
- 渠道来源特征（企业微信 / 个人微信 / 历史导入，及各自沟通含义）
- 客户所处生命周期阶段（阶段序号、停留时长、温度、四问完成度、历史战果）
- 用户主动补充的信息（customer_notes）
- 既有客户分析结论（customer_analysis）
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .models import STAGES

# 生命周期顺序必须与编排层写入 sessions.stage 的枚举同源，否则上下文里的
# 阶段序号/停留判断全部失效，所以直接复用 M5 的十阶段定义。
LIFECYCLE_STAGES = STAGES

CHANNEL_FEATURES = {
    "wecom": "企业微信：正式商务沟通，工作时间响应快，可直接推进选型、报价与合同流程",
    "wechat": "个人微信：偏熟人闲聊，晚上和周末也在线，话术要口语化、少营销腔",
    "import": "历史导入：非实时渠道，节奏只能从对话文本推断",
    "unknown": "渠道未知：按通用商务沟通处理",
}


def parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("T", " ")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text[: len(fmt) + 2], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def sort_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """整屏采集的落库顺序未必等于聊天先后，统一按发生时间排序。"""
    return sorted(
        messages,
        key=lambda m: (
            str(m.get("occurred_at") or m.get("created_at") or ""),
            int(m.get("id") or 0),
        ),
    )


def _stamp(dt: datetime | None) -> str:
    return dt.strftime("%m-%d %H:%M") if dt else "--"


def _minutes(seconds: float) -> str:
    if seconds < 90:
        return f"{int(round(seconds))} 分钟"
    if seconds < 5400:
        return f"{round(seconds / 60)} 分钟"
    if seconds < 172800:
        return f"{round(seconds / 3600, 1)} 小时"
    return f"{round(seconds / 86400, 1)} 天"


def _transcript(messages: list[dict[str, Any]], full: int) -> tuple[str, int]:
    """近期消息保留全文，更早的压成一行，保证「全部历史」都在上下文里。"""
    keep = max(6, int(full))
    head, tail = messages[:-keep], messages[-keep:]
    lines: list[str] = []
    for m in head:
        who = "我方" if m.get("direction") == "outbound" else "客户"
        body = str(m.get("body") or "").replace("\n", " ")
        lines.append(f"[{_stamp(parse_ts(m.get('occurred_at')))}] {who}: {body[:24]}")
    if head:
        lines.append(f"……（更早 {len(head)} 条已压缩，以上为顺序）")
    prev: datetime | None = None
    for m in tail:
        who = "我方" if m.get("direction") == "outbound" else "客户"
        sender = str(m.get("sender") or "").strip()
        if sender and who == "我方":
            who = f"我方({sender})"
        at = parse_ts(m.get("occurred_at"))
        gap = ""
        if at and prev:
            delta = (at - prev).total_seconds()
            if delta >= 1800:
                gap = f" (+{_minutes(delta)})"
        prev = at or prev
        lines.append(f"[{_stamp(at)}]{gap} {who}: {str(m.get('body') or '')[:400]}")
    return "\n".join(lines), len(head)


def _timeline(messages: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    inbound = [m for m in messages if m.get("direction") != "outbound"]
    outbound = [m for m in messages if m.get("direction") == "outbound"]
    stamps = [(parse_ts(m.get("occurred_at")), m) for m in messages]
    stamps = [(t, m) for t, m in stamps if t]
    gaps: list[float] = []
    customer_waits: list[float] = []  # 我方发出 → 客户回
    our_waits: list[float] = []       # 客户发出 → 我方回
    last_out: datetime | None = None
    last_in: datetime | None = None
    prev: datetime | None = None
    for at, m in stamps:
        if prev:
            gaps.append(max(0.0, (at - prev).total_seconds()))
        prev = at
        if m.get("direction") == "outbound":
            if last_in:
                our_waits.append(max(0.0, (at - last_in).total_seconds()))
            last_out = at
        else:
            if last_out:
                customer_waits.append(max(0.0, (at - last_out).total_seconds()))
            last_in = at
    last_at = stamps[-1][0] if stamps else None
    return {
        "messages": len(messages),
        "inbound": len(inbound),
        "outbound": len(outbound),
        "first_at": stamps[0][0].isoformat(timespec="minutes") if stamps else "",
        "last_at": last_at.isoformat(timespec="minutes") if last_at else "",
        "silent_days": round((now - last_at).total_seconds() / 86400, 1) if last_at else None,
        "max_gap": _minutes(max(gaps)) if gaps else "",
        "avg_gap": _minutes(sum(gaps) / len(gaps)) if gaps else "",
        "customer_avg_reply": _minutes(sum(customer_waits) / len(customer_waits))
        if customer_waits
        else "",
        "our_avg_reply": _minutes(sum(our_waits) / len(our_waits)) if our_waits else "",
        "exchanges": min(len(inbound), len(outbound)),
    }


def _lifecycle(session: dict[str, Any] | None, timeline: dict[str, Any], now: datetime) -> dict[str, Any]:
    s = session or {}
    stage = str(s.get("stage") or STAGES[0])
    order = LIFECYCLE_STAGES.index(stage) + 1 if stage in LIFECYCLE_STAGES else 0
    fq = s.get("four_questions") or {}
    answered = [k for k in fq if str(fq[k]).strip() not in ("", "未知", "unknown", "null", "None")]
    entered = parse_ts(s.get("temp_updated_at"))
    return {
        "stage": stage,
        "stage_index": order,
        "stage_total": len(LIFECYCLE_STAGES),
        "stage_progress": f"{order}/{len(LIFECYCLE_STAGES)}" if order else "未知",
        "stage_dwell_days": round((now - entered).total_seconds() / 86400, 1) if entered else None,
        "temperature": round(float(s.get("temperature") or 0)),
        "mode": s.get("mode") or "",
        "intent": s.get("intent") or "",
        "objections": s.get("objections") or [],
        "gaps": s.get("gaps") or [],
        "four_questions_answered": len(answered),
        "four_questions_total": max(4, len(fq)),
        "last_quote": s.get("last_quote") or {},
        "followup_count": int(s.get("followup_count") or 0),
        "next_followup": s.get("next_followup") or "",
        "won": bool(s.get("won")),
        "lost": bool(s.get("lost")),
        "takeover": bool(s.get("takeover")),
    }


def build_context_pack(
    store: Any,
    config: Any,
    customer_id: int,
    *,
    full_recent: int = 40,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now()
    cid = int(customer_id)
    messages = sort_messages(store.recent_messages(cid, 500))
    session = store.get_session(cid) or {}
    mapping = store.get_mapping_by_id(cid) or {}
    channel = str(session.get("channel") or (session.get("data") or {}).get("last_channel") or mapping.get("channel") or "")
    notes = store.list_notes(cid, 100)
    analysis = store.get_analysis(cid)
    timeline = _timeline(messages, now)
    business = config.business
    profile = business.profile() if hasattr(business, "profile") else {
        "品牌/产品名称": getattr(business, "brand", ""),
        "产品和服务": "、".join(getattr(business, "products", []) or []),
        "目标客户画像": getattr(business, "icp", ""),
        "价格政策": getattr(business, "price_policy", ""),
        "其他": getattr(business, "extra", ""),
    }
    transcript, compressed = _transcript(messages, full_recent)
    sources: dict[str, int] = {}
    for m in messages:
        meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
        src = str(meta.get("source") or "").strip()
        if src:
            sources[src] = sources.get(src, 0) + 1
    return {
        "customer_id": cid,
        "business": {k: v for k, v in profile.items()},
        "channel": {
            "name": channel or "unknown",
            "feature": CHANNEL_FEATURES.get(channel, CHANNEL_FEATURES["unknown"]),
            "customer_key": mapping.get("customer_key") or "",
            "account": session.get("account") or mapping.get("account") or "",
            "display_name": mapping.get("display_name") or session.get("display_name") or "",
            "confirmed": bool(mapping.get("confirmed")),
            "sources": sources,
        },
        "timeline": timeline,
        "lifecycle": _lifecycle(session, timeline, now),
        "transcript": transcript,
        "compressed_head": compressed,
        "notes": [
            {"id": n["id"], "kind": n.get("kind") or "info", "body": n.get("body") or "",
             "created_at": n.get("created_at") or ""}
            for n in notes
        ],
        "analysis": {
            "summary": (analysis or {}).get("summary") or "",
            "detail": (analysis or {}).get("detail") or {},
            "updated_at": (analysis or {}).get("updated_at") or "",
        }
        if analysis
        else {},
        "generated_at": now.isoformat(timespec="seconds"),
    }


def pack_for_judge(pack: dict[str, Any], budget: int = 2200) -> str:
    """决策层用的紧凑上下文。

    不带对话原文——判断提示词本身已有「最近对话」与历史压缩，避免重复占用 token。
    """
    return _serialize(pack, budget, with_transcript=False, with_business=False)


def pack_for_script(pack: dict[str, Any], budget: int = 3600) -> str:
    """写手层用的上下文：业务画像 + 生命周期 + 节奏 + 渠道 + 人工补充 + 完整对话。"""
    return _serialize(pack, budget, with_transcript=True, with_business=True)


def _clip(text: str, budget: int) -> str:
    if len(text) <= budget:
        return text
    return text[:budget] + "\n……（上下文过长已截断）"


def _serialize(
    pack: dict[str, Any],
    budget: int,
    *,
    with_transcript: bool,
    with_business: bool,
) -> str:
    t = pack.get("timeline") or {}
    lc = pack.get("lifecycle") or {}
    ch = pack.get("channel") or {}
    lines: list[str] = []
    if with_business:
        lines.append("【业务画像（设置-业务画像，可自定义）】")
        for key, value in (pack.get("business") or {}).items():
            if str(value or "").strip():
                lines.append(f"- {key}：{str(value).strip()[:400]}")
    lines.append("【生命周期阶段】")
    dwell = lc.get("stage_dwell_days")
    lines.append(
        f"- 阶段 {lc.get('stage')}（{lc.get('stage_progress')}）"
        + (f"，已停留 {dwell} 天" if dwell is not None else "")
        + f"；温度 {lc.get('temperature')}；模式 {lc.get('mode') or '未知'}；意图 {lc.get('intent') or '未知'}"
    )
    lines.append(
        f"- 已成交 {int(bool(lc.get('won')))}；已输单 {int(bool(lc.get('lost')))}；"
        f"人工接管 {int(bool(lc.get('takeover')))}；跟进次数 {lc.get('followup_count')}；"
        f"四问已答 {lc.get('four_questions_answered')}/{lc.get('four_questions_total')}"
    )
    if lc.get("objections"):
        lines.append(f"- 已记录异议：{('、'.join(str(o) for o in lc['objections']))[:200]}")
    if lc.get("gaps"):
        # 兼容历史数据：gaps 里可能存的是旧版写入的四问 dict，还原成可读文本
        gap_texts = [
            str((g.get("gap") or g.get("text")) if isinstance(g, dict) else g).strip()
            for g in lc["gaps"]
        ]
        gap_texts = [g for g in gap_texts if g]
        if gap_texts:
            lines.append(f"- 待补信息：{('、'.join(gap_texts))[:200]}")
    if lc.get("last_quote"):
        lines.append(f"- 上次报价：{str(lc['last_quote'])[:200]}")
    lines.append("【渠道来源特征】")
    lines.append(f"- 渠道：{ch.get('name')}；{ch.get('feature')}")
    if ch.get("sources"):
        lines.append("- 入库来源：" + "、".join(f"{k}×{v}" for k, v in ch["sources"].items()))
    lines.append("【上下文节奏】")
    lines.append(
        f"- 共 {t.get('messages')} 条（客户 {t.get('inbound')} / 我方 {t.get('outbound')}），"
        f"往来 {t.get('exchanges')} 轮"
    )
    lines.append(
        f"- 首条 {t.get('first_at') or '未知'}，最近 {t.get('last_at') or '未知'}，"
        f"静默 {t.get('silent_days') if t.get('silent_days') is not None else '未知'} 天"
    )
    parts = []
    if t.get("avg_gap"):
        parts.append(f"平均间隔 {t['avg_gap']}")
    if t.get("max_gap"):
        parts.append(f"最长空档 {t['max_gap']}")
    if t.get("customer_avg_reply"):
        parts.append(f"客户回我方约 {t['customer_avg_reply']}")
    if t.get("our_avg_reply"):
        parts.append(f"我方回客户约 {t['our_avg_reply']}")
    if parts:
        lines.append("- " + "；".join(parts))
    if pack.get("notes"):
        lines.append("【人工补充信息（销售自己填的，可信度高，优先采纳）】")
        for n in pack["notes"][-12:]:
            lines.append(f"- [{str(n.get('created_at'))[:16]}] {str(n.get('body'))[:300]}")
    analysis = pack.get("analysis") or {}
    if analysis.get("summary") or analysis.get("detail"):
        lines.append("【已有客户分析结论】")
        if analysis.get("summary"):
            lines.append(f"- 结论：{str(analysis['summary'])[:300]}")
        detail = analysis.get("detail") or {}
        for key in ("identity", "need", "pain", "budget", "authority", "objection", "risk", "next_move"):
            value = detail.get(key)
            if isinstance(value, dict):
                value = value.get("text") or value.get("conclusion") or ""
            if str(value or "").strip():
                lines.append(f"- {ANALYSIS_LABELS.get(key, key)}：{str(value).strip()[:200]}")
    if with_transcript and pack.get("transcript"):
        transcript = str(pack["transcript"])
        head = "\n".join(lines) + "\n【完整对话上下文（时间正序，近期保留原文）】\n"
        room = budget - len(head)
        marker = "……（对话开头已截断）\n"
        if room <= len(marker) + 200:
            return _clip(head, budget)
        if len(transcript) > room:
            # 预算不够时从对话开头截断：最近的原文比早期压缩行更重要
            transcript = marker + transcript[-(room - len(marker)):]
        return head + transcript
    return _clip("\n".join(lines), budget)


ANALYSIS_LABELS = {
    "identity": "客户身份",
    "need": "真实需求",
    "pain": "核心痛点",
    "budget": "预算与付款",
    "authority": "决策链",
    "objection": "主要阻力",
    "risk": "风险信号",
    "temperature": "温度判断",
    "stage": "阶段判断",
    "next_move": "下一步建议",
    "evidence": "判断依据",
    "unknowns": "待确认",
    "timeline": "时间线特征",
    "channel": "渠道特征",
}
