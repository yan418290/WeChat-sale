"""SQLite 每日自动备份（方案 §12：每日备份、保留 14 天）。

用 sqlite3 在线备份 API 复制数据库，不锁库、不阻塞采集；每天最多一份，
目录名 ``YYYYMMDD``，超过保留天数的历史目录自动清理。备份失败只记录错误，
不影响主流程。
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import Config

__all__ = ["backup_databases", "prune_backups"]

_DAY_DIR_RE = re.compile(r"^\d{8}$")


def backup_databases(
    config: Config, now: datetime | None = None, force: bool = False
) -> dict[str, Any]:
    """执行一次每日备份，返回执行明细。"""
    now = now or datetime.now()
    cfg = config.backup
    day = now.strftime("%Y%m%d")
    result: dict[str, Any] = {
        "enabled": cfg.enabled,
        "day": day,
        "backed_up": [],
        "skipped": [],
        "errors": [],
        "pruned": [],
    }
    if not cfg.enabled:
        result["skipped"].append("备份已关闭")
        return result

    day_dir = config.backup_dir / day
    targets: list[tuple[str, Path]] = [("copilot", Path(config.state_db))]
    if cfg.include_narad:
        targets.append(("narad", Path(config.narad_path)))

    for name, src in targets:
        if not src.exists():
            result["skipped"].append(f"{name}: 源库不存在")
            continue
        dest = day_dir / f"{name}.db"
        if dest.exists() and not force:
            result["skipped"].append(f"{name}: 今日已备份")
            continue
        try:
            day_dir.mkdir(parents=True, exist_ok=True)
            _copy_sqlite(src, dest)
            result["backed_up"].append(str(dest))
        except Exception as exc:  # noqa: BLE001 - 备份失败不应中断主流程
            result["errors"].append(f"{name}: {exc}")

    if result["backed_up"]:
        manifest = day_dir / "manifest.json"
        manifest.write_text(
            json.dumps(
                {"day": day, "created_at": now.isoformat(timespec="seconds"),
                 "files": result["backed_up"]},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    result["pruned"] = prune_backups(config, now=now)
    return result


def prune_backups(config: Config, now: datetime | None = None) -> list[str]:
    """删除超过保留天数的备份目录。"""
    now = now or datetime.now()
    keep_days = max(int(config.backup.keep_days or 0), 0)
    cutoff = (now - timedelta(days=keep_days)).date()
    removed: list[str] = []
    root = config.backup_dir
    if not root.exists():
        return removed
    for child in root.iterdir():
        if not child.is_dir() or not _DAY_DIR_RE.match(child.name):
            continue
        try:
            day = datetime.strptime(child.name, "%Y%m%d").date()
        except ValueError:
            continue
        if day < cutoff:
            try:
                shutil.rmtree(child)
                removed.append(child.name)
            except OSError:
                continue
    return removed


def _copy_sqlite(src: Path, dest: Path) -> None:
    """用 SQLite 在线备份 API 复制，兼容 WAL 模式下的并发读写。"""
    if dest.exists():
        dest.unlink()
    source = sqlite3.connect(str(src))
    target = sqlite3.connect(str(dest))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
