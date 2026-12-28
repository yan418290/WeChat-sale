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

窗口造型：曾试图用 GDI 圆角窗口区域（SetWindowRgn）裁切四角，但区域裁切是
1-bit 硬边，Win10 上锯齿明显。改为透明 WebView2 + 窗体颜色键圆角蒙版：宿主窗体
表面画成白色圆角底（四角外侧涂成品红颜色键），页面 html/body 透明、卡片 .app
自绘 border-radius，圆角边缘由 WebView2 的抗锯齿像素平滑过渡。
注意不能把整个窗体表面都涂成颜色键：分层窗口按窗体表面做命中测试，整窗都是
颜色键时整扇悬浮窗都会鼠标穿透（点不到、拖不动）。只让四角外侧保持颜色键，
卡片区域为普通不透明像素，点击与原生拖动才会正常命中。
"""

from __future__ import annotations

import ctypes
import threading
import time
from typing import Any

# 圆角蒙版：宿主表面白底 + 四角品红颜色键。品红的 R/B 同为 0xFF，COLORREF
# (0x00BBGGRR) 与 RGB 数值恰好一致，不会踩到字节序坑；页面配色也不会用到它。
_COLOR_KEY = 0x00FF00FF
try:
    from .config import ASSIST_CORNER_RADIUS as _CORNER_RADIUS
except Exception:  # noqa: BLE001
    _CORNER_RADIUS = 16
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_LWA_COLORKEY = 0x00000001
_NULL_PEN = 8  # GetStockObject(NULL_PEN)
_CHROME_WATCH_SECONDS = 20.0
_CHROME_WATCH_INTERVAL = 0.12
_CHROME_WATCH_IDLE_INTERVAL = 0.4

_window: Any = None
_user32: Any = None
_gdi: Any = None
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
    # 启动阶段窗口会先隐藏、导航开始后才由 pywebview 显示；后台盯一会儿句柄，
    # 句柄一出现就套上颜色键，避免首帧露出窗体灰底或方角。
    threading.Thread(
        target=_chrome_watch, args=(window,), daemon=True, name="assist-chrome"
    ).start()


def _white_backcolor(window: Any) -> None:
    """尽量把 Form 底色设成白色，避免窗体重绘时把蒙版擦回默认灰底。"""
    try:
        from System.Drawing import Color  # type: ignore[import-not-found]

        native = getattr(window, "native", None)
        if native is not None and str(native.BackColor) != "Color [White]":
            native.BackColor = Color.White
    except Exception:  # noqa: BLE001
        pass


def _refresh_mask(hwnd: int) -> bool:
    """重画圆角蒙版并重新套上颜色键，返回颜色键是否生效。"""
    _paint_round_mask(hwnd)
    return _apply_color_key(hwnd)


def _chrome_watch(window: Any) -> None:
    # 启动后高频盯 20 秒，之后降到低频常驻：窗体被系统/主题触发 WM_PAINT 时
    # 会把蒙版擦回白底，常驻检查能在后台把四角品红补回来，避免圆角退化成方角。
    fast_until = time.monotonic() + _CHROME_WATCH_SECONDS
    styled = 0
    last_size: tuple[int, int] | None = None
    while _window is window:
        try:
            hwnd = _hwnd(window)
        except Exception:  # noqa: BLE001
            hwnd = 0
        if hwnd:
            if hwnd != styled:
                _white_backcolor(window)
                styled = hwnd
                last_size = None
            try:
                size = _client_size(hwnd)
            except Exception:  # noqa: BLE001
                size = None
            state = _corner_state(hwnd)
            # 尺寸变化（含首个有效尺寸）或表面被重绘回白/灰时补画蒙版；
            # 读不到角落像素（state=None）也按需重画，宁可多画一次。
            if size != last_size or state is not True:
                if _refresh_mask(hwnd):
                    last_size = size
            else:
                # 窗口显示/隐藏时 pywebview 可能改写分层属性，保持颜色键生效
                _apply_color_key(hwnd)
        now = time.monotonic()
        time.sleep(
            _CHROME_WATCH_INTERVAL if now < fast_until else _CHROME_WATCH_IDLE_INTERVAL
        )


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
    if enabled:
        _refresh_mask(hwnd)
    try:
        # 显示时不抢焦点：悬浮窗常驻桌面，激活会打断用户正在操作的聊天窗口
        code = _SW_SHOW_NO_ACTIVATE if enabled else _SW_HIDE
        user32.ShowWindow(handle, code)
    except Exception:  # noqa: BLE001
        return
    if enabled:
        _refresh_mask(hwnd)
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
        get_style = getattr(user32, "GetWindowLongPtrW", None)
        set_style = getattr(user32, "SetWindowLongPtrW", None)
        if get_style and set_style:
            get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
            get_style.restype = ctypes.c_longlong
            set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_longlong]
            set_style.restype = ctypes.c_longlong
        else:
            get_style = user32.GetWindowLongW
            set_style = user32.SetWindowLongW
            get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
            get_style.restype = ctypes.c_long
            set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            set_style.restype = ctypes.c_long
        user32.SetLayeredWindowAttributes.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_ubyte,
            ctypes.c_uint,
        ]
        user32.SetLayeredWindowAttributes.restype = ctypes.c_bool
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
        user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
        user32.GetClientRect.restype = ctypes.c_bool
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.ReleaseDC.restype = ctypes.c_int
        # FillRect 属于 user32（不是 gdi32）
        user32.FillRect.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_RECT),
            ctypes.c_void_p,
        ]
        user32.FillRect.restype = ctypes.c_int
    except Exception:  # noqa: BLE001
        return None
    _geo = user32
    return user32


def _gdi32() -> Any:
    """返回配置好签名、可用于窗体表面绘制的 gdi32；不可用时为 None。"""
    global _gdi
    if _gdi is not None:
        return _gdi
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    if not _geometry():
        return None
    try:
        gdi32 = windll.gdi32
        gdi32.CreateSolidBrush.argtypes = [ctypes.c_uint]
        gdi32.CreateSolidBrush.restype = ctypes.c_void_p
        gdi32.GetStockObject.argtypes = [ctypes.c_int]
        gdi32.GetStockObject.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteObject.restype = ctypes.c_bool
        gdi32.Ellipse.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        gdi32.Ellipse.restype = ctypes.c_bool
        gdi32.GetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        gdi32.GetPixel.restype = ctypes.c_uint
    except Exception:  # noqa: BLE001
        return None
    _gdi = gdi32
    return gdi32


def _client_size(hwnd: int) -> tuple[int, int] | None:
    """客户区宽高（物理像素），读不到时为 None。"""
    user32 = _geometry()
    if not (user32 and hwnd):
        return None
    box = _RECT()
    if not user32.GetClientRect(ctypes.c_void_p(hwnd), ctypes.byref(box)):
        return None
    return int(box.right - box.left), int(box.bottom - box.top)


def _paint_round_mask(hwnd: int) -> bool:
    """在宿主窗体表面画圆角蒙版：白底，四角外侧涂成品红颜色键。

    白底覆盖整个客户区，保证卡片范围内不是颜色键，鼠标点击/拖动能命中；
    四角品红方块内再画白色内圆（半径 R-inset），只让圆角弧线外侧与弧边
    约 inset 像素的环带保持品红。WebView2 里卡片 .app 的 border-radius 抗锯齿
    像素叠在品红上/旁，抠掉后露出桌面，避免出现 1-bit 硬锯齿或白边。
    每次窗口尺寸变化后都要重画（矩形已按新尺寸铺开）。
    """
    user32 = _geometry()
    gdi32 = _gdi32()
    if not (user32 and gdi32 and hwnd):
        return False
    dc = None
    old_brush = old_pen = None
    white = magenta = None
    try:
        dc = user32.GetDC(ctypes.c_void_p(hwnd))
        if not dc:
            return False
        box = _RECT()
        if not user32.GetClientRect(ctypes.c_void_p(hwnd), ctypes.byref(box)):
            return False
        width = int(box.right - box.left)
        height = int(box.bottom - box.top)
        if width < 2 or height < 2:
            return False
        scale = _dpi_scale(hwnd) or 1.0
        radius = max(4, int(round(_CORNER_RADIUS * scale)))
        radius = min(radius, width // 2, height // 2)
        inset = max(1, int(round(2 * scale)))
        inner = radius - inset
        white = gdi32.CreateSolidBrush(0x00FFFFFF)
        magenta = gdi32.CreateSolidBrush(_COLOR_KEY)
        pen = gdi32.GetStockObject(_NULL_PEN)
        if not (white and magenta and pen):
            return False
        old_brush = gdi32.SelectObject(dc, white)
        old_pen = gdi32.SelectObject(dc, pen)
        full = _RECT(0, 0, width, height)
        user32.FillRect(dc, ctypes.byref(full), white)
        corners = (
            (0, 0),
            (width - radius, 0),
            (0, height - radius),
            (width - radius, height - radius),
        )
        for cx, cy in corners:
            square = _RECT(cx, cy, cx + radius, cy + radius)
            user32.FillRect(dc, ctypes.byref(square), magenta)
        if inner > 0:
            gdi32.SelectObject(dc, white)
            for px, py in (
                (radius, radius),
                (width - radius, radius),
                (radius, height - radius),
                (width - radius, height - radius),
            ):
                gdi32.Ellipse(dc, px - inner, py - inner, px + inner, py + inner)
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            if dc:
                if old_brush is not None:
                    gdi32.SelectObject(dc, old_brush)
                if old_pen is not None:
                    gdi32.SelectObject(dc, old_pen)
                for obj in (white, magenta):
                    if obj:
                        gdi32.DeleteObject(obj)
                user32.ReleaseDC(ctypes.c_void_p(hwnd), dc)
        except Exception:  # noqa: BLE001
            pass


def _corner_state(hwnd: int) -> bool | None:
    """读取宿主表面左上角像素判断蒙版是否还在：True 已涂键，False 被重绘，None 读不到。"""
    user32 = _geometry()
    gdi32 = _gdi32()
    if not (user32 and gdi32 and hwnd):
        return None
    dc = None
    try:
        dc = user32.GetDC(ctypes.c_void_p(hwnd))
        if not dc:
            return None
        pixel = int(gdi32.GetPixel(dc, 1, 1))
        if pixel == 0xFFFFFFFF:  # CLR_INVALID
            return None
        return pixel == _COLOR_KEY
    except Exception:  # noqa: BLE001
        return None
    finally:
        if dc:
            try:
                user32.ReleaseDC(ctypes.c_void_p(hwnd), dc)
            except Exception:  # noqa: BLE001
                pass


def _apply_color_key(hwnd: int) -> bool:
    """给窗口加上 WS_EX_LAYERED 并启用圆角蒙版的颜色键透明。

    宿主窗体表面已由 _paint_round_mask 画成白底 + 四角品红，这里只设置颜色键；
    品红像素抠成透明露出桌面，白色卡片范围内的像素保留并正常参与鼠标命中。
    """
    user32 = _geometry()
    if not (user32 and hwnd):
        return False
    try:
        handle = ctypes.c_void_p(hwnd)
        get_style = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        set_style = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        style = int(get_style(handle, _GWL_EXSTYLE))
        if not (style & _WS_EX_LAYERED):
            set_style(handle, _GWL_EXSTYLE, style | _WS_EX_LAYERED)
        return bool(
            user32.SetLayeredWindowAttributes(handle, _COLOR_KEY, 0, _LWA_COLORKEY)
        )
    except Exception:  # noqa: BLE001
        return False


def ensure_chrome() -> None:
    """窗口显示/尺寸变化/页面就绪时刷新圆角蒙版与颜色键。"""
    hwnd = _hwnd_or_zero()
    if hwnd:
        _refresh_mask(hwnd)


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
    global _last_geo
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
        width = max(1, int(round(int(css_w) * _dpi_scale(hwnd))))
        height = max(1, int(round(int(css_h) * _dpi_scale(hwnd))))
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
        # 尺寸变了，圆角蒙版要按新客户区重画，再重新套颜色键
        _refresh_mask(hwnd)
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
        scale = _dpi_scale(hwnd) or 1.0
        return set_content_size(int(round((box[2] - box[0]) / scale)), css_px)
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
        scale = _dpi_scale(hwnd) or 1.0
        return set_content_size(css_px, int(round((box[3] - box[1]) / scale)))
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
    """页面就绪后由悬浮窗调用一次：同步几何缓存并确保颜色键生效，返回空串。"""
    hwnd = _hwnd_or_zero()
    user32 = _geometry()
    if hwnd and user32:
        try:
            box = _rect(user32, hwnd)
            if box:
                global _last_geo
                width = box[2] - box[0]
                height = box[3] - box[1]
                _last_geo = (box[0], box[1], width, height)
                _refresh_mask(hwnd)
        except Exception:  # noqa: BLE001
            pass
    return ""


class AssistBridge:
    """暴露给悬浮窗页面的原生桥（pywebview js_api）。

    只允许三类操作：标题栏拖动、按内容伸缩、回读尺寸，不触碰业务数据。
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
