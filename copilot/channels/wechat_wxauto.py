"""个人微信真实接入（wxauto 桌面自动化）。

前置条件（缺一不可）：

- Windows 桌面版微信已登录且窗口保持打开
- 已安装 wxauto：``pip install wxauto4``（也兼容旧包名 ``wxauto``）
- 微信窗口可被 UI Automation 读取（最小化通常也可以，锁屏/休眠不行）

wxauto 没有官方 API，本适配器按“能读到什么就接什么”做防御式实现：
优先使用 ``GetNextNewMessage``，其次退回 ``GetSessionList`` + ``AddListenChat``。
发送统一走 ``SendMsg(text, who=会话名)``。

本适配器只做收/发与可用性检查，不做任何业务判断。
"""

from __future__ import annotations

import ctypes
import hashlib
import inspect
import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..chatscan import (
    is_group_conversation,
    normalize_body,
    parse_chat_timestamp,
    should_skip_conversation,
)
from ..models import IncomingMessage

_local = threading.local()

# 非客户会话（含群聊）统一由 chatscan.should_skip_conversation 判断

_OUT_DIRECTIONS = {"self", "selfmessage", "out", "outbound", "me", "mine", "自己"}
_IN_DIRECTIONS = {"friend", "friendmessage", "in", "inbound", "contact", "other", "对方"}
_SKIP_DIRECTIONS = {
    "sys", "system", "systemmessage", "time", "recall", "tickle", "notice",
    "timemessage", "sysmessage", "recallmessage", "ticklemessage",
}

# 微信消息内容里的占位符 → 编排层类型
_PLACEHOLDER_TYPES = (
    ("[图片]", "image"),
    ("[表情]", "image"),
    ("[语音]", "voice"),
    ("[视频]", "file"),
    ("[文件]", "file"),
    ("[链接]", "link"),
    ("[小程序]", "link"),
    ("[位置]", "link"),
    ("[名片]", "link"),
)


def _install_tkinter_stub() -> None:
    """内嵌 Python 可能未带 tkinter，而 wxauto4 仅在导入阶段引用它。

    这里注入一个惰性占位模块，让依赖能正常加载；正常 Python 环境始终优先使用真实 tkinter。
    """
    import sys
    import types

    if "tkinter" in sys.modules:
        return

    class _Stub(types.ModuleType):
        def __getattr__(self, name: str) -> Any:
            if name.startswith("__"):
                raise AttributeError(name)
            sub = _Stub(f"tkinter.{name}")
            setattr(self, name, sub)
            return sub

        def __call__(self, *args: Any, **kwargs: Any) -> Any:
            return _Stub("tkinter.stub")

    sys.modules["tkinter"] = _Stub("tkinter")


def _import_wechat() -> tuple[Any, str]:
    """依次尝试 wxauto4 / wxauto，返回 (WeChat 类, 错误信息)。"""
    errors: list[str] = []
    for module_name in ("wxauto4", "wxauto"):
        for attempt in (0, 1):
            try:
                module = __import__(module_name, fromlist=["WeChat"])
                wechat = getattr(module, "WeChat", None)
                if wechat is not None:
                    return wechat, ""
                errors.append(f"{module_name} 未提供 WeChat")
                break
            except ModuleNotFoundError as exc:
                if exc.name == "tkinter" and attempt == 0:
                    _install_tkinter_stub()
                    continue
                errors.append(f"{module_name}: {exc}")
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{module_name}: {exc}")
                break
    return None, "；".join(errors)


def _wechat_init_kwargs(wechat_cls: Any) -> dict[str, bool]:
    """按类签名裁剪构造参数。

    wxauto4 默认 resize=True，会把微信窗口强制拉到 CHAT_WINDOW_SIZE（1200×4800）
    并挪到最高显示器的左上角，用户的界面尺寸被改得没法用；ads=False 顺带去掉
    每次连接打印的广告。旧版 wxauto 没有这些关键字，传了会 TypeError，所以只保留
    签名里确实存在的项（取不到签名时全部不传，退回库默认行为）。
    """
    try:
        params = inspect.signature(wechat_cls).parameters
    except (TypeError, ValueError):  # noqa: BLE001 - 编译模块取不到签名
        return {}
    return {name: False for name in ("resize", "ads") if name in params}


# 微信桌面客户端窗口特征：3.x 有专属类名，4.x（Weixin.exe）是 Qt 窗口，只能靠标题辨认
_WECHAT_CLASS_NAMES = {"WeChatMainWndForPC"}
_WECHAT_TITLES = {"微信", "WeChat", "Weixin"}


def _find_wechat_window() -> int:
    """只读地查找微信客户端主窗口句柄：不激活、不改尺寸，也不导入 wxauto。"""
    try:
        user32 = ctypes.windll.user32
    except Exception:  # noqa: BLE001 - 非 Windows 环境没有窗口可查
        return 0

    found = ctypes.c_int(0)
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_bool

    def _visit(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        title_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buf, length + 1)
        title = (title_buf.value or "").strip()
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buf, 256)
        class_name = (class_buf.value or "").strip()
        if class_name in _WECHAT_CLASS_NAMES or (
            title in _WECHAT_TITLES and class_name.startswith("Qt")
        ):
            found.value = 1
            return False
        return True

    try:
        user32.EnumWindows(enum_proc(_visit), 0)
    except Exception:  # noqa: BLE001
        return 0
    return int(found.value) if found.value else 0


def _wechat_window_exists() -> bool:
    """只读地判断微信客户端窗口是否存在：不激活、不改尺寸，也不导入 wxauto。"""
    return bool(_find_wechat_window())


def _ensure_wechat_foreground(hwnd: int, timeout: float = 1.5) -> bool:
    """把微信窗口切到前台并确认它确实是当前前台窗口。

    wxauto 通过 UI Automation 读取“当前打开的会话”，窗口在后台/最小化/被遮挡
    时可能读到旧会话或非当前聊天，因此必须先确认窗口可见且位于前台。
    """
    if not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
    except Exception:  # noqa: BLE001
        return False
    try:
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetForegroundWindow.argtypes = []
        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsIconic.restype = ctypes.c_bool
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_bool
        handle = ctypes.c_void_p(int(hwnd))
        if user32.IsIconic(handle):
            user32.ShowWindow(handle, 9)  # SW_RESTORE
        if not user32.IsWindowVisible(handle):
            user32.ShowWindow(handle, 5)  # SW_SHOW
        target = int(hwnd)
        if int(user32.GetForegroundWindow() or 0) == target:
            return True
        user32.SetForegroundWindow(handle)
        deadline = time.monotonic() + max(timeout, 0.0)
        while time.monotonic() <= deadline:
            if int(user32.GetForegroundWindow() or 0) == target:
                return True
            time.sleep(0.05)
    except Exception:  # noqa: BLE001
        return False
    return False


def _ensure_com() -> None:
    """UI Automation 依赖 COM，后台线程首次调用前需要初始化。"""
    if getattr(_local, "ready", False):
        return
    try:
        ctypes.windll.ole32.CoInitialize(None)
    except Exception:  # noqa: BLE001
        pass
    _local.ready = True


def _message_time(item: Any) -> datetime | None:
    """消息对象自带的时间（个别版本有 ``dt`` / ``time`` 属性），没有则返回 None。"""
    for attr in ("dt", "time", "create_time", "timestamp"):
        value = getattr(item, attr, None)
        if isinstance(value, datetime):
            return value
        if isinstance(value, (int, float)) and value > 1_000_000_000:
            try:
                return datetime.fromtimestamp(value)
            except (OverflowError, OSError, ValueError):
                return None
    return None


def _self_name(wx: Any) -> str:
    """尽力拿到本机账号昵称，用于把我方消息标上发送人（拿不到就留空）。"""
    for attr in ("myinfo", "nickname", "me"):
        try:
            value = getattr(wx, attr, None)
        except Exception:  # noqa: BLE001 - UIA 取属性可能抛错，不影响采集
            continue
        if isinstance(value, str) and value.strip():
            return normalize_body(value)
        if isinstance(value, dict):
            for key in ("nickname", "name", "remark"):
                item = value.get(key)
                if isinstance(item, str) and item.strip():
                    return normalize_body(item)
    return ""


class WeChatWxAutoChannel:
    name = "wechat"
    backend = "wxauto"

    def __init__(
        self,
        watch_sessions: list[str] | None = None,
        poll_interval_seconds: int = 2,
        first_poll_emit: bool = True,
        state_path: str | Path | None = None,
    ):
        self.watch_sessions = [str(item).strip() for item in (watch_sessions or []) if str(item).strip()]
        self.poll_interval_seconds = max(1, int(poll_interval_seconds or 2))
        self.first_poll_emit = bool(first_poll_emit)
        self.state_path = (
            Path(state_path)
            if state_path
            else Path("data") / "channels" / "wechat_wxauto.json"
        )
        self._state = self._load_state()
        self._wx: Any = None
        self._attach_error = ""
        self._attach_at = 0.0
        self._last_poll_at = 0.0
        self._listening: set[str] = set()
        # 降级信号：wxauto 接口连续异常 / 连续空会话。
        # 微信升级（如 4.x → 5.x）导致 UIA 接口失效时，典型表现就是
        # GetSession 反复抛错或一直返回空，auto 渠道据此无感切到 OCR 备选。
        self.consecutive_errors = 0
        self.empty_polls = 0
        self.last_error = ""

    # ================= 对外接口 =================
    @property
    def status_text(self) -> str:
        if self._wx is not None:
            return "已连接微信桌面客户端（wxauto）"
        if self._attach_error:
            return self._attach_error
        if _wechat_window_exists():
            return "微信客户端已打开，尚未连接（点击「采集会话」时才会连接微信）"
        return "未检测到微信客户端窗口，请打开并登录微信"

    def healthy(self) -> bool:
        """非侵入检查：只看微信窗口在不在，绝不构造 WeChat()。

        wxauto4 初始化时会 ShowWindow + SwitchToThisWindow 抢走焦点（默认还会
        强制改窗口尺寸），所以 attach 只能由用户主动「采集会话」「存量导入」
        「测试连接」触发，巡检探测一律走只读判断。
        """
        return self._wx is not None or _wechat_window_exists()

    @property
    def degraded(self) -> bool:
        """wxauto 是否已连续失败到应当降级的程度（供 auto 渠道参考）。"""
        return self.consecutive_errors >= 3 or self.empty_polls >= 10

    def selftest(self) -> tuple[bool, str]:
        try:
            self._attach()
        except RuntimeError as exc:
            return False, str(exc)
        return True, "微信客户端连接正常（wxauto）"

    def poll(self) -> list[IncomingMessage]:
        now = time.time()
        if now - self._last_poll_at < self.poll_interval_seconds:
            return []
        self._last_poll_at = now

        try:
            wx = self._attach()
            # wxauto4（当前打包版本）没有 GetNextNewMessage，改用 GetSession + ChatWith + GetAllMessage
            if hasattr(wx, "GetSession") and hasattr(wx, "ChatWith"):
                return self._poll_wxauto4(wx)
            return self._poll_legacy(wx)
        except Exception as exc:  # noqa: BLE001
            self.consecutive_errors += 1
            self.last_error = str(exc) or f"{type(exc).__name__} 采集异常"
            raise

    def capture_current(self) -> dict[str, Any]:
        """后台读取当前正打开的会话（只读，不点击、不切换窗口）。"""
        hwnd = _find_wechat_window()
        if not hwnd:
            return {
                "ok": False,
                "conversation": "",
                "messages": [],
                "error": "未检测到微信窗口，请先打开并登录微信桌面客户端",
            }
        if not _ensure_wechat_foreground(hwnd):
            return {
                "ok": False,
                "conversation": "",
                "messages": [],
                "error": "微信窗口当前不在前台（或已最小化、被其它窗口遮挡），请先切换到微信并打开客户聊天窗口后重试",
            }
        try:
            wx = self._attach()
        except RuntimeError as exc:
            return {"ok": False, "conversation": "", "messages": [], "error": str(exc)}
        # attach 可能改变窗口状态，再确认一次仍在前台才读取消息
        if not _ensure_wechat_foreground(_find_wechat_window() or hwnd, timeout=1.0):
            return {
                "ok": False,
                "conversation": "",
                "messages": [],
                "error": "微信窗口当前不在前台（或已最小化、被其它窗口遮挡），请先切换到微信并打开客户聊天窗口后重试",
            }

        conversation = ""
        info: Any = None
        if hasattr(wx, "ChatInfo"):
            try:
                info = wx.ChatInfo()
            except Exception:  # noqa: BLE001
                info = None
            if isinstance(info, dict):
                for key in ("chat_name", "name", "who", "nickname", "title"):
                    value = info.get(key)
                    if isinstance(value, str) and value.strip():
                        conversation = value.strip()
                        break
        if not conversation:
            return {
                "ok": False,
                "conversation": "",
                "messages": [],
                "error": "未能识别当前会话，请先在微信中打开客户聊天",
            }
        if _chat_info_is_group(info) or should_skip_conversation(conversation):
            return {
                "ok": False,
                "conversation": conversation,
                "messages": [],
                "error": f"「{conversation}」是群聊或系统会话，不采集话术",
            }

        try:
            raw = wx.GetAllMessage() or []
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "conversation": conversation, "messages": [], "error": f"读取消息失败：{exc}"}
        if not isinstance(raw, (list, tuple)):
            raw = []

        messages: list[dict[str, str]] = []
        self_name = _self_name(wx)
        stamp: datetime | None = None
        for item in raw:
            kind = _direction_kind(item)
            content = getattr(item, "content", "")
            if isinstance(content, list):
                content = "".join(str(part) for part in content)
            text = normalize_body(content)
            if kind == "skip":
                # 微信在消息之间插入的时间分隔条也是列表项，只更新时间不入库
                hinted = parse_chat_timestamp(text)
                if hinted is not None:
                    stamp = hinted
                continue
            if not text:
                continue
            own = _message_time(item)
            if own is not None:
                stamp = own
            sender = normalize_body(getattr(item, "sender", "") or "")
            side = "out" if kind == "out" else "in"
            messages.append({
                "text": text,
                "side": side,
                "sender": sender or (self_name if side == "out" else ""),
                "time": stamp.isoformat(timespec="seconds") if stamp else "",
            })
        if not messages:
            return {
                "ok": False,
                "conversation": conversation,
                "messages": [],
                "error": f"未读取到「{conversation}」的聊天内容，请确认微信已打开该客户聊天窗口且消息可见后重试",
            }
        return {"ok": True, "conversation": conversation, "messages": messages, "error": ""}

    def _poll_legacy(self, wx: Any) -> list[IncomingMessage]:
        data = self._fetch_raw(wx)
        messages: list[IncomingMessage] = []
        for chat_name, items in (data or {}).items():
            if should_skip_conversation(chat_name):
                continue
            if not isinstance(items, (list, tuple)):
                continue
            for item in items:
                message = self._parse(chat_name, item)
                if message is not None:
                    messages.append(message)
        return messages

    def _poll_wxauto4(self, wx: Any) -> list[IncomingMessage]:
        try:
            sessions = wx.GetSession() or []
        except Exception as exc:  # noqa: BLE001
            self.consecutive_errors += 1
            self.last_error = f"GetSession 调用失败：{exc}"
            return []
        if not isinstance(sessions, (list, tuple)):
            self.consecutive_errors += 1
            self.last_error = "GetSession 返回类型异常"
            return []
        self.consecutive_errors = 0
        self.empty_polls = 0 if sessions else self.empty_polls + 1

        primed = bool(self._state.get("primed"))
        emit = primed or self.first_poll_emit
        candidates: list[str] = []
        for session in sessions:
            name = str(getattr(session, "name", "") or "").strip()
            if not name or should_skip_conversation(name) or _session_is_group(session):
                continue
            if self.watch_sessions and name not in self.watch_sessions:
                continue
            try:
                unread_count = int(getattr(session, "new_count", 0) or 0)
            except (TypeError, ValueError):
                unread_count = 0
            unread = unread_count > 0 or bool(getattr(session, "isnew", False))
            # 建立基线后，只处理有未读的会话，避免反复切换窗口
            if primed and not unread:
                continue
            candidates.append(name)
        if not candidates:
            return []

        messages: list[IncomingMessage] = []
        for name in candidates:
            messages.extend(self._scan_chat(wx, name, emit=emit, first=not primed))
        self._state["primed"] = True
        self._save_state()
        return messages

    def _scan_chat(
        self, wx: Any, chat_name: str, emit: bool, first: bool
    ) -> list[IncomingMessage]:
        if should_skip_conversation(chat_name):
            return []
        if not self._open_chat(wx, chat_name):
            return []
        time.sleep(0.2)
        try:
            raw = wx.GetAllMessage() or []
        except Exception:  # noqa: BLE001
            return []
        if not isinstance(raw, (list, tuple)):
            return []

        chat_state = self._state.setdefault("chats", {}).setdefault(chat_name, {})
        seen = chat_state.get("seen")
        seen_list = [str(item) for item in seen] if isinstance(seen, list) else []
        seen_set = set(seen_list)

        fresh: list[tuple[IncomingMessage, str]] = []
        for item in raw:
            message = self._parse(chat_name, item)
            if message is None:
                continue
            digest = _message_hash(item, message)
            if digest in seen_set:
                continue
            seen_set.add(digest)
            fresh.append((message, digest))

        # 持久化已见 hash，最多保留最近 500 条
        merged = list(dict.fromkeys(seen_list + [digest for _msg, digest in fresh]))
        chat_state["seen"] = merged[-500:]
        chat_state["last_scan"] = time.time()

        if not emit or not fresh:
            return []
        if first:
            # 首次导入只取最后一条客户消息，避免历史消息刷屏
            fresh = fresh[-1:]
        return [message for message, _digest in fresh]

    def _open_chat(self, wx: Any, chat_name: str) -> bool:
        try:
            result = wx.ChatWith(chat_name)
        except Exception:  # noqa: BLE001
            try:
                result = wx.ChatWith(chat_name, exact=False)
            except Exception:  # noqa: BLE001
                return False
        if _response_ok(result):
            return True
        try:
            result = wx.ChatWith(chat_name, exact=False)
        except Exception:  # noqa: BLE001
            return False
        return _response_ok(result)

    # ================= 状态持久化 =================
    def _load_state(self) -> dict[str, Any]:
        try:
            if self.state_path.exists():
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("primed", False)
                    data.setdefault("chats", {})
                    return data
        except Exception:  # noqa: BLE001
            pass
        return {"primed": False, "chats": {}}

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(self._state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:  # noqa: BLE001
            pass

    # ================= wxauto 适配 =================
    def _attach(self) -> Any:
        if self._wx is not None:
            return self._wx
        now = time.time()
        if self._attach_error and now - self._attach_at < 30:
            raise RuntimeError(self._attach_error)
        self._attach_at = now
        _ensure_com()
        _enable_message_hash()
        WeChat, error = _import_wechat()
        if WeChat is None:
            self._attach_error = f"未安装 wxauto，请执行 pip install wxauto4（{error}）"
            raise RuntimeError(self._attach_error)
        try:
            self._wx = WeChat(**_wechat_init_kwargs(WeChat))
        except Exception as exc:  # noqa: BLE001
            self._attach_error = f"无法连接微信客户端，请确认已登录且窗口未关闭（{exc}）"
            raise RuntimeError(self._attach_error) from exc
        self._attach_error = ""
        return self._wx

    def _fetch_raw(self, wx: Any) -> dict[str, Any]:
        data: Any = None
        if hasattr(wx, "GetNextNewMessage"):
            try:
                data = wx.GetNextNewMessage()
            except TypeError:
                data = wx.GetNextNewMessage(True)
            except Exception:  # noqa: BLE001
                data = None
        if data is None and hasattr(wx, "GetListenMessage"):
            self._subscribe(wx)
            data = wx.GetListenMessage()
        return data if isinstance(data, dict) else {}

    def _subscribe(self, wx: Any) -> None:
        if not hasattr(wx, "GetSessionList") or not hasattr(wx, "AddListenChat"):
            return
        try:
            sessions = wx.GetSessionList() or []
        except Exception:  # noqa: BLE001
            return
        for name in sessions:
            chat = str(name or "").strip()
            if not chat or should_skip_conversation(chat) or chat in self._listening:
                continue
            if self.watch_sessions and chat not in self.watch_sessions:
                continue
            try:
                wx.AddListenChat(who=chat, savepic=False, savefile=False, savevoice=False)
            except TypeError:
                try:
                    wx.AddListenChat(who=chat)
                except Exception:  # noqa: BLE001
                    continue
            except Exception:  # noqa: BLE001
                continue
            self._listening.add(chat)

    def _parse(self, chat_name: str, item: Any) -> IncomingMessage | None:
        sender_type = str(getattr(item, "attr", "") or getattr(item, "type", "") or "").lower()
        if _direction_kind(item) != "in":
            return None
        content = getattr(item, "content", "")
        if isinstance(content, list):
            content = "".join(str(part) for part in content)
        text = str(content or "").strip()
        if not text:
            return None

        msg_type = "text"
        for marker, kind in _PLACEHOLDER_TYPES:
            if marker in text:
                msg_type = kind
                break

        chat = str(chat_name or "").strip()
        sender = str(getattr(item, "sender", "") or "").strip()
        customer_key = chat or sender
        if not customer_key:
            return None
        customer_name = sender if sender and sender != chat else chat

        occurred_at = getattr(item, "time", None)
        if not isinstance(occurred_at, datetime):
            occurred_at = None
        external_id = str(getattr(item, "id", "") or "")

        return IncomingMessage(
            channel=self.name,
            customer_key=customer_key,
            text=text,
            customer_name=customer_name,
            msg_type=msg_type,
            meta={"wxauto_sender_type": sender_type, "sender": sender},
            occurred_at=occurred_at,
            external_id=external_id,
        )


_GROUP_TYPES = {"group", "groupchat", "chatroom", "群", "群聊"}


def _chat_info_is_group(info: Any) -> bool:
    """从 wxauto ChatInfo() 返回值尽力判断当前是否群聊。"""
    if not isinstance(info, dict):
        return False
    for key in ("is_group", "isGroup", "group", "isgroup"):
        if info.get(key) is True:
            return True
    for key in ("chat_type", "chatType", "type", "kind", "category"):
        value = str(info.get(key) or "").strip().lower()
        if value in _GROUP_TYPES or "group" in value or "chatroom" in value:
            return True
    name = info.get("chat_name") or info.get("name") or info.get("who") or ""
    return is_group_conversation(str(name))


def _session_is_group(session: Any) -> bool:
    """从 wxauto4 会话对象尽力判断是否群聊。"""
    for attr in ("is_group", "isGroup", "group"):
        try:
            if bool(getattr(session, attr, False)):
                return True
        except Exception:  # noqa: BLE001
            continue
    for attr in ("chat_type", "type", "kind"):
        value = str(getattr(session, attr, "") or "").strip().lower()
        if value in _GROUP_TYPES or "group" in value or "chatroom" in value:
            return True
    info = getattr(session, "info", None)
    return _chat_info_is_group(info) if isinstance(info, dict) else False


def _enable_message_hash() -> None:
    """让 wxauto4 为每条消息生成稳定 hash，用于跨轮询去重。"""
    try:
        from wxauto4.param import WxParam

        WxParam.MESSAGE_HASH = True
    except Exception:  # noqa: BLE001
        pass


def _direction_kind(item: Any) -> str:
    """判断消息方向：in（客户）/ out（自己）/ skip（系统）。"""
    attr = str(getattr(item, "attr", "") or "").strip().lower()
    direction = str(getattr(item, "direction", "") or "").strip().lower()
    msg_type = str(getattr(item, "type", "") or "").strip().lower()
    for value in (attr, direction, msg_type):
        if value in _OUT_DIRECTIONS:
            return "out"
        if value in _IN_DIRECTIONS:
            return "in"
        if value in _SKIP_DIRECTIONS:
            return "skip"
    class_name = type(item).__name__.lower()
    if "selfmessage" in class_name:
        return "out"
    if any(word in class_name for word in ("system", "time", "recall", "tickle")):
        return "skip"
    # 方向未知：采集入库时保守跳过（宁可漏一条，也不把自己发的消息当成客户来信
    # 生成回复）；人工查看聊天记录时仍按来信展示，避免整段内容缺失。
    return "unknown"


def _message_hash(item: Any, message: IncomingMessage) -> str:
    """生成稳定的消息去重键，优先使用 wxauto4 自带的 hash。"""
    for attr in ("hash", "hash_text"):
        value = getattr(item, attr, None)
        if isinstance(value, (str, int)) and str(value).strip():
            return f"{attr}:{value}"
    message_id = getattr(item, "id", None)
    seed = "|".join(
        [
            str(getattr(item, "sender", "") or ""),
            message.msg_type or "",
            message.text or "",
            str(message_id) if isinstance(message_id, (str, int)) else "",
        ]
    )
    return "sha1:" + hashlib.sha1(seed.encode("utf-8", "ignore")).hexdigest()


def _response_ok(result: Any) -> bool:
    """兼容 wxauto4 的 WxResponse（dict）与 None/True 返回值。"""
    if result is None or result is True:
        return True
    if result is False:
        return False
    if isinstance(result, dict):
        status = str(result.get("status", "") or "").strip().lower()
        return status in {"", "success", "ok", "成功"}
    return bool(result)
