"""内存渠道，用于沙盒演示与测试。"""

from __future__ import annotations

from datetime import datetime

from ..models import IncomingMessage


class MockChannel:
    def __init__(self, name: str = "wecom"):
        self.name = name
        self.inbox: list[IncomingMessage] = []
        self.online = True

    def push(
        self,
        text: str,
        customer_key: str,
        customer_name: str = "",
        msg_type: str = "text",
        meta: dict | None = None,
        occurred_at: datetime | None = None,
    ) -> IncomingMessage:
        msg = IncomingMessage(
            channel=self.name,
            customer_key=customer_key,
            text=text,
            customer_name=customer_name,
            msg_type=msg_type,
            meta=meta or {},
            occurred_at=occurred_at,
        )
        self.inbox.append(msg)
        return msg

    def poll(self) -> list[IncomingMessage]:
        items, self.inbox = self.inbox, []
        return items

    def healthy(self) -> bool:
        return self.online
