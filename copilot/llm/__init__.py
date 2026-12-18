"""LLM Provider 工厂。"""

from __future__ import annotations

import logging

from ..config import ModelConfig
from .base import LLMError, LLMProvider
from .fake import FakeProvider
from .openai_compat import OpenAICompatProvider

__all__ = [
    "LLMError",
    "LLMProvider",
    "FakeProvider",
    "OpenAICompatProvider",
    "create_provider",
]


_log = logging.getLogger("copilot.llm")


def create_provider(models: ModelConfig, force_fake: bool = False) -> LLMProvider:
    """按配置创建 Provider。

    缺少 base_url/api_key、显式 use_fake 或 force_fake 时回退到确定性 Fake，
    保证无网络环境也能完整跑通链路与测试。回退原因会记录在 Provider 上并写日志，
    工作台状态页据此提示「当前为演示/未接通真实模型」，避免静默降级。
    """
    reason = ""
    if force_fake:
        reason = "强制使用 Fake（force_fake）"
    elif models.use_fake:
        reason = "配置 models.use_fake=true（演示模式）"
    elif not models.base_url:
        reason = "缺少 models.base_url"
    elif not models.api_key:
        reason = "缺少 models.api_key"
    if reason:
        provider = FakeProvider()
        provider.fallback_reason = reason
        _log.warning("LLM 回退到 FakeProvider：%s", reason)
        return provider
    return OpenAICompatProvider(
        base_url=models.base_url,
        api_key=models.api_key,
        judge_model=models.judge_model or "gpt-4o-mini",
        writer_model=models.writer_model or models.judge_model or "gpt-4o-mini",
        timeout=models.timeout,
    )
