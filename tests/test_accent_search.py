"""Diacritic-insensitive search in the shared helper and report filters."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

from contapy.db import DataStore
from contapy.models import TransactionDraft
from contapy.search_text import fold_search


class FoldSearchTests(unittest.TestCase):
    def test_folds_accents_tildes_and_case(self) -> None:
        cases = {
            "Café": "cafe",
            "CAFÉ": "cafe",
            "México": "mexico",
            "Ñandú": "nandu",
            "Crème brûlée": "creme brulee",
            "Łódź": "lodz",
            "Straße": "strasse",
            "Œuvre": "oeuvre",
            "İstanbul": "istanbul",
        }
        for original, expected in cases.items():
            self.assertEqual(fold_search(original), expected, original)

    def test_keeps_punctuation_and_spacing(self) -> None:
        self.assertEqual(fold_search("Coffee Shop 24"), "coffee shop 24")
        self.assertEqual(fold_search("Café, S.A."), "cafe, s.a.")

    def test_empty_input_stays_empty(self) -> None:
        self.assertEqual(fold_search(""), "")
        self.assertEqual(fold_search(None), "")  # type: ignore[arg-type]


class ReportAccentSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "accent.db", seed=False)
        self.addCleanup(self.store.close)
        account = self.store.add_account("Banco", "Bank", 0)
        category = self.store.add_category("Café", "expense")
        self.store.add_transaction(
            TransactionDraft(
                date="2026-11-30",
                account_id=account,
                payee="Café Ñandú",
                category_id=category,
                amount=-15,
                memo="Crème brûlée",
                tags="viaje",
            )
        )
        self.start = date(2026, 11, 1)
        self.end = date(2026, 11, 30)

    def test_report_rows_and_months_match_without_accents(self) -> None:
        for query in ("cafe", "CAFÉ", "nandu", "creme", "viaje"):
            rows = self.store.report_rows(
                self.start, self.end, kind="expense", search=query
            )
            self.assertEqual(
                [row.label for row in rows], ["Café"], query
            )
            months = self.store.report_months(
                self.start, self.end, kind="expense", search=query
            )
            self.assertEqual(len(months), 1, query)

    def test_report_search_still_rejects_other_text(self) -> None:
        rows = self.store.report_rows(
            self.start, self.end, kind="expense", search="restaurante"
        )
        self.assertEqual(rows, [])
        self.assertEqual(
            self.store.report_months(
                self.start, self.end, kind="expense", search="restaurante"
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
