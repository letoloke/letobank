"""Combining several same-structure CSV or provider documents."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from contapy.csv_io import combine_csv_documents, read_csv_plan


class CombineCsvDocumentsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def write(self, name: str, text: str) -> Path:
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_same_headers_are_concatenated_in_order(self) -> None:
        first = self.write(
            "first.csv",
            "Fecha,Importe,Memo\n2026-01-01,10,One\n2026-01-02,20,Two\n",
        )
        second = self.write(
            "second.csv",
            "Fecha,Importe,Memo\n2026-01-03,30,Three\n",
        )
        target = self.folder / "combined.csv"

        rows, headers = combine_csv_documents([first, second], target)

        self.assertEqual(rows, 3)
        self.assertEqual(headers, ["Fecha", "Importe", "Memo"])
        plan = read_csv_plan(target)
        self.assertEqual(plan.row_count, 3)
        self.assertEqual(
            [plan.value(row, "memo") for row in plan.rows],
            ["One", "Two", "Three"],
        )

    def test_reordered_or_accented_headers_are_matched(self) -> None:
        first = self.write(
            "first.csv",
            "Fecha,Importe,Memo\n2026-01-01,10,One\n",
        )
        second = self.write(
            "second.csv",
            "memó;importe;FECHA\nTwo;20;2026-01-02\n",
        )
        target = self.folder / "combined.csv"

        rows, headers = combine_csv_documents([first, second], target)

        self.assertEqual(rows, 2)
        self.assertEqual(headers, ["Fecha", "Importe", "Memo"])
        plan = read_csv_plan(target)
        self.assertEqual(plan.value(plan.rows[1], "date"), "2026-01-02")
        self.assertEqual(plan.value(plan.rows[1], "amount"), "20")
        self.assertEqual(plan.value(plan.rows[1], "memo"), "Two")

    def test_different_columns_are_rejected_with_the_file_name(self) -> None:
        first = self.write("first.csv", "Fecha,Importe\n2026-01-01,10\n")
        second = self.write(
            "second.csv", "Fecha,Importe,Comision\n2026-01-02,20,1\n"
        )

        with self.assertRaises(ValueError) as caught:
            combine_csv_documents([first, second], self.folder / "out.csv")

        message = str(caught.exception)
        self.assertIn("second.csv", message)
        self.assertIn("unexpected comision", message)

    def test_documents_without_rows_are_rejected(self) -> None:
        empty = self.write("empty.csv", "Fecha,Importe,Memo\n")

        with self.assertRaises(ValueError) as caught:
            combine_csv_documents([empty], self.folder / "out.csv")

        self.assertIn("no transaction rows", str(caught.exception))
        self.assertFalse((self.folder / "out.csv").exists())


if __name__ == "__main__":
    unittest.main()
