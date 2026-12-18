import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from copilot.config import Config
from copilot.heartbeat import Heartbeat, classify_tier
from copilot.llm.fake import FakeProvider
from copilot.orchestration import Orchestrator
from copilot.store import Store


class HeartbeatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(data_dir=str(base / "data"))
        self.store = Store(base / "copilot.db")
        self.heartbeat = Heartbeat(self.cfg, self.store)
        self.now = datetime(2026, 5, 6, 10, 0)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_ghost_task_created_once(self):
        self.store.ensure_session(1, "wecom", "wxid_1", "客户A", now=self.now)
        self.store.update_session(
            1,
            last_inbound_at=self.now - timedelta(days=4),
            last_contact_at=self.now - timedelta(days=4),
            now=self.now,
        )
        created = self.heartbeat.run(now=self.now, digest=False)
        kinds = [item.get("kind") for item in created]
        self.assertIn("ghost:3", kinds)
        self.assertNotIn("ghost:7", kinds)

        again = self.heartbeat.run(now=self.now, digest=False)
        self.assertEqual(again, [])

    def test_zombie_after_seven_days(self):
        self.store.ensure_session(2, "wecom", "wxid_2", "客户B", now=self.now)
        self.store.update_session(
            2,
            last_inbound_at=self.now - timedelta(days=8),
            last_contact_at=self.now - timedelta(days=8),
            now=self.now,
        )
        created = self.heartbeat.run(now=self.now, digest=False)
        self.assertIn("ghost:7", [item.get("kind") for item in created])

    def test_long_silence_downgrades_to_recovery(self):
        self.store.ensure_session(3, "wecom", "wxid_3", "客户C", now=self.now)
        self.store.update_session(
            3,
            mode="sales",
            stage="方案匹配",
            temperature=60,
            last_inbound_at=self.now - timedelta(days=9),
            last_contact_at=self.now - timedelta(days=9),
            now=self.now,
        )
        self.heartbeat.run(now=self.now, digest=False)
        session = self.store.get_session(3)
        self.assertEqual(session["mode"], "recovery")

    def test_repurchase_for_won_customer(self):
        self.store.ensure_session(4, "wecom", "wxid_4", "客户D", now=self.now)
        self.store.update_session(
            4,
            won=1,
            mode="won",
            last_contact_at=self.now - timedelta(days=31),
            now=self.now,
        )
        created = self.heartbeat.run(now=self.now, digest=False)
        self.assertIn("repurchase", [item.get("kind") for item in created])

    def test_won_but_rejected_customer_gets_no_tasks(self):
        self.store.ensure_session(5, "wecom", "wxid_5", "客户E", now=self.now)
        self.store.update_session(
            5,
            won=1,
            mode="dead",
            last_contact_at=self.now - timedelta(days=31),
            last_inbound_at=self.now - timedelta(days=31),
            now=self.now,
        )
        created = self.heartbeat.run(now=self.now, digest=False)
        self.assertEqual(created, [])

    def test_clock_drift_and_missing_last_inbound_do_not_trigger_ghost(self):
        self.store.ensure_session(6, "wecom", "wxid_6", "客户F", now=self.now)
        self.store.update_session(
            6,
            last_inbound_at=self.now + timedelta(days=2),
            last_contact_at=self.now + timedelta(days=2),
            now=self.now,
        )
        self.assertEqual(self.heartbeat.run(now=self.now, digest=False), [])

        self.store.ensure_session(7, "wecom", "wxid_7", "客户G", now=self.now)
        self.assertEqual(self.heartbeat.run(now=self.now, digest=False), [])


class _FakeNotifier:
    def __init__(self):
        self.sent = []
        self.alerts = []

    def send(self, title, text="", level="info"):
        self.sent.append((title, text, level))

    def alert(self, title, text=""):
        self.alerts.append((title, text))


class TierInspectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )
        self.cfg.ensure_dirs()
        self.orch = Orchestrator(self.cfg, provider=FakeProvider())
        self.store = self.orch.store
        self.notifier = _FakeNotifier()
        self.heartbeat = Heartbeat(self.cfg, self.store, self.notifier, self.orch)
        self.now = datetime(2026, 5, 6, 10, 0)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _seed(self, cid, temp, stage, intent, body, **extra):
        mode = extra.pop("mode", "sales")
        self.store.ensure_session(cid, "wecom", f"wxid_{cid}", f"客户{cid}", now=self.now)
        self.store.update_session(
            cid,
            temperature=temp,
            stage=stage,
            intent=intent,
            mode=mode,
            last_inbound_at=self.now - timedelta(hours=1),
            last_contact_at=self.now - timedelta(hours=1),
            now=self.now,
            **extra,
        )
        self.store.add_message(
            cid,
            "wecom",
            "inbound",
            body,
            occurred_at=self.now - timedelta(hours=1),
            now=self.now,
        )

    def test_classify_ignores_dead_takeover_and_won(self):
        base = {"temperature": 90, "intent": "真买", "stage": "报价谈判"}
        self.assertEqual(classify_tier(base, self.cfg.thresholds)[0], "high")
        self.assertEqual(classify_tier({**base, "takeover": 1}, self.cfg.thresholds)[0], "")
        self.assertEqual(classify_tier({**base, "mode": "dead"}, self.cfg.thresholds)[0], "")
        self.assertEqual(classify_tier({**base, "won": 1}, self.cfg.thresholds)[0], "")

    def test_high_tier_generates_drafts_once_per_day(self):
        self._seed(
            1, 80, "报价谈判", "真买",
            "这个方案不错，报价多少？我们这周就想定下来。",
        )
        created = self.heartbeat.run(now=self.now, digest=False)
        kinds = [item["kind"] for item in created]
        self.assertIn("tier:high", kinds)

        pending = self.store.list_pending()
        self.assertEqual(len(pending), 1)
        item = pending[0]
        self.assertEqual(item["customer_id"], 1)
        self.assertEqual(item["priority"], "🚩")
        self.assertTrue(item["ai_reply"].strip())
        self.assertGreaterEqual(len(item["variants"]), 1)
        self.assertIn("客户分层巡检", str(item["reasons"]))

        # 巡检只读：不推进客户温度/阶段
        self.assertEqual(float(self.store.get_session(1)["temperature"]), 80.0)

        # 汇总提醒只发一条
        self.assertEqual(len(self.notifier.sent), 1)
        title, text, level = self.notifier.sent[0]
        self.assertIn("客户分层巡检", title)
        self.assertEqual(level, "alert")
        self.assertIn("客户1", text)

        # 同一天重复巡检不重复生成草稿/提醒
        again = self.heartbeat.run(now=self.now, digest=False)
        self.assertEqual(again, [])
        self.assertEqual(len(self.store.list_pending()), 1)
        self.assertEqual(len(self.notifier.sent), 1)

    def test_mid_tier_generates_next_step_advice(self):
        self._seed(2, 55, "需求确认", "比价", "你们和别家比优势在哪？大概什么价位？")
        created = self.heartbeat.run(now=self.now, digest=False)
        kinds = [item["kind"] for item in created]
        self.assertIn("tier:mid", kinds)
        self.assertNotIn("tier:high", kinds)

        pending = self.store.list_pending()
        self.assertEqual(len(pending), 1)
        item = pending[0]
        self.assertEqual(item["customer_id"], 2)
        self.assertIn(item["priority"], ("P1", "P2"))
        self.assertNotEqual(item["priority"], "🚩")
        self.assertTrue(item["ai_reply"].strip())
        self.assertTrue(any("下一步" in t["title"] for t in self.store.list_tasks()))
        # 中意向不触发高优先提醒级别
        self.assertEqual(len(self.notifier.sent), 1)
        self.assertEqual(self.notifier.sent[0][2], "info")

    def test_dead_customer_skipped_by_tier_inspection(self):
        self._seed(
            3, 90, "报价谈判", "真买", "不需要了，别再联系我。",
            mode="dead",
        )
        created = self.heartbeat.run(now=self.now, digest=False)
        self.assertNotIn("tier:high", [item["kind"] for item in created])
        self.assertEqual(self.store.list_pending(), [])


if __name__ == "__main__":
    unittest.main()
