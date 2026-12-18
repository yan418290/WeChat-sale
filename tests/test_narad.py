import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from copilot.narad_adapter import NaradAdapter


class NaradAdapterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "narad.db"
        self.adapter = NaradAdapter(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_and_find_case_insensitive(self):
        contact_id = self.adapter.create_contact("Acme Ltd", source="test", tags=["imported"])
        self.assertGreater(contact_id, 0)
        found = self.adapter.find_contacts_by_name("acme ltd")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["id"], contact_id)
        self.assertEqual(found[0]["name"], "Acme Ltd")

    def test_empty_name_search(self):
        self.assertEqual(self.adapter.find_contacts_by_name("   "), [])

    def test_interaction_roundtrip(self):
        contact_id = self.adapter.create_contact("张三")
        occurred = datetime(2026, 5, 1, 10, 30)
        self.adapter.add_interaction(
            contact_id, "客户询问价格", channel="wecom", occurred_at=occurred
        )
        items = self.adapter.list_interactions(contact_id)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["body"], "客户询问价格")
        self.assertEqual(items[0]["channel"], "wecom")

    def test_replace_auto_tags(self):
        contact_id = self.adapter.create_contact("李四")
        self.adapter.replace_auto_tags(contact_id, "stage:", ["需求确认"])
        self.adapter.replace_auto_tags(contact_id, "stage:", ["报价谈判"])

        conn = sqlite3.connect(self.path)
        try:
            rows = conn.execute(
                "SELECT t.name FROM contact_tags ct JOIN tags t ON t.id = ct.tag_id "
                "WHERE ct.contact_id=? AND t.name LIKE 'stage:%'",
                (contact_id,),
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual([r[0] for r in rows], ["stage:报价谈判"])

    def test_delete_contact_removes_related_rows(self):
        contact_id = self.adapter.create_contact("王五", source="wecom")
        other_id = self.adapter.create_contact("赵六", source="wecom")
        inter_id = self.adapter.add_interaction(contact_id, "咨询价格")
        task_id = self.adapter.add_task(contact_id, "回访客户")
        self.adapter.replace_auto_tags(contact_id, "stage:", ["需求确认"])

        self.assertTrue(self.adapter.delete_contact(contact_id))
        self.assertFalse(self.adapter.delete_contact(contact_id))

        conn = sqlite3.connect(self.path)
        try:
            contact = conn.execute(
                "SELECT COUNT(*) FROM contacts WHERE id=?", (contact_id,)
            ).fetchone()[0]
            interactions = conn.execute(
                "SELECT COUNT(*) FROM interactions WHERE contact_id=?", (contact_id,)
            ).fetchone()[0]
            tasks = conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE contact_id=?", (contact_id,)
            ).fetchone()[0]
            tags = conn.execute(
                "SELECT COUNT(*) FROM contact_tags WHERE contact_id=?", (contact_id,)
            ).fetchone()[0]
            other = conn.execute(
                "SELECT COUNT(*) FROM contacts WHERE id=?", (other_id,)
            ).fetchone()[0]
            search = conn.execute(
                "SELECT entity_type FROM search_index WHERE "
                "(entity_type='contact' AND entity_id=?) OR "
                "(entity_type='interaction' AND entity_id=?) OR "
                "(entity_type='task' AND entity_id=?)",
                (str(contact_id), str(inter_id), str(task_id)),
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual((contact, interactions, tasks, tags, other), (0, 0, 0, 0, 1))
        self.assertEqual(search, [])


if __name__ == "__main__":
    unittest.main()
