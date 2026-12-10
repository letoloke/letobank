"""Tests for LetoBank's superfile-inspired file chooser."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QMessageBox

from contapy.theme import apply_theme
from contapy.widgets.file_chooser import (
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

    def test_parse_filters_keeps_all_files_last(self) -> None:
        parsed = _parse_filters(
            "CSV files (*.csv);;PDF files (*.pdf)"
        )
        self.assertEqual(parsed[0][0], "CSV files")
        self.assertEqual(parsed[1][0], "PDF files")
        self.assertEqual(parsed[-1], ("All files", ["*"]))


if __name__ == "__main__":
    unittest.main()
