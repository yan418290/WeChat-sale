"""客户分析引擎。

给每个客户一份可持续修订的画像结论：模型读「业务画像 + 完整上下文包 + 历史结论 +
销售人工补充的信息」，输出结构化判断；销售每补一条信息，就带着上一次结论做一次
增量修订，只改动受影响的维度，其余保留，做到「越填越准」。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .contextpack import ANALYSIS_LABELS, build_context_pack, pack_for_judge
from .llm.prompts import ANALYSIS_SYSTEM

# 分析维度（页面按这个顺序展示，模型必须逐条给结论）
DIMENSIONS = [
    "identity",      # 客户身份
    "need",          # 真实需求
    "pain",          # 核心痛点
    "budget",        # 预算与付款能力
    "authority",     # 决策链
    "objection",     # 主要阻力
    "risk",          # 风险信号
    "temperature",   # 温度判断
    "stage",         # 阶段判断
    "next_move",     # 下一步建议
    "unknowns",      # 待确认
]

_CONFIDENCE = {"high", "mid", "low", "unknown"}


def _text(value: Any, limit: int = 420) -> str:
    if isinstance(value, (list, tuple)):
        value = "；".join(str(v) for v in value if str(v).strip())
    return str(value or "").strip()[:limit]


def _norm_field(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        conf = str(raw.get("confidence") or "unknown").lower()
        return {
            "text": _text(raw.get("text") or raw.get("conclusion") or raw.get("value")),
            "confidence": conf if conf in _CONFIDENCE else "unknown",
            "evidence": [_text(e, 160) for e in (raw.get("evidence") or []) if _text(e)][:4],
        }
    return {"text": _text(raw), "confidence": "unknown", "evidence": []}


def _heuristic(pack: dict[str, Any], session: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """模型不可用或漏字段时，用本地状态给出可解释的兜底结论。"""
    lc = pack.get("lifecycle") or {}
    t = pack.get("timeline") or {}
    ch = pack.get("channel") or {}
    notes = pack.get("notes") or []
    out: dict[str, dict[str, Any]] = {}
    out["identity"] = {
        "text": f"来自 {ch.get('name') or '未知渠道'} 的 {ch.get('display_name') or '客户'}，"
        f"共 {t.get('messages', 0)} 条往来、{t.get('exchanges', 0)} 轮往返。",
        "confidence": "mid",
        "evidence": ["本地会话统计"],
    }
    need = _text(session.get("intent")) or "尚未明确表达"
    out["need"] = {"text": f"模型判定意图：{need}", "confidence": "mid", "evidence": ["决策层结论"]}
    objections = lc.get("objections") or []
    out["pain"] = {
        "text": ("已出现的异议：" + "、".join(str(o) for o in objections)) if objections else "暂未暴露明确痛点",
        "confidence": "mid" if objections else "low",
        "evidence": ["session.objections"],
    }
    out["objection"] = out["pain"]
    out["budget"] = {
        "text": ("有历史报价记录：" + _text(lc.get("last_quote"), 120)) if lc.get("last_quote") else "预算信息未采集",
        "confidence": "low",
        "evidence": ["session.last_quote"],
    }
    out["authority"] = {
        "text": _text((lc.get("four_questions_total") and "四问已答 "
                       f"{lc.get('four_questions_answered')}/{lc.get('four_questions_total')}") or ""),
        "confidence": "low",
        "evidence": ["session.four_questions"],
    }
    out["risk"] = {
        "text": "、".join(
            x for x in [
                f"静默 {t.get('silent_days')} 天" if (t.get("silent_days") or 0) >= 3 else "",
                "已标记输单" if lc.get("lost") else "",
                "人工接管中" if lc.get("takeover") else "",
            ] if x
        ) or "暂无明显风险信号",
        "confidence": "mid",
        "evidence": ["消息时间线", "session 标记"],
    }
    out["temperature"] = {
        "text": f"当前温度 {lc.get('temperature')}，模式 {lc.get('mode') or '未知'}，"
        f"阶段 {lc.get('stage')}（{lc.get('stage_progress')}）。",
        "confidence": "mid",
        "evidence": ["编排层温度状态机"],
    }
    out["stage"] = out["temperature"]
    nxt = _text(session.get("action_type")) or _text(session.get("next_followup"))
    out["next_move"] = {
        "text": f"建议下一步：{nxt}" if nxt else "先补齐需求四问，再推进到方案/报价",
        "confidence": "mid",
        "evidence": ["session 行动计划"],
    }
    gaps = lc.get("gaps") or []

    # 兼容历史数据：老版本把整个四问 dict 写进 gaps，这里统一还原成可读文本
    def _gap_text(g: Any) -> str:
        if isinstance(g, dict):
            return str(g.get("gap") or g.get("text") or "").strip()
        return str(g).strip()

    unknowns = [t for t in (_gap_text(g) for g in gaps) if t]
    if notes:
        unknowns.append("人工补充信息已录入，需与对话事实交叉验证")
    out["unknowns"] = {
        "text": "、".join(unknowns) if unknowns else "关键信息基本齐备",
        "confidence": "mid",
        "evidence": ["session.gaps"],
    }
    return out


class CustomerAnalyzer:
    def __init__(self, store: Any, config: Any, provider: Any, agent: Any = None):
        self.store = store
        self.config = config
        self.llm = provider
        self.agent = agent

    # ---------------- 分析 ----------------
    def refresh(
        self,
        customer_id: int,
        *,
        note: str = "",
        reason: str = "manual",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now = now or datetime.now()
        cid = int(customer_id)
        pack = build_context_pack(self.store, self.config, cid, now=now)
        session = self.store.get_session(cid) or {}
        previous = self.store.get_analysis(cid) or {}
        payload = self._payload(pack, session, previous, note, reason)
        data: dict[str, Any] = {}
        if self.llm is not None:
            try:
                got, _ = self.llm.complete_json(
                    ANALYSIS_SYSTEM,
                    payload,
                    model=self.config.models.judge_model,
                    max_tokens=1800,
                    temperature=0.2,
                )
                if isinstance(got, dict):
                    data = got
            except Exception:
                data = {}
        detail = self._merge(data, pack, session, previous)
        summary = _text(data.get("summary"), 800) or self._summary(pack, detail)
        self.store.save_analysis(
            cid,
            summary,
            detail,
            messages=int((pack.get("timeline") or {}).get("messages") or 0),
            notes=len(pack.get("notes") or []),
            now=now,
        )
        return {
            "summary": summary,
            "detail": detail,
            "labels": ANALYSIS_LABELS,
            "pack": pack,
            "reason": reason,
            "updated_at": now.isoformat(timespec="seconds"),
        }

    def view(self, customer_id: int, *, now: datetime | None = None) -> dict[str, Any]:
        """读取已保存的客户分析结论；不会自动调用模型生成或刷新。

        首次生成 / 刷新必须由用户点击「重新分析」或提交补充信息触发（refresh）。
        """
        cid = int(customer_id)
        pack = build_context_pack(
            self.store, self.config, cid, now=now or datetime.now()
        )
        rec = self.store.get_analysis(cid)
        if not rec:
            return {
                "summary": "",
                "detail": {},
                "labels": ANALYSIS_LABELS,
                "pack": pack,
                "reason": "not_generated",
                "updated_at": "",
                "stale": False,
            }
        current_messages = int(self.store.message_counts().get(cid, 0))
        current_notes = int(self.store.count_notes(cid))
        stale = (
            int(rec.get("messages") or 0) != current_messages
            or int(rec.get("notes") or 0) != current_notes
        )
        return {
            "summary": rec.get("summary") or "",
            "detail": rec.get("detail") or {},
            "labels": ANALYSIS_LABELS,
            "pack": pack,
            "reason": "cached",
            "updated_at": rec.get("updated_at") or "",
            "stale": stale,
        }

    # ---------------- 内部 ----------------
    def _payload(
        self,
        pack: dict[str, Any],
        session: dict[str, Any],
        previous: dict[str, Any],
        note: str,
        reason: str,
    ) -> str:
        lines = ["【业务画像】"]
        for k, v in (pack.get("business") or {}).items():
            if str(v or "").strip():
                lines.append(f"- {k}：{str(v).strip()[:400]}")
        if note.strip():
            lines.append(f"【本次新增人工补充信息（{reason}，必须吸收）】")
            lines.append(note.strip()[:1200])
        prev_detail = previous.get("detail") if isinstance(previous, dict) else None
        if prev_detail:
            lines.append("【上一次分析结论（无新证据的维度请原样保留）】")
            for key in DIMENSIONS:
                item = (prev_detail or {}).get(key) or {}
                if _text(item.get("text")):
                    lines.append(
                        f"- {ANALYSIS_LABELS.get(key, key)}：{item.get('text')}（置信 {item.get('confidence')}）"
                    )
        lines.append(pack_for_judge(pack, budget=3600))
        lines.append(f"当前阶段：{session.get('stage') or '未知'}；温度：{session.get('temperature')}")
        lines.append("请逐维度输出分析 JSON。")
        return "\n".join(lines)

    def _merge(
        self,
        data: dict[str, Any],
        pack: dict[str, Any],
        session: dict[str, Any],
        previous: dict[str, Any],
    ) -> dict[str, Any]:
        base = _heuristic(pack, session)
        prev_detail = (previous or {}).get("detail") if isinstance(previous, dict) else {}
        raw = data.get("dimensions") or data.get("analysis") or data
        merged: dict[str, Any] = {}
        for key in DIMENSIONS:
            value = raw.get(key) if isinstance(raw, dict) else None
            if _text(value):
                merged[key] = _norm_field(value)
            elif prev_detail and _text((prev_detail.get(key) or {}).get("text")):
                merged[key] = dict(prev_detail[key])
            else:
                merged[key] = base[key]
        merged["evidence"] = {
            "text": _text(data.get("evidence"), 400),
            "confidence": "mid",
            "evidence": [],
        }
        return merged

    def _summary(self, pack: dict[str, Any], detail: dict[str, Any]) -> str:
        lc = pack.get("lifecycle") or {}
        t = pack.get("timeline") or {}
        ch = pack.get("channel") or {}
        need = _text((detail.get("need") or {}).get("text"), 160)
        pain = _text((detail.get("pain") or {}).get("text"), 160)
        nxt = _text((detail.get("next_move") or {}).get("text"), 220)
        unknown = _text((detail.get("unknowns") or {}).get("text"), 120)
        risk = _text((detail.get("risk") or {}).get("text"), 120)
        stage = lc.get("stage") or "未知"
        temp = lc.get("temperature")
        silent = t.get("silent_days")
        now_parts = [
            f"客户当前处于「{stage}」阶段，温度 {temp}，累计往来 {t.get('messages', 0)} 条消息。",
        ]
        if need:
            now_parts.append(f"需求方面：{need}。")
        if ch.get("name") or ch.get("display_name"):
            now_parts.append(f"渠道为{ch.get('name') or ''}，会话对象为 {ch.get('display_name') or '未命名客户'}。")
        judge_parts = []
        if pain:
            judge_parts.append(f"主要卡点/痛点是：{pain}。")
        if risk:
            judge_parts.append(f"风险信号：{risk}。")
        if silent is not None:
            judge_parts.append(f"目前已静默 {silent} 天，需判断客户是否仍有推进意愿。")
        if not judge_parts:
            judge_parts.append("目前对话证据有限，需要继续收集需求、预算与决策链信息后再判断投入优先级。")
        action_parts = [f"下一步动作：{nxt}。" if nxt else "下一步动作：先补齐需求四问（真实需求、预算、决策人、时间节点），再推进方案与报价。"]
        if unknown:
            action_parts.append(f"推进前优先确认：{unknown}。")
        return "\n".join(
            [
                "客户现状：" + "".join(now_parts),
                "核心判断：" + "".join(judge_parts),
                "".join(action_parts),
            ]
        )[:800]
