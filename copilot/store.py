"""编排层本地状态库（SQLite）。

这里是「会话实时状态」的权威源：防抖缓冲、会话温度/阶段、待确认队列、
信号幂等记录、触达计数、发送队列与审计日志。客户主数据与长期对话在 narad。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Iterable

from .chatscan import message_key, normalize_body

JSON_FIELDS = {
    "objections",
    "gaps",
    "four_questions",
    "decision_chain",
    "last_quote",
    "data",
}

# 默认客户来源字典：名称 + 特点备注，用户可自主增删改
DEFAULT_CUSTOMER_SOURCES = (
    {
        "name": "广告投放",
        "note": "来自信息流/搜索/信息流广告等付费投放，客户对价格敏感度较高，需快速建立信任并给出明确报价区间。",
    },
    {
        "name": "SEO",
        "note": "通过搜索引擎自然排名主动搜索而来，意图明确、决策周期短，可直接进入需求确认。",
    },
    {
        "name": "转介绍",
        "note": "老客户或朋友推荐，天然信任度高、成交转化快，注意维护推荐人关系。",
    },
    {
        "name": "自然咨询",
        "note": "主动上门或在线咨询，需求真实，需快速响应并留资。",
    },
    {
        "name": "社群/内容",
        "note": "来自社群、公众号、短视频等内容渠道，认知较浅，需先培育再推进。",
    },
    {"name": "其他", "note": "未归类来源，后续可补充备注。"},
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS flags (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customer_map (
    channel TEXT NOT NULL,
    account TEXT NOT NULL DEFAULT '',
    customer_key TEXT NOT NULL,
    customer_id INTEGER NOT NULL,
    display_name TEXT,
    confirmed INTEGER NOT NULL DEFAULT 0,
    match_basis TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (channel, account, customer_key)
);

CREATE TABLE IF NOT EXISTS sessions (
    customer_id INTEGER PRIMARY KEY,
    channel TEXT NOT NULL,
    account TEXT NOT NULL DEFAULT '',
    customer_key TEXT NOT NULL,
    display_name TEXT,
    product_id TEXT,
    stage TEXT,
    temperature REAL NOT NULL DEFAULT 10,
    mode TEXT NOT NULL DEFAULT 'nurture',
    intent TEXT,
    confidence TEXT,
    pending_human INTEGER NOT NULL DEFAULT 0,
    takeover INTEGER NOT NULL DEFAULT 0,
    won INTEGER NOT NULL DEFAULT 0,
    lost INTEGER NOT NULL DEFAULT 0,
    deal_amount REAL NOT NULL DEFAULT 0,
    deal_date TEXT,
    lost_reason TEXT,
    script_variant TEXT,
    customer_source TEXT NOT NULL DEFAULT '',
    followup_count INTEGER NOT NULL DEFAULT 0,
    last_followup_reason TEXT,
    last_inbound_at TEXT,
    last_outbound_at TEXT,
    last_contact_at TEXT,
    temp_updated_at TEXT,
    next_followup TEXT,
    action_type TEXT,
    objectives_json TEXT,
    gaps_json TEXT,
    four_questions_json TEXT,
    decision_chain_json TEXT,
    last_quote_json TEXT,
    data_json TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    channel TEXT NOT NULL,
    account TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL,
    msg_type TEXT NOT NULL DEFAULT 'text',
    body TEXT NOT NULL,
    sender TEXT NOT NULL DEFAULT '',
    source_id TEXT NOT NULL DEFAULT '',
    meta TEXT,
    processed INTEGER NOT NULL DEFAULT 0,
    occurred_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_customer ON messages(customer_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_processed ON messages(processed, id);

CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    signal_type TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    delta REAL NOT NULL DEFAULT 0,
    dedupe_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    trigger TEXT,
    prompt_version TEXT,
    raw_json TEXT,
    stage TEXT,
    intent TEXT,
    temperature REAL,
    mode TEXT,
    action_type TEXT,
    script_variant TEXT,
    guard_decision TEXT,
    guard_reasons TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outcomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    result TEXT NOT NULL,
    amount REAL NOT NULL DEFAULT 0,
    deal_date TEXT,
    reason TEXT,
    channel TEXT,
    script_variant TEXT,
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_outcomes_result ON outcomes(result, created_at);

CREATE TABLE IF NOT EXISTS pending (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    channel TEXT NOT NULL,
    customer_name TEXT,
    customer_message TEXT,
    ai_reply TEXT,
    variants_json TEXT,
    advice_json TEXT,
    guard_decision TEXT,
    reasons TEXT,
    confidence TEXT,
    priority TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by TEXT,
    resolution_note TEXT
);
CREATE INDEX IF NOT EXISTS idx_pending_status ON pending(status, id);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    due_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    UNIQUE(customer_id, kind, due_at)
);

CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER,
    day TEXT NOT NULL,
    calls INTEGER NOT NULL DEFAULT 0,
    tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT '',
    account TEXT NOT NULL DEFAULT '',
    customer_key TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '历史导入',
    customer_source TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    messages INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS extract_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL,
    account TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'full',
    status TEXT NOT NULL DEFAULT 'running',
    conversations INTEGER NOT NULL DEFAULT 0,
    messages INTEGER NOT NULL DEFAULT 0,
    new_messages INTEGER NOT NULL DEFAULT 0,
    new_customers INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS knowledge (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '其他',
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'ai',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_knowledge_status ON knowledge(status, id);
CREATE INDEX IF NOT EXISTS idx_knowledge_hash ON knowledge(content_hash);

CREATE TABLE IF NOT EXISTS customer_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'info',
    body TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_customer ON customer_notes(customer_id, id);

CREATE TABLE IF NOT EXISTS customer_analysis (
    customer_id INTEGER PRIMARY KEY,
    summary TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '{}',
    messages INTEGER NOT NULL DEFAULT 0,
    notes INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS agent_playbook (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL DEFAULT 'default',
    kind TEXT NOT NULL DEFAULT 'rule',
    topic TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    content_hash TEXT NOT NULL DEFAULT '',
    hits INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _synchronized(func):
    """HTTP 工作台与后台巡检在不同线程共用一条连接：公共方法串行执行，避免事务交叉。"""
    @wraps(func)
    def inner(self, *args, **kwargs):
        with self._lock:
            return func(self, *args, **kwargs)
    return inner


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # HTTP 工作台与后台巡检在不同线程访问同一连接，需关闭线程归属检查
        self.conn = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """为已有本地库补齐新增列（SQLite 不支持 ADD COLUMN IF NOT EXISTS）。"""
        wanted = {
            "sessions": {
                "lost": "INTEGER NOT NULL DEFAULT 0",
                "deal_amount": "REAL NOT NULL DEFAULT 0",
                "deal_date": "TEXT",
                "lost_reason": "TEXT",
                "script_variant": "TEXT",
                "customer_source": "TEXT NOT NULL DEFAULT ''",
                "account": "TEXT NOT NULL DEFAULT ''",
            },
            "imports": {
                "customer_source": "TEXT NOT NULL DEFAULT ''",
                "account": "TEXT NOT NULL DEFAULT ''",
            },
            "knowledge": {"origin": "TEXT NOT NULL DEFAULT 'ai'"},
            "agent_playbook": {"agent_id": "TEXT NOT NULL DEFAULT 'default'"},
            "decisions": {"script_variant": "TEXT"},
            "pending": {"advice_json": "TEXT"},
            "messages": {
                "sender": "TEXT NOT NULL DEFAULT ''",
                "account": "TEXT NOT NULL DEFAULT ''",
                "source_id": "TEXT NOT NULL DEFAULT ''",
            },
            "customer_map": {
                "match_basis": "TEXT NOT NULL DEFAULT ''",
                "last_seen_at": "TEXT",
                "account": "TEXT NOT NULL DEFAULT ''",
            },
        }
        for table, columns in wanted.items():
            existing = {
                r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()
            }
            for column, ddl in columns.items():
                if column not in existing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        # 账号标签纳入客户映射主键：旧库 (channel, customer_key) 迁移为 (channel, account, customer_key)
        map_info = self.conn.execute("PRAGMA table_info(customer_map)").fetchall()
        account_pk = next((r["pk"] for r in map_info if r["name"] == "account"), 0)
        if not account_pk:
            self.conn.executescript(
                """
                DROP TABLE IF EXISTS customer_map_old;
                ALTER TABLE customer_map RENAME TO customer_map_old;
                CREATE TABLE customer_map (
                    channel TEXT NOT NULL,
                    account TEXT NOT NULL DEFAULT '',
                    customer_key TEXT NOT NULL,
                    customer_id INTEGER NOT NULL,
                    display_name TEXT,
                    confirmed INTEGER NOT NULL DEFAULT 0,
                    match_basis TEXT NOT NULL DEFAULT '',
                    last_seen_at TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (channel, account, customer_key)
                );
                INSERT INTO customer_map(channel, account, customer_key, customer_id, display_name,
                    confirmed, match_basis, last_seen_at, updated_at)
                SELECT channel, '', customer_key, customer_id, display_name,
                    confirmed, match_basis, last_seen_at, updated_at FROM customer_map_old;
                DROP TABLE customer_map_old;
                CREATE INDEX IF NOT EXISTS idx_sessions_account ON sessions(account);
                CREATE INDEX IF NOT EXISTS idx_messages_source ON messages(customer_id, source_id);
                """
            )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_account ON sessions(account)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_source ON messages(customer_id, source_id)"
        )
        # 人工改写记录（AD 差异回流）：记录 AI 原稿与人工最终发送稿的差异
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS edit_diffs ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "customer_id INTEGER NOT NULL,"
            "variant TEXT NOT NULL DEFAULT '',"
            "ai_text TEXT NOT NULL DEFAULT '',"
            "final_text TEXT NOT NULL DEFAULT '',"
            "ratio REAL NOT NULL DEFAULT 0,"
            "created_at TEXT NOT NULL)"
        )
        # 多条打法库：唯一键从全局 hash 改为 (agent_id, hash)，支持不同智能体沉淀同一条打法
        self.conn.execute("DROP INDEX IF EXISTS idx_playbook_hash")
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_playbook_agent_hash "
            "ON agent_playbook(agent_id, content_hash)"
        )
        # 待人工确认对同一客户只保留最新一条：历史遗留的重复 pending 合并掉
        self.conn.execute(
            "UPDATE pending SET status='merged', resolved_at=COALESCE(resolved_at, ?), "
            "resolved_by=COALESCE(resolved_by, 'system'), "
            "resolution_note=COALESCE(resolution_note, '同客户重复待确认已合并') "
            "WHERE status='pending' AND id NOT IN ("
            "SELECT MAX(id) FROM pending WHERE status='pending' GROUP BY customer_id)",
            (_now_iso(),),
        )

    def close(self) -> None:
        self.conn.close()

    # ---------------- flags ----------------
    def set_flag(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO flags(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )
        self.conn.commit()

    def get_flag(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM flags WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    # ---------------- 客户来源字典 ----------------
    def list_customer_sources(self) -> list[dict[str, str]]:
        data = self.get_flag("customer_sources")
        if not isinstance(data, list) or not data:
            data = [dict(item) for item in DEFAULT_CUSTOMER_SOURCES]
            self.set_flag("customer_sources", data)
        out: list[dict[str, str]] = []
        for item in data:
            if isinstance(item, str) and item.strip():
                out.append({"name": item.strip(), "note": ""})
            elif isinstance(item, dict) and str(item.get("name") or "").strip():
                out.append(
                    {
                        "name": str(item["name"]).strip(),
                        "note": str(item.get("note") or "").strip(),
                    }
                )
        return out

    def save_customer_source(
        self, name: str, note: str = "", old_name: str = ""
    ) -> list[dict[str, str]]:
        name = (name or "").strip()
        if not name:
            raise ValueError("缺少来源名称")
        old_name = (old_name or "").strip()
        items = [x for x in self.list_customer_sources() if not (old_name and x["name"] == old_name and old_name != name)]
        existing = next((x for x in items if x["name"] == name), None)
        if existing:
            existing["note"] = (note or "").strip()
        else:
            items.append({"name": name, "note": (note or "").strip()})
        if old_name and old_name != name:
            self.conn.execute(
                "UPDATE sessions SET customer_source=? WHERE customer_source=?",
                (name, old_name),
            )
            self.conn.execute(
                "UPDATE imports SET customer_source=? WHERE customer_source=?",
                (name, old_name),
            )
            self.conn.commit()
        self.set_flag("customer_sources", items)
        return items

    def delete_customer_source(self, name: str) -> list[dict[str, str]]:
        name = (name or "").strip()
        items = [x for x in self.list_customer_sources() if x["name"] != name]
        self.set_flag("customer_sources", items)
        return items

    # ---------------- 客户映射 ----------------
    def get_mapping(
        self, channel: str, customer_key: str, account: str = ""
    ) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM customer_map WHERE channel=? AND account=? AND customer_key=?",
            (channel, account or "", customer_key),
        ).fetchone()
        return dict(row) if row else None

    def get_mapping_by_id(self, customer_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM customer_map WHERE customer_id=? ORDER BY updated_at DESC LIMIT 1",
            (customer_id,),
        ).fetchone()
        return dict(row) if row else None

    def upsert_mapping(
        self,
        channel: str,
        customer_key: str,
        customer_id: int,
        display_name: str = "",
        confirmed: bool = False,
        now: datetime | None = None,
        match_basis: str = "",
        account: str = "",
    ) -> None:
        ts = _now_iso(now)
        self.conn.execute(
            "INSERT INTO customer_map(channel, account, customer_key, customer_id, display_name, "
            "confirmed, match_basis, last_seen_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(channel, account, customer_key) DO UPDATE SET "
            "customer_id=excluded.customer_id, display_name=excluded.display_name, "
            "confirmed=excluded.confirmed, "
            "match_basis=CASE WHEN excluded.match_basis<>'' THEN excluded.match_basis "
            "ELSE customer_map.match_basis END, "
            "last_seen_at=excluded.last_seen_at, updated_at=excluded.updated_at",
            (
                channel,
                account or "",
                customer_key,
                customer_id,
                display_name,
                int(confirmed),
                match_basis,
                ts,
                ts,
            ),
        )
        self.conn.commit()

    def touch_mapping(
        self,
        channel: str,
        customer_key: str,
        now: datetime | None = None,
        account: str = "",
    ) -> None:
        self.conn.execute(
            "UPDATE customer_map SET last_seen_at=?, updated_at=? "
            "WHERE channel=? AND account=? AND customer_key=?",
            (_now_iso(now), _now_iso(now), channel, account or "", customer_key),
        )
        self.conn.commit()

    # ---------------- 会话 ----------------
    def merge_customers(
        self, source_id: int, target_id: int, now: datetime | None = None
    ) -> bool:
        """把 source 客户合并进 target：迁移子表、融合会话状态、删除 source 会话。"""
        source_id, target_id = int(source_id), int(target_id)
        if source_id == target_id:
            return False
        src = self.get_session(source_id)
        tgt = self.get_session(target_id)
        if not src or not tgt:
            return False

        for table in ("messages", "signals", "decisions", "outcomes", "pending", "usage"):
            self.conn.execute(
                f"UPDATE {table} SET customer_id=? WHERE customer_id=?",
                (target_id, source_id),
            )
        self.conn.execute(
            "INSERT OR IGNORE INTO tasks(customer_id, kind, title, due_at, status, created_at) "
            "SELECT ?, kind, title, due_at, status, created_at FROM tasks WHERE customer_id=?",
            (target_id, source_id),
        )
        self.conn.execute("DELETE FROM tasks WHERE customer_id=?", (source_id,))
        self.conn.execute(
            "UPDATE customer_map SET customer_id=?, updated_at=? WHERE customer_id=?",
            (target_id, _now_iso(now), source_id),
        )

        objections = list(dict.fromkeys((tgt.get("objections") or []) + (src.get("objections") or [])))
        four_questions = dict(src.get("four_questions") or {})
        four_questions.update(tgt.get("four_questions") or {})
        data = dict(src.get("data") or {})
        data.update(tgt.get("data") or {})
        src_updated = str(src.get("updated_at") or "")
        tgt_updated = str(tgt.get("updated_at") or "")
        stage = str(tgt.get("stage") or "")
        if src_updated > tgt_updated and src.get("stage"):
            stage = str(src.get("stage"))
        self.conn.execute(
            "UPDATE sessions SET display_name=?, stage=?, temperature=?, mode=?, "
            "objections=?, four_questions=?, data=?, won=?, lost=?, deal_amount=?, "
            "deal_date=?, lost_reason=?, followup_count=?, next_followup=?, updated_at=? "
            "WHERE customer_id=?",
            (
                tgt.get("display_name") or src.get("display_name") or "",
                stage,
                max(float(src.get("temperature") or 0), float(tgt.get("temperature") or 0)),
                tgt.get("mode") or src.get("mode") or "nurture",
                json.dumps(objections, ensure_ascii=False),
                json.dumps(four_questions, ensure_ascii=False),
                json.dumps(data, ensure_ascii=False),
                int(bool(src.get("won")) or bool(tgt.get("won"))),
                int(bool(src.get("lost")) or bool(tgt.get("lost"))),
                float(tgt.get("deal_amount") or 0) or float(src.get("deal_amount") or 0),
                tgt.get("deal_date") or src.get("deal_date") or "",
                tgt.get("lost_reason") or src.get("lost_reason") or "",
                max(int(src.get("followup_count") or 0), int(tgt.get("followup_count") or 0)),
                tgt.get("next_followup") or src.get("next_followup"),
                _now_iso(now),
                target_id,
            ),
        )
        self.conn.execute("DELETE FROM sessions WHERE customer_id=?", (source_id,))
        self.conn.commit()
        return True

    def ensure_session(
        self,
        customer_id: int,
        channel: str,
        customer_key: str,
        display_name: str = "",
        now: datetime | None = None,
        account: str = "",
    ) -> dict[str, Any]:
        ts = _now_iso(now)
        # 话术 A/B：按客户轮流分配，保证同一客户始终同一版本
        variant = "A" if customer_id % 2 == 0 else "B"
        self.conn.execute(
            "INSERT OR IGNORE INTO sessions(customer_id, channel, account, customer_key, "
            "display_name, stage, temperature, mode, script_variant, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                customer_id, channel, account or "", customer_key, display_name,
                "新客接入", 10.0, "nurture", variant, ts,
            ),
        )
        if account:
            self.conn.execute(
                "UPDATE sessions SET account=? WHERE customer_id=? AND account<>?",
                (account, customer_id, account),
            )
        self.conn.commit()
        session = self.get_session(customer_id)
        assert session is not None
        return session

    def get_session(self, customer_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM sessions WHERE customer_id=?", (customer_id,)
        ).fetchone()
        if not row:
            return None
        s = dict(row)
        s["objections"] = _loads(s.pop("objectives_json", None), [])
        s["gaps"] = _loads(s.pop("gaps_json", None), [])
        s["four_questions"] = _loads(s.pop("four_questions_json", None), {})
        s["decision_chain"] = _loads(s.pop("decision_chain_json", None), {})
        s["last_quote"] = _loads(s.pop("last_quote_json", None), {})
        s["data"] = _loads(s.pop("data_json", None), {})
        return s

    def update_session(self, customer_id: int, now: datetime | None = None, **fields: Any) -> None:
        column_map = {
            "objections": "objectives_json",
            "gaps": "gaps_json",
            "four_questions": "four_questions_json",
            "decision_chain": "decision_chain_json",
            "last_quote": "last_quote_json",
            "data": "data_json",
        }
        allowed = {
            "channel", "account", "customer_key", "display_name", "product_id", "stage", "temperature",
            "mode", "intent", "confidence", "pending_human", "takeover", "won", "lost",
            "deal_amount", "deal_date", "lost_reason", "script_variant",
            "customer_source",
            "followup_count", "last_followup_reason", "last_inbound_at",
            "last_outbound_at", "last_contact_at", "temp_updated_at", "next_followup",
            "action_type", "objections", "gaps", "four_questions", "decision_chain",
            "last_quote", "data",
        }
        sets: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                raise KeyError(f"unknown session field: {key}")
            if key in JSON_FIELDS:
                col = column_map[key]
                val = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, datetime):
                col, val = key, value.isoformat(timespec="seconds")
            elif isinstance(value, bool):
                col, val = key, int(value)
            else:
                col, val = key, value
            sets.append(f"{col}=?")
            values.append(val)
        sets.append("updated_at=?")
        values.append(_now_iso(now))
        values.append(customer_id)
        self.conn.execute(f"UPDATE sessions SET {', '.join(sets)} WHERE customer_id=?", values)
        self.conn.commit()

    def list_sessions(self, include_won: bool = False) -> list[dict[str, Any]]:
        where = "" if include_won else "WHERE won=0"
        rows = self.conn.execute(
            f"SELECT customer_id FROM sessions {where} ORDER BY updated_at DESC"
        ).fetchall()
        out = []
        for r in rows:
            s = self.get_session(r["customer_id"])
            if s:
                out.append(s)
        return out

    def message_counts(self) -> dict[int, int]:
        """每个客户的消息条数，供工作台列表一次取回。"""
        rows = self.conn.execute(
            "SELECT customer_id, COUNT(*) AS n FROM messages GROUP BY customer_id"
        ).fetchall()
        return {int(r["customer_id"]): int(r["n"]) for r in rows}

    # ---------------- 消息 ----------------
    def add_message(
        self,
        customer_id: int,
        channel: str,
        direction: str,
        body: str,
        msg_type: str = "text",
        meta: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
        processed: bool = True,
        now: datetime | None = None,
        sender: str = "",
        account: str = "",
        source_id: str = "",
    ) -> int:
        ts = _now_iso(occurred_at or now)
        cur = self.conn.execute(
            "INSERT INTO messages(customer_id, channel, account, direction, msg_type, body, "
            "sender, source_id, meta, processed, occurred_at, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                customer_id, channel, account or "", direction, msg_type, body,
                normalize_body(sender), source_id or "",
                json.dumps(meta or {}, ensure_ascii=False), int(processed), ts, _now_iso(now),
            ),
        )
        self.conn.commit()
        if direction == "inbound":
            self.conn.execute(
                "UPDATE sessions SET last_inbound_at=?, updated_at=? WHERE customer_id=?",
                (ts, _now_iso(now), customer_id),
            )
        else:
            self.conn.execute(
                "UPDATE sessions SET last_outbound_at=?, last_contact_at=?, updated_at=? WHERE customer_id=?",
                (ts, ts, _now_iso(now), customer_id),
            )
        self.conn.commit()
        return int(cur.lastrowid)

    def import_extracted_messages(
        self,
        customer_id: int,
        channel: str,
        account: str,
        rows: list[dict[str, Any]],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """批量写入一键导入的历史消息（单事务）：按 source_id 幂等去重。

        rows 已由提取层规范化：direction / body / msg_type / occurred_at /
        source_id / sender / meta；调用前按发生时间升序排列。写入的消息标记
        processed=1，只作历史上下文，不触发自动话术队列。
        """
        ts_now = _now_iso(now)
        inserted = 0
        skipped = 0
        latest_in: str | None = None
        latest_out: str | None = None
        latest_any: str | None = None
        existing: set[str] = set()
        for row in self.conn.execute(
            "SELECT source_id FROM messages WHERE customer_id=? AND source_id<>''",
            (int(customer_id),),
        ).fetchall():
            existing.add(str(row["source_id"]))
        with self.conn:
            for item in rows:
                source_id = str(item.get("source_id") or "")
                if source_id and source_id in existing:
                    skipped += 1
                    continue
                occurred = item.get("occurred_at")
                if isinstance(occurred, datetime):
                    occurred_iso = occurred.isoformat(timespec="seconds")
                else:
                    occurred_iso = str(occurred or ts_now)
                meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
                if not source_id:
                    digest = hashlib.sha1(
                        f"{item.get('direction')}|{occurred_iso}|{item.get('body')}".encode(
                            "utf-8", "replace"
                        )
                    ).hexdigest()[:20]
                    source_id = f"generated:{digest}"
                if source_id in existing:
                    skipped += 1
                    continue
                existing.add(source_id)
                self.conn.execute(
                    "INSERT INTO messages(customer_id, channel, account, direction, msg_type, "
                    "body, sender, source_id, meta, processed, occurred_at, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        int(customer_id),
                        channel,
                        account or "",
                        str(item.get("direction") or "inbound"),
                        str(item.get("msg_type") or "text"),
                        str(item.get("body") or ""),
                        normalize_body(str(item.get("sender") or "")),
                        source_id,
                        json.dumps(meta, ensure_ascii=False),
                        1,
                        occurred_iso,
                        ts_now,
                    ),
                )
                inserted += 1
                if occurred_iso > (latest_any or ""):
                    latest_any = occurred_iso
                if str(item.get("direction") or "inbound") == "inbound":
                    if occurred_iso > (latest_in or ""):
                        latest_in = occurred_iso
                elif occurred_iso > (latest_out or ""):
                    latest_out = occurred_iso
            if inserted:
                session = self.get_session(int(customer_id)) or {}
                cur_in = str(session.get("last_inbound_at") or "")
                cur_out = str(session.get("last_outbound_at") or "")
                new_in = max([x for x in (cur_in, latest_in or "") if x], default="") or None
                new_out = max([x for x in (cur_out, latest_out or "") if x], default="") or None
                self.conn.execute(
                    "UPDATE sessions SET last_inbound_at=?, last_outbound_at=?, "
                    "last_contact_at=?, updated_at=? WHERE customer_id=?",
                    (new_in, new_out, new_out, ts_now, int(customer_id)),
                )
        return {
            "inserted": inserted,
            "skipped": skipped,
            "latest_at": latest_any or "",
            "latest_inbound_at": latest_in or "",
            "latest_outbound_at": latest_out or "",
        }

    def recent_messages(
        self, customer_id: int, limit: int = 10, since: datetime | None = None
    ) -> list[dict[str, Any]]:
        """按时间先后返回最近的消息；给定 since 时只取该时刻之后的。"""
        sql = "SELECT * FROM messages WHERE customer_id=?"
        params: list[Any] = [customer_id]
        if since is not None:
            sql += " AND occurred_at>=?"
            params.append(since.isoformat(timespec="seconds"))
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        rows = self.conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def message_key_counts(
        self, customer_id: int, since: datetime | None = None, limit: int = 80
    ) -> dict[str, int]:
        """已入库消息按「方向+正文」计数，供整屏采集时比对取增量。

        整屏采集会重复带回上一屏的老消息，逐条比对全量历史代价高；
        同一会话里完全相同的文本本就少见，用计数封顶即可判重。
        只看最近一段（since 或最近 limit 条）：客户隔天再说一句「好的」，
        不能被上周那句「好的」当成旧消息吞掉。
        """
        counts: dict[str, int] = {}
        rows = self.recent_messages(customer_id, limit=limit, since=since)
        for row in rows:
            key = message_key(row["direction"], row["body"])
            counts[key] = counts.get(key, 0) + 1
        return counts

    def update_message_body(self, message_id: int, body: str) -> bool:
        """重新采集或人工编辑时修改单条消息正文。"""
        cur = self.conn.execute(
            "UPDATE messages SET body=? WHERE id=?", (body, int(message_id))
        )
        self.conn.commit()
        return cur.rowcount > 0

    def delete_message(self, message_id: int) -> bool:
        """删除单条会话消息。"""
        cur = self.conn.execute("DELETE FROM messages WHERE id=?", (int(message_id),))
        self.conn.commit()
        return cur.rowcount > 0

    def delete_customer(self, customer_id: int) -> bool:
        """删除客户及其所有关联记录（会话、消息、信号、决策、待确认、任务等）。"""
        cid = int(customer_id)
        session = self.conn.execute(
            "SELECT channel, customer_key FROM sessions WHERE customer_id=?", (cid,)
        ).fetchone()
        if not session:
            return False
        for table in (
            "messages", "signals", "decisions", "outcomes", "pending", "tasks",
            "usage", "customer_notes", "customer_analysis", "edit_diffs",
            "customer_map",
        ):
            self.conn.execute(f"DELETE FROM {table} WHERE customer_id=?", (cid,))
        # 该客户此前的原始导入记录也一并清除，避免残留客户信息
        self.conn.execute(
            "DELETE FROM imports WHERE channel=? AND customer_key=?",
            (session["channel"], session["customer_key"]),
        )
        self.conn.execute("DELETE FROM sessions WHERE customer_id=?", (cid,))
        self.conn.commit()
        return True

    def unprocessed_messages(self, customer_id: int | None = None) -> list[dict[str, Any]]:
        if customer_id is None:
            rows = self.conn.execute(
                "SELECT * FROM messages WHERE processed=0 AND direction='inbound' ORDER BY id"
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM messages WHERE processed=0 AND direction='inbound' AND customer_id=? ORDER BY id",
                (customer_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_processed(self, message_ids: Iterable[int]) -> None:
        ids = list(message_ids)
        if not ids:
            return
        marks = ",".join("?" * len(ids))
        self.conn.execute(f"UPDATE messages SET processed=1 WHERE id IN ({marks})", ids)
        self.conn.commit()

    def outbound_count_since(self, customer_id: int, since: datetime) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE customer_id=? AND direction='outbound' "
            "AND occurred_at>=?",
            (customer_id, since.isoformat(timespec="seconds")),
        ).fetchone()
        return int(row["n"])

    def last_inbound_after(self, customer_id: int, since: datetime) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM messages WHERE customer_id=? AND direction='inbound' AND occurred_at>? LIMIT 1",
            (customer_id, since.isoformat(timespec="seconds")),
        ).fetchone()
        return row is not None

    # ---------------- 信号幂等 ----------------
    def add_signal(
        self,
        customer_id: int,
        signal_type: str,
        topic: str,
        delta: float,
        window_days: int = 7,
        now: datetime | None = None,
    ) -> bool:
        """写入信号；窗口内（按时间滑动）同客户同类型同话题只计一次，返回是否新增。"""
        now = now or datetime.now()
        since = (now - timedelta(days=max(1, window_days))).isoformat(timespec="seconds")
        seen = self.conn.execute(
            "SELECT 1 FROM signals WHERE customer_id=? AND signal_type=? AND topic=? "
            "AND created_at>=? LIMIT 1",
            (customer_id, signal_type, topic, since),
        ).fetchone()
        if seen:
            return False
        bucket = (now.toordinal() - 1) // max(1, window_days)
        key = f"{customer_id}|{signal_type}|{topic}|{bucket}"
        try:
            self.conn.execute(
                "INSERT INTO signals(customer_id, signal_type, topic, delta, dedupe_key, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (customer_id, signal_type, topic, delta, key, _now_iso(now)),
            )
        except sqlite3.IntegrityError:
            return False
        self.conn.commit()
        return True

    # ---------------- 决策审计 ----------------
    def log_decision(
        self,
        customer_id: int,
        trigger: str,
        raw: dict[str, Any],
        stage: str,
        intent: str,
        temperature: float,
        mode: str,
        action_type: str,
        guard_decision: str,
        guard_reasons: list[str],
        prompt_version: str,
        script_variant: str = "",
        now: datetime | None = None,
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO decisions(customer_id, trigger, prompt_version, raw_json, stage, intent, "
            "temperature, mode, action_type, script_variant, guard_decision, guard_reasons, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                customer_id, trigger, prompt_version, json.dumps(raw, ensure_ascii=False),
                stage, intent, temperature, mode, action_type, script_variant, guard_decision,
                "；".join(guard_reasons), _now_iso(now),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # ---------------- 待确认队列 ----------------
    def add_pending(
        self,
        customer_id: int,
        channel: str,
        customer_name: str,
        customer_message: str,
        ai_reply: str,
        variants: list[dict[str, str]],
        guard_decision: str,
        reasons: list[str],
        confidence: str,
        priority: str,
        now: datetime | None = None,
        advice: dict[str, Any] | None = None,
    ) -> int:
        ts = _now_iso(now)
        row = self.conn.execute(
            "SELECT id FROM pending WHERE customer_id=? AND status='pending' ORDER BY id DESC LIMIT 1",
            (customer_id,),
        ).fetchone()
        if row:
            # 同一客户只保留一条待人工确认：用最新一次生成结果覆盖旧记录
            pending_id = int(row["id"])
            self.conn.execute(
                "UPDATE pending SET channel=?, customer_name=?, customer_message=?, ai_reply=?, "
                "variants_json=?, advice_json=?, guard_decision=?, reasons=?, confidence=?, "
                "priority=?, created_at=? WHERE id=?",
                (
                    channel, customer_name, customer_message, ai_reply,
                    json.dumps(variants, ensure_ascii=False),
                    json.dumps(advice, ensure_ascii=False) if advice else None,
                    guard_decision, "；".join(reasons), confidence, priority, ts, pending_id,
                ),
            )
            # 兜底清理历史上可能残留的同客户重复 pending
            self.conn.execute(
                "UPDATE pending SET status='merged', resolved_at=COALESCE(resolved_at, ?), "
                "resolved_by=COALESCE(resolved_by, 'system'), "
                "resolution_note=COALESCE(resolution_note, '同客户重复待确认已合并') "
                "WHERE customer_id=? AND status='pending' AND id<>?",
                (ts, customer_id, pending_id),
            )
        else:
            cur = self.conn.execute(
                "INSERT INTO pending(customer_id, channel, customer_name, customer_message, ai_reply, "
                "variants_json, advice_json, guard_decision, reasons, confidence, priority, status, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?, 'pending', ?)",
                (
                    customer_id, channel, customer_name, customer_message, ai_reply,
                    json.dumps(variants, ensure_ascii=False),
                    json.dumps(advice, ensure_ascii=False) if advice else None,
                    guard_decision, "；".join(reasons), confidence, priority, ts,
                ),
            )
            pending_id = int(cur.lastrowid)
        self.conn.execute(
            "UPDATE sessions SET pending_human=1, updated_at=? WHERE customer_id=?",
            (ts, customer_id),
        )
        self.conn.commit()
        return pending_id

    def list_pending(self, status: str = "pending") -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM pending WHERE status=? ORDER BY id DESC", (status,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["variants"] = _loads(d.pop("variants_json", None), [])
            d["advice"] = _loads(d.pop("advice_json", None), {})
            out.append(d)
        return out

    def get_pending(self, pending_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM pending WHERE id=?", (pending_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["variants"] = _loads(d.pop("variants_json", None), [])
        d["advice"] = _loads(d.pop("advice_json", None), {})
        return d

    def resolve_pending(
        self,
        pending_id: int,
        status: str,
        resolved_by: str = "human",
        note: str = "",
        now: datetime | None = None,
    ) -> None:
        self.conn.execute(
            "UPDATE pending SET status=?, resolved_at=?, resolved_by=?, resolution_note=? WHERE id=?",
            (status, _now_iso(now), resolved_by, note, pending_id),
        )
        self.conn.commit()

    # ---------------- 任务 ----------------
    def add_task(
        self,
        customer_id: int,
        kind: str,
        title: str,
        due_at: datetime | None,
        now: datetime | None = None,
    ) -> int | None:
        try:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO tasks(customer_id, kind, title, due_at, status, created_at) "
                "VALUES(?,?,?,?, 'open', ?)",
                (customer_id, kind, title, _now_iso(due_at) if due_at else None, _now_iso(now)),
            )
            self.conn.commit()
        except sqlite3.IntegrityError:
            return None
        # INSERT OR IGNORE 命中唯一约束时 rowcount 为 0，此时 lastrowid 仍是上一条记录的值
        if cur.rowcount <= 0:
            return None
        return int(cur.lastrowid) if cur.lastrowid else None

    def list_tasks(self, status: str = "open") -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM tasks WHERE status=? ORDER BY COALESCE(due_at, created_at)", (status,)
        ).fetchall()
        return [dict(r) for r in rows]

    def complete_task(self, task_id: int, now: datetime | None = None) -> bool:
        cur = self.conn.execute(
            "UPDATE tasks SET status='done' WHERE id=? AND status='open'", (task_id,)
        )
        self.conn.commit()
        return cur.rowcount > 0

    # ---------------- 用量 ----------------
    def add_usage(self, customer_id: int | None, tokens: int, now: datetime | None = None) -> None:
        now = now or datetime.now()
        self.conn.execute(
            "INSERT INTO usage(customer_id, day, calls, tokens, created_at) VALUES(?,?,1,?,?)",
            (customer_id, now.strftime("%Y-%m-%d"), tokens, _now_iso(now)),
        )
        self.conn.commit()

    # ---------------- 存量导入待确认 ----------------
    def add_import(
        self,
        name: str,
        channel: str,
        customer_key: str,
        source: str,
        transcript: str,
        summary: dict[str, Any],
        messages: int,
        now: datetime | None = None,
        customer_source: str = "",
        account: str = "",
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO imports(name, channel, account, customer_key, source, customer_source, "
            "transcript, summary_json, messages, status, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,'pending',?)",
            (
                name,
                channel,
                account or "",
                customer_key,
                source,
                customer_source,
                transcript,
                json.dumps(summary, ensure_ascii=False),
                int(messages),
                _now_iso(now),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_imports(self, status: str = "pending") -> list[dict[str, Any]]:
        sql = "SELECT * FROM imports"
        params: list[Any] = []
        if status:
            sql += " WHERE status=?"
            params.append(status)
        sql += " ORDER BY id DESC"
        rows = self.conn.execute(sql, params).fetchall()
        return [self._parse_import(row) for row in rows]

    def get_import(self, import_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM imports WHERE id=?", (int(import_id),)
        ).fetchone()
        return self._parse_import(row) if row else None

    def resolve_import(
        self, import_id: int, status: str = "approved", now: datetime | None = None
    ) -> bool:
        cur = self.conn.execute(
            "UPDATE imports SET status=?, resolved_at=? WHERE id=? AND status='pending'",
            (status, _now_iso(now), int(import_id)),
        )
        self.conn.commit()
        return cur.rowcount > 0

    @staticmethod
    def _parse_import(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["summary"] = json.loads(item.pop("summary_json") or "{}")
        except json.JSONDecodeError:
            item["summary"] = {}
        return item

    # ---------------- 本机一键导入运行记录 ----------------
    def add_extract_run(
        self,
        channel: str,
        account: str,
        platform: str,
        mode: str,
        status: str = "running",
        *,
        conversations: int = 0,
        messages: int = 0,
        new_messages: int = 0,
        new_customers: int = 0,
        error: str = "",
        detail: dict[str, Any] | None = None,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        run_id: int | None = None,
    ) -> int:
        """新增或更新一次一键导入（成功/失败）的运行记录。"""
        if run_id is not None:
            self.conn.execute(
                "UPDATE extract_runs SET status=?, conversations=?, messages=?, new_messages=?, "
                "new_customers=?, error=?, detail_json=?, finished_at=? WHERE id=?",
                (
                    status,
                    int(conversations),
                    int(messages),
                    int(new_messages),
                    int(new_customers),
                    error or "",
                    json.dumps(detail or {}, ensure_ascii=False),
                    _now_iso(finished_at),
                    int(run_id),
                ),
            )
            self.conn.commit()
            return int(run_id)
        cur = self.conn.execute(
            "INSERT INTO extract_runs(channel, account, platform, mode, status, conversations, "
            "messages, new_messages, new_customers, error, detail_json, started_at, finished_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                channel,
                account or "",
                platform,
                mode,
                status,
                int(conversations),
                int(messages),
                int(new_messages),
                int(new_customers),
                error or "",
                json.dumps(detail or {}, ensure_ascii=False),
                _now_iso(started_at),
                _now_iso(finished_at) if finished_at else None,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_extract_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM extract_runs ORDER BY id DESC LIMIT ?", (int(limit),)
        ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["detail"] = json.loads(item.pop("detail_json") or "{}")
            except json.JSONDecodeError:
                item["detail"] = {}
            out.append(item)
        return out

    # ---------------- 知识库 ----------------
    def add_knowledge(
        self,
        source: str,
        title: str,
        body: str,
        topic: str = "其他",
        content_hash: str = "",
        status: str = "pending",
        now: datetime | None = None,
        origin: str = "ai",
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO knowledge(source, topic, title, body, content_hash, origin, status, "
            "created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                source,
                topic,
                title,
                body,
                content_hash,
                origin or "ai",
                status,
                _now_iso(now),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_knowledge(self, status: str = "pending", origin: str = "") -> list[dict[str, Any]]:
        sql = "SELECT * FROM knowledge"
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("status=?")
            params.append(status)
        if origin:
            where.append("origin=?")
            params.append(origin)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC"
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def delete_knowledge(self, knowledge_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM knowledge WHERE id=?", (int(knowledge_id),))
        self.conn.commit()
        return cur.rowcount > 0

    def resolve_knowledge(
        self, knowledge_id: int, status: str = "approved", now: datetime | None = None
    ) -> bool:
        cur = self.conn.execute(
            "UPDATE knowledge SET status=?, resolved_at=? "
            "WHERE id=? AND status='pending'",
            (status, _now_iso(now), int(knowledge_id)),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def knowledge_hashes(self, include_status: Iterable[str] = ("pending", "approved")) -> set[str]:
        statuses = list(include_status)
        if not statuses:
            return set()
        placeholders = ",".join("?" for _ in statuses)
        rows = self.conn.execute(
            f"SELECT content_hash FROM knowledge WHERE status IN ({placeholders})",
            statuses,
        ).fetchall()
        return {str(r["content_hash"]) for r in rows if r["content_hash"]}

    # ---------------- 人工补充信息 ----------------
    def add_note(
        self,
        customer_id: int,
        body: str,
        kind: str = "info",
        source: str = "manual",
        now: datetime | None = None,
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO customer_notes(customer_id, kind, body, source, created_at) "
            "VALUES(?,?,?,?,?)",
            (int(customer_id), kind, normalize_body(body), source, _now_iso(now)),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0)

    def list_notes(self, customer_id: int, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM customer_notes WHERE customer_id=? ORDER BY id DESC LIMIT ?",
            (int(customer_id), int(limit)),
        ).fetchall()
        out = [dict(r) for r in rows]
        out.reverse()
        return out

    def count_notes(self, customer_id: int) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS c FROM customer_notes WHERE customer_id=?", (int(customer_id),)
        ).fetchone()
        return int(row["c"]) if row else 0

    def update_note(self, note_id: int, body: str) -> bool:
        cur = self.conn.execute(
            "UPDATE customer_notes SET body=? WHERE id=?",
            (normalize_body(body), int(note_id)),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def delete_note(self, note_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM customer_notes WHERE id=?", (int(note_id),))
        self.conn.commit()
        return cur.rowcount > 0

    # ---------------- 客户分析结论 ----------------
    def save_analysis(
        self,
        customer_id: int,
        summary: str,
        detail: dict[str, Any],
        messages: int = 0,
        notes: int = 0,
        now: datetime | None = None,
    ) -> None:
        ts = _now_iso(now)
        self.conn.execute(
            "INSERT INTO customer_analysis(customer_id, summary, detail, messages, notes, "
            "created_at, updated_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(customer_id) DO UPDATE SET summary=excluded.summary, "
            "detail=excluded.detail, messages=excluded.messages, notes=excluded.notes, "
            "updated_at=excluded.updated_at",
            (
                int(customer_id),
                summary,
                json.dumps(detail, ensure_ascii=False),
                int(messages),
                int(notes),
                ts,
                ts,
            ),
        )
        self.conn.commit()

    def get_analysis(self, customer_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM customer_analysis WHERE customer_id=?", (int(customer_id),)
        ).fetchone()
        if not row:
            return None
        rec = dict(row)
        try:
            rec["detail"] = json.loads(rec.get("detail") or "{}")
        except json.JSONDecodeError:
            rec["detail"] = {}
        return rec

    # ---------------- 智能体打法库 ----------------
    def add_playbook(
        self,
        body: str,
        kind: str = "rule",
        topic: str = "",
        source: str = "manual",
        now: datetime | None = None,
        agent_id: str = "default",
    ) -> int:
        """写入一条打法；同一智能体内正文重复（含空白差异）时忽略并返回 0。"""
        text = normalize_body(body)
        if not text:
            return 0
        ts = _now_iso(now)
        digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO agent_playbook(agent_id, kind, topic, body, source, "
            "content_hash, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (agent_id or "default", kind, topic, text, source, digest, ts, ts),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0) if cur.rowcount else 0

    def list_playbook(
        self, status: str = "active", limit: int = 200, agent_id: str = ""
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM agent_playbook"
        where: list[str] = []
        args: list[Any] = []
        if status:
            where.append("status=?")
            args.append(status)
        if agent_id:
            where.append("agent_id=?")
            args.append(agent_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY hits DESC, id DESC LIMIT ?"
        args.append(int(limit))
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def playbook_count(self, status: str = "active", agent_id: str = "") -> int:
        sql = "SELECT COUNT(*) AS c FROM agent_playbook WHERE status=?"
        args: list[Any] = [status]
        if agent_id:
            sql += " AND agent_id=?"
            args.append(agent_id)
        row = self.conn.execute(sql, args).fetchone()
        return int(row["c"]) if row else 0

    def set_playbook_status(self, item_id: int, status: str, now: datetime | None = None) -> bool:
        cur = self.conn.execute(
            "UPDATE agent_playbook SET status=?, updated_at=? WHERE id=?",
            (status, _now_iso(now), int(item_id)),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def touch_playbook(self, item_ids: Iterable[int], now: datetime | None = None) -> None:
        ids = [int(i) for i in item_ids if i]
        if not ids:
            return
        self.conn.executemany(
            "UPDATE agent_playbook SET hits=hits+1, updated_at=? WHERE id=?",
            [(_now_iso(now), i) for i in ids],
        )
        self.conn.commit()

    def usage_today(self, now: datetime | None = None) -> dict[str, int]:
        day = (now or datetime.now()).strftime("%Y-%m-%d")
        row = self.conn.execute(
            "SELECT COALESCE(SUM(calls),0) AS calls, COALESCE(SUM(tokens),0) AS tokens "
            "FROM usage WHERE day=?",
            (day,),
        ).fetchone()
        return {"calls": int(row["calls"]), "tokens": int(row["tokens"])}

    # ---------------- 成交结果与归因 ----------------
    def add_outcome(
        self,
        customer_id: int,
        result: str,
        amount: float = 0,
        deal_date: str = "",
        reason: str = "",
        channel: str = "",
        script_variant: str = "",
        note: str = "",
        now: datetime | None = None,
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO outcomes(customer_id, result, amount, deal_date, reason, channel, "
            "script_variant, note, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                customer_id, result, float(amount or 0), deal_date or None, reason or None,
                channel, script_variant, note, _now_iso(now),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_outcomes(self, days: int = 0, now: datetime | None = None) -> list[dict[str, Any]]:
        if days > 0:
            since = ((now or datetime.now()) - timedelta(days=days)).isoformat(timespec="seconds")
            rows = self.conn.execute(
                "SELECT * FROM outcomes WHERE created_at>=? ORDER BY id DESC", (since,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM outcomes ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    def outcome_summary(self, days: int = 0, now: datetime | None = None) -> dict[str, Any]:
        rows = self.list_outcomes(days=days, now=now)
        won = [r for r in rows if r["result"] == "won"]
        lost = [r for r in rows if r["result"] == "lost"]
        closed = len(won) + len(lost)
        return {
            "won": len(won),
            "lost": len(lost),
            "revenue": round(sum(float(r["amount"] or 0) for r in won), 2),
            "win_rate": round(len(won) / closed * 100, 1) if closed else 0.0,
        }

    def script_variant_stats(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT COALESCE(script_variant,'-') AS variant, COUNT(*) AS total, "
            "SUM(won) AS won, SUM(lost) AS lost, COALESCE(SUM(deal_amount),0) AS revenue "
            "FROM sessions GROUP BY COALESCE(script_variant,'-') ORDER BY variant"
        ).fetchall()
        out = []
        for r in rows:
            total = int(r["total"])
            won = int(r["won"] or 0)
            lost = int(r["lost"] or 0)
            closed = won + lost
            out.append(
                {
                    "variant": r["variant"],
                    "total": total,
                    "won": won,
                    "lost": lost,
                    "revenue": round(float(r["revenue"] or 0), 2),
                    "win_rate": round(won / closed * 100, 1) if closed else 0.0,
                }
            )
        return out

    def objection_stats(self, limit: int = 10) -> list[dict[str, Any]]:
        counter: dict[str, dict[str, int]] = {}
        rows = self.conn.execute(
            "SELECT objectives_json, won FROM sessions"
        ).fetchall()
        for r in rows:
            items = _loads(r["objectives_json"], [])
            for obj in items if isinstance(items, list) else []:
                key = str(obj).strip()
                if not key:
                    continue
                slot = counter.setdefault(key, {"count": 0, "won": 0})
                slot["count"] += 1
                if int(r["won"] or 0):
                    slot["won"] += 1
        ordered = sorted(counter.items(), key=lambda kv: kv[1]["count"], reverse=True)
        return [
            {"objection": k, "count": v["count"], "won": v["won"]}
            for k, v in ordered[:limit]
        ]

    def pending_count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM pending WHERE status='pending'").fetchone()
        return int(row["n"])

    # ---------------- AD 人工改写回流 ----------------
    def add_edit_diff(
        self,
        customer_id: int,
        variant: str,
        ai_text: str,
        final_text: str,
        ratio: float,
        now: datetime | None = None,
    ) -> int:
        now = now or datetime.now()
        cur = self.conn.execute(
            "INSERT INTO edit_diffs(customer_id, variant, ai_text, final_text, ratio, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (
                int(customer_id),
                str(variant or ""),
                str(ai_text or ""),
                str(final_text or ""),
                round(float(ratio or 0), 4),
                now.isoformat(timespec="seconds"),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0)

    def edit_stats(self, days: int = 30, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now()
        since = (now - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self.conn.execute(
            "SELECT variant, ratio FROM edit_diffs WHERE created_at>=?", (since,)
        ).fetchall()
        total = len(rows)
        adopted = sum(1 for r in rows if float(r["ratio"] or 0) >= 0.99)
        variants: dict[str, dict[str, Any]] = {}
        for r in rows:
            key = r["variant"] or "-"
            slot = variants.setdefault(key, {"variant": key, "total": 0, "adopted": 0})
            slot["total"] += 1
            if float(r["ratio"] or 0) >= 0.99:
                slot["adopted"] += 1
        avg = round(sum(float(r["ratio"] or 0) for r in rows) / total, 3) if total else 0.0
        return {
            "days": days,
            "total": total,
            "adopted": adopted,
            "edited": total - adopted,
            "adoption_rate": round(adopted / total * 100, 1) if total else 0.0,
            "avg_similarity": avg,
            "by_variant": sorted(variants.values(), key=lambda x: x["total"], reverse=True),
        }

    def recent_edit_diffs(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM edit_diffs ORDER BY id DESC LIMIT ?", (int(limit),)
        ).fetchall()
        return [dict(r) for r in rows]

    def funnel_stats(self) -> list[dict[str, Any]]:
        """AJ 成交漏斗：按阶段统计客户数、成交/流失与成交额。"""
        from .models import STAGES

        rows = self.conn.execute(
            "SELECT COALESCE(stage,'') AS stage, COUNT(*) AS n, "
            "SUM(won) AS won, SUM(lost) AS lost, COALESCE(SUM(deal_amount),0) AS revenue "
            "FROM sessions GROUP BY COALESCE(stage,'')"
        ).fetchall()
        found = {r["stage"]: r for r in rows}
        ordered = list(STAGES) + [s for s in found if s and s not in STAGES]
        out: list[dict[str, Any]] = []
        for stage in ordered:
            r = found.get(stage)
            if not r:
                continue
            total = int(r["n"])
            won = int(r["won"] or 0)
            lost = int(r["lost"] or 0)
            out.append(
                {
                    "stage": stage or "未标注",
                    "total": total,
                    "won": won,
                    "lost": lost,
                    "revenue": round(float(r["revenue"] or 0), 2),
                    "rate": round(won / (won + lost) * 100, 1) if (won + lost) else 0.0,
                }
            )
        return out

    def guard_distribution(self, days: int = 1, now: datetime | None = None) -> dict[str, int]:
        now = now or datetime.now()
        since = (now - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self.conn.execute(
            "SELECT guard_decision, COUNT(*) AS n FROM decisions WHERE created_at>=? GROUP BY guard_decision",
            (since,),
        ).fetchall()
        return {r["guard_decision"]: int(r["n"]) for r in rows}

    def intent_distribution(self, days: int = 1, now: datetime | None = None) -> dict[str, int]:
        now = now or datetime.now()
        since = (now - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self.conn.execute(
            "SELECT intent, COUNT(*) AS n FROM decisions WHERE created_at>=? GROUP BY intent",
            (since,),
        ).fetchall()
        return {(r["intent"] or "unknown"): int(r["n"]) for r in rows}


# 所有公共方法统一加锁；方法之间互相调用（如 message_key_counts → recent_messages）靠 RLock 可重入
for _name, _func in list(vars(Store).items()):
    if callable(_func) and not _name.startswith("_"):
        setattr(Store, _name, _synchronized(_func))


def _loads(raw: str | None, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default
