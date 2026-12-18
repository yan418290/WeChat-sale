"""阶段 5 新增能力：差异回流、异议库、报价助手、今日待办、导入冷启动、英文话术、成交漏斗。"""

import http.client
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from copilot.channels.mock import MockChannel
from copilot.config import Config
from copilot.decision import quote_status
from copilot.importer import Importer
from copilot.llm.fake import FakeProvider
from copilot.models import ActionPlan, DecisionResult
from copilot.narad_adapter import NaradAdapter
from copilot.notify import render_digest
from copilot.orchestration import Orchestrator
from copilot.scripts import ScriptEngine, detect_language
from copilot.store import Store
from copilot.workbench import Workbench


class _RecordingProvider(FakeProvider):
    def __init__(self):
        super().__init__()
        self.users = []

    def complete_json(self, system, user, **kwargs):
        self.users.append(user)
        return super().complete_json(system, user, **kwargs)


class Phase5CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )
        self.channel = MockChannel("wecom")
        self.orch = Orchestrator(
            self.cfg, provider=FakeProvider(), channels={"wecom": self.channel}
        )
        self.now = datetime(2026, 5, 6, 10, 0)
        self._seq = 0

    def tearDown(self):
        self.orch.store.close()
        self.tmp.cleanup()

    def _push(self, text, key, name="客户A", now=None):
        now = now or self.now
        message = self.channel.push(text, key, name, occurred_at=now)
        return self.orch.ingest(message, now=now)

    def _cid(self, key):
        return int(self.orch.store.get_mapping("wecom", key)["customer_id"])

    # ---- AD 差异回流 ----
    def test_ad_approve_records_edit_diff_and_stats(self):
        self._push("你好，想了解一下报价，大概要 500 件", "wxid_ad", "客户AD")
        cid = self._cid("wxid_ad")

        first = self.orch.suggest(cid, now=self.now)
        self.assertTrue(first["chosen"])
        self.orch.approve_pending(
            int(first["pending_id"]), first["chosen"], now=self.now
        )

        later = self.now + timedelta(minutes=1)
        self._push("价格还是有点贵，能再优惠吗", "wxid_ad", "客户AD", now=later)
        second = self.orch.suggest(cid, now=later)
        changed = second["chosen"] + "（人工补充：本周内下单优先排产）"
        self.orch.approve_pending(
            int(second["pending_id"]), changed, now=later, variant="B"
        )

        diffs = self.orch.store.recent_edit_diffs(limit=5)
        self.assertEqual(len(diffs), 2)
        stats = self.orch.stats(now=later)
        edit = stats["edit"]
        self.assertEqual(edit["total"], 2)
        self.assertEqual(edit["adopted"], 1)
        self.assertEqual(edit["edited"], 1)
        self.assertEqual(edit["adoption_rate"], 50.0)
        self.assertTrue(edit["by_variant"])

    # ---- AE 异议库 ----
    def test_ae_objection_library_contains_stats_and_snippets(self):
        self._push("太贵了，再便宜点吧", "wxid_ae", "客户AE")
        cid = self._cid("wxid_ae")
        self.orch.store.update_session(
            cid, objections=["价格贵", "交期慢"], now=self.now
        )
        self.orch.mark_won(cid, amount=800, now=self.now)

        wb = Workbench(self.cfg, self.orch, port=0)
        rows = wb.objection_library()
        self.assertTrue(rows)
        top = rows[0]
        self.assertIn(top["objection"], ("价格贵", "交期慢"))
        self.assertGreaterEqual(top["count"], 1)
        self.assertGreaterEqual(top["won"], 1)
        self.assertIsInstance(top["snippets"], list)

    # ---- AF 报价助手 ----
    def test_af_quote_assist_reports_missing_and_complete(self):
        self._push("你好", "wxid_af", "客户AF")
        cid = self._cid("wxid_af")

        before = self.orch.quote_assist(cid, now=self.now)
        self.assertIsNotNone(before)
        self.assertFalse(before["can_quote"])
        self.assertGreater(before["missing_count"], 0)
        self.assertEqual(len(before["questions"]), before["missing_count"])
        self.assertTrue(before["next_step"])

        self.orch.store.add_message(
            cid,
            "wecom",
            "inbound",
            "型号 A1，数量 500 件，交期两周，收货上海，需要 CE 认证",
            occurred_at=self.now,
            now=self.now,
        )
        self.cfg.business.price_tiers = {"标准": "100 元/件"}
        after = self.orch.quote_assist(cid, now=self.now)
        self.assertTrue(after["can_quote"])
        self.assertEqual(after["missing"], [])
        self.assertEqual(after["missing_count"], 0)
        self.assertEqual(after["questions"], [])
        self.assertEqual(after["tiers"][0]["name"], "标准")
        self.assertTrue(after["next_step"])

        self.assertIsNone(self.orch.quote_assist(999999, now=self.now))

        # 兼容旧接口：quote_status 与 quote_missing 基于同一别名表
        status = quote_status(self.cfg, "型号 A1，数量 500 件", {})
        self.assertEqual(len(status["missing"]), 3)

    # ---- AG 今日待办与逾期推送 ----
    def test_ag_today_view_and_overdue_digest(self):
        self._push("你好", "wxid_ag", "客户AG")
        cid = self._cid("wxid_ag")
        self.orch.store.add_task(
            cid, "today", "今天联系", self.now, now=self.now
        )
        self.orch.store.add_task(
            cid, "cold_start", "逾期任务", self.now - timedelta(days=2), now=self.now
        )
        self.orch.store.add_task(
            cid, "followup", "以后任务", self.now + timedelta(days=3), now=self.now
        )

        wb = Workbench(self.cfg, self.orch, port=0)
        view = wb.today_view(now=self.now)
        self.assertEqual(view["overdue"], 1)
        titles = [t["title"] for t in view["tasks"]]
        self.assertIn("今天联系", titles)
        self.assertIn("逾期任务", titles)
        self.assertNotIn("以后任务", titles)
        overdue_flags = {t["title"]: t["overdue"] for t in view["tasks"]}
        self.assertTrue(overdue_flags["逾期任务"])
        self.assertFalse(overdue_flags["今天联系"])

        state = wb.state()
        self.assertIn("today", state)
        self.assertIn("date", state["today"])

        tasks = self.orch.store.list_tasks()
        digest = render_digest(
            {"pending": 0, "sessions": 1, "tasks_open": len(tasks)},
            tasks,
            [],
            now=self.now,
        )
        self.assertIn("逾期", digest)
        self.assertIn("（逾期）", digest)

    # ---- AJ 成交漏斗 ----
    def test_aj_funnel_stats(self):
        self._push("你好，想了解一下报价", "wxid_aj1", "王建国")
        self._push("在吗，想问下价格", "wxid_aj2", "Lisa")
        won_id = self._cid("wxid_aj1")
        lost_id = self._cid("wxid_aj2")
        self.orch.store.update_session(won_id, stage="报价谈判", now=self.now)
        self.orch.store.update_session(lost_id, stage="需求确认", now=self.now)
        self.orch.mark_won(won_id, amount=1200, now=self.now)
        self.orch.mark_lost(lost_id, reason="预算取消", now=self.now)

        funnel = self.orch.stats(now=self.now)["funnel"]
        self.assertIsInstance(funnel, list)
        self.assertEqual(sum(r["total"] for r in funnel), 2)
        self.assertEqual(sum(r["won"] for r in funnel), 1)
        self.assertEqual(sum(r["lost"] for r in funnel), 1)
        self.assertEqual(sum(r["revenue"] for r in funnel), 1200.0)
        for row in funnel:
            for key in ("stage", "total", "won", "lost", "revenue", "rate"):
                self.assertIn(key, row)


class Phase5EnglishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_ai_language_detection_english_outputs(self):
        self.assertEqual(
            detect_language("Hello, could you quote 500 pcs of model A1 and lead time?"),
            "en",
        )
        self.assertEqual(detect_language("你好，想了解一下报价"), "zh")

        provider = _RecordingProvider()
        engine = ScriptEngine(self.cfg, provider)
        session = {
            "display_name": "John",
            "stage": "需求确认",
            "intent": "探路",
            "temperature": 30,
        }
        decision = DecisionResult(
            stage="需求确认",
            intent="探路",
            confidence="中",
            four_questions={},
            objections=[],
            decision_chain={},
            budget_flag=False,
            timeline_flag=False,
            authority_flag=False,
            next_move="先问需求",
            now_should_not="不要急着报价",
            confidence_risk="",
            signals=[],
        )
        plan = ActionPlan(action_type="需求确认", needs_human=False, priority="P2", reason="test")

        advice = engine.advice(
            session, decision, plan, "Hello, what is your best price?"
        )
        self.assertEqual(advice["language"], "en")
        self.assertTrue(any("回复语言" in str(u) for u in provider.users))

        opening = engine.opening("John", source="Alibaba", channel="wechat", language="en")
        self.assertTrue(opening.startswith("Hi"))
        self.assertNotIn("您好", opening)

        provider.users.clear()
        call = engine.call_script(
            session, decision, "Hello, I need a quote for 500 pcs", language="en"
        )
        self.assertEqual(call["language"], "en")
        self.assertTrue(call["opening"].startswith("Hi"))
        self.assertTrue(any("回复语言" in str(u) for u in provider.users))


class Phase5ImporterTest(unittest.TestCase):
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

    def test_ah_new_import_customer_creates_cold_start_task_once(self):
        transcript = "客户：你们这款价格多少？\n我：稍等我确认下"
        result = self.importer.import_text(
            "冷启动客户",
            transcript,
            channel="wechat",
            customer_key="wx_cold",
            confirm=True,
            now=self.now,
        )
        cid = int(result["contact_id"])
        self.assertGreater(int(result["cold_start_task"]), 0)
        tasks = [
            t for t in self.store.list_tasks()
            if int(t["customer_id"]) == cid and t["kind"] == "cold_start"
        ]
        self.assertEqual(len(tasks), 1)
        self.assertIn("首次触达", tasks[0]["title"])

        later = self.now + timedelta(hours=1)
        self.importer.import_text(
            "冷启动客户",
            "客户：再问一下交期\n我：确认后回复您",
            channel="wechat",
            customer_key="wx_cold",
            confirm=True,
            now=later,
        )
        tasks = [
            t for t in self.store.list_tasks()
            if int(t["customer_id"]) == cid and t["kind"] == "cold_start"
        ]
        self.assertEqual(len(tasks), 1)


class CustomerOpsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )
        self.channel = MockChannel("wecom")
        self.orch = Orchestrator(
            self.cfg, provider=FakeProvider(), channels={"wecom": self.channel}
        )
        self.now = datetime(2026, 5, 6, 10, 0)
        self.bench = Workbench(self.cfg, self.orch)

    def tearDown(self):
        self.orch.store.close()
        self.tmp.cleanup()

    def _ingest(self, key, name):
        message = self.channel.push("你好，想了解价格", key, name, occurred_at=self.now)
        result = self.orch.ingest(message, now=self.now)
        return int(result.customer_id)

    def test_pending_for_same_customer_is_merged(self):
        cid = self._ingest("wxid_pending", "客户P")
        common = dict(
            customer_id=cid,
            channel="wecom",
            customer_name="客户P",
            customer_message="客户问价",
            ai_reply="回复一",
            variants=[],
            guard_decision="pass",
            reasons=[],
            confidence="中",
            priority="高",
            now=self.now,
        )
        first = self.orch.store.add_pending(**common)
        common.update(ai_reply="回复二")
        second = self.orch.store.add_pending(**common)

        self.assertEqual(first, second)
        pending = self.orch.store.list_pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["ai_reply"], "回复二")

    def test_message_update_and_delete(self):
        cid = self._ingest("wxid_msg", "客户M")
        messages = self.orch.store.recent_messages(cid)
        self.assertEqual(len(messages), 1)
        mid = int(messages[0]["id"])

        bad = self.bench.message_update(mid, {"body": "   "})
        self.assertFalse(bad["ok"])
        ok = self.bench.message_update(mid, {"body": "改过的消息"})
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["body"], "改过的消息")
        self.assertEqual(
            self.orch.store.recent_messages(cid)[0]["body"], "改过的消息"
        )
        missing = self.bench.message_update(999999, {"body": "x"})
        self.assertFalse(missing["ok"])

        deleted = self.bench.message_delete(mid)
        self.assertTrue(deleted["ok"])
        self.assertEqual(self.orch.store.recent_messages(cid), [])
        self.assertFalse(self.bench.message_delete(mid)["ok"])

    def test_session_delete_removes_customer_everywhere(self):
        cid = self._ingest("wxid_del", "客户删")
        self.orch.store.add_pending(
            customer_id=cid,
            channel="wecom",
            customer_name="客户删",
            customer_message="客户问价",
            ai_reply="回复",
            variants=[],
            guard_decision="pass",
            reasons=[],
            confidence="中",
            priority="高",
            now=self.now,
        )
        self.assertTrue(self.orch.narad.find_contacts_by_name("客户删", source="wecom"))

        result = self.bench.session_delete(cid)

        self.assertTrue(result["ok"])
        self.assertIsNone(self.orch.store.get_session(cid))
        self.assertEqual(self.orch.store.recent_messages(cid), [])
        self.assertEqual(self.orch.store.list_pending(), [])
        self.assertEqual(
            self.orch.narad.find_contacts_by_name("客户删", source="wecom"), []
        )
        self.assertFalse(self.bench.session_delete(cid)["ok"])


class Phase5HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )
        self.channel = MockChannel("wecom")
        self.orch = Orchestrator(
            self.cfg, provider=FakeProvider(), channels={"wecom": self.channel}
        )
        self.now = datetime(2026, 5, 6, 10, 0)
        self.server = Workbench(self.cfg, self.orch, port=0).make_server()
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

    def test_objections_quote_and_today_endpoints(self):
        message = self.channel.push("价格太贵了，能便宜点吗", "wxid_http", "客户H", occurred_at=self.now)
        self.orch.ingest(message, now=self.now)
        cid = int(self.orch.store.get_mapping("wecom", "wxid_http")["customer_id"])
        self.orch.store.update_session(cid, objections=["价格贵"], now=self.now)

        status, payload = self._request("GET", "/api/objections")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["objections"])
        self.assertEqual(payload["objections"][0]["objection"], "价格贵")

        status, payload = self._request("GET", f"/api/customer/{cid}/quote")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIn("missing", payload["quote"])
        self.assertIn("next_step", payload["quote"])

        status, payload = self._request("GET", "/api/customer/999999/quote")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])

        status, payload = self._request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertIn("today", payload)
        self.assertIn("tasks", payload["today"])

    def test_message_and_session_delete_endpoints(self):
        message = self.channel.push("价格多少", "wxid_http_del", "客户D", occurred_at=self.now)
        result = self.orch.ingest(message, now=self.now)
        cid = int(result.customer_id)
        mid = int(self.orch.store.recent_messages(cid)[0]["id"])
        headers = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": "application/json",
        }

        status, payload = self._request(
            "POST", f"/api/message/{mid}/update",
            body=json.dumps({"body": "修改后的内容"}), headers=headers,
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(self.orch.store.recent_messages(cid)[0]["body"], "修改后的内容")

        status, payload = self._request(
            "POST", f"/api/message/{mid}/delete", body="{}", headers=headers,
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(self.orch.store.recent_messages(cid), [])

        status, payload = self._request(
            "POST", f"/api/session/{cid}/delete", body="{}", headers=headers,
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIsNone(self.orch.store.get_session(cid))


if __name__ == "__main__":
    unittest.main()
