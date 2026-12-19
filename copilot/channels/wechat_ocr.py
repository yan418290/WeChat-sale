"""个人微信截图 OCR 备选渠道。

与企微 OCR 渠道（``wecom_auto``）共用同一套采集核心：

1. ``PrintWindow`` 后台抓取微信窗口客户区；
2. RapidOCR 识别三栏布局（导航 / 会话列表 / 聊天区）；
3. 未读红点定位待处理会话，逐个点击并校验会话标题；
4. 气泡颜色判定我方（绿色）/客户（浅底），图片字与小字自动丢弃；
5. 文本相似度去重，避免 OCR 抖动把旧消息当新消息重复上报。

它是 wxauto（UI Automation）的降级备选：个人微信升级后 UIA 接口失效时，
由 ``wechat_auto`` 自适应渠道无感切换到本渠道，用户无需任何操作。

个人微信与企微的差异（真机截图实测，2026-12-19）：

- 我方气泡颜色不同：个微是绿（#9DF29F，hue≈121°），企微新版是浅蓝
  （#C9E7FF，hue≈207°）——气泡判定色相区间按渠道覆写；
- 窗口结构不同：3.x 专属类名，4.x（Weixin.exe）是 Qt 窗口，导航栏约
  70px，存在群聊；
- 未读红点位置不同：个微在头像右上角（行左侧），企微在行右侧竖条；
- 群聊识别受限：个微群名没有「(人数)」后缀，OCR 无法可靠区分群聊和
  单聊，只能靠系统会话名单兜底（已知限制）。

因此子类覆写窗口识别、气泡颜色、未读扫描区、布局默认值与会话过滤；
采集/解析/去重全部复用。
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from typing import Any

from ..chatscan import is_group_conversation, should_skip_conversation
from .wechat_wxauto import _WECHAT_CLASS_NAMES, _WECHAT_TITLES
from .wecom_auto import (
    _HAVE_WIN32,
    WINDOW_CLASS_CANDIDATES,
    WeComAutoChannel,
)

if _HAVE_WIN32:
    import win32gui  # type: ignore
else:  # pragma: no cover - 非 Windows 环境仅在类型检查时出现
    win32gui = None  # type: ignore


class WeChatOcrChannel(WeComAutoChannel):
    """个人微信桌面截图 OCR 渠道（wxauto 的降级备选）。"""

    name = "wechat"
    backend = "wechat-ocr"
    meta_source = "wechat_ocr"
    app_label = "个人微信"
    # 个微我方气泡是绿色（真机 #9DF29F hue≈121°；经典 #95EC69 hue≈100°）
    ocr_me_hue_range: tuple[float, float] = (80.0, 175.0)

    def __init__(
        self,
        state_path: str | Any,
        window_class: str = "WeChatMainWndForPC",
        window_title_hint: str = "微信",
        poll_interval_seconds: int = 3,
        first_poll_emit: bool = False,
        verify_mode: str = "strict",
        nav_width_px: int = 64,
        list_width_ratio: float = 0.26,
        chat_top_margin_px: int = 64,
        chat_bottom_margin_px: int = 150,
        unread_strip_px: int = 28,
        ocr_min_confidence: float = 0.5,
        check_every_polls: int = 20,
        layout_alert_polls: int = 3,
    ):
        super().__init__(
            state_path=state_path,
            window_class=window_class,
            window_title_hint=window_title_hint,
            poll_interval_seconds=poll_interval_seconds,
            first_poll_emit=first_poll_emit,
            verify_mode=verify_mode,
            nav_width_px=nav_width_px,
            nav_width_ratio=0.078,
            list_width_ratio=list_width_ratio,
            chat_top_margin_px=chat_top_margin_px,
            chat_bottom_margin_px=chat_bottom_margin_px,
            unread_strip_px=unread_strip_px,
            ocr_min_confidence=ocr_min_confidence,
            check_every_polls=check_every_polls,
            layout_alert_polls=layout_alert_polls,
        )

    # ---------- 状态 ----------
    def status_text(self) -> str:
        if self._layout_alert:
            return self._layout_alert
        if not _HAVE_WIN32:
            return "微信 OCR 备选不可用：缺少 pywin32（pip install pywin32）"
        if self._find_window() is None:
            return "微信 OCR 备选：已配置，但未找到微信窗口"
        return "微信 OCR 备选正常（截图识别，无需 UIAutomation）"

    def selftest(self) -> tuple[bool, str]:
        ok, detail = super().selftest()
        if ok:
            return True, "微信 OCR 备选自检通过（截图识别）"
        return ok, detail

    # ---------- 窗口与过滤 ----------
    def _find_window(self) -> Any:
        """识别微信主窗口：3.x 专属类名，4.x/5.x（Weixin.exe）按 Qt 标题。

        严格排除企业微信窗口（标题「企业微信」包含「微信」二字）。
        """
        if not _HAVE_WIN32:
            return None
        own_pid = os.getpid()
        found: list[Any] = []

        def _enum(hwnd: Any, _extra: Any) -> bool:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            try:
                class_name = win32gui.GetClassName(hwnd) or ""
                title = win32gui.GetWindowText(hwnd) or ""
            except Exception:  # noqa: BLE001
                return True
            if "企业微信" in title or class_name in WINDOW_CLASS_CANDIDATES:
                return True
            is_wechat = class_name in _WECHAT_CLASS_NAMES or (
                title in _WECHAT_TITLES and class_name.startswith("Qt")
            )
            if not is_wechat:
                return True
            pid = wintypes.DWORD()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == own_pid:
                return True
            try:
                left, top, right, bottom = win32gui.GetClientRect(hwnd)
            except Exception:  # noqa: BLE001
                return True
            if right - left >= 400 and bottom - top >= 300:
                found.append(hwnd)
            return True

        win32gui.EnumWindows(_enum, None)
        return found[0] if found else None

    def _unread_x_bounds(self, width: int) -> tuple[int, int]:
        """个微未读红点在头像右上角（行左侧，约 x 36-80px），非右侧竖条。

        红点精确位置待真机有未读样本时再校准；头像照片可能含红色像素，
        误报代价仅是多点开一次已读会话（无新消息则不上报），可接受。
        """
        return min(36, width // 8), min(80, width // 3)

    def _skip_conversation(self, name: str) -> bool:
        """系统会话名单 + 群聊启发式判定。

        已知限制：个微群名没有「(人数)」后缀（企微才有），OCR 大概率
        识别不到人数标记，群聊只能靠名单命中「群/群聊」字样兜底；把
        群聊当客户采集的残余风险由 should_skip_conversation 名单与
        配置的会话黑名单缓解。
        """
        return should_skip_conversation(name) or is_group_conversation(name)
