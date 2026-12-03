"""Mercado Pago contract table parsing and official-schedule persistence."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from contapy.db import DataStore
from contapy.loan_contract import parse_contract_text

CONTRACT_TEXT = """
No. de Préstamo: 1234567890

Monto del            Monto total a
crédito              pagar

25.59% Fijo           23.00% Fijo          46.00%     $ 37000.00 M.N.   $ 40213.92 M.N.
(sin IVA)             (sin IVA)

Comisión por
Apertura 1.00%
Monto Libre: 0.00%
Pago Total: 0.00%

Plazo del crédito: 6 meses

Tabla de amortización
MENSUALIDAD VENCIMIENTO CAPITAL INTERÉS IVA MONTO A ABONAR
1 01/12/2026 $ 6092.07 $ 526.08 $ 84.17 $ 6702.32
2 04/01/2027 $ 5912.70 $ 680.71 $ 108.91 $ 6702.32
3 02/02/2027 $ 6155.90 $ 471.05 $ 75.37 $ 6702.32
4 01/03/2027 $ 6316.76 $ 332.38 $ 53.18 $ 6702.32
5 01/04/2027 $ 6404.77 $ 256.51 $ 41.04 $ 6702.32
6 03/05/2027 $ 6547.00 $ 133.90 $ 21.42 $ 6702.32
"""


class LoanContractParserTests(unittest.TestCase):
    def test_parses_header_and_official_table(self) -> None:
        contract = parse_contract_text(CONTRACT_TEXT)

        self.assertEqual(contract.loan_number, "1234567890")
        self.assertEqual(contract.principal, 37_000.0)
        self.assertEqual(contract.financed_principal, 37_429.20)
        self.assertEqual(contract.total_to_pay, 40_213.92)
        self.assertEqual(contract.commission_total, 429.20)
        self.assertTrue(contract.commission_financed)
        self.assertEqual(contract.term_months, 6)
        self.assertEqual(contract.payment, 6_702.32)
        self.assertEqual(contract.annual_rate, 23.0)
        self.assertEqual(contract.cat, 25.59)
        self.assertEqual(contract.late_rate, 46.0)
        self.assertEqual(contract.vat_rate, 0.16)
        self.assertEqual(len(contract.installments), 6)
        first = contract.installments[0]
        self.assertEqual(first.capital, 6_092.07)
        self.assertEqual(first.interest, 526.08)
        self.assertEqual(first.vat, 84.17)
        self.assertEqual(first.payment, 6_702.32)
        self.assertEqual(first.due_date.isoformat(), "2026-12-01")
        self.assertEqual(contract.installments[-1].due_date.isoformat(), "2027-05-03")


class LoanContractStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "contract.db", seed=False)
        self.addCleanup(self.store.close)
        self.bank = self.store.add_account("Banamex", "Bank", 100_000)
        self.contract = parse_contract_text(CONTRACT_TEXT)
        self.account_id = self.store.add_loan_from_table(
            self.contract, "Mercado Pago", self.bank
        )

    def test_contract_mode_uses_the_exact_table(self) -> None:
        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertEqual(loan.contract_mode, "official")
        self.assertEqual(loan.principal, 37_000.0)
        self.assertEqual(loan.financed_principal, 37_429.20)
        self.assertEqual(loan.first_payment_date, "2026-12-01")
        self.assertAlmostEqual(loan.balance, 37_429.20, places=2)
        installments = self.store.loan_installments(self.account_id)
        self.assertEqual(len(installments), 6)
        self.assertEqual(
            [item.due_date for item in installments],
            [
                "2026-12-01",
                "2027-01-04",
                "2027-02-02",
                "2027-03-01",
                "2027-04-01",
                "2027-05-03",
            ],
        )
        self.assertTrue(
            all(item.payment == 6_702.32 for item in installments)
        )
        self.assertEqual(installments[0].principal, 6_092.07)
        self.assertEqual(installments[-1].balance, 0.0)

    def test_payment_does_not_recalculate_the_official_table(self) -> None:
        first = self.store.loan_installments(self.account_id)[0]
        self.store.post_loan_payment(
            self.account_id,
            first.id,
            first.payment,
            first.interest,
            first.vat,
            0.0,
        )
        loan = self.store.loan(self.account_id)
        assert loan is not None
        self.assertEqual(loan.remaining_count, 5)
        self.assertEqual(loan.next_due, "2027-01-04")
        remaining = [
            item
            for item in self.store.loan_installments(self.account_id)
            if not item.paid
        ]
        self.assertEqual(len(remaining), 5)
        self.assertEqual(remaining[0].interest, 680.71)
        self.assertEqual(remaining[0].principal, 5_912.70)
        self.assertAlmostEqual(loan.balance, 31_337.13, places=2)

    def test_apply_contract_table_corrects_an_estimated_loan(self) -> None:
        from datetime import date

        estimate_id = self.store.add_loan(
            "Personal loan",
            37_000,
            40_213.92,
            6,
            "2026-11-28",
            self.bank,
            annual_rate=23.0,
            cat=25.59,
            late_rate=46.0,
            grace_days=0,
            opening_commission_pct=0.0,
            commission_includes_vat=True,
            commission_timing="deducted",
            vat_rate=0.16,
        )
        first = self.store.loan_installments(estimate_id)[0]
        self.store.post_loan_payment(
            estimate_id,
            first.id,
            first.payment,
            first.interest,
            first.vat,
            0.0,
            payment_date=date(2026, 11, 28),
        )
        self.store.apply_contract_table(estimate_id, self.contract)

        loan = self.store.loan(estimate_id)
        assert loan is not None
        self.assertEqual(loan.contract_mode, "official")
        self.assertEqual(loan.first_payment_date, "2026-12-01")
        self.assertAlmostEqual(loan.financed_principal, 37_429.20, places=2)
        self.assertAlmostEqual(loan.balance, 31_337.13, places=2)
        self.assertEqual(loan.remaining_count, 5)
        installments = self.store.loan_installments(estimate_id)
        self.assertTrue(
            all(item.payment == 6_702.32 for item in installments)
        )
        self.assertEqual(installments[-1].balance, 0.0)
        self.assertEqual(installments[0].due_date, "2026-12-01")
        self.assertEqual(installments[0].paid_interest, 526.08)
        self.assertEqual(installments[0].paid_vat, 84.17)
        self.assertEqual(installments[0].paid_principal, 6_092.07)
        payment = self.store.loan_payments(estimate_id)[0]
        self.assertEqual(payment.interest, 526.08)
        self.assertEqual(payment.vat, 84.17)
        self.assertEqual(payment.principal, 6_092.07)
        expense = next(
            row
            for row in self.store.ledger_rows(estimate_id)
            if row.tags == "loan" and row.amount < 0
        )
        self.assertAlmostEqual(expense.amount, -610.25, places=2)
        self.assertEqual(
            {split.memo: split.amount for split in expense.splits},
            {"Interest": -526.08, "VAT": -84.17},
        )


if __name__ == "__main__":
    unittest.main()
