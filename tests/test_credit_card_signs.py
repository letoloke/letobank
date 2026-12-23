"""Credit-card sign handling: stored liabilities, displayed as debt."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from contapy.db import DataStore
from contapy.models import TransactionDraft
from contapy.theme import apply_theme
from contapy.widgets.accounts import AccountsPanel
from contapy.widgets.dialogs import AccountDialog, TransactionDialog
from contapy.widgets.ledger import BALANCE, EXPENSE, INCOME, LedgerWindow


class CreditCardSignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "cards.db", seed=False)
        self.addCleanup(self.store.close)
        self.bank = self.store.add_account("Bank", "Bank", 1_000.0)
        self.card = self.store.add_account("Nu", "Credit card", 0.0)

    def add(self, account_id: int, amount: float, memo: str) -> None:
        self.store.add_transaction(
            TransactionDraft(
                date="2026-11-01",
                account_id=account_id,
                payee="Test",
                category_id=None,
                amount=amount,
                memo=memo,
            )
        )

    def test_credit_card_import_inverts_statement_signs(self) -> None:
        source = Path(self.tmp.name) / "card.csv"
        source.write_text(
            "Fecha,Importe,Memo\n"
            "2026-11-01,100.00,Charge\n"
            "2026-11-02,-40.00,Payment\n",
            encoding="utf-8",
        )
        added, skipped, duplicates = self.store.import_csv(
            source, account_id=self.card, invert_credit_card=True
        )
        self.assertEqual((added, skipped, duplicates), (2, 0, 0))
        rows = {
            row.memo: row.amount for row in self.store.ledger_rows(self.card)
        }
        self.assertEqual(rows, {"Charge": -100.0, "Payment": 40.0})
        self.assertAlmostEqual(
            self.store.balances()[self.card].today, -60.0, places=2
        )

        month = self.store.report_months(
            date(2026, 11, 1), date(2026, 11, 30), "expense", self.card
        )[0]
        self.assertAlmostEqual(month.income, 40.0, places=2)
        self.assertAlmostEqual(month.expense, 100.0, places=2)

    def test_import_without_the_flag_keeps_statement_signs(self) -> None:
        source = Path(self.tmp.name) / "plain.csv"
        source.write_text(
            "Fecha,Importe,Memo\n2026-11-01,100.00,Charge\n",
            encoding="utf-8",
        )
        self.store.import_csv(source, account_id=self.card)
        self.assertEqual(
            self.store.ledger_rows(self.card)[0].amount, 100.0
        )

    def test_ledger_displays_charges_positive_and_payments_negative(self) -> None:
        self.add(self.card, -100.0, "Charge")
        self.add(self.card, 40.0, "Payment")
        ledger = LedgerWindow(self.store, self.card)
        self.addCleanup(ledger.deleteLater)
        try:
            model = ledger.model
            rows = {row.memo: index for index, row in enumerate(model.rows)}
            charge = rows["Charge"]
            payment = rows["Payment"]
            self.assertEqual(
                model.headerData(EXPENSE, Qt.Orientation.Horizontal),
                "Charge[8]",
            )
            self.assertEqual(
                model.headerData(INCOME, Qt.Orientation.Horizontal),
                "Payment[9]",
            )
            self.assertEqual(
                model.data(model.index(charge, EXPENSE)), "$ 100.00"
            )
            self.assertEqual(model.data(model.index(charge, INCOME)), "")
            self.assertEqual(model.data(model.index(payment, EXPENSE)), "")
            self.assertEqual(
                model.data(model.index(payment, INCOME)), "$ -40.00"
            )
            self.assertEqual(
                model.data(model.index(payment, BALANCE)), "$ 60.00"
            )
            self.assertEqual(
                ledger.inherit_btn.toolTip(),
                "Make another one like this, dated today, and let me edit it "
                "before saving.",
            )
            self.assertEqual(ledger.inherit_btn.toolTipDuration(), 1000)
        finally:
            ledger.close()

    def test_accounts_panel_shows_card_debt_but_subtracts_it_from_net(self) -> None:
        self.add(self.card, -60.0, "Charge")
        panel = AccountsPanel()
        self.addCleanup(panel.deleteLater)
        panel.set_data(self.store.accounts(), self.store.balances())
        card_row = next(
            row
            for row in panel.rows
            if row.kind == "account" and row.account_id == self.card
        )
        grand = next(row for row in panel.rows if row.kind == "grand")
        self.assertAlmostEqual(card_row.values[2], 60.0, places=2)
        self.assertAlmostEqual(grand.values[2], 940.0, places=2)

    def test_transaction_dialog_uses_statement_signs_for_credit_cards(self) -> None:
        draft = TransactionDraft(
            date="2026-11-01",
            account_id=self.card,
            payee="Shop",
            category_id=None,
            amount=-100.0,
            memo="Charge",
        )
        dialog = TransactionDialog(
            self.store, self.store.accounts(), self.store.categories(), draft
        )
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.amount_spin.value(), 100.0)
        self.assertEqual(dialog._type, "expense")
        self.assertEqual(dialog.type_buttons["expense"].text(), "Charge")
        dialog._save()
        saved = dialog.draft()
        assert saved is not None
        self.assertEqual(saved.amount, -100.0)

    def test_account_dialog_stores_credit_card_debt_negative(self) -> None:
        account = self.store.account(self.card)
        assert account is not None
        dialog = AccountDialog(account)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.opening_spin.value(), 0.0)
        dialog.opening_spin.setValue(250.0)
        name, kind, opening, duplicate_window, duplicate_days = dialog.values()
        self.assertEqual(name, "Nu")
        self.assertEqual(kind, "Credit card")
        self.assertEqual(opening, -250.0)
        self.assertFalse(duplicate_window)
        self.assertEqual(duplicate_days, 7)
        self.assertIn("amount you owe", dialog.note.text())

    def test_new_credit_card_expense_is_stored_negative(self) -> None:
        dialog = TransactionDialog(
            self.store, self.store.accounts(), self.store.categories()
        )
        self.addCleanup(dialog.deleteLater)
        index = dialog.account_combo.findData(self.card)
        dialog.account_combo.setCurrentIndex(index)
        dialog._set_type("expense")
        dialog.amount_spin.setValue(75.0)
        dialog._normalize_amount_sign()
        self.assertEqual(dialog.amount_spin.value(), 75.0)
        dialog._save()
        saved = dialog.draft()
        assert saved is not None
        self.assertEqual(saved.amount, -75.0)


if __name__ == "__main__":
    unittest.main()
