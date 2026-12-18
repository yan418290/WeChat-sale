"""自定义智能体（Agent Brain）。

两件事：
1. 用户可在「智能体」页配置多个智能体（人设 / 使用场景 / 打法），
   生成话术时按当前会话场景匹配注入对应智能体。
2. 智能体能通过投喂内容自我提升：投喂的长文本由模型蒸馏成一条条可复用打法，
   落到 agent_playbook 表（按 agent_id 隔离）；知识库通过后也可自动学习。
   每次生成话术用 BM25 按当前客户话题挑选最相关的几条，命中的条目 hits 递增，
   越常被采用的打法越靠前，形成正反馈。
"""

from __future__ import annotations

import re
from typing import Any

from .knowledge import BM25Index

# 蒸馏失败时的兜底切分：按换行/句号拆句，保留像「打法」的短句
_FALLBACK_SPLIT = re.compile(r"[\n\r]+|(?<=[。；;！!?？])")
# 投喂原文里明显不是打法的噪声（标题、口水词）
_NOISE_RE = re.compile(
    r"^(注[:：]|备注[:：]?|以上|谢谢|好的|收到|哈哈+|嗯+|哦+|ok|okay|\d+[)）.、])",
    re.IGNORECASE,
)


class AgentBrain:
    def __init__(self, store: Any, config: Any, provider: Any = None):
        self.store = store
        self.config = config
        self.llm = provider

    # ---------------- 配置 ----------------
    def agents(self) -> list[Any]:
        fn = getattr(self.config, "ensure_agents", None)
        if callable(fn):
            return fn()
        base = getattr(self.config, "agent", None)
        return [base] if base is not None else []

    def get_agent(self, agent_id: str = "") -> Any:
        agents = self.agents()
        if agent_id:
            for a in agents:
                if str(getattr(a, "id", "")) == agent_id:
                    return a
        return agents[0]

    @property
    def agent(self) -> Any:
        return self.agents()[0]

    def profile(self, agent_id: str = "") -> dict[str, Any]:
        a = self.get_agent(agent_id)
        return {
            "id": str(getattr(a, "id", "") or "agent-1"),
            "enabled": bool(a.enabled),
            "name": a.name or "销冠助理",
            "scenario": (getattr(a, "scenario", "") or "通用").strip() or "通用",
            "role": a.role or "",
            "goals": a.goals or "",
            "style": a.style or "",
            "rules": a.rules or "",
            "avoid": a.avoid or "",
            "auto_learn": bool(a.auto_learn),
            "max_items": int(a.max_items or 6),
            "playbook": self.store.playbook_count("active", a.id),
        }

    def profiles(self) -> list[dict[str, Any]]:
        return [self.profile(a.id) for a in self.agents()]

    # ---------------- 打法库 ----------------
    def items(
        self, status: str = "active", limit: int = 200, agent_id: str = ""
    ) -> list[dict[str, Any]]:
        return self.store.list_playbook(status, limit, agent_id=agent_id)

    def add(
        self,
        body: str,
        kind: str = "rule",
        topic: str = "",
        source: str = "manual",
        agent_id: str = "",
    ) -> int:
        target = self.get_agent(agent_id).id
        return self.store.add_playbook(
            body, kind=kind, topic=topic, source=source, agent_id=target
        )

    def disable(self, item_id: int, status: str = "disabled") -> bool:
        return self.store.set_playbook_status(
            item_id, status if status in ("active", "disabled") else "disabled"
        )

    def stats(self, agent_id: str = "") -> dict[str, Any]:
        return {
            "profile": self.profile(agent_id),
            "items": self.items("active", 200, agent_id=agent_id),
            "disabled": self.items("disabled", 50, agent_id=agent_id),
        }

    # ---------------- 投喂学习 ----------------
    def feed(self, text: str, source: str = "manual", agent_id: str = "") -> dict[str, Any]:
        """把一段经验文本蒸馏成可复用打法条目（按 agent_id 隔离）。"""
        raw = (text or "").strip()
        if len(raw) < 4:
            return {"added": 0, "points": [], "error": "投喂内容太短，至少写一句话"}
        target = self.get_agent(agent_id).id
        points = self._distill(raw) or self._fallback_points(raw)
        added: list[dict[str, Any]] = []
        for p in points:
            body = str(p.get("body") or "").strip()
            if len(body) < 4:
                continue
            item_id = self.store.add_playbook(
                body,
                kind=str(p.get("kind") or "rule")[:16],
                topic=str(p.get("topic") or "")[:20],
                source=source[:32],
                agent_id=target,
            )
            if item_id:
                added.append({"id": item_id, "body": body, "kind": p.get("kind") or "rule",
                              "topic": p.get("topic") or ""})
        return {
            "added": len(added),
            "points": added,
            "proposed": len(points),
            "agent_id": target,
        }

    def learn_from_knowledge(
        self,
        body: str,
        topic: str = "",
        source: str = "knowledge",
        agent_id: str = "",
    ) -> int:
        """知识库通过项 → 自动沉淀为打法（在通过审核时调用）。"""
        if not agent_id:
            candidates = [a for a in self.agents() if a.enabled and a.auto_learn]
            if not candidates:
                return 0
            agent_id = candidates[0].id
        target = self.get_agent(agent_id).id
        result = self.feed(body, source=source, agent_id=target)
        if not result.get("added") and body and topic:
            self.store.add_playbook(
                body, kind="fact", topic=topic, source=source, agent_id=target
            )
            return 1
        return int(result.get("added") or 0)

    def _distill(self, text: str) -> list[dict[str, Any]]:
        if self.llm is None:
            return []
        try:
            data, _ = self.llm.complete_json(
                LEARN_SYSTEM,
                text[:6000],
                model=self.config.models.writer_model,
                max_tokens=900,
                temperature=0.3,
            )
        except Exception:
            return []
        points = data.get("points") if isinstance(data, dict) else None
        if not isinstance(points, list):
            return []
        out = []
        for p in points:
            if isinstance(p, str):
                out.append({"body": p, "kind": "rule", "topic": ""})
            elif isinstance(p, dict) and p.get("body"):
                out.append(p)
        return out

    def _fallback_points(self, text: str) -> list[dict[str, Any]]:
        seen: set[str] = set()
        points: list[dict[str, Any]] = []
        for chunk in _FALLBACK_SPLIT.split(text):
            body = re.sub(r"\s+", " ", chunk or "").strip(" -·—\t")
            if len(body) < 6 or len(body) > 160 or _NOISE_RE.match(body):
                continue
            key = body.lower()
            if key in seen:
                continue
            seen.add(key)
            points.append({"body": body, "kind": "rule", "topic": ""})
            if len(points) >= 12:
                break
        return points

    # ---------------- 注入提示词 ----------------
    @staticmethod
    def _scene_match(agent: Any, scene: str) -> bool:
        scenario = (getattr(agent, "scenario", "") or "通用").strip()
        if not scenario or scenario == "通用":
            return True
        if not scene:
            return False
        tokens = [t for t in re.split(r"[/、,，\s]+", scenario) if t]
        return any(t and t in scene for t in tokens) or scenario in scene

    def digest(self, query: str, limit: int = 0, scene: str = "") -> str:
        """生成话术时按场景注入智能体设定 + 各自最相关打法。"""
        enabled = [a for a in self.agents() if a.enabled]
        if not enabled:
            return ""
        scene = (scene or "").strip()
        matched = [a for a in enabled if self._scene_match(a, scene)]
        if not matched:
            matched = enabled
        blocks: list[str] = []
        for a in matched[:3]:
            cap = int(limit or getattr(a, "max_items", 6) or 6)
            scenario = (getattr(a, "scenario", "") or "通用").strip() or "通用"
            header = f"【自定义智能体：{a.name or '销冠助理'}】"
            if scenario != "通用":
                header += f"（适用场景：{scenario}）"
            lines: list[str] = [header]
            for label, value in (
                ("角色定位", a.role),
                ("目标", a.goals),
                ("语气风格", a.style),
                ("打法铁律", a.rules),
                ("禁忌", a.avoid),
            ):
                if str(value or "").strip():
                    lines.append(f"- {label}：{str(value).strip()[:300]}")
            picked = self.select(query, cap, agent_id=a.id)
            if picked:
                total = self.store.playbook_count("active", a.id)
                lines.append(f"- 已沉淀打法（共 {total} 条，本次按话题命中）：")
                for item in picked:
                    topic = f"[{item['topic']}] " if item.get("topic") else ""
                    lines.append(f"  · {topic}{str(item['body'])[:200]}")
                self.store.touch_playbook([int(i["id"]) for i in picked])
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    def select(
        self, query: str, limit: int = 6, agent_id: str = ""
    ) -> list[dict[str, Any]]:
        docs = [
            d
            for d in self.store.list_playbook("active", 300, agent_id=agent_id)
            if str(d.get("body") or "").strip()
        ]
        if not docs:
            return []
        query = (query or "").strip()
        if not query:
            return docs[:limit]
        hits = BM25Index(docs).search(query, limit)
        if hits:
            return hits
        # 冷启动或话题不匹配时，仍给出最常被采用的几条，避免智能体完全不上场
        return docs[:limit]


LEARN_SYSTEM = """你是销售打法的沉淀器。用户会投喂一段经验、案例、话术或资料，
你要把它压缩成若干条「以后写话术能直接照着做」的打法要点。

要求：
1. 每条只讲一件事，独立可用，不超过 80 字；
2. 保留可操作的动作与条件（什么情况→怎么做→为什么有效），删掉背景铺垫和空话；
3. 带数字、带话术原句、带禁忌的优先保留；
4. kind 取 rule（打法）/ snippet（可复用话术片段）/ fact（客户事实或业务参数）；
5. topic 用 2-6 字归类，如 价格异议、催单、选型、账期、案例背书；
6. 原文没有可沉淀内容时返回 {"points": []}，不要编造。

只输出 JSON：{"points": [{"kind": "rule", "topic": "价格异议", "body": "..."}]}"""
