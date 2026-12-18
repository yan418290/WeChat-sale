import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from copilot.config import Config
from copilot.decision import Decider, normalize_decision, quote_missing
from copilot.signals import assess
from copilot.store import Store


class DecisionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.cfg = Config(data_dir=str(Path(self.tmp.name) / "data"))
        self.decider = Decider(self.cfg, None)
        self.session = {
            "customer_id": 1,
            "channel": "wecom",
            "stage": "需求确认",
            "temperature": 10.0,
            "mode": "nurture",
        }
        self.m6 = assess("")

    def tearDown(self):
        self.tmp.cleanup()

    def test_normalize_invalid_values(self):
        decision = normalize_decision(
            {"stage": "不存在的阶段", "intent": "乱写", "confidence": "瞎猜"},
            self.session,
        )
        self.assertEqual(decision.stage, "需求确认")
        self.assertEqual(decision.intent, "探路")
        self.assertEqual(decision.confidence, "低")

    def test_plan_risk_to_human(self):
        decision = normalize_decision({"intent": "风险", "stage": "需求确认"}, self.session)
        plan = self.decider.plan_action(
            self.session, decision, self.m6, 10.0, "nurture", "", datetime.now()
        )
        self.assertEqual(plan.action_type, "转人工")
        self.assertEqual(plan.priority, "🚩")
        self.assertTrue(plan.needs_human)

    def test_plan_suspected_deal_to_human(self):
        decision = normalize_decision(
            {"intent": "真买", "stage": "疑似成交"}, self.session
        )
        plan = self.decider.plan_action(
            self.session, decision, self.m6, 20.0, "nurture", "", datetime.now()
        )
        self.assertEqual(plan.action_type, "转人工")
        self.assertEqual(plan.priority, "🚩")

    def test_won_customer_keeps_won_mode_with_after_sales_plan(self):
        session = dict(self.session, won=1, mode="won", stage="成交")
        decision = normalize_decision({"intent": "真买", "stage": "成交"}, session)
        now = datetime.now()

        mode = self.decider.resolve_mode(session, decision, 80.0, self.m6, now)
        self.assertEqual(mode, "won")
        plan = self.decider.plan_action(session, decision, self.m6, 80.0, mode, "", now)
        self.assertEqual(plan.action_type, "售后跟进")
        self.assertTrue(plan.needs_human)
        # 不覆盖成交时设定的 30 天复购回访
        self.assertIsNone(plan.next_followup_at)

        # 成交后明确拒绝才停止跟进
        rejected = assess("不要再联系了")
        self.assertEqual(self.decider.resolve_mode(session, decision, 80.0, rejected, now), "dead")
        plan = self.decider.plan_action(session, decision, rejected, 80.0, "dead", "", now)
        self.assertEqual(plan.action_type, "停止跟进")

    def test_signal_dedupe_uses_sliding_window(self):
        store = Store(Path(self.tmp.name) / "state.db")
        t0 = datetime(2026, 1, 1, 23, 59)
        self.assertTrue(store.add_signal(1, "budget", "预算", 5, window_days=7, now=t0))
        # 只隔两分钟却跨了固定分桶边界：仍应视为同一窗口
        self.assertFalse(
            store.add_signal(1, "budget", "预算", 5, window_days=7, now=t0 + timedelta(minutes=2))
        )
        # 超出窗口后可再次计分
        self.assertTrue(
            store.add_signal(1, "budget", "预算", 5, window_days=7, now=t0 + timedelta(days=8))
        )

    def test_plan_three_flags_push(self):
        decision = normalize_decision(
            {
                "intent": "真买",
                "stage": "报价谈判",
                "budget_flag": True,
                "timeline_flag": True,
                "authority_flag": True,
            },
            self.session,
        )
        plan = self.decider.plan_action(
            self.session, decision, self.m6, 30.0, "nurture", "", datetime.now()
        )
        self.assertEqual(plan.action_type, "触发逼单")
        self.assertEqual(plan.priority, "P1")

    def test_plan_compare_with_price_to_human(self):
        decision = normalize_decision(
            {"intent": "比价", "stage": "方案匹配"}, self.session
        )
        text = "型号A 数量100件 交期30天 收货上海 认证CE，价格多少"
        plan = self.decider.plan_action(
            self.session, decision, self.m6, 20.0, "nurture", text, datetime.now()
        )
        self.assertEqual(plan.action_type, "转人工")
        self.assertEqual(plan.priority, "P1")

    def test_temperature_signal_dedupe(self):
        store = Store(Path(self.tmp.name) / "copilot.db")
        try:
            now = datetime(2026, 5, 6, 10, 0)
            store.ensure_session(1, "wecom", "wxid_1", now=now)
            session = store.get_session(1)
            decision = normalize_decision(
                {
                    "intent": "真买",
                    "stage": "方案匹配",
                    "signals": [{"type": "asked_pricing", "topic": "价格"}],
                },
                session,
            )
            first = self.decider.apply_temperature(
                session, decision, self.m6, store, now
            )
            self.assertGreater(first, session["temperature"])

            second = self.decider.apply_temperature(
                session, decision, self.m6, store, now
            )
            self.assertEqual(second, session["temperature"])

            store.update_session(1, temperature=first, temp_updated_at=now, now=now)
            refreshed = store.get_session(1)
            third = self.decider.apply_temperature(
                refreshed, decision, self.m6, store, now
            )
            self.assertEqual(third, first)
        finally:
            store.close()

    def test_quote_missing(self):
        self.assertEqual(quote_missing(self.cfg, "", {}), 5)
        full = "型号A 数量100件 交期30天 收货上海 认证CE"
        self.assertEqual(quote_missing(self.cfg, full, {}), 0)


if __name__ == "__main__":
    unittest.main()
