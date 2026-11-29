"""Tests for the portable setup backup archive."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from contapy.activity import activity_log_path
from contapy.backup import README_NAME, backup_setup
from contapy.config import config_path
from contapy.db import DataStore


class BackupSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = {
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "XDG_DATA_HOME": str(self.root / "data"),
        }

    def test_archive_contains_database_config_activity_and_readme(self) -> None:
        store = DataStore(self.root / "data" / "contapy.db", seed=True)
        self.addCleanup(store.close)
        config = config_path(self.env)
        config.parent.mkdir(parents=True)
        config.write_text('{"theme": "letobank-cli"}', encoding="utf-8")
        activity = activity_log_path(store.path)
        activity.write_text("# Activity\n", encoding="utf-8")
        target = self.root / "setup.zip"

        result = backup_setup(store, target, environ=self.env)
        self.assertEqual(result, target)

        with zipfile.ZipFile(target) as archive:
            names = set(archive.namelist())
            self.assertEqual(
                names,
                {
                    "contapy.db",
                    "config.json",
                    "activity-history.md",
                    README_NAME,
                },
            )
            self.assertIn(
                "Restore on another computer",
                archive.read(README_NAME).decode("utf-8"),
            )
            archive.extract("contapy.db", self.root / "extract")
            archive.extract("config.json", self.root / "extract")

        snapshot = self.root / "extract" / "contapy.db"
        source = store.conn.execute(
            "SELECT COUNT(*) FROM transactions"
        ).fetchone()[0]
        copied = sqlite3.connect(snapshot).execute(
            "SELECT COUNT(*) FROM transactions"
        ).fetchone()[0]
        self.assertEqual(copied, source)
        self.assertEqual(
            (self.root / "extract" / "config.json").read_text(
                encoding="utf-8"
            ),
            '{"theme": "letobank-cli"}',
        )

    def test_archive_still_works_without_config_or_activity(self) -> None:
        store = DataStore(self.root / "data" / "contapy.db", seed=True)
        self.addCleanup(store.close)
        target = self.root / "bare"

        result = backup_setup(store, target, environ=self.env)
        self.assertEqual(result, target.with_suffix(".zip"))
        with zipfile.ZipFile(result) as archive:
            self.assertEqual(
                set(archive.namelist()), {"contapy.db", README_NAME}
            )


if __name__ == "__main__":
    unittest.main()
