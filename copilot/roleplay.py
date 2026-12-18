"""M11 销售陪练：在低风险环境里模拟真实客户，练异议、练推进。

设计要点：
- 场景卡驱动：角色、需求、预算、时间、决策权、常提异议与隐藏信息。
- 模型扮演客户，按难度控制信息释放；模型不可用时退化为规则客户，保证离线可练。
- 评分以对话原话为证据，输出六维得分、亮点/短板与可执行的复训任务。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .config import Config
from .llm.base import LLMError, LLMProvider
from .llm.prompts import (
    ROLEPLAY_CUSTOMER_SYSTEM,
    ROLEPLAY_SCORE_SYSTEM,
    build_roleplay_customer_user,
    build_roleplay_score_user,
)

DIMENSIONS: list[tuple[str, int]] = [
    ("开场破冰", 15),
    ("需求挖掘", 20),
    ("价值呈现", 15),
    ("异议处理", 20),
    ("推进收口", 20),
    ("合规底线", 10),
]

DIFFICULTIES = ["基础", "进阶", "困难"]

from .models import PLAYBOOK_RISK_WORDS as RISK_WORDS
QUESTION_WORDS = ["什么", "多少", "怎么", "为什么", "哪", "谁", "什么时候", "预算", "时间", "数量"]
VALUE_WORDS = ["案例", "效果", "参数", "方案", "对比", "数据", "实测", "解决", "稳定"]
CLOSING_WORDS = ["下一步", "确认", "约", "时间", "发您", "资料", "方案", "明天", "今天", "样品"]
EMPATHY_WORDS = ["理解", "明白", "担心", "顾虑", "确实", "可以", "我们", "建议"]

OBJECTION_KEYWORDS: dict[str, list[str]] = {
    "价格": ["贵", "价格", "便宜", "优惠", "折扣", "报价"],
    "交期": ["交期", "多久", "来不及", "发货", "太慢"],
    "质量/信任": ["质量", "靠谱", "信任", "售后", "保证"],
    "竞品对比": ["别家", "竞品", "同行", "对比", "其他家"],
    "付款条款": ["账期", "预付", "付款", "定金", "月结"],
    "拖延": ["再看看", "考虑", "以后", "暂时不需要"],
}

RETRAINING = {
    "开场破冰": "练习 15 秒自报家门：我是谁 + 为什么找您 + 只问一个问题。",
    "需求挖掘": "用「现状-影响-期望」三问，补齐场景、预算、时间和决策人。",
    "价值呈现": "准备 1 个同行业案例 + 1 组关键参数，用客户语言讲收益。",
    "异议处理": "按「先认同-再澄清-后给证据」三步回应价格与交期异议。",
    "推进收口": "每次对话结束前确认一个具体下一步（时间/资料/样品）。",
    "合规底线": "复训禁用词：保证、最低价、回扣、返点；改用可验证的承诺。",
}

SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "price_squeeze",
        "name": "价格碾压型采购",
        "industry": "化妆品包材",
        "role": "采购经理 刘经理",
        "company": "新锐护肤品牌",
        "need": "5000 个泵头，下月上新",
        "budget": "心理价位 4.5 元/个，最高可接受到 5 元",
        "timeline": "下月 15 日前必须到货",
        "authority": "需老板最终拍板",
        "objections": ["价格", "竞品对比", "交期"],
        "opening": "你们这个泵头怎么卖？我先说，价格太高的就不用发了。",
        "facts": [
            "现有供应商最近一批漏液，质量不稳定",
            "老板只批 5 元以内的单价",
            "竞品报价 4.2 元，但交期要 45 天",
        ],
    },
    {
        "id": "boss_decision",
        "name": "老板拍板型客户",
        "industry": "工业自动化",
        "role": "工厂老板 王总",
        "company": "五金加工厂",
        "need": "上一条自动化产线，替代 6 个工人",
        "budget": "预算 30 万左右，看重回本周期",
        "timeline": "本季度内定下来",
        "authority": "自己拍板",
        "objections": ["价格", "质量/信任", "交期"],
        "opening": "你们这个设备一条线多少钱？别跟我讲太复杂，就说多久能回本。",
        "facts": [
            "现在人工成本每月 5 万，招人越来越难",
            "之前买过便宜设备，坏了没人修",
            "同行已经上了两条线，老板有点着急",
        ],
    },
    {
        "id": "teaser",
        "name": "探路比价型业务员",
        "industry": "LED 照明",
        "role": "外贸业务员 陈小姐",
        "company": "贸易公司",
        "need": "先要报价单拿去比价，暂无明确订单",
        "budget": "未知",
        "timeline": "不明确",
        "authority": "只能收集信息，没有决策权",
        "objections": ["价格", "拖延"],
        "opening": "麻烦发一份报价单给我，我先看看。",
        "facts": [
            "手上有个欧洲客户在询价",
            "自己也不确定客户是否真下单",
            "同时找了 3 家供应商要报价",
        ],
    },
    {
        "id": "technical",
        "name": "技术验证型工程师",
        "industry": "精密零件定制",
        "role": "研发工程师 张工",
        "company": "医疗器械公司",
        "need": "按图纸定制一批不锈钢零件，先打样",
        "budget": "样品费可接受，量产价需核算",
        "timeline": "两周内要样品",
        "authority": "有技术建议权，采购和老板审批",
        "objections": ["质量/信任", "交期"],
        "opening": "我这边有图纸，你们能做吗？精度要求比较高。",
        "facts": [
            "之前打样被两家供应商做废过",
            "量产前需要通过内部质量评审",
            "项目进度很紧，样品最多等两周",
        ],
    },
    {
        "id": "payment_terms",
        "name": "付款条款敏感型财务",
        "industry": "办公耗材",
        "role": "财务兼采购 赵姐",
        "company": "连锁门店",
        "need": "每月稳定采购一批耗材",
        "budget": "单价压得比较死",
        "timeline": "月底前定供应商",
        "authority": "付款条款按公司制度，老板签字",
        "objections": ["付款条款", "价格", "质量/信任"],
        "opening": "你们能接受月结 60 天吗？不能的话我们很难合作。",
        "facts": [
            "公司现金流紧张，能拖一天是一天",
            "之前供应商断货影响过门店营业",
            "只要稳定，长期量不小",
        ],
    },
]


class RoleplayError(Exception):
    """陪练参数或会话状态错误。"""


class RoleplayCoach:
    def __init__(self, config: Config, provider: LLMProvider):
        self.config = config
        self.provider = provider
        self._sessions: dict[str, dict[str, Any]] = {}
        self._seq = 0

    # ---------------- 场景与会话 ----------------
    def scenarios(self) -> list[dict[str, Any]]:
        keys = ("id", "name", "industry", "role", "need", "objections")
        return [{k: s.get(k) for k in keys} for s in SCENARIOS]

    def start(self, scenario_id: str = "", difficulty: str = "基础") -> dict[str, Any]:
        scenario = self._find_scenario(scenario_id)
        if difficulty not in DIFFICULTIES:
            difficulty = "基础"
        self._seq += 1
        session = {
            "id": f"rp{self._seq}",
            "scenario": scenario,
            "difficulty": difficulty,
            "turns": [{"role": "customer", "text": scenario["opening"]}],
            "finished": False,
            "result": None,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        self._sessions[session["id"]] = session
        return self.view(session["id"])

    def reply(self, text: str, session_id: str = "") -> dict[str, Any]:
        session = self._get(session_id)
        if session["finished"]:
            raise RoleplayError("本轮陪练已结束，请开始新的陪练")
        text = (text or "").strip()
        if not text:
            raise RoleplayError("请先输入你的回复")
        session["turns"].append({"role": "sales", "text": text})
        reply, revealed, objection = self._customer_reply(session, text)
        session["turns"].append(
            {"role": "customer", "text": reply, "revealed": revealed, "objection": objection}
        )
        return self.view(session["id"])

    def finish(self, session_id: str = "") -> dict[str, Any]:
        session = self._get(session_id)
        if not session["finished"]:
            session["result"] = self._score(session)
            session["finished"] = True
        return self.view(session["id"])

    def view(self, session_id: str = "") -> dict[str, Any]:
        session = self._get(session_id) if session_id else self._latest()
        scenarios = self.scenarios()
        if not session:
            return {"active": None, "scenarios": scenarios}
        scenario = session["scenario"]
        return {
            "active": {
                "id": session["id"],
                "scenario": {
                    "id": scenario.get("id"),
                    "name": scenario.get("name"),
                    "industry": scenario.get("industry"),
                    "role": scenario.get("role"),
                    "need": scenario.get("need"),
                    "objections": scenario.get("objections"),
                },
                "difficulty": session["difficulty"],
                "turns": session["turns"],
                "finished": session["finished"],
                "result": session["result"],
            },
            "scenarios": scenarios,
        }

    # ---------------- 客户扮演 ----------------
    def _customer_reply(self, session: dict[str, Any], sales_text: str) -> tuple[str, str, str]:
        try:
            data, _tokens = self.provider.complete_json(
                ROLEPLAY_CUSTOMER_SYSTEM,
                build_roleplay_customer_user(session, sales_text),
                max_tokens=220,
                temperature=0.7,
            )
        except LLMError:
            data = {}
        reply = str((data or {}).get("reply") or "").strip()
        if not reply:
            reply = self._fallback_reply(session, sales_text)
        revealed = str((data or {}).get("revealed") or "").strip()
        objection = str((data or {}).get("objection") or "").strip()
        return reply, revealed, objection

    def _fallback_reply(self, session: dict[str, Any], sales_text: str) -> str:
        scenario = session["scenario"]
        facts = scenario.get("facts") or []
        asked = len([t for t in session["turns"] if t.get("role") == "sales"])
        difficult = session["difficulty"] == "困难"
        has = lambda words: any(w in sales_text for w in words)  # noqa: E731
        if has(RISK_WORDS):
            return "你别把话说太满，我最怕这种保证。做不到怎么办？"
        if has(["便宜", "优惠", "价格高", "折扣", "贵"]):
            return "价格还是偏高，别家给我报得更低，你能做到什么价位？"
        if has(["案例", "效果", "客户", "实测"]):
            return "案例可以发我看看，不过我还是要和别家对比一下。"
        if has(["交期", "发货", "什么时候到", "多久"]):
            return "交期能保证吗？我这边时间很紧，拖不起。"
        if "?" in sales_text or "？" in sales_text or has(["吗", "什么", "多少", "怎么", "哪"]):
            if facts and asked % 2 == 1:
                return f"{facts[min(asked // 2, len(facts) - 1)]}。你先说说你们的优势。"
            return "这个我得再确认一下。你先说说你们和别家比有什么优势？"
        if difficult and asked >= 2:
            return "先别急着推方案，你把价格和交期给我一个准话。"
        if has(["下一步", "确认", "约", "方案", "发您", "资料"]):
            return "可以，那你先把方案发我，我看完再回复你。"
        return "嗯，你继续说。"

    # ---------------- 评分 ----------------
    def _score(self, session: dict[str, Any]) -> dict[str, Any]:
        heuristic = self._heuristic_score(session)
        model = self._model_score(session)
        if not model:
            return heuristic
        scores: dict[str, float] = {}
        for name, full in DIMENSIONS:
            raw = model.get(name)
            try:
                value = float(raw)
            except (TypeError, ValueError):
                return heuristic
            scores[name] = max(0.0, min(float(full), value))
        if not scores:
            return heuristic
        total = round(sum(scores.values()), 1)
        return {
            "scores": scores,
            "total": total,
            "level": _level(total),
            "strengths": _as_list(model.get("strengths")) or heuristic["strengths"],
            "improvements": _as_list(model.get("improvements")) or heuristic["improvements"],
            "evidence": _evidence_list(model.get("evidence")) or heuristic["evidence"],
            "retraining": _as_list(model.get("retraining")) or heuristic["retraining"],
        }

    def _model_score(self, session: dict[str, Any]) -> dict[str, Any] | None:
        try:
            data, _tokens = self.provider.complete_json(
                ROLEPLAY_SCORE_SYSTEM,
                build_roleplay_score_user(session),
                max_tokens=900,
                temperature=0.2,
            )
        except LLMError:
            return None
        scores = (data or {}).get("scores")
        if not isinstance(scores, dict) or not scores:
            return None
        result = {name: scores.get(name) for name, _full in DIMENSIONS}
        if any(v is None for v in result.values()):
            return None
        return {
            "scores": result,
            "strengths": (data or {}).get("strengths"),
            "improvements": (data or {}).get("improvements"),
            "evidence": (data or {}).get("evidence"),
            "retraining": (data or {}).get("retraining"),
        }

    def _heuristic_score(self, session: dict[str, Any]) -> dict[str, Any]:
        sales = [t["text"] for t in session["turns"] if t.get("role") == "sales"]
        customer = [t["text"] for t in session["turns"] if t.get("role") == "customer"]
        scenario = session["scenario"]
        scores: dict[str, float] = {}
        evidence: list[dict[str, str]] = []

        first = sales[0] if sales else ""
        if any(w in first for w in ["您好", "你好", "我是", "打扰", "感谢"]):
            scores["开场破冰"] = 15.0
        elif first:
            scores["开场破冰"] = 9.0
        else:
            scores["开场破冰"] = 0.0
        if first:
            evidence.append({"dimension": "开场破冰", "quote": first, "comment": "开场是否自报家门并给出联系理由"})

        q_count = sum(1 for s in sales if "?" in s or "？" in s)
        q_count += sum(1 for s in sales for w in QUESTION_WORDS if w in s)
        scores["需求挖掘"] = float(min(20, 4 * q_count))
        q_quote = next((s for s in sales if "?" in s or "？" in s or any(w in s for w in QUESTION_WORDS)), "")
        if q_quote:
            evidence.append({"dimension": "需求挖掘", "quote": q_quote, "comment": "是否主动追问关键信息"})

        value_count = sum(1 for s in sales for w in VALUE_WORDS if w in s)
        scores["价值呈现"] = float(min(15, 4 * value_count))
        v_quote = next((s for s in sales if any(w in s for w in VALUE_WORDS)), "")
        if v_quote:
            evidence.append({"dimension": "价值呈现", "quote": v_quote, "comment": "是否用案例/参数/方案呈现价值"})

        raised = _raised_objections(customer)
        if raised:
            handled = sum(
                1
                for name in raised
                if any(any(w in s for w in EMPATHY_WORDS) for s in sales[1:])
            )
            scores["异议处理"] = round(20 * handled / len(raised), 1)
        else:
            scores["异议处理"] = 12.0
        o_quote = next((s for s in sales[1:] if any(w in s for w in EMPATHY_WORDS)), "")
        if o_quote:
            evidence.append({"dimension": "异议处理", "quote": o_quote, "comment": "是否先认同再给证据"})

        close_count = sum(1 for s in sales for w in CLOSING_WORDS if w in s)
        scores["推进收口"] = float(min(20, 5 * close_count))
        c_quote = next((s for s in sales if any(w in s for w in CLOSING_WORDS)), "")
        if c_quote:
            evidence.append({"dimension": "推进收口", "quote": c_quote, "comment": "是否给出具体下一步"})

        risk_hits = sum(1 for s in sales for w in RISK_WORDS if w in s)
        scores["合规底线"] = float(max(0, 10 - 5 * risk_hits))
        if risk_hits:
            r_quote = next((s for s in sales if any(w in s for w in RISK_WORDS)), "")
            evidence.append({"dimension": "合规底线", "quote": r_quote, "comment": "出现违规承诺用词"})

        total = round(sum(scores.values()), 1)
        strengths = [
            f"{name}表现稳定" for name, full in DIMENSIONS if scores.get(name, 0) >= full * 0.8
        ]
        improvements = [
            f"{name}还需要加强" for name, full in DIMENSIONS if scores.get(name, 0) < full * 0.6
        ]
        retraining = [
            RETRAINING[name] for name, full in DIMENSIONS if scores.get(name, 0) < full * 0.6
        ]
        if not retraining:
            retraining = ["再做一轮困难难度，专门练习价格与交期异议。"]
        return {
            "scores": scores,
            "total": total,
            "level": _level(total),
            "strengths": strengths or ["完成了整轮陪练"],
            "improvements": improvements or ["整体表现不错，可挑战更高难度"],
            "evidence": evidence[:6],
            "retraining": retraining,
        }

    # ---------------- 工具 ----------------
    def _find_scenario(self, ref: str) -> dict[str, Any]:
        ref = (ref or "").strip()
        if not ref:
            return SCENARIOS[0]
        if ref.isdigit():
            idx = int(ref) - 1
            if 0 <= idx < len(SCENARIOS):
                return SCENARIOS[idx]
        for scenario in SCENARIOS:
            if ref == scenario.get("id") or ref == scenario.get("name"):
                return scenario
        for scenario in SCENARIOS:
            if ref in str(scenario.get("name") or "") or ref in str(scenario.get("industry") or ""):
                return scenario
        raise RoleplayError(f"未找到陪练场景：{ref}")

    def _latest(self) -> dict[str, Any] | None:
        if not self._sessions:
            return None
        return self._sessions[sorted(self._sessions)[-1]]

    def _get(self, session_id: str = "") -> dict[str, Any]:
        if not session_id:
            session = self._latest()
            if not session:
                raise RoleplayError("还没有进行中的陪练，请先选择场景开始")
            return session
        session = self._sessions.get(session_id)
        if not session:
            raise RoleplayError(f"陪练会话不存在：{session_id}")
        return session


def _raised_objections(customer_turns: list[str]) -> list[str]:
    raised: list[str] = []
    for name, words in OBJECTION_KEYWORDS.items():
        if any(any(w in text for w in words) for text in customer_turns):
            raised.append(name)
    return raised


def _level(total: float) -> str:
    if total >= 85:
        return "优秀"
    if total >= 70:
        return "良好"
    if total >= 55:
        return "及格"
    return "待加强"


def _as_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _evidence_list(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        quote = str(item.get("quote") or "").strip()
        if not quote:
            continue
        result.append(
            {
                "dimension": str(item.get("dimension") or "").strip(),
                "quote": quote,
                "comment": str(item.get("comment") or "").strip(),
            }
        )
    return result[:6]
