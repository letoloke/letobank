"""Loan calculations and persistence."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from contapy.db import KIND_LABELS, DataStore
from contapy.models import TransactionDraft
from contapy.prestamos import (
    build_schedule,
    late_fee,
    monthly_payment,
    opening_commission,
)


class LoanMathTests(unittest.TestCase):
    def test_contract_monthly_payment_and_commission(self) -> None:
        self.assertEqual(monthly_payment(40_213.92, 6), 6_702.32)
        commission = opening_commission(
            37_000, 40_213.92, 1.0, True, 0.16
        )
        self.assertEqual(commission.fee, 370.00)
        self.assertEqual(commission.vat, 59.20)
        self.assertEqual(commission.total, 429.20)

    def test_schedule_uses_contract_payment_and_vat(self) -> None:
        rows = build_schedule(
            37_000,
            23.0,
            False,
            0.16,
            40_213.92,
            6,
            6_702.32,
            date(2027, 1, 15),
        )
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0].interest, 709.17)
        self.assertEqual(rows[0].vat, 113.47)
        self.assertEqual(rows[0].principal, 5_879.68)
        self.assertEqual(rows[-1].balance, 0.0)
        self.assertAlmostEqual(
            sum(row.principal for row in rows), 37_000, places=2
        )
        self.assertGreater(sum(row.interest for row in rows), 0)

    def test_rate_that_includes_vat_does_not_add_vat(self) -> None:
        rows = build_schedule(
            12_000, 12.0, True, 0.16, 12_000, 12, 1_000, date(2027, 1, 10)
        )
        self.assertTrue(all(row.vat == 0 for row in rows))

    def test_late_fee_respects_grace_days(self) -> None:
        interest, vat, total = late_fee(6_702.32, 46.0, 10, 0, 0.16)
        self.assertEqual(interest, 85.64)
        self.assertEqual(vat, 13.70)
        self.assertEqual(total, 99.34)

        inside = late_fee(6_702.32, 46.0, 5, 5, 0.16)
        self.assertEqual(inside, (0.0, 0.0, 0.0))


class LoanStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "creditos.db", seed=False)
        self.addCleanup(self.store.close)
        self.bank = self.store.add_account("Banamex", "Bank", 100_000)
        self.account_id = self.store.add_loan(
            "Personal loan",
            37_000,
            40_213.92,
            6,
            "2027-01-15",
            self.bank,
            annual_rate=23.0,
            cat=25.59,
            late_rate=46.0,
            grace_days=0,
            opening_commission_pct=1.0,
            commission_includes_vat=True,
            commission_timing="deducted",
            vat_rate=0.16,
        )

    def test_contract_creates_account_installments_and_categories(self) -> None:
        self.assertIn("Loan", KIND_LABELS)
        account = self.store.account(self.account_id)
        assert account is not None
        self.assertEqual(account.kind, "Loan")
        self.assertAlmostEqual(account.opening, -37_000, places=2)
        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertEqual(loan.remaining_count, 6)
        self.assertEqual(loan.payment, 6_702.32)
        self.assertEqual(loan.next_due, "2027-01-15")
        installments = self.store.loan_installments(self.account_id)
        self.assertEqual(len(installments), 6)
        self.assertEqual(installments[0].interest, 709.17)
        self.assertEqual(installments[0].vat, 113.47)
        self.assertEqual(installments[-1].balance, 0.0)

    def test_payment_creates_transfer_and_split_interest(self) -> None:
        first = self.store.loan_installments(self.account_id)[0]
        payment = self.store.post_loan_payment(
            self.account_id,
            first.id,
            first.payment,
            first.interest,
            first.vat,
            0.0,
        )

        self.assertEqual(payment.principal, 5_879.68)
        self.assertEqual(payment.amount, 6_702.32)
        self.assertEqual(payment.interest, 709.17)
        self.assertEqual(payment.vat, 113.47)
        balances = self.store.balances()
        self.assertAlmostEqual(
            balances[self.bank].today, 93_297.68, places=2
        )
        self.assertAlmostEqual(
            balances[self.account_id].today, -31_120.32, places=2
        )
        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertEqual(loan.paid_count, 1)
        self.assertEqual(loan.remaining_count, 5)
        self.assertEqual(loan.next_due, "2027-02-15")
        updated = self.store.loan_installment(self.account_id, first.id)
        assert updated is not None
        self.assertTrue(updated.paid)
        self.assertEqual(updated.paid_amount, 6_702.32)
        self.assertEqual(len(self.store.loan_payments(self.account_id)), 1)

        rows = self.store.conn.execute(
            "SELECT amount FROM transaction_lines WHERE account_id=? "
            "AND category_id IS NOT NULL ORDER BY amount",
            (self.account_id,),
        ).fetchall()
        amounts = sorted(round(float(row["amount"]), 2) for row in rows)
        self.assertEqual(amounts, [-709.17, -113.47])

    def test_on_time_transfer_matches_the_installment(self) -> None:
        first = self.store.loan_installments(self.account_id)[0]
        group = self.store.add_transfer(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.bank,
                payee="Loan payment",
                category_id=None,
                amount=first.payment,
                memo="Monthly payment",
            ),
            self.account_id,
        )

        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertEqual(loan.paid_count, 1)
        self.assertEqual(loan.remaining_count, 5)
        self.assertAlmostEqual(loan.balance, 31_120.32, places=2)
        payments = self.store.loan_payments(self.account_id)
        self.assertEqual(len(payments), 1)
        self.assertEqual(payments[0].transfer_id, group)
        self.assertEqual(payments[0].amount, 6_702.32)
        self.assertEqual(payments[0].interest, 709.17)
        self.assertEqual(payments[0].vat, 113.47)
        self.assertEqual(payments[0].principal, 5_879.68)

        legs = self.store.transfer_legs(group)
        loan_leg = next(
            leg for leg in legs if leg.account_id == self.account_id
        )
        self.assertTrue(loan_leg.cleared)
        self.assertTrue(loan_leg.reconciled)
        updated = self.store.loan_installment(self.account_id, first.id)
        assert updated is not None
        self.assertTrue(updated.paid)

    def test_transfer_higher_than_payment_applies_extra_to_principal(self) -> None:
        first = self.store.loan_installments(self.account_id)[0]
        self.store.add_transfer(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.bank,
                payee="Loan payment",
                category_id=None,
                amount=first.payment + 500,
            ),
            self.account_id,
        )
        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertEqual(loan.paid_count, 1)
        payments = self.store.loan_payments(self.account_id)
        self.assertEqual(len(payments), 1)
        self.assertEqual(payments[0].principal, 6_379.68)
        self.assertAlmostEqual(loan.balance, 30_620.32, places=2)

    def test_transfer_on_the_due_date_matches(self) -> None:
        today = date.today().isoformat()
        account_id = self.store.add_loan(
            "Due today loan",
            1_000,
            1_000,
            1,
            today,
            self.bank,
            annual_rate=0,
            payment=1_000,
        )
        self.store.add_transfer(
            TransactionDraft(
                date=today,
                account_id=self.bank,
                payee="Loan payment",
                category_id=None,
                amount=1_000,
            ),
            account_id,
        )
        loan = self.store.loan(account_id)
        assert loan is not None
        self.assertEqual(loan.paid_count, 1)

    def test_transfer_after_due_does_not_match(self) -> None:
        due = (date.today() - timedelta(days=10)).isoformat()
        account_id = self.store.add_loan(
            "Past due loan",
            1_000,
            1_000,
            1,
            due,
            self.bank,
            annual_rate=0,
            payment=1_000,
        )
        self.store.add_transfer(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.bank,
                payee="Late payment",
                category_id=None,
                amount=1_000,
            ),
            account_id,
        )
        loan = self.store.loan(account_id)
        assert loan is not None
        self.assertEqual(loan.paid_count, 0)
        self.assertEqual(self.store.loan_payments(account_id), [])

    def test_transfer_below_the_payment_does_not_match(self) -> None:
        first = self.store.loan_installments(self.account_id)[0]
        self.store.add_transfer(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.bank,
                payee="Partial payment",
                category_id=None,
                amount=first.payment - 1,
            ),
            self.account_id,
        )
        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertEqual(loan.paid_count, 0)
        self.assertEqual(self.store.loan_payments(self.account_id), [])

    def test_loan_account_transactions_are_automatically_reconciled(self) -> None:
        transaction_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.account_id,
                payee="Loan adjustment",
                category_id=None,
                amount=-100,
                cleared=False,
                reconciled=False,
            )
        )
        row = self.store.conn.execute(
            "SELECT cleared, reconciled FROM transactions WHERE id=?",
            (transaction_id,),
        ).fetchone()
        assert row is not None
        self.assertEqual(row["cleared"], 1)
        self.assertEqual(row["reconciled"], 1)

    def test_manual_payment_correction_recalculates_remaining(self) -> None:
        first = self.store.loan_installments(self.account_id)[0]
        payment = self.store.post_loan_payment(
            self.account_id,
            first.id,
            6_000,
            700,
            112,
            0,
        )
        self.assertEqual(payment.principal, 5_188.00)
        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertEqual(loan.remaining_count, 5)
        self.assertAlmostEqual(loan.balance, 31_812.00, places=2)
        pending = [
            item
            for item in self.store.loan_installments(self.account_id)
            if not item.paid
        ]
        self.assertEqual(len(pending), 5)

    def test_early_payment_applies_commission_and_rebuilds(self) -> None:
        self.store.update_loan(
            self.account_id,
            "Personal loan",
            37_000,
            40_213.92,
            6,
            "2027-01-15",
            self.bank,
            annual_rate=23.0,
            cat=25.59,
            late_rate=46.0,
            opening_commission_pct=1.0,
            commission_includes_vat=True,
            commission_timing="deducted",
            prepay_partial_pct=1.0,
            prepay_total_pct=2.0,
            vat_rate=0.16,
            payment=6_702.32,
        )
        payment = self.store.post_loan_early_payment(
            self.account_id, 10_000
        )
        self.assertEqual(payment.principal, 10_000)
        self.assertEqual(payment.commission, 116.00)
        self.assertAlmostEqual(payment.amount, 10_116.00, places=2)
        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertAlmostEqual(loan.balance, 27_000.00, places=2)
        self.assertLessEqual(loan.remaining_count, 6)
        self.assertGreater(loan.remaining_count, 0)

    def test_opening_commission_can_be_posted_once(self) -> None:
        total = self.store.post_loan_commission(self.account_id)
        self.assertEqual(total, 429.20)
        self.assertAlmostEqual(
            self.store.balances()[self.bank].today, 99_570.80, places=2
        )
        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertTrue(loan.commission_posted)
        with self.assertRaises(ValueError):
            self.store.post_loan_commission(self.account_id)

        rows = self.store.conn.execute(
            "SELECT amount FROM transaction_lines WHERE account_id=? "
            "AND category_id IS NOT NULL ORDER BY amount",
            (self.bank,),
        ).fetchall()
        amounts = sorted(round(float(row["amount"]), 2) for row in rows)
        self.assertEqual(amounts, [-370.0, -59.2])

    def test_financed_commission_cannot_be_posted_as_expense(self) -> None:
        self.store.update_loan(
            self.account_id,
            "Personal loan",
            37_000,
            40_213.92,
            6,
            "2027-01-15",
            self.bank,
            annual_rate=23.0,
            cat=25.59,
            late_rate=46.0,
            opening_commission_pct=1.0,
            commission_includes_vat=True,
            commission_timing="financed",
            vat_rate=0.16,
            payment=6_702.32,
        )
        with self.assertRaises(ValueError):
            self.store.post_loan_commission(self.account_id)

    def test_alerts_include_due_and_overdue_late_fee(self) -> None:
        today = date.today()
        due_id = self.store.add_loan(
            "Due today loan",
            1_000,
            1_000,
            1,
            today.isoformat(),
            self.bank,
            annual_rate=0,
            late_rate=46,
            vat_rate=0.16,
            payment=1_000,
        )
        overdue_id = self.store.add_loan(
            "Overdue loan",
            1_000,
            1_000,
            1,
            (today - timedelta(days=10)).isoformat(),
            self.bank,
            annual_rate=0,
            late_rate=46,
            vat_rate=0.16,
            payment=1_000,
        )
        alerts = self.store.loan_alerts([7, 3, 0])
        kinds = {(alert.account_id, alert.kind) for alert in alerts}
        self.assertIn((due_id, "due"), kinds)
        self.assertIn((overdue_id, "overdue"), kinds)
        overdue = next(
            alert for alert in alerts if alert.account_id == overdue_id
        )
        self.assertGreater(overdue.late_fee, 0)

    def test_existing_loan_account_can_be_set_up(self) -> None:
        account_id = self.store.add_account("Existing loan", "Loan", -5_000)
        loan_id = self.store.add_loan(
            "Existing loan",
            5_000,
            5_000,
            5,
            "2027-02-01",
            self.bank,
            annual_rate=0,
            payment=1_000,
            account_id=account_id,
        )
        self.assertEqual(loan_id, account_id)
        loan = self.store.loan(account_id)
        assert loan is not None
        self.assertEqual(loan.principal, 5_000)
        self.assertAlmostEqual(
            self.store.account(account_id).opening, -5_000, places=2
        )

    def test_delete_account_removes_contract_and_installments(self) -> None:
        self.store.delete_account(self.account_id)
        self.assertIsNone(self.store.loan(self.account_id))
        self.assertFalse(
            self.store.conn.execute(
                "SELECT 1 FROM personal_loan_installments WHERE account_id=?",
                (self.account_id,),
            ).fetchone()
        )
        self.assertFalse(
            self.store.conn.execute(
                "SELECT 1 FROM personal_loan_payments WHERE account_id=?",
                (self.account_id,),
            ).fetchone()
        )

    def test_deleting_payment_account_removes_loan_setup(self) -> None:
        self.store.delete_account(self.bank)
        self.assertIsNone(self.store.loan(self.account_id))
        self.assertIsNotNone(self.store.account(self.account_id))
        self.assertFalse(
            self.store.conn.execute(
                "SELECT 1 FROM personal_loan_installments WHERE account_id=?",
                (self.account_id,),
            ).fetchone()
        )


if __name__ == "__main__":
    unittest.main()
