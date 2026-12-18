import unittest

from copilot.config import Config
from copilot.guard import Guard, extract_money, is_formal_quote
from copilot.models import GUARD_BLOCK, GUARD_LOW_RISK, GUARD_PASS


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.guard = Guard(Config())

    def test_block_on_customer_risk(self):
        result = self.guard.check("好的，我帮您处理", "你们必须给我退款", {})
        self.assertEqual(result.decision, GUARD_BLOCK)

    def test_sensitive_keyword_low_risk(self):
        result = self.guard.check("我给您最低价", "太贵了", {})
        self.assertEqual(result.decision, GUARD_LOW_RISK)

    def test_price_without_quote_low_risk(self):
        result = self.guard.check("这个方案 100 元", "价格多少", {})
        self.assertEqual(result.decision, GUARD_LOW_RISK)

    def test_consistent_price_pass(self):
        session = {"last_quote": {"amount": 100}}
        result = self.guard.check("这个方案 100 元", "价格多少", session)
        self.assertEqual(result.decision, GUARD_PASS)

    def test_normal_reply_pass(self):
        result = self.guard.check("好的，我马上为您确认", "价格多少", {})
        self.assertEqual(result.decision, GUARD_PASS)

    def test_extract_money(self):
        self.assertEqual(extract_money("报价 1,200 元"), [1200.0])

    def test_question_about_budget_is_not_a_quote(self):
        self.assertFalse(is_formal_quote("您预算大概多少？50 以内吗"))
        self.assertFalse(is_formal_quote("上次说的 100 是含运费的吗"))
        self.assertTrue(is_formal_quote("这款单价 ¥9.8/个，您看可以吗？"))
        self.assertTrue(is_formal_quote("好的，就 50 元"))
        self.assertFalse(is_formal_quote("我们 7 天交货"))

    def test_budget_question_with_amount_skips_quote_check(self):
        # 询问预算时带个数字，不应触发「草稿包含金额但没有已确认报价」的报价口径校验
        result = self.guard.check("您预算大概多少？50 以内吗", "多少钱", {})
        self.assertFalse(any("已确认报价" in reason for reason in result.reasons), result.reasons)
        result = self.guard.check("这款单价 100 元", "多少钱", {})
        self.assertTrue(any("已确认报价" in reason for reason in result.reasons), result.reasons)

    def test_unsupported_number_low_risk(self):
        result = self.guard.check(
            "这款交期 45 天", "多少钱", {}, materials=["标准交期 30 天"]
        )
        self.assertEqual(result.decision, GUARD_LOW_RISK)
        self.assertTrue(any("疑似幻觉" in reason for reason in result.reasons))

    def test_supported_number_pass(self):
        result = self.guard.check(
            "这款交期 45 天", "多少钱", {}, materials=["标准交期 45 天"]
        )
        self.assertEqual(result.decision, GUARD_PASS)

    def test_low_retrieval_downgrades_fact_claim(self):
        result = self.guard.check(
            "我们支持开票，质保两年", "能开票吗", {}, materials=[], retrieval_score=0.1
        )
        self.assertEqual(result.decision, GUARD_LOW_RISK)
        self.assertTrue(any("知识库命中不足" in reason for reason in result.reasons))

    def test_low_retrieval_keeps_plain_reply(self):
        result = self.guard.check(
            "好的，我马上为您确认", "稍等", {}, materials=[], retrieval_score=0.1
        )
        self.assertEqual(result.decision, GUARD_PASS)


if __name__ == "__main__":
    unittest.main()
