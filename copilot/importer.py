"""存量客户导入：历史聊天记录 / 截图 OCR → LLM 摘要 → narad + 编排会话。

流程：
1. 解析聊天记录为「说话人 / 时间 / 内容」；
2. 调 LLM（IMPORT_SYSTEM）提炼画像、时间线、异议、阶段、意图、温度；
3. 写入 narad（联系人、标签、交互、任务）；
4. 可选初始化编排库会话与历史消息，便于后续心跳与决策直接接上。

OCR 为可选依赖：pip install rapidocr_onnxruntime，未安装时提示直接粘贴文字。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import Config
from .llm import LLMError, create_provider
from .llm.prompts import IMPORT_SYSTEM
from .models import INTENTS, STAGES
from .narad_adapter import NaradAdapter
from .store import Store

__all__ = ["Importer", "ImporterError", "parse_transcript"]

LINE_RE = re.compile(
    r"^\s*(?:\[?(\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:\s+\d{1,2}:\d{2})?)\]?\s*)?"
    r"([^：:]{1,16})[：:]\s*(.*)$"
)

SELLER_WORDS = ("销售", "客服", "卖家", "业务", "顾问")
# 单字「我」只做整词匹配，避免「我司采购」「我方负责人」之类客户自称被误判成卖家
SELLER_SELF_NAMES = ("我", "我方", "自己", "本人")


class ImporterError(RuntimeError):
    pass


def parse_transcript(text: str) -> list[dict[str, str]]:
    """把聊天记录文本解析为 [{date, speaker, text}]。"""
    items: list[dict[str, str]] = []
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        match = LINE_RE.match(line)
        if match:
            items.append(
                {
                    "date": (match.group(1) or "").strip(),
                    "speaker": (match.group(2) or "").strip(),
                    "text": (match.group(3) or "").strip(),
                }
            )
        elif items:
            items[-1]["text"] = (items[-1]["text"] + "\n" + line.strip()).strip()
        else:
            items.append({"date": "", "speaker": "", "text": line.strip()})
    return items


class Importer:
    def __init__(
        self,
        config: Config,
        store: Store | None = None,
        narad: NaradAdapter | None = None,
        provider: Any = None,
    ):
        self.config = config
        self.store = store
        self.narad = narad or NaradAdapter(config.narad_path)
        self.provider = provider or create_provider(config.models)

    def _default_channel(self) -> str:
        """未显式指定渠道时，跟随设置里的默认渠道（与自动采集保持一致）。"""
        channel = str(getattr(self.config.assist, "channel", "") or "").strip()
        if channel in ("wecom", "wechat"):
            return channel
        return "wecom"

    # ---------------- 入口 ----------------
    def import_text(
        self,
        name: str,
        transcript: str,
        *,
        channel: str = "",
        customer_key: str = "",
        source: str = "历史导入",
        customer_source: str = "",
        init_session: bool = True,
        confirm: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """默认只生成预览并进入待确认队列；confirm=True 才直接落库。"""
        if not confirm:
            return self.preview_text(
                name,
                transcript,
                channel=channel,
                customer_key=customer_key,
                source=source,
                customer_source=customer_source,
                init_session=init_session,
                now=now,
            )
        name = (name or "").strip()
        if not name:
            raise ImporterError("缺少客户名称")
        items = parse_transcript(transcript)
        if not items:
            raise ImporterError("聊天记录为空")

        summary, tokens = self._summarize(name, items)
        norm = _normalize(summary)
        return self._commit(
            name,
            norm,
            items,
            channel,
            customer_key,
            source,
            customer_source,
            init_session,
            tokens,
            now,
        )

    def preview_text(
        self,
        name: str,
        transcript: str,
        *,
        channel: str = "",
        customer_key: str = "",
        source: str = "历史导入",
        customer_source: str = "",
        init_session: bool = True,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """生成摘要但不写 narad，写入待确认队列供人工核对。"""
        name = (name or "").strip()
        if not name:
            raise ImporterError("缺少客户名称")
        items = parse_transcript(transcript)
        if not items:
            raise ImporterError("聊天记录为空")

        summary, tokens = self._summarize(name, items)
        norm = _normalize(summary)
        now = now or datetime.now()
        import_id: int | None = None
        if self.store is not None:
            import_id = self.store.add_import(
                name,
                channel,
                customer_key,
                source,
                transcript,
                {
                    "normalized": norm,
                    "init_session": init_session,
                    "customer_source": customer_source,
                },
                len(items),
                now=now,
                customer_source=customer_source,
            )
            if tokens:
                self.store.add_usage(None, tokens, now=now)
        return {
            "import_id": import_id,
            "pending": True,
            "name": name,
            "summary": norm,
            "messages": len(items),
            "session_initialized": False,
            "source": source,
            "customer_source": customer_source,
        }

    def commit(self, import_id: int, now: datetime | None = None) -> dict[str, Any]:
        """人工确认后，把待确认导入真正写入 narad 与编排会话。"""
        if self.store is None:
            raise ImporterError("缺少状态库，无法确认导入")
        record = self.store.get_import(import_id)
        if not record:
            raise ImporterError(f"导入任务不存在：{import_id}")
        if record.get("status") != "pending":
            raise ImporterError("该导入已处理，请刷新列表")
        items = parse_transcript(record["transcript"])
        if not items:
            raise ImporterError("聊天记录为空")

        payload = record.get("summary") or {}
        norm = payload.get("normalized")
        if not isinstance(norm, dict) or "stage" not in norm:
            norm = _normalize(payload)
        result = self._commit(
            record["name"],
            norm,
            items,
            record["channel"],
            record["customer_key"],
            record["source"],
            str(record.get("customer_source") or payload.get("customer_source") or ""),
            bool(payload.get("init_session", True)),
            0,
            now,
        )
        self.store.resolve_import(import_id, "approved", now=now)
        result["import_id"] = import_id
        return result

    def reject(self, import_id: int, now: datetime | None = None) -> bool:
        if self.store is None:
            return False
        return self.store.resolve_import(import_id, "rejected", now=now)

    def import_file(
        self, name: str, path: str | Path, confirm: bool = False, **kwargs: Any
    ) -> dict[str, Any]:
        path = Path(path)
        if not path.exists():
            raise ImporterError(f"文件不存在：{path}")
        if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            text = self.image_to_text(path)
        else:
            text = _read_text(path)
        return self.import_text(name, text, confirm=confirm, **kwargs)

    # ---------------- 落库 ----------------
    def _commit(
        self,
        name: str,
        norm: dict[str, Any],
        items: list[dict[str, str]],
        channel: str,
        customer_key: str,
        source: str,
        customer_source: str,
        init_session: bool,
        tokens: int,
        now: datetime | None,
    ) -> dict[str, Any]:
        now = now or datetime.now()
        contact = self._upsert_contact(name, channel)
        contact_id = int(contact["id"])
        self._write_narad(contact_id, norm, items, channel, now, customer_source)
        if self.store is not None and tokens:
            self.store.add_usage(contact_id, tokens, now=now)

        session_ready = False
        cold_start_task = 0
        if init_session and self.store is not None:
            is_new = self.store.get_session(contact_id) is None
            self._init_session(
                contact_id,
                name,
                norm,
                items,
                channel,
                customer_key,
                now,
                customer_source,
            )
            session_ready = True
            if is_new:
                # AH 冷启动：新客户会话建立后自动生成首次触达待办（同日去重）
                cold_start_task = self.store.add_task(
                    contact_id,
                    "cold_start",
                    f"首次触达：用开场白联系 {name}，确认需求再谈报价",
                    (now + timedelta(days=1)),
                    now=now,
                ) or 0

        return {
            "contact_id": contact_id,
            "name": name,
            "summary": norm,
            "messages": len(items),
            "session_initialized": session_ready,
            "cold_start_task": cold_start_task,
            "source": source,
            "customer_source": customer_source,
            "pending": False,
        }

    # ---------------- OCR ----------------
    def image_to_text(self, path: str | Path) -> str:
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore
        except ImportError as exc:
            raise ImporterError(
                "未安装 OCR 依赖。请执行 pip install rapidocr_onnxruntime，"
                "或把聊天文字复制成文本后使用 import-transcript。"
            ) from exc

        engine = RapidOCR()
        result, _ = engine(str(path))
        lines = [str(item[1]) for item in (result or []) if len(item) > 1]
        text = "\n".join(lines).strip()
        if not text:
            raise ImporterError("截图未识别出文字，请换更清晰的图片或手工录入")
        return text

    # ---------------- LLM ----------------
    def _summarize(self, name: str, items: list[dict[str, str]]) -> tuple[dict, int]:
        body = "\n".join(
            "{}{}：{}".format(
                (item["date"] + " ") if item["date"] else "",
                item["speaker"] or "未知",
                item["text"],
            )
            for item in items
        )
        user = f"客户名称：{name}\n聊天记录：\n{body}"
        last_error: Exception | None = None
        for _ in range(2):
            try:
                return self.provider.complete_json(
                    IMPORT_SYSTEM,
                    user,
                    max_tokens=self.config.models.judge_max_tokens,
                    temperature=0.2,
                    model=self.config.models.judge_model,
                )
            except LLMError as exc:
                last_error = exc
        raise ImporterError(f"聊天记录摘要失败：{last_error}")

    # ---------------- 落库 ----------------
    def _upsert_contact(self, name: str, channel: str) -> dict[str, Any]:
        # 身份按渠道隔离：只复用同渠道的同名客户；未填渠道时与 _init_session 一致取默认渠道
        bucket = channel or self._default_channel()
        matches = self.narad.find_contacts_by_name(name, source=bucket)
        if len(matches) == 1:
            return matches[0]
        contact_id = self.narad.create_contact(name, source=bucket, tags=["imported"])
        contact = self.narad.get_contact(contact_id)
        assert contact is not None
        return contact

    def _write_narad(
        self,
        contact_id: int,
        norm: dict[str, Any],
        items: list[dict[str, str]],
        channel: str,
        now: datetime,
        customer_source: str = "",
    ) -> None:
        tags = ["imported", f"stage:{norm['stage']}", f"temp:{int(norm['temperature'])}"]
        tags.append(f"intent:{norm['intent']}")
        if channel:
            tags.append(f"channel:{channel}")
        if customer_source:
            tags.append(f"source:{customer_source}")
        tags.extend(f"objection:{o}" for o in norm["objections"])
        self.narad.add_tags(contact_id, tags)

        summary_text = norm.get("summary") or "存量聊天记录导入"
        self.narad.add_interaction(
            contact_id,
            f"[存量导入] {summary_text}",
            channel=channel or "import",
            kind="note",
            tags="imported",
        )
        profile = norm.get("profile") or {}
        profile_line = "；".join(
            f"{label}：{value}"
            for label, value in (
                ("联系人", profile.get("company_or_person")),
                ("角色", profile.get("role")),
                ("需求", profile.get("needs")),
                ("预算", profile.get("budget")),
                ("时间", profile.get("timeline")),
                ("决策角色", profile.get("decision_role")),
            )
            if value and value != "未识别"
        )
        if profile_line:
            self.narad.add_interaction(contact_id, f"[客户画像] {profile_line}", kind="note")

        for event in norm.get("timeline") or []:
            text = str(event.get("event") or "").strip()
            if not text:
                continue
            self.narad.add_interaction(
                contact_id,
                f"[历史] {event.get('date') or '时间未知'} {text}",
                kind="note",
            )
        for quote in norm.get("key_quotes") or []:
            if str(quote).strip():
                self.narad.add_interaction(
                    contact_id, f"[客户原话] {quote}", kind="note"
                )

        self.narad.add_task(
            contact_id,
            "存量客户回访：确认需求是否仍然有效",
            now + timedelta(days=1),
            now=now,
        )

    def _init_session(
        self,
        contact_id: int,
        name: str,
        norm: dict[str, Any],
        items: list[dict[str, str]],
        channel: str,
        customer_key: str,
        now: datetime,
        customer_source: str = "",
    ) -> None:
        assert self.store is not None
        channel = channel or self._default_channel()
        key = customer_key or f"import:{contact_id}"
        self.store.ensure_session(contact_id, channel, key, display_name=name, now=now)
        data = {
            "last_channel": channel,
            "imported": True,
            "import_source": norm.get("source"),
            "import_summary": norm.get("summary"),
            "customer_source": customer_source,
            "m6": {"highest_currency": "none"},
        }
        self.store.update_session(
            contact_id,
            stage=norm["stage"],
            temperature=norm["temperature"],
            mode=norm["mode"],
            intent=norm["intent"],
            confidence="中",
            customer_source=customer_source,
            data=data,
            now=now,
        )
        for item in items[-60:]:
            direction = "outbound" if _is_seller(item["speaker"]) else "inbound"
            self.store.add_message(
                contact_id,
                channel,
                direction,
                item["text"],
                meta={"imported": True, "speaker": item["speaker"]},
                occurred_at=_parse_dt(item["date"]),
                processed=True,
                now=now,
            )
        if channel and customer_key:
            self.store.upsert_mapping(
                channel, customer_key, contact_id, display_name=name, confirmed=True, now=now
            )


# ---------------- 工具 ----------------
def _normalize(summary: dict[str, Any]) -> dict[str, Any]:
    stage = str(summary.get("stage") or "需求确认")
    if stage not in STAGES:
        stage = "需求确认"
    intent = str(summary.get("intent") or "探路")
    if intent not in INTENTS:
        intent = "探路"
    try:
        temp = float(summary.get("temperature", 30))
    except (TypeError, ValueError):
        temp = 30.0
    temp = max(0.0, min(100.0, temp))

    objections = [str(o) for o in (summary.get("objections") or []) if str(o).strip()]
    return {
        "profile": summary.get("profile") or {},
        "timeline": summary.get("timeline") or [],
        "objections": objections,
        "key_quotes": summary.get("key_quotes") or [],
        "stage": stage,
        "intent": intent,
        "temperature": temp,
        "mode": _mode_for(temp),
        "summary": str(summary.get("summary") or ""),
    }


def _mode_for(temp: float) -> str:
    if temp >= 75:
        return "closing"
    if temp >= 50:
        return "sales"
    if temp <= 0:
        return "dead"
    return "nurture"


def _is_seller(speaker: str) -> bool:
    text = (speaker or "").strip()
    if not text:
        return False
    if text in SELLER_SELF_NAMES:
        return True
    return any(word in text for word in SELLER_WORDS)


def _parse_dt(value: str) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("/", "-"))
    except ValueError:
        return None


def _read_text(path: Path) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")
