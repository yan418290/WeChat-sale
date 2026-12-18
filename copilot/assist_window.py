"""悬浮窗全局注册表与原生能力桥（显隐、拖动、伸缩）。

pywebview 的窗口对象由启动器创建，工作台 HTTP 层只通过这里控制显隐，
避免把窗口实例塞进请求处理逻辑。

显隐优先走 Win32 句柄：pywebview 的 show()/hide() 需要在 GUI 线程上做委托
转发，从工作台的 HTTP 线程跨线程调用时并不总是生效（隐藏方向尤其不可靠）。
直接 ShowWindow 之后再读 IsWindowVisible 校验，开关才有确定的结果。

拖动/伸缩同理：pywebview 的 easy_drag 会把鼠标位移当成绝对坐标传给
window.move()（webview/js/customize.js 计算增量，winforms.py 的 move() 直接
SetWindowPos），高 DPI 下窗口只会僵在原处，因此悬浮窗关闭 easy_drag，改由
页面按住空白处触发本模块的原生拖动线程（GetAsyncKeyState + GetCursorPos +
SetWindowPos 轮询），不依赖系统非客户区模态循环。

圆角：不再做 DWM / GDI RGN 窗口裁切（GDI 二值裁切没有抗锯齿，圆角毛糙，
还会出现“直角边框”观感）。窗口以 transparent=True 创建（WebView2 透明背景），
由页面自绘带圆角和投影的卡片，四角平滑且支持阴影。
"""

from __future__ import annotations

import ctypes
import threading
import time
from typing import Any

_window: Any = None
_user32: Any = None
_last_geo: tuple[int, int, int, int] | None = None  # 上次物理几何 (l, t, w, h)

_SW_HIDE = 0
_SW_SHOW_NO_ACTIVATE = 4
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_HWND_TOPMOST = -1
_VK_LBUTTON = 0x01
_SPI_GETWORKAREA = 48
# 拖动轮询：按下到 js_api 抵达有几十毫秒延迟，先给一小段“补抓”窗口
_DRAG_ARM_SECONDS = 0.35
_DRAG_POLL_SECONDS = 0.004
_DRAG_MOVE_SECONDS = 0.008
_DRAG_KEEP_VISIBLE = 64


def register(window: Any) -> None:
    global _window, _user32, _last_geo
    _window = window
    _user32 = None
    _last_geo = None


def get() -> Any:
    return _window


def _win32() -> Any:
    """返回配置好参数类型的 user32；非 Windows 或加载失败时为 None。"""
    global _user32
    if _user32 is not None:
        return _user32
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    try:
        user32 = windll.user32
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindowVisible.restype = ctypes.c_bool
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.c_bool
    except Exception:  # noqa: BLE001
        return None
    _user32 = user32
    return user32


def _hwnd(window: Any) -> int:
    for holder in (getattr(window, "native", None), window):
        handle = getattr(holder, "Handle", None)
        if handle is None:
            continue
        for attr in ("ToInt64", "ToInt32"):
            try:
                return int(getattr(handle, attr)())
            except Exception:  # noqa: BLE001
                continue
        try:
            value = int(handle)
        except Exception:  # noqa: BLE001
            continue
        if value:
            return value
    return 0


def _is_visible(user32: Any, hwnd: int) -> bool:
    try:
        return bool(user32.IsWindowVisible(ctypes.c_void_p(hwnd)))
    except Exception:  # noqa: BLE001
        return False


def _toggle_native(user32: Any, hwnd: int, enabled: bool) -> None:
    handle = ctypes.c_void_p(hwnd)
    try:
        # 显示时不抢焦点：悬浮窗常驻桌面，激活会打断用户正在操作的聊天窗口
        code = _SW_SHOW_NO_ACTIVATE if enabled else _SW_HIDE
        user32.ShowWindow(handle, code)
    except Exception:  # noqa: BLE001
        return
    if enabled:
        try:
            user32.SetWindowPos(
                handle,
                ctypes.c_void_p(_HWND_TOPMOST),
                0,
                0,
                0,
                0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
            )
        except Exception:  # noqa: BLE001
            pass


def _toggle_pywebview(window: Any, enabled: bool) -> bool:
    try:
        if enabled:
            window.show()
        else:
            window.hide()
        return True
    except Exception:  # noqa: BLE001
        return False


def apply_visibility(enabled: bool) -> bool:
    """按开关显示/隐藏悬浮窗，返回是否真正生效。"""
    window = _window
    if window is None:
        return False
    want = bool(enabled)
    user32 = _win32()
    hwnd = _hwnd(window) if user32 else 0
    if user32 and hwnd:
        _toggle_native(user32, hwnd, want)
        return _is_visible(user32, hwnd) == want
    return _toggle_pywebview(window, want)


def current_visibility() -> Any:
    """返回悬浮窗当前是否真的可见；无法判断（无窗口/非 Windows）时为 None。"""
    window = _window
    if window is None:
        return None
    user32 = _win32()
    hwnd = _hwnd(window) if user32 else 0
    if not (user32 and hwnd):
        return None
    return _is_visible(user32, hwnd)


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_ulong),
    ]


_geo: Any = None


def _geometry() -> Any:
    """返回配置好签名、可用于句柄/几何操作的 user32；不可用时为 None。"""
    global _geo
    user32 = _win32()
    if user32 is None or _geo is not None:
        return _geo
    try:
        user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
        user32.GetWindowRect.restype = ctypes.c_bool
        user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
        user32.GetCursorPos.restype = ctypes.c_bool
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.c_bool
        user32.SystemParametersInfoW.argtypes = [
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        user32.SystemParametersInfoW.restype = ctypes.c_bool
        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = ctypes.c_bool
    except Exception:  # noqa: BLE001
        return None
    _geo = user32
    return user32


def _dpi_scale(hwnd: int) -> float:
    """窗口自身的 DPI 缩放；取不到时退回 1.0（逻辑像素 = 物理像素）。"""
    try:
        dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd))  # type: ignore[attr-defined]
        if dpi:
            return float(dpi) / 96.0
    except Exception:  # noqa: BLE001
        pass
    try:
        dc = ctypes.windll.user32.GetDC(ctypes.c_void_p(hwnd))  # type: ignore[attr-defined]
        logx = ctypes.windll.gdi32.GetDeviceCaps(dc, 88)  # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(ctypes.c_void_p(hwnd), dc)  # type: ignore[attr-defined]
        if logx:
            return float(logx) / 96.0
    except Exception:  # noqa: BLE001
        pass
    return 1.0


def _hwnd_or_zero() -> int:
    window = _window
    if window is None:
        return 0
    user32 = _geometry()
    if not user32:
        return 0
    return _hwnd(window)


def _rect(user32: Any, hwnd: int) -> tuple[int, int, int, int] | None:
    box = _RECT()
    if not user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(box)):
        return None
    return int(box.left), int(box.top), int(box.right), int(box.bottom)


def _work_area(user32: Any) -> tuple[int, int, int, int] | None:
    """桌面工作区（排除任务栏）的 (left, top, right, bottom)；取不到时为 None。"""
    box = _RECT()
    if not user32.SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(box), 0):
        return None
    if box.right <= box.left or box.bottom <= box.top:
        return None
    return int(box.left), int(box.top), int(box.right), int(box.bottom)


def _monitor_work_area(user32: Any, hwnd: int) -> tuple[int, int, int, int] | None:
    """窗口所在显示器的工作区（多显示器下主屏工作区会把窗口拽回主屏）。"""
    try:
        MONITOR_DEFAULTTONEAREST = 2
        monitor = user32.MonitorFromWindow(ctypes.c_void_p(hwnd), MONITOR_DEFAULTTONEAREST)
        if not monitor:
            return None
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        box = info.rcWork
        if box.right <= box.left or box.bottom <= box.top:
            return None
        return int(box.left), int(box.top), int(box.right), int(box.bottom)
    except Exception:  # noqa: BLE001
        return _work_area(user32)


_drag_lock = threading.Lock()
_dragging = False


def start_drag() -> bool:
    """按住窗口空白处后接管本次拖拽：后台线程按光标位置移动窗口。

    不用系统 WM_NCLBUTTONDOWN 模态循环：无边框 + WebView2 子窗口占满客户区时，
    宿主线程未必会把它当成真实的非客户区按下，窗口常常纹丝不动；而
    SendMessage 版会把 GUI 线程卡在模态循环里，页面与工作台接口一起失能。
    改为在独立线程轮询左键状态并 SetWindowPos，行为可预测且始终在物理像素下。
    """
    global _dragging
    with _drag_lock:
        if _dragging:
            return True
        hwnd = _hwnd_or_zero()
        user32 = _geometry()
        if not hwnd or not user32:
            return False
        _dragging = True
    threading.Thread(target=_drag_loop, args=(hwnd, user32), daemon=True).start()
    return True


def _drag_loop(hwnd: int, user32: Any) -> None:
    try:
        def held() -> bool:
            return bool(user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000)

        deadline = time.monotonic() + _DRAG_ARM_SECONDS
        while not held():
            if time.monotonic() >= deadline:
                return  # 只是一次点击，没有按住
            time.sleep(_DRAG_POLL_SECONDS)
        cur, box = _POINT(), _RECT()
        if not user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(box)):
            return
        if not user32.GetCursorPos(ctypes.byref(cur)):
            return
        width = int(box.right - box.left)
        grab_x, grab_y = int(cur.x - box.left), int(cur.y - box.top)
        area = _work_area(user32)
        while held():
            if user32.GetCursorPos(ctypes.byref(cur)):
                left, top = int(cur.x - grab_x), int(cur.y - grab_y)
                if area:
                    wl, wt, wr, wb = area
                    left = min(max(left, wl), max(wl, wr - width))
                    top = min(max(top, wt), max(wt, wb - _DRAG_KEEP_VISIBLE))
                user32.SetWindowPos(
                    ctypes.c_void_p(hwnd),
                    None,
                    left,
                    top,
                    0,
                    0,
                    _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE,
                )
            time.sleep(_DRAG_MOVE_SECONDS)
    except Exception:  # noqa: BLE001
        return
    finally:
        global _dragging
        with _drag_lock:
            _dragging = False


def set_content_size(css_w: int, css_h: int) -> bool:
    """按页面 CSS 像素一次性设置窗口宽高，顶边保持不动。

    右缘超出工作区整体左移；底部超出工作区整体上移。
    几何与上次完全一致时跳过 SetWindowPos（避免动画期间无意义的重排闪烁）。
    """
    hwnd = _hwnd_or_zero()
    if not hwnd:
        return False
    user32 = _geometry()
    if not user32:
        return False
    try:
        box = _rect(user32, hwnd)
        if not box:
            return False
        scale = _dpi_scale(hwnd)
        width = max(1, int(round(int(css_w) * scale)))
        height = max(1, int(round(int(css_h) * scale)))
        left, top, right, bottom = box
        area = _monitor_work_area(user32, hwnd)
        if area:
            wl, wt, wr, wb = area
            if left + width > wr:
                left = max(wl, wr - width)
            if top + height > wb:
                top = max(wt, wb - height)
        geo = (left, top, width, height)
        if _last_geo == geo:
            return True
        _last_geo = geo
        user32.SetWindowPos(
            ctypes.c_void_p(hwnd),
            _HWND_TOPMOST,
            left,
            top,
            width,
            height,
            _SWP_NOZORDER | _SWP_NOACTIVATE,
        )
        return True
    except Exception:  # noqa: BLE001
        return False


def set_content_height(css_px: int) -> bool:
    """按页面 CSS 像素设置窗口高度，顶边保持不动（即向下方延展）。"""
    hwnd = _hwnd_or_zero()
    if not hwnd:
        return False
    user32 = _geometry()
    if not user32:
        return False
    try:
        box = _rect(user32, hwnd)
        if not box:
            return False
        return set_content_size(box[2] - box[0], css_px)
    except Exception:  # noqa: BLE001
        return False


def set_content_width(css_px: int) -> bool:
    """按页面 CSS 像素设置窗口宽度，顶边/高度不动（折叠变窄、展开变宽）。"""
    hwnd = _hwnd_or_zero()
    if not hwnd:
        return False
    user32 = _geometry()
    if not user32:
        return False
    try:
        box = _rect(user32, hwnd)
        if not box:
            return False
        return set_content_size(css_px, box[3] - box[1])
    except Exception:  # noqa: BLE001
        return False


def window_size() -> tuple[int, int]:
    """回读窗口实际尺寸并换算成 CSS 像素，供页面纠正尺寸记账漂移。"""
    hwnd = _hwnd_or_zero()
    if not hwnd:
        return (0, 0)
    user32 = _geometry()
    if not user32:
        return (0, 0)
    try:
        box = _rect(user32, hwnd)
        if not box:
            return (0, 0)
        scale = _dpi_scale(hwnd) or 1.0
        return (int(round((box[2] - box[0]) / scale)), int(round((box[3] - box[1]) / scale)))
    except Exception:  # noqa: BLE001
        return (0, 0)


def prepare() -> str:
    """页面就绪后由悬浮窗调用一次：同步当前几何缓存。

    圆角由页面在透明窗口上自绘，这里不再做 DWM / RGN 裁切，返回空串。
    """
    hwnd = _hwnd_or_zero()
    user32 = _geometry()
    if hwnd and user32:
        try:
            box = _rect(user32, hwnd)
            if box:
                global _last_geo
                _last_geo = (box[0], box[1], box[2] - box[0], box[3] - box[1])
        except Exception:  # noqa: BLE001
            pass
    return ""


class AssistBridge:
    """暴露给悬浮窗页面的原生桥（pywebview js_api）。

    只允许四类操作：标题栏拖动、按内容伸缩、套用圆角、回读尺寸，不触碰业务数据。
    """

    def startDrag(self) -> bool:
        return start_drag()

    def setHeight(self, css_px: int) -> bool:
        return set_content_height(int(css_px or 0))

    def setWidth(self, css_px: int) -> bool:
        return set_content_width(int(css_px or 0))

    def setSize(self, css_w: int, css_h: int) -> bool:
        """一次调用同步宽高：展开/折叠动画逐帧走这里，避免两次 SetWindowPos 撕裂。"""
        return set_content_size(int(css_w or 0), int(css_h or 0))

    def windowSize(self) -> list[int]:
        """回读窗口实际尺寸（CSS 像素）：页面用它纠正展开/折叠的尺寸记账漂移。"""
        w, h = window_size()
        return [w, h]

    def prepare(self) -> str:
        return prepare()


def bridge() -> AssistBridge:
    return AssistBridge()
