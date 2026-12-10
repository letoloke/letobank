"""Dashboard layout regressions for narrow windows."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contapy.db import DataStore
from contapy.main_window import MainWindow
from contapy.theme import apply_theme


class MainWindowLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_spending_revenue_hides_and_returns_with_width(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "layout.db", seed=True)
        window = MainWindow(store)
        try:
            window.show()
            self.app.processEvents()

            window.setFixedSize(900, 700)
            for _ in range(5):
                self.app.processEvents()
            self.assertTrue(window.bar_card.isHidden())

            window.setFixedSize(1500, 800)
            for _ in range(5):
                self.app.processEvents()
            self.assertFalse(window.bar_card.isHidden())
        finally:
            window.close()

    def test_view_menu_exposes_scheduled_columns(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "columns.db", seed=True)
        window = MainWindow(store)
        try:
            view_menu = next(
                action.menu()
                for action in window.menuBar().actions()
                if action.text() == "View"
            )
            self.assertIn(
                "Scheduled Columns…",
                [action.text() for action in view_menu.actions()],
            )
        finally:
            window.close()


    def test_config_backup_prompt_only_when_a_folder_is_missing(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "backup-prompt.db", seed=False)
        window = MainWindow(store)
        try:
            with mock.patch.dict(
                os.environ,
                {
                    "QT_QPA_PLATFORM": "wayland",
                    "LETOBANK_NO_BACKUP_PROMPT": "",
                },
                clear=False,
            ), mock.patch(
                "contapy.main_window.config_backup_dir",
                return_value=None,
            ):
                self.assertTrue(window._config_backup_needed())

            with mock.patch.dict(
                os.environ,
                {
                    "QT_QPA_PLATFORM": "wayland",
                    "LETOBANK_NO_BACKUP_PROMPT": "",
                },
                clear=False,
            ), mock.patch(
                "contapy.main_window.config_backup_dir",
                return_value=Path("/tmp"),
            ):
                self.assertFalse(window._config_backup_needed())

            blocked = Path(tmp.name) / "blocked"
            blocked.write_text("not a folder", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {
                    "QT_QPA_PLATFORM": "wayland",
                    "LETOBANK_NO_BACKUP_PROMPT": "",
                },
                clear=False,
            ), mock.patch(
                "contapy.main_window.config_backup_dir",
                return_value=blocked,
            ):
                self.assertTrue(window._config_backup_needed())

            with mock.patch.dict(
                os.environ,
                {
                    "QT_QPA_PLATFORM": "wayland",
                    "LETOBANK_NO_BACKUP_PROMPT": "1",
                },
                clear=False,
            ):
                self.assertFalse(window._config_backup_needed())

            with mock.patch.dict(
                os.environ, {"QT_QPA_PLATFORM": "offscreen"}, clear=False
            ):
                self.assertFalse(window._config_backup_needed())
        finally:
            window.close()

    def test_close_is_ignored_until_config_backup_is_confirmed(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "backup-close.db", seed=False)
        window = MainWindow(store)
        window._confirm_config_backup = mock.Mock(return_value=False)
        event = mock.Mock()
        try:
            window.closeEvent(event)
            event.ignore.assert_called_once()
            event.accept.assert_not_called()
            self.assertFalse(window._closing)
        finally:
            window._confirm_config_backup = mock.Mock(return_value=True)
            window.close()


if __name__ == "__main__":
    unittest.main()
