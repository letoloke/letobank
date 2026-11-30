"""The import dialog receives all selected documents as one plan."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QDialog

from contapy.csv_io import read_csv_plan
from contapy.db import DataStore
from contapy.main_window import MainWindow
from contapy.theme import apply_theme


class MultiDocumentImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.store = DataStore(self.folder / "multi.db", seed=False)
        self.window = MainWindow(self.store)
        self.addCleanup(self._close_window)

    def _close_window(self) -> None:
        self.window.close()
        self.store.close()

    def write(self, name: str, memo: str, amount: str = "10") -> Path:
        path = self.folder / name
        path.write_text(
            "Fecha,Importe,Memo\n2026-01-01,"
            f"{amount},{memo}\n",
            encoding="utf-8",
        )
        return path

    def test_multiple_csv_files_are_combined_for_the_preview(self) -> None:
        first = self.write("first.csv", "One")
        second = self.write("second.csv", "Two")
        captured: dict[str, object] = {}

        class FakeDialog:
            def __init__(
                self,
                store,
                accounts,
                path,
                default_account_id=None,
                parent=None,
                **kwargs,
            ) -> None:
                captured["plan"] = read_csv_plan(path)
                captured["display_name"] = kwargs.get("display_name")
                captured["source_paths"] = kwargs.get("source_paths")

            def exec(self):
                return QDialog.DialogCode.Rejected

        with mock.patch(
            "contapy.main_window.CsvImportDialog", FakeDialog
        ):
            self.window._import_csv_documents([first, second])

        plan = captured["plan"]
        self.assertEqual(plan.row_count, 2)
        self.assertEqual(captured["source_paths"], [first, second])
        self.assertEqual(captured["display_name"], "first.csv + second.csv")

    def test_incompatible_documents_are_rejected_before_the_dialog(self) -> None:
        first = self.write("first.csv", "One")
        other = self.folder / "other.csv"
        other.write_text(
            "Fecha,Importe,Extra\n2026-01-02,20,\n", encoding="utf-8"
        )

        with mock.patch(
            "contapy.main_window.QMessageBox.warning"
        ) as warning, mock.patch(
            "contapy.main_window.CsvImportDialog"
        ) as dialog:
            self.window._import_csv_documents([first, other])

        warning.assert_called_once()
        self.assertIn("other.csv", str(warning.call_args.args[2]))
        dialog.assert_not_called()


if __name__ == "__main__":
    unittest.main()
