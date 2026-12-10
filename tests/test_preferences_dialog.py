"""PreferencesDialog uses the available screen height."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contapy.db import DataStore
from contapy.theme import apply_theme
from contapy.widgets.dialogs import PreferencesDialog


class PreferencesDialogSizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_dialog_uses_the_available_height(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "prefs.db", seed=False)
        self.addCleanup(store.close)
        dialog = PreferencesDialog(store)
        self.addCleanup(dialog.deleteLater)

        screen = dialog.screen()
        assert screen is not None
        available = screen.availableGeometry()
        self.assertLessEqual(dialog.height(), available.height())
        self.assertGreaterEqual(
            dialog.height(), available.height() - 64
        )
        self.assertLessEqual(dialog.width(), available.width())

    def test_file_chooser_can_switch_between_letobank_qt_and_portal(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "prefs.db", seed=False)
        self.addCleanup(store.close)
        dialog = PreferencesDialog(store)
        self.addCleanup(dialog.deleteLater)

        labels = [
            dialog.file_chooser_combo.itemText(index)
            for index in range(dialog.file_chooser_combo.count())
        ]
        self.assertIn("LetoBank chooser (superfile style)", labels)
        self.assertIn("Qt file dialog (reliable)", labels)
        self.assertIn("System portal (Folio on Omarchy)", labels)


if __name__ == "__main__":
    unittest.main()
