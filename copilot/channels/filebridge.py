"""JSONL 文件桥接渠道（只读）。

与 wecom-auto-reply / WeChat-AI-AutoReply 的对接方式：
外部采集进程把新消息追加到 ``<bridge>/<channel>/inbound.jsonl``，
本适配器按偏移量增量读取。本程序不代发任何消息，因此不再写出站文件。

行格式（inbound）::

    {"customer_key": "wxid_xxx", "customer_name": "张三", "text": "多少钱",
     "msg_type": "text", "meta": {}, "occurred_at": "2026-12-03T10:00:00"}
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from ..models import IncomingMessage


class FileBridgeChannel:
    def __init__(self, name: str, root: str | Path):
        self.name = name
        self.dir = Path(root) / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.inbound_path = self.dir / "inbound.jsonl"
        self.offset_path = self.dir / ".inbound_offset"

    def healthy(self) -> bool:
        return True

    def poll(self) -> list[IncomingMessage]:
        if not self.inbound_path.exists():
            return []
        offset = 0
        if self.offset_path.exists():
            try:
                offset = int(self.offset_path.read_text(encoding="utf-8").strip() or 0)
            except ValueError:
                offset = 0
        size = self.inbound_path.stat().st_size
        if offset > size:
            # 文件被截断/重建（日志轮转、清空重启），游标归零重新读取
            offset = 0
        messages: list[IncomingMessage] = []
        with self.inbound_path.open("rb") as fh:
            fh.seek(offset)
            consumed = offset
            for raw in fh:
                if not raw.endswith(b"\n"):
                    # 文件末尾未写完的半行：不消费，留到下次再读，避免丢消息
                    break
                consumed += len(raw)
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(item, dict):
                    continue
                occurred = item.get("occurred_at")
                messages.append(
                    IncomingMessage(
                        channel=self.name,
                        customer_key=str(item.get("customer_key") or ""),
                        text=str(item.get("text") or ""),
                        customer_name=str(item.get("customer_name") or ""),
                        msg_type=str(item.get("msg_type") or "text"),
                        meta=item.get("meta") or {},
                        occurred_at=_parse_dt(occurred),
                        external_id=str(item.get("external_id") or ""),
                    )
                )
        self.offset_path.write_text(str(consumed), encoding="utf-8")
        return messages


def _parse_dt(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None
