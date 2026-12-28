"""工作台 HTTP 层：请求来源与内容类型校验。"""

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import quote

from copilot.channels.mock import MockChannel
from copilot.config import Config
from copilot.llm import create_provider
from copilot.llm.fake import FakeProvider
from copilot.notify import Notifier
from copilot.orchestration import Orchestrator
from copilot.workbench import Workbench


class WorkbenchHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        config = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )
        self.orch = Orchestrator(
            config, provider=FakeProvider(), channels={"wecom": MockChannel("wecom")}
        )
        self.wb = Workbench(config, self.orch, port=0)
        self.server = self.wb.make_server()
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.orch.store.close()
        self.tmp.cleanup()

    def _request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        return response.status, json.loads(raw or b"{}")

    def test_same_origin_json_request_is_accepted(self):
        status, payload = self._request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertIn("sessions", payload)

    def test_dns_rebinding_and_cross_site_requests_are_rejected(self):
        status, _ = self._request("GET", "/api/state", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

        status, _ = self._request(
            "POST", "/api/suggest", body="{}",
            headers={"Origin": "http://evil.example", "Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)

    def test_post_requires_json_content_type(self):
        status, _ = self._request(
            "POST", "/api/suggest", body="{}",
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)

    def test_same_origin_post_is_accepted_but_null_origin_is_rejected(self):
        # 浏览器对同源 POST 会带 Origin（含协议），必须按 URL 正确解析主机名
        headers = {"Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "application/json"}
        status, payload = self._request("POST", "/api/task/999/done", body="{}", headers=headers)
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])

        headers = {"Origin": "null", "Content-Type": "application/json"}
        status, _ = self._request("POST", "/api/task/999/done", body="{}", headers=headers)
        self.assertEqual(status, 403)

    def test_session_search_covers_customers_beyond_state_limit(self):
        for index in range(55):
            message = MockChannel("wecom").push("你好", f"key_{index}", f"客户{index:02d}")
            self.orch.ingest(message)
        status, payload = self._request("GET", "/api/sessions?q=" + quote("客户54"))
        self.assertEqual(status, 200)
        self.assertEqual([s["display_name"] for s in payload["sessions"]], ["客户54"])

    def test_state_does_not_auto_probe_channel_health(self):
        class ProbeChannel(MockChannel):
            probes = 0

            def healthy(self) -> bool:
                ProbeChannel.probes += 1
                return ProbeChannel.probes > 0

        adapter = ProbeChannel("wecom")
        self.orch.register_channel(adapter)
        state = self.wb.state()
        self.assertEqual(ProbeChannel.probes, 0)
        self.assertEqual(state["channel_health"], {})
        # 只有用户手动点「测试连接」才探测并缓存结果
        result = self.wb.test_channel({"channel": "wecom"})
        self.assertTrue(result["ok"])
        self.assertGreaterEqual(ProbeChannel.probes, 1)
        state = self.wb.state()
        self.assertTrue(state["channel_health"]["wecom"]["healthy"])
        self.assertEqual(ProbeChannel.probes, 1)


class LlmStatusAndNotifyTest(unittest.TestCase):
    def test_create_provider_records_fallback_reason(self) -> None:
        cfg = Config()
        provider = create_provider(cfg.models)
        self.assertIsInstance(provider, FakeProvider)
        self.assertTrue(provider.fallback_reason)
        self.assertIn("演示模式", provider.fallback_reason)

        cfg.models.use_fake = False
        provider = create_provider(cfg.models)
        self.assertIn("base_url", provider.fallback_reason)

        cfg.models.base_url = "http://example.com/v1"
        provider = create_provider(cfg.models)
        self.assertIn("api_key", provider.fallback_reason)

    def test_notify_dry_run_and_missing_webhook_report_unsent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(data_dir=str(Path(tmp) / "data"))
            notifier = Notifier(cfg)
            result = notifier.send("标题", "正文")
            self.assertTrue(result.success)
            self.assertFalse(result.detail["sent"])
            self.assertEqual(result.detail["reason"], "dry_run")
            self.assertIn("dry_run", result.detail["message"])

            cfg.notify.dry_run = False
            result = notifier.send("标题", "正文")
            self.assertTrue(result.success)
            self.assertFalse(result.detail["sent"])
            self.assertEqual(result.detail["reason"], "no_webhook")


if __name__ == "__main__":
    unittest.main()
