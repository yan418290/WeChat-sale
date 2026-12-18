import unittest

from copilot.signals import assess, is_explicit_rejection, is_price_negotiation


class SignalsTest(unittest.TestCase):
    def test_time_commitment_with_decision_maker(self):
        result = assess("我们老板说下周约个会议")
        self.assertEqual(result.highest_currency, "time")
        self.assertIn("决策人出现", result.closing_triggers)
        self.assertIn("时间紧迫", result.closing_triggers)
        types = {s.type for s in result.signals}
        self.assertIn("commitment_time", types)
        self.assertIn("commitment_reputation", types)

    def test_praise_without_next_step_is_fake(self):
        result = assess("你们真的很专业")
        self.assertIn("compliment_without_next_step", result.anti_patterns)
        self.assertEqual(result.earlyvangelist, "unlikely")
        self.assertEqual(result.highest_currency, "none")

    def test_money_commitment(self):
        result = assess("先付定金可以吗")
        self.assertEqual(result.highest_currency, "money")
        types = {s.type for s in result.signals}
        self.assertIn("commitment_money", types)
        self.assertIn("deposit_offer", types)
        self.assertIn("成交条件出现", result.closing_triggers)

    def test_opt_out(self):
        result = assess("不好意思，我们不需要了")
        self.assertIn("opted_out", {s.type for s in result.signals})
        self.assertIn("explicit_rejection", result.anti_patterns)
        self.assertEqual(result.earlyvangelist, "unknown")

    def test_not_need_a_feature_is_not_opt_out(self):
        # 去掉某项要求 ≠ 拒绝；不能因为「不需要」三个字就把客户判死
        for text in ("不需要发票，明天可以下单", "包装不需要改", "不需要定金吗", "不着急，不需要加急"):
            with self.subTest(text=text):
                result = assess(text)
                self.assertNotIn("opted_out", {s.type for s in result.signals})
                self.assertNotIn("not_interested", {s.type for s in result.signals})
                self.assertNotIn("explicit_rejection", result.anti_patterns)

    def test_temporarily_not_need_is_soft_no(self):
        result = assess("暂时不需要，有需要再联系")
        self.assertNotIn("opted_out", {s.type for s in result.signals})
        self.assertIn("not_interested", {s.type for s in result.signals})
        self.assertIn("soft_no", result.anti_patterns)

    def test_rejection_wins_over_benign_phrase(self):
        self.assertTrue(is_explicit_rejection("不需要了，也不需要发票"))
        self.assertTrue(is_explicit_rejection("不需要，谢谢"))

    def test_ghosted_by_days(self):
        three = assess("再看看", days_since_inbound=4)
        self.assertIn("ghosted_3d", three.anti_patterns)
        self.assertIn("stalling", three.anti_patterns)
        seven = assess("再看看", days_since_inbound=8)
        self.assertIn("zombie_7d", seven.anti_patterns)

    def test_price_negotiation(self):
        self.assertTrue(is_price_negotiation("能再便宜一点吗"))
        self.assertFalse(is_price_negotiation("交期多久"))


if __name__ == "__main__":
    unittest.main()
