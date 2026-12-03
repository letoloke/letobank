"""Pruebas headless de las pantallas de créditos."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QDialog

from contapy.db import DataStore
from contapy.main_window import MainWindow
from contapy.theme import apply_theme
from contapy.widgets.prestamos import (
    LoanAlertsDialog,
    LoanContractDialog,
    LoanDetailDialog,
    LoanPaymentDialog,
    LoansDialog,
)


class LoanDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "ui.db", seed=False)
        self.addCleanup(self.store.close)
        self.bank = self.store.add_account("Banamex", "Bank", 100_000)

    def make_loan(self) -> int:
        return self.store.add_loan(
            "Crédito personal",
            37_000,
            40_213.92,
            6,
            "2027-01-15",
            self.bank,
            annual_rate=23.0,
            cat=25.59,
            late_rate=46.0,
            opening_commission_pct=1.0,
            vat_rate=0.16,
        )

    def test_contract_dialog_creates_account_and_schedule(self) -> None:
        dialog = LoanContractDialog(self.store)
        self.addCleanup(dialog.deleteLater)
        dialog.institution_edit.setText("Crédito nuevo")
        dialog.principal_spin.setValue(37_000)
        dialog.total_spin.setValue(40_213.92)
        dialog.term_spin.setValue(6)
        dialog.rate_spin.setValue(23)
        dialog.late_rate_spin.setValue(46)
        dialog.commission_spin.setValue(1)
        dialog._suggest_payment()
        dialog.accept()

        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        account_id = dialog.saved_account_id
        assert account_id is not None
        loan = self.store.loan(account_id)
        assert loan is not None
        self.assertEqual(loan.principal, 37_000)
        self.assertEqual(loan.payment, 6_702.32)
        self.assertEqual(len(self.store.loan_installments(account_id)), 6)

    def test_manager_lists_configured_and_unconfigured_loans(self) -> None:
        configured = self.make_loan()
        pending = self.store.add_account("Crédito sin contrato", "Loan", -1_000)
        dialog = LoansDialog(self.store)
        self.addCleanup(dialog.deleteLater)

        self.assertEqual(dialog.table.rowCount(), 2)
        names = [
            dialog.table.item(row, 0).text()
            for row in range(dialog.table.rowCount())
        ]
        self.assertIn("Crédito personal", names)
        self.assertIn("Crédito sin contrato", names)

        dialog._select(configured)
        self.assertEqual(dialog.edit_button.text(), "Editar…")
        self.assertTrue(dialog.pay_button.isEnabled())
        dialog._select(pending)
        self.assertEqual(dialog.edit_button.text(), "Configurar…")
        self.assertFalse(dialog.pay_button.isEnabled())

    def test_detail_and_payment_dialog_post_a_payment(self) -> None:
        account_id = self.make_loan()
        detail = LoanDetailDialog(self.store, account_id)
        self.addCleanup(detail.deleteLater)
        self.assertEqual(detail.schedule.rowCount(), 6)

        first = self.store.loan_installments(account_id)[0]
        payment = LoanPaymentDialog(self.store, account_id, first.id)
        self.addCleanup(payment.deleteLater)
        payment.accept()
        self.assertEqual(payment.result(), QDialog.DialogCode.Accepted)
        assert payment.payment is not None
        self.assertEqual(payment.payment.principal, 5_879.68)

        detail._reload()
        self.assertEqual(detail.schedule.rowCount(), 6)
        self.assertEqual(detail.schedule.item(0, 7).text()[:6], "Pagada")
        self.assertEqual(detail.payments_table.rowCount(), 1)

    def test_alert_settings_are_persisted(self) -> None:
        dialog = LoanAlertsDialog()
        self.addCleanup(dialog.deleteLater)
        dialog.days_edit.setText("10, 2, 0")
        with mock.patch(
            "contapy.widgets.prestamos.remember_loan_alert_days"
        ) as remember_days, mock.patch(
            "contapy.widgets.prestamos.remember_loan_overdue_alerts"
        ) as remember_overdue:
            dialog.accept()
        remember_days.assert_called_once_with([10, 2, 0])
        remember_overdue.assert_called_once_with(True)

    def test_main_window_exposes_the_credit_manager(self) -> None:
        window = MainWindow(self.store)
        self.addCleanup(window.close)
        self.assertEqual(window.act_loans.text(), "Créditos…")


if __name__ == "__main__":
    unittest.main()
