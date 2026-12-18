import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from copilot.channels.mock import MockChannel
from copilot.config import Config
from copilot.llm.fake import FakeProvider
from copilot.models import IncomingMessage
from copilot.orchestration import Orchestrator


class _Notifier:
    def __init__(self):
        self.calls = []

    def send(self, title, text="", level="info"):
        self.calls.append((title, text, level))


class _NoPollChannel(MockChannel):
    """任何自动采集都视为回归：poll 一旦被调用就报错。"""

    def __init__(self, name: str = "wechat"):
        super().__init__(name)
        self.poll_count = 0

    def poll(self):
        self.poll_count += 1
        raise AssertionError("程序不得自动采集渠道消息")


class OrchestrationTest(unittest.TestCase):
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

    def tearDown(self):
        self.orch.store.close()
        self.tmp.cleanup()

    def _push(self, text, key, name="客户A"):
        message = self.channel.push(text, key, name, occurred_at=self.now)
        return self.orch.ingest(message, now=self.now)

    def test_debounce_aggregates_into_pending(self):
        for text in ["你好", "我们是做五金配件的", "想了解一下你们的产品"]:
            self._push(text, "wxid_1")
        results = self.orch.process_pending(now=self.now, force=True)
        self.assertEqual(len(results), 1)
        # 一律产出待人工确认话术，不进任何发送队列
        self.assertEqual(results[0].status, "pending")

        customer_id = results[0].customer_id
        history = self.orch.store.recent_messages(customer_id, limit=10)
        self.assertEqual(len(history), 3)
        self.assertEqual(self.orch.store.pending_count(), 1)

    def test_run_once_never_polls_channels(self):
        strict = _NoPollChannel("wechat")
        self.orch.register_channel(strict)
        self._push("你好，我想了解一下报价", "wxid_tick", "客户G")

        results = self.orch.run_once(now=self.now + timedelta(minutes=5))

        self.assertEqual(strict.poll_count, 0)
        self.assertIn("pending", results["handled"])
        self.assertEqual(self.orch.store.pending_count(), 1)

    def test_risk_session_forced_to_manual(self):
        self._push("你们能给回扣吗", "wxid_risk", "风险客户")
        results = self.orch.process_pending(now=self.now, force=True)
        self.assertEqual(results[0].status, "pending")
        self.assertIn("风险", results[0].message)

    def test_outcome_notifications(self):
        notifier = _Notifier()
        self.orch.notifier = notifier
        self._push("你好", "wxid_notify", "客户F")
        cid = int(self.orch.store.get_mapping("wecom", "wxid_notify")["customer_id"])

        self.orch.mark_won(cid, amount=1000, now=self.now)
        self.orch.mark_lost(cid, reason="预算取消", now=self.now)

        titles = [call[0] for call in notifier.calls]
        self.assertTrue(any("成交" in t for t in titles))
        self.assertTrue(any("战败" in t for t in titles))

    def test_won_customer_new_message_still_gets_pending_advice(self):
        self._push("你好，先下一批试试", "wxid_won", "客户W")
        cid = int(self.orch.store.get_mapping("wecom", "wxid_won")["customer_id"])
        self.orch.mark_won(cid, amount=1000, now=self.now)
        self.assertEqual(self.orch.store.get_session(cid)["mode"], "won")

        later = self.now + timedelta(days=3)
        message = self.channel.push(
            "上次买的货有点问题，能换吗", "wxid_won", "客户W", occurred_at=later
        )
        self.orch.ingest(message, now=later)

        results = self.orch.process_pending(now=later, force=True)
        self.assertEqual(len(results), 1)
        # 成交客户的售后消息同样要给出话术并进入待确认，而不是被忽略
        self.assertEqual(results[0].status, "pending")
        self.assertEqual(results[0].plan.action_type, "售后跟进")
        session = self.orch.store.get_session(cid)
        self.assertEqual(session["mode"], "won")
        self.assertEqual(session["pending_human"], 1)

    def test_new_message_during_advice_generation_makes_round_stale(self):
        """生成话术期间客户又发消息：即使命中转人工，也不能把过时判断放进待确认。"""
        self._push("预算多少，能不能便宜点", "wxid_stale", "客户S")
        cid = self._cid("wxid_stale")
        orch = self.orch
        original = orch._generate_advice

        def _late_advice(*args, **kwargs):
            orch.store.add_message(
                cid, "wecom", "inbound", "再补一句：我下周就要用",
                occurred_at=self.now + timedelta(seconds=5), processed=False,
            )
            return original(*args, **kwargs)

        orch._generate_advice = _late_advice
        result = orch.handle_customer(cid, now=self.now)

        self.assertEqual(result.status, "stale")
        self.assertEqual(orch.store.pending_count(), 0)
        self.assertEqual(orch.store.get_session(cid)["pending_human"], 0)
        # 两句都留给下一轮合并处理
        self.assertEqual(len(orch.store.unprocessed_messages(cid)), 2)

    def test_takeover_ignores_new_message(self):
        self._push("你好", "wxid_3", "客户C")
        mapping = self.orch.store.get_mapping("wecom", "wxid_3")
        self.assertIsNotNone(mapping)
        self.orch.takeover(mapping["customer_id"], True)

        self._push("在吗", "wxid_3", "客户C")
        results = self.orch.process_pending(now=self.now, force=True)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, "ignored")

    # ---- 悬浮助手「生成话术」：必须与后台链路同样经过门控并进入待确认队列 ----
    def _cid(self, key):
        return int(self.orch.store.get_mapping("wecom", key)["customer_id"])

    def test_suggest_goes_through_guard_into_pending(self):
        self._push("你好，想了解一下报价，大概要 500 件", "wxid_sug", "客户H")
        cid = self._cid("wxid_sug")

        result = self.orch.suggest(cid, now=self.now)

        self.assertTrue(result["ok"])
        self.assertEqual(result["guard"]["decision"], "pass")
        self.assertTrue(result["chosen"])
        self.assertEqual(len(result["variants"]), 3)
        self.assertEqual(self.orch.store.pending_count(), 1)
        pending = self.orch.store.get_pending(int(result["pending_id"]))
        self.assertEqual(int(pending["customer_id"]), cid)
        self.assertEqual(pending["ai_reply"], result["chosen"])
        # 采集到的消息已消化，后台不会再对同一批消息重复生成
        self.assertEqual(self.orch.store.unprocessed_messages(cid), [])

    def test_suggest_risk_message_is_held_for_human(self):
        self._push("你们能给回扣吗", "wxid_sug_risk", "风险客户H")
        cid = self._cid("wxid_sug_risk")

        result = self.orch.suggest(cid, now=self.now)

        self.assertTrue(result["ok"])
        self.assertIn(result["guard"]["decision"], ("low_risk", "block"))
        pending = self.orch.store.get_pending(int(result["pending_id"]))
        self.assertEqual(pending["status"], "pending")
        self.assertTrue(pending["reasons"])

    def test_suggest_without_customer_text_fails(self):
        self._push("你好", "wxid_sug_empty", "客户I")
        cid = self._cid("wxid_sug_empty")
        self.orch.process_pending(now=self.now, force=True)
        # 后台已处理完且只剩卖家自己的出站记录时，不应凭空生成
        self.orch.store.add_message(cid, "wecom", "outbound", "您好，欢迎咨询", now=self.now)
        self.orch.store.conn.execute("DELETE FROM messages WHERE customer_id=? AND direction='inbound'", (cid,))
        self.orch.store.conn.commit()

        result = self.orch.suggest(cid, now=self.now)

        self.assertFalse(result["ok"])

    # ---- 身份按渠道隔离：不同渠道的同名昵称不能合并成同一个客户 ----
    def test_same_name_on_different_channels_stays_separate(self):
        self._push("你好", "wxid_dup", "张伟")
        self.orch.ingest(
            IncomingMessage("wechat", "wxid_dup_other", "你好", customer_name="张伟"),
            now=self.now,
        )
        wecom_id = int(self.orch.store.get_mapping("wecom", "wxid_dup")["customer_id"])
        wechat_id = int(self.orch.store.get_mapping("wechat", "wxid_dup_other")["customer_id"])
        self.assertNotEqual(wecom_id, wechat_id)
        # 同渠道再次出现同名昵称（换了会话键）：可以关联到已有客户，但要人工确认
        self.orch.ingest(
            IncomingMessage("wecom", "wxid_dup_again", "在吗", customer_name="张伟"),
            now=self.now,
        )
        again = int(self.orch.store.get_mapping("wecom", "wxid_dup_again")["customer_id"])
        self.assertEqual(again, wecom_id)
        self.assertEqual(int(self.orch.store.get_mapping("wecom", "wxid_dup_again")["confirmed"]), 0)

    # ---- 只有明确给出价格的回复才写入「上次报价」 ----
    def test_only_formal_quote_is_recorded(self):
        self._push("多少钱", "wxid_q", "客户Q")
        cid = self._cid("wxid_q")
        pending_id = int(self.orch.process_pending(now=self.now, force=True)[0].pending_id)

        self.orch.approve_pending(pending_id, "您预算大概多少？50 以内吗", now=self.now)
        self.assertFalse(self.orch.store.get_session(cid).get("last_quote"))

        self._push("还是想知道价格", "wxid_q", "客户Q")
        pending_id = int(self.orch.process_pending(now=self.now, force=True)[0].pending_id)
        self.orch.approve_pending(pending_id, "这款单价 100 元，含税", now=self.now)
        quote = self.orch.store.get_session(cid).get("last_quote") or {}
        self.assertEqual(quote.get("amount"), 100.0)

    # ---- A/B 归因：采纳候选话术时写入 variant，供成交率统计 ----
    def test_approve_pending_records_variant_and_stats(self):
        self._push("你好，想了解一下报价，大概要 500 件", "wxid_ab", "客户AB")
        cid = self._cid("wxid_ab")
        result = self.orch.suggest(cid, now=self.now)
        pending_id = int(result["pending_id"])
        pending = self.orch.store.get_pending(pending_id)
        first = pending["variants"][0]

        self.orch.approve_pending(
            pending_id, text=first["text"], variant=first["label"], now=self.now
        )
        self.assertEqual(self.orch.store.get_session(cid)["script_variant"], first["label"])
        self.orch.mark_won(cid, amount=800, now=self.now)

        stats = {row["variant"]: row for row in self.orch.store.script_variant_stats()}
        self.assertIn(first["label"], stats)
        self.assertEqual(stats[first["label"]]["won"], 1)
        self.assertEqual(stats[first["label"]]["win_rate"], 100.0)
        self.assertIn("variants", self.orch.stats())

    def test_approve_pending_infers_variant_from_matching_text(self):
        self._push("你好，想了解一下报价，大概要 500 件", "wxid_ab2", "客户AB2")
        cid = self._cid("wxid_ab2")
        result = self.orch.suggest(cid, now=self.now)
        pending = self.orch.store.get_pending(int(result["pending_id"]))
        second = pending["variants"][1]

        self.orch.approve_pending(int(result["pending_id"]), text=second["text"], now=self.now)
        self.assertEqual(
            self.orch.store.get_session(cid)["script_variant"], second["label"]
        )

    # ---- 静默失败显性化：降级环节必须写入 errors 并返回 ----
    def test_suggest_reports_degradation_errors(self):
        self._push("你好，想了解一下报价，大概要 500 件", "wxid_err", "客户ERR")
        cid = self._cid("wxid_err")

        with mock.patch.object(self.orch.knowledge, "search", side_effect=RuntimeError("boom")):
            result = self.orch.suggest(cid, now=self.now)

        self.assertTrue(result["ok"])
        self.assertTrue(any("知识库检索失败" in e for e in result["errors"]))


if __name__ == "__main__":
    unittest.main()
