"""配置读写回归测试：确保嵌套 dataclass 从 JSON 还原后仍是对象而非 dict。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from copilot.config import Config, ModelConfig, SendConfig
from copilot.llm.prompts import prompt_version
from copilot.models import DRAFT_SENSITIVE_WORDS


class ConfigRoundtripTest(unittest.TestCase):
    def test_load_restores_nested_dataclasses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = Config()
            cfg.models.base_url = "http://example.com/v1"
            cfg.models.api_key = "sk-test"
            cfg.send.debounce_seconds = 45
            cfg.save(path)

            loaded = Config.load(path)

        self.assertIsInstance(loaded.models, ModelConfig)
        self.assertIsInstance(loaded.send, SendConfig)
        self.assertEqual(loaded.models.base_url, "http://example.com/v1")
        self.assertEqual(loaded.models.api_key, "sk-test")
        self.assertEqual(loaded.send.debounce_seconds, 45)

    def test_assist_close_action_defaults_to_tray_and_roundtrips(self) -> None:
        cfg = Config()
        self.assertEqual(cfg.assist.close_action, "tray")

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg.assist.close_action = "exit"
            cfg.save(path)
            self.assertEqual(Config.load(path).assist.close_action, "exit")

        self.assertEqual(
            Config.from_dict({"assist": {"close_action": "bogus"}}).assist.close_action,
            "tray",
        )

    def test_prompt_version_is_content_hash(self) -> None:
        version = prompt_version()
        self.assertRegex(version, r"^p-[0-9a-f]{8}$")
        self.assertEqual(Config().prompt_version, version)

    def test_guard_sensitive_defaults_follow_shared_wordlist(self) -> None:
        cfg = Config()
        self.assertEqual(cfg.guard.sensitive_keywords, DRAFT_SENSITIVE_WORDS)
        # 修改默认实例不应污染共享词表
        cfg.guard.sensitive_keywords.append("额外词")
        self.assertNotIn("额外词", DRAFT_SENSITIVE_WORDS)


if __name__ == "__main__":
    unittest.main()
