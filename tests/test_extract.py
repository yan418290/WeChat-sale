"""本机一键导入：账号标签、规范化、去重、增量与接口测试。"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from copilot.config import Config
from copilot.extract.base import (
    ExtractError,
    ExtractNotReady,
    ExtractResult,
    ExtractUnavailable,
    ExtractUnsupported,
    ExtractedConversation,
    ExtractedMessage,
    get_cached_account_label,
)
from copilot.extract.history import ExtractImporter
from copilot.extract.manager import ExtractManager
from copilot.extract.wecom import WecomProvider, _collect_conversations
from copilot.extract.wxkit import WxkitProvider
from copilot.llm.fake import FakeProvider
from copilot.narad_adapter import NaradAdapter
from copilot.orchestration import Orchestrator
from copilot.store import Store
from copilot.workbench import Workbench


class StoreAccountLabelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.cfg = Config(
            data_dir=str(Path(self.tmp.name) / "data"),
            narad_db=str(Path(self.tmp.name) / "narad.db"),
            bridge_dir=str(Path(self.tmp.name) / "bridge"),
        )
        self.store = Store(self.cfg.state_db)
        self.narad = NaradAdapter(self.cfg.narad_path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_mapping_is_scoped_by_account(self):
        self.store.upsert_mapping("wechat", "wxid_a", 11, "张三", True, account="acc_1")
        self.store.upsert_mapping("wechat", "wxid_a", 22, "张三", True, account="acc_2")
        self.assertEqual(self.store.get_mapping("wechat", "wxid_a", account="acc_1")["customer_id"], 11)
        self.assertEqual(self.store.get_mapping("wechat", "wxid_a", account="acc_2")["customer_id"], 22)
        self.assertIsNone(self.store.get_mapping("wechat", "wxid_a"))
        self.assertEqual(self.store.get_mapping_by_id(22)["account"], "acc_2")

    def test_legacy_customer_map_is_migrated(self):
        self.store.close()
        path = self.cfg.state_db
        path.unlink()
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE customer_map (
                channel TEXT NOT NULL, customer_key TEXT NOT NULL, customer_id INTEGER NOT NULL,
                display_name TEXT, confirmed INTEGER NOT NULL DEFAULT 0,
                match_basis TEXT NOT NULL DEFAULT '', last_seen_at TEXT, updated_at TEXT NOT NULL,
                PRIMARY KEY (channel, customer_key)
            );
            INSERT INTO customer_map(channel, customer_key, customer_id, display_name, confirmed, updated_at)
            VALUES('wecom', 'key1', 7, '老客户', 1, '2026-01-01T00:00:00');
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER NOT NULL,
                channel TEXT NOT NULL,
                direction TEXT NOT NULL,
                msg_type TEXT NOT NULL DEFAULT 'text',
                body TEXT NOT NULL,
                sender TEXT NOT NULL DEFAULT '',
                meta TEXT,
                processed INTEGER NOT NULL DEFAULT 0,
                occurred_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX idx_messages_customer ON messages(customer_id, id);
            CREATE INDEX idx_messages_processed ON messages(processed, id);
            """
        )
        conn.commit()
        conn.close()
        self.store = Store(path)
        msg_cols = {
            row["name"] for row in self.store.conn.execute("PRAGMA table_info(messages)")
        }
        self.assertIn("source_id", msg_cols)
        self.assertIn("account", msg_cols)
        row = self.store.get_mapping("wecom", "key1")
        self.assertEqual(row["customer_id"], 7)
        self.assertEqual(row["account"], "")
        self.store.upsert_mapping("wecom", "key1", 8, "老客户", True, account="acc_b")
        self.assertEqual(self.store.get_mapping("wecom", "key1")["customer_id"], 7)
        self.assertEqual(
            self.store.get_mapping("wecom", "key1", account="acc_b")["customer_id"], 8
        )


class ExtractImporterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.cfg = Config(
            data_dir=str(Path(self.tmp.name) / "data"),
            narad_db=str(Path(self.tmp.name) / "narad.db"),
            bridge_dir=str(Path(self.tmp.name) / "bridge"),
        )
        self.store = Store(self.cfg.state_db)
        self.narad = NaradAdapter(self.cfg.narad_path)
        self.importer = ExtractImporter(self.store, self.narad)
        self.base = datetime(2026, 6, 1, 9, 0)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _conv(self, extra: int = 0) -> list[ExtractedConversation]:
        messages = [
            ExtractedMessage(
                direction="inbound",
                body="你好，这款怎么卖？",
                occurred_at=self.base,
                sender="张三",
                source_id="wxkit:shard:1:0",
                meta={"source_shard": "shard", "local_id": "1"},
            ),
            ExtractedMessage(
                direction="outbound",
                body="您好，看数量报价",
                occurred_at=self.base + timedelta(minutes=1),
                sender="我",
                source_id="wxkit:shard:2:0",
                meta={"source_shard": "shard", "local_id": "2"},
            ),
        ]
        for i in range(extra):
            messages.append(
                ExtractedMessage(
                    direction="inbound",
                    body=f"追加入库消息 {i}",
                    occurred_at=self.base + timedelta(minutes=10 + i),
                    sender="张三",
                    source_id=f"wxkit:shard:{100 + i}:0",
                )
            )
        return [
            ExtractedConversation(customer_key="wxid_zs", display_name="张三", messages=messages)
        ]

    def test_import_writes_customer_messages_account_and_narad(self):
        result = self.importer.import_conversations(
            self._conv(), channel="wechat", account="wxid_owner", mode="full", now=self.base
        )
        self.assertEqual(result["new_customers"], 1)
        self.assertEqual(result["new_messages"], 2)
        cid = result["customers"][0]["customer_id"]
        session = self.store.get_session(cid)
        self.assertEqual(session["account"], "wxid_owner")
        self.assertEqual(session["channel"], "wechat")
        self.assertEqual(session["stage"], "需求确认")
        self.assertEqual((session.get("data") or {}).get("import_source"), "本机一键导入")
        mapping = self.store.get_mapping("wechat", "wxid_zs", account="wxid_owner")
        self.assertIsNotNone(mapping)
        self.assertEqual(mapping["customer_id"], cid)

        msgs = self.store.recent_messages(cid, 10)
        self.assertEqual(len(msgs), 2)
        self.assertEqual([m["direction"] for m in msgs], ["inbound", "outbound"])
        self.assertTrue(all(int(m["processed"]) == 1 for m in msgs))
        self.assertTrue(all(m["account"] == "wxid_owner" for m in msgs))
        self.assertEqual(msgs[0]["source_id"], "wxkit:shard:1:0")
        self.assertEqual(self.store.recent_messages(cid, 1)[0]["body"], "您好，看数量报价")
        self.assertEqual(self.store.get_session(cid)["last_outbound_at"], (self.base + timedelta(minutes=1)).isoformat(timespec="seconds"))

        # narad 同步：联系人、标签、导入记录
        narad_conn = sqlite3.connect(self.narad.path)
        try:
            tags = {
                row[0]
                for row in narad_conn.execute(
                    "SELECT t.name FROM tags t JOIN contact_tags ct ON ct.tag_id=t.id WHERE ct.contact_id=?",
                    (cid,),
                )
            }
        finally:
            narad_conn.close()
        self.assertIn("imported", tags)
        self.assertIn("account:wxid_owner", tags)
        self.assertIn("channel:wechat", tags)
        interactions = self.narad.list_interactions(cid)
        self.assertTrue(any("新增 2 条" in i["body"] for i in interactions))
        tasks = [t for t in self.store.list_tasks() if int(t["customer_id"]) == cid]
        self.assertTrue(any(t["kind"] == "cold_start" for t in tasks))

    def test_incremental_deduplicates_and_adds_only_new(self):
        first = self.importer.import_conversations(
            self._conv(), channel="wechat", account="wxid_owner", mode="full", now=self.base
        )
        cid = first["customers"][0]["customer_id"]
        again = self.importer.import_conversations(
            self._conv(), channel="wechat", account="wxid_owner", mode="incremental", now=self.base
        )
        self.assertEqual(again["new_messages"], 0)
        self.assertEqual(again["skipped_messages"], 2)
        self.assertEqual(len(self.store.recent_messages(cid, 10)), 2)

        more = self.importer.import_conversations(
            self._conv(extra=2), channel="wechat", account="wxid_owner", mode="incremental", now=self.base
        )
        self.assertEqual(more["new_messages"], 2)
        self.assertEqual(more["new_customers"], 0)
        self.assertEqual(len(self.store.recent_messages(cid, 20)), 4)

    def test_same_key_from_other_account_is_separate_customer(self):
        first = self.importer.import_conversations(
            self._conv(), channel="wechat", account="acc_a", mode="full", now=self.base
        )
        second = self.importer.import_conversations(
            self._conv(), channel="wechat", account="acc_b", mode="full", now=self.base
        )
        self.assertNotEqual(
            first["customers"][0]["customer_id"], second["customers"][0]["customer_id"]
        )
        self.assertEqual(len(self.store.list_sessions(include_won=True)), 2)


class WxkitProviderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.provider = WxkitProvider(Path(self.tmp.name) / "data")

    def tearDown(self):
        self.tmp.cleanup()

    def test_describe_lists_accounts(self):
        with mock.patch.object(self.provider, "_binary_path", return_value=Path("wxkit")), \
             mock.patch.object(self.provider, "_run_json", return_value=[{"wxid": "wxid_owner"}]):
            info = self.provider.describe()
        self.assertEqual(info["status"], "ready")
        self.assertEqual([a["id"] for a in info["accounts"]], ["wxid_owner"])

    def test_describe_without_tool_does_not_download(self):
        with mock.patch.object(self.provider, "_binary_path", return_value=None), \
             mock.patch.object(
                 self.provider, "_download_binary",
                 side_effect=ExtractUnavailable("下载失败"),
             ) as download, \
             mock.patch.object(self.provider, "_legacy_wechat_present", return_value=False):
            info = self.provider.describe()
            self.assertEqual(info["status"], "unavailable")
            download.assert_not_called()
            info = self.provider.describe(download=True)
            self.assertEqual(info["status"], "unavailable")
            self.assertIn("下载失败", info["message"])
            download.assert_called_once()

    def test_extract_filters_group_and_maps_messages(self):
        sessions = [
            {"username": "wxid_zs", "display_name": "张三", "kind": "person", "is_group": False},
            {"username": "123@chatroom", "display_name": "项目群", "kind": "group", "is_group": True},
            {"username": "gh_official", "display_name": "公众号", "kind": "official", "is_group": False},
            {"username": "filehelper", "display_name": "文件传输助手", "kind": "person", "is_group": False},
        ]
        rows = [
            {
                "chat_username": "wxid_zs", "chat_name": "张三", "source_shard": "shard1",
                "local_id": 11, "server_id": 311, "create_time": 1780000000,
                "sender_username": "wxid_zs", "sender_name": "张三", "is_self": False,
                "msg_type": "text", "raw_type": 1, "content": "在吗？",
            },
            {
                "chat_username": "wxid_zs", "chat_name": "张三", "source_shard": "shard1",
                "local_id": 12, "server_id": 0, "create_time": 1780000060,
                "sender_username": "wxid_owner", "sender_name": "我", "is_self": True,
                "msg_type": "image", "raw_type": 3, "content": "[图片]",
            },
        ]

        def fake_run(binary, args, timeout=180.0, raise_on_error=True):
            if "contacts" in args and "detail" in args:
                return subprocess.CompletedProcess(
                    args,
                    0,
                    json.dumps(
                        {"nick_name": "我的微信", "remark": "", "display_name": "我的微信"},
                        ensure_ascii=False,
                    ),
                    "",
                )
            out_path = Path(args[args.index("--out") + 1]) if "--out" in args else None
            if out_path is not None:
                out_path.write_text(
                    "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8",
                )
                return subprocess.CompletedProcess(
                    args, 0, json.dumps({"count": len(rows)}), ""
                )
            return subprocess.CompletedProcess(args, 0, "", "")

        with mock.patch.object(self.provider, "_ensure_tool", return_value=Path("wxkit")), \
             mock.patch.object(self.provider, "_ensure_keys"), \
             mock.patch.object(self.provider, "_sessions", return_value=sessions), \
             mock.patch.object(self.provider, "_run", side_effect=fake_run) as run:
            result = self.provider.extract("wxid_owner")
        self.assertEqual(len(result.conversations), 1)
        conv = result.conversations[0]
        self.assertEqual(conv.customer_key, "wxid_zs")
        self.assertEqual(len(conv.messages), 2)
        self.assertEqual(conv.messages[0].direction, "inbound")
        self.assertEqual(conv.messages[1].direction, "outbound")
        self.assertEqual(conv.messages[1].msg_type, "image")
        self.assertEqual(conv.messages[0].source_id, "wxkit:shard1:11:311")
        self.assertEqual(result.account_name, "我的微信")
        self.assertEqual(
            get_cached_account_label(self.provider.data_dir, "wechat", "wxid_owner"),
            "我的微信",
        )
        export_calls = [c for c in run.call_args_list if "--out" in c.args[1]]
        self.assertEqual(len(export_calls), 1)

    def test_describe_lists_accounts_with_display_name(self):
        detail = {"nick_name": "主账号", "remark": "", "display_name": "主账号"}
        calls = []

        def fake_run_json(binary, args, timeout=180.0):
            calls.append(args[0])
            if args[0] == "accounts":
                return [{"wxid": "wxid_owner_abcd"}]
            if args[0] == "contacts":
                self.assertEqual(args[1], "detail")
                self.assertEqual(args[2], "wxid_owner")
                return detail
            return []

        with mock.patch.object(self.provider, "_binary_path", return_value=Path("wxkit")), \
             mock.patch.object(self.provider, "_run_json", side_effect=fake_run_json):
            info = self.provider.describe()
            self.assertEqual(info["status"], "ready")
            self.assertEqual(info["accounts"], [{"id": "wxid_owner_abcd", "label": "主账号"}])
            # 第二次走缓存，不再调用 contacts detail
            before = len(calls)
            info2 = self.provider.describe()
            self.assertEqual(info2["accounts"][0]["label"], "主账号")
            self.assertEqual([c for c in calls[before:] if c == "contacts"], [])

    def test_key_sync_failure_is_unsupported_or_not_ready(self):
        with mock.patch.object(self.provider, "_run_json", return_value={"key_state": "first_time_no_keys"}), \
             mock.patch.object(self.provider, "_run", return_value=subprocess.CompletedProcess([], 1, "", "key failed")), \
             mock.patch.object(self.provider, "_running", return_value=True):
            with self.assertRaises(ExtractUnsupported):
                self.provider._ensure_keys(Path("wxkit"), "wxid_owner")
        with mock.patch.object(self.provider, "_run_json", return_value={"key_state": "first_time_no_keys"}), \
             mock.patch.object(self.provider, "_run", return_value=subprocess.CompletedProcess([], 1, "", "key failed")), \
             mock.patch.object(self.provider, "_running", return_value=False):
            with self.assertRaises(ExtractNotReady):
                self.provider._ensure_keys(Path("wxkit"), "wxid_owner")


class FakeMessageStore:
    def __init__(self, convs, rows):
        self._convs = convs
        self._rows = rows

    def conversations(self):
        return self._convs

    def iter_messages(self, conversation=None, days=None, descending=False):
        return iter(self._rows.get(str(conversation), []))


class WecomCollectTest(unittest.TestCase):
    def test_collects_only_direct_chats_with_direction(self):
        convs = [
            {"id": "S:101_202", "name": "张三", "messages": 3},
            {"id": "R:group_1", "name": "项目群", "messages": 2},
            {"id": "S:101_303", "name": "李四", "messages": 1},
        ]
        rows = {
            "S:101_202": [
                {"table": "message_table", "local_id": 1, "server_id": 10, "conv_id": "S:101_202",
                 "sender_id": "202", "sender": "张三", "send_time": 1780000000, "type_code": 0,
                 "type": "文本", "content": "你好", "from_self": False},
                {"table": "message_table", "local_id": 2, "server_id": 11, "conv_id": "S:101_202",
                 "sender_id": "101", "sender": "我", "send_time": 1780000010, "type_code": 0,
                 "type": "文本", "content": "在的", "from_self": True},
                {"table": "message_table", "local_id": 3, "server_id": 12, "conv_id": "S:101_202",
                 "sender_id": "202", "sender": "张三", "send_time": 1780000020, "type_code": 38,
                 "type": "系统通知", "content": "系统消息"},
            ],
            "R:group_1": [
                {"table": "message_table", "local_id": 1, "server_id": 20, "conv_id": "R:group_1",
                 "sender_id": "303", "sender": "客户A", "send_time": 1780000000, "type_code": 0,
                 "type": "文本", "content": "群消息"},
            ],
            "S:101_303": [
                {"table": "message_table", "local_id": 1, "server_id": 30, "conv_id": "S:101_303",
                 "sender_id": "303", "sender": "李四", "send_time": 1780000030, "type_code": 14,
                 "type": "图片", "content": "[图片]"},
            ],
        }
        store = FakeMessageStore(convs, rows)
        result = _collect_conversations(
            store,
            {"101": "我方账号", "202": "张三", "303": "李四"},
            {},
            since=None,
            account="acct_1",
        )
        self.assertEqual(result.account_name, "我方账号")
        by_key = {c.customer_key: c for c in result.conversations}
        self.assertIn("202", by_key)
        self.assertIn("303", by_key)
        self.assertNotIn("R:group_1", by_key)
        self.assertEqual(by_key["202"].display_name, "张三")
        self.assertEqual([m.direction for m in by_key["202"].messages], ["inbound", "outbound"])
        self.assertEqual([m.body for m in by_key["202"].messages], ["你好", "在的"])
        self.assertEqual(by_key["202"].messages[0].meta["account"], "acct_1")
        self.assertEqual(by_key["303"].messages[0].msg_type, "image")
        self.assertEqual(by_key["303"].messages[0].direction, "inbound")


class FakeExtractProvider:
    channel = "wechat"

    def __init__(self):
        self.calls = []
        self.result = ExtractResult(
            conversations=[ExtractedConversation(customer_key="wxid_1", display_name="客户甲", messages=[])],
            warnings=[],
        )
        self.error = None

    def extract(self, account, *, since=None):
        self.calls.append((account, since))
        if self.error:
            raise self.error
        return self.result


class ExtractManagerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.cfg = Config(
            data_dir=str(Path(self.tmp.name) / "data"),
            narad_db=str(Path(self.tmp.name) / "narad.db"),
            bridge_dir=str(Path(self.tmp.name) / "bridge"),
        )
        self.store = Store(self.cfg.state_db)
        self.narad = NaradAdapter(self.cfg.narad_path)
        self.orch = Orchestrator(
            self.cfg, provider=FakeProvider(), store=self.store, narad=self.narad
        )
        self.manager = ExtractManager(self.cfg, self.store, self.orch)
        self.fake = FakeExtractProvider()
        self.manager._providers = {"wechat": self.fake}

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_run_records_state_and_incremental_uses_watermark(self):
        # 空会话没有消息，import 会跳过；改用带消息的结果验证 watermark
        msg = ExtractedMessage(
            direction="inbound",
            body="询价",
            occurred_at=datetime(2026, 6, 1, 10, 0),
            source_id="wxkit:shard:1:0",
        )
        self.fake.result = ExtractResult(
            conversations=[ExtractedConversation(customer_key="wxid_1", display_name="客户甲", messages=[msg])],
            account_name="账号甲",
        )
        first = self.manager.run("wechat", "acc_1", "full")
        self.assertTrue(first["ok"])
        self.assertEqual(first["new_messages"], 1)
        self.assertEqual(first["account"], "账号甲")
        self.assertEqual(self.fake.calls[0][1], None)
        state = self.store.get_flag("extract_state")
        self.assertEqual(state["wechat"]["acc_1"]["last_message_at"], "2026-06-01T10:00:00")
        self.assertEqual(state["wechat"]["acc_1"]["account_name"], "账号甲")
        imported = self.store.list_sessions(include_won=True)
        self.assertEqual(imported[0]["account"], "账号甲")
        self.assertEqual(
            self.store.get_mapping("wechat", "wxid_1", account="账号甲")["customer_id"],
            int(imported[0]["customer_id"]),
        )

        second = self.manager.run("wechat", "acc_1", "incremental")
        self.assertEqual(second["new_messages"], 0)
        self.assertIsNotNone(self.fake.calls[1][1])
        self.assertEqual(self.fake.calls[1][1], datetime(2026, 5, 31, 10, 0))
        runs = self.store.list_extract_runs(5)
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0]["mode"], "incremental")

    def test_run_records_failed_run_and_reraises(self):
        self.fake.error = ExtractUnsupported("当前版本不支持")
        with self.assertRaises(ExtractUnsupported):
            self.manager.run("wechat", "acc_1", "full")
        run = self.store.list_extract_runs(1)[0]
        self.assertEqual(run["status"], "failed")
        self.assertIn("当前版本不支持", run["error"])

    def test_run_added_since_filters_old_customers(self):
        def msg(at, sid):
            return ExtractedMessage(direction="inbound", body="您好", occurred_at=at, source_id=sid)

        self.fake.result = ExtractResult(
            conversations=[
                ExtractedConversation(
                    customer_key="wxid_old", display_name="老客户", messages=[msg(datetime(2025, 1, 1, 9, 0), "s:1")]
                ),
                ExtractedConversation(
                    customer_key="wxid_new", display_name="新客户", messages=[msg(datetime(2026, 6, 1, 10, 0), "s:2")]
                ),
            ],
            account_name="账号甲",
        )
        out = self.manager.run("wechat", "acc_1", "full", added_since="2026-01-01")
        self.assertEqual(out["new_customers"], 1)
        self.assertEqual(out["skipped_old_customers"], 1)
        self.assertIn("首条消息时间", out["note"])
        self.assertEqual(self.store.list_sessions(include_won=True)[0]["display_name"], "新客户")

        # 增量模式不做客户筛选（只补新消息，语义不适用）
        out2 = self.manager.run("wechat", "acc_1", "incremental", added_since="2026-01-01")
        self.assertEqual(out2["skipped_old_customers"], 0)
        # 非法日期直接报错
        with self.assertRaises(ExtractError):
            self.manager.run("wechat", "acc_1", "full", added_since="bad-date")


class ExtractApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.cfg = Config(
            data_dir=str(Path(self.tmp.name) / "data"),
            narad_db=str(Path(self.tmp.name) / "narad.db"),
            bridge_dir=str(Path(self.tmp.name) / "bridge"),
        )
        self.orch = Orchestrator(self.cfg, provider=FakeProvider())
        self.wb = Workbench(self.cfg, self.orch)
        self.fake_extractor = mock.Mock()
        self.wb.extractor = self.fake_extractor

    def tearDown(self):
        self.orch.store.close()
        self.tmp.cleanup()

    def test_extract_info_endpoint(self):
        self.fake_extractor.info.return_value = {
            "platform": "windows",
            "platform_label": "Windows",
            "channels": {"wechat": {"status": "ready", "accounts": []}},
        }
        status, payload = self.wb.handle_post("/api/extract/info", {"refresh": True})
        self.assertEqual(status, 200)
        self.assertEqual(payload["platform"], "windows")
        self.fake_extractor.info.assert_called_once_with(refresh=True)

    def test_extract_run_maps_unsupported_error(self):
        self.fake_extractor.run.side_effect = ExtractUnsupported("微信 3.x 不支持")
        status, payload = self.wb.handle_post(
            "/api/extract/run", {"channel": "wechat", "account": "acc", "mode": "full"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "unsupported_version")
        self.assertIn("不支持", payload["error"])

    def test_state_includes_account_labels_and_extract_runs(self):
        msg = ExtractedMessage(
            direction="inbound",
            body="您好",
            occurred_at=datetime(2026, 6, 1, 10, 0),
            source_id="src-1",
        )
        ExtractImporter(self.wb.store, self.orch.narad).import_conversations(
            [ExtractedConversation("wxid_1", "客户甲", [msg])],
            channel="wechat",
            account="acc_1",
        )
        state = self.wb.state()
        self.assertIn("acc_1", state["accounts"])
        row = next(c for c in state["customers"] if c["display_name"] == "客户甲")
        self.assertEqual(row["account"], "acc_1")
        detail = self.wb.session_detail(row["customer_id"])
        self.assertEqual(detail["session"]["account"], "acc_1")


if __name__ == "__main__":
    unittest.main()
