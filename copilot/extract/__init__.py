"""本机聊天记录一键导入：按平台 / 渠道选择提取器，写入项目数据库。"""

from .base import (
    CHANNEL_LABELS,
    ExtractError,
    ExtractNotReady,
    ExtractResult,
    ExtractUnavailable,
    ExtractUnsupported,
    ExtractedConversation,
    ExtractedMessage,
)
from .manager import ExtractManager

__all__ = [
    "CHANNEL_LABELS",
    "ExtractError",
    "ExtractNotReady",
    "ExtractResult",
    "ExtractUnavailable",
    "ExtractUnsupported",
    "ExtractedConversation",
    "ExtractedMessage",
    "ExtractManager",
]
