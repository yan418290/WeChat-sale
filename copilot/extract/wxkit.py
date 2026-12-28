"""个人微信（微信 4.x）本机记录提取：封装 wxkit CLI。

- 自动下载固定版本 wxkit 到用户数据目录（校验 SHA-256），也支持 PATH / 环境变量
  WXKIT_BIN 指定已有二进制。
- 只导出 1v1 单聊（sessions kind=person，排除群聊 / 公众号 / 系统会话）。
- 通过 wxkit 的 key sync 从运行中的微信进程内存校验并取得数据库密钥；失败时
  区分「微信未运行」与「版本 / 数据不支持」，后者交给上层提示改用文本/截图上传。
"""

from __future__ import annotations

import hashlib
import json
import os
import platform as py_platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from ..chatscan import should_skip_conversation
from .base import (
    ExtractError,
    ExtractNotReady,
    ExtractResult,
    ExtractUnavailable,
    ExtractUnsupported,
    ExtractedConversation,
    ExtractedMessage,
    cache_account_label,
    get_cached_account_label,
    no_window_flags,
    platform_key,
    process_running,
    to_ts_datetime,
)

WXKIT_TAG = "v0.10.1"
_WXKIT_ASSETS = {
    ("windows", "x86_64"): (
        "wxkit-x86_64-windows.zip",
        "554c1bac0880a4f4788b900e66a9b59f98e994403ee7806763fabd8bc5b8e102",
    ),
    ("macos", "arm64"): (
        "wxkit-aarch64-apple-darwin.tar.gz",
        "2e5063c92afd35135ec8ab47e1543c82ec67c5c4240f73852352760b97b42607",
    ),
    ("macos", "x86_64"): (
        "wxkit-x86_64-apple-darwin.tar.gz",
        "e519b76d8999f1bf6bc8280ae54ffa63471bc0e5eb7ceb65c43040c5e6d9db9e",
    ),
}

_SKIP_USERNAMES = {
    "filehelper",
    "weixin",
    "mphelper",
    "floatbottle",
    "fmessage",
    "medianote",
    "newsapp",
    "notifymessage",
    "brandsessionholder",
    "brandservicesessionholder",
    "@placeholder_foldgroup",
}


def _machine() -> str:
    raw = (py_platform.machine() or "").lower()
    if raw in ("arm64", "aarch64"):
        return "arm64"
    return "x86_64"


def _wxkit_platform() -> str:
    plat = platform_key()
    return "macos" if plat == "macos" else "windows"


def _download(url: str, dest: Path, timeout: float = 90.0, headers: dict[str, str] | None = None) -> None:
    import time

    req_headers = {"User-Agent": "heihu-copilot-wxkit"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    deadline = time.monotonic() + timeout
    chunks: list[bytes] = []
    with urllib.request.urlopen(req, timeout=20) as resp:
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError("下载 wxkit 超时")
            block = resp.read(65536)
            if not block:
                break
            chunks.append(block)
    dest.write_bytes(b"".join(chunks))


def _system_download(
    url: str, dest: Path, headers: dict[str, str], timeout: float = 240.0
) -> None:
    """用系统自带的 PowerShell / curl 下载（能继承系统代理，比 urllib 在部分网络下可靠）。"""
    if dest.exists():
        dest.unlink()
    if os.name == "nt":
        script = dest.with_suffix(dest.suffix + ".ps1")
        script.write_text(
            "$ProgressPreference='SilentlyContinue'\n"
            f"$Url = '{url}'\n"
            f"$Out = '{dest}'\n"
            f"$Ua = '{headers.get('User-Agent', 'heihu-copilot-wxkit')}'\n"
            f"$Accept = '{headers.get('Accept', '')}'\n"
            "$h=@{'User-Agent'=$Ua}\n"
            "if($Accept){$h['Accept']=$Accept}\n"
            "Invoke-WebRequest -Uri $Url -Headers $h -OutFile $Out -UseBasicParsing -TimeoutSec 240\n",
            encoding="utf-8-sig",
        )
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script),
                ],
                capture_output=True,
                timeout=timeout,
                creationflags=no_window_flags(),
            )
            if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size == 0:
                raise ExtractUnavailable("PowerShell 下载失败")
        finally:
            script.unlink(missing_ok=True)
        return
    cmd = ["curl", "-fL", "--max-time", str(int(timeout - 10)), "-A", headers.get("User-Agent", "heihu-copilot-wxkit")]
    if headers.get("Accept"):
        cmd += ["-H", f"Accept: {headers['Accept']}"]
    cmd += ["-o", str(dest), url]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ExtractUnavailable(f"curl 下载失败：{exc}") from exc
    if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size == 0:
        raise ExtractUnavailable("curl 下载失败")


def _download_release_asset(filename: str, dest: Path, timeout: float = 45.0) -> None:
    """优先通过 api.github.com 的 release asset 接口下载（直连 github.com 不稳定）。"""
    release_url = (
        f"https://api.github.com/repos/liusheng22/wxkit/releases/tags/{WXKIT_TAG}"
    )
    api_headers = {
        "User-Agent": "heihu-copilot-wxkit",
        "Accept": "application/vnd.github+json",
    }
    urls: list[tuple[str, dict[str, str]]] = []
    try:
        req = urllib.request.Request(release_url, headers=api_headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            release = json.loads(resp.read().decode("utf-8", "replace"))
        for asset in release.get("assets") or []:
            if not isinstance(asset, dict) or asset.get("name") != filename:
                continue
            if asset.get("url"):
                urls.append(
                    (
                        str(asset["url"]),
                        {**api_headers, "Accept": "application/octet-stream"},
                    )
                )
            if asset.get("browser_download_url"):
                urls.append((str(asset["browser_download_url"]), api_headers))
            break
    except Exception:  # noqa: BLE001 - API 不可达时回退直连地址
        pass
    urls.append(
        (
            f"https://github.com/liusheng22/wxkit/releases/download/{WXKIT_TAG}/{filename}",
            api_headers,
        )
    )
    last_error: Exception | None = None
    seen: set[str] = set()
    for url, headers in urls:
        if url in seen:
            continue
        seen.add(url)
        try:
            _system_download(url, dest, headers, timeout=timeout * 3)
            return
        except Exception as exc:  # noqa: BLE001
            last_error = exc
        try:
            _download(url, dest, timeout=min(timeout, 20), headers=headers)
            return
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise ExtractUnavailable(f"下载 wxkit 失败：{last_error}")


class WxkitProvider:
    channel = "wechat"
    label = "个人微信"

    def __init__(
        self,
        data_dir: str | Path,
        *,
        binary: str | Path | None = None,
        platform_override: str | None = None,
    ):
        self.data_dir = Path(data_dir).resolve()
        self._binary_override = Path(binary) if binary else None
        self._platform_override = platform_override
        self._root_cache: Path | None = None
        self._root_checked = False
        self._exe_cache: Path | None = None
        self._exe_checked = False

    # ---------------- 平台 / 工具 ----------------
    def _platform(self) -> str:
        return self._platform_override or _wxkit_platform()

    def _machine_key(self) -> str:
        return _machine()

    def _tool_dir(self) -> Path:
        return self.data_dir / "extract" / "tools" / "wxkit" / WXKIT_TAG

    def _binary_path(self) -> Path | None:
        exe = "wxkit.exe" if os.name == "nt" else "wxkit"
        for env_name in ("WXKIT_BIN", "COPILOT_WXKIT_BIN"):
            value = os.environ.get(env_name)
            if value and Path(value).is_file():
                return Path(value)
        if self._binary_override and Path(self._binary_override).is_file():
            return Path(self._binary_override)
        # 本地构建产物：源码运行 / 开发时可直接复用 build 脚本下载的 wxkit
        repo_root = Path(__file__).resolve().parents[2]
        dev_tool = repo_root / ".build" / "tools" / "wxkit" / exe
        if dev_tool.is_file():
            return dev_tool
        # 构建时随包附带的 wxkit（用户无需首次下载）
        tools_dir = Path(__file__).resolve().parent / "tools"
        for candidate in (tools_dir / exe, tools_dir / "wxkit" / exe):
            if candidate.is_file():
                return candidate
        bundle = getattr(sys, "_MEIPASS", None)
        if bundle:
            meipass_tools = Path(bundle) / "copilot" / "extract" / "tools"
            for candidate in (meipass_tools / exe, meipass_tools / "wxkit" / exe):
                if candidate.is_file():
                    return candidate
        cached = self._tool_dir() / exe
        if cached.is_file():
            return cached
        found = shutil.which("wxkit")
        return Path(found) if found else None

    def _download_binary(self) -> Path:
        plat = self._platform()
        key = (plat, self._machine_key())
        asset = _WXKIT_ASSETS.get(key)
        if asset is None:
            raise ExtractUnavailable(f"当前系统（{plat}/{self._machine_key()}）暂不支持一键导入个人微信")
        filename, expected = asset
        target_dir = self._tool_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        exe = "wxkit.exe" if os.name == "nt" else "wxkit"
        target = target_dir / exe
        if target.is_file():
            return target
        tmp_dir = Path(tempfile.mkdtemp(prefix="copilot-wxkit-"))
        try:
            archive = tmp_dir / filename
            try:
                _download_release_asset(filename, archive, timeout=45.0)
            except ExtractError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ExtractUnavailable(
                    "下载 wxkit 工具失败，请检查网络后重试；也可以手动安装 wxkit 并加入 PATH"
                ) from exc
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            if digest != expected:
                raise ExtractUnavailable("下载的 wxkit 校验失败，已拒绝执行")
            unpack = tmp_dir / "unpack"
            unpack.mkdir()
            if filename.endswith(".zip"):
                with zipfile.ZipFile(archive) as zf:
                    zf.extractall(unpack)
            else:
                with tarfile.open(archive, "r:gz") as tf:
                    for member in tf.getmembers():
                        if not member.isfile():
                            continue
                        name = Path(member.name).name
                        if not name:
                            continue
                        src = tf.extractfile(member)
                        if src is None:
                            continue
                        (unpack / name).write_bytes(src.read())
            found = None
            for path in unpack.rglob("*"):
                if path.is_file() and path.name.lower() == exe:
                    found = path
                    break
            if found is None:
                raise ExtractUnavailable("wxkit 压缩包内未找到可执行文件")
            shutil.copy2(found, target)
            try:
                target.chmod(0o755)
            except OSError:
                pass
            return target
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _ensure_tool(self) -> Path:
        binary = self._binary_path()
        if binary:
            return binary
        return self._download_binary()

    def _run(
        self,
        binary: Path,
        args: list[str],
        *,
        timeout: float = 180.0,
        raise_on_error: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        cmd = [str(binary), *self._data_flag(), *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=no_window_flags(),
            )
        except subprocess.TimeoutExpired as exc:
            raise ExtractError("调用 wxkit 超时，请确认微信客户端已登录并保持运行") from exc
        except OSError as exc:
            raise ExtractUnavailable(f"无法启动 wxkit：{exc}") from exc
        if raise_on_error and proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise ExtractError(detail or f"wxkit 执行失败（退出码 {proc.returncode}）")
        return proc

    def _run_json(self, binary: Path, args: list[str], *, timeout: float = 180.0) -> Any:
        proc = self._run(binary, args, timeout=timeout)
        text = (proc.stdout or "").strip()
        if not text:
            raise ExtractError((proc.stderr or "wxkit 未返回结果").strip())
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ExtractError(f"wxkit 返回格式无法解析：{text[:200]}") from exc

    @staticmethod
    def _as_list(payload: Any, key: str = "") -> list[Any]:
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            if key and isinstance(payload.get(key), list):
                return payload[key]
            for value in payload.values():
                if isinstance(value, list):
                    return value
        return []

    @staticmethod
    def _self_wxid(account: str) -> str:
        """账号目录名通常是 <本人wxid>_<4位hex>，去掉随机后缀得到本人 wxid。"""
        account = str(account or "").strip()
        stripped = re.sub(r"_[0-9a-fA-F]{4}$", "", account)
        return stripped or account

    def _resolve_label(self, binary: Path | None, account: str, *, retry: bool = False) -> str:
        cached = get_cached_account_label(self.data_dir, "wechat", account)
        if cached:
            return cached
        if binary is None:
            return account
        self_wxid = self._self_wxid(account)
        try:
            payload = self._run_json(
                binary,
                [
                    "contacts",
                    "detail",
                    self_wxid,
                    "--wxid",
                    account,
                    "--json",
                    "--no-interactive",
                ],
                timeout=12 if not retry else 25,
            )
        except ExtractError:
            return account
        name = ""
        if isinstance(payload, dict):
            name = str(
                payload.get("remark")
                or payload.get("nick_name")
                or payload.get("display_name")
                or ""
            ).strip()
        if not name:
            return account
        cache_account_label(self.data_dir, "wechat", account, name)
        return name

    # ---------------- 检测 ----------------
    def _running(self) -> bool:
        return process_running(
            ["Weixin.exe", "WeChat.exe"],
            patterns=["Weixin", "WeChat"],
        )

    def _running_exe(self) -> Path | None:
        if self._exe_checked:
            return self._exe_cache
        self._exe_checked = True
        self._exe_cache = None
        if os.name == "nt":
            try:
                proc = subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-Command",
                        "(Get-Process Weixin,WeChat -ErrorAction SilentlyContinue | Select-Object -First 1).Path",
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
                if lines and Path(lines[0]).is_file():
                    self._exe_cache = Path(lines[0])
                    return self._exe_cache
            except Exception:  # noqa: BLE001
                return None
            return None
        for candidate in (
            Path("/Applications/WeChat.app/Contents/MacOS/WeChat"),
            Path("/Applications/Weixin.app/Contents/MacOS/Weixin"),
        ):
            if candidate.is_file():
                self._exe_cache = candidate
                return candidate
        return None

    @staticmethod
    def _has_account_dirs(root: Path) -> bool:
        try:
            return root.is_dir() and any(
                (child / "db_storage").is_dir() or (child / "contact").is_dir()
                for child in root.iterdir()
                if child.is_dir()
            )
        except OSError:
            return False

    def _find_wechat_root(self) -> Path | None:
        """定位微信 4.x 的 xwechat_files 目录（支持自定义安装/数据路径）。"""
        if self._root_checked:
            return self._root_cache
        candidates: list[Path] = []
        env_root = os.environ.get("WXKIT_WECHAT_DATA_DIR")
        if env_root:
            candidates.append(Path(env_root).expanduser())
        for name in ("xwechat_files",):
            candidates.append(Path.home() / "Documents" / name)
            candidates.append(Path.home() / name)
        mac_container = (
            Path.home()
            / "Library"
            / "Containers"
            / "com.tencent.xinWeChat"
            / "Data"
            / "Documents"
            / "xwechat_files"
        )
        candidates.append(mac_container)
        exe = self._running_exe()
        if exe is not None:
            node = exe.parent
            for _ in range(5):
                candidates.append(node / "xwechat_files")
                if node.parent == node:
                    break
                node = node.parent
        seen: set[str] = set()
        for path in candidates:
            try:
                key = str(path.resolve()).lower()
            except OSError:
                continue
            if key in seen:
                continue
            seen.add(key)
            if self._has_account_dirs(path):
                self._root_cache = path
                self._root_checked = True
                return path
        return None

    def _legacy_wechat_present(self) -> bool:
        if self._find_wechat_root() is not None:
            return False
        home = Path.home()
        candidates = [
            home / "Documents" / "WeChat Files",
            home / "Documents" / "WeChatFiles",
        ]
        exe = self._running_exe()
        if exe is not None:
            node = exe.parent
            for _ in range(4):
                candidates.append(node / "WeChat Files")
                candidates.append(node / "WeChatFiles")
                node = node.parent
        return any(path.exists() for path in candidates)

    def _data_flag(self) -> list[str]:
        flags: list[str] = []
        root = self._find_wechat_root()
        if root is not None:
            flags.extend(["--wechat-data-dir", str(root)])
        exe = self._running_exe()
        if exe is not None:
            flags.extend(["--wechat-bin", str(exe)])
        return flags

    def describe(self, *, download: bool = False) -> dict[str, Any]:
        info: dict[str, Any] = {
            "name": self.channel,
            "label": self.label,
            "platform": platform_key(),
            "status": "ready",
            "message": "",
            "version": "",
            "accounts": [],
        }
        if platform_key() == "linux" and not self._platform_override:
            info.update(status="unavailable", message="当前系统暂不支持一键导入个人微信")
            return info
        if self._legacy_wechat_present():
            info.update(
                status="unsupported",
                message="检测到旧版微信 3.x 数据；当前一键导入仅支持微信 4.x，请改用文本 / 截图上传，或升级微信后重试。",
            )
            return info
        binary = self._binary_path()
        if binary is None:
            if not download:
                info.update(
                    status="unavailable",
                    message="尚未安装 wxkit 提取工具；点击右上角「重新检测」自动下载（约 5 MB），或手动安装 wxkit 并加入 PATH。",
                )
                return info
            try:
                binary = self._download_binary()
            except ExtractUnavailable as exc:
                info.update(status="unavailable", message=str(exc))
                return info
            except Exception as exc:  # noqa: BLE001
                info.update(status="unavailable", message=f"下载 wxkit 失败：{exc}")
                return info
        try:
            payload = self._run_json(
                binary,
                ["accounts", "--json", "--no-interactive"],
                timeout=45,
            )
        except ExtractError as exc:
            detail = str(exc)
            if self._running():
                info.update(
                    status="unsupported",
                    message=f"未找到可读取的微信 4.x 账号数据（{detail[:120]}），当前版本可能暂不支持一键导入。",
                )
            else:
                info.update(
                    status="not_ready",
                    message="未检测到已登录的微信 4.x 账号，请先打开并登录电脑版微信。",
                )
            return info
        accounts = []
        for row in self._as_list(payload):
            if not isinstance(row, dict):
                continue
            wxid = str(row.get("wxid") or "").strip()
            if not wxid:
                continue
            label = self._resolve_label(binary, wxid)
            if label == wxid and not get_cached_account_label(
                self.data_dir, "wechat", wxid
            ) and self._running():
                # 首次检测时若缺少数据库密钥会导致读不到昵称；这里尽量先同步密钥再解析
                try:
                    self._ensure_keys(binary, wxid, timeout=20)
                except ExtractError:
                    pass
                label = self._resolve_label(binary, wxid, retry=True)
            accounts.append(
                {"id": wxid, "label": label or self._self_wxid(wxid)}
            )
        if not accounts:
            info.update(
                status="not_ready",
                message="未检测到已登录的微信 4.x 账号，请先打开并登录电脑版微信。",
            )
            return info
        info["accounts"] = accounts
        return info

    # ---------------- 提取 ----------------
    def _key_status(self, binary: Path, wxid: str) -> dict[str, Any]:
        try:
            payload = self._run_json(
                binary,
                [
                    "status",
                    "--scope",
                    "chat",
                    "--wxid",
                    wxid,
                    "--json",
                    "--no-interactive",
                ],
                timeout=60,
            )
        except ExtractError:
            return {}
        if isinstance(payload, list):
            payload = payload[0] if payload and isinstance(payload[0], dict) else {}
        return payload if isinstance(payload, dict) else {}

    def _ensure_keys(self, binary: Path, wxid: str, timeout: int = 60) -> None:
        status = self._key_status(binary, wxid)
        if str(status.get("key_state") or "") == "ready":
            return
        sync_args = [
            "keys",
            "sync",
            "--scope",
            "chat",
            "--wxid",
            wxid,
            "--timeout",
            str(int(timeout)),
            "--json",
            "--no-interactive",
        ]
        try:
            sync = self._run(binary, sync_args, timeout=timeout + 40)
            sync_text = (sync.stdout or "").strip()
            if sync.returncode != 0:
                raise ExtractError((sync.stderr or sync_text or "密钥同步失败").strip())
        except ExtractError as exc:
            if not self._running():
                raise ExtractNotReady(
                    "微信客户端未运行，请先登录微信 4.x 并保持后台运行后重试"
                ) from exc
            raise ExtractUnsupported(
                f"当前微信版本暂不支持自动读取（{str(exc)[:120]}）"
            ) from exc
        after = self._key_status(binary, wxid)
        after_state = str((after or {}).get("key_state") or "")
        if after_state and after_state != "ready":
            if not self._running():
                raise ExtractNotReady("请先登录并保持微信 4.x 后台运行")
            raise ExtractUnsupported("当前微信数据尚未就绪，暂不支持一键读取")

    def _sessions(self, binary: Path, wxid: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        offset = 0
        limit = 200  # wxkit 单次最多返回 200 条，必须按 200 分页
        while True:
            payload = self._run_json(
                binary,
                [
                    "sessions",
                    "list",
                    "--wxid",
                    wxid,
                    "--limit",
                    str(limit),
                    "--offset",
                    str(offset),
                    "--json",
                    "--no-interactive",
                ],
                timeout=120,
            )
            page = self._as_list(payload)
            rows.extend(r for r in page if isinstance(r, dict))
            if len(page) < limit or offset >= 10000:
                break
            offset += limit
        return rows

    def extract(self, account: str, *, since: datetime | None = None) -> ExtractResult:
        binary = self._ensure_tool()
        wxid = str(account or "").strip()
        if not wxid:
            raise ExtractError("请选择要导入的微信账号")
        self._ensure_keys(binary, wxid)
        try:
            sessions = self._sessions(binary, wxid)
        except ExtractError as exc:
            if not self._running():
                raise ExtractNotReady(
                    "微信客户端未运行，请先登录微信 4.x 并保持后台运行后重试"
                ) from exc
            raise ExtractUnsupported(
                f"当前微信版本暂不支持自动读取（{str(exc)[:120]}）"
            ) from exc
        conversations: list[ExtractedConversation] = []
        warnings: list[str] = []
        tmp_dir = Path(tempfile.mkdtemp(prefix="copilot-wxkit-export-"))
        since_ts = since.timestamp() if since else None
        try:
            for index, row in enumerate(sessions):
                username = str(row.get("username") or "").strip()
                if not username:
                    continue
                if str(row.get("kind") or "") != "person" or bool(row.get("is_group")):
                    continue
                if username in _SKIP_USERNAMES or username.startswith(("gh_", "@chatroom")):
                    continue
                display_name = str(row.get("display_name") or username).strip() or username
                if should_skip_conversation(display_name):
                    continue
                if since_ts is not None:
                    last_ts = row.get("last_timestamp")
                    if last_ts is None:
                        last_ts = row.get("sort_timestamp")
                    try:
                        if last_ts is not None and float(last_ts) < since_ts:
                            continue
                    except (TypeError, ValueError):
                        pass
                out_path = tmp_dir / f"{index:04d}.jsonl"
                args = [
                    "messages",
                    "export",
                    "--chat",
                    username,
                    "--wxid",
                    wxid,
                    "--format",
                    "jsonl",
                    "--out",
                    str(out_path),
                    "--json",
                    "--no-interactive",
                ]
                if since_ts:
                    args.extend(["--since", str(int(since_ts))])
                try:
                    proc = self._run(binary, args, timeout=600, raise_on_error=False)
                except ExtractError as exc:
                    warnings.append(f"{display_name}：{exc}")
                    continue
                if proc.returncode != 0:
                    detail = (proc.stderr or proc.stdout or "").strip()
                    if "未找到" in detail or "不支持" in detail or "版本" in detail:
                        raise ExtractUnsupported(
                            f"当前微信版本暂不支持读取聊天记录（{detail[:120]}）"
                        ) from None
                    warnings.append(f"{display_name}：{detail[:160] or '导出失败'}")
                    continue
                messages = self._parse_jsonl(out_path, username, display_name, since_ts)
                if not messages:
                    continue
                conversations.append(
                    ExtractedConversation(
                        customer_key=username,
                        display_name=display_name,
                        messages=messages,
                    )
                )
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return ExtractResult(
            conversations=conversations,
            warnings=warnings,
            account_name=self._resolve_label(binary, wxid, retry=True) or self._self_wxid(wxid),
        )

    @staticmethod
    def _parse_jsonl(
        path: Path,
        username: str,
        display_name: str,
        since_ts: float | None,
    ) -> list[ExtractedMessage]:
        if not path.is_file():
            return []
        messages: list[ExtractedMessage] = []
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            occurred = to_ts_datetime(row.get("create_time"))
            if occurred is None:
                continue
            if since_ts is not None and occurred.timestamp() < since_ts:
                continue
            is_self = bool(row.get("is_self"))
            shard = str(row.get("source_shard") or "")
            local_id = str(row.get("local_id") if row.get("local_id") is not None else "")
            server_id = str(row.get("server_id") if row.get("server_id") is not None else "0")
            source_id = f"wxkit:{shard or username}:{local_id}:{server_id}"
            msg_type = _map_wxkit_type(row)
            body = str(row.get("content") or "").strip()
            if not body:
                body = f"[{row.get('msg_type') or row.get('label') or msg_type}]"
            sender = str(row.get("sender_name") or row.get("sender_username") or "").strip()
            if not sender:
                sender = "我" if is_self else display_name
            meta = {
                "source": "local_extract_wechat",
                "account": "",
                "chat_username": str(row.get("chat_username") or username),
                "sender_username": str(row.get("sender_username") or ""),
                "sender_name": sender,
                "source_shard": shard,
                "local_id": local_id,
                "server_id": server_id,
                "raw_type": row.get("raw_type"),
                "msg_type": str(row.get("msg_type") or ""),
            }
            messages.append(
                ExtractedMessage(
                    direction="outbound" if is_self else "inbound",
                    body=body,
                    occurred_at=occurred,
                    msg_type=msg_type,
                    sender=sender,
                    source_id=source_id,
                    meta=meta,
                )
            )
        return messages


_TYPE_MAP = {
    "text": "text",
    "image": "image",
    "voice": "voice",
    "audio": "voice",
    "video": "video",
    "file": "file",
    "link": "link",
    "emoji": "text",
    "sticker": "text",
    "location": "text",
    "card": "text",
    "system": "text",
}


def _map_wxkit_type(row: dict[str, Any]) -> str:
    raw = str(row.get("msg_type") or row.get("label") or "").strip().lower()
    if raw in _TYPE_MAP:
        return _TYPE_MAP[raw]
    if "image" in raw or "图片" in raw:
        return "image"
    if "voice" in raw or "语音" in raw:
        return "voice"
    if "video" in raw or "视频" in raw:
        return "video"
    if "file" in raw or "文件" in raw:
        return "file"
    return "text"
