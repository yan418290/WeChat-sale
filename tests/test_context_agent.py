"""客户上下文包 / 客户分析 / 智能体 的回归测试。

覆盖三件事：
1. 生成话术与判定的依据里，确实带上了全量上下文、时间节奏、渠道特征、
   生命周期阶段与销售人工补充的信息，且不打乱 FakeProvider 的解析顺序；
2. 业务画像只暴露 5 类自由输入，且底价类字段不再进提示；
3. 客户分析页与智能体页的存储、门面与工作台接口可用（LLM 缺失时有兜底）。
"""

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from copilot.channels.mock import MockChannel
from copilot.config import Config
from copilot.contextpack import (
    LIFECYCLE_STAGES,
    build_context_pack,
    pack_for_judge,
    pack_for_script,
)
from copilot.customer_analysis import DIMENSIONS
from copilot.llm.fake import FakeProvider, _customer_text
from copilot.llm.prompts import build_judge_user, build_script_user
from copilot.models import CommitmentAssessment, DecisionResult
from copilot.orchestration import Orchestrator
from copilot.workbench import Workbench

SCRIPT_MARKER = "请基于以下上下文生成话术 JSON："


class ContextAgentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.cfg = Config(
            data_dir=str(base / "data"),
            narad_db=str(base / "narad.db"),
            bridge_dir=str(base / "bridge"),
        )
        b = self.cfg.business
        b.brand = "黑虎精密紧固件"
        b.offer = "非标螺栓定制、表面处理"
        b.icp = "华东中小型设备厂的采购负责人"
        b.price_policy = "先确认数量与交期再给阶梯报价"
        b.extra = "支持寄样，打样 5 天出件"
        b.persona = "做了八年五金的技术型销售"
        b.levers = "免费打样，账期30天；送备件"
        self.channel = MockChannel("wecom")
        self.orch = Orchestrator(
            self.cfg, provider=FakeProvider(), channels={"wecom": self.channel}
        )
        self.wb = Workbench(self.cfg, self.orch, config_path=str(base / "config.yaml"))
        self.now = datetime(2026, 5, 6, 10, 0)

    def tearDown(self):
        self.orch.store.close()
        self.tmp.cleanup()

    def _push(self, text, key="wxid_ctx", name="上下文客户", at=None):
        when = at or self.now
        return self.orch.ingest(self.channel.push(text, key, name, occurred_at=when), now=when)

    def _seed(self, key="wxid_ctx"):
        """两条客户消息 + 一条我方回复，构出可用的时间线。"""
        self._push("你们做非标定制吗", key=key, at=self.now)
        self._push("预算大概 20 万，下月底要货", key=key, at=self.now + timedelta(hours=3))
        cid = int(self.orch.store.get_mapping("wecom", key)["customer_id"])
        self.orch.store.add_message(
            cid, "wecom", "outbound", "好的，我先按数量档位给您算",
            occurred_at=self.now + timedelta(hours=5), sender="我",
        )
        return cid

    def _pack(self, cid, **kw):
        return build_context_pack(self.orch.store, self.cfg, cid, now=self.now + timedelta(days=2), **kw)

    # ---------------- 业务画像 ----------------
    def test_business_profile_exposes_only_five_fields(self):
        profile = self.cfg.business.profile()
        self.assertEqual(
            list(profile.keys()),
            ["品牌/产品名称", "产品和服务", "目标客户画像", "价格政策", "其他"],
        )
        self.assertEqual(profile["品牌/产品名称"], "黑虎精密紧固件")
        dumped = json.dumps(profile, ensure_ascii=False)
        for leak in ("bottom_line", "batna", "底价"):
            self.assertNotIn(leak, dumped)

    def test_business_profile_offer_falls_back_to_products(self):
        cfg = Config()
        cfg.business.products = ["M6 螺栓", "弹垫"]
        self.assertEqual(cfg.business.profile()["产品和服务"], "M6 螺栓、弹垫")

    # ---------------- 上下文包 ----------------
    def test_pack_covers_history_rhythm_and_channel(self):
        cid = self._seed()
        pack = self._pack(cid)
        tl = pack["timeline"]
        self.assertEqual(tl["messages"], 3)
        self.assertEqual(tl["inbound"], 2)
        self.assertEqual(tl["outbound"], 1)
        self.assertEqual(tl["exchanges"], 1)
        self.assertEqual(tl["max_gap"], "3.0 小时")
        self.assertGreater(tl["silent_days"], 1)
        self.assertEqual(pack["channel"]["name"], "wecom")
        self.assertIn("企业微信", pack["channel"]["feature"])
        self.assertIn(pack["lifecycle"]["stage"], LIFECYCLE_STAGES)
        # 阶段序号必须和编排层的十阶段同源，否则上下文里的阶段判断全是「未知」
        self.assertGreaterEqual(pack["lifecycle"]["stage_index"], 1)
        self.assertEqual(pack["lifecycle"]["stage_total"], len(LIFECYCLE_STAGES))
        self.assertNotIn("（未知）", pack_for_script(pack))
        self.assertIn("预算大概 20 万", pack["transcript"])
        self.assertIn("我方", pack["transcript"])
        self.assertIsInstance(pack["compressed_head"], int)

    def test_pack_carries_notes_and_previous_analysis(self):
        cid = self._seed()
        self.orch.store.add_note(cid, "客户由老板本人拍板，助理只对接流程")
        self.orch.refresh_analysis(cid, reason="init")
        pack = self._pack(cid)
        self.assertEqual(len(pack["notes"]), 1)
        self.assertIn("老板本人", pack["notes"][0]["body"])
        self.assertTrue(pack["analysis"]["summary"])
        self.assertTrue(pack["analysis"]["updated_at"])

    def test_script_pack_has_every_reference_section(self):
        cid = self._seed()
        self.orch.store.add_note(cid, "客户已经在比价，对手是本地厂")
        self.orch.refresh_analysis(cid, reason="init")
        text = pack_for_script(self._pack(cid))
        for section in (
            "【业务画像", "【生命周期阶段】", "【渠道来源特征】", "【上下文节奏】",
            "【人工补充信息", "【已有客户分析结论】", "【完整对话上下文",
        ):
            self.assertIn(section, text)
        self.assertIn("已经在比价", text)
        self.assertIn("黑虎精密紧固件", text)

    def test_judge_pack_is_lighter_than_script_pack(self):
        cid = self._seed()
        pack = self._pack(cid)
        judge = pack_for_judge(pack)
        self.assertNotIn("【完整对话上下文", judge)
        self.assertNotIn("【业务画像", judge)
        self.assertIn("【渠道来源特征】", judge)
        self.assertIn("【上下文节奏】", judge)

    def test_judge_prompt_keeps_customer_line_last(self):
        cid = self._seed()
        pack = self._pack(cid)
        user = build_judge_user(
            self.cfg.business,
            {"stage": "需求确认", "temperature": 30, "mode": "nurture"},
            self.orch.store.recent_messages(cid, 20),
            "你们多少钱",
            CommitmentAssessment(),
            pack=pack_for_judge(pack),
        )
        self.assertIn("【渠道来源特征】", user)
        self.assertLess(user.index("【渠道来源特征】"), user.index("本次客户新消息："))
        self.assertLess(user.index("最近对话（时间正序）："), user.index("本次客户新消息："))
        # FakeProvider 依赖这个顺序取「本次客户新消息」，不能被上下文污染
        self.assertEqual(_customer_text(user), "你们多少钱")

    def test_script_user_carries_persona_levers_and_agent_brief(self):
        cid = self._seed()
        self.orch.store.add_note(cid, "客户要 3 家比价，月底前定")
        self.cfg.agent.name = "老王助理"
        self.cfg.agent.role = "帮我按人设推进成交"
        self.orch.agent.add("客户喊贵时，先问对比的是哪一档配置，再给阶梯方案", topic="价格异议")
        decision = DecisionResult(
            stage="报价谈判", intent="比价", confidence="中", four_questions={},
            objections=["价格高"], decision_chain={}, budget_flag=True, timeline_flag=False,
            authority_flag=False, next_move="先确认数量与交期", now_should_not="不要报底价",
            confidence_risk="", signals=[],
        )
        user = build_script_user(
            {"temperature": 45, "mode": "nurture"}, decision, "推进",
            "太贵了，别家更便宜", [], [],
            business=self.cfg.business,
            pack=pack_for_script(self._pack(cid)),
            agent_brief=self.orch.agent.digest("太贵了，别家更便宜"),
        )
        payload = json.loads(user.split(SCRIPT_MARKER, 1)[1])
        self.assertEqual(payload["客户消息"], "太贵了，别家更便宜")
        self.assertEqual(payload["业务画像"]["品牌/产品名称"], "黑虎精密紧固件")
        self.assertNotIn("bottom_line", json.dumps(payload, ensure_ascii=False))
        self.assertEqual(payload["我方人设"], "做了八年五金的技术型销售")
        # levers 是逗号分隔字符串，必须切列表而不是拆成单字
        self.assertEqual(payload["可让筹码"], ["免费打样", "账期30天", "送备件"])
        self.assertIn("【完整对话上下文", payload["客户上下文"])
        self.assertIn("【人工补充信息", payload["客户上下文"])
        self.assertIn("【自定义智能体：老王助理】", payload["智能体设定"])
        self.assertTrue(payload["报价前置信息"])
        self.assertIn("产品型号", user.split(SCRIPT_MARKER, 1)[1])

    def test_script_user_omits_agent_brief_when_disabled(self):
        cid = self._seed()
        self.cfg.agent.enabled = False
        decision = DecisionResult(
            stage="需求确认", intent="咨询", confidence="低", four_questions={},
            objections=[], decision_chain={}, budget_flag=False, timeline_flag=False,
            authority_flag=False, next_move="补需求四问", now_should_not="",
            confidence_risk="", signals=[],
        )
        user = build_script_user(
            {"temperature": 20, "mode": "nurture"}, decision, "培育", "你们有什么案例", [], [],
            business=self.cfg.business,
            pack=pack_for_script(self._pack(cid)),
            agent_brief=self.orch.agent.digest("你们有什么案例"),
        )
        payload = json.loads(user.split(SCRIPT_MARKER, 1)[1])
        self.assertEqual(payload["智能体设定"], "")

    # ---------------- 智能体 ----------------
    def test_agent_digest_injects_profile_and_playbook(self):
        self.cfg.agent.name = "黑虎助理"
        self.cfg.agent.role = "按人设推进"
        self.cfg.agent.rules = "不承诺账期外的条件"
        pid = self.orch.agent.add(
            "价格异议先问对比档位，再给阶梯方案与打样", topic="价格异议"
        )
        self.assertGreater(pid, 0)
        digest = self.orch.agent.digest("这个价格偏高，别家便宜")
        self.assertIn("【自定义智能体：黑虎助理】", digest)
        self.assertIn("- 角色定位：按人设推进", digest)
        self.assertIn("- 打法铁律：不承诺账期外的条件", digest)
        self.assertIn("价格异议先问对比档位", digest)
        self.assertEqual(self.orch.store.playbook_count("active"), 1)
        self.cfg.agent.enabled = False
        self.assertEqual(self.orch.agent.digest("价格"), "")

    def test_agent_feed_falls_back_to_sentence_split(self):
        res = self.orch.agent.feed(
            "客户追问交期时，先把数量和规格锁死。\n"
            "报价前先确认决策人是谁。\n"
            "好的"
        )
        self.assertGreaterEqual(res["added"], 2)
        self.assertEqual(len(res["points"]), res["added"])
        self.assertGreaterEqual(res["proposed"], res["added"])
        self.assertEqual(self.orch.store.playbook_count("active"), res["added"])
        # 同样内容再喂一次不应重复沉淀
        again = self.orch.agent.feed("客户追问交期时，先把数量和规格锁死。")
        self.assertEqual(again["added"], 0)
        short = self.orch.agent.feed("短")
        self.assertEqual(short["added"], 0)
        self.assertTrue(short["error"])

    def test_agent_disable_and_reenable(self):
        pid = self.orch.agent.add("先给同行业案例，再谈价格")
        self.assertTrue(self.orch.agent.disable(pid))
        self.assertEqual(self.orch.store.playbook_count("active"), 0)
        self.assertEqual(self.orch.store.playbook_count("disabled"), 1)
        self.assertTrue(self.orch.agent.disable(pid, status="active"))
        self.assertEqual(self.orch.store.playbook_count("active"), 1)
        self.assertFalse(self.orch.agent.disable(999999))
        # 非法状态一律按停用处理，不会把条目弄丢
        self.assertTrue(self.orch.agent.disable(pid, status="垃圾值"))
        self.assertEqual(self.orch.store.playbook_count("disabled"), 1)

    def test_agent_learn_from_knowledge(self):
        n = self.orch.agent.learn_from_knowledge(
            "客户问交期：先确认数量档位再报，避免一次报死。", topic="交期"
        )
        self.assertGreaterEqual(n, 1)
        items = self.orch.agent.items(status="active", limit=10)
        self.assertTrue(items)
        self.assertTrue(any("交期" in str(i["body"]) for i in items))

    def test_store_playbook_message_counts(self):
        cid = self._seed()
        self.assertEqual(self.orch.store.message_counts().get(cid), 3)
        self.assertEqual(self.orch.store.add_playbook("唯一内容一条"), 1)
        self.assertEqual(self.orch.store.add_playbook("唯一内容一条"), 0)
        self.assertEqual(self.orch.store.count_notes(cid), 0)
        nid = self.orch.store.add_note(cid, "客户预算已立项")
        self.assertTrue(self.orch.store.list_notes(cid))
        self.assertTrue(self.orch.store.delete_note(nid))
        self.assertFalse(self.orch.store.delete_note(nid))

    # ---------------- 客户分析 ----------------
    def test_analysis_falls_back_without_llm(self):
        cid = self._seed()
        self.orch.analyzer.llm = None
        res = self.orch.refresh_analysis(cid)
        self.assertEqual(res["reason"], "manual")
        for key in DIMENSIONS:
            self.assertIn(key, res["detail"])
            self.assertTrue(res["detail"][key]["text"], key)
        self.assertEqual(res["labels"]["need"], "真实需求")
        self.assertTrue(res["summary"])
        self.assertEqual(res["pack"]["timeline"]["messages"], 3)

    def test_analysis_absorbs_manual_note_and_caches(self):
        cid = self._seed()
        res = self.orch.add_customer_note(cid, "客户已确认由老板本人拍板，预算 30 万已立项")
        self.assertTrue(res["ok"])
        self.assertGreater(res["note_id"], 0)
        self.assertEqual(len(res["notes"]), 1)
        self.assertIn("人工补充信息", res["detail"]["unknowns"]["text"])
        rec = self.orch.store.get_analysis(cid)
        self.assertEqual(rec["notes"], 1)
        self.assertEqual(self.orch.customer_analysis(cid)["reason"], "cached")
        self.assertFalse(self.orch.add_customer_note(cid, "   ")["ok"])
        self.assertFalse(self.orch.add_customer_note(999999, "不存在")["ok"])

    def test_orchestrator_injects_pack_into_generation(self):
        cid = self._seed()
        self.orch.store.add_note(cid, "客户要 3 家比价，月底前必须定")
        self.orch.agent.add("比价客户先锁数量与交期，再给阶梯报价", topic="价格异议")
        results = self.orch.process_pending(now=self.now + timedelta(hours=6), force=True)
        self.assertTrue(results)
        text = pack_for_script(self._pack(cid))
        self.assertIn("月底前必须定", text)
        brief = self.orch.agent.digest("你们和别家比怎么样")
        self.assertIn("比价客户先锁数量与交期", brief)

    # ---------------- 工作台接口 ----------------
    def test_state_exposes_message_counts(self):
        cid = self._seed()
        self.orch.process_pending(now=self.now + timedelta(hours=6), force=True)
        rows = self.wb.state()["sessions"]
        self.assertTrue(rows)
        row = next(r for r in rows if int(r["customer_id"]) == cid)
        self.assertEqual(row["messages"], 3)

    def test_settings_business_and_agent_sections(self):
        view = self.wb.settings_view()
        self.assertEqual(
            list(view["business"].keys()),
            ["brand", "offer", "icp", "price_policy", "extra"],
        )
        self.assertEqual(set(view["agent"].keys()), {
            "id", "enabled", "name", "scenario", "role", "goals", "style", "rules",
            "avoid", "auto_learn", "max_items", "playbook",
        })
        self.wb.update_settings({"business": {
            "brand": "新品牌",
            "offer": "A、B",
            "extra": "备注",
        }})
        self.assertEqual(self.cfg.business.brand, "新品牌")
        self.assertEqual(self.cfg.business.products, ["A", "B"])
        self.assertEqual(self.cfg.business.extra, "备注")

        self.assertEqual(view["assist"]["close_action"], "tray")
        self.wb.update_settings({"assist": {"close_action": "exit"}})
        self.assertEqual(self.cfg.assist.close_action, "exit")
        self.assertEqual(self.wb.settings_view()["assist"]["close_action"], "exit")
        self.wb.update_settings({"assist": {"close_action": "bogus"}})
        self.assertEqual(self.cfg.assist.close_action, "exit")

    def test_agent_endpoints(self):
        saved = self.wb.agent_save({
            "agent_id": "agent-1",
            "name": "小虎",
            "role": "推进成交",
            "rules": "不乱承诺",
            "max_items": 3,
        })
        self.assertEqual(saved["agent"]["name"], "小虎")
        self.assertEqual(self.cfg.agent.name, "小虎")
        self.assertEqual(self.cfg.agent.max_items, 3)
        self.assertTrue(Path(self.wb.config_path).exists())

        fed = self.wb.agent_feed({"text": "客户追问折扣时，用打样和备件顶替降价。", "to_knowledge": True})
        self.assertTrue(fed["ok"])
        self.assertGreaterEqual(fed["added"], 1)
        self.assertTrue(fed["items"])
        self.assertTrue(self.orch.store.list_knowledge("approved"))
        self.assertFalse(self.wb.agent_feed({"text": "  "})["ok"])

        added = self.wb.agent_add({"body": "先问收货地区再报运费口径", "topic": "报价"})
        self.assertTrue(added["ok"])
        pid = added["id"]
        self.assertFalse(self.wb.agent_add({"body": ""})["ok"])
        self.assertTrue(self.wb.agent_disable({"id": pid, "status": "disabled"})["ok"])
        self.assertEqual(self.orch.store.playbook_count("disabled"), 1)
        self.assertTrue(self.wb.agent_disable({"id": pid, "status": "active"})["ok"])
        self.assertFalse(self.wb.agent_disable({})["ok"])

    def test_analysis_endpoints(self):
        cid = self._seed()
        missing = self.wb.analysis_view(999999)
        self.assertFalse(missing["ok"])
        self.assertIn("不存在", missing["error"])

        first = self.wb.analysis_view(cid)
        self.assertTrue(first["ok"])
        # 仅打开分析页不自动调用模型生成结论
        self.assertEqual(first["reason"], "not_generated")
        self.assertEqual(first["summary"], "")
        self.assertEqual(first["detail"], {})
        # 上下文包给页面够用即可，完整对话走单独接口
        self.assertNotIn("transcript", first["pack"])
        self.assertNotIn("compressed_head", first["pack"])

        manual = self.wb.analysis_refresh(cid, {"reason": "manual"})
        self.assertTrue(manual["ok"])
        self.assertIn("需求", manual["labels"]["need"])
        self.assertTrue(manual["summary"])
        cached = self.wb.analysis_view(cid)
        self.assertEqual(cached["reason"], "cached")
        self.assertEqual(cached["summary"], manual["summary"])

        refreshed = self.wb.analysis_refresh(cid, {"note": "客户老板姓王，助理只做对接"})
        self.assertTrue(refreshed["ok"])
        self.assertTrue(refreshed["added_note"])
        self.assertEqual(refreshed["reason"], "note")
        self.assertEqual(len(refreshed["notes"]), 1)

        plain = self.wb.analysis_refresh(cid, {"reason": "tick"})
        self.assertFalse(plain["added_note"])
        self.assertEqual(plain["reason"], "tick")
        self.assertEqual(len(plain["notes"]), 1)

        nid = plain["notes"][0]["id"]
        self.assertTrue(self.wb.delete_note(nid)["ok"])
        self.assertFalse(self.wb.delete_note(nid)["ok"])

    def test_post_routes_for_analysis_and_agent(self):
        cid = self._seed()
        status, body = self.wb.handle_post(f"/api/customer/{cid}/notes", {"body": "客户已立项，预算 30 万"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["notes"]), 1)
        status, body = self.wb.handle_post(f"/api/customer/{cid}/notes", {"body": "  "})
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])

        status, body = self.wb.handle_post(f"/api/customer/{cid}/analysis", {"reason": "manual"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertIn("labels", body)

        status, body = self.wb.handle_post("/api/agent/feed", {"text": "客户砍价时先追对比口径。"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        status, body = self.wb.handle_post("/api/agent/settings", {"name": "阿虎"})
        self.assertEqual(status, 200)
        self.assertEqual(body["agent"]["name"], "阿虎")
        self.assertEqual(self.wb.handle_post("/api/不存在的接口", {})[0], 404)

    def test_approved_knowledge_feeds_the_agent(self):
        self.cfg.agent.auto_learn = True
        preview = self.orch.knowledge.preview_text(
            "客户催报价时，先确认数量档位与交期，再给阶梯价，避免一次报死。",
            source="知识库联动", confirm=False, topic="报价",
        )
        kid = preview["ids"][0]
        status, body = self.wb.handle_post(f"/api/knowledge/{kid}/approve", {})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertGreaterEqual(body["learned"], 1)
        self.assertGreaterEqual(self.orch.store.playbook_count("active"), 1)

        before = self.orch.store.playbook_count("active")
        other = self.orch.knowledge.preview_text("第二条待审内容，用于验证关闭开关。", confirm=False)
        self.wb.config.agent.auto_learn = False
        self.wb.handle_post(f"/api/knowledge/{other['ids'][0]}/approve", {})
        self.assertEqual(self.orch.store.playbook_count("active"), before)


if __name__ == "__main__":
    unittest.main()
