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
    OneToOneOptions,
    StatementRow,
    match_statement_rows,
    one_to_one_match_ids,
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
    category_id: int | None = None,
    payment: str = "",
    tags: str = "",
    number: str = "",
) -> TransactionRow:
    return TransactionRow(
        id=row_id,
        account_id=1,
        account_name="Checking",
        date=day,
        payee=payee,
        category_id=category_id,
        category_name="Uncategorized",
        category_color="#ffffff",
        category_kind="expense",
        amount=amount,
        memo=memo,
        cleared=cleared,
        reconciled=reconciled,
        voided=voided,
        payment=payment,
        tags=tags,
        number=number,
    )


class OneToOneOptionsTests(unittest.TestCase):
    def test_defaults_preserve_the_original_behaviour(self) -> None:
        options = OneToOneOptions()
        self.assertEqual(options.window_days, 35)
        self.assertTrue(options.include_voided)
        self.assertFalse(options.require_same_sign)
        self.assertEqual(options.match_fields, ())
        rows = [
            ledger(1, -500, "2026-02-14"),
            ledger(2, 500, "2026-02-15"),
            ledger(3, -500, "2026-02-14", voided=True),
        ]
        self.assertEqual(one_to_one_match_ids(rows, 1), [2, 3])

    def test_include_voided_false_skips_voided_candidates(self) -> None:
        rows = [
            ledger(1, -500, "2026-02-14", voided=True),
            ledger(2, -500, "2026-02-14", voided=True),
            ledger(3, 500, "2026-02-15"),
        ]
        options = OneToOneOptions(include_voided=False)
        self.assertEqual(
            one_to_one_match_ids(rows, 1, options=options), [3]
        )

    def test_require_same_sign_rejects_opposite_sign(self) -> None:
        rows = [
            ledger(1, -500, "2026-02-14"),
            ledger(2, 500, "2026-02-14"),
            ledger(3, -500, "2026-02-15"),
        ]
        options = OneToOneOptions(require_same_sign=True)
        self.assertEqual(
            one_to_one_match_ids(rows, 1, options=options), [3]
        )

    def test_window_days_is_inclusive_and_configurable(self) -> None:
        rows = [
            ledger(1, -500, "2026-02-14"),
            ledger(2, -500, "2026-02-11"),
            ledger(3, -500, "2026-02-10"),
        ]
        self.assertEqual(
            one_to_one_match_ids(
                rows, 1, options=OneToOneOptions(window_days=3)
            ),
            [2],
        )

    def test_each_match_field_requires_a_normalized_non_empty_match(self) -> None:
        base = dict(amount=-500, day="2026-02-14")
        cases = [
            (
                "memo",
                ledger(1, memo="Café, Shop", **base),
                ledger(2, memo="cafe shop", **base),
                ledger(3, memo="", **base),
            ),
            (
                "payee",
                ledger(1, payee="Café Ñandú", **base),
                ledger(2, payee="cafe nandu", **base),
                ledger(3, payee="", **base),
            ),
            (
                "category",
                ledger(1, category_id=7, **base),
                ledger(2, category_id=7, **base),
                ledger(3, category_id=8, **base),
            ),
            (
                "payment",
                ledger(1, payment="Card", **base),
                ledger(2, payment="card", **base),
                ledger(3, payment="Cash", **base),
            ),
            (
                "tags",
                ledger(1, tags="work, travel", **base),
                ledger(2, tags="travel work", **base),
                ledger(3, tags="work", **base),
            ),
            (
                "number",
                ledger(1, number="INV-001", **base),
                ledger(2, number="inv 001", **base),
                ledger(3, number="INV-002", **base),
            ),
        ]
        for field, target, matching, other in cases:
            with self.subTest(field=field):
                target.id = 1
                matching.id = 2
                other.id = 3
                options = OneToOneOptions(match_fields=(field,))
                self.assertEqual(
                    one_to_one_match_ids(
                        [target, matching, other], 1, options=options
                    ),
                    [2],
                )

    def test_blank_text_fields_do_not_match_each_other(self) -> None:
        rows = [
            ledger(1, -500, "2026-02-14", payee="", memo=""),
            ledger(2, -500, "2026-02-14", payee="", memo=""),
        ]
        options = OneToOneOptions(match_fields=("memo", "payee"))
        self.assertEqual(
            one_to_one_match_ids(rows, 1, options=options), []
        )

    def test_combined_options_filter_every_criterion(self) -> None:
        target = ledger(
            1, -100, "2026-02-14", payee="Shop", memo="Coffee",
            category_id=7, payment="Card", tags="a b", number="N 1",
        )
        rows = [
            target,
            ledger(
                2, -100, "2026-02-14", payee="Shop", memo="Coffee",
                category_id=7, payment="Card", tags="b a", number="n-1",
            ),
            ledger(
                3, 100, "2026-02-14", payee="Shop", memo="Coffee",
                category_id=7, payment="Card", tags="a b", number="N 1",
            ),
            ledger(
                4, -100, "2026-02-14", payee="Shop", memo="Coffee",
                category_id=7, payment="Card", tags="a b", number="N 1",
                voided=True,
            ),
            ledger(
                5, -100, "2026-02-20", payee="Shop", memo="Coffee",
                category_id=7, payment="Card", tags="a b", number="N 1",
            ),
            ledger(
                6, -100, "2026-02-14", payee="Shop", memo="Tea",
                category_id=7, payment="Card", tags="a b", number="N 1",
            ),
        ]
        options = OneToOneOptions(
            window_days=5,
            include_voided=False,
            require_same_sign=True,
            match_fields=("memo", "payee", "category", "payment", "tags", "number"),
        )
        self.assertEqual(
            one_to_one_match_ids(rows, 1, options=options), [2]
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
