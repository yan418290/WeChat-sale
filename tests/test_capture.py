"""手动采集：整屏采集 + 与数据库比对取增量（客户与我方两边消息都落库）。"""

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from copilot.chatscan import (
    message_key,
    parse_chat_timestamp,
    resolve_capture_times,
)
from copilot.config import Config
from copilot.llm.fake import FakeProvider
from copilot.orchestration import Orchestrator
from copilot.workbench import Workbench, _incremental, _reconcile_capture


def _item(text, side="in", sender="", time=""):
    return {"text": text, "side": side, "sender": sender, "time": time}


class _CaptureChannel:
    """替身渠道：capture_current 返回预先备好的一屏消息。"""

    name = "wechat"
    backend = "fake"

    def __init__(self, messages, conversation="张经理"):
        self.messages = messages
        self.conversation = conversation

    def capture_current(self):
        return {
            "ok": True,
            "conversation": self.conversation,
            "messages": list(self.messages),
            "error": "",
        }


class ChatscanTest(unittest.TestCase):
    def test_parse_time_separator(self):
        now = datetime(2026, 5, 6, 18, 30)
        self.assertEqual(parse_chat_timestamp("15:04", now), now.replace(hour=15, minute=4))
        self.assertEqual(parse_chat_timestamp("昨天 09:05", now).date(), (now - timedelta(days=1)).date())
        self.assertEqual(parse_chat_timestamp("下午2:05", now).hour, 14)
        self.assertEqual(parse_chat_timestamp("12月14日 08:30", now).month, 12)
        self.assertEqual(parse_chat_timestamp("2025年12月14日 8:30", now).year, 2025)
        # 只给时刻且比当前晚的，只能是昨天
        self.assertEqual(parse_chat_timestamp("19:40", now).date(), (now - timedelta(days=1)).date())

    def test_real_message_is_not_a_time_separator(self):
        now = datetime(2026, 5, 6, 18, 30)
        for text in ["15:04 到厂里", "交期 15:04。", "报价 12-14", "好的", "周三见！"]:
            self.assertIsNone(parse_chat_timestamp(text, now), text)

    def test_resolve_capture_times_keeps_page_order(self):
        now = datetime(2026, 5, 6, 18, 30)
        stamps = resolve_capture_times(["", "15:04", "", "15:20"], now)
        self.assertEqual(stamps[1].strftime("%H:%M"), "15:04")
        # 时间条之前的消息更早，之后未标注的沿用上一条
        self.assertLess(stamps[0], stamps[1])
        self.assertEqual(stamps[2], stamps[1])
        self.assertEqual(stamps[3].strftime("%H:%M"), "15:20")

    def test_resolve_capture_times_without_separator(self):
        now = datetime(2026, 5, 6, 18, 30)
        self.assertEqual(resolve_capture_times(["", ""], now), [now, now])

    def test_message_key_ignores_whitespace_and_case_of_direction(self):
        self.assertEqual(message_key("INBOUND", " 你好   呀 "), message_key("inbound", "你好 呀"))


class IncrementalTest(unittest.TestCase):
    def test_only_counts_beyond_database_are_new(self):
        existing = {message_key("inbound", "你好"): 2, message_key("outbound", "收到"): 1}
        captured = [
            {"direction": "inbound", "text": "你好", "sender": "", "time": ""},
            {"direction": "inbound", "text": "你好", "sender": "", "time": ""},
            {"direction": "inbound", "text": "你好", "sender": "", "time": ""},
            {"direction": "outbound", "text": "收到", "sender": "我", "time": ""},
            {"direction": "inbound", "text": "报价多少", "sender": "", "time": ""},
        ]
        fresh = _incremental(existing, captured)
        self.assertEqual([m["text"] for m in fresh], ["你好", "报价多少"])


class ReconcileTest(unittest.TestCase):
    def test_only_assist_capture_messages_are_corrected(self):
        existing = [
            {"id": 1, "direction": "inbound", "body": "你们交期多久", "meta": '{"source":"narad_import"}'},
            {"id": 2, "direction": "outbound", "body": "一般 7 天", "meta": '{"source":"assist_capture"}'},
        ]
        captured = [
            {"direction": "inbound", "text": "你们交期多久", "sender": "", "time": ""},
            {"direction": "outbound", "text": "一般 9 天", "sender": "我", "time": ""},
        ]
        fresh, corrections = _reconcile_capture(existing, captured)
        self.assertEqual(fresh, [])
        self.assertEqual(corrections, [(2, "一般 9 天")])

    def test_unmatched_captured_items_are_fresh(self):
        existing = [
            {"id": 1, "direction": "inbound", "body": "在吗", "meta": '{"source":"assist_capture"}'},
        ]
        captured = [
            {"direction": "inbound", "text": "在吗", "sender": "", "time": ""},
            {"direction": "inbound", "text": "发份报价单", "sender": "", "time": ""},
        ]
        fresh, corrections = _reconcile_capture(existing, captured)
        self.assertEqual([m["text"] for m in fresh], ["发份报价单"])
        self.assertEqual(corrections, [])


class AssistCaptureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )
        self.channel = _CaptureChannel([])
        self.orch = Orchestrator(
            self.cfg, provider=FakeProvider(), channels={"wechat": self.channel}
        )
        self.wb = Workbench(self.cfg, self.orch)

    def tearDown(self):
        self.orch.store.close()
        self.tmp.cleanup()

    def _messages(self, customer_id):
        return self.orch.store.recent_messages(customer_id, limit=50)

    def test_capture_stores_both_sides_then_no_duplicates(self):
        self.channel.messages = [
            _item("你们交期多久", "in", "张经理", "2026-05-06T15:04:00"),
            _item("一般 7 天", "out", "我", "2026-05-06T15:04:00"),
            _item("那报个价", "in", "张经理", "2026-05-06T15:06:00"),
        ]
        first = self.wb.assist_capture({"channel": "wechat"})
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["captured"], 3)
        self.assertEqual(first["inbound"], 2)
        self.assertEqual(first["outbound"], 1)

        history = self._messages(first["customer_id"])
        self.assertEqual(len(history), 3)
        self.assertEqual(
            [(m["direction"], m["body"]) for m in history],
            [("inbound", "你们交期多久"), ("outbound", "一般 7 天"), ("inbound", "那报个价")],
        )
        self.assertEqual(history[1]["sender"], "我")
        self.assertEqual(str(history[0]["occurred_at"])[:16], "2026-05-06T15:04")

        # 再点一次采集，同一屏消息不应重复入库
        second = self.wb.assist_capture({"channel": "wechat"})
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["synced"], 0)
        self.assertEqual(second["inbound"], 0)
        self.assertEqual(second["outbound"], 0)
        self.assertEqual(len(self._messages(first["customer_id"])), 3)

    def test_capture_picks_up_only_new_tail(self):
        self.channel.messages = [_item("在吗", "in"), _item("在的", "out", "我")]
        first = self.wb.assist_capture({"channel": "wechat"})
        self.assertEqual(first["synced"], 2)

        # 客户又发了两条，页面仍带着上一屏的老消息
        self.channel.messages = [
            _item("在吗", "in"),
            _item("在的", "out", "我"),
            _item("发份报价单", "in"),
            _item("好的，稍等", "out", "我"),
        ]
        second = self.wb.assist_capture({"channel": "wechat"})
        self.assertEqual(second["inbound"], 1)
        self.assertEqual(second["outbound"], 1)
        history = self._messages(first["customer_id"])
        self.assertEqual([m["body"] for m in history][-2:], ["发份报价单", "好的，稍等"])
        self.assertEqual(len(history), 4)

    def test_repeated_short_reply_next_day_is_not_swallowed(self):
        self.channel.messages = [_item("好的", "in", time="2026-05-06T15:04:00")]
        first = self.wb.assist_capture({"channel": "wechat"})
        self.assertEqual(first["inbound"], 1)

        # 第二天客户又说了一句「好的」，昨天那条已经滚出屏幕：不能被当成旧消息吞掉
        self.channel.messages = [_item("好的", "in", time="2026-05-07T09:10:00")]
        second = self.wb.assist_capture({"channel": "wechat"})
        self.assertEqual(second["inbound"], 1)
        self.assertEqual(len(self._messages(first["customer_id"])), 2)

    def test_top_of_screen_with_estimated_time_still_dedupes(self):
        self.channel.messages = [
            _item("你好", "in", time="2026-05-06T15:04:00"),
            _item("多少钱", "in", time="2026-05-06T15:04:00"),
        ]
        first = self.wb.assist_capture({"channel": "wechat"})
        self.assertEqual(first["synced"], 2)

        # 时间条滚出屏幕：页顶两条没有时间，只能按后面的时间条往前推算
        self.channel.messages = [
            _item("你好", "in", time=""),
            _item("多少钱", "in", time=""),
            _item("含税吗", "in", time="2026-05-06T15:20:00"),
        ]
        second = self.wb.assist_capture({"channel": "wechat"})
        self.assertEqual(second["inbound"], 1)
        history = self._messages(first["customer_id"])
        self.assertEqual([m["body"] for m in history], ["你好", "多少钱", "含税吗"])


    def test_recapture_corrects_error_and_adds_tail(self):
        self.channel.messages = [
            _item("你们交期多久", "in", "张经理", "2026-05-06T15:04:00"),
            _item("一般 7 天", "out", "我", "2026-05-06T15:04:00"),
        ]
        first = self.wb.assist_capture({"channel": "wechat"})
        cid = first["customer_id"]
        self.assertTrue(first["ok"], first)

        # 同一屏：第一条被识别成「交其」，客户又多问了一句
        self.channel.messages = [
            _item("你们交其多久", "in", "张经理", "2026-05-06T15:04:00"),
            _item("一般 7 天", "out", "我", "2026-05-06T15:04:00"),
            _item("能便宜点吗", "in", "张经理", "2026-05-06T15:08:00"),
        ]
        second = self.wb.assist_capture({"channel": "wechat"})
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["updated"], 1)
        self.assertEqual(second["inbound"], 1)
        self.assertEqual(second["outbound"], 0)
        history = self._messages(cid)
        self.assertEqual(
            [m["body"] for m in history],
            ["你们交其多久", "一般 7 天", "能便宜点吗"],
        )

    def test_recapture_endpoint_rejects_other_conversation(self):
        self.channel.messages = [_item("你们交期多久", "in", "张经理")]
        first = self.wb.assist_capture({"channel": "wechat"})
        cid = first["customer_id"]
        self.channel.conversation = "李总"
        res = self.wb.recapture_customer(cid, {"channel": "wechat"})
        self.assertFalse(res.get("ok"), res)

        self.channel.conversation = "张经理"
        self.channel.messages = [_item("你们交期多久", "in", "张经理"), _item("报价呢", "in", "张经理")]
        ok = self.wb.recapture_customer(cid, {"channel": "wechat"})
        self.assertTrue(ok.get("ok"), ok)
        self.assertEqual(ok["inbound"], 1)
        self.assertEqual(len(self._messages(cid)), 2)


if __name__ == "__main__":
    unittest.main()
