"""问 AI：用自然语言操作工作台（新增客户、改资料、改消息、备注、分析等）。

所有动作都复用 Orchestrator / Store / Workbench 已有方法落库，
不会自动发送微信消息；`send_text` 仅登记人工已手动发送的内容。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from .models import ACTION_TYPES, CONFIDENCES, INTENTS, MODES, STAGES

SYSTEM_PROMPT = """你是「黑虎AI 签单王」成交工作台里的 AI 助理。根据用户要求和当前客户上下文，输出一个 JSON 对象：
{"reply": "给用户看的中文回复", "actions": [动作对象, ...]}

只允许以下动作 type 与字段（不需要动作时 actions 为空数组）：
1. create_customer: {"name":"客户名","channel":"wecom|wechat","customer_source":"","stage":"","temperature":0,"tags":[],"note":""}
2. update_customer: {"customer":"客户名或#id，默认当前客户","fields":{...}}
   fields 可用：display_name, customer_source, stage, temperature, intent, confidence, mode, action_type, script_variant, next_followup, deal_amount, deal_date, lost_reason, objections, gaps, four_questions, decision_chain, last_quote, data, tags(数组，覆盖客户标签), note(追加一条备注)
3. edit_message: {"customer":"...","message_id":消息ID 或 "index":第几条(从1开始) 或 "old_text":"原文","new_text":"新内容","direction":"inbound|outbound"}
4. add_message: {"customer":"...","direction":"inbound|outbound","body":"内容"}
5. add_note: {"customer":"...","body":"补充信息","kind":"info"}
6. update_note: {"customer":"...","note_id":备注ID 或 "old_text":"原备注","new_text":"新备注"}
7. delete_note: {"customer":"...","note_id":备注ID}
8. analyze_customer: {"customer":"...","note":"用户提供的新信息（有则填）","reason":"manual"}
9. add_task: {"customer":"...","title":"任务标题","kind":"followup","due_at":"YYYY-MM-DD 或 今天/明天/后天"}
10. complete_task: {"task_id":任务ID 或 "title":"任务标题关键词"}
11. mark_won: {"customer":"...","amount":成交金额数字,"deal_date":"YYYY-MM-DD","note":""}
12. mark_lost: {"customer":"...","reason":"原因","note":""}
13. takeover: {"customer":"...","on":true|false}
14. recapture_customer: {"customer":"...","channel":"wecom|wechat"}
15. log_call: {"customer":"...","summary":"通话纪要","outcome":"","duration_min":0}
16. send_text: {"customer":"...","text":"人工已手动发送的内容"}（只登记，不代发微信）
17. call_script: {"customer":"...","reason":""}

规则：
- 用户只是咨询或查看信息时，actions 留空，直接在 reply 里基于上下文回答。
- 不要编造客户、消息或数据；不确定指的是哪位客户时不要执行动作，在 reply 里请用户说明。
- 修改客户资料只改用户明确要求的字段，不要把其它字段一起改掉。
- reply 用简洁中文说明你做了什么或回答了什么。
- 只输出 JSON 对象，不要 Markdown 代码块。"""

_FIELD_ALIASES = {
    "名称": "display_name", "名字": "display_name", "昵称": "display_name",
    "姓名": "display_name", "客户名称": "display_name", "name": "display_name",
    "display_name": "display_name",
    "来源": "customer_source", "客户来源": "customer_source",
    "渠道来源": "customer_source", "customer_source": "customer_source",
    "阶段": "stage", "stage": "stage",
    "温度": "temperature", "评分": "temperature", "热度": "temperature",
    "temperature": "temperature",
    "意向": "intent", "intent": "intent",
    "置信度": "confidence", "confidence": "confidence",
    "模式": "mode", "mode": "mode",
    "动作类型": "action_type", "action_type": "action_type",
    "话术版本": "script_variant", "话术风格": "script_variant",
    "script_variant": "script_variant",
    "下次跟进": "next_followup", "next_followup": "next_followup",
    "成交金额": "deal_amount", "deal_amount": "deal_amount",
    "成交日期": "deal_date", "deal_date": "deal_date",
    "流失原因": "lost_reason", "战败原因": "lost_reason",
    "lost_reason": "lost_reason",
    "异议": "objections", "objections": "objections",
    "信息缺口": "gaps", "gaps": "gaps",
    "四问": "four_questions", "four_questions": "four_questions",
    "决策链": "decision_chain", "decision_chain": "decision_chain",
    "最近报价": "last_quote", "last_quote": "last_quote",
    "data": "data",
}

_FIELD_LABELS = {
    "display_name": "名称", "customer_source": "客户来源", "stage": "阶段",
    "temperature": "温度", "intent": "意向", "confidence": "置信度",
    "mode": "模式", "action_type": "动作类型", "script_variant": "话术版本",
    "next_followup": "下次跟进", "deal_amount": "成交金额", "deal_date": "成交日期",
    "lost_reason": "流失原因", "objections": "异议", "gaps": "信息缺口",
    "four_questions": "四问", "decision_chain": "决策链", "last_quote": "最近报价",
    "data": "扩展数据", "tags": "标签",
}

_ACTION_ALIASES = {
    "add_customer": "create_customer",
    "new_customer": "create_customer",
    "modify_customer": "update_customer",
    "edit_customer": "update_customer",
    "fix_message": "edit_message",
    "update_message": "edit_message",
    "analyze": "analyze_customer",
    "refresh_analysis": "analyze_customer",
    "create_task": "add_task",
    "done_task": "complete_task",
    "finish_task": "complete_task",
    "delete_note": "delete_note",
    "remove_note": "delete_note",
    "takeover_off": "takeover",
}


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "、".join(_text(v) for v in value if _text(v))
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def _int(value, default: int = 0) -> int:
    try:
        if isinstance(value, str):
            value = value.strip().lstrip("#＃")
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = _text(value).lower()
    if text in ("false", "0", "no", "off", "取消", "解除", "关闭", "否", "不用", "不要"):
        return False
    return True


def _split_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        items = [_text(v) for v in value]
    else:
        items = re.split(r"[、,，;；/\n]+", _text(value))
    out: list[str] = []
    for item in items:
        item = item.strip().strip("。")
        if item and item not in out:
            out.append(item)
    return out


def _clip(text: str, limit: int = 120) -> str:
    text = _text(text)
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


class AskAgent:
    """问 AI 助手：LLM 规划动作，本地规则兜底，动作统一走已有业务方法。"""

    def __init__(self, wb):
        self.wb = wb

    # ---------------- 入口 ----------------
    def ask(self, payload: dict) -> dict:
        payload = payload if isinstance(payload, dict) else {}
        message = _text(payload.get("message"))
        now = datetime.now()
        ctx = self._context(payload, now)
        llm_info = {"provider": "", "fake": False, "fallback": False, "fallback_reason": "", "tokens": 0}
        if not message:
            return {
                "ok": False, "reply": "请输入你想让 AI 做的事。", "actions": [],
                "changed": False, "customer_id": ctx["customer_id"], "llm": llm_info,
                "error": "请输入内容",
            }
        history = self._history(payload.get("history"))
        provider = getattr(self.wb.orchestrator, "provider", None)
        name = _text(getattr(provider, "name", ""))
        llm_info["provider"] = name
        llm_info["fallback_reason"] = _text(getattr(provider, "fallback_reason", ""))
        use_local = (
            provider is None
            or name == "fake"
            or not callable(getattr(provider, "complete_json", None))
        )
        plan = None
        if use_local:
            llm_info["fake"] = True
            plan = self._local_plan(message, ctx)
        else:
            try:
                prompt = self._user_prompt(message, ctx, history)
                raw, tokens = provider.complete_json(
                    SYSTEM_PROMPT, prompt, max_tokens=1800, temperature=0.2
                )
                llm_info["tokens"] = _int(tokens)
                plan = self._normalize_plan(raw)
                if plan is None:
                    raise ValueError("模型返回结构不合法")
            except Exception as exc:  # noqa: BLE001
                llm_info["fallback"] = True
                if not llm_info["fallback_reason"]:
                    llm_info["fallback_reason"] = _clip(str(exc), 160)
                plan = self._local_plan(message, ctx)
        actions: list[dict] = []
        for item in (plan.get("actions") or [])[:10]:
            if not isinstance(item, dict):
                continue
            actions.append(self._run_action(item, ctx))
        ok_actions = [a for a in actions if a.get("ok")]
        failed = [a for a in actions if not a.get("ok")]
        reply = _text(plan.get("reply"))
        if ok_actions and not reply:
            reply = "\n".join(_text(a.get("message")) for a in ok_actions if a.get("message"))
        if failed:
            fails = "；".join(
                f"{_text(a.get('type')) or '动作'}：{_text(a.get('error')) or '失败'}" for a in failed
            )
            if reply:
                reply = reply + "\n未完成：" + fails
            else:
                reply = "部分操作未完成：" + fails
        if not reply:
            reply = self._help_reply(ctx)
        out_cid = ctx["customer_id"]
        for act in ok_actions:
            if act.get("customer_id"):
                out_cid = _int(act.get("customer_id"))
        return {
            "ok": True,
            "reply": reply,
            "actions": actions,
            "changed": bool(ok_actions),
            "customer_id": out_cid or 0,
            "llm": llm_info,
            "error": None,
        }

    # ---------------- 上下文 ----------------
    def _context(self, payload: dict, now: datetime) -> dict:
        store = self.wb.store
        cid = _int(payload.get("customer_id"))
        session = store.get_session(cid) if cid > 0 else None
        if session is None:
            cid = 0
        data = dict((session or {}).get("data") or {})
        channel = (
            _text(payload.get("channel"))
            or _text((session or {}).get("channel"))
            or _text(data.get("last_channel"))
            or "wecom"
        )
        messages: list[dict] = []
        notes: list[dict] = []
        analysis: dict = {}
        if cid > 0:
            rows = store.recent_messages(cid, 500) or []
            rows.sort(
                key=lambda m: (
                    str(m.get("occurred_at") or m.get("created_at") or ""),
                    _int(m.get("id")),
                )
            )
            messages = rows
            notes = store.list_notes(cid, limit=100) or []
            analysis = store.get_analysis(cid) or {}
        return {
            "now": now,
            "customer_id": cid,
            "session": session,
            "channel": channel,
            "messages": messages,
            "notes": notes,
            "analysis": analysis,
        }

    def _history(self, raw) -> list[dict]:
        out: list[dict] = []
        if not isinstance(raw, list):
            return out
        for item in raw[-12:]:
            if not isinstance(item, dict):
                continue
            role = _text(item.get("role"))
            if role not in ("user", "assistant"):
                continue
            content = _clip(item.get("content"), 500)
            if content:
                out.append({"role": role, "content": content})
        return out

    def _customers_brief(self) -> str:
        try:
            rows = self.wb.store.list_sessions(include_won=True) or []
        except Exception:  # noqa: BLE001
            rows = []
        lines = []
        for s in rows[:80]:
            lines.append(
                "#{id} {name} [{channel}/{stage}/{temp}°]".format(
                    id=s.get("customer_id") or s.get("id"),
                    name=_text(s.get("display_name")) or "未命名",
                    channel=_text(s.get("channel")) or "-",
                    stage=_text(s.get("stage")) or "-",
                    temp=_int(s.get("temperature")),
                )
            )
        return "\n".join(lines) or "（暂无客户）"

    def _user_prompt(self, message: str, ctx: dict, history: list[dict]) -> str:
        now: datetime = ctx["now"]
        parts = [f"当前时间：{now.strftime('%Y-%m-%d %H:%M')}（星期{'一二三四五六日'[now.weekday()]}）"]
        session = ctx.get("session")
        if session:
            data = session.get("data") or {}
            tags = data.get("tags") or []
            flags = []
            if session.get("won"):
                flags.append("已成交")
            if session.get("lost"):
                flags.append("已战败")
            if session.get("takeover"):
                flags.append("人工接管中")
            parts.append("当前客户上下文：")
            parts.append(
                f"- 客户 #{session.get('customer_id') or session.get('id')} {session.get('display_name') or '未命名'}"
                f" | 渠道 {session.get('channel') or '-'}"
                f" | 阶段 {session.get('stage') or '-'}"
                f" | 温度 {session.get('temperature') or 0}"
                f" | 模式 {session.get('mode') or '-'}"
                f" | 意向 {session.get('intent') or '-'}"
                f" | 置信度 {session.get('confidence') or '-'}"
                f" | 来源 {session.get('customer_source') or '-'}"
                f" | 动作类型 {session.get('action_type') or '-'}"
                f" | 标签 {'、'.join(_text(t) for t in tags) or '-'}"
                f" | 下次跟进 {session.get('next_followup') or '-'}"
                f" | 成交金额 {session.get('deal_amount') or 0}"
                f" | 成交日期 {session.get('deal_date') or '-'}"
                f" | 战败原因 {session.get('lost_reason') or '-'}"
                + (f" | 状态 {'、'.join(flags)}" if flags else "")
            )
        else:
            parts.append("当前没有选中客户。")
        notes = ctx.get("notes") or []
        if notes:
            parts.append("客户备注（#id kind 内容）：")
            for n in notes[-50:]:
                parts.append(
                    f"- #{n.get('id')} [{n.get('kind') or 'info'}] {_clip(n.get('body'), 200)}"
                )
        analysis = ctx.get("analysis") or {}
        summary = _text(analysis.get("summary"))
        if summary:
            parts.append("已有客户分析摘要：" + _clip(summary, 600))
        messages = ctx.get("messages") or []
        if messages:
            parts.append("最近会话消息（序号 方向 时间 内容）：")
            recent = messages[-30:]
            start = len(messages) - len(recent)
            for offset, m in enumerate(recent, start=start + 1):
                direction = "客户" if m.get("direction") == "inbound" else "我方"
                parts.append(
                    f"{offset}. [#{m.get('id')}] {direction} "
                    f"{str(m.get('occurred_at') or m.get('created_at') or '')[:16]} "
                    f"{_clip(m.get('body'), 120)}"
                )
        parts.append("客户列表（#id 名称 [渠道/阶段/温度]）：\n" + self._customers_brief())
        if history:
            parts.append("最近对话：")
            for item in history:
                role = "用户" if item["role"] == "user" else "AI"
                parts.append(f"- {role}：{_clip(item['content'], 300)}")
        parts.append("用户本次输入：" + message)
        parts.append("请输出 JSON。")
        return "\n".join(parts)

    def _normalize_plan(self, raw) -> dict | None:
        if not isinstance(raw, dict):
            return None
        reply = _text(raw.get("reply") or raw.get("message") or raw.get("answer"))
        raw_actions = raw.get("actions")
        if raw_actions is None:
            raw_actions = raw.get("operations") or []
        if isinstance(raw_actions, dict):
            raw_actions = [raw_actions]
        if not isinstance(raw_actions, list):
            raw_actions = []
        actions: list[dict] = []
        for item in raw_actions:
            if not isinstance(item, dict):
                continue
            atype = _text(item.get("type") or item.get("action") or item.get("tool"))
            if not atype:
                continue
            act = dict(item)
            act["type"] = atype
            actions.append(act)
        if not reply and not actions:
            return None
        return {"reply": reply, "actions": actions}

    def _help_reply(self, ctx: dict) -> str:
        if ctx.get("customer_id"):
            name = _text((ctx.get("session") or {}).get("display_name")) or f"#{ctx['customer_id']}"
            return (
                f"我可以直接帮你操作当前客户「{name}」或其它客户，例如：\n"
                "· 新增客户：新增客户 王总，来源 抖音\n"
                "· 改资料：把客户王总的阶段改为 报价中、标签改为 高意向、备注：下周再到店\n"
                "· 改消息：把第 3 条消息改为 你们交期多久\n"
                "· 分析：分析一下王总，补充：预算 5 万\n"
                "· 其它：完成任务 #3、标记成交 12000、重新采集会话、记录电话纪要……"
            )
        return (
            "我可以直接帮你操作工作台，例如：\n"
            "· 新增客户 王总\n"
            "· 把客户王总的阶段改为 报价中、标签改为 高意向\n"
            "· 修改某条消息内容、添加备注、分析指定客户\n"
            "· 标记成交/战败、重新采集会话、记录电话、生成电话话术\n"
            "先选中一个客户再提问，我就能直接针对他操作。"
        )

    # ---------------- 动作派发 ----------------
    def _run_action(self, act: dict, ctx: dict) -> dict:
        raw_type = _text(act.get("type") or act.get("action"))
        atype = _ACTION_ALIASES.get(raw_type, raw_type)
        handler = getattr(self, "_act_" + atype.replace("-", "_"), None) if atype else None
        if handler is None:
            return {"type": raw_type or "unknown", "ok": False, "error": f"不支持的动作：{raw_type or '空'}"}
        try:
            result = handler(act, ctx)
        except Exception as exc:  # noqa: BLE001
            return {"type": atype, "ok": False, "error": _text(exc) or "执行失败"}
        if not isinstance(result, dict):
            return {"type": atype, "ok": False, "error": "动作返回异常"}
        result.setdefault("type", atype)
        return result

    def _resolve_customer(self, ref, default_id: int = 0) -> int:
        store = self.wb.store
        if ref is None or _text(ref) == "":
            if default_id and store.get_session(default_id):
                return default_id
            raise ValueError("请先选中客户，或说明客户名称/#id")
        if isinstance(ref, (int, float)):
            cid = _int(ref)
            if cid and store.get_session(cid):
                return cid
            raise ValueError(f"找不到客户 #{cid}")
        text = _text(ref).lstrip("#＃")
        if not text:
            raise ValueError("客户名称不能为空")
        if text.isdigit():
            cid = _int(text)
            if cid and store.get_session(cid):
                return cid
        sessions = store.list_sessions(include_won=True) or []
        def _name(s):
            return _text(s.get("display_name"))
        def _sid(s):
            return _int(s.get("customer_id") or s.get("id"))
        exact = [s for s in sessions if _name(s) == text]
        if len(exact) == 1:
            return _sid(exact[0])
        if len(exact) > 1:
            ids = "、".join(f"#{_sid(s)}" for s in exact)
            raise ValueError(f"有 {len(exact)} 位同名客户「{text}」（{ids}），请用 #id 指定")
        partial = [s for s in sessions if text in _name(s) or (_name(s) and _name(s) in text)]
        if len(partial) == 1:
            return _sid(partial[0])
        if len(partial) > 1:
            ids = "、".join(f"#{_sid(s)} {_name(s)}" for s in partial[:5])
            raise ValueError(f"匹配到多位客户：{ids}，请用 #id 指定")
        try:
            resolved = self.wb.orchestrator.resolve_customer_ref(text)
        except Exception:  # noqa: BLE001
            resolved = None
        if resolved and store.get_session(_int(resolved)):
            return _int(resolved)
        raise ValueError(f"找不到客户「{text}」")

    def _collect_fields(self, raw: dict) -> tuple[dict, list[str] | None, str]:
        fields: dict = {}
        tags: list[str] | None = None
        note = ""
        seen: set[str] = set()

        def consume(source: dict) -> None:
            nonlocal tags, note
            for key, value in source.items():
                key_text = _text(key)
                if key_text in (
                    "type", "action", "tool", "customer", "customer_id", "customer_ref",
                    "fields", "updates", "changes",
                ):
                    continue
                if key_text in ("tags", "标签"):
                    tags = _split_list(value)
                    continue
                if key_text in ("note", "备注"):
                    text = _text(value)
                    if text:
                        note = (note + "；" if note else "") + text
                    continue
                canonical = _FIELD_ALIASES.get(key_text) or (
                    key_text if key_text in _FIELD_LABELS and key_text != "tags" else ""
                )
                if not canonical or canonical in seen or canonical == "tags":
                    continue
                if canonical == "data":
                    if isinstance(value, dict):
                        fields["data"] = dict(value)
                    continue
                fields[canonical] = value
                seen.add(canonical)

        nested = raw.get("fields")
        if nested is None:
            nested = raw.get("updates")
        if nested is None:
            nested = raw.get("changes")
        if isinstance(nested, dict):
            consume(nested)
        consume(raw)
        return fields, tags, note

    def _apply_update(self, cid: int, fields: dict, tags: list[str] | None, note: str) -> tuple[list[str], dict]:
        store = self.wb.store
        existing = store.get_session(cid) or {}
        payload = dict(fields)
        if tags is not None:
            data = dict(existing.get("data") or {})
            data["tags"] = tags
            payload["data"] = data
        changed = list(payload.keys())
        if payload:
            res = self.wb.session_update(cid, payload)
            if not isinstance(res, dict) or not res.get("ok"):
                raise ValueError(_text((res or {}).get("error")) or "更新客户资料失败")
        note_res: dict = {}
        if note:
            note_res = self.wb.orchestrator.add_customer_note(cid, note) or {}
            if note_res and not note_res.get("ok"):
                raise ValueError(_text(note_res.get("error")) or "添加备注失败")
        return changed, note_res

    # ---------------- 客户 ----------------
    def _act_create_customer(self, act: dict, ctx: dict) -> dict:
        o = self.wb.orchestrator
        store = self.wb.store
        name = _text(act.get("name") or act.get("display_name") or act.get("customer_name"))
        if not name:
            raise ValueError("缺少客户名称")
        channel = _text(act.get("channel")) or _text(ctx.get("channel")) or "wecom"
        now = ctx["now"]
        stamp = now.strftime("%Y%m%d%H%M%S")
        seq = 0
        while True:
            key = f"ask:{channel}:{stamp}" + (f":{seq}" if seq else "")
            if not store.get_mapping(channel, key):
                break
            seq += 1
        cid = _int(o.create_customer(channel, key, name, basis="问AI新建客户", now=now))
        if cid <= 0:
            raise ValueError("新建客户失败")
        fields, tags, note = self._collect_fields(act)
        if tags is None and act.get("tags") is not None:
            tags = _split_list(act.get("tags"))
        if not note:
            note = _text(act.get("note") or act.get("备注"))
        if fields or tags is not None or note:
            self._apply_update(cid, fields, tags, note)
        dup: list[int] = []
        try:
            dup = [x for x in (o.find_same_name_customers(name, channel) or []) if _int(x) != cid]
        except Exception:  # noqa: BLE001
            dup = []
        msg = f"已新增客户「{name}」#{cid}（渠道 {channel}）"
        if dup:
            msg += "，注意已有同名客户 " + "、".join(f"#{d}" for d in dup)
        return {"type": "create_customer", "ok": True, "message": msg, "customer_id": cid}

    def _act_update_customer(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(
            act.get("customer") if act.get("customer") not in (None, "") else act.get("customer_id"),
            ctx["customer_id"],
        )
        fields, tags, note = self._collect_fields(act)
        if not fields and tags is None and not note:
            raise ValueError("没有识别到需要修改的客户资料字段")
        changed, note_res = self._apply_update(cid, fields, tags, note)
        session = self.wb.store.get_session(cid) or {}
        name = _text(session.get("display_name")) or f"#{cid}"
        describe = []
        if fields:
            for key in changed:
                if key == "data":
                    continue
                if key == "display_name":
                    continue
                describe.append(_FIELD_LABELS.get(key, key))
        if "display_name" in fields:
            describe.insert(0, "名称")
        if tags is not None:
            describe.append("标签→" + ("、".join(tags) if tags else "空"))
        if note:
            describe.append("新增备注")
        msg = f"已更新客户「{name}」#{cid}：" + "、".join(describe or ["资料"])
        return {
            "type": "update_customer", "ok": True, "message": msg,
            "customer_id": cid, "updated": changed, "note_id": note_res.get("note_id"),
        }

    # ---------------- 消息 ----------------
    def _messages_of(self, cid: int) -> list[dict]:
        rows = self.wb.store.recent_messages(cid, 500) or []
        rows.sort(
            key=lambda m: (
                str(m.get("occurred_at") or m.get("created_at") or ""),
                _int(m.get("id")),
            )
        )
        return rows

    def _act_edit_message(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        new_text = _text(act.get("new_text") or act.get("text") or act.get("body") or act.get("content"))
        if not new_text:
            raise ValueError("缺少要改成的新内容 new_text")
        direction = self._direction(act.get("direction"), allow_empty=True)
        rows = self._messages_of(cid)
        if direction:
            rows = [m for m in rows if m.get("direction") == direction]
        row = None
        if act.get("message_id") not in (None, ""):
            mid = _int(act.get("message_id"))
            row = next((m for m in rows if _int(m.get("id")) == mid), None)
        elif act.get("index") not in (None, ""):
            idx = _int(act.get("index"))
            if 1 <= idx <= len(rows):
                row = rows[idx - 1]
        elif _text(act.get("old_text")):
            old = _text(act.get("old_text"))
            exact = [m for m in rows if _text(m.get("body")) == old]
            if exact:
                if len(exact) > 1:
                    raise ValueError(f"有 {len(exact)} 条内容相同，请用 message_id 或 index 指定")
                row = exact[0]
            else:
                hits = [m for m in rows if old in _text(m.get("body"))]
                if len(hits) == 1:
                    row = hits[0]
                elif len(hits) > 1:
                    raise ValueError(f"有 {len(hits)} 条消息包含该内容，请用 message_id 或 index 指定")
        if row is None:
            raise ValueError("未找到要修改的历史消息（可用 message_id、index 或 old_text 指定）")
        mid = _int(row.get("id"))
        old_text = _text(row.get("body"))
        if old_text == new_text:
            return {
                "type": "edit_message", "ok": True, "message": f"消息 #{mid} 内容未变化",
                "customer_id": cid, "message_id": mid, "old_text": old_text, "new_text": new_text,
            }
        if not self.wb.store.update_message_body(mid, new_text):
            raise ValueError(f"更新消息 #{mid} 失败")
        msg = f"已把消息 #{mid} 从「{_clip(old_text, 40)}」改为「{_clip(new_text, 40)}」"
        return {
            "type": "edit_message", "ok": True, "message": msg,
            "customer_id": cid, "message_id": mid, "old_text": old_text, "new_text": new_text,
        }

    def _direction(self, value, allow_empty: bool = False) -> str:
        text = _text(value).lower()
        if not text:
            if allow_empty:
                return ""
            return "inbound"
        if text in ("inbound", "in", "客户", "对方", "客方", "收到", "接收"):
            return "inbound"
        if text in ("outbound", "out", "我方", "销售", "我", "发送", "已发送", "己方"):
            return "outbound"
        raise ValueError(f"无法识别消息方向：{_text(value)}")

    def _act_add_message(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        body = _text(act.get("body") or act.get("text") or act.get("content") or act.get("message"))
        if not body:
            raise ValueError("缺少消息内容")
        direction = self._direction(act.get("direction"))
        session = self.wb.store.get_session(cid) or {}
        data = session.get("data") or {}
        channel = _text(act.get("channel")) or _text(session.get("channel")) or _text(data.get("last_channel")) or "wecom"
        mid = _int(self.wb.store.add_message(cid, channel, direction, body, processed=True))
        if mid <= 0:
            raise ValueError("添加消息失败")
        side = "客户" if direction == "inbound" else "我方"
        return {
            "type": "add_message", "ok": True, "message": f"已为会话添加一条{side}消息 #{mid}",
            "customer_id": cid, "message_id": mid,
        }

    # ---------------- 备注 ----------------
    def _act_add_note(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        body = _text(act.get("body") or act.get("note") or act.get("content") or act.get("text"))
        if not body:
            raise ValueError("缺少备注内容")
        kind = _text(act.get("kind")) or "info"
        res = self.wb.orchestrator.add_customer_note(cid, body, kind=kind) or {}
        if not res.get("ok"):
            raise ValueError(_text(res.get("error")) or "添加备注失败")
        return {
            "type": "add_note", "ok": True,
            "message": f"已添加备注 #{res.get('note_id')} 并刷新分析：「{_clip(body, 60)}」",
            "customer_id": cid, "note_id": res.get("note_id"), "summary": _clip(res.get("summary"), 200),
        }

    def _act_update_note(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        new_text = _text(act.get("new_text") or act.get("text") or act.get("body") or act.get("content") or act.get("note"))
        if not new_text:
            raise ValueError("缺少备注的新内容")
        notes = self.wb.store.list_notes(cid, limit=100) or []
        target = None
        if act.get("note_id") not in (None, ""):
            nid = _int(act.get("note_id"))
            target = next((n for n in notes if _int(n.get("id")) == nid), None)
            if target is None:
                raise ValueError(f"备注 #{nid} 不存在或不属于该客户")
        elif _text(act.get("old_text")):
            old = _text(act.get("old_text"))
            exact = [n for n in notes if _text(n.get("body")) == old]
            if exact:
                if len(exact) > 1:
                    raise ValueError("有多条内容相同的备注，请用 note_id 指定")
                target = exact[0]
            else:
                hits = [n for n in notes if old in _text(n.get("body"))]
                if len(hits) == 1:
                    target = hits[0]
                elif len(hits) > 1:
                    raise ValueError("有多条备注包含该内容，请用 note_id 指定")
        else:
            if notes:
                target = notes[-1]
        if target is None:
            raise ValueError("未找到要修改的备注（客户可能还没有备注）")
        nid = _int(target.get("id"))
        if not self.wb.store.update_note(nid, new_text):
            raise ValueError(f"更新备注 #{nid} 失败")
        self.wb.orchestrator.refresh_analysis(cid, reason="note_update")
        return {
            "type": "update_note", "ok": True,
            "message": f"已修改备注 #{nid} 并刷新分析：「{_clip(new_text, 60)}」",
            "customer_id": cid, "note_id": nid,
        }

    def _act_delete_note(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        if act.get("note_id") in (None, ""):
            raise ValueError("需要指定要删除的备注 note_id")
        nid = _int(act.get("note_id"))
        notes = self.wb.store.list_notes(cid, limit=100) or []
        if not any(_int(n.get("id")) == nid for n in notes):
            raise ValueError(f"备注 #{nid} 不存在或不属于该客户")
        if not self.wb.store.delete_note(nid):
            raise ValueError(f"删除备注 #{nid} 失败")
        self.wb.orchestrator.refresh_analysis(cid, reason="note_delete")
        return {
            "type": "delete_note", "ok": True, "message": f"已删除备注 #{nid} 并刷新分析",
            "customer_id": cid, "note_id": nid,
        }

    # ---------------- Part3：分析与业务动作 ----------------
    def _act_analyze_customer(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        note = _text(act.get("note") or act.get("info") or act.get("extra") or act.get("content"))
        reason = _text(act.get("reason")) or "ask"
        res = self.wb.analysis_refresh(cid, {"note": note, "reason": reason})
        if not isinstance(res, dict) or not res.get("ok"):
            err = (res or {}).get("error") if isinstance(res, dict) else ""
            raise ValueError(err or "重新分析失败")
        summary = _clip(_text(res.get("summary")), 300)
        msg = "已重新分析客户"
        if note:
            msg += "，并把新信息写入备注"
        if summary:
            msg += f"：{summary}"
        out = {
            "type": "analyze_customer", "ok": True, "message": msg,
            "customer_id": cid, "summary": summary,
        }
        added = res.get("added_note")
        if isinstance(added, dict):
            out["note_id"] = _int(added.get("id"))
        elif added:
            notes = self.wb.store.list_notes(cid, limit=100) or []
            if notes:
                out["note_id"] = _int(notes[-1].get("id"))
        return out

    def _act_add_task(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        title = _text(act.get("title") or act.get("task") or act.get("content") or act.get("text"))
        if not title:
            raise ValueError("缺少任务内容")
        kind = _text(act.get("kind")) or "followup"
        due = _parse_due(act.get("due_at") or act.get("due"), ctx["now"])
        tid = self.wb.store.add_task(cid, kind, title, due)
        if not tid:
            raise ValueError("任务已存在或添加失败")
        msg = f"已新增任务 #{tid}：{_clip(title, 60)}"
        if due is not None:
            msg += f"（截止 {due.strftime('%Y-%m-%d %H:%M')}）"
        return {"type": "add_task", "ok": True, "message": msg, "customer_id": cid, "task_id": int(tid)}

    def _act_complete_task(self, act: dict, ctx: dict) -> dict:
        store = self.wb.store
        tid = _int(act.get("task_id"))
        if tid:
            if not store.complete_task(tid):
                raise ValueError(f"任务 #{tid} 不存在或已完成")
            return {"type": "complete_task", "ok": True, "message": f"已完成任务 #{tid}", "task_id": tid}
        keyword = _text(act.get("title") or act.get("task") or act.get("keyword") or act.get("text"))
        if not keyword:
            raise ValueError("需要指定要完成的任务编号或关键词")
        cid = 0
        ref = act.get("customer") or act.get("customer_id")
        if ref not in (None, "", 0):
            cid = self._resolve_customer(ref, ctx["customer_id"])
        tasks = store.list_tasks() or []
        hits = []
        for t in tasks:
            if cid and _int(t.get("customer_id")) != cid:
                continue
            if keyword in _text(t.get("title")) or keyword == str(t.get("id")):
                hits.append(t)
        if not hits:
            raise ValueError(f"未找到未完成任务「{keyword}」")
        if len(hits) > 1:
            ids = ", ".join(f"#{t.get('id')}" for t in hits[:5])
            raise ValueError(f"匹配到多个任务（{ids}），请用任务编号指定")
        tid = _int(hits[0].get("id"))
        if not store.complete_task(tid):
            raise ValueError(f"任务 #{tid} 不存在或已完成")
        return {
            "type": "complete_task", "ok": True,
            "message": f"已完成任务 #{tid}：{_clip(_text(hits[0].get('title')), 60)}",
            "task_id": tid, "customer_id": _int(hits[0].get("customer_id")),
        }

    def _act_mark_won(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        amount = _parse_amount(act.get("amount") or act.get("deal_amount") or act.get("price"))
        now = ctx["now"]
        deal_date = _text(act.get("deal_date") or act.get("date")) or now.strftime("%Y-%m-%d")
        note = _text(act.get("note"))
        self.wb.orchestrator.mark_won(cid, amount, deal_date, note)
        msg = "已标记为成交"
        if amount:
            msg += f"，金额 {amount:g} 元"
        msg += f"，成交日期 {deal_date}"
        return {"type": "mark_won", "ok": True, "message": msg, "customer_id": cid, "amount": amount}

    def _act_mark_lost(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        reason = _text(act.get("reason") or act.get("lost_reason") or act.get("note")) or "未说明"
        note = _text(act.get("note") if act.get("note") != act.get("reason") else "")
        self.wb.orchestrator.mark_lost(cid, reason, note=note)
        return {
            "type": "mark_lost", "ok": True,
            "message": f"已标记为战败/流失，原因：{_clip(reason, 60)}",
            "customer_id": cid,
        }

    def _act_takeover(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        raw = act.get("on", act.get("takeover", act.get("enable", True)))
        on = _as_bool(raw, True)
        self.wb.orchestrator.takeover(cid, on)
        return {
            "type": "takeover", "ok": True,
            "message": "已开启人工接管（AI 不再自动出话术）" if on else "已解除人工接管",
            "customer_id": cid, "takeover": on,
        }

    def _act_recapture_customer(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        channel = _text(act.get("channel")) or ctx.get("channel") or "wecom"
        res = self.wb.recapture_customer(cid, {"channel": channel})
        if not isinstance(res, dict) or not res.get("ok"):
            err = ""
            if isinstance(res, dict):
                err = _text(res.get("error") or res.get("message"))
            raise ValueError(err or "重新采集失败")
        msg = (
            f"已重新采集会话：同步 {_int(res.get('synced'))} 条，更新 {_int(res.get('updated'))} 条，"
            f"新增客户 {_int(res.get('inbound'))} / 我方 {_int(res.get('outbound'))} 条"
        )
        return {
            "type": "recapture_customer", "ok": True, "message": msg,
            "customer_id": cid, "channel": _text(res.get("channel")) or channel,
            "synced": _int(res.get("synced")), "updated": _int(res.get("updated")),
        }

    def _act_log_call(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        summary = _text(act.get("summary") or act.get("content") or act.get("note") or act.get("text"))
        if not summary:
            raise ValueError("缺少通话纪要内容")
        outcome = _text(act.get("outcome") or act.get("result"))
        duration = max(0, _int(act.get("duration_min") or act.get("duration")))
        self.wb.orchestrator.log_call(cid, summary, outcome, duration)
        msg = f"已记录通话纪要：{_clip(summary, 80)}"
        if outcome:
            msg += f"（结果：{outcome}）"
        return {"type": "log_call", "ok": True, "message": msg, "customer_id": cid}

    def _act_send_text(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        text = _text(act.get("text") or act.get("content") or act.get("message") or act.get("body"))
        if not text:
            raise ValueError("缺少已发送的消息内容")
        r = self.wb.orchestrator.send_text(cid, text, now=ctx["now"])
        status = _text(getattr(r, "status", ""))
        if status == "ignored":
            err = _text(getattr(r, "message", "")) or "记录失败"
            raise ValueError(err)
        return {
            "type": "send_text", "ok": True,
            "message": f"已登记人工已手动发送的消息（本程序不代发微信）：「{_clip(text, 60)}」",
            "customer_id": cid,
        }

    def _act_call_script(self, act: dict, ctx: dict) -> dict:
        cid = self._resolve_customer(act.get("customer") or act.get("customer_id"), ctx["customer_id"])
        reason = _text(act.get("reason")) or "电话沟通"
        script = self.wb.orchestrator.call_script(cid, reason, now=ctx["now"])
        key_points = _script_summary(script)
        msg = "已生成电话话术"
        if key_points:
            msg += f"：{_clip(key_points, 240)}"
        return {
            "type": "call_script", "ok": True, "message": msg,
            "customer_id": cid, "script": script if isinstance(script, dict) else {},
        }

    # ---------------- Part4：解析与本地规则 ----------------
    # ---------------- 本地规则兜底 ----------------
    def _local_plan(self, message: str, ctx: dict) -> dict:
        """未接入真实模型时的本地规则规划：顺序匹配，首个命中生效。"""
        text = _text(message)
        if not text:
            return {"reply": self._help_reply(ctx), "actions": []}
        for fn in (
            self._try_create_customer_local,
            self._try_task_local,
            self._try_note_local,
            self._try_message_local,
            self._try_tag_local,
            self._try_outcome_local,
            self._try_takeover_local,
            self._try_call_local,
            self._try_send_local,
            self._try_recapture_local,
            self._try_field_local,
            self._try_analyze_local,
        ):
            try:
                res = fn(text, ctx)
            except Exception:  # noqa: BLE001
                res = None
            if res is not None:
                return res
        return self._fallback_local(text, ctx)

    def _local_ref(self, text: str, ctx: dict):
        """本地规则优先从文本里识别提到的客户名，识别不到用当前客户。"""
        return _guess_ref(self.wb.store, text) or ctx["customer_id"] or ""

    def _try_create_customer_local(self, text: str, ctx: dict) -> dict | None:
        m = re.match(
            r"^(?:请|帮我|麻烦)?\s*(?:新增|新建|添加|创建|增加|加)\s*(?:一个|一位|个)?\s*(?:新)?\s*(?:的)?\s*客户",
            text,
        )
        if not m:
            return None
        rest = text[m.end():].strip(" ：:，,、")
        if not rest:
            return {
                "reply": "请告诉我要新增的客户名称，例如：新增客户 张三，来源 转介绍，标签 新手、价格敏感，备注 预算有限",
                "actions": [],
            }
        name_part = re.sub(
            r"^(?:名字叫|名字是|名字为|名叫|名称叫|名称是|名称|叫做|叫|是|为)\s*", "", rest
        )
        tokens = re.split(r"[，,；;\n\s]+", name_part)
        name = (tokens[0] if tokens else "").strip("「」『』\"'“”")
        if not name or _ATTR_START_RE.match(name):
            return {
                "reply": "没听清客户名称，请用「新增客户 张三，来源 转介绍，标签 新手」这样的格式。",
                "actions": [],
            }
        fields, tags, note = _parse_attrs(rest)
        act: dict = {"type": "create_customer", "name": name}
        if re.search(r"微信|wechat", text, re.I):
            act["channel"] = "wechat"
        elif re.search(r"企微|企业微信|wecom", text, re.I):
            act["channel"] = "wecom"
        else:
            act["channel"] = ctx.get("channel") or "wecom"
        if fields:
            act["fields"] = fields
        if tags is not None:
            act["tags"] = tags
        if note:
            act["note"] = note
        return {"reply": "", "actions": [act]}

    def _try_note_local(self, text: str, ctx: dict) -> dict | None:
        if "备注" not in text and "补充信息" not in text and "补充一下" not in text:
            return None
        ref = self._local_ref(text, ctx)
        notes = ctx.get("notes") or []
        # 删除备注
        if re.search(r"(?:删除|删掉|删去|去掉|移除)\s*(?:一条|这条|那条)?\s*备注", text):
            m = re.search(r"备注\s*[#＃]?\s*(\d+)", text) or re.search(r"[#＃]\s*(\d+)", text)
            if m:
                return {
                    "reply": "",
                    "actions": [{"type": "delete_note", "customer": ref, "note_id": _int(m.group(1))}],
                }
            q = re.search(r"[「『\"“']([^」』\"”']+)[」』\"”']", text)
            if q:
                old = q.group(1)
                hits = [n for n in notes if old in _text(n.get("body"))]
                if len(hits) == 1:
                    return {
                        "reply": "",
                        "actions": [
                            {"type": "delete_note", "customer": ref, "note_id": _int(hits[0].get("id"))}
                        ],
                    }
                if not hits:
                    return {"reply": f"当前客户的备注里没有「{old}」。", "actions": []}
                ids = "、".join(f"#{_int(n.get('id'))}" for n in hits[:5])
                return {
                    "reply": f"有多条备注包含「{old}」（{ids}），请用「删除备注 #编号」指定。",
                    "actions": [],
                }
            return {"reply": "请用「删除备注 #编号」或「删除备注「内容」」指定要删的备注。", "actions": []}
        # 修改备注（必须明确是“备注…改为…”或「旧备注」改为「新备注」）
        m = re.search(
            r"备注\s*(?:[#＃]\s*(\d+)|第\s*(\d+)\s*条)?\s*(?:的)?(?:内容)?\s*"
            r"(?:改为|改成|更正为|修正为|更新为|修改为|换成)\s*[：:]?\s*(.+)$",
            text,
        )
        q = re.search(
            r"[「『\"“']([^」』\"”']+)[」』\"”']\s*(?:改为|改成|更正为|修正为|更新为|修改为|换成)\s*"
            r"[「『\"“']?([^」』\"”'，,。]+)",
            text,
        )
        if m or q:
            old = ""
            nid = 0
            if m:
                new_text = m.group(3).strip().strip(_QUOTES)
                if m.group(1):
                    nid = _int(m.group(1))
                elif m.group(2):
                    i = _int(m.group(2))
                    if notes and 1 <= i <= len(notes):
                        nid = _int(notes[i - 1].get("id"))
                    elif notes:
                        return {"reply": f"该客户共有 {len(notes)} 条备注，没有第 {i} 条。", "actions": []}
            else:
                old = q.group(1)
                new_text = q.group(2).strip().strip(_QUOTES)
            if not new_text:
                return {"reply": "请告诉我要把备注改成什么内容。", "actions": []}
            act = {"type": "update_note", "customer": ref, "new_text": new_text}
            if nid:
                act["note_id"] = nid
            elif old:
                act["old_text"] = old
            return {"reply": "", "actions": [act]}
        # 新增备注：只有“添加/新增/写…备注”或以“备注/补充…”开头时才当作加备注，
        # 避免把“标记成交，备注：首单”这类复合指令误判成加备注。
        m = re.search(
            r"(?:添加|新增|加上|加|写|记录|记)\s*(?:一条|条|一个)?\s*(?:备注|补充信息|补充一下|补充)\s*"
            r"(?:一下)?\s*(?:为|是|[:：])?\s*(.+)$",
            text,
        )
        if not m:
            m = re.match(
                r"^(?:请|帮我|麻烦)?\s*(?:给(?:客户|他|她)?)?\s*"
                r"(?:备注|补充信息|补充一下|补充|记录一下|记一下)\s*(?:一下)?\s*(?:为|是|[:：])?\s*(.+)$",
                text.strip(),
            )
        if m and m.group(1).strip():
            body = m.group(1).strip()
            if body in ("。", "."):
                return {"reply": "请告诉我要记录的备注内容。", "actions": []}
            return {
                "reply": "",
                "actions": [{"type": "add_note", "customer": ref, "body": body, "kind": "info"}],
            }
        return None

    def _try_message_local(self, text: str, ctx: dict) -> dict | None:
        if "备注" in text:
            return None
        ref = self._local_ref(text, ctx)
        msgs = ctx.get("messages") or []
        # 按消息编号修改
        m = re.search(
            r"(?:消息|记录|对话)\s*[#＃]\s*(\d+)[^，,。]*(?:改为|改成|更正为|修正为)\s*[：:]?\s*(.+)$",
            text,
        )
        if m:
            return {
                "reply": "",
                "actions": [
                    {
                        "type": "edit_message", "customer": ref,
                        "message_id": _int(m.group(1)),
                        "new_text": m.group(2).strip().strip("「」『』\"'“”"),
                    }
                ],
            }
        # 第 N 条消息修改
        m = re.search(
            r"第\s*(\d+)\s*条(?:消息|会话|对话|记录|聊天记录|聊天)?[^，,。]*(?:改为|改成|更正为|修正为|应该是)\s*[：:]?\s*(.+)$",
            text,
        )
        if m:
            return {
                "reply": "",
                "actions": [
                    {
                        "type": "edit_message", "customer": ref,
                        "index": _int(m.group(1)),
                        "new_text": m.group(2).strip().strip("「」『』\"'“”"),
                    }
                ],
            }
        # 引号内容：把「旧内容」改为「新内容」
        q = re.search(
            r"[" + _QUOTES + r"]([^" + _QUOTES + r"]+)[" + _QUOTES + r"]\s*"
            r"(?:应该|其实)?(?:改为|改成|更正为|修正为|换成)\s*[：:]?\s*"
            r"[" + _QUOTES + r"]?([^" + _QUOTES + r"]+?)[" + _QUOTES + r"]?\s*[。.!！]?$",
            text,
        )
        if q:
            old, new_text = q.group(1), q.group(2)
            in_msgs = any(old in _text(x.get("body")) for x in msgs)
            talk = ("消息", "会话", "聊天", "对话", "记录")
            if in_msgs or any(k in text for k in talk):
                return {
                    "reply": "",
                    "actions": [
                        {"type": "edit_message", "customer": ref, "old_text": old, "new_text": new_text}
                    ],
                }
        return None

    def _try_tag_local(self, text: str, ctx: dict) -> dict | None:
        if "标签" not in text:
            return None
        ref = self._local_ref(text, ctx)
        session = ctx.get("session") or {}
        data = dict(session.get("data") or {})
        existing = _split_list(data.get("tags"))
        extra = self._parse_local_fields(text, ctx)

        def _tag_action(tags_list: list[str]) -> dict:
            act: dict = {"type": "update_customer", "customer": ref, "tags": tags_list}
            if extra:
                act["fields"] = extra
            return {"reply": "", "actions": [act]}

        if re.search(r"(?:清空|清除|删除全部|去掉全部|清掉)\s*(?:客户)?标签", text):
            return _tag_action([])
        if re.search(r"(?:删除|删掉|去掉|移除)\s*(?:客户)?\s*标签|标签\s*(?:删除|删掉|去掉|移除)", text):
            m = re.search(r"(?:删除|删掉|去掉|移除)\s*(?:客户)?\s*标签\s*[:：]?\s*(.+)$", text)
            if not m:
                m = re.search(r"标签\s*(?:删除|删掉|去掉|移除)\s*[:：]?\s*(.+)$", text)
            if not m:
                return {"reply": "请用「删除标签 A、B」指定要移除的标签。", "actions": []}
            removed = _split_list(m.group(1))
            kept = [t for t in existing if t not in removed]
            return _tag_action(kept)
        m = re.search(
            r"标签\s*(?:改为|改成|设为|设置为|更新为|调整为|为|是|[:：])\s*(.+)$", text
        )
        if not m:
            m = re.search(
                r"(?:加上|添加|加|打上|打|增加|新增|设置)\s*(?:一个|几个|个)?\s*标签\s*(?:为|是|[:：])?\s*(.+)$",
                text,
            )
        if m:
            val = re.sub(r"^(?:为|是|[:：])\s*", "", m.group(1)).strip()
            tags = _split_list(val)
            if tags:
                return _tag_action(tags)
        return None

    def _try_outcome_local(self, text: str, ctx: dict) -> dict | None:
        ref = self._local_ref(text, ctx)
        now = ctx["now"]
        # 战败 / 流失
        if re.search(
            r"(?:标记|设为|设置为|改为|判定|标为|算作)\s*(?:[^\s，,。；;]{1,12})?\s*(?:为)?\s*(?:战败|流失|输单)"
            r"|(?:战败|流失|输单)了",
            text,
        ):
            m = re.search(r"(?:原因|因为|由于|理由)\s*(?:是|为|[:：])?\s*(.+)", text)
            reason = m.group(1).strip() if m else ""
            return {
                "reply": "",
                "actions": [
                    {"type": "mark_lost", "customer": ref, "reason": reason or "未说明"}
                ],
            }
        if re.search(r"成交金额|成交日期|成交价", text) and not re.search(
            r"(?:标记|设|改).{0,12}(?:成交|已成交)", text
        ):
            return None
        # 成交
        if re.search(
            r"(?:标记|设为|设置为|改为|判定|标为|确认)\s*(?:[^\s，,。；;]{1,12})?\s*(?:为)?\s*(?:已)?(?:成交|赢单|签单)"
            r"|(?:成交|赢单|签单)了(?:[，,。！!\s]|$)",
            text,
        ):
            amount = 0.0
            m = re.search(
                r"(?:金额|成交额|成交金额|价格|收了|卖了)\s*(?:是|为|[:：])?\s*"
                r"([¥￥]?\d+(?:\.\d+)?\s*(?:万|w|W|千|k|K)?)",
                text,
            )
            if not m:
                m = re.search(r"(\d+(?:\.\d+)?\s*(?:万|w|W|千|k|K))", text) or re.search(
                    r"(?:¥|￥)\s*(\d+(?:\.\d+)?\s*(?:元|块)?)", text
                )
            if m:
                amount = _parse_amount(m.group(1))
            deal_date = now.strftime("%Y-%m-%d")
            dm = re.search(r"(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?)", text) or re.search(
                r"(\d{1,2}月\d{1,2}日?)", text
            )
            if dm:
                dt = _parse_due(dm.group(1), now)
                if dt:
                    deal_date = dt.strftime("%Y-%m-%d")
            elif "昨天" in text:
                deal_date = (now - timedelta(days=1)).strftime("%Y-%m-%d")
            nm = re.search(r"备注\s*(?:是|为|[:：])?\s*(.+)$", text)
            note = nm.group(1).strip() if nm else ""
            return {
                "reply": "",
                "actions": [
                    {
                        "type": "mark_won", "customer": ref, "amount": amount,
                        "deal_date": deal_date, "note": note,
                    }
                ],
            }
        return None

    def _try_takeover_local(self, text: str, ctx: dict) -> dict | None:
        ref = self._local_ref(text, ctx)
        if re.search(r"(?:解除|取消|关闭|停止)\s*(?:人工)?接管", text):
            return {"reply": "", "actions": [{"type": "takeover", "customer": ref, "on": False}]}
        if re.search(r"接管.{0,4}(?:吗|么|没有|状态|\?|？)", text):
            return None
        if re.search(r"(?:帮我|请|开启|打开|开始|启用|设置|设为|切换到|人工|开启人工)\s*(?:人工)?接管|^接管", text):
            return {"reply": "", "actions": [{"type": "takeover", "customer": ref, "on": True}]}
        return None

    def _try_task_local(self, text: str, ctx: dict) -> dict | None:
        ref = self._local_ref(text, ctx)
        m = re.search(r"(?:完成|做完|办结|关闭|勾掉)\s*(?:任务)?\s*[#＃]\s*(\d+)", text)
        if m:
            return {"reply": "", "actions": [{"type": "complete_task", "task_id": _int(m.group(1))}]}
        m = re.search(
            r"把任务\s*[「『\"“']?([^「『』」\"“”，,。]+?)[」『\"”']?\s*(?:标记为?|设为)?\s*(?:完成|做完|办结|关闭)",
            text,
        )
        if not m:
            m = re.search(
                r"(?:完成|做完|办结|关闭|勾掉)\s*任务\s*[「『\"“']?([^「『』」\"“”，,。]+)[」『\"”']?",
                text,
            )
        if m:
            keyword = m.group(1).strip()
            if keyword.isdigit():
                return {"reply": "", "actions": [{"type": "complete_task", "task_id": _int(keyword)}]}
            if keyword:
                return {
                    "reply": "",
                    "actions": [{"type": "complete_task", "title": keyword, "customer": ref}],
                }
        m = re.search(
            r"(?:新增|新建|创建|添加|加|安排|设置)\s*(?:一个|一条|个)?\s*(?:跟进)?\s*(?:任务|待办|提醒)\s*[：:，,\s]*(.+)$",
            text,
        )
        if m:
            title = m.group(1).strip()
            due = ""
            dm = re.search(
                r"(今天|今日|明天|明日|后天|大后天|\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|\d+\s*天后|\d{1,2}月\d{1,2}日?)",
                title,
            )
            if dm:
                due = dm.group(1)
                title = (title[: dm.start()] + " " + title[dm.end():]).strip(" ，,。：:;；")
            if not title:
                return {"reply": "请告诉我要新增的任务内容，例如：新增任务：明天给张三回访，明天。", "actions": []}
            act = {"type": "add_task", "customer": ref, "title": title, "kind": "followup"}
            if due:
                act["due_at"] = due
            return {"reply": "", "actions": [act]}
        return None

    def _try_call_local(self, text: str, ctx: dict) -> dict | None:
        ref = self._local_ref(text, ctx)
        if re.search(r"话术|打电话(?:怎么|如何)说|怎么打电话", text):
            m = re.search(r"话术\s*(?:用于|关于|针对)?\s*[：:，,\s]\s*(.+)$", text)
            reason = m.group(1).strip() if m else ""
            if not reason:
                m = re.search(r"(?:针对|关于|原因)\s*[：:]?\s*(.+)$", text)
                if m:
                    reason = m.group(1).strip()
            act1 = {"type": "call_script", "customer": ref}
            if reason:
                act1["reason"] = reason
            return {"reply": "", "actions": [act1]}
        if re.search(r"(?:电话|通话)(?:记录|纪要|沟通|内容|情况)|电话沟通|记录电话", text):
            m = re.search(
                r"(?:记录)?\s*(?:电话|通话)\s*(?:记录|纪要|沟通|内容|情况)?\s*[：:，,\s]\s*(.+)$", text
            )
            if not m:
                m = re.search(r"(?:记录|登记)\s*电话\s*[：:，,\s]\s*(.+)$", text)
            if m and m.group(1).strip():
                body = m.group(1).strip()
                outcome = ""
                om = re.search(r"(?:结果|意向|结论)\s*(?:是|为|[:：])\s*(.+)$", body)
                if om:
                    outcome = om.group(1).strip()
                return {
                    "reply": "",
                    "actions": [
                        {"type": "log_call", "customer": ref, "summary": body, "outcome": outcome}
                    ],
                }
            return {"reply": "请告诉我要记录的通话纪要，例如：记录电话：客户预算 3 万，约下周演示。", "actions": []}
        return None

    def _try_send_local(self, text: str, ctx: dict) -> dict | None:
        ref = self._local_ref(text, ctx)
        m = re.search(
            r"(?:记录|登记)\s*(?:一下)?\s*(?:一条)?\s*(?:已发送|已发|已经发送|人工发送|我发(?:送)?(?:的)?(?:消息)?)\s*[：:，,\s]\s*(.+)$",
            text,
        )
        if m and m.group(1).strip():
            return {
                "reply": "",
                "actions": [{"type": "send_text", "customer": ref, "text": m.group(1).strip()}],
            }
        m = re.search(
            r"(?:添加|加|记录|补)\s*(?:一条|条)?\s*(?:客户|对方|我方|销售|我)?(?:的)?(?:消息|对话)\s*[：:，,\s]\s*(.+)$",
            text,
        )
        if m and m.group(1).strip():
            direction = "outbound" if re.search(r"我方|销售|我发", text) else "inbound"
            return {
                "reply": "",
                "actions": [
                    {
                        "type": "add_message", "customer": ref, "direction": direction,
                        "body": m.group(1).strip(),
                    }
                ],
            }
        return None

    def _try_recapture_local(self, text: str, ctx: dict) -> dict | None:
        if not re.search(r"重新采集|重新抓取|采集会话|再次采集|同步会话|刷新会话", text):
            return None
        act = {"type": "recapture_customer", "customer": self._local_ref(text, ctx)}
        if re.search(r"企微|企业微信|wecom", text, re.I):
            act["channel"] = "wecom"
        elif re.search(r"微信|wechat", text, re.I):
            act["channel"] = "wechat"
        return {"reply": "", "actions": [act]}

    def _parse_local_fields(self, text: str, ctx: dict) -> dict:
        """从一句话里解析「字段改为 值」形式的客户资料改写。"""
        now = ctx["now"]
        fields: dict = {}
        for pattern, canonical in _LOCAL_FIELD_RULES:
            if canonical in fields:
                continue
            m = re.search(
                r"(?:" + pattern + r")\s*(?:改为|改成|设为|设置为|更新为|调整为|变成|标记为|换成|是|为|[:：])"
                r"\s*[:：]?\s*([^，,；;。、\n]+)",
                text,
            )
            if not m:
                continue
            val = m.group(1).strip().strip("「」『』\"'“”")
            if not val or re.match(r"^(?:什么|啥|哪个|哪些|谁|多少|怎么|如何)", val):
                continue
            if re.search(r"(?:吗|么|\?|？)$", val):
                continue
            if canonical in ("temperature", "confidence", "deal_amount"):
                if canonical == "deal_amount":
                    num = _parse_amount(val)
                    fields[canonical] = num if num else val
                elif re.search(r"\d", val):
                    num = _parse_amount(val)
                    fields[canonical] = int(num) if float(num).is_integer() else num
                else:
                    fields[canonical] = val
            elif canonical == "next_followup":
                dt = _parse_due(val, now)
                fields[canonical] = dt.strftime("%Y-%m-%d") if dt else val
            else:
                fields[canonical] = val
        if "display_name" not in fields:
            m = re.search(r"改名(?:为|成|叫|为)?\s*[:：]?\s*[「『\"“']?([^「『』」\"“”，,。；;、\n]+)", text)
            if m and m.group(1).strip():
                fields["display_name"] = m.group(1).strip().strip("「」『』\"'“”")
        return fields

    def _try_field_local(self, text: str, ctx: dict) -> dict | None:
        has_change = bool(re.search(r"改|设|更新|调整|变成|标记|换成", text))
        if not has_change and _is_question(text):
            return None
        ref = self._local_ref(text, ctx)
        fields = self._parse_local_fields(text, ctx)
        if not fields:
            return None
        if not ref:
            return {"reply": "请先打开要修改的客户，或在话里说明客户名称。", "actions": []}
        return {"reply": "", "actions": [{"type": "update_customer", "customer": ref, "fields": fields}]}

    def _try_analyze_local(self, text: str, ctx: dict) -> dict | None:
        if not re.search(r"分析|复盘|诊断|评估|刷新", text):
            return None
        ref = _guess_ref(self.wb.store, text)
        cid = ctx["customer_id"]
        if not ref and not cid:
            return {"reply": "请先打开要分析的客户，或告诉我客户名称，例如：分析张三，他预算 3 万左右。", "actions": []}
        note = ""
        m = re.search(r"(?:补充|另外|还有|新信息|情况是|客户说|他说|她说|反馈)\s*[：:，,]?\s*(.+)$", text)
        if m:
            note = m.group(1).strip()
        if not note:
            rest = re.sub(
                r"^(?:请|帮我|麻烦)?\s*(?:重新)?\s*(?:分析|复盘|诊断|评估|刷新)(?:一下)?\s*(?:客户)?\s*",
                "",
                text,
            ).strip(" ：:，,")
            if ref:
                rest = rest.replace(ref, "").strip(" ：:，,")
            rest = re.sub(r"^(?:这个客户|当前客户|该客户|他|她)\s*", "", rest).strip(" ：:，,")
            if (
                len(rest) >= 3
                and not _is_question(rest)
                and not re.search(r"^(?:的|阶段|情况|进展|历史|记录|对话|标签|备注|消息|建议|结论|分析)", rest)
                and not re.search(r"(?:阶段|情况|进展|记录|标签|备注|消息|建议|结论)$", rest)
            ):
                note = rest
        act = {
            "type": "analyze_customer",
            "customer": ref or cid,
            "reason": "ask",
        }
        if note:
            act["note"] = note
        return {"reply": "", "actions": [act]}

    def _fallback_local(self, text: str, ctx: dict) -> dict:
        cid = ctx["customer_id"]
        session = ctx.get("session") or {}
        if re.search(r"有哪些客户|多少(?:个)?客户|所有客户|客户总览|客户清单|客户列表", text):
            brief = self._customers_brief()
            reply = (
                "当前客户列表（#编号 名称 [渠道/阶段/温度]）：\n" + brief
                if brief
                else "还没有客户，可以说「新增客户 张三，来源 转介绍，标签 新手」。"
            )
            return {"reply": reply, "actions": []}
        if cid and re.search(r"这个客户|当前客户|该客户|客户情况|客户摘要|客户档案|客户进展|分析结果", text):
            name = _text(session.get("display_name")) or f"#{cid}"
            data = dict(session.get("data") or {})
            parts = [
                f"客户：{name}（#{cid}）",
                f"渠道：{_text(session.get('channel')) or ctx.get('channel')}",
                f"阶段：{_text(session.get('stage')) or '未判定'}",
                f"温度：{round(float(session.get('temperature') or 0))}",
            ]
            if _text(session.get("intent")):
                parts.append(f"意向：{_text(session.get('intent'))}")
            if session.get("won"):
                parts.append("状态：已成交")
            elif session.get("lost"):
                parts.append("状态：已战败/流失")
            tags = _split_list(data.get("tags"))
            if tags:
                parts.append("标签：" + "、".join(tags))
            parts.append(
                f"消息数：{len(ctx.get('messages') or [])}，备注数：{len(ctx.get('notes') or [])}"
            )
            summary = _text((ctx.get("analysis") or {}).get("summary"))
            if summary:
                parts.append("分析摘要：" + _clip(summary, 300))
            return {"reply": "\n".join(parts), "actions": []}
        if (
            cid
            and len(text) >= 6
            and not _is_question(text)
            and not re.match(r"^(?:你好|hi|hello|嗨|在吗|谢谢|帮助|你能做什么|怎么用)", text, re.I)
        ):
            return {
                "reply": "",
                "actions": [
                    {"type": "analyze_customer", "customer": cid, "note": text, "reason": "ask"}
                ],
            }
        return {"reply": self._help_reply(ctx), "actions": []}

_QUOTES = "\"'“”‘’「」『』"

_LOCAL_FIELD_RULES = (
    (r"下次跟进(?:时间|日期)?", "next_followup"),
    (r"成交金额|成交价", "deal_amount"),
    (r"成交日期|成交时间", "deal_date"),
    (r"流失原因|战败原因", "lost_reason"),
    (r"话术版本|话术风格", "script_variant"),
    (r"动作类型", "action_type"),
    (r"客户来源|渠道来源|渠道|来源", "customer_source"),
    (r"置信度", "confidence"),
    (r"温度|热度|评分", "temperature"),
    (r"意向", "intent"),
    (r"模式", "mode"),
    (r"阶段", "stage"),
    (r"客户名称|名称|名字|昵称|姓名", "display_name"),
)

_ATTR_KW = (
    r"客户来源|渠道来源|来源|渠道|阶段|温度|热度|评分|置信度|意向|模式|"
    r"动作类型|话术版本|话术风格|下次跟进|成交金额|成交日期|流失原因|战败原因|"
    r"标签|备注|补充说明"
)
_KW_RE = re.compile("(?:" + _ATTR_KW + r")\s*(?:[:：]|为|是|=)?\s*")
_KW_HEAD_RE = re.compile("(?:" + _ATTR_KW + r")")
_ATTR_START_RE = re.compile(
    r"^(?:" + _ATTR_KW + r")(?:$|[：:，,是为=\s])"
)


def _is_question(text: str) -> bool:
    t = _text(text)
    if not t:
        return False
    if re.search(r"[?？]\s*$", t):
        return True
    if re.search(r"(?:吗|么|呢)\s*$", t):
        return True
    return bool(
        re.search(r"是什么|是啥|有哪些|有多少|多少|哪些|哪个|怎么|如何|为什么|能不能|可不可以|是否", t)
    )


def _parse_amount(value) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value or 0)
    text = _text(value).replace("¥", "").replace("￥", "").replace(",", "").replace("，", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(万|w|W|千|k|K)?", text)
    if not m:
        return 0.0
    num = float(m.group(1))
    unit = m.group(2) or ""
    if unit in ("万", "w", "W"):
        num *= 10000
    elif unit in ("千", "k", "K"):
        num *= 1000
    return num


def _parse_due(value, now: datetime) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    text = _text(value).strip()
    if not text:
        return None
    hour, minute = 9, 0
    base = now
    tm = re.search(r"(?:T|\s)(\d{1,2})[:：时](\d{1,2})?", text)
    if tm:
        hour = min(23, max(0, int(tm.group(1))))
        minute = min(59, max(0, int(tm.group(2) or 0)))
    md = re.search(r"(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*日?", text)
    if md:
        try:
            return datetime(int(md.group(1)), int(md.group(2)), int(md.group(3)), hour, minute)
        except ValueError:
            return None
    md = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日?", text)
    if md:
        try:
            return datetime(now.year, int(md.group(1)), int(md.group(2)), hour, minute)
        except ValueError:
            return None
    day = None
    if text in ("今天", "今日"):
        day = base.date()
    elif text in ("明天", "明日"):
        day = base.date() + timedelta(days=1)
    elif text == "后天":
        day = base.date() + timedelta(days=2)
    elif text == "大后天":
        day = base.date() + timedelta(days=3)
    elif text == "昨天":
        day = base.date() - timedelta(days=1)
    else:
        m = re.match(r"^(\d+)\s*天后$", text)
        if m:
            day = base.date() + timedelta(days=int(m.group(1)))
    if day is None:
        return None
    return datetime(day.year, day.month, day.day, hour, minute)


def _script_summary(script) -> str:
    if isinstance(script, str):
        return script
    if not isinstance(script, dict):
        return ""
    parts: list[str] = []
    for key in (
        "opening", "opening_line", "greeting", "summary", "talking_points",
        "points", "key_points", "closing",
    ):
        val = script.get(key)
        if not val:
            continue
        if isinstance(val, (list, tuple)):
            parts.extend(_text(v) for v in val if _text(v))
        elif isinstance(val, dict):
            parts.extend(_text(v) for v in val.values() if isinstance(v, str) and v)
        else:
            parts.append(_text(val))
    if not parts:
        for val in script.values():
            if isinstance(val, str) and val and len(val) <= 400:
                parts.append(val)
    return "；".join(p for p in parts if p)


def _guess_ref(store, text: str) -> str:
    text = _text(text)
    if not text:
        return ""
    best = ""
    for s in store.list_sessions(include_won=True):
        name = _text(s.get("display_name"))
        if not name or name in ("客户", "新客户", "微信", "企微", "企业微信", "客户群", "我"):
            continue
        if name in text and len(name) > len(best):
            best = name
    return best


def _parse_attrs(text: str) -> tuple[dict, list[str] | None, str]:
    fields: dict = {}
    tags: list[str] | None = None
    notes: list[str] = []
    for token in [t.strip() for t in re.split(r"[，,；;\n]+", text or "") if t.strip()]:
        matches = list(_KW_RE.finditer(token))
        if not matches:
            continue
        for i, m in enumerate(matches):
            head = _KW_HEAD_RE.match(m.group(0))
            kw = head.group(0) if head else ""
            end = matches[i + 1].start() if i + 1 < len(matches) else len(token)
            if kw in ("备注", "补充说明"):
                rest = token[m.end():].strip(" ：:，,。")
                if rest:
                    notes.append(rest)
                break
            val = token[m.end():end].strip(" ：:，,。")
            if not val:
                continue
            if kw == "标签":
                tags = _split_list(val)
                continue
            canonical = None
            for pat, name in _LOCAL_FIELD_RULES:
                if re.fullmatch(pat, kw):
                    canonical = name
                    break
            if not canonical:
                continue
            if canonical == "temperature" and re.search(r"\d", val):
                num = _parse_amount(val)
                val = int(num) if float(num).is_integer() else num
            fields[canonical] = val
    return fields, tags, "；".join(notes)
