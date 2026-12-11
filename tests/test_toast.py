"""Shared toast animation and ledger shortcut feedback."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from contapy.db import DataStore
from contapy.main_window import MainWindow
from contapy.models import TransactionDraft
from contapy.theme import apply_theme
from contapy.widgets.ledger import LedgerWindow
from contapy.widgets.toast import Toast


class ToastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def parent(self) -> QWidget:
        parent = QWidget()
        parent.resize(800, 600)
        parent.show()
        self.addCleanup(parent.deleteLater)
        return parent

    def test_message_is_centered_and_click_through(self) -> None:
        parent = self.parent()
        toast = Toast(parent)
        toast.SHOW_MS = 10
        toast.HOLD_MS = 5000
        toast.HIDE_MS = 10

        toast.show_message("Copy Transaction")
        QTest.qWait(30)

        self.assertTrue(toast.isVisible())
        self.assertEqual(toast.text(), "Copy Transaction")
        self.assertTrue(
            toast.testAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
        )
        self.assertLessEqual(
            abs(toast.geometry().center().x() - parent.rect().center().x()),
            4,
        )
        self.assertGreater(toast.y(), parent.height() // 2)

    def test_collapses_to_the_bottom_right_and_resets(self) -> None:
        parent = self.parent()
        toast = Toast(parent)
        toast.SHOW_MS = 10
        toast.HOLD_MS = 20
        toast.HIDE_MS = 10

        toast.show_message("Paste Transaction")
        deadline = time.monotonic() + 3
        while not toast.isHidden() and time.monotonic() < deadline:
            QTest.qWait(20)

        self.assertTrue(toast.isHidden())
        self.assertIsNone(toast.graphicsEffect())
        self.assertGreater(toast.x(), parent.width() // 2)
        self.assertGreater(toast.y(), parent.height() // 2)

    def test_retrigger_replaces_the_message(self) -> None:
        parent = self.parent()
        toast = Toast(parent)
        toast.SHOW_MS = 10
        toast.HOLD_MS = 5000
        toast.HIDE_MS = 10

        toast.show_message("Copy Transaction")
        QTest.qWait(30)
        toast.show_message("Paste Transaction")
        QTest.qWait(30)

        self.assertTrue(toast.isVisible())
        self.assertEqual(toast.text(), "Paste Transaction")

    def test_parent_resize_recenters_the_toast(self) -> None:
        parent = self.parent()
        toast = Toast(parent)
        toast.SHOW_MS = 10
        toast.HOLD_MS = 5000
        toast.HIDE_MS = 10

        toast.show_message("Copy Transaction")
        QTest.qWait(30)
        parent.resize(1000, 700)
        QTest.qWait(30)

        self.assertLessEqual(
            abs(toast.geometry().center().x() - parent.rect().center().x()),
            4,
        )


class LedgerToastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "toast.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 0)
        self.store.add_transaction(
            TransactionDraft(
                date="2026-02-14",
                account_id=self.account,
                payee="Coffee",
                category_id=None,
                amount=-10,
            )
        )
        self.window = LedgerWindow(self.store, self.account)
        self.addCleanup(self.window.close)
        self.window.show()
        QTest.qWait(20)

    def test_action_trigger_shows_its_label_without_changing_data(self) -> None:
        before = [
            (row.id, row.amount, row.voided, row.cleared, row.reconciled)
            for row in self.store.ledger_rows(self.account)
        ]

        self.window.act_select_all.trigger()
        self.app.processEvents()

        self.assertIsInstance(self.window.toast, Toast)
        self.assertEqual(self.window.toast.text(), "Select All")
        self.assertTrue(self.window.toast.isVisible())
        after = [
            (row.id, row.amount, row.voided, row.cleared, row.reconciled)
            for row in self.store.ledger_rows(self.account)
        ]
        self.assertEqual(before, after)

    def test_search_shortcut_shows_the_search_toast(self) -> None:
        self.window.search_shortcut.activated.emit()
        self.app.processEvents()

        self.assertEqual(self.window.toast.text(), "Search")
        self.assertTrue(self.window.toast.isVisible())


class MainWindowToastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_main_window_uses_the_shared_toast(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "main-toast.db", seed=False)
        self.addCleanup(store.close)
        window = MainWindow(store)
        self.addCleanup(window.close)
        window.show()
        QTest.qWait(20)

        window.show_toast("Shared toast")
        self.app.processEvents()

        self.assertIsInstance(window.toast, Toast)
        self.assertEqual(window.toast.text(), "Shared toast")
        self.assertTrue(window.toast.isVisible())


if __name__ == "__main__":
    unittest.main()
