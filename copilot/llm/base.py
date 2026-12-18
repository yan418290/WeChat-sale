"""LLM 提供方接口。"""

from __future__ import annotations

from typing import Protocol


class LLMError(RuntimeError):
    """模型调用或 JSON 解析失败。由编排层降级为人工处理。"""


class LLMProvider(Protocol):
    name: str

    def complete_json(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 1200,
        temperature: float = 0.2,
        model: str = "",
    ) -> tuple[dict, int]:
        """返回 (JSON 对象, 消耗 token 数)。失败抛 LLMError。"""

    def complete_text(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 800,
        temperature: float = 0.5,
        model: str = "",
    ) -> tuple[str, int]:
        """返回 (文本, 消耗 token 数)。"""
