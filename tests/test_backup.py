"""每日备份测试：备份生成、同日跳过、强制覆盖、按保留天数清理。"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from copilot.backup import backup_databases, prune_backups
from copilot.config import Config


def _make_db(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS t (v TEXT)")
        conn.execute("INSERT INTO t (v) VALUES (?)", (value,))
        conn.commit()
    finally:
        conn.close()


def _read_value(path: Path) -> str:
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute("SELECT v FROM t ORDER BY rowid DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    return str(row[0]) if row else ""


class BackupTest(unittest.TestCase):
    def _config(self, tmp: str) -> Config:
        cfg = Config(
            data_dir=str(Path(tmp) / "data"),
            bridge_dir=str(Path(tmp) / "bridge"),
            narad_db=str(Path(tmp) / "data" / "narad.db"),
        )
        cfg.ensure_dirs()
        return cfg

    def test_daily_backup_creates_sqlite_copies_and_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            _make_db(cfg.state_db, "copilot-v1")
            _make_db(cfg.narad_path, "narad-v1")
            now = datetime(2026, 12, 4, 10, 0, 0)

            result = backup_databases(cfg, now=now)

            self.assertEqual(len(result["backed_up"]), 2)
            self.assertEqual(result["errors"], [])
            day_dir = cfg.backup_dir / "20261204"
            self.assertEqual(_read_value(day_dir / "copilot.db"), "copilot-v1")
            self.assertEqual(_read_value(day_dir / "narad.db"), "narad-v1")
            manifest = json.loads((day_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["day"], "20261204")
            self.assertEqual(len(manifest["files"]), 2)

    def test_same_day_skips_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            _make_db(cfg.state_db, "v1")
            now = datetime(2026, 12, 4, 10, 0, 0)
            backup_databases(cfg, now=now)

            _make_db(cfg.state_db, "v2")
            skipped = backup_databases(cfg, now=now)
            self.assertEqual(skipped["backed_up"], [])
            self.assertTrue(any("今日已备份" in s for s in skipped["skipped"]))
            dest = cfg.backup_dir / "20261204" / "copilot.db"
            self.assertEqual(_read_value(dest), "v1")

            forced = backup_databases(cfg, now=now, force=True)
            self.assertEqual(len(forced["backed_up"]), 1)
            self.assertEqual(_read_value(dest), "v2")

    def test_prune_removes_dirs_older_than_keep_days(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            cfg.backup.keep_days = 14
            for day in ("20261101", "20261120", "20261201"):
                (cfg.backup_dir / day).mkdir(parents=True, exist_ok=True)

            removed = prune_backups(cfg, now=datetime(2026, 12, 4, 10, 0, 0))

            self.assertEqual(removed, ["20261101"])
            self.assertTrue((cfg.backup_dir / "20261120").exists())
            self.assertTrue((cfg.backup_dir / "20261201").exists())

    def test_disabled_backup_does_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            cfg.backup.enabled = False
            _make_db(cfg.state_db, "v1")

            result = backup_databases(cfg, now=datetime(2026, 12, 4, 10, 0, 0))

            self.assertEqual(result["backed_up"], [])
            self.assertFalse((cfg.backup_dir / "20261204").exists())


class LauncherOpsTest(unittest.TestCase):
    def test_rotate_log_moves_oversized_file(self) -> None:
        from launcher import _rotate_log

        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "app.log"
            log_path.write_text("x" * 50, encoding="utf-8")

            _rotate_log(log_path, max_bytes=10)
            self.assertFalse(log_path.exists())
            backup = Path(tmp) / "app.log.1"
            self.assertTrue(backup.exists())
            self.assertEqual(backup.read_text(encoding="utf-8"), "x" * 50)

            # 轮转后旧备份被覆盖，不无限堆积
            log_path.write_text("y" * 50, encoding="utf-8")
            _rotate_log(log_path, max_bytes=10)
            self.assertEqual(backup.read_text(encoding="utf-8"), "y" * 50)

            # 未超限时保持原样
            log_path.write_text("small", encoding="utf-8")
            _rotate_log(log_path, max_bytes=1024)
            self.assertTrue(log_path.exists())


if __name__ == "__main__":
    unittest.main()
