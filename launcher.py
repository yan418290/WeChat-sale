"""黑虎AI 签单王 · 免安装启动器。

双击 exe 后：
1. 配置、客户数据、日志统一保存在用户数据目录（Windows 为 %LOCALAPPDATA%\\黑虎AI签单王），
   升级或重新打包 exe 不会覆盖、不会丢失；
2. 首次运行自动从旧版 exe 目录迁移 config.json 与 data/，并生成缺失的配置；
3. 启动人工工作台与后台巡检（只处理已入库消息，不采集渠道），并打开原生应用窗口（WebView2，无需浏览器）；
4. 已有一个实例在运行时，只打开窗口，不重复启动服务。

如需自定义数据位置，可设置环境变量 COPILOT_HOME。
开发模式：python launcher.py（等价于 python -m copilot.cli serve，但会打开原生窗口）。
"""

from __future__ import annotations

import os
import shutil
import socket
import sys
import threading
import traceback
import urllib.request
import webbrowser
from pathlib import Path

APP_NAME = "黑虎AI 签单王"
APP_EXE = "黑虎AI签单王"
DEFAULT_PORT = 8787
RESOURCE_REL = Path("resources") / "trade-chat-coach-skills-main"
DEV_RESOURCE_REL = Path("refer") / "trade-chat-coach-skills-main"


def base_dir() -> Path:
    """绿色版以 exe 所在目录为根；源码模式以项目根为根（仅用于随包资源）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def user_home_dir() -> Path:
    """配置与个人数据的持久化目录，独立于 exe 所在目录。"""
    override = os.environ.get("COPILOT_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if root:
            return Path(root) / APP_EXE
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_EXE
    return Path.home() / ".copilot"


def _rotate_log(log_path: Path, max_bytes: int = 5 * 1024 * 1024) -> None:
    """日志超过上限时轮转为 app.log.1，避免无限增长。"""
    try:
        if log_path.exists() and log_path.stat().st_size > max_bytes:
            backup = log_path.with_suffix(log_path.suffix + ".1")
            if backup.exists():
                backup.unlink()
            log_path.rename(backup)
    except OSError:
        pass


def setup_runtime(home: Path) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    os.chdir(home)
    data_dir = home / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    log_path = data_dir / "app.log"
    _rotate_log(log_path)
    if getattr(sys, "frozen", False):
        # --noconsole 下 sys.stdout/stderr 可能为 None，统一写入日志
        stream = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stdout = stream
        sys.stderr = stream
    return log_path


def _migrate_legacy(base: Path, home: Path, config_path: Path) -> None:
    """首次使用用户目录时，把旧版 exe 同目录下的配置与数据迁移过来。"""
    if not config_path.exists():
        legacy_config = base / "config.json"
        if legacy_config.exists():
            shutil.copy2(legacy_config, config_path)
    legacy_data = base / "data"
    target_data = home / "data"
    if legacy_data.exists():
        has_legacy = any(legacy_data.iterdir())
        target_empty = not target_data.exists() or not any(target_data.iterdir())
        if has_legacy and target_empty:
            shutil.copytree(legacy_data, target_data, dirs_exist_ok=True)


def _normalize_paths(cfg, home: Path) -> bool:
    """把旧配置里指向临时目录或 exe 目录的绝对路径收敛到用户目录。"""

    def keep_if_inside(value: str, default: str) -> str:
        p = Path(value).expanduser()
        if not p.is_absolute():
            return value
        try:
            p.relative_to(home)
            return value
        except ValueError:
            return default

    old = (cfg.data_dir, cfg.narad_db, cfg.bridge_dir)
    cfg.data_dir = keep_if_inside(cfg.data_dir, "data")
    cfg.narad_db = keep_if_inside(
        cfg.narad_db, str(Path(cfg.data_dir) / "narad.db")
    )
    cfg.bridge_dir = keep_if_inside(
        cfg.bridge_dir, str(Path(cfg.data_dir) / "bridge")
    )
    return old != (cfg.data_dir, cfg.narad_db, cfg.bridge_dir)


def prepare_config(base: Path, home: Path):
    """加载或生成配置，并把话术库指向随包资源。"""
    from copilot.config import Config

    config_path = home / "config.json"
    _migrate_legacy(base, home, config_path)
    existed = config_path.exists()
    cfg = Config.load(config_path) if existed else Config()
    changed = _normalize_paths(cfg, home)

    if (base / RESOURCE_REL / "trade-chat-coach" / "references").exists():
        cfg.phrases_dir = str(base / RESOURCE_REL)
    else:
        # macOS .app：PyInstaller windowed 模式下随包资源在 _MEIPASS
        bundle = getattr(sys, "_MEIPASS", None)
        if bundle and (Path(bundle) / RESOURCE_REL / "trade-chat-coach" / "references").exists():
            cfg.phrases_dir = str(Path(bundle) / RESOURCE_REL)
        elif (base / DEV_RESOURCE_REL / "trade-chat-coach" / "references").exists():
            cfg.phrases_dir = str(base / DEV_RESOURCE_REL)

    cfg.ensure_dirs()
    if not existed or changed:
        cfg.save(config_path)
        print(f"已生成配置：{config_path}")
    return cfg


def _health_ok(port: int, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/healthz", timeout=timeout
        ) as resp:
            return int(getattr(resp, "status", 200)) == 200
    except Exception:
        return False


def pick_port(host: str, preferred: int, span: int = 20) -> int:
    for port in range(preferred, preferred + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"端口 {preferred}-{preferred + span - 1} 均被占用")


def _open_browser(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception as exc:  # 打不开浏览器不影响服务运行
        print(f"打开浏览器失败：{exc}")


def _icon_path() -> str:
    """窗口/任务栏图标：优先随包 assets，源码模式用项目内资源。"""
    candidates = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "copilot" / "assets" / "logo.ico")
    if getattr(sys, "frozen", False):
        candidates.append(base_dir() / "_internal" / "copilot" / "assets" / "logo.ico")
    candidates.append(Path(__file__).resolve().parent / "copilot" / "assets" / "logo.ico")
    for path in candidates:
        if path.is_file():
            return str(path)
    return ""


def _run_native(
    url: str, on_close, cfg=None, config_path: str | None = None, primary: bool = True
) -> bool:
    """用 pywebview（WebView2）打开原生应用窗口；不可用时返回 False 降级浏览器。"""
    try:
        import webview  # type: ignore
    except Exception as exc:  # noqa: BLE001
        print(f"原生窗口不可用（pywebview 未安装）：{exc}")
        return False
    try:
        window = webview.create_window(
            APP_NAME,
            url,
            width=1280,
            height=860,
            min_size=(1040, 700),
            background_color="#f4f6fb",
            text_select=True,
        )
        assist = _attach_assist_window(webview, url, cfg, config_path)
        state = {"exiting": False}
        tray_holder = {"tray": None}

        def _close_action() -> str:
            try:
                mode = str(getattr(cfg.assist, "close_action", "tray") or "tray").strip().lower()
            except Exception:  # noqa: BLE001
                mode = "tray"
            return mode if mode in ("tray", "exit") else "tray"

        def _hide_main() -> None:
            try:
                hwnd = int(window.native.Handle.ToInt64())
                if hwnd:
                    import ctypes

                    ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 0)  # SW_HIDE
                    return
            except Exception:  # noqa: BLE001
                pass
            try:
                window.hide()
            except Exception:  # noqa: BLE001
                pass

        def _open_main(*_args) -> None:
            try:
                window.restore()
                window.show()
            except Exception:  # noqa: BLE001
                pass

        def _stop_tray() -> None:
            tray = tray_holder.get("tray")
            tray_holder["tray"] = None
            if tray is not None:
                try:
                    tray.stop()
                except Exception:  # noqa: BLE001
                    pass

        def _exit_app(*_args) -> None:
            state["exiting"] = True
            try:
                window.destroy()
            except Exception:  # noqa: BLE001
                try:
                    if assist is not None:
                        assist.destroy()
                except Exception:  # noqa: BLE001
                    pass
                if on_close:
                    try:
                        on_close()
                    except Exception:  # noqa: BLE001
                        pass

        def _main_closing(*_args):
            if state["exiting"] or not primary:
                return None
            tray = tray_holder.get("tray")
            if _close_action() == "tray" and tray is not None and tray.alive:
                _hide_main()
                return False  # 取消关闭，最小化到托盘
            return None

        def _main_closed(*_args) -> None:
            if on_close:
                try:
                    on_close()
                except Exception:  # noqa: BLE001
                    pass
            _stop_tray()
            if assist is not None:
                try:
                    assist.destroy()
                except Exception:  # noqa: BLE001
                    pass

        try:
            window.events.closing += _main_closing
            window.events.closed += _main_closed
        except Exception:  # noqa: BLE001
            pass
        if primary:
            try:
                from copilot.tray import TrayIcon

                tray = TrayIcon(
                    APP_NAME, _icon_path(), on_open=_open_main, on_exit=_exit_app
                )
                if tray.start():
                    tray_holder["tray"] = tray
            except Exception as exc:  # noqa: BLE001
                print(f"托盘图标创建失败（关闭主窗口将直接退出）：{exc}")
        webview.start(icon=_icon_path() or None)
        _stop_tray()
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"原生窗口启动失败，改用浏览器：{exc}")
        return False


def _attach_assist_window(webview, url: str, cfg, config_path: str | None):
    """创建常驻置顶的悬浮助手窗口，并注册到工作台开关。"""
    if cfg is None:
        return None
    try:
        from copilot.assist_window import AssistBridge, register
        from copilot.config import (
            ASSIST_COLLAPSED_HEIGHT,
            ASSIST_FOLDED_WIDTH,
            ASSIST_FRAME_PAD_BOTTOM,
            ASSIST_FRAME_PAD_TOP,
            ASSIST_FRAME_PAD_X,
            ASSIST_MIN_HEIGHT,
            ASSIST_MIN_WIDTH,
        )

        assist_cfg = cfg.assist
        # 默认启动为紧凑态（小尺寸只露标题条 + 渠道/采集/生成按钮）：固定用紧凑宽度，
        # 高度先取紧凑初始值，页面就绪后再按实际内容量高微调；展开后的尺寸由页面
        # 通过原生桥控制，属于临时状态，不作为持久尺寸写回。
        width = ASSIST_FOLDED_WIDTH + ASSIST_FRAME_PAD_X * 2
        height = ASSIST_COLLAPSED_HEIGHT + ASSIST_FRAME_PAD_TOP + ASSIST_FRAME_PAD_BOTTOM
        if (int(assist_cfg.width), int(assist_cfg.height)) != (
            ASSIST_FOLDED_WIDTH,
            ASSIST_COLLAPSED_HEIGHT,
        ):
            assist_cfg.width = ASSIST_FOLDED_WIDTH
            assist_cfg.height = ASSIST_COLLAPSED_HEIGHT
            if config_path:
                try:
                    cfg.save(config_path)
                except Exception:  # noqa: BLE001
                    pass

        assist = webview.create_window(
            "黑虎AI签单王",
            f"{url}/assist",
            width=width,
            height=height,
            x=int(assist_cfg.x),
            y=int(assist_cfg.y),
            # pywebview 默认 min_size=(200,100)，会把紧凑态按内容量出的高度夹回 100，
            # 这里给到允许的最小卡片尺寸，由页面按实际内容量高。
            min_size=(ASSIST_MIN_WIDTH, ASSIST_MIN_HEIGHT),
            frameless=True,
            # easy_drag 会把位移增量当成绝对坐标交给 window.move，高 DPI 下窗口
            # 拖不动；改由页面标题栏调用 AssistBridge.startDrag 走原生拖动循环。
            easy_drag=False,
            js_api=AssistBridge(),
            on_top=True,
            resizable=False,
            # 透明 WebView 让页面自绘抗锯齿圆角；窗体默认灰底由 assist_window
            # 以颜色键（LWA_COLORKEY）抠成透明，圆角外直接露出桌面，不再用
            # SetWindowRgn 硬裁切（1-bit 锯齿）。
            transparent=True,
            shadow=False,
            hidden=not bool(assist_cfg.enabled),
            text_select=True,
        )
        register(assist)

        def _on_assist_shown(*_args) -> None:
            try:
                from copilot.assist_window import apply_visibility, ensure_chrome

                ensure_chrome()
                # 透明窗口在导航开始时会被 pywebview 无条件 Show/Activate：
                # 若用户配置为关闭态，显示瞬间要再隐藏回去，避免启动时闪出。
                if not bool(assist_cfg.enabled):
                    apply_visibility(False)
            except Exception:  # noqa: BLE001
                pass

        try:
            assist.events.shown += _on_assist_shown
        except Exception:  # noqa: BLE001
            pass

        if config_path:
            _persist_timer: threading.Timer | None = None
            _persist_lock = threading.Lock()

            def _persist(*_args) -> None:
                # 防抖 400ms：展开/折叠动画每帧都会触发 moved/resized，
                # 同步写盘会把 GUI 线程拖慢，动画期间窗口跟不上内容。
                nonlocal _persist_timer

                def _flush() -> None:
                    nonlocal _persist_timer
                    with _persist_lock:
                        _persist_timer = None
                    # 只持久化位置：宽高由页面按折叠/展开态控制，写回会污染配置
                    try:
                        assist_cfg.x = int(assist.x)
                        assist_cfg.y = int(assist.y)
                        cfg.save(config_path)
                    except Exception:  # noqa: BLE001
                        pass

                with _persist_lock:
                    if _persist_timer is not None:
                        _persist_timer.cancel()
                    _persist_timer = threading.Timer(0.4, _flush)
                    _persist_timer.daemon = True
                    _persist_timer.start()

            try:
                assist.events.moved += _persist
            except Exception:  # noqa: BLE001
                pass
            try:
                assist.events.resized += _persist
            except Exception:  # noqa: BLE001
                pass
        return assist
    except Exception as exc:  # noqa: BLE001
        print(f"悬浮窗创建失败：{exc}")
        return None


def _present(
    url: str,
    stop: threading.Event | None = None,
    cfg=None,
    config_path: str | None = None,
) -> None:
    """优先用原生窗口展示；不可用时退回浏览器。"""
    if _run_native(
        url,
        (lambda *_a: stop.set()) if stop else (lambda *_a: None),
        cfg=cfg,
        config_path=config_path,
        primary=stop is not None,
    ):
        return
    _open_browser(url)
    if stop is not None:
        while not stop.is_set():
            stop.wait(1.0)


def _fatal(title: str, detail: str) -> None:
    try:
        print(detail)
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, detail[-1500:], title, 0x10)
        except Exception:
            pass


def _notify_collection_failures(
    orchestrator, errors: list, check_channels: bool = True
) -> None:
    """巡检发现渠道无法采集/入库时弹出原生提示（按渠道节流，避免反复打扰）。

    check_channels=False 供首轮使用：刚启动时用户还没采过集，此时探测渠道只会
    误报「客户端未打开」，而且部分渠道的探测会顺带把微信窗口唤到前台。
    """
    from copilot.notify import desktop_alert

    channels = getattr(orchestrator, "channels", {}) or {}
    messages: list[str] = []
    # 1) 采集/入库抛出的异常
    for err in errors or []:
        text = str(err or "").strip()
        if not text:
            continue
        for name in channels:
            if text == name or text.startswith(name + ":") or text.startswith(name + "：") or text.startswith(name + " "):
                if text not in messages:
                    messages.append(text)
                break
    # 2) 桌面渠道健康检查（窗口未打开/客户端未登录）
    if check_channels:
        for name, adapter in channels.items():
            healthy = getattr(adapter, "healthy", None)
            if not callable(healthy):
                continue
            try:
                ok = bool(healthy())
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                continue
            detail = getattr(adapter, "status_text", "")
            if callable(detail):
                try:
                    detail = detail()
                except Exception:  # noqa: BLE001
                    detail = ""
            detail = str(detail or "").strip() or "无法读取当前会话，请检查客户端是否已打开"
            msg = f"{name}：{detail}"
            if msg not in messages:
                messages.append(msg)
    for msg in messages:
        desktop_alert("采集失败", msg, key=msg, throttle_seconds=300)


def main() -> int:
    base = base_dir()
    home = user_home_dir()
    setup_runtime(home)
    try:
        cfg = prepare_config(base, home)

        from copilot.channels import build_channels
        from copilot.notify import Notifier
        from copilot.orchestration import Orchestrator
        from copilot.workbench import Workbench

        host = "127.0.0.1"
        port = DEFAULT_PORT

        # 单实例：先查默认端口，再查上次实际使用的端口（默认端口被其它程序占用时）
        # COPILOT_SMOKE=1（打包自检）：跳过单实例检测，直接选空闲端口，
        # 避免与用户已打开的真实实例串台导致自检误判
        port_file = home / "data" / "instance.port"
        smoke_mode = os.environ.get("COPILOT_SMOKE") == "1"
        candidates = [] if smoke_mode else [port]
        try:
            recorded = int(port_file.read_text(encoding="utf-8").strip())
            if recorded not in candidates:
                candidates.append(recorded)
        except (OSError, ValueError):
            pass
        for candidate in candidates:
            if _health_ok(candidate):
                print(f"检测到已运行的实例：http://{host}:{candidate}")
                _present(f"http://{host}:{candidate}")
                return 0
        port = pick_port(host, port)
        try:
            port_file.write_text(str(port), encoding="utf-8")
        except OSError:
            pass
        url = f"http://{host}:{port}"

        orchestrator = Orchestrator(cfg, notifier=Notifier(cfg))
        for adapter in build_channels(cfg):
            orchestrator.register_channel(adapter)
        workbench = Workbench(
            cfg,
            orchestrator,
            host=host,
            port=port,
            config_path=str(home / "config.json"),
        )

        stop = threading.Event()
        server = workbench.make_server()
        threading.Thread(
            target=server.serve_forever, daemon=True, name="copilot-http"
        ).start()

        print(f"{APP_NAME} 已启动：{url}")
        print(
            "启动后不会自动采集、巡检或调用模型：请在「存量导入」点击一键导入，"
            "或在悬浮窗点「采集会话 / 生成话术」手动触发；"
            "话术仅供复制后手动粘贴发送，本版本不做自动发送。"
        )

        try:
            _present(url, stop, cfg=cfg, config_path=str(home / "config.json"))
        finally:
            stop.set()
            server.shutdown()
            server.server_close()
        return 0
    except Exception:
        _fatal(APP_NAME, f"启动失败：\n{traceback.format_exc()}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
