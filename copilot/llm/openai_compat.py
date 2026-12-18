"""OpenAI 兼容 Chat Completions 客户端（仅依赖标准库）。

适用于 DeepSeek / Qwen / Moonshot / OpenAI 等兼容接口。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from .base import LLMError


class OpenAICompatProvider:
    name = "openai-compat"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        judge_model: str,
        writer_model: str = "",
        timeout: int = 45,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.judge_model = judge_model
        self.writer_model = writer_model or judge_model
        self.timeout = timeout

    def _chat(self, system: str, user: str, model: str, max_tokens: int, temperature: float) -> tuple[str, int]:
        if not self.base_url or not self.api_key:
            raise LLMError("LLM 未配置 base_url/api_key")
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001
                body = ""
            raise LLMError(f"模型请求失败 HTTP {exc.code}: {body or exc}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise LLMError(f"模型请求失败: {exc}") from exc
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"模型响应结构异常: {data}") from exc
        if str(choice.get("finish_reason") or "") == "length":
            raise LLMError("模型输出被 max_tokens 截断，请调大 max_tokens 或缩短提示词")
        tokens = int(data.get("usage", {}).get("total_tokens", 0) or 0)
        return content, tokens

    def complete_json(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 1200,
        temperature: float = 0.2,
        model: str = "",
    ) -> tuple[dict, int]:
        content, tokens = self._chat(
            system, user, model or self.judge_model, max_tokens, temperature
        )
        try:
            return _parse_json(content), tokens
        except json.JSONDecodeError as exc:
            raise LLMError(f"模型未返回合法 JSON: {content[:200]}") from exc

    def complete_text(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 800,
        temperature: float = 0.5,
        model: str = "",
    ) -> tuple[str, int]:
        return self._chat(system, user, model or self.writer_model, max_tokens, temperature)


def _parse_json(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise
