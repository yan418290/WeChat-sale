"""提取层公共类型与平台工具。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

CHANNEL_LABELS = {"wechat": "个人微信", "wecom": "企业微信"}


class ExtractError(RuntimeError):
    """提取失败；code 供前端区分「版本不支持」等情况。"""

    code = "extract_failed"
    hint = ""

    def __init__(self, message: str, *, code: str | None = None, hint: str = ""):
        super().__init__(message)
        if code:
            self.code = code
        self.hint = hint or self.hint


class ExtractUnsupported(ExtractError):
    """客户端版本 / 数据结构暂不支持一键提取，应引导改用文本或截图上传。"""

    code = "unsupported_version"
    hint = "请使用「粘贴聊天记录」或「上传截图识别」导入。"


class ExtractNotReady(ExtractError):
    """客户端未运行 / 未登录 / 未找到账号，用户处理后重试即可。"""

    code = "not_ready"


class ExtractUnavailable(ExtractError):
    """缺少提取工具或网络下载失败。"""

    code = "unavailable"


@dataclass
class ExtractedMessage:
    direction: str
    body: str
    occurred_at: datetime
    msg_type: str = "text"
    sender: str = ""
    source_id: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExtractedConversation:
    customer_key: str
    display_name: str
    messages: list[ExtractedMessage] = field(default_factory=list)


@dataclass
class ExtractResult:
    conversations: list[ExtractedConversation]
    warnings: list[str] = field(default_factory=list)
    note: str = ""
    account_name: str = ""


def _labels_file(data_dir: str | Path) -> Path:
    return Path(data_dir) / "extract" / "account_labels.json"


def load_account_labels(data_dir: str | Path) -> dict[str, str]:
    path = _labels_file(data_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if str(v).strip()}


def get_cached_account_label(
    data_dir: str | Path, channel: str, account_id: str, default: str = ""
) -> str:
    labels = load_account_labels(data_dir)
    return labels.get(f"{channel}:{account_id}", "") or default


def cache_account_label(
    data_dir: str | Path, channel: str, account_id: str, label: str
) -> None:
    label = str(label or "").strip()
    if not account_id or not label or label == account_id:
        return
    path = _labels_file(data_dir)
    data = load_account_labels(data_dir)
    data[f"{channel}:{account_id}"] = label
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def platform_key() -> str:
    """当前运行平台（只区分 Windows / macOS / 其他）。"""
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def platform_label(key: str | None = None) -> str:
    return {"windows": "Windows", "macos": "macOS", "linux": "Linux"}.get(
        key or platform_key(), "未知系统"
    )


def no_window_flags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def resource_file(relative: str) -> Path:
    """定位随包 / 源码中的提取器数据文件（PyInstaller 下优先 _MEIPASS）。"""
    base = Path(__file__).resolve().parent / "vendor" / "wecom"
    candidates = [base / relative]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.insert(0, Path(bundle) / "copilot" / "extract" / "vendor" / "wecom" / relative)
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def process_running(names: list[str], *, patterns: list[str] | None = None) -> bool:
    """检查本机客户端进程是否存在（用于区分未登录与版本不支持）。"""
    if sys.platform == "win32":
        try:
            out = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                timeout=10,
                creationflags=no_window_flags(),
            )
            text = (out.stdout or b"").decode("gbk", "ignore").lower()
            return any(name.lower() in text for name in names)
        except Exception:  # noqa: BLE001
            return False
    for pattern in patterns or names:
        try:
            out = subprocess.run(
                ["pgrep", "-f", pattern],
                capture_output=True,
                timeout=5,
            )
            if out.returncode == 0 and (out.stdout or b"").strip():
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def to_ts_datetime(value: Any) -> datetime | None:
    """把秒 / 毫秒时间戳归一为本地 datetime；无法解析返回 None。"""
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    if ts > 100_000_000_000_000:  # 微秒
        ts /= 1_000_000
    elif ts > 100_000_000_000:  # 毫秒
        ts /= 1000
    try:
        return datetime.fromtimestamp(ts)
    except (OverflowError, OSError, ValueError):
        return None
