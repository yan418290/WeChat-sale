"""知识库检索测试：BM25 覆盖率（coverage）反映查询关键词命中比例。"""

from __future__ import annotations

import unittest

from copilot.knowledge import BM25Index


class BM25CoverageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.index = BM25Index(
            [
                {"title": "交期", "body": "标准交期 45 天"},
                {"title": "价格", "body": "报价 100 元每件"},
            ]
        )

    def test_full_coverage_when_all_strong_terms_hit(self) -> None:
        hits = self.index.search("交期")

        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["coverage"], 1.0)

    def test_partial_coverage_when_only_some_terms_hit(self) -> None:
        hits = self.index.search("交期 质保")

        self.assertEqual(len(hits), 1)
        self.assertAlmostEqual(hits[0]["coverage"], round(1 / 3, 4))

    def test_single_char_query_has_zero_coverage(self) -> None:
        hits = self.index.search("交")

        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["coverage"], 0.0)

    def test_unrelated_query_returns_nothing(self) -> None:
        self.assertEqual(self.index.search("物流 包装"), [])


class KnowledgeTopicCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        from copilot.knowledge import KnowledgeBase
        from copilot.store import Store

        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.db")
        self.kb = KnowledgeBase(self.store)
        self.store.add_knowledge(
            "manual", "交期", "标准交期 45 天", topic="交期", status="approved"
        )
        self.store.add_knowledge(
            "manual", "价格", "报价 100 元每件", topic="价格", status="approved"
        )

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_topic_filter_is_not_sticky_across_searches(self) -> None:
        # 先按「交期」检索建好索引，再不带话题检索时必须能命中「价格」文档
        self.assertEqual(self.kb.search("报价", topic="交期"), [])
        hits = self.kb.search("报价")
        self.assertEqual([h["title"] for h in hits], ["价格"])
        self.assertEqual([h["title"] for h in self.kb.search("交期", topic="价格")], [])


if __name__ == "__main__":
    unittest.main()
