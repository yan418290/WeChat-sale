"""企业微信本地聊天记录提取（Windows / macOS）。

基于 wecom-agent / wecom-ai-exporter 的解密与 protobuf 解析实现（见 vendor/wecom）。
流程：定位账号数据 → 从运行中的企微进程内存校验/取得数据库密钥 → 解密所需库 →
      读取单聊会话与消息 → 输出统一的 ExtractedConversation/ExtractedMessage。
只保留 1v1 单聊；无法确认单聊或本人身份的会话会跳过，避免把群聊 / 错误方向写入数据库。
"""

from __future__ import annotations

import contextlib
import ctypes
import io
import json
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .base import (
    ExtractError,
    ExtractNotReady,
    ExtractResult,
    ExtractUnsupported,
    ExtractedConversation,
    ExtractedMessage,
    cache_account_label,
    get_cached_account_label,
    no_window_flags,
    platform_key,
    process_running,
    resource_file,
    to_ts_datetime,
)

_SYSTEM_CTS = {4, 38, 501, 503, 1011}


def _load_vendor():
    from .vendor.wecom import export_wxwork as wxexport
    from .vendor.wecom import wxwork_crypto
    from .vendor.wecom.local_query import MessageStore

    return wxexport, wxwork_crypto, MessageStore


def _read_shared_windows(path: str) -> bytes:
    """以可共享读写方式读取正在被企微占用的数据库文件（Windows）。"""
    GENERIC_READ = 0x80000000
    SHARE_ALL = 0x07
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CreateFileW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    kernel32.ReadFile.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_void_p,
    ]
    kernel32.ReadFile.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    invalid_handle = ctypes.c_void_p(-1).value
    handle = kernel32.CreateFileW(
        path, GENERIC_READ, SHARE_ALL, None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None
    )
    if not handle or handle == invalid_handle:
        error = ctypes.get_last_error()
        if error in (2, 3):
            raise FileNotFoundError(path)
        raise OSError(error, f"CreateFileW failed: {path}")
    try:
        size = 1024 * 1024
        buf = (ctypes.c_char * size)()
        chunks: list[bytes] = []
        while True:
            read = ctypes.c_uint32(0)
            if not kernel32.ReadFile(handle, buf, size, ctypes.byref(read), None):
                raise OSError(ctypes.get_last_error(), "ReadFile failed")
            if not read.value:
                return b"".join(chunks)
            chunks.append(bytes(buf[: read.value]))
    finally:
        kernel32.CloseHandle(handle)


class WecomProvider:
    channel = "wecom"
    label = "企业微信"

    def __init__(self, data_dir: str | Path, *, account_override: str | Path | None = None):
        self.data_dir = Path(data_dir).resolve()
        self.account_override = Path(account_override) if account_override else None

    # ---------------- 平台 / 账号发现 ----------------
    @staticmethod
    def _running() -> bool:
        return process_running(
            ["WXWork.exe", "WXWork"],
            patterns=["企业微信", "WeCom", "WXWork"],
        )

    @staticmethod
    def _windows_exe() -> Path | None:
        """当前运行中的企业微信可执行文件路径（安装目录常同时是数据根目录）。"""
        if os.name != "nt":
            return None
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-Process WXWork -ErrorAction SilentlyContinue | Select-Object -First 1).Path",
                ],
                capture_output=True,
                timeout=8,
                creationflags=no_window_flags(),
            )
            lines = [
                line.strip()
                for line in (proc.stdout or b"").decode("utf-8", "ignore").splitlines()
                if line.strip()
            ]
            if lines:
                candidate = Path(lines[0])
                if candidate.is_file():
                    return candidate
        except Exception:  # noqa: BLE001
            return None
        return None

    def _win_roots(self) -> list[Path]:
        candidates: list[Path] = []
        override = os.environ.get("WECOM_WXWORK_ROOT")
        if override:
            candidates.append(Path(override).expanduser())
        candidates.append(Path.home() / "Documents" / "WXWork")
        exe = self._windows_exe()
        if exe is not None:
            candidates.append(exe.parent)
        seen: set[str] = set()
        roots: list[Path] = []
        for path in candidates:
            try:
                key = str(path.resolve()).lower()
            except OSError:
                continue
            if key in seen or not path.is_dir():
                continue
            seen.add(key)
            roots.append(path)
        return roots

    @staticmethod
    def _mac_profiles_dir() -> Path:
        return (
            Path.home()
            / "Library"
            / "Containers"
            / "com.tencent.WeWorkMac"
            / "Data"
            / "Documents"
            / "Profiles"
        )

    def _win_accounts(self) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        for root in self._win_roots():
            for entry in sorted(root.iterdir(), key=lambda p: p.name):
                if not entry.is_dir() or entry.name in seen:
                    continue
                data_dir = entry / "Data"
                if (data_dir / "message.db").is_file():
                    seen.add(entry.name)
                    out.append(
                        {
                            "id": entry.name,
                            "label": entry.name,
                            "path": str(data_dir),
                            "root": str(root),
                        }
                    )
        return out

    def _enrich_win_labels(self, accounts: list[dict[str, str]]) -> None:
        """首次检测时尽量把账号数字 ID 解析为企业微信里的本人姓名，并缓存。"""
        pending = [
            a
            for a in accounts
            if not get_cached_account_label(self.data_dir, "wecom", a["id"])
        ]
        for account in accounts:
            cached = get_cached_account_label(self.data_dir, "wecom", account["id"])
            if cached:
                account["label"] = cached
        if not pending or not self._running():
            return
        _, wxwork_crypto, _ = _load_vendor()
        groups: dict[str, list[dict[str, str]]] = {}
        for account in pending:
            groups.setdefault(str(account.get("root") or ""), []).append(account)
        for root, items in groups.items():
            if not root or not Path(root).is_dir():
                continue
            tmp_dir = Path(tempfile.mkdtemp(prefix="copilot-wecom-label-"))
            try:
                key_file = tmp_dir / "wxwork_keys.json"
                try:
                    keys = self._scan_win_keys(Path(root), key_file, scan_seconds=8)
                except ExtractError:
                    continue
                for account in items:
                    key_hex = keys.get(account["id"]) or ""
                    user_db = Path(account["path"]) / "user.db"
                    if not key_hex or not user_db.is_file():
                        continue
                    out = tmp_dir / f"user_{account['id']}.db"
                    try:
                        wxwork_crypto.decrypt_database(
                            user_db, out, bytes.fromhex(key_hex), reader=_read_shared_windows
                        )
                        conn = sqlite3.connect(out)
                        try:
                            row = conn.execute(
                                "SELECT name FROM user_table WHERE CAST(id AS TEXT)=?",
                                (account["id"],),
                            ).fetchone()
                        finally:
                            conn.close()
                    except Exception:  # noqa: BLE001
                        continue
                    name = str(row[0]).strip() if row and row[0] else ""
                    if name:
                        account["label"] = name
                        cache_account_label(self.data_dir, "wecom", account["id"], name)
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

    def _mac_accounts(self) -> list[dict[str, str]]:
        root = self._mac_profiles_dir()
        if not root.is_dir():
            return []
        out: list[dict[str, str]] = []
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and (entry / "Messages1" / "Info.db").is_file():
                out.append({"id": entry.name, "label": entry.name, "path": str(entry)})
        return out

    def _accounts(self) -> list[dict[str, str]]:
        if platform_key() == "windows":
            return self._win_accounts()
        if platform_key() == "macos":
            return self._mac_accounts()
        return []

    @staticmethod
    def _mac_version() -> str:
        for path in (
            Path("/Applications/企业微信.app/Contents/Info.plist"),
            Path("/Applications/WeCom.app/Contents/Info.plist"),
            Path("/Applications/WeWork.app/Contents/Info.plist"),
        ):
            try:
                if path.is_file():
                    with path.open("rb") as fh:
                        info = plistlib.load(fh)
                    version = str(info.get("CFBundleShortVersionString") or "")
                    if version:
                        return version
            except Exception:  # noqa: BLE001
                continue
        return ""

    # ---------------- 检测 ----------------
    def describe(self) -> dict[str, Any]:
        plat = platform_key()
        info: dict[str, Any] = {
            "name": self.channel,
            "label": self.label,
            "platform": plat,
            "status": "ready",
            "message": "",
            "version": self._mac_version() if plat == "macos" else "",
            "accounts": [],
        }
        if plat not in ("windows", "macos"):
            info.update(status="unavailable", message="当前系统暂不支持一键导入企业微信")
            return info
        accounts = self._accounts()
        if plat == "windows":
            self._enrich_win_labels(accounts)
        else:
            for account in accounts:
                cached = get_cached_account_label(self.data_dir, "wecom", account["id"])
                if cached:
                    account["label"] = cached
        if not accounts:
            if self._running():
                info.update(
                    status="unsupported",
                    message="未找到可读取的企业微信本地账号数据，当前版本可能暂不支持一键导入，请改用文本 / 截图上传。",
                )
            else:
                info.update(
                    status="not_ready",
                    message="未检测到企业微信账号数据，请先打开并登录电脑版企业微信。",
                )
            return info
        info["accounts"] = [{"id": a["id"], "label": a.get("label") or a["id"]} for a in accounts]
        return info

    # ---------------- 入口 ----------------
    def extract(self, account: str, *, since: datetime | None = None) -> ExtractResult:
        account = str(account or "").strip()
        if not account:
            raise ExtractError("请选择要导入的企业微信账号")
        if platform_key() == "windows":
            return self._extract_windows(account, since)
        if platform_key() == "macos":
            return self._extract_macos(account, since)
        raise ExtractUnsupported("当前系统暂不支持一键导入企业微信")

    # ---------------- Windows ----------------
    def _scan_win_keys(
        self, root: Path, out_file: Path, scan_seconds: int = 60
    ) -> dict[str, str]:
        script = resource_file("windows/find_all_keys.ps1")
        if not script.is_file():
            raise ExtractUnsupported("缺少企业微信密钥扫描组件，请改用文本 / 截图上传")
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-WxRoot",
            str(root),
            "-OutFile",
            str(out_file),
        ]
        env = os.environ.copy()
        env["WECOM_SCAN_SECONDS"] = str(int(scan_seconds))
        try:
            subprocess.run(
                cmd,
                capture_output=True,
                timeout=240,
                env=env,
                creationflags=no_window_flags(),
            )
        except subprocess.TimeoutExpired:
            if not out_file.is_file():
                raise ExtractUnsupported("扫描企业微信数据超时，请确认已登录后重试或改用文本 / 截图上传")
        except OSError as exc:
            raise ExtractUnsupported(f"无法调用系统组件读取企业微信：{exc}") from exc
        if not out_file.is_file():
            if not self._running():
                raise ExtractNotReady("企业微信客户端未运行，请先登录并保持后台运行")
            raise ExtractUnsupported("未能读取当前企业微信的数据，当前版本可能暂不支持一键导入")
        try:
            raw = json.loads(out_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ExtractUnsupported("企业微信密钥校验失败，当前版本可能暂不支持一键导入") from exc
        if not isinstance(raw, dict):
            raw = {}
        return {str(k): str(v) for k, v in raw.items() if str(v).strip()}

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        return conn

    def _load_win_names(self, dec_dir: Path) -> tuple[dict[str, str], dict[str, str]]:
        users: dict[str, str] = {}
        user_db = dec_dir / "user.db"
        if user_db.is_file():
            try:
                conn = self._connect(user_db)
                try:
                    for row in conn.execute("SELECT id, name FROM user_table"):
                        if row[1]:
                            users[str(row[0])] = str(row[1])
                    try:
                        for row in conn.execute("SELECT wxid, name FROM wechat_contactV1"):
                            if row[1] and str(row[1]) != "-":
                                users.setdefault(str(row[0]), str(row[1]))
                    except sqlite3.Error:
                        pass
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
        convs: dict[str, str] = {}
        session_db = dec_dir / "session.db"
        if session_db.is_file():
            try:
                conn = self._connect(session_db)
                try:
                    for row in conn.execute("SELECT id, name FROM conversation_table"):
                        if row[1]:
                            convs[str(row[0])] = str(row[1])
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
        return users, convs

    def _extract_windows(self, account: str, since: datetime | None) -> ExtractResult:
        wxexport, wxwork_crypto, MessageStore = _load_vendor()
        accounts = {a["id"]: a for a in self._win_accounts()}
        target = accounts.get(account)
        if not target:
            raise ExtractNotReady("未找到该企业微信账号的本地数据，请确认已登录并同步过消息")
        root = Path(target.get("root") or "")
        if not root.is_dir():
            raise ExtractNotReady("未定位到企业微信数据目录，请确认已登录并同步过消息")
        data_dir = Path(target["path"])
        tmp_dir = Path(tempfile.mkdtemp(prefix="copilot-wecom-"))
        try:
            key_file = tmp_dir / "wxwork_keys.json"
            keys = self._scan_win_keys(root, key_file)
            key_hex = keys.get(account) or ""
            if not key_hex:
                if not self._running():
                    raise ExtractNotReady("企业微信客户端未运行，请先登录并保持后台运行")
                raise ExtractUnsupported("未匹配到当前企业微信账号的数据库密钥，当前版本可能暂不支持一键导入")
            key = bytes.fromhex(key_hex)
            dec_dir = tmp_dir / "dec"
            dec_dir.mkdir()
            for name in ("message.db", "session.db", "user.db"):
                src = data_dir / name
                if not src.is_file():
                    continue
                out = dec_dir / name
                try:
                    wxwork_crypto.decrypt_database(src, out, key, reader=_read_shared_windows)
                except Exception as exc:  # noqa: BLE001
                    if name == "message.db":
                        raise ExtractUnsupported(
                            f"企业微信数据库校验失败，当前版本可能暂不支持一键导入（{exc}）"
                        ) from exc
            message_db = dec_dir / "message.db"
            if not message_db.is_file():
                raise ExtractUnsupported("缺少可解密的企业微信消息库，请确认已登录并同步过消息")
            users, convs = self._load_win_names(dec_dir)
            conn = self._connect(message_db)
            try:
                try:
                    store = MessageStore(
                        conn,
                        users=users,
                        conversations=convs,
                        platform="windows",
                        sender=lambda sid: _resolve_win_sender(sid, users),
                    )
                except (ValueError, sqlite3.Error) as exc:
                    raise ExtractUnsupported(
                        f"企业微信消息库结构暂不支持一键导入（{exc}）"
                    ) from exc
                result = _collect_conversations(
                    store,
                    {str(k): v for k, v in users.items()},
                    {str(k): v for k, v in convs.items()},
                    since=since,
                    account=account,
                )
                account_name = (
                    result.account_name
                    or users.get(account)
                    or get_cached_account_label(self.data_dir, "wecom", account)
                    or account
                )
                result.account_name = str(account_name).strip() or account
                if result.account_name != account:
                    cache_account_label(
                        self.data_dir, "wecom", account, result.account_name
                    )
                return result
            finally:
                conn.close()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ---------------- macOS ----------------
    def _capture_mac_keys(self, profile: Path, tmp_dir: Path) -> list[bytes]:
        from .vendor.wecom.macos import find_key_fast

        key_file = tmp_dir / "wxwork_keys.json"
        tools_dir = self.data_dir / "extract" / "tools" / "wecom"
        tools_dir.mkdir(parents=True, exist_ok=True)
        find_key_fast.PROFILE = str(profile)
        find_key_fast.OUT = str(key_file)
        find_key_fast.LIB = str(tools_dir / "validate.dylib")
        find_key_fast.SRC = str(resource_file("macos/validate.c"))
        sink = io.StringIO()
        failure = ""
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            try:
                find_key_fast.main()
            except SystemExit as exc:
                failure = str(exc)
            except Exception as exc:  # noqa: BLE001
                failure = str(exc)
        if not key_file.is_file():
            if not self._running():
                raise ExtractNotReady("企业微信客户端未运行，请先登录并保持后台运行")
            raise ExtractUnsupported(
                f"未能读取企业微信数据密钥，当前版本可能暂不支持一键导入（{failure[:100] or '扫描失败'}）"
            )
        try:
            raw = json.loads(key_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ExtractUnsupported("企业微信密钥校验失败，当前版本可能暂不支持一键导入") from exc
        keys: list[bytes] = []
        if isinstance(raw, dict):
            for value in raw.values():
                text = str(value).strip()
                try:
                    blob = bytes.fromhex(text)
                except ValueError:
                    continue
                if len(blob) == 16 and blob not in keys:
                    keys.append(blob)
        if not keys:
            raise ExtractUnsupported("未匹配到有效的企业微信数据库密钥，当前版本可能暂不支持一键导入")
        return keys

    def _extract_macos(self, account: str, since: datetime | None) -> ExtractResult:
        wxexport, wxwork_crypto, MessageStore = _load_vendor()
        accounts = {a["id"]: a for a in self._mac_accounts()}
        target = accounts.get(account)
        if not target:
            raise ExtractNotReady("未找到该企业微信账号的本地数据，请确认已登录并同步过消息")
        profile = Path(target["path"])
        tmp_dir = Path(tempfile.mkdtemp(prefix="copilot-wecom-"))
        try:
            keys = self._capture_mac_keys(profile, tmp_dir)
            dec_dir = tmp_dir / "dec"
            for rel in ("Messages1/Info.db", "Messages1/Session.db"):
                src = profile / rel
                if not src.is_file():
                    continue
                with src.open("rb") as fh:
                    page1 = fh.read(4096)
                out = dec_dir / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                if page1[:16] == b"SQLite format 3\x00":
                    shutil.copy2(src, out)
                    continue
                matched = next((k for k in keys if wxwork_crypto.verify_key(k, page1)), None)
                if matched is None:
                    if rel.endswith("Info.db"):
                        raise ExtractUnsupported("企业微信数据库密钥校验失败，当前版本可能暂不支持一键导入")
                    continue
                try:
                    wxwork_crypto.decrypt_database(src, out, matched)
                except Exception as exc:  # noqa: BLE001
                    if rel.endswith("Info.db"):
                        raise ExtractUnsupported(
                            f"企业微信数据库解密失败，当前版本可能暂不支持一键导入（{exc}）"
                        ) from exc
            info_path = dec_dir / "Messages1" / "Info.db"
            if not info_path.is_file():
                raise ExtractUnsupported("缺少可解密的企业微信消息库，请确认已登录并同步过消息")
            users: dict[Any, Any] = {}
            try:
                users = wxexport._load_user_names(str(info_path))
            except Exception:  # noqa: BLE001
                users = {}
            conn = self._connect(info_path)
            try:
                try:
                    store = MessageStore(conn, users=users, platform="macos")
                except (ValueError, sqlite3.Error) as exc:
                    raise ExtractUnsupported(
                        f"企业微信消息库结构暂不支持一键导入（{exc}）"
                    ) from exc
                result = _collect_conversations(
                    store,
                    {str(k): v for k, v in users.items()},
                    {},
                    since=since,
                    account=account,
                )
                account_name = (
                    result.account_name
                    or get_cached_account_label(self.data_dir, "wecom", account)
                    or account
                )
                result.account_name = str(account_name).strip() or account
                if result.account_name != account:
                    cache_account_label(
                        self.data_dir, "wecom", account, result.account_name
                    )
                return result
            finally:
                conn.close()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _resolve_win_sender(sender_id: Any, users: dict[str, str]) -> str:
    sid = str(sender_id)
    if sid in users:
        return users[sid]
    if sid.isdigit() and len(sid) < 12:
        return sid
    return sid


def _parse_direct_pair(conv_id: str) -> list[str] | None:
    if not str(conv_id).startswith("S:"):
        return None
    parts = [p for p in str(conv_id)[2:].split("_") if p]
    if len(parts) == 2:
        return parts
    return None


def _infer_self_uid(
    convs: list[dict[str, Any]],
    users: dict[str, str],
    conv_names: dict[str, str],
) -> str | None:
    pair_counts: Counter[str] = Counter()
    name_votes: Counter[str] = Counter()
    for conv in convs:
        cid = str(conv.get("id") or "")
        pair = _parse_direct_pair(cid)
        if not pair:
            continue
        pair_counts.update(pair)
        conv_name = str(conv.get("name") or conv_names.get(cid) or "")
        a, b = pair
        name_a, name_b = users.get(a, ""), users.get(b, "")
        if conv_name:
            if name_a and conv_name == name_a and conv_name != name_b:
                name_votes[b] += 1
            elif name_b and conv_name == name_b and conv_name != name_a:
                name_votes[a] += 1
    if name_votes:
        best = name_votes.most_common(1)[0][0]
        return best
    if pair_counts:
        ranked = pair_counts.most_common()
        if len(ranked) == 1 or ranked[0][1] > ranked[1][1]:
            return ranked[0][0]
    return None


def _message_type(content_type: Any) -> str:
    try:
        ct = int(content_type or 0)
    except (TypeError, ValueError):
        return "text"
    if ct == 14:
        return "image"
    if ct == 16:
        return "voice"
    if ct == 15:
        return "file"
    if ct == 29:
        return "video"
    return "text"


def _is_system_row(row: dict[str, Any]) -> bool:
    try:
        ct = int(row.get("type_code") or 0)
    except (TypeError, ValueError):
        ct = 0
    if ct in _SYSTEM_CTS:
        return True
    label = str(row.get("type") or "")
    return label in ("系统通知", "系统", "协作事件", "事件")


def _collect_conversations(
    store: Any,
    users: dict[str, str],
    conv_names: dict[str, str],
    *,
    since: datetime | None,
    account: str,
) -> ExtractResult:
    convs = store.conversations()
    raw_rows: dict[str, list[dict[str, Any]]] = {}
    for conv in convs:
        cid = str(conv.get("id") or "")
        if not cid:
            continue
        try:
            rows = [row for row in store.iter_messages(conversation=cid) if not _is_system_row(row)]
        except Exception:  # noqa: BLE001
            continue
        if rows:
            raw_rows[cid] = rows
    # 用消息里的发送者昵称补齐联系人映射（部分库 user.db 缺名字），再推断本人 uid
    enriched_users = dict(users)
    for rows in raw_rows.values():
        for row in rows:
            sid = str(row.get("sender_id") or "")
            name = str(row.get("sender") or "").strip()
            if sid and name and not enriched_users.get(sid):
                enriched_users[sid] = name

    self_uid = _infer_self_uid(convs, enriched_users, conv_names)
    if self_uid is None:
        presence: Counter[str] = Counter()
        for rows in raw_rows.values():
            for sid in {str(r.get("sender_id") or "") for r in rows}:
                if sid:
                    presence[sid] += 1
        if presence:
            ranked = presence.most_common()
            if len(ranked) == 1 or ranked[0][1] > ranked[1][1]:
                self_uid = ranked[0][0]

    conversations: list[ExtractedConversation] = []
    warnings: list[str] = []
    since_ts = since.timestamp() if since else None
    for conv in convs:
        cid = str(conv.get("id") or "")
        rows = raw_rows.get(cid) or []
        if not rows:
            continue
        pair = _parse_direct_pair(cid)
        participants = {str(r.get("sender_id") or "") for r in rows if str(r.get("sender_id") or "")}
        other: str | None = None
        if pair:
            if self_uid in pair:
                other = pair[0] if pair[1] == self_uid else pair[1]
            else:
                conv_name = str(conv.get("name") or conv_names.get(cid) or "")
                a, b = pair
                if conv_name and conv_name == enriched_users.get(a) and conv_name != enriched_users.get(b):
                    other, self_uid = a, b
                elif conv_name and conv_name == enriched_users.get(b) and conv_name != enriched_users.get(a):
                    other, self_uid = b, a
                elif self_uid is None:
                    other = pair[0]
            if pair and other:
                # 单聊会话只保留会话双方的消息，过滤通知/系统号
                allowed = set(pair)
                rows = [r for r in rows if str(r.get("sender_id") or "") in allowed]
        if not other:
            # 只接受可确认的单聊会话 ID（S:本人_对方）；群聊 / 其他格式一律不导入
            continue
        display_name = str(conv.get("name") or conv_names.get(cid) or "").strip()
        if not display_name or display_name == cid or display_name == other:
            display_name = enriched_users.get(other) or other
        messages: list[ExtractedMessage] = []
        for row in rows:
            occurred = to_ts_datetime(row.get("send_time"))
            if occurred is None:
                continue
            if since_ts is not None and occurred.timestamp() < since_ts:
                continue
            sender_id = str(row.get("sender_id") or "")
            direction = "outbound" if self_uid and sender_id == self_uid else "inbound"
            body = str(row.get("content") or "").strip()
            if not body:
                body = f"[{row.get('type') or '消息'}]"
            table = str(row.get("table") or "message")
            local_id = str(row.get("local_id") if row.get("local_id") is not None else "")
            server_id = str(row.get("server_id") if row.get("server_id") is not None else "0")
            source_id = f"wecom:{cid}:{table}:{local_id}:{server_id}"
            sender = str(row.get("sender") or "").strip()
            if not sender:
                sender = "我" if direction == "outbound" else display_name
            meta = {
                "source": "local_extract_wecom",
                "account": account,
                "conversation_id": cid,
                "sender_id": sender_id,
                "sender_name": sender,
                "type_code": row.get("type_code"),
                "type_label": str(row.get("type") or ""),
                "local_id": local_id,
                "server_id": server_id,
                "table": table,
            }
            messages.append(
                ExtractedMessage(
                    direction=direction,
                    body=body,
                    occurred_at=occurred,
                    msg_type=_message_type(row.get("type_code")),
                    sender=sender,
                    source_id=source_id,
                    meta=meta,
                )
            )
        if messages:
            messages.sort(key=lambda m: m.occurred_at)
            conversations.append(
                ExtractedConversation(
                    customer_key=other,
                    display_name=display_name,
                    messages=messages,
                )
            )
    account_name = str(enriched_users.get(self_uid or "", "") or "")
    return ExtractResult(
        conversations=conversations,
        warnings=warnings,
        account_name=account_name,
    )
