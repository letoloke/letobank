"""Tests for LetoBank's superfile-inspired file chooser."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtGui import QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from contapy.config import (
    chooser_bookmarks,
    chooser_sort,
    last_chooser_location,
    remember_chooser_location,
    remember_chooser_sort,
)
from contapy.theme import apply_theme
from contapy.widgets.file_chooser import (
    PATH_ROLE,
    FileChooserDialog,
    _parse_filters,
    choose_paths,
)


class FileChooserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        (self.folder / "Accounts").mkdir()
        (self.folder / "Statements").mkdir()
        (self.folder / "MercadoPago-2026-12-01.csv").write_text(
            "date,amount\n", encoding="utf-8"
        )
        (self.folder / "MercadoPago-2026-11-01.csv").write_text(
            "date,amount\n", encoding="utf-8"
        )
        (self.folder / "Nubank-2026-11.pdf").write_bytes(b"%PDF-1.4\n")
        (self.folder / "notes.md").write_text("notes\n", encoding="utf-8")
        (self.folder / ".hidden.txt").write_text(
            "hidden\n", encoding="utf-8"
        )

    def dialog(self, **kwargs) -> FileChooserDialog:
        dialog = FileChooserDialog(
            None, title="Choose", start=self.folder, **kwargs
        )
        self.addCleanup(dialog.deleteLater)
        return dialog

    @staticmethod
    def row_for(dialog: FileChooserDialog, name: str) -> int:
        for row, entry in enumerate(dialog._visible):
            if entry.name == name:
                return row
        raise AssertionError(f"{name} not in {[e.name for e in dialog._visible]}")

    def test_folders_are_first_and_filters_are_applied(self) -> None:
        dialog = self.dialog(filters="CSV files (*.csv);;All files (*)")
        names = [entry.name for entry in dialog._visible]

        self.assertEqual(names[0], "Accounts")
        self.assertEqual(names[1], "Statements")
        self.assertIn("MercadoPago-2026-11-01.csv", names)
        self.assertIn("MercadoPago-2026-12-01.csv", names)
        self.assertNotIn("Nubank-2026-11.pdf", names)
        self.assertNotIn("notes.md", names)
        self.assertNotIn(".hidden.txt", names)

    def test_search_filters_the_current_folder(self) -> None:
        dialog = self.dialog(filters="All files (*)")
        dialog.search_edit.setText("2026-12")
        names = [entry.name for entry in dialog._visible]

        self.assertEqual(names, ["MercadoPago-2026-12-01.csv"])

    def test_hidden_files_can_be_shown(self) -> None:
        dialog = self.dialog(filters="All files (*)")
        self.assertNotIn(
            ".hidden.txt", [entry.name for entry in dialog._visible]
        )
        dialog._toggle_hidden()
        self.assertIn(
            ".hidden.txt", [entry.name for entry in dialog._visible]
        )

    def test_navigation_and_parent(self) -> None:
        dialog = self.dialog(filters="All files (*)")
        accounts = self.folder / "Accounts"
        dialog.navigate(accounts)
        self.assertEqual(dialog.current_dir, accounts)
        self.assertEqual(dialog.path_bar.path_edit.text(), str(accounts))
        dialog.go_up()
        self.assertEqual(dialog.current_dir, self.folder)

    def test_multiple_selection_accepts_checked_files(self) -> None:
        dialog = self.dialog(filters="All files (*)", multiple=True)
        first = self.row_for(dialog, "MercadoPago-2026-11-01.csv")
        dialog.table.move_to(first)
        dialog._toggle_current()
        second = self.row_for(dialog, "MercadoPago-2026-12-01.csv")
        dialog.table.move_to(second)
        dialog._toggle_current()

        self.assertIn("Open 2 files", dialog.accept_button.text())
        dialog.accept()
        self.assertEqual(
            dialog.result_paths,
            [
                self.folder / "MercadoPago-2026-11-01.csv",
                self.folder / "MercadoPago-2026-12-01.csv",
            ],
        )
        self.assertEqual(dialog.result(), int(QMessageBox.DialogCode.Accepted))

    def test_single_selection_accepts_the_current_file(self) -> None:
        dialog = self.dialog(filters="All files (*)")
        dialog.table.move_to(self.row_for(dialog, "notes.md"))
        dialog.accept()
        self.assertEqual(dialog.result_paths, [self.folder / "notes.md"])

    def test_save_mode_adds_the_default_suffix(self) -> None:
        dialog = self.dialog(
            filters="CSV files (*.csv)",
            save=True,
            suggested_name="export.csv",
            default_suffix=".csv",
        )
        assert dialog.filename_edit is not None
        dialog.filename_edit.setText("statement")
        dialog.accept()
        self.assertEqual(
            dialog.result_paths, [self.folder / "statement.csv"]
        )

    def test_save_mode_asks_before_replacing(self) -> None:
        existing = self.folder / "existing.csv"
        existing.write_text("old\n", encoding="utf-8")
        dialog = self.dialog(
            filters="CSV files (*.csv)",
            save=True,
            suggested_name="existing.csv",
            default_suffix=".csv",
        )
        assert dialog.filename_edit is not None
        with mock.patch(
            "contapy.widgets.file_chooser.QMessageBox.question",
            return_value=QMessageBox.StandardButton.No,
        ):
            dialog.accept()
        self.assertEqual(dialog.result_paths, [])

        dialog2 = self.dialog(
            filters="CSV files (*.csv)",
            save=True,
            suggested_name="existing.csv",
            default_suffix=".csv",
        )
        with mock.patch(
            "contapy.widgets.file_chooser.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            dialog2.accept()
        self.assertEqual(dialog2.result_paths, [existing])

    def test_choose_paths_returns_the_dialog_result(self) -> None:
        chosen = [self.folder / "notes.md"]
        with mock.patch(
            "contapy.widgets.file_chooser.FileChooserDialog"
        ) as dialog_cls:
            instance = dialog_cls.return_value
            instance.exec.return_value = FileChooserDialog.DialogCode.Accepted
            instance.result_paths = chosen
            self.assertEqual(
                choose_paths(None, "Choose", self.folder), chosen
            )

    def test_directory_mode_lists_folders_and_chooses_the_current_one(
        self,
    ) -> None:
        dialog = self.dialog(filters="All files (*)", directory=True)
        names = [entry.name for entry in dialog._visible]

        self.assertTrue(dialog._directory)
        self.assertEqual(dialog.accept_button.text(), "Choose folder")
        self.assertIn("Accounts", names)
        self.assertIn("Statements", names)
        self.assertNotIn("notes.md", names)
        self.assertNotIn("MercadoPago-2026-12-01.csv", names)

        dialog.accept()
        self.assertEqual(
            dialog.result_paths, [self.folder.resolve()]
        )

    def test_new_folder_is_created_and_selected(self) -> None:
        dialog = self.dialog(filters="All files (*)")
        with mock.patch(
            "contapy.widgets.file_chooser.QInputDialog.getText",
            return_value=("NewFolder", True),
        ):
            dialog._create_folder()

        target = self.folder / "NewFolder"
        self.assertTrue(target.is_dir())
        self.assertIn("NewFolder", [entry.name for entry in dialog._visible])
        current = dialog._current_entry()
        self.assertIsNotNone(current)
        self.assertEqual(current.path, target)

    def test_new_folder_in_directory_mode_becomes_the_choice(self) -> None:
        dialog = self.dialog(filters="All files (*)", directory=True)
        with mock.patch(
            "contapy.widgets.file_chooser.QInputDialog.getText",
            return_value=("Backups", True),
        ):
            dialog._create_folder()

        target = self.folder / "Backups"
        self.assertTrue(target.is_dir())
        self.assertEqual(dialog.current_dir, target)
        dialog.accept()
        self.assertEqual(dialog.result_paths, [target])

    def test_new_folder_rejects_duplicates_and_separators(self) -> None:
        dialog = self.dialog(filters="All files (*)")
        with mock.patch(
            "contapy.widgets.file_chooser.QInputDialog.getText",
            return_value=("Accounts", True),
        ), mock.patch(
            "contapy.widgets.file_chooser.QMessageBox.warning"
        ) as warning:
            dialog._create_folder()
        warning.assert_called_once()

        with mock.patch(
            "contapy.widgets.file_chooser.QInputDialog.getText",
            return_value=("bad/name", True),
        ), mock.patch(
            "contapy.widgets.file_chooser.QMessageBox.warning"
        ) as warning:
            dialog._create_folder()
        warning.assert_called_once()

    def test_new_folder_can_be_cancelled(self) -> None:
        dialog = self.dialog(filters="All files (*)")
        with mock.patch(
            "contapy.widgets.file_chooser.QInputDialog.getText",
            return_value=("Ignored", False),
        ):
            dialog._create_folder()
        self.assertFalse((self.folder / "Ignored").exists())

    def test_chooser_remembers_the_last_location_per_key(self) -> None:
        config_home = self.folder / "config-home"
        config_home.mkdir()
        mercado = self.folder / "mercado"
        mercado.mkdir()
        (mercado / "one.csv").write_text("x\n", encoding="utf-8")
        airbnb = self.folder / "airbnb"
        airbnb.mkdir()
        (airbnb / "two.csv").write_text("x\n", encoding="utf-8")

        with mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": str(config_home)}
        ):
            remember_chooser_location("import.mercadopago", mercado)
            remember_chooser_location("import.airbnb", airbnb)
            dialog = FileChooserDialog(
                None,
                title="Choose",
                start=Path.home(),
                filters="All files (*)",
                key="import.mercadopago",
            )
            self.addCleanup(dialog.deleteLater)

            self.assertEqual(dialog.current_dir, mercado.resolve())
            self.assertIn(
                "one.csv", [entry.name for entry in dialog._visible]
            )
            dialog.table.move_to(self.row_for(dialog, "one.csv"))
            dialog.accept()
            self.assertEqual(
                last_chooser_location("import.mercadopago"), mercado
            )
            self.assertEqual(
                last_chooser_location("import.airbnb"), airbnb
            )

    def test_alt_s_focuses_the_sidebar(self) -> None:
        dialog = self.dialog(filters="All files (*)")
        shortcuts = {
            shortcut.key().toString(): shortcut
            for shortcut in dialog.findChildren(QShortcut)
        }
        self.assertIn("Alt+S", shortcuts)
        dialog.sidebar.setCurrentRow(-1)
        with mock.patch.object(
            dialog.sidebar, "select_path"
        ) as select, mock.patch.object(
            dialog.sidebar, "setFocus"
        ) as focus:
            shortcuts["Alt+S"].activated.emit()
        select.assert_called_once_with(dialog.current_dir)
        focus.assert_called_once()

    def test_ctrl_b_bookmarks_and_unbookmarks_the_current_folder(self) -> None:
        config_home = self.folder / "config-home-bookmarks"
        config_home.mkdir()
        with mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": str(config_home)}
        ):
            dialog = self.dialog(filters="All files (*)")
            shortcuts = {
                shortcut.key().toString(): shortcut
                for shortcut in dialog.findChildren(QShortcut)
            }
            self.assertIn("Ctrl+B", shortcuts)
            self.assertFalse(dialog.sidebar.has_path(self.folder))

            shortcuts["Ctrl+B"].activated.emit()
            self.assertEqual(
                chooser_bookmarks(), [self.folder.resolve()]
            )
            self.assertTrue(dialog.sidebar.has_path(self.folder))
            self.assertIn("Bookmark added", dialog.status_label.text())

            shortcuts["Ctrl+B"].activated.emit()
            self.assertEqual(chooser_bookmarks(), [])
            self.assertFalse(dialog.sidebar.has_path(self.folder))
            self.assertIn("Removed bookmark", dialog.status_label.text())

    def test_bookmarks_are_first_and_focused_when_opening(self) -> None:
        accounts = (self.folder / "Accounts").resolve()
        statements = (self.folder / "Statements").resolve()
        with mock.patch(
            "contapy.widgets.file_chooser.chooser_bookmarks",
            return_value=[accounts, statements],
        ):
            dialog = self.dialog(filters="All files (*)")
            dialog.show()
            QTest.qWait(30)
            self.addCleanup(dialog.close)

            self.assertEqual(dialog.sidebar.item(0).text(), "Bookmarks")
            self.assertEqual(
                dialog.sidebar.item(1).data(PATH_ROLE), str(accounts)
            )
            self.assertEqual(
                dialog.sidebar.item(2).data(PATH_ROLE), str(statements)
            )
            self.assertEqual(dialog.sidebar.item(3).text(), "Quick Access")
            self.assertEqual(dialog.sidebar.currentRow(), 1)
            self.assertTrue(dialog.sidebar.hasFocus())

    def test_without_bookmarks_table_keeps_focus_on_open(self) -> None:
        with mock.patch(
            "contapy.widgets.file_chooser.chooser_bookmarks",
            return_value=[],
        ):
            dialog = self.dialog(filters="All files (*)")
            dialog.show()
            QTest.qWait(30)
            self.addCleanup(dialog.close)

            self.assertEqual(dialog.sidebar.item(0).text(), "Quick Access")
            self.assertFalse(dialog.sidebar.hasFocus())
            self.assertTrue(dialog.table.hasFocus())

    def test_chooser_remembers_sort_per_key(self) -> None:
        config_home = self.folder / "config-home-sort"
        config_home.mkdir()
        with mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": str(config_home)}
        ):
            remember_chooser_sort("import.mercadopago", "created", True)
            dialog = FileChooserDialog(
                None,
                title="Choose",
                start=self.folder,
                filters="All files (*)",
                key="import.mercadopago",
            )
            self.addCleanup(dialog.deleteLater)

            self.assertEqual(dialog._sort_key, "created")
            self.assertTrue(dialog._sort_desc)
            self.assertEqual(dialog.sort_combo.currentData(), "created")
            self.assertEqual(dialog.sort_order_button.text(), "↓")

            dialog.sort_combo.setCurrentIndex(
                dialog.sort_combo.findData("size")
            )
            dialog._toggle_sort_order()
            self.assertEqual(
                chooser_sort("import.mercadopago"), ("size", False)
            )

    def test_parse_filters_keeps_all_files_last(self) -> None:
        parsed = _parse_filters(
            "CSV files (*.csv);;PDF files (*.pdf)"
        )
        self.assertEqual(parsed[0][0], "CSV files")
        self.assertEqual(parsed[1][0], "PDF files")
        self.assertEqual(parsed[-1], ("All files", ["*"]))


if __name__ == "__main__":
    unittest.main()
