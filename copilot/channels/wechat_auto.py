"""个人微信渠道总入口：wxauto 主方案 + 截图 OCR 无感降级。

个人微信升级（例如 4.x → 5.x）后，wxauto 依赖的 UI Automation 接口可能
整体失效。``wechat.backend = "auto"`` 时本渠道把两种方案串在一起：

- 正常时走 wxauto；
- wxauto 连续失败（attach 异常 / GetSession 反复抛错 / 长时间读不到会话）
  且微信窗口仍然存在时，自动切到截图 OCR 备选渠道继续采集，全程无感，
  不需要用户改配置、重启或做任何选择；
- 切到 OCR 后默认保持 OCR（``wechat.ocr_probe_seconds = 0``）；配置为
  正数时每隔该秒数做一次 wxauto 健康探活（探活会短暂抢焦点），通过才切回，
  避免在坏掉的边缘来回抖动。

对编排层来说本类与单一渠道没有区别：只暴露 status_text / healthy /
selftest / poll / capture_current。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from ..models import IncomingMessage
from .wechat_ocr import WeChatOcrChannel
from .wechat_wxauto import WeChatWxAutoChannel

logger = logging.getLogger(__name__)

# capture_current 报错里属于「wxauto 本身坏了」的关键字；窗口不在前台等
# 用户侧原因不触发降级
_BROKEN_MARKERS = ("未安装 wxauto", "无法连接微信客户端")


class WeChatAutoChannel:
    """wechat.backend = "auto" 时的自适应渠道（wxauto → OCR 无感降级）。"""

    name = "wechat"
    backend = "wechat-auto"

    def __init__(
        self,
        primary: WeChatWxAutoChannel,
        fallback: WeChatOcrChannel,
        probe_seconds: int = 0,
        degrade_threshold: int = 3,
    ):
        self._primary = primary
        self._fallback = fallback
        self._mode = "wxauto"
        self._probe_seconds = max(int(probe_seconds or 0), 0)
        self._degrade_threshold = max(int(degrade_threshold or 3), 1)
        self._failures = 0
        self._last_probe = 0.0
        self._last_reason = ""

    # ================= 对外接口 =================
    @property
    def status_text(self) -> str:
        if self._mode == "ocr":
            base = self._fallback.status_text()
            if self._last_reason:
                return f"【已无感降级到截图 OCR】{self._last_reason}；{base}"
            return base
        return self._primary.status_text  # wxauto 渠道为 property

    def healthy(self) -> bool:
        if self._mode == "ocr":
            return self._fallback.healthy()
        return self._primary.healthy() or self._fallback.healthy()

    def selftest(self) -> tuple[bool, str]:
        if self._mode == "ocr":
            return self._fallback.selftest()
        return self._primary.selftest()

    def poll(self) -> list[IncomingMessage]:
        if self._mode == "ocr":
            messages = self._fallback.poll()
            self._maybe_switch_back()
            return messages
        try:
            messages = self._primary.poll()
        except Exception as exc:  # noqa: BLE001 - attach/采集异常是降级信号之一
            self._failures += 1
            logger.warning(
                "wxauto 采集失败（第 %d 次）：%s", self._failures, exc
            )
            if self._failures >= self._degrade_threshold and self._fallback.healthy():
                self._switch_to_ocr(f"wxauto 连续 {self._failures} 次异常：{exc}")
                return self._fallback.poll()
            return []
        if self._primary.degraded and self._fallback.healthy():
            self._failures += 1
            if self._failures >= self._degrade_threshold:
                self._switch_to_ocr(
                    self._primary.last_error or "wxauto 连续多次读取失败"
                )
                return self._fallback.poll()
            return []
        self._failures = 0
        return messages

    def capture_current(self) -> dict[str, Any]:
        if self._mode == "wxauto":
            result = self._primary.capture_current()
            error = str(result.get("error") or "")
            if result.get("ok"):
                return result
            if self._fallback.healthy() and any(
                marker in error for marker in _BROKEN_MARKERS
            ):
                self._switch_to_ocr(error)
            else:
                return result
        return self._fallback.capture_current()

    # ================= 降级与恢复 =================
    def _switch_to_ocr(self, reason: str) -> None:
        if self._mode == "ocr":
            return
        self._mode = "ocr"
        self._last_reason = reason
        logger.warning("个人微信 wxauto 方案失效，已无感降级到截图 OCR 采集：%s", reason)

    def _maybe_switch_back(self) -> None:
        """OCR 模式下按 ``ocr_probe_seconds`` 探活 wxauto；通过才切回。

        probe_seconds=0（默认）表示不自动切回：保持 OCR 直到重启程序或
        把 backend 改回 wxauto，避免探活抢焦点打扰使用。
        """
        if self._mode != "ocr" or self._probe_seconds <= 0:
            return
        now = time.time()
        if now - self._last_probe < self._probe_seconds:
            return
        self._last_probe = now
        try:
            ok, detail = self._primary.selftest()
        except Exception as exc:  # noqa: BLE001
            logger.info("wxauto 健康探活失败：%s", exc)
            return
        if ok:
            logger.info("wxauto 健康检查通过，切回 wxauto 采集：%s", detail)
            self._mode = "wxauto"
            self._failures = 0
            self._last_reason = ""
