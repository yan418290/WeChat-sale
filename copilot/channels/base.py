"""渠道适配层：只负责「收消息」，不代发任何消息。"""

from __future__ import annotations

from typing import Protocol

from ..models import IncomingMessage


class ChannelAdapter(Protocol):
    """渠道最小接口。

    采集端可以是同一个适配器（mock/filebridge），也可以由外部采集进程
    把 wecom-auto-reply 的收件箱桥接成 filebridge。
    发送由人工在客户端完成，本层不提供写通道。
    """

    name: str

    def poll(self) -> list[IncomingMessage]:
        """拉取自上次 poll 以来的新消息。"""

    def healthy(self) -> bool:
        """渠道是否可用；不可用时编排层跳过该渠道。"""
