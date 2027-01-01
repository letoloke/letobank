"""Tests for linked refund/reimbursement transactions."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from contapy.db import DataStore
from contapy.models import TransactionDraft
from contapy.theme import apply_theme
from contapy.widgets.ledger import LedgerWindow


class RefundLinkStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "refunds.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Card", "Credit card", 0)
        self.shopping = self.store.add_category("Shopping", "expense")

    def add(
        self,
        amount: float,
        *,
        when: str = "2026-12-01",
        payee: str = "Amazon",
        memo: str = "Order 123",
        category_id: int | None = None,
    ) -> int:
        return self.store.add_transaction(
            TransactionDraft(
                date=when,
                account_id=self.account,
                payee=payee,
                category_id=category_id,
                amount=amount,
                memo=memo,
            ),
            apply_rules=False,
        )

    def pair(self) -> tuple[int, int]:
        purchase = self.add(-100.0, category_id=self.shopping)
        refund = self.add(40.0, when="2026-12-05", memo="Refund Order 123")
        return purchase, refund

    def test_link_multiple_partial_refunds_and_unlink(self) -> None:
        purchase, first_refund = self.pair()
        second_refund = self.add(
            60.0, when="2026-12-06", memo="Refund Order 123"
        )
        self.store.link_refund(purchase, [first_refund])
        purchase_row = self.store.transaction(purchase)
        assert purchase_row is not None
        self.assertEqual(purchase_row.refund_count, 1)
        self.assertAlmostEqual(purchase_row.refunded_total, 40.0)
        refund_row = self.store.transaction(first_refund)
        assert refund_row is not None
        self.assertEqual(refund_row.refund_of_id, purchase)
        self.assertIn("Amazon", refund_row.refund_parent_label)

        self.store.link_refund(purchase, [second_refund])
        purchase_row = self.store.transaction(purchase)
        assert purchase_row is not None
        self.assertEqual(purchase_row.refund_count, 2)
        self.assertAlmostEqual(purchase_row.refunded_total, 100.0)

        too_much = self.add(1.0, memo="Refund Order 123")
        with self.assertRaises(ValueError):
            self.store.link_refund(purchase, [too_much])
        with self.assertRaises(ValueError):
            self.store.link_refund(first_refund, [purchase])

        removed = self.store.unlink_refunds([purchase])
        self.assertEqual(removed, 2)
        for refund in (first_refund, second_refund):
            row = self.store.transaction(refund)
            assert row is not None
            self.assertIsNone(row.refund_of_id)
        purchase_row = self.store.transaction(purchase)
        assert purchase_row is not None
        self.assertEqual(purchase_row.refund_count, 0)

    def test_refund_candidates_rank_matching_purchase_first(self) -> None:
        matching = self.add(-100.0, category_id=self.shopping)
        other = self.add(
            -100.0,
            payee="Other shop",
            memo="Unrelated purchase",
        )
        refund = self.add(40.0, when="2026-12-05", memo="Refund Order 123")
        candidates = self.store.refund_candidates(refund)
        self.assertGreaterEqual(len(candidates), 2)
        self.assertEqual(candidates[0].id, matching)
        self.assertIn(other, [row.id for row in candidates])

    def test_linked_refunds_net_against_expense_category(self) -> None:
        purchase, refund = self.pair()
        self.store.link_refund(purchase, [refund])
        start, end = date(2026, 12, 1), date(2026, 12, 31)
        self.store.set_budget(self.shopping, 100.0)

        expenses = self.store.report_rows(start, end, kind="expense")
        self.assertEqual(len(expenses), 1)
        self.assertEqual(expenses[0].label, "Shopping")
        self.assertAlmostEqual(expenses[0].expense, -60.0)
        self.assertAlmostEqual(expenses[0].income, 0.0)
        self.assertEqual(self.store.report_rows(start, end, kind="income"), [])

        months = self.store.report_months(start, end, kind="expense")
        self.assertEqual(len(months), 1)
        self.assertAlmostEqual(months[0].expense, 60.0)
        self.assertEqual(
            self.store.report_sankey(start, end, kind="expense"),
            [("Card", "Shopping", 60.0)],
        )
        slices, total = self.store.category_slices(
            start, end, kind="expense"
        )
        self.assertAlmostEqual(total, 60.0)
        self.assertEqual(slices[0].name, "Shopping")
        budget = self.store.budget_report(date(2026, 12, 1))[0]
        self.assertAlmostEqual(budget.spent, 60.0)

    def test_void_and_delete_unlink_refunds(self) -> None:
        purchase, refund = self.pair()
        self.store.link_refund(purchase, [refund])
        self.store.update_transaction_flags([purchase], voided=True)
        refund_row = self.store.transaction(refund)
        assert refund_row is not None
        self.assertIsNone(refund_row.refund_of_id)

        purchase2, refund2 = self.pair()
        self.store.link_refund(purchase2, [refund2])
        self.store.delete_transaction(purchase2)
        refund_row = self.store.transaction(refund2)
        assert refund_row is not None
        self.assertIsNone(refund_row.refund_of_id)

    def test_ledger_link_open_unlink_and_undo(self) -> None:
        purchase, refund = self.pair()
        window = LedgerWindow(self.store, self.account)
        self.addCleanup(window.close)
        window.show()
        window.table.setFocus()
        QTest.qWait(30)

        window._select_ids([purchase, refund])
        self.app.processEvents()
        self.assertTrue(window.act_link_refund.isEnabled())
        window.act_link_refund.trigger()
        self.app.processEvents()
        linked_purchase = self.store.transaction(purchase)
        assert linked_purchase is not None
        self.assertEqual(linked_purchase.refund_count, 1)

        window._select_ids([refund])
        self.app.processEvents()
        self.assertTrue(window.act_open_refund.isEnabled())
        window.act_open_refund.trigger()
        self.app.processEvents()
        self.assertEqual(window._selected_ids(), [purchase])

        window._select_ids([refund])
        self.app.processEvents()
        self.assertTrue(window.act_unlink_refund.isEnabled())
        window.act_unlink_refund.trigger()
        self.app.processEvents()
        unlinked = self.store.transaction(refund)
        assert unlinked is not None
        self.assertIsNone(unlinked.refund_of_id)

        window.undo()
        self.app.processEvents()
        restored = self.store.transaction(refund)
        assert restored is not None
        self.assertEqual(restored.refund_of_id, purchase)

    def test_ledger_delete_purchase_is_undoable_with_link(self) -> None:
        purchase, refund = self.pair()
        self.store.link_refund(purchase, [refund])
        window = LedgerWindow(self.store, self.account)
        self.addCleanup(window.close)
        window.show()
        window.table.setFocus()
        QTest.qWait(30)
        window._select_ids([purchase])
        self.app.processEvents()
        with mock.patch.object(
            QMessageBox,
            "question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            window.delete_transaction()
        self.app.processEvents()
        self.assertIsNone(self.store.transaction(purchase))
        refund_row = self.store.transaction(refund)
        assert refund_row is not None
        self.assertIsNone(refund_row.refund_of_id)

        window.undo()
        self.app.processEvents()
        restored_purchase = self.store.transaction(purchase)
        restored_refund = self.store.transaction(refund)
        assert restored_purchase is not None
        assert restored_refund is not None
        self.assertEqual(restored_refund.refund_of_id, purchase)


if __name__ == "__main__":
    unittest.main()
