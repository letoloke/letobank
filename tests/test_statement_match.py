"""One-to-one document matching against a ledger account."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QApplication

from contapy.csv_io import CsvPlan
from contapy.db import DataStore
from contapy.models import TransactionDraft, TransactionRow
from contapy.statement_match import (
    StatementRow,
    match_statement_rows,
    statement_rows_from_plan,
    statement_rows_in_range,
)
from contapy.theme import apply_theme
from contapy.widgets.ledger import LedgerWindow
from contapy.widgets.statement_match import (
    StatementDocument,
    StatementMatchDialog,
    load_statement_document,
)


def statement(
    index: int,
    amount: float,
    day: str,
    payee: str = "Shop",
    memo: str = "Coffee",
) -> StatementRow:
    return StatementRow(
        index=index,
        date=day,
        amount=amount,
        payee=payee,
        memo=memo,
    )


def ledger(
    row_id: int,
    amount: float,
    day: str,
    payee: str = "Shop",
    memo: str = "Coffee",
    *,
    cleared: bool = True,
    reconciled: bool = False,
    voided: bool = False,
) -> TransactionRow:
    return TransactionRow(
        id=row_id,
        account_id=1,
        account_name="Checking",
        date=day,
        payee=payee,
        category_id=None,
        category_name="Uncategorized",
        category_color="#ffffff",
        category_kind="expense",
        amount=amount,
        memo=memo,
        cleared=cleared,
        reconciled=reconciled,
        voided=voided,
    )


class StatementMatchTests(unittest.TestCase):
    def test_amount_tolerance_includes_the_boundary(self) -> None:
        matches = match_statement_rows(
            [statement(1, 100.0, "2026-01-10")],
            [
                ledger(1, 100.004, "2026-01-10"),
                ledger(2, 100.006, "2026-01-10"),
            ],
        )
        self.assertIsNotNone(matches[0].ledger)
        self.assertEqual(matches[0].ledger.id, 1)

    def test_same_sign_is_preferred_over_an_opposite_sign(self) -> None:
        matches = match_statement_rows(
            [statement(1, 100.0, "2026-01-10")],
            [
                ledger(1, 100.0, "2026-01-12"),
                ledger(2, -100.0, "2026-01-10"),
            ],
        )
        self.assertIsNotNone(matches[0].ledger)
        self.assertEqual(matches[0].ledger.id, 1)

    def test_date_distance_breaks_an_amount_and_sign_tie(self) -> None:
        matches = match_statement_rows(
            [statement(1, -100.0, "2026-01-10")],
            [
                ledger(1, -100.0, "2026-01-20"),
                ledger(2, -100.0, "2026-01-12"),
            ],
        )
        self.assertIsNotNone(matches[0].ledger)
        self.assertEqual(matches[0].ledger.id, 2)

    def test_text_similarity_breaks_a_date_tie(self) -> None:
        matches = match_statement_rows(
            [statement(1, 100.0, "2026-01-10", "Coffee shop", "Latte")],
            [
                ledger(1, 100.0, "2026-01-10", "Other", "Nothing"),
                ledger(2, 100.0, "2026-01-10", "Coffee shop", "Latte"),
            ],
        )
        self.assertIsNotNone(matches[0].ledger)
        self.assertEqual(matches[0].ledger.id, 2)

    def test_assignment_is_one_to_one(self) -> None:
        matches = match_statement_rows(
            [
                statement(1, 100.0, "2026-01-10"),
                statement(2, 100.0, "2026-01-10"),
            ],
            [ledger(1, 100.0, "2026-01-10")],
        )
        matched = [match.ledger for match in matches]
        self.assertEqual(sum(item is not None for item in matched), 1)
        self.assertEqual(
            len({item.id for item in matched if item is not None}), 1
        )

    def test_voided_rows_are_not_candidates(self) -> None:
        matches = match_statement_rows(
            [statement(1, 100.0, "2026-01-10")],
            [ledger(1, 100.0, "2026-01-10", voided=True)],
        )
        self.assertIsNone(matches[0].ledger)
        self.assertIn("No amount match", matches[0].reason)

    def test_statement_rows_in_range_are_inclusive(self) -> None:
        rows = [
            statement(1, 100.0, "2026-01-01"),
            statement(2, 100.0, "2026-01-10"),
            statement(3, 100.0, "2026-01-11"),
        ]
        selected = statement_rows_in_range(
            rows, date(2026, 1, 1), date(2026, 1, 10)
        )
        self.assertEqual([row.index for row in selected], [1, 2])

    def test_plan_rows_can_be_inverted_for_credit_cards(self) -> None:
        plan = CsvPlan(
            path=Path("statement.csv"),
            headers=["Date", "Amount", "Payee", "Memo"],
            rows=[
                {
                    "Date": "2026-01-10",
                    "Amount": "100.00",
                    "Payee": "Shop",
                    "Memo": "Charge",
                }
            ],
            mapping={
                "date": "Date",
                "amount": "Amount",
                "payee": "Payee",
                "memo": "Memo",
            },
            delimiter=",",
            encoding="utf-8",
        )
        normal = statement_rows_from_plan(plan)
        inverted = statement_rows_from_plan(plan, invert_credit_card=True)
        self.assertEqual(normal[0].amount, 100.0)
        self.assertEqual(inverted[0].amount, -100.0)


class StatementDocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "documents.db", seed=False)
        self.addCleanup(self.store.close)

    def test_csv_document_uses_the_standard_import_plan(self) -> None:
        account_id = self.store.add_account("Checking", "Bank", 0)
        account = self.store.account(account_id)
        assert account is not None
        path = Path(self.tmp.name) / "statement.csv"
        path.write_text(
            "Date,Amount,Payee,Memo\n2026-01-10,-100,Shop,Coffee\n",
            encoding="utf-8",
        )
        with mock.patch(
            "contapy.widgets.statement_match.choose_files",
            return_value=[path],
        ):
            document = load_statement_document(None, account, "csv")
        self.assertIsNotNone(document)
        self.assertEqual(document.source, "CSV")
        self.assertEqual(len(document.rows), 1)
        self.assertEqual(document.rows[0].amount, -100.0)

    def test_credit_card_source_is_inverted_for_a_card_account(self) -> None:
        account_id = self.store.add_account("Card", "Credit card", 0)
        account = self.store.account(account_id)
        assert account is not None
        source = Path(self.tmp.name) / "nubank.pdf"
        source.write_bytes(b"%PDF")
        with mock.patch(
            "contapy.widgets.statement_match.choose_files",
            return_value=[source],
        ), mock.patch(
            "contapy.widgets.statement_match.transform_nubank"
        ) as transform:
            transform.side_effect = lambda _src, dst: Path(dst).write_text(
                "Date,Amount,Payee,Memo\n2026-01-10,100,Shop,Charge\n",
                encoding="utf-8",
            )
            document = load_statement_document(None, account, "nubank")
        self.assertIsNotNone(document)
        self.assertEqual(document.rows[0].amount, -100.0)


class StatementMatchDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "match.db", seed=False)
        self.addCleanup(self.store.close)
        self.account_id = self.store.add_account("Checking", "Bank", 0)
        self.account = self.store.account(self.account_id)
        assert self.account is not None

    def test_dialog_previews_matches_without_writing(self) -> None:
        transaction_id = self.store.add_transaction(
            TransactionDraft(
                date="2026-01-10",
                account_id=self.account_id,
                payee="Shop",
                category_id=None,
                amount=-100.0,
                memo="Coffee",
                cleared=False,
            )
        )
        document = StatementDocument(
            source="CSV",
            documents=[Path("statement.csv")],
            rows=[statement(1, -100.0, "2026-01-11")],
        )
        dialog = StatementMatchDialog(
            self.store, self.account, document
        )
        self.addCleanup(dialog.deleteLater)

        self.assertEqual(dialog.start_edit.width(), 195)
        self.assertEqual(dialog.end_edit.width(), 195)
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertEqual(
            dialog.table.item(0, 0).checkState(), Qt.CheckState.Checked
        )
        self.assertEqual(len(dialog.selected_matches()), 1)
        self.assertIn("Uncleared", dialog.table.item(0, 7).text())
        self.assertFalse(self.store.transaction(transaction_id).cleared)

    def test_date_range_can_exclude_the_match(self) -> None:
        self.store.add_transaction(
            TransactionDraft(
                date="2026-01-10",
                account_id=self.account_id,
                payee="Shop",
                category_id=None,
                amount=-100.0,
                memo="Coffee",
            )
        )
        document = StatementDocument(
            source="CSV",
            documents=[Path("statement.csv")],
            rows=[statement(1, -100.0, "2026-01-10")],
        )
        dialog = StatementMatchDialog(
            self.store, self.account, document
        )
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(len(dialog.selected_matches()), 1)

        dialog.start_edit.setDate(QDate(2026, 2, 1))
        dialog.end_edit.setDate(QDate(2026, 2, 28))
        self.assertEqual(dialog.table.rowCount(), 0)
        self.assertEqual(dialog.selected_matches(), [])


class LedgerMatchDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "ledger.db", seed=False)
        self.addCleanup(self.store.close)
        self.account_id = self.store.add_account("Checking", "Bank", 0)
        self.account = self.store.account(self.account_id)
        assert self.account is not None
        self.transaction_id = self.store.add_transaction(
            TransactionDraft(
                date="2026-01-10",
                account_id=self.account_id,
                payee="Shop",
                category_id=None,
                amount=-100.0,
                memo="Coffee",
                cleared=False,
            )
        )
        self.window = LedgerWindow(self.store, self.account_id)
        self.addCleanup(self.window.close)
        self.document = StatementDocument(
            source="CSV",
            documents=[Path("statement.csv")],
            rows=[statement(1, -100.0, "2026-01-11")],
        )

    def test_cancelled_preview_makes_no_database_write(self) -> None:
        with mock.patch(
            "contapy.widgets.ledger.load_statement_document",
            return_value=self.document,
        ), mock.patch(
            "contapy.widgets.ledger.StatementMatchDialog"
        ) as dialog_cls, mock.patch.object(
            self.store, "update_transaction_flags"
        ) as update:
            dialog_cls.return_value.exec.return_value = (
                StatementMatchDialog.DialogCode.Rejected
            )
            self.window.match_document("csv")
        update.assert_not_called()
        self.assertFalse(self.store.transaction(self.transaction_id).cleared)

    def test_confirmed_match_marks_cleared_and_logs_activity(self) -> None:
        match = match_statement_rows(
            self.document.rows,
            self.store.ledger_rows(self.account_id),
        )[0]
        with mock.patch(
            "contapy.widgets.ledger.load_statement_document",
            return_value=self.document,
        ), mock.patch(
            "contapy.widgets.ledger.StatementMatchDialog"
        ) as dialog_cls, mock.patch.object(
            self.window, "_log_activity"
        ) as log:
            instance = dialog_cls.return_value
            instance.exec.return_value = StatementMatchDialog.DialogCode.Accepted
            instance.selected_matches.return_value = [match]
            instance.mark_reconciled.return_value = False
            self.window.match_document("csv")

        row = self.store.transaction(self.transaction_id)
        self.assertTrue(row.cleared)
        self.assertFalse(row.reconciled)
        log.assert_called_once()
        self.assertIn("Matched 1 transaction(s) to CSV", log.call_args.args[0])

    def test_confirmed_match_can_also_reconcile(self) -> None:
        match = match_statement_rows(
            self.document.rows,
            self.store.ledger_rows(self.account_id),
        )[0]
        with mock.patch(
            "contapy.widgets.ledger.load_statement_document",
            return_value=self.document,
        ), mock.patch(
            "contapy.widgets.ledger.StatementMatchDialog"
        ) as dialog_cls, mock.patch.object(
            self.window, "_log_activity"
        ) as log:
            instance = dialog_cls.return_value
            instance.exec.return_value = StatementMatchDialog.DialogCode.Accepted
            instance.selected_matches.return_value = [match]
            instance.mark_reconciled.return_value = True
            self.window.match_document("csv")

        row = self.store.transaction(self.transaction_id)
        self.assertTrue(row.cleared)
        self.assertTrue(row.reconciled)
        self.assertIn("marked reconciled", log.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
