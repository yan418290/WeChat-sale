"""按配置构建渠道适配器。

真实接入与文件桥共用同一套 ChannelAdapter 接口，编排层无需感知差异：

- wecom.backend = "auto"       → 企业微信桌面自动化（截图 OCR + 剪贴板，原方案）
- wecom.backend = "filebridge" → JSONL 文件桥（调试/外部采集进程）
- wechat.backend = "wxauto"    → 个人微信桌面自动化（UIAutomation）
- wechat.backend = "ocr"       → 个人微信截图 OCR 备选（与企微同一套采集核心）
- wechat.backend = "auto"      → wxauto 优先，失效时无感降级到截图 OCR（默认）
- wechat.backend = "filebridge"→ JSONL 文件桥
"""

from __future__ import annotations

from ..config import Config
from .base import ChannelAdapter
from .filebridge import FileBridgeChannel
from .wechat_auto import WeChatAutoChannel
from .wechat_ocr import WeChatOcrChannel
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

    wechat_backend = (config.wechat.backend or "filebridge").lower()
    if wechat_backend == "wxauto":
        adapters.append(
            WeChatWxAutoChannel(
                watch_sessions=config.wechat.watch_sessions,
                state_path=config.channels_dir / config.wechat.state_file,
            )
        )
    elif wechat_backend == "ocr":
        adapters.append(
            WeChatOcrChannel(
                state_path=config.channels_dir / config.wechat.ocr_state_file,
                nav_width_px=config.wechat.ocr_nav_width_px,
                list_width_ratio=config.wechat.ocr_list_width_ratio,
                chat_top_margin_px=config.wechat.ocr_chat_top_margin_px,
                chat_bottom_margin_px=config.wechat.ocr_chat_bottom_margin_px,
            )
        )
    elif wechat_backend == "auto":
        adapters.append(
            WeChatAutoChannel(
                primary=WeChatWxAutoChannel(
                    watch_sessions=config.wechat.watch_sessions,
                    state_path=config.channels_dir / config.wechat.state_file,
                ),
                fallback=WeChatOcrChannel(
                    state_path=config.channels_dir / config.wechat.ocr_state_file,
                    nav_width_px=config.wechat.ocr_nav_width_px,
                    list_width_ratio=config.wechat.ocr_list_width_ratio,
                    chat_top_margin_px=config.wechat.ocr_chat_top_margin_px,
                    chat_bottom_margin_px=config.wechat.ocr_chat_bottom_margin_px,
                ),
                probe_seconds=config.wechat.ocr_probe_seconds,
            )
        )
    else:
        adapters.append(FileBridgeChannel("wechat", config.bridge_dir))

    return adapters
