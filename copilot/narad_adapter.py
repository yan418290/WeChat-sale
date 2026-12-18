"""narad CRM 适配器。

直接读写 narad 的 SQLite 库，不修改 narad 源码。渠道用 interactions.channel 区分
（wecom / wechat），客户匹配键由编排层维护，本适配器只负责落客户/对话/任务/标签。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS organizations (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    website TEXT, industry TEXT, location TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')), deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL,
    organization_id INTEGER, title TEXT, email TEXT, phone TEXT, location TEXT,
    source TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')), deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS interactions (
    id INTEGER PRIMARY KEY, contact_id INTEGER, organization_id INTEGER,
    kind TEXT NOT NULL DEFAULT 'note', channel TEXT, body TEXT NOT NULL,
    occurred_at TEXT NOT NULL DEFAULT (datetime('now')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')), deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, contact_id INTEGER, organization_id INTEGER,
    due_at TEXT, completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')), deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS contact_tags (
    contact_id INTEGER NOT NULL, tag_id INTEGER NOT NULL, PRIMARY KEY (contact_id, tag_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
    entity_type UNINDEXED, entity_id UNINDEXED, title, body, tags
);
"""


class NaradAdapter:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _conn(self):
        """每次调用用独立连接，用完即关：Windows 下不关闭会一直占着数据库文件。"""
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    # ---------------- 客户 ----------------
    def find_contacts_by_name(self, name: str, source: str | None = None) -> list[dict[str, Any]]:
        """按名称找客户；给定 source 时只返回同来源（渠道）的客户，身份按渠道隔离。"""
        name = (name or "").strip()
        if not name:
            return []
        sql = "SELECT * FROM contacts WHERE deleted_at IS NULL AND name=? COLLATE NOCASE"
        params: list[Any] = [name]
        if source:
            sql += " AND source=?"
            params.append(source)
        sql += " ORDER BY id"
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def delete_contact(self, contact_id: int) -> bool:
        """彻底删除一个客户（联系人、对话、任务、标签关联与检索索引）。"""
        cid = int(contact_id)
        with self._conn() as conn:
            exists = conn.execute(
                "SELECT 1 FROM contacts WHERE id=?", (cid,)
            ).fetchone()
            if not exists:
                return False
            inter_ids = [
                int(r["id"])
                for r in conn.execute(
                    "SELECT id FROM interactions WHERE contact_id=?", (cid,)
                ).fetchall()
            ]
            task_ids = [
                int(r["id"])
                for r in conn.execute(
                    "SELECT id FROM tasks WHERE contact_id=?", (cid,)
                ).fetchall()
            ]
            conn.execute("DELETE FROM contact_tags WHERE contact_id=?", (cid,))
            conn.execute("DELETE FROM interactions WHERE contact_id=?", (cid,))
            conn.execute("DELETE FROM tasks WHERE contact_id=?", (cid,))
            conn.execute("DELETE FROM contacts WHERE id=?", (cid,))
            conn.execute(
                "DELETE FROM search_index WHERE entity_type='contact' AND entity_id=?",
                (str(cid),),
            )
            for iid in inter_ids:
                conn.execute(
                    "DELETE FROM search_index WHERE entity_type='interaction' AND entity_id=?",
                    (str(iid),),
                )
            for tid in task_ids:
                conn.execute(
                    "DELETE FROM search_index WHERE entity_type='task' AND entity_id=?",
                    (str(tid),),
                )
        return True

    def get_contact(self, contact_id: int) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM contacts WHERE id=? AND deleted_at IS NULL", (contact_id,)
            ).fetchone()
        return dict(row) if row else None

    def create_contact(
        self,
        name: str,
        source: str = "",
        tags: list[str] | None = None,
        now: datetime | None = None,
    ) -> int:
        ts = (now or datetime.now()).isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO contacts(name, source, created_at, updated_at) VALUES(?,?,?,?)",
                (name.strip() or "未命名客户", source, ts, ts),
            )
            contact_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO search_index(entity_type, entity_id, title, body, tags) VALUES(?,?,?,?,?)",
                ("contact", str(contact_id), name, source or "", " ".join(tags or [])),
            )
        if tags:
            self.add_tags(contact_id, tags)
        return contact_id

    def add_tags(self, contact_id: int, tags: list[str]) -> None:
        with self._conn() as conn:
            for tag in tags:
                tag = (tag or "").strip()
                if not tag:
                    continue
                conn.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (tag,))
                row = conn.execute("SELECT id FROM tags WHERE name=?", (tag,)).fetchone()
                if row:
                    conn.execute(
                        "INSERT OR IGNORE INTO contact_tags(contact_id, tag_id) VALUES(?,?)",
                        (contact_id, row["id"]),
                    )

    def replace_auto_tags(self, contact_id: int, prefix: str, values: list[str]) -> None:
        """替换某前缀下的自动标签（如 stage:、temp:），保留人工标签。"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT t.id, t.name FROM tags t JOIN contact_tags ct ON ct.tag_id=t.id "
                "WHERE ct.contact_id=? AND t.name LIKE ?",
                (contact_id, f"{prefix}%"),
            ).fetchall()
            for r in rows:
                conn.execute(
                    "DELETE FROM contact_tags WHERE contact_id=? AND tag_id=?",
                    (contact_id, r["id"]),
                )
                conn.execute("DELETE FROM tags WHERE id=? AND NOT EXISTS "
                             "(SELECT 1 FROM contact_tags WHERE tag_id=?)", (r["id"], r["id"]))
        self.add_tags(contact_id, [f"{prefix}{v}" for v in values if v])

    # ---------------- 对话 ----------------
    def add_interaction(
        self,
        contact_id: int,
        body: str,
        channel: str = "",
        kind: str = "note",
        occurred_at: datetime | None = None,
        tags: str = "",
    ) -> int:
        ts = (occurred_at or datetime.now()).isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO interactions(contact_id, kind, channel, body, occurred_at, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (contact_id, kind, channel, body, ts, ts, ts),
            )
            interaction_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO search_index(entity_type, entity_id, title, body, tags) VALUES(?,?,?,?,?)",
                ("interaction", str(interaction_id), channel, body, tags),
            )
        if channel:
            self.add_tags(contact_id, [f"channel:{channel}"])
        return interaction_id

    def list_interactions(self, contact_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM interactions WHERE contact_id=? AND deleted_at IS NULL "
                "ORDER BY occurred_at DESC, id DESC LIMIT ?",
                (contact_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------------- 任务 ----------------
    def add_task(
        self,
        contact_id: int,
        title: str,
        due_at: datetime | None = None,
        now: datetime | None = None,
    ) -> int:
        ts = (now or datetime.now()).isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO tasks(title, contact_id, due_at, created_at, updated_at) VALUES(?,?,?,?,?)",
                (title, contact_id, due_at.isoformat(timespec="seconds") if due_at else None, ts, ts),
            )
        return int(cur.lastrowid)
