"""Tests for the tiled/floating ledger window option."""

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


class LedgerWindowModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DataStore(Path(self.tmp.name) / "windows.db", seed=True)
        self.window = MainWindow(self.store)
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        for ledger in list(self.window.ledgers.values()):
            ledger.close()
        self.window.close()
        self.store.close()
        self.tmp.cleanup()

    def test_tiled_ledger_is_a_regular_top_level_window(self) -> None:
        account = self.store.accounts()[0]
        with mock.patch(
            "contapy.main_window.ledger_window_mode", return_value="tile"
        ):
            self.window.open_ledger(account.id)
        ledger = self.window.ledgers[account.id]
        self.assertIsNone(ledger.parent())
        self.assertTrue(ledger.isWindow())

    def test_floating_ledger_is_transient(self) -> None:
        account = self.store.accounts()[0]
        with mock.patch(
            "contapy.main_window.ledger_window_mode", return_value="float"
        ):
            self.window.open_ledger(account.id)
        ledger = self.window.ledgers[account.id]
        self.assertIs(ledger.parent(), self.window)


if __name__ == "__main__":
    unittest.main()
