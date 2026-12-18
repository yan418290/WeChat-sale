import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from copilot.config import Config
from copilot.importer import Importer, _is_seller, parse_transcript
from copilot.llm.fake import FakeProvider
from copilot.narad_adapter import NaradAdapter
from copilot.store import Store


class ImporterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )
        self.store = Store(self.cfg.state_db)
        self.narad = NaradAdapter(self.cfg.narad_path)
        self.importer = Importer(
            self.cfg, store=self.store, narad=self.narad, provider=FakeProvider()
        )
        self.now = datetime(2026, 5, 6, 10, 0)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_parse_transcript_merges_continuation(self):
        text = "2026-05-01 10:30 客户：你好\n继续聊\n我：在的"
        items = parse_transcript(text)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["date"], "2026-05-01 10:30")
        self.assertEqual(items[0]["speaker"], "客户")
        self.assertEqual(items[0]["text"], "你好\n继续聊")
        self.assertEqual(items[1]["speaker"], "我")
        self.assertEqual(items[1]["text"], "在的")

    def test_image_to_text_uses_ocr_dependency(self):
        import sys
        import types

        fake = types.ModuleType("rapidocr_onnxruntime")

        class FakeOCR:
            def __call__(self, path):
                return (
                    [
                        [[[0, 0], [10, 0], [10, 10], [0, 10]], "客户：这款多少钱？", 0.99],
                        [[[0, 20], [10, 20], [10, 30], [0, 30]], "我：稍等，我确认下", 0.98],
                    ],
                    None,
                )

        fake.RapidOCR = FakeOCR
        sys.modules["rapidocr_onnxruntime"] = fake
        try:
            text = self.importer.image_to_text(Path(self.tmp.name) / "chat.png")
        finally:
            sys.modules.pop("rapidocr_onnxruntime", None)
        self.assertIn("多少钱", text)
        self.assertIn("稍等", text)

    def test_import_text_initializes_session(self):
        transcript = (
            "客户：你们这款价格多少？\n"
            "客户：数量 100 件，交期能快吗？\n"
            "我：可以的，我确认后回复您"
        )
        result = self.importer.import_text(
            "张三",
            transcript,
            channel="wechat",
            customer_key="wx_zhangsan",
            confirm=True,
            now=self.now,
        )
        self.assertGreater(result["contact_id"], 0)
        self.assertEqual(result["messages"], 3)
        self.assertTrue(result["session_initialized"])

        session = self.store.get_session(result["contact_id"])
        self.assertIsNotNone(session)
        self.assertEqual(session["stage"], "报价谈判")
        self.assertEqual(session["intent"], "真买")
        self.assertEqual(session["temperature"], 55.0)
        self.assertEqual(session["mode"], "sales")

        history = self.store.recent_messages(result["contact_id"], limit=10)
        self.assertEqual(len(history), 3)
        self.assertEqual(history[0]["direction"], "inbound")

        mapping = self.store.get_mapping("wechat", "wx_zhangsan")
        self.assertIsNotNone(mapping)
        self.assertEqual(mapping["customer_id"], result["contact_id"])
        self.assertEqual(mapping["confirmed"], 1)

    def test_is_seller_distinguishes_self_and_role_names(self):
        self.assertTrue(_is_seller("我"))
        self.assertTrue(_is_seller("我方"))
        self.assertTrue(_is_seller("销售小王"))
        self.assertFalse(_is_seller("我司采购"))
        self.assertFalse(_is_seller("客户"))
        self.assertFalse(_is_seller(""))

    def test_default_channel_follows_config(self):
        self.assertEqual(self.importer._default_channel(), "wecom")
        self.cfg.assist.channel = "wechat"
        self.assertEqual(self.importer._default_channel(), "wechat")
        self.cfg.assist.channel = "unknown"
        self.assertEqual(self.importer._default_channel(), "wecom")


if __name__ == "__main__":
    unittest.main()
