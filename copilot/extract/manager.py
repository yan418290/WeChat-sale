"""一键导入调度：环境检测、全量/增量选择、运行记录与状态缓存。"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any

from .base import (
    CHANNEL_LABELS,
    ExtractError,
    ExtractUnsupported,
    ExtractResult,
    cache_account_label,
    get_cached_account_label,
    platform_key,
    platform_label,
)
from .history import ExtractImporter
from .wecom import WecomProvider
from .wxkit import WxkitProvider

_STATE_FLAG = "extract_state"
_CACHE_SECONDS = 20.0


class ExtractManager:
    def __init__(self, config: Any, store: Any, orchestrator: Any = None):
        self.config = config
        self.store = store
        self.orchestrator = orchestrator
        self.platform = platform_key()
        self._providers: dict[str, Any] = {
            "wechat": WxkitProvider(config.data_dir),
            "wecom": WecomProvider(config.data_dir),
        }
        self._cached_info: dict[str, Any] | None = None
        self._cached_at = 0.0

    # ---------------- 状态读取 ----------------
    def _load_state(self) -> dict[str, Any]:
        data = self.store.get_flag(_STATE_FLAG, {})
        return data if isinstance(data, dict) else {}

    def _save_state(self, data: dict[str, Any]) -> None:
        self.store.set_flag(_STATE_FLAG, data)

    def _account_state(self, channel: str, account: str) -> dict[str, Any]:
        state = self._load_state()
        chan = state.get(channel)
        if not isinstance(chan, dict):
            return {}
        item = chan.get(account)
        return dict(item) if isinstance(item, dict) else {}

    def _last_run(self, channel: str, account: str | None = None) -> dict[str, Any] | None:
        for run in self.store.list_extract_runs(limit=30):
            if str(run.get("channel") or "") != channel:
                continue
            if account is not None and str(run.get("account") or "") != account:
                continue
            return run
        return None

    # ---------------- 环境检测 ----------------
    def info(self, *, refresh: bool = False) -> dict[str, Any]:
        now = time.time()
        if (
            not refresh
            and self._cached_info is not None
            and now - self._cached_at < _CACHE_SECONDS
        ):
            return self._cached_info
        channels: dict[str, Any] = {}
        for channel, provider in self._providers.items():
            try:
                if channel == "wechat":
                    info = provider.describe(download=bool(refresh))
                else:
                    info = provider.describe()
            except Exception as exc:  # noqa: BLE001
                info = {
                    "name": channel,
                    "label": CHANNEL_LABELS.get(channel, channel),
                    "platform": self.platform,
                    "status": "unavailable",
                    "message": f"检测失败：{exc}",
                    "version": "",
                    "accounts": [],
                }
            accounts = []
            for raw in info.get("accounts") or []:
                account = dict(raw)
                aid = str(account.get("id") or "")
                saved = self._account_state(channel, aid)
                saved_name = str(saved.get("account_name") or "").strip()
                if saved_name and str(account.get("label") or "") == aid:
                    account["label"] = saved_name
                account.update(
                    {
                        "last_import_at": str(saved.get("last_import_at") or ""),
                        "last_message_at": str(saved.get("last_message_at") or ""),
                        "last_mode": str(saved.get("last_mode") or ""),
                        "messages": int(saved.get("messages") or 0),
                    }
                )
                accounts.append(account)
            info["accounts"] = accounts
            info["last_run"] = self._last_run(channel)
            channels[channel] = info
        result = {
            "platform": self.platform,
            "platform_label": platform_label(self.platform),
            "supported_platforms": ["Windows", "macOS"],
            "channels": channels,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        self._cached_info = result
        self._cached_at = now
        return result

    def invalidate(self) -> None:
        self._cached_info = None
        self._cached_at = 0.0

    # ---------------- 执行导入 ----------------
    def run(
        self,
        channel: str,
        account: str,
        mode: str = "full",
        added_since: str | None = None,
    ) -> dict[str, Any]:
        channel = (channel or "").strip()
        account = (account or "").strip()
        mode = (mode or "full").strip().lower()
        if channel not in self._providers:
            raise ExtractError("不支持的导入渠道")
        if not account:
            raise ExtractError("请先选择要导入的账号")
        if mode not in ("full", "incremental"):
            raise ExtractError("导入方式只支持全量导入或增量更新")
        added_since_dt: datetime | None = None
        if mode == "full" and str(added_since or "").strip():
            try:
                added_since_dt = datetime.fromisoformat(str(added_since).strip())
            except ValueError as exc:
                raise ExtractError("筛选日期格式不正确，应为 YYYY-MM-DD") from exc
        provider = self._providers[channel]
        now = datetime.now()
        display_account = get_cached_account_label(
            self.config.data_dir, channel, account
        ) or account
        state = self._load_state()
        chan_state = state.get(channel)
        if not isinstance(chan_state, dict):
            chan_state = {}
            state[channel] = chan_state
        acct_state = chan_state.get(account)
        if not isinstance(acct_state, dict):
            acct_state = {}
        note = ""
        since: datetime | None = None
        if mode == "incremental":
            watermark = str(acct_state.get("last_message_at") or "").strip()
            if watermark:
                try:
                    since = datetime.fromisoformat(watermark) - timedelta(days=1)
                except ValueError:
                    since = None
                    note = "上次导入时间无法解析，已按全量执行"
            else:
                note = "该账号尚未导入过，本次增量按全量执行"
        run_id = self.store.add_extract_run(
            channel,
            display_account,
            self.platform,
            mode,
            status="running",
            started_at=now,
        )
        try:
            result: ExtractResult = provider.extract(account, since=since)
        except ExtractError as exc:
            self.store.add_extract_run(
                channel,
                display_account,
                self.platform,
                mode,
                status="failed",
                error=str(exc),
                detail={"code": exc.code, "account_id": account},
                started_at=now,
                finished_at=datetime.now(),
                run_id=run_id,
            )
            self.invalidate()
            raise
        except Exception as exc:  # noqa: BLE001
            wrapped = ExtractError(f"读取本机记录失败：{exc}")
            self.store.add_extract_run(
                channel,
                display_account,
                self.platform,
                mode,
                status="failed",
                error=str(wrapped),
                detail={"code": wrapped.code, "account_id": account},
                started_at=now,
                finished_at=datetime.now(),
                run_id=run_id,
            )
            self.invalidate()
            raise wrapped from exc
        account_name = str(getattr(result, "account_name", "") or "").strip()
        if account_name:
            display_account = account_name
            cache_account_label(self.config.data_dir, channel, account, account_name)
        skipped_old = 0
        if added_since_dt is not None:
            # 微信本地库没有「添加客户时间」，用会话首条消息时间近似：早于筛选日期的会话整段跳过
            kept = []
            for conv in result.conversations:
                stamps = [m.occurred_at for m in conv.messages]
                first = min(stamps) if stamps else None
                if first is not None and first < added_since_dt:
                    skipped_old += 1
                    continue
                kept.append(conv)
            result.conversations = kept
            filter_note = (
                f"已按筛选日期 {added_since_dt:%Y-%m-%d} 跳过 {skipped_old} 个更早开始沟通的客户"
                "（本地数据无添加时间，按首条消息时间近似）"
            )
            note = f"{note}；{filter_note}" if note else filter_note
        importer = ExtractImporter(
            self.store,
            self.orchestrator.narad if self.orchestrator is not None else None,
        )
        stats = importer.import_conversations(
            result.conversations,
            channel=channel,
            account=display_account,
            mode=mode,
            source="本机一键导入",
            now=now,
        )
        warnings = list(result.warnings or []) + list(stats.get("warnings") or [])
        if result.note:
            note = f"{note}；{result.note}" if note else result.note
        latest = str(stats.get("latest_at") or "")
        prev_latest = str(acct_state.get("last_message_at") or "")
        message_watermark = max([x for x in (prev_latest, latest) if x], default="")
        acct_state.update(
            {
                "account_name": display_account,
                "last_import_at": now.isoformat(timespec="seconds"),
                "last_message_at": message_watermark,
                "last_mode": mode,
                "messages": int(acct_state.get("messages") or 0)
                + int(stats.get("new_messages") or 0),
            }
        )
        chan_state[account] = acct_state
        self._save_state(state)
        finished = datetime.now()
        self.store.add_extract_run(
            channel,
            display_account,
            self.platform,
            mode,
            status="ok" if not warnings else "partial",
            conversations=int(stats.get("conversations") or 0),
            messages=int(stats.get("messages") or 0),
            new_messages=int(stats.get("new_messages") or 0),
            new_customers=int(stats.get("new_customers") or 0),
            error=("；".join(warnings))[:800],
            detail={
                "account_id": account,
                "account_name": display_account,
                "customers": stats.get("customers") or [],
                "warnings": warnings,
                "note": note,
                "latest_at": latest,
                "added_since": str(added_since or ""),
                "skipped_old_customers": skipped_old,
            },
            started_at=now,
            finished_at=finished,
            run_id=run_id,
        )
        self.invalidate()
        return {
            "ok": True,
            "run_id": run_id,
            "channel": channel,
            "channel_label": CHANNEL_LABELS.get(channel, channel),
            "account": display_account,
            "account_id": account,
            "mode": mode,
            "note": note,
            "warnings": warnings,
            "conversations": int(stats.get("conversations") or 0),
            "messages": int(stats.get("messages") or 0),
            "new_messages": int(stats.get("new_messages") or 0),
            "skipped_messages": int(stats.get("skipped_messages") or 0),
            "new_customers": int(stats.get("new_customers") or 0),
            "updated_customers": int(stats.get("updated_customers") or 0),
            "skipped_old_customers": skipped_old,
            "customers": stats.get("customers") or [],
            "latest_at": latest,
        }

    @staticmethod
    def unsupported_banner(channel: str, message: str) -> ExtractUnsupported:
        label = CHANNEL_LABELS.get(channel, channel)
        return ExtractUnsupported(f"{label}：{message}")
