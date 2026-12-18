"""问 AI：本地规则、真实模型动作执行与多轮落库。"""

import tempfile
import unittest
from pathlib import Path

from copilot.config import Config
from copilot.llm.fake import FakeProvider
from copilot.orchestration import Orchestrator
from copilot.workbench import Workbench


class _DummyProvider:
    """替身模型：返回预先备好的 {reply, actions}。"""

    name = "dummy"
    fallback_reason = ""

    def __init__(self, payload=None, exc=None):
        self.payload = payload
        self.exc = exc
        self.calls = []

    def complete_json(self, system, user, *, max_tokens=1200, temperature=0.2, model=""):
        self.calls.append({"system": system, "user": user})
        if self.exc:
            raise self.exc
        return self.payload, 123


class _BaseAskTest(unittest.TestCase):
    provider = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )
        self.orch = Orchestrator(
            self.cfg, provider=self.provider or FakeProvider(), channels={}
        )
        self.wb = Workbench(self.cfg, self.orch)

    def tearDown(self):
        self.orch.store.close()
        self.tmp.cleanup()

    def _seed(self, name="张三", channel="wecom"):
        return self.orch.create_customer(channel, "key-" + name, name)

    def _ask(self, message, customer_id=0, channel="wecom", history=None):
        status, payload = self.wb.handle_post(
            "/api/ask",
            {
                "message": message,
                "customer_id": customer_id,
                "channel": channel,
                "history": history or [],
            },
        )
        self.assertEqual(status, 200)
        return payload


class AskLocalTest(_BaseAskTest):
    def test_empty_message_returns_hint(self):
        res = self._ask("   ")
        self.assertFalse(res["ok"])
        self.assertTrue(res["reply"])

    def test_local_create_customer_with_attrs(self):
        res = self._ask(
            "新增客户 李四，来源 转介绍，标签：重点、华东，备注：做五金批发",
            channel="wechat",
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["changed"])
        cid = res["customer_id"]
        session = self.orch.store.get_session(cid)
        self.assertEqual(session["display_name"], "李四")
        self.assertEqual(session["channel"], "wechat")
        self.assertEqual(session["customer_source"], "转介绍")
        self.assertEqual(
            (session.get("data") or {}).get("tags"), ["重点", "华东"]
        )
        notes = self.orch.store.list_notes(cid)
        self.assertTrue(any("做五金批发" in n["body"] for n in notes))
        self.assertTrue(res["llm"]["fake"])

    def test_local_update_tags_stage_and_temperature(self):
        cid = self._seed("张三")
        res = self._ask("把客户的阶段改为 报价谈判，温度改为 80，标签改为 高意向、价格敏感", customer_id=cid)
        self.assertTrue(res["ok"], res)
        session = self.orch.store.get_session(cid)
        self.assertEqual(session["stage"], "报价谈判")
        self.assertEqual(round(float(session["temperature"])), 80)
        self.assertEqual(
            (session.get("data") or {}).get("tags"), ["高意向", "价格敏感"]
        )

    def test_local_delete_and_clear_tags(self):
        cid = self._seed("张三")
        self._ask("给客户加上标签 重点、华北", customer_id=cid)
        self.assertEqual(
            (self.orch.store.get_session(cid).get("data") or {}).get("tags"),
            ["重点", "华北"],
        )
        self._ask("删除标签 华北", customer_id=cid)
        self.assertEqual(
            (self.orch.store.get_session(cid).get("data") or {}).get("tags"), ["重点"]
        )
        self._ask("清空客户标签", customer_id=cid)
        self.assertEqual((self.orch.store.get_session(cid).get("data") or {}).get("tags"), [])

    def test_local_edit_message_by_index_and_old_text(self):
        cid = self._seed("张三")
        m1 = self.orch.store.add_message(cid, "wecom", "inbound", "你们交其多久")
        m2 = self.orch.store.add_message(cid, "wecom", "inbound", "能便宜点吗")
        res = self._ask("把消息 #1 改为：你们交期多久", customer_id=cid)
        self.assertTrue(res["ok"], res)
        msgs = self.orch.store.recent_messages(cid, 50)
        self.assertEqual([m["body"] for m in msgs], ["你们交期多久", "能便宜点吗"])
        self.assertEqual(msgs[0]["id"], m1)

        res = self._ask("把「能便宜点吗」改为「能再优惠一点吗」", customer_id=cid)
        self.assertTrue(res["ok"], res)
        msgs = self.orch.store.recent_messages(cid, 50)
        self.assertEqual(msgs[1]["body"], "能再优惠一点吗")
        self.assertEqual(msgs[1]["id"], m2)

    def test_local_add_and_edit_notes(self):
        cid = self._seed("张三")
        self._ask("新增备注：客户预算有限", customer_id=cid)
        self._ask("新增备注：下周二回访", customer_id=cid)
        notes = self.orch.store.list_notes(cid)
        self.assertEqual([n["body"] for n in notes], ["客户预算有限", "下周二回访"])
        first_id = notes[0]["id"]

        res = self._ask(f"把备注 #{first_id} 改为：客户预算 3 万以内", customer_id=cid)
        self.assertTrue(res["ok"], res)
        notes = self.orch.store.list_notes(cid)
        self.assertEqual(notes[0]["body"], "客户预算 3 万以内")

        res = self._ask("删除备注 #2", customer_id=cid)
        self.assertTrue(res["ok"], res)
        notes = self.orch.store.list_notes(cid)
        self.assertEqual([n["body"] for n in notes], ["客户预算 3 万以内"])

    def test_local_analyze_with_note_persists_and_refreshes(self):
        cid = self._seed("张三")
        self.orch.store.add_message(cid, "wecom", "inbound", "你们交期多久")
        res = self._ask("分析张三，客户说预算 3 万左右，月底前定", customer_id=0)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["changed"])
        self.assertEqual(res["actions"][0]["type"], "analyze_customer")
        self.assertEqual(res["actions"][0]["customer_id"], cid)
        notes = self.orch.store.list_notes(cid)
        self.assertTrue(any("预算 3 万" in n["body"] for n in notes))
        self.assertIsNotNone(self.orch.store.get_analysis(cid))

    def test_local_analyze_keeps_new_information_as_note(self):
        cid = self._seed("张三")
        res = self._ask("客户预算三万左右，倾向月底前定", customer_id=cid)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["actions"][0]["type"], "analyze_customer")
        notes = self.orch.store.list_notes(cid)
        self.assertTrue(any("预算三万" in n["body"] for n in notes))

    def test_local_task_add_and_complete(self):
        cid = self._seed("张三")
        res = self._ask("新增任务：明天给张三回访报价", customer_id=cid)
        self.assertTrue(res["ok"], res)
        tasks = self.orch.store.list_tasks()
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["title"], "给张三回访报价")
        self.assertTrue(tasks[0]["due_at"])
        tid = tasks[0]["id"]

        res = self._ask(f"完成任务 #{tid}", customer_id=cid)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.orch.store.list_tasks(), [])

    def test_local_outcomes_won_and_lost(self):
        cid = self._seed("张三")
        res = self._ask("标记成交，金额 3.5万，成交日期 2026-06-01，备注：首单", customer_id=cid)
        self.assertTrue(res["ok"], res)
        s = self.orch.store.get_session(cid)
        self.assertTrue(s["won"])
        self.assertEqual(float(s["deal_amount"]), 35000.0)
        self.assertEqual(s["deal_date"], "2026-06-01")

        cid2 = self._seed("王五")
        res = self._ask("标记王五战败，原因价格太高", customer_id=0)
        self.assertTrue(res["ok"], res)
        s2 = self.orch.store.get_session(cid2)
        self.assertTrue(s2["lost"])
        self.assertEqual(s2["lost_reason"], "价格太高")

    def test_local_takeover_on_and_off(self):
        cid = self._seed("张三")
        res = self._ask("开启人工接管", customer_id=cid)
        self.assertTrue(res["ok"], res)
        self.assertTrue(bool(self.orch.store.get_session(cid)["takeover"]))
        res = self._ask("解除接管", customer_id=cid)
        self.assertTrue(res["ok"], res)
        self.assertFalse(bool(self.orch.store.get_session(cid)["takeover"]))

    def test_local_call_script_and_log_call(self):
        cid = self._seed("张三")
        res = self._ask("生成电话话术，理由报价跟进", customer_id=cid)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["actions"][0]["type"], "call_script")
        session = self.orch.store.get_session(cid)
        self.assertTrue((session.get("data") or {}).get("call_script"))

        res = self._ask("记录电话：客户预算 3 万，约下周演示，结果意向明确", customer_id=cid)
        self.assertTrue(res["ok"], res)
        msgs = self.orch.store.recent_messages(cid, 50)
        self.assertTrue(any(m["msg_type"] == "call" for m in msgs))

    def test_local_send_text_records_outbound_and_add_message(self):
        cid = self._seed("张三")
        res = self._ask("记录已发送：您好，报价单已发您", customer_id=cid)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["actions"][0]["ok"], res)
        msgs = self.orch.store.recent_messages(cid, 50)
        out = [m for m in msgs if m["direction"] == "outbound"]
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["body"], "您好，报价单已发您")

        res = self._ask("添加一条客户消息：你们在哪个城市", customer_id=cid)
        self.assertTrue(res["ok"], res)
        msgs = self.orch.store.recent_messages(cid, 50)
        self.assertEqual(msgs[-1]["direction"], "inbound")
        self.assertEqual(msgs[-1]["body"], "你们在哪个城市")

    def test_local_list_customers_and_help(self):
        self._seed("张三")
        res = self._ask("有哪些客户")
        self.assertTrue(res["ok"], res)
        self.assertIn("张三", res["reply"])
        res = self._ask("你能做什么？")
        self.assertTrue(res["ok"], res)
        self.assertIn("新增客户", res["reply"])


class AskLLMTest(_BaseAskTest):
    def setUp(self):
        self.dummy = _DummyProvider()
        self.provider = self.dummy
        super().setUp()

    def test_llm_plan_executes_multiple_actions(self):
        zhang = self._seed("张三")
        self.orch.store.add_message(zhang, "wecom", "inbound", "你们交其多久")
        self.dummy.payload = {
            "reply": "好的，已按你的要求处理并落库。",
            "actions": [
                {
                    "type": "create_customer",
                    "name": "王五",
                    "fields": {"customer_source": "转介绍"},
                    "tags": ["新手"],
                    "note": "预算有限",
                },
                {
                    "type": "update_customer",
                    "customer": "张三",
                    "fields": {"stage": "报价中"},
                    "tags": ["高意向"],
                },
                {
                    "type": "edit_message",
                    "customer": "张三",
                    "index": 1,
                    "new_text": "你们交期多久？",
                },
                {
                    "type": "add_note",
                    "customer": "张三",
                    "body": "客户要求月底前报价",
                },
            ],
        }
        res = self._ask("帮我处理一下", customer_id=zhang)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["changed"])
        self.assertEqual(res["reply"], "好的，已按你的要求处理并落库。")
        self.assertEqual([a["ok"] for a in res["actions"]], [True, True, True, True])
        self.assertEqual(res["llm"]["provider"], "dummy")
        self.assertEqual(res["llm"]["tokens"], 123)
        self.assertTrue(self.dummy.calls)
        self.assertIn("张三", self.dummy.calls[0]["user"])

        zs = self.orch.store.get_session(zhang)
        self.assertEqual(zs["stage"], "报价中")
        self.assertEqual((zs.get("data") or {}).get("tags"), ["高意向"])
        msgs = self.orch.store.recent_messages(zhang, 10)
        self.assertEqual(msgs[0]["body"], "你们交期多久？")
        self.assertTrue(
            any("月底前报价" in n["body"] for n in self.orch.store.list_notes(zhang))
        )

        created = [
            s
            for s in self.orch.store.list_sessions(include_won=True)
            if s.get("display_name") == "王五"
        ]
        self.assertEqual(len(created), 1)
        wang = created[0]
        self.assertEqual(wang["customer_source"], "转介绍")
        self.assertEqual((wang.get("data") or {}).get("tags"), ["新手"])
        self.assertTrue(any("预算有限" in n["body"] for n in self.orch.store.list_notes(wang["customer_id"])))

    def test_llm_failure_falls_back_to_local_rules(self):
        self.dummy.exc = RuntimeError("模型不可用")
        res = self._ask("新增客户 赵六，来源 SEO")
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["llm"]["fallback"])
        self.assertIn("模型不可用", res["llm"]["fallback_reason"])
        names = [
            s.get("display_name")
            for s in self.orch.store.list_sessions(include_won=True)
        ]
        self.assertIn("赵六", names)

    def test_llm_invalid_shape_falls_back(self):
        self.dummy.payload = {"unexpected": "shape"}
        res = self._ask("新增客户 钱七")
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["llm"]["fallback"])
        names = [
            s.get("display_name")
            for s in self.orch.store.list_sessions(include_won=True)
        ]
        self.assertIn("钱七", names)

    def test_llm_unknown_action_reports_error_without_abort(self):
        cid = self._seed("张三")
        self.dummy.payload = {
            "reply": "处理完成",
            "actions": [
                {"type": "send_text", "customer": "张三", "text": "您好，已发报价"},
                {"type": "not_a_real_action"},
            ],
        }
        res = self._ask("发一下报价", customer_id=cid)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["actions"][0]["ok"])
        self.assertFalse(res["actions"][1]["ok"])
        self.assertIn("不支持的动作", res["actions"][1]["error"])
        self.assertTrue(res["changed"])
        msgs = self.orch.store.recent_messages(cid, 10)
        self.assertEqual(msgs[-1]["body"], "您好，已发报价")


if __name__ == "__main__":
    unittest.main()
