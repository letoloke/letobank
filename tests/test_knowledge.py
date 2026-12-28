"""Tests for the ? knowledge base and documentation search."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from contapy.db import DataStore
from contapy.knowledge import (
    KnowledgeArticle,
    article_snippet,
    parse_articles,
    search_articles,
)
from contapy.main_window import MainWindow
from contapy.shortcut_manager import ShortcutManager, is_help_key_event
from contapy.theme import apply_theme
from contapy.widgets.dialogs import KnowledgeBaseDialog, ShortcutsDialog


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def key_event(
    key: Qt.Key,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> QKeyEvent:
    return QKeyEvent(QEvent.Type.KeyPress, key, modifiers)


class KnowledgeSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = app()
        apply_theme(cls.app)

    def test_documentation_contains_revert_import_help(self) -> None:
        articles = parse_articles()
        self.assertGreater(len(articles), 30)
        matches = search_articles("revert an import", articles)
        self.assertTrue(matches)
        first = matches[0]
        self.assertEqual(first.title, "Pre-import backups and reverting")
        self.assertIn("Revert Last Import", first.body)
        self.assertIn("import", article_snippet(first, "revert import"))

    def test_search_is_accent_insensitive_and_ignores_stop_words(self) -> None:
        articles = parse_articles(
            "# Docs\n\n## Café\n\nHow to use configuración\n\n"
            "## Other\n\nUnrelated text\n"
        )
        self.assertEqual([a.title for a in articles], ["Café", "Other"])
        self.assertEqual(
            [a.title for a in search_articles("how to use cafe", articles)],
            ["Café"],
        )
        self.assertEqual(
            [a.title for a in search_articles("configuracion", articles)],
            ["Café"],
        )
        self.assertEqual(search_articles("nothing-here", articles), [])

    def test_dialog_searches_revert_import_and_shows_the_article(self) -> None:
        dialog = KnowledgeBaseDialog()
        self.addCleanup(dialog.close)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()

        self.assertIs(self.app.focusWidget(), dialog.search_edit)
        self.assertGreater(dialog.results.count(), 30)
        dialog.search_edit.setText("revert an import")
        self.app.processEvents()

        self.assertGreater(dialog.results.count(), 0)
        self.assertTrue(
            dialog.results.item(0).text().startswith(
                "Pre-import backups and reverting"
            )
        )
        self.assertIn("matching topic", dialog.summary_label.text())
        text = dialog.content.toPlainText()
        self.assertIn("Revert Last Import", text)
        self.assertIn("File → Import Transactions", text)

        dialog.search_edit.setText("zzzz-no-such-topic")
        self.app.processEvents()
        self.assertEqual(dialog.results.count(), 0)
        self.assertIn("No matching", dialog.summary_label.text())
        self.assertIn("No matching", dialog.content.toPlainText())

    def test_down_arrow_moves_from_search_to_results(self) -> None:
        dialog = KnowledgeBaseDialog()
        self.addCleanup(dialog.close)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        QTest.keyClick(dialog.search_edit, Qt.Key.Key_Down)
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), dialog.results)

    def test_shortcuts_dialog_lists_the_question_mark_shortcut(self) -> None:
        dialog = ShortcutsDialog()
        self.addCleanup(dialog.deleteLater)
        shortcuts = [
            dialog.table.item(row, 1).text()
            for row in range(dialog.table.rowCount())
        ]
        self.assertIn("?", shortcuts)
        dialog.search_edit.setText("knowledge base")
        self.assertEqual(dialog.visible_rows(), 1)


class KnowledgeShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = app()
        apply_theme(cls.app)

    def test_question_mark_opens_knowledge_base_from_anywhere(self) -> None:
        manager = ShortcutManager(self.app)
        self.addCleanup(self.app.removeEventFilter, manager)
        event = key_event(
            Qt.Key.Key_Question, Qt.KeyboardModifier.ShiftModifier
        )
        self.assertTrue(manager.eventFilter(None, event))
        self.app.processEvents()
        dialog = self.app.activeModalWidget()
        self.assertIsInstance(dialog, KnowledgeBaseDialog)
        dialog.close()

    def test_shift_slash_also_opens_knowledge_base(self) -> None:
        manager = ShortcutManager(self.app)
        self.addCleanup(self.app.removeEventFilter, manager)
        event = key_event(Qt.Key.Key_Slash, Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(manager.eventFilter(None, event))
        self.app.processEvents()
        dialog = self.app.activeModalWidget()
        self.assertIsInstance(dialog, KnowledgeBaseDialog)
        dialog.close()
        self.assertTrue(
            is_help_key_event(key_event(Qt.Key.Key_Question))
        )
        self.assertFalse(
            is_help_key_event(
                key_event(Qt.Key.Key_Question, Qt.KeyboardModifier.ControlModifier)
            )
        )

    def test_question_mark_is_typed_inside_text_inputs(self) -> None:
        manager = ShortcutManager(self.app)
        self.addCleanup(self.app.removeEventFilter, manager)
        edit = QLineEdit()
        self.addCleanup(edit.close)
        self.addCleanup(edit.deleteLater)
        edit.show()
        edit.setFocus()
        self.app.processEvents()
        event = key_event(
            Qt.Key.Key_Question, Qt.KeyboardModifier.ShiftModifier
        )
        self.assertFalse(manager.eventFilter(edit, event))
        self.app.processEvents()
        self.assertNotIsInstance(
            self.app.activeModalWidget(), KnowledgeBaseDialog
        )

    def test_main_window_help_menu_opens_knowledge_base(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "help.db", seed=False)
        self.addCleanup(store.close)
        window = MainWindow(store)
        self.addCleanup(window.close)
        help_menu = next(
            action.menu()
            for action in window.menuBar().actions()
            if action.text() == "Help"
        )
        labels = [action.text() for action in help_menu.actions()]
        self.assertIn("Knowledge Base (?)", labels)
        self.assertIn("Keyboard Shortcuts", labels)

        with mock.patch(
            "contapy.main_window.KnowledgeBaseDialog"
        ) as dialog_cls:
            window.act_knowledge.trigger()
        dialog_cls.assert_called_once_with(window)
        dialog_cls.return_value.exec.assert_called_once()


if __name__ == "__main__":
    unittest.main()
