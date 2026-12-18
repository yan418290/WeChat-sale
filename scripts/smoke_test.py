"""打包产物自检：启动打包好的应用，等待服务可访问 /healthz 后结束进程。

用法：
    python scripts/smoke_test.py dist/黑虎AI签单王/黑虎AI签单王.exe
    python scripts/smoke_test.py dist/黑虎AI签单王.app/Contents/MacOS/黑虎AI签单王

判定标准：应用在隔离的用户目录（COPILOT_HOME 指向临时目录）下完成配置生成、
数据库初始化并对外提供健康检查接口。任一环节失败即退出码非 0。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PORT_FILE_WAIT_SECONDS = 120
HEALTH_WAIT_SECONDS = 60


def wait_for_port_file(home: Path) -> int:
    """launcher 首次启动会把选定端口写入 <home>/data/instance.port。"""
    port_file = home / "data" / "instance.port"
    deadline = time.monotonic() + PORT_FILE_WAIT_SECONDS
    while time.monotonic() < deadline:
        try:
            return int(port_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            time.sleep(1.0)
    raise TimeoutError(f"{PORT_FILE_WAIT_SECONDS} 秒内未出现端口文件：{port_file}")


def health_ok(port: int) -> bool:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/healthz", timeout=2.0
        ) as resp:
            return int(getattr(resp, "status", 200)) == 200
    except Exception:
        return False


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    app = Path(sys.argv[1])
    if not app.exists():
        print(f"[FAIL] 产物不存在：{app}")
        return 1

    home = Path(tempfile.mkdtemp(prefix="heihu_smoke_"))
    log_path = home / "smoke_app.log"
    env = dict(os.environ, COPILOT_HOME=str(home), COPILOT_SMOKE="1")
    print(f"[SMOKE] 启动：{app}")
    print(f"[SMOKE] 用户目录：{home}")
    with open(log_path, "wb") as log:
        proc = subprocess.Popen([str(app)], env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            port = wait_for_port_file(home)
            print(f"[SMOKE] 端口：{port}")
            deadline = time.monotonic() + HEALTH_WAIT_SECONDS
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(
                        f"进程提前退出（码 {proc.returncode}），日志：{log_path}"
                    )
                if health_ok(port):
                    print("[PASS] /healthz 正常，产物可启动")
                    return 0
                time.sleep(1.0)
            raise TimeoutError(f"{HEALTH_WAIT_SECONDS} 秒内 /healthz 未通过")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
            print(f"[SMOKE] 应用日志：{log_path}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[FAIL] {exc}")
        raise SystemExit(1)
