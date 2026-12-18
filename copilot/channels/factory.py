"""按配置构建渠道适配器。

真实接入与文件桥共用同一套 ChannelAdapter 接口，编排层无需感知差异：

- wecom.backend = "auto"       → 企业微信桌面自动化（截图 OCR + 剪贴板，原方案）
- wecom.backend = "filebridge" → JSONL 文件桥（调试/外部采集进程）
- wechat.backend = "wxauto"    → 个人微信桌面自动化（真实个微）
- wechat.backend = "filebridge"→ JSONL 文件桥
"""

from __future__ import annotations

from ..config import Config
from .base import ChannelAdapter
from .filebridge import FileBridgeChannel
from .wechat_wxauto import WeChatWxAutoChannel
from .wecom_auto import WeComAutoChannel


def build_channels(config: Config) -> list[ChannelAdapter]:
    config.ensure_dirs()
    adapters: list[ChannelAdapter] = []

    if (config.wecom.backend or "filebridge").lower() == "auto":
        adapters.append(
            WeComAutoChannel(
                state_path=config.channels_dir / config.wecom.state_file,
                window_class=config.wecom.window_class,
                window_title_hint=config.wecom.window_title_hint,
                verify_mode=config.wecom.verify_mode,
                nav_width_px=config.wecom.nav_width_px,
                nav_width_ratio=config.wecom.nav_width_ratio,
                list_width_ratio=config.wecom.list_width_ratio,
                chat_top_margin_px=config.wecom.chat_top_margin_px,
                chat_bottom_margin_px=config.wecom.chat_bottom_margin_px,
                unread_strip_px=config.wecom.unread_strip_px,
                ocr_min_confidence=config.wecom.ocr_min_confidence,
            )
        )
    else:
        adapters.append(FileBridgeChannel("wecom", config.bridge_dir))

    if (config.wechat.backend or "filebridge").lower() == "wxauto":
        adapters.append(
            WeChatWxAutoChannel(
                watch_sessions=config.wechat.watch_sessions,
                state_path=config.channels_dir / config.wechat.state_file,
            )
        )
    else:
        adapters.append(FileBridgeChannel("wechat", config.bridge_dir))

    return adapters
