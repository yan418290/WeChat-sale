"""企微群机器人通知。

默认 dry_run：只写 ``data/notify.log``，不真的发消息，方便本地验证。
配置 ``notify.webhook_url`` 且 ``dry_run=false`` 时，向企微机器人推送 markdown。
"""

from __future__ import annotations

import ctypes
import json
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config
from .models import SendResult

__all__ = ["Notifier", "render_digest", "desktop_alert", "desktop_confirm"]

_ALERT_LOCK = threading.Lock()
_ALERT_LAST: dict[str, float] = {}


def desktop_alert(
    title: str, message: str, key: str = "", throttle_seconds: float = 0.0
) -> bool:
    """弹出 Windows 原生提示框（全模式通用）。

    在后台线程里调用 ``MessageBoxW``，不阻塞调用线程；``key`` 非空时按
    ``throttle_seconds`` 节流，避免巡检每轮重复打扰。返回是否真正弹出。
    """
    now = time.time()
    if key:
        with _ALERT_LOCK:
            if now - _ALERT_LAST.get(key, 0.0) < throttle_seconds:
                return False
            _ALERT_LAST[key] = now

    def _show() -> None:
        try:
            MB_OK = 0x0
            MB_ICONWARNING = 0x30
            MB_TOPMOST = 0x40000
            MB_SETFOREGROUND = 0x10000
            flags = MB_OK | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND
            ctypes.windll.user32.MessageBoxW(0, message, title, flags)
        except Exception:  # noqa: BLE001 - 弹窗失败不应影响主流程
            pass

    threading.Thread(target=_show, daemon=True).start()
    return True


def desktop_confirm(title: str, message: str) -> bool | None:
    """同步弹出 Windows 原生二选一确认框：是=True，否=False，取消/失败=None。

    与 ``desktop_alert`` 不同，这里需要等待用户选择后继续采集流程，因此同步阻塞。
    """
    try:
        MB_YESNO = 0x4
        MB_ICONQUESTION = 0x20
        MB_TOPMOST = 0x40000
        MB_SETFOREGROUND = 0x10000
        flags = MB_YESNO | MB_ICONQUESTION | MB_TOPMOST | MB_SETFOREGROUND
        result = ctypes.windll.user32.MessageBoxW(0, message, title, flags)
    except Exception:  # noqa: BLE001 - 非 Windows / 无桌面环境时返回 None
        return None
    if result == 6:  # IDYES
        return True
    if result == 7:  # IDNO
        return False
    return None


class Notifier:
    def __init__(self, config: Config, log_path: str | Path | None = None):
        self.config = config
        self.cfg = config.notify
        self.log_path = Path(log_path) if log_path else Path(config.data_dir) / "notify.log"

    # ---------------- 对外接口 ----------------
    def send(self, title: str, text: str = "", level: str = "info") -> SendResult:
        content = f"**{title}**\n{text}" if text else f"**{title}**"
        return self._deliver(content, level)

    def alert(self, title: str, text: str = "") -> SendResult:
        return self.send(title, text, level="alert")

    def send_digest(
        self,
        stats: dict[str, Any],
        tasks: list[dict[str, Any]],
        pending: list[dict[str, Any]],
        now: datetime | None = None,
    ) -> SendResult:
        content = render_digest(stats, tasks, pending, now)
        return self._deliver(content, "digest")

    # ---------------- 内部 ----------------
    def _deliver(self, content: str, level: str) -> SendResult:
        if self.cfg.dry_run or not self.cfg.webhook_url:
            # 默认不真实发送，但必须显式标记「未发送」及原因，避免被当成已推送
            reason = "dry_run" if self.cfg.dry_run else "no_webhook"
            message = (
                "未真实发送：notify.dry_run=true（仅写入本地日志）"
                if reason == "dry_run"
                else "未真实发送：未配置 notify.webhook_url"
            )
            self._log(content, level)
            return SendResult(
                True,
                detail={
                    "dry_run": True,
                    "sent": False,
                    "reason": reason,
                    "message": message,
                    "content": content,
                },
            )

        payload = {"msgtype": "markdown", "markdown": {"content": content}}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.cfg.webhook_url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode("utf-8", "replace")
        except Exception as exc:  # 网络问题不应打断主流程
            self._log(content, f"{level}:error")
            return SendResult(False, str(exc))

        if '"errcode":0' not in body.replace(" ", ""):
            self._log(content, f"{level}:error")
            return SendResult(False, body, detail={"response": body})
        return SendResult(True, detail={"response": body})

    def _log(self, content: str, level: str) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().isoformat(timespec="seconds")
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] [{level}] {content}\n")


def render_digest(
    stats: dict[str, Any],
    tasks: list[dict[str, Any]],
    pending: list[dict[str, Any]],
    now: datetime | None = None,
) -> str:
    now = now or datetime.now()
    lines = [f"**成交副驾日报 {now:%Y-%m-%d}**", ""]
    lines.append(
        "待确认 {pending} ｜ 待办 {tasks} ｜ 会话 {sessions}".format(
            pending=stats.get("pending", 0),
            tasks=stats.get("tasks_open", 0),
            sessions=stats.get("sessions", 0),
        )
    )
    overdue = [t for t in tasks if _overdue(t.get("due_at"), now)]
    if overdue:
        lines.append(f"⚠️ 已逾期未完成 {len(overdue)} 项，请优先处理")
    usage = stats.get("usage_today") or {}
    if usage:
        lines.append(f"今日模型调用 {usage.get('calls', 0)} 次 / {usage.get('tokens', 0)} tokens")

    guard = stats.get("guard") or {}
    if guard:
        lines.append("门控：" + "，".join(f"{k}={v}" for k, v in guard.items()))
    intent = stats.get("intent") or {}
    if intent:
        lines.append("意图：" + "，".join(f"{k}={v}" for k, v in intent.items()))
    tiers = stats.get("tiers") or {}
    if tiers:
        lines.append(
            f"分层巡检：高意向 {tiers.get('high', 0)} 位 ｜ 中意向 {tiers.get('mid', 0)} 位"
        )

    if pending:
        lines.append("")
        lines.append("**🚩 待人工确认**")
        for item in pending[:5]:
            name = item.get("customer_name") or item.get("customer_id")
            msg = (item.get("customer_message") or "").replace("\n", " ")[:40]
            lines.append(f"- {name}：{msg}")

    if tasks:
        lines.append("")
        lines.append("**今日待办**")
        for task in tasks[:8]:
            flag = "（逾期）" if _overdue(task.get("due_at"), now) else ""
            lines.append(f"- {task.get('title')}{flag}")

    return "\n".join(lines)


def _overdue(due_at: Any, now: datetime) -> bool:
    text = str(due_at or "").strip()
    if len(text) < 10:
        return False
    try:
        due = datetime.fromisoformat(text.replace("/", "-")[:10])
    except ValueError:
        return False
    return due.date() < now.date()
