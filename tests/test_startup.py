"""Tests for the startup database chooser."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton

from contapy.theme import apply_theme
from contapy.widgets.startup import StartupDatabaseDialog


class StartupDatabaseDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(dir=Path.home())
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def test_existing_database_is_ready(self) -> None:
        path = self.folder / "main.db"
        path.write_bytes(b"")
        dialog = StartupDatabaseDialog(path, path)
        self.addCleanup(dialog.deleteLater)

        self.assertEqual(dialog.database_path(), path)
        self.assertEqual(dialog.path_label.text(), str(path))
        self.assertTrue(dialog.start_button.isEnabled())
        self.assertTrue(dialog.start_button.isDefault())
        self.assertEqual(dialog.status_label.text(), "Ready.")

    def test_missing_last_database_disables_start(self) -> None:
        path = self.folder / "missing.db"
        dialog = StartupDatabaseDialog(path, path)
        self.addCleanup(dialog.deleteLater)

        self.assertFalse(dialog.start_button.isEnabled())
        self.assertIn("not found", dialog.status_label.text())

    def test_temporary_database_disables_start(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "temp.db"
            path.write_bytes(b"")
            dialog = StartupDatabaseDialog(path, path)
            self.addCleanup(dialog.deleteLater)

            self.assertFalse(dialog.start_button.isEnabled())
            self.assertIn("temporary", dialog.status_label.text().lower())

    def test_change_selects_another_database(self) -> None:
        missing = self.folder / "missing.db"
        chosen = self.folder / "chosen.db"
        chosen.write_bytes(b"")
        dialog = StartupDatabaseDialog(missing, missing)
        self.addCleanup(dialog.deleteLater)

        with mock.patch.object(
            QFileDialog,
            "getOpenFileName",
            return_value=(str(chosen), ""),
        ):
            dialog.change_button.click()

        self.assertEqual(dialog.database_path(), chosen)
        self.assertEqual(dialog.path_label.text(), str(chosen))
        self.assertTrue(dialog.start_button.isEnabled())

    def test_only_start_and_change_buttons_are_shown(self) -> None:
        path = self.folder / "main.db"
        path.write_bytes(b"")
        dialog = StartupDatabaseDialog(path, path)
        self.addCleanup(dialog.deleteLater)

        labels = {
            button.text() for button in dialog.findChildren(QPushButton)
        }
        self.assertEqual(labels, {"Change…", "Start"})


if __name__ == "__main__":
    unittest.main()
