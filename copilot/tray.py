"""Windows 系统托盘图标（纯 Win32 via pywin32；非 Windows 或缺少 pywin32 时不可用）。

用于「关闭主窗口时最小化到系统托盘」：托盘左键恢复主窗口，右键菜单可重新打开或退出程序。
托盘消息循环跑在独立线程，窗口创建/销毁都留在该线程内（Win32 要求同线程）。
"""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Callable

_IS_WINDOWS = sys.platform == "win32"


class TrayIcon:
    WM_TRAY = 0x0400 + 20  # WM_USER + 20

    def __init__(
        self,
        title: str,
        icon_path: str,
        on_open: Callable[[], None],
        on_exit: Callable[[], None],
    ) -> None:
        self._title = str(title or "黑虎AI 签单王")
        self._icon_path = str(icon_path or "")
        self._on_open = on_open
        self._on_exit = on_exit
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._hwnd = 0
        self._alive = False

    @property
    def alive(self) -> bool:
        return bool(self._alive and self._thread and self._thread.is_alive())

    def start(self) -> bool:
        if not _IS_WINDOWS or self._thread is not None:
            return False
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="hh-tray", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        return self.alive

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=1.5)
        self._alive = False

    # ---------------- 托盘线程 ----------------
    def _run(self) -> None:
        try:
            import win32api
            import win32con
            import win32gui
        except Exception:  # noqa: BLE001
            self._ready.set()
            return
        self._win32 = (win32api, win32con, win32gui)
        try:
            hinst = win32api.GetModuleHandle(None)
            hicon = 0
            if self._icon_path:
                try:
                    hicon = int(
                        win32gui.LoadImage(
                            0,
                            self._icon_path,
                            win32con.IMAGE_ICON,
                            16,
                            16,
                            win32con.LR_LOADFROMFILE,
                        )
                        or 0
                    )
                except Exception:  # noqa: BLE001
                    hicon = 0
            if not hicon:
                hicon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
            self._hicon = hicon
            class_name = f"HHAssistTray_{os.getpid()}_{id(self)}"
            message_map = {
                self.WM_TRAY: self._on_tray_msg,
                win32con.WM_DESTROY: self._on_destroy,
            }
            wc = win32gui.WNDCLASS()
            wc.hInstance = hinst
            wc.lpszClassName = class_name
            wc.lpfnWndProc = message_map
            class_atom = win32gui.RegisterClass(wc)
            hwnd = win32gui.CreateWindow(
                class_atom, class_name, 0, 0, 0, 0, 0, 0, 0, hinst, None
            )
            if not hwnd:
                raise RuntimeError("CreateWindow failed")
            self._hwnd = int(hwnd)
            flags = (
                win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
            )
            nid = (
                self._hwnd,
                1,
                flags,
                self.WM_TRAY,
                self._hicon,
                self._title[:127],
            )
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, nid)
            self._alive = True
            self._ready.set()
            while not self._stop.is_set():
                win32gui.PumpWaitingMessages()
                time.sleep(0.03)
        except Exception:  # noqa: BLE001
            self._alive = False
            self._ready.set()
        finally:
            self._alive = False
            try:
                if self._hwnd:
                    win32gui.Shell_NotifyIcon(
                        win32gui.NIM_DELETE, (self._hwnd, 1)
                    )
            except Exception:  # noqa: BLE001
                pass
            try:
                if self._hwnd:
                    win32gui.DestroyWindow(self._hwnd)
            except Exception:  # noqa: BLE001
                pass
            self._hwnd = 0

    def _on_destroy(self, hwnd, msg, wparam, lparam):
        self._alive = False
        return 0

    def _on_tray_msg(self, hwnd, msg, wparam, lparam):
        win32con = self._win32[1]
        if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK):
            self._safe(fn=self._on_open)
        elif lparam in (win32con.WM_RBUTTONUP, win32con.WM_CONTEXTMENU):
            self._open_menu(hwnd)
        return 0

    def _safe(self, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:  # noqa: BLE001
            pass

    def _open_menu(self, hwnd: int) -> None:
        _, win32con, win32gui = self._win32
        menu = 0
        try:
            menu = win32gui.CreatePopupMenu()
            win32gui.AppendMenu(menu, win32con.MF_STRING, 1, "打开主窗口")
            win32gui.AppendMenu(menu, win32con.MF_STRING, 2, "退出程序")
            x, y = win32gui.GetCursorPos()
            win32gui.SetForegroundWindow(hwnd)
            cmd = win32gui.TrackPopupMenu(
                menu,
                win32con.TPM_LEFTALIGN
                | win32con.TPM_RIGHTBUTTON
                | win32con.TPM_RETURNCMD,
                x,
                y,
                0,
                hwnd,
                None,
            )
            try:
                win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            cmd = 0
        finally:
            try:
                if menu:
                    win32gui.DestroyMenu(menu)
            except Exception:  # noqa: BLE001
                pass
        if cmd == 1:
            self._safe(fn=self._on_open)
        elif cmd == 2:
            self._safe(fn=self._on_exit)
