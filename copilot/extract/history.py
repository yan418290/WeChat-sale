"""把本机提取出的 1v1 聊天记录自动落入项目数据库，并同步更新周边数据。

一次导入会同时更新：
- copilot.db：customer_map（含账号标签）、sessions、messages（processed=1，只作历史上下文）、
  extract_runs；会话时间戳 / 客户数 / 阶段时间轴 / 统计自动随之变化；
- narad.db：联系人、标签（imported / channel / account）、导入摘要 interaction；
- 新客户自动建立「首次触达」冷启动任务；已有客户保留阶段 / 温度等状态；
- 客户分析按需刷新：CustomerAnalyzer 发现消息数变化后会重新生成。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..chatscan import normalize_body
from ..narad_adapter import NaradAdapter
from ..store import Store
from .base import CHANNEL_LABELS, ExtractedConversation, ExtractedMessage


def _msg_dict(message: ExtractedMessage | dict[str, Any], account: str) -> dict[str, Any]:
    if isinstance(message, ExtractedMessage):
        occurred = message.occurred_at
        meta = dict(message.meta or {})
        data = {
            "direction": message.direction,
            "body": message.body,
            "occurred_at": occurred,
            "msg_type": message.msg_type,
            "sender": message.sender,
            "source_id": message.source_id,
            "meta": meta,
        }
    else:
        data = dict(message)
        meta = dict(data.get("meta") or {})
    meta["account"] = account
    meta.setdefault("source", "local_extract")
    data["meta"] = meta
    return data


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return str(value or "")


class ExtractImporter:
    def __init__(self, store: Store, narad: NaradAdapter | None = None):
        self.store = store
        self.narad = narad

    def import_conversations(
        self,
        conversations: list[ExtractedConversation],
        *,
        channel: str,
        account: str,
        mode: str = "full",
        source: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now = now or datetime.now()
        channel = (channel or "").strip()
        account = (account or "").strip()
        source = source or "本机一键导入"
        stats = {
            "ok": True,
            "channel": channel,
            "channel_label": CHANNEL_LABELS.get(channel, channel),
            "account": account,
            "mode": mode,
            "source": source,
            "conversations": 0,
            "messages": 0,
            "new_messages": 0,
            "skipped_messages": 0,
            "new_customers": 0,
            "updated_customers": 0,
            "customers": [],
            "latest_at": "",
            "warnings": [],
        }
        latest_all = ""
        used_customer_ids: set[int] = set()
        for conv in conversations:
            key = (conv.customer_key or "").strip()
            name = (conv.display_name or key).strip() or key
            raw_messages = list(conv.messages or [])
            if not key or not raw_messages:
                continue
            rows = [_msg_dict(item, account) for item in raw_messages]
            rows.sort(key=lambda r: _iso(r.get("occurred_at")))
            mapping = self.store.get_mapping(channel, key, account=account)
            cid = int(mapping["customer_id"]) if mapping else 0
            reused_by_name = False
            if not cid:
                matches = self._match_existing_by_name(channel, account, name, used_customer_ids)
                if len(matches) == 1:
                    cid = int(matches[0]["customer_id"])
                    reused_by_name = True
            new_customer = False
            if not cid:
                if self.narad is not None:
                    cid = int(self.narad.create_contact(name, source=channel))
                else:
                    cid = self._next_customer_id()
                new_customer = True
            elif self.narad is not None and reused_by_name:
                # 已有同名客户（如手工导入过）：只补绑稳定渠道键，不重复建客户
                pass
            used_customer_ids.add(cid)
            existing_session = self.store.get_session(cid)
            new_session = existing_session is None
            self.store.ensure_session(
                cid, channel, key, display_name=name, now=now, account=account
            )
            self.store.upsert_mapping(
                channel,
                key,
                cid,
                display_name=name,
                confirmed=True,
                now=now,
                match_basis="本机记录一键导入" if not mapping else "本机记录一键导入更新",
                account=account,
            )
            result = self.store.import_extracted_messages(
                cid, channel, account, rows, now=now
            )
            session = self.store.get_session(cid) or {}
            data = dict(session.get("data") or {})
            data.update(
                {
                    "last_channel": channel,
                    "imported": True,
                    "import_source": source,
                    "account": account,
                }
            )
            updates: dict[str, Any] = {"data": data, "account": account}
            if new_session:
                updates.update(
                    {
                        "display_name": name,
                        "stage": "需求确认" if any(
                            str(r.get("direction")) == "inbound" for r in rows
                        ) else "新客接入",
                        "intent": "探路",
                        "confidence": "中",
                        "temperature": 30.0,
                        "mode": "nurture",
                    }
                )
            elif not str(session.get("display_name") or "").strip():
                updates["display_name"] = name
            self.store.update_session(cid, now=now, **updates)

            added = int(result.get("inserted") or 0)
            if self.narad is not None:
                try:
                    self.narad.add_tags(
                        cid,
                        [t for t in ("imported", f"channel:{channel}",
                                     f"account:{account}" if account else "") if t],
                    )
                    if added:
                        mode_label = "增量更新" if mode == "incremental" else "全量导入"
                        self.narad.add_interaction(
                            cid,
                            f"[本机记录导入] {account or channel} {mode_label}：新增 {added} 条聊天记录",
                            channel=channel,
                            kind="note",
                            tags="imported",
                        )
                except Exception as exc:  # noqa: BLE001
                    stats["warnings"].append(f"{name}：写入客户档案失败（{exc}）")
            if new_customer and new_session:
                self.store.add_task(
                    cid,
                    "cold_start",
                    f"首次触达：用开场白联系 {name}，确认需求再谈报价",
                    now + timedelta(days=1),
                    now=now,
                )
            stats["conversations"] += 1
            stats["messages"] += len(rows)
            stats["new_messages"] += added
            stats["skipped_messages"] += int(result.get("skipped") or 0)
            if new_customer:
                stats["new_customers"] += 1
            elif added:
                stats["updated_customers"] += 1
            stats["customers"].append(
                {
                    "customer_id": cid,
                    "name": name,
                    "customer_key": key,
                    "account": account,
                    "messages": len(rows),
                    "new_messages": added,
                    "is_new": new_customer,
                }
            )
            latest = str(result.get("latest_at") or "")
            if latest > latest_all:
                latest_all = latest
        stats["latest_at"] = latest_all
        return stats

    def _match_existing_by_name(
        self, channel: str, account: str, name: str, used: set[int]
    ) -> list[dict[str, Any]]:
        target = normalize_body(name)
        if not target:
            return []
        hits: list[dict[str, Any]] = []
        for session in self.store.list_sessions(include_won=True):
            cid = int(session["customer_id"])
            if cid in used:
                continue
            if str(session.get("channel") or "") != channel:
                continue
            s_account = str(session.get("account") or "")
            if s_account not in ("", account):
                continue
            if normalize_body(str(session.get("display_name") or "")) != target:
                continue
            hits.append(session)
        return hits

    def _next_customer_id(self) -> int:
        row = self.store.conn.execute(
            "SELECT COALESCE(MAX(customer_id), 0) + 1 AS n FROM sessions"
        ).fetchone()
        return int(row["n"]) if row else 1
