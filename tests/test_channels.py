"""渠道接入测试：企业微信桌面自动化（纯逻辑）、个人微信（wxauto）、工厂与配置往返。

企业微信部分只测截图 OCR 的纯函数（不依赖真实窗口与 OCR 引擎），
个人微信使用假 wxauto 模块，全程不产生网络请求，也不要求客户端在线。
"""

from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from copilot.channels import build_channels
from copilot.channels.filebridge import FileBridgeChannel
from copilot.channels.wechat_auto import WeChatAutoChannel
from copilot.channels.wechat_ocr import WeChatOcrChannel
from copilot.channels.wechat_wxauto import WeChatWxAutoChannel
from copilot.channels.wecom_auto import (
    WeComAutoChannel,
    _CHAT_META_RE,
    _META_TEXT_RE,
    group_list_rows,
    group_ocr_messages,
    message_hashes,
    name_matches,
    new_message_suffix,
    parse_ocr_result,
    unread_intervals,
)
from copilot.channels.wechat_wxauto import _direction_kind
from copilot.config import Config


class WeComAutoPureLogicTest(unittest.TestCase):
    def test_name_matches_tolerates_noise_and_ocr_error(self) -> None:
        self.assertTrue(name_matches("张三", "张三"))
        self.assertTrue(name_matches("张三", "张三（3 条未读）"))
        self.assertTrue(name_matches("张 三", "张三"))
        self.assertFalse(name_matches("张三", "李四"))
        self.assertFalse(name_matches("", "张三"))

    def test_parse_ocr_result_converts_boxes_and_filters_confidence(self) -> None:
        raw = [
            [[[0, 0], [100, 0], [100, 20], [0, 20]], "你好", 0.9],
            [[[0, 40], [80, 40], [80, 60], [0, 60]], "低置信", 0.2],
            [[[0, 60], [80, 60], [80, 80], [0, 80]], "  ", 0.9],
        ]
        items = parse_ocr_result(raw, min_confidence=0.5)

        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["text"], "你好")
        self.assertEqual((item["x"], item["y"]), (0, 0))
        self.assertEqual((item["w"], item["h"]), (100, 20))
        self.assertEqual((item["cx"], item["cy"]), (50, 10))

    def test_group_list_rows_merges_same_line_and_picks_longest_name(self) -> None:
        items = [
            {"text": "张三（华东）", "x": 10, "cy": 100},
            {"text": "12:30", "x": 200, "cy": 102},
            {"text": "李四", "x": 10, "cy": 160},
        ]
        rows = group_list_rows(items)

        self.assertEqual([row["name"] for row in rows], ["张三（华东）", "李四"])

    def test_group_ocr_messages_splits_sides_and_merges_lines(self) -> None:
        items = [
            {"text": "你好", "x": 220, "cx": 250, "cy": 100, "h": 20},
            {"text": "多少钱", "x": 220, "cx": 250, "cy": 126, "h": 20},
            {"text": "好的", "x": 650, "cx": 700, "cy": 170, "h": 20},
        ]
        messages = group_ocr_messages(items, chat_left=200, chat_right=800)

        self.assertEqual(
            [(m["text"], m["side"]) for m in messages],
            [("你好多少钱", "in"), ("好的", "out")],
        )

    def test_new_message_suffix_detects_scroll_overlap(self) -> None:
        self.assertEqual(new_message_suffix([], ["a", "b"]), ["a", "b"])
        self.assertEqual(new_message_suffix(["a", "b"], ["b", "c"]), ["c"])
        self.assertEqual(new_message_suffix(["a", "b"], ["x", "y"]), ["x", "y"])

    def test_message_hashes_distinguish_repeated_text(self) -> None:
        hashes = message_hashes(["你好", "你好", "在吗"])

        self.assertEqual(len(set(hashes)), 3)
        self.assertEqual(hashes, message_hashes(["你好", "你好", "在吗"]))
        self.assertNotEqual(hashes[0], hashes[1])

    def test_unread_intervals_merges_nearby_rows(self) -> None:
        self.assertEqual(
            unread_intervals([40, 10, 12, 14], tolerance=6),
            [(10, 14), (40, 40)],
        )

    def test_channel_defaults_and_state_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "wecom_auto.json"
            channel = WeComAutoChannel(state_path=state_path)

            self.assertEqual(channel.name, "wecom")
            self.assertEqual(channel.backend, "wecom-auto")
            self.assertFalse(channel._state["primed"])

            channel._state["primed"] = True
            channel._save_state()
            reloaded = WeComAutoChannel(state_path=state_path)

        self.assertTrue(reloaded._state["primed"])

    def test_chat_body_keeps_numeric_messages(self) -> None:
        # 聊天正文里的纯数字是有效内容（价格、数量、电话），不能被当成未读徽标过滤
        for text in ("100", "5", "14:32"):
            filtered = bool(_CHAT_META_RE.fullmatch(text))
            if text == "14:32":
                self.assertTrue(filtered)
            else:
                self.assertFalse(filtered)
        # 会话列表仍过滤纯数字未读徽标
        self.assertTrue(_META_TEXT_RE.match("100"))
        self.assertFalse(_META_TEXT_RE.match("100 件"))

    def test_filebridge_does_not_consume_partial_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            channel = FileBridgeChannel("wecom", tmp)
            full = b'{"customer_key":"wxid_1","customer_name":"A","text":"hi"}\n'
            line2 = b'{"customer_key":"wxid_2","customer_name":"B","text":"later"}\n'
            channel.inbound_path.write_bytes(full + line2[:15])

            first = channel.poll()
            self.assertEqual([m.text for m in first], ["hi"])

            with channel.inbound_path.open("ab") as fh:
                fh.write(line2[15:])
            second = channel.poll()
            self.assertEqual([m.text for m in second], ["later"])
            self.assertEqual(channel.poll(), [])


class CaptureForegroundTest(unittest.TestCase):
    def test_wecom_capture_reports_missing_window_and_background(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            channel = WeComAutoChannel(state_path=Path(tmp) / "wecom_auto.json")
            with mock.patch("copilot.channels.wecom_auto._HAVE_WIN32", True), \
                 mock.patch.object(channel, "_find_window", return_value=None):
                result = channel.capture_current()
            self.assertFalse(result["ok"])
            self.assertEqual(result["messages"], [])
            self.assertIn("未找到企业微信窗口", result["error"])

            with mock.patch("copilot.channels.wecom_auto._HAVE_WIN32", True), \
                 mock.patch.object(channel, "_find_window", return_value=123), \
                 mock.patch("copilot.channels.wecom_auto._ensure_foreground", return_value=False):
                result = channel.capture_current()
            self.assertFalse(result["ok"])
            self.assertEqual(result["messages"], [])
            self.assertIn("不在前台", result["error"])

    def test_wecom_capture_without_ocr_text_returns_error_not_fake_messages(self) -> None:
        class _FakeImage:
            def crop(self, _box):
                return self

        with tempfile.TemporaryDirectory() as tmp:
            channel = WeComAutoChannel(state_path=Path(tmp) / "wecom_auto.json")
            with mock.patch("copilot.channels.wecom_auto._HAVE_WIN32", True), \
                 mock.patch.object(channel, "_find_window", return_value=123), \
                 mock.patch("copilot.channels.wecom_auto._ensure_foreground", return_value=True), \
                 mock.patch("copilot.channels.wecom_auto._client_size", return_value=(800, 600)), \
                 mock.patch("copilot.channels.wecom_auto._capture_client", return_value=_FakeImage()), \
                 mock.patch.object(channel, "_current_conversation", return_value="张三"), \
                 mock.patch("copilot.channels.wecom_auto.should_skip_conversation", return_value=False), \
                 mock.patch.object(channel, "_ocr_image", return_value=[]):
                result = channel.capture_current()
        self.assertFalse(result["ok"])
        self.assertEqual(result["conversation"], "张三")
        self.assertEqual(result["messages"], [])
        self.assertIn("未识别到", result["error"])

    def test_wechat_capture_checks_window_and_foreground(self) -> None:
        channel = WeChatWxAutoChannel(poll_interval_seconds=1)
        with mock.patch("copilot.channels.wechat_wxauto._find_wechat_window", return_value=0):
            result = channel.capture_current()
        self.assertFalse(result["ok"])
        self.assertEqual(result["messages"], [])
        self.assertIn("未检测到微信窗口", result["error"])

        with mock.patch("copilot.channels.wechat_wxauto._find_wechat_window", return_value=321), \
             mock.patch("copilot.channels.wechat_wxauto._ensure_wechat_foreground", return_value=False):
            result = channel.capture_current()
        self.assertFalse(result["ok"])
        self.assertEqual(result["messages"], [])
        self.assertIn("不在前台", result["error"])

    def test_wechat_capture_with_empty_chat_returns_error(self) -> None:
        class _FakeWeChatWindow:
            def ChatInfo(self):
                return {"chat_name": "张三"}

            def GetAllMessage(self):
                return []

        channel = WeChatWxAutoChannel(poll_interval_seconds=1)
        with mock.patch("copilot.channels.wechat_wxauto._find_wechat_window", return_value=321), \
             mock.patch("copilot.channels.wechat_wxauto._ensure_wechat_foreground", return_value=True), \
             mock.patch.object(channel, "_attach", return_value=_FakeWeChatWindow()):
            result = channel.capture_current()
        self.assertFalse(result["ok"])
        self.assertEqual(result["conversation"], "张三")
        self.assertEqual(result["messages"], [])
        self.assertIn("未读取到", result["error"])


class _FakeWxMsg:
    def __init__(self, type: str = "friend", content: str = "你好", sender: str = "张三"):
        self.type = type
        self.content = content
        self.sender = sender
        self.time = None
        self.id = f"wx-{sender}-{content}"


class _FakeWeChat:
    def GetNextNewMessage(self):
        return {
            "张三": [
                _FakeWxMsg(content="在吗，想咨询价格"),
                _FakeWxMsg(type="self", content="我在的"),
            ]
        }


def _fake_wxauto_module(fake_wx: _FakeWeChat) -> types.ModuleType:
    module = types.ModuleType("wxauto")
    module.WeChat = lambda: fake_wx  # type: ignore[attr-defined]
    return module


class WeChatWxAutoChannelTest(unittest.TestCase):
    def test_poll_with_fake_client(self) -> None:
        channel = WeChatWxAutoChannel(poll_interval_seconds=1)
        with mock.patch.dict(
            sys.modules, {"wxauto4": None, "wxauto": _fake_wxauto_module(_FakeWeChat())}
        ):
            messages = channel.poll()

        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].customer_key, "张三")
        self.assertEqual(messages[0].customer_name, "张三")
        self.assertEqual(messages[0].text, "在吗，想咨询价格")
        self.assertEqual(messages[0].msg_type, "text")

    def test_placeholder_content_maps_to_media_type(self) -> None:
        channel = WeChatWxAutoChannel(poll_interval_seconds=1)
        message = channel._parse("李四", _FakeWxMsg(content="[图片]", sender="李四"))
        self.assertIsNotNone(message)
        self.assertEqual(message.msg_type, "image")

    def test_missing_wxauto_degrades_with_install_hint(self) -> None:
        channel = WeChatWxAutoChannel(poll_interval_seconds=1)
        with mock.patch.dict(sys.modules, {"wxauto4": None, "wxauto": None}):
            with self.assertRaises(RuntimeError) as ctx:
                channel.poll()
        self.assertIn("pip install wxauto", str(ctx.exception))
        self.assertTrue(channel.status_text)

    def test_unknown_direction_is_reported_separately(self) -> None:
        class _Unknown:
            type = "whatever"
            attr = ""
            direction = ""

        self.assertEqual(_direction_kind(_Unknown()), "unknown")
        self.assertEqual(_direction_kind(_FakeWxMsg(type="friend")), "in")
        self.assertEqual(_direction_kind(_FakeWxMsg(type="self")), "out")
        self.assertEqual(_direction_kind(_FakeWxMsg(type="system")), "skip")


class BuildChannelsTest(unittest.TestCase):
    def test_defaults_to_real_backends(self) -> None:
        # 文件桥只用于调试；没有配置文件时默认走真实桌面自动化
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                data_dir=str(Path(tmp) / "data"),
                bridge_dir=str(Path(tmp) / "bridge"),
                narad_db=str(Path(tmp) / "narad.db"),
            )
            adapters = {adapter.name: adapter for adapter in build_channels(cfg)}

        self.assertIsInstance(adapters["wecom"], WeComAutoChannel)
        # wechat 默认 backend=auto：自适应渠道，primary=wxauto，fallback=截图 OCR
        self.assertIsInstance(adapters["wechat"], WeChatAutoChannel)
        self.assertIsInstance(adapters["wechat"]._primary, WeChatWxAutoChannel)
        self.assertIsInstance(adapters["wechat"]._fallback, WeChatOcrChannel)

    def test_filebridge_by_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                data_dir=str(Path(tmp) / "data"),
                bridge_dir=str(Path(tmp) / "bridge"),
                narad_db=str(Path(tmp) / "narad.db"),
            )
            cfg.wecom.backend = "filebridge"
            cfg.wechat.backend = "filebridge"
            adapters = {adapter.name: adapter for adapter in build_channels(cfg)}

        self.assertIsInstance(adapters["wecom"], FileBridgeChannel)
        self.assertIsInstance(adapters["wechat"], FileBridgeChannel)

    def test_selects_real_backends_by_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                data_dir=str(Path(tmp) / "data"),
                bridge_dir=str(Path(tmp) / "bridge"),
                narad_db=str(Path(tmp) / "narad.db"),
            )
            cfg.wecom.backend = "auto"
            cfg.wecom.window_class = "WeWorkWindow"
            cfg.wechat.backend = "wxauto"
            cfg.wechat.watch_sessions = ["张三"]
            adapters = {adapter.name: adapter for adapter in build_channels(cfg)}

            self.assertIsInstance(adapters["wecom"], WeComAutoChannel)
            self.assertIsInstance(adapters["wechat"], WeChatWxAutoChannel)
            self.assertEqual(
                adapters["wecom"].state_path, cfg.channels_dir / cfg.wecom.state_file
            )
            self.assertEqual(adapters["wechat"].watch_sessions, ["张三"])


class ConfigChannelRoundtripTest(unittest.TestCase):
    def test_wecom_and_wechat_survive_save_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = Config()
            cfg.wecom.backend = "auto"
            cfg.wecom.window_class = "WXWorkWindow"
            cfg.wecom.window_title_hint = "企微"
            cfg.wecom.verify_mode = "loose"
            cfg.wecom.ocr_min_confidence = 0.6
            cfg.wecom.state_file = "custom_wecom.json"
            cfg.wechat.backend = "wxauto"
            cfg.wechat.watch_sessions = ["张三", "李四"]
            cfg.save(path)

            loaded = Config.load(path)

        self.assertEqual(loaded.wecom.backend, "auto")
        self.assertEqual(loaded.wecom.window_class, "WXWorkWindow")
        self.assertEqual(loaded.wecom.window_title_hint, "企微")
        # 轮询字段已随「不自动采集」一并移除
        self.assertFalse(hasattr(loaded.wecom, "poll_interval_seconds"))
        self.assertFalse(hasattr(loaded.wecom, "first_poll_emit"))
        self.assertFalse(hasattr(loaded.wechat, "poll_interval_seconds"))
        self.assertEqual(loaded.wecom.verify_mode, "loose")
        self.assertEqual(loaded.wecom.ocr_min_confidence, 0.6)
        self.assertEqual(loaded.wecom.state_file, "custom_wecom.json")
        self.assertEqual(loaded.wechat.backend, "wxauto")
        self.assertEqual(loaded.wechat.watch_sessions, ["张三", "李四"])


if __name__ == "__main__":
    unittest.main()
