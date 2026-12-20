"""Tests for transaction-dialog transfer direction and account handling."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtGui import QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from contapy.db import DataStore
from contapy.models import TransactionDraft
from contapy.widgets.dialogs import TransactionDialog


class TransactionDialogTransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "dialog.db", seed=False)
        self.addCleanup(self.store.close)
        self.checking = self.store.add_account("Checking", "Bank", 0)
        self.savings = self.store.add_account("Savings", "Bank", 0)
        self.dialog = TransactionDialog(
            self.store, self.store.accounts(), self.store.categories()
        )
        self.addCleanup(self.dialog.deleteLater)

    def select_account(self, account_id: int) -> None:
        index = self.dialog.account_combo.findData(account_id)
        self.dialog.account_combo.setCurrentIndex(index)

    def test_status_buttons_keep_void_exclusive_with_reconciled(self) -> None:
        self.dialog.status_buttons["reconciled"].click()
        self.assertTrue(self.dialog._reconciled)
        self.assertTrue(self.dialog._cleared)
        self.assertFalse(self.dialog._voided)

        self.dialog.status_buttons["voided"].click()
        self.assertTrue(self.dialog._voided)
        self.assertFalse(self.dialog._reconciled)
        self.assertFalse(self.dialog._cleared)
        self.assertFalse(
            self.dialog.status_buttons["reconciled"].isChecked()
        )
        self.assertFalse(
            self.dialog.status_buttons["cleared"].isChecked()
        )

        self.dialog.status_buttons["reconciled"].click()
        self.assertTrue(self.dialog._reconciled)
        self.assertTrue(self.dialog._cleared)
        self.assertFalse(self.dialog._voided)
        self.assertFalse(
            self.dialog.status_buttons["voided"].isChecked()
        )

        self.select_account(self.checking)
        self.dialog.amount_spin.setValue(10.0)
        self.dialog._save()
        draft = self.dialog.draft()
        assert draft is not None
        self.assertTrue(draft.reconciled)
        self.assertTrue(draft.cleared)
        self.assertFalse(draft.voided)

    def test_loading_voided_draft_clears_settled_flags(self) -> None:
        draft = TransactionDraft(
            date="2026-12-16",
            account_id=self.checking,
            payee="Voided",
            category_id=None,
            amount=-10,
            cleared=True,
            reconciled=True,
            voided=True,
        )
        dialog = TransactionDialog(
            self.store,
            self.store.accounts(),
            self.store.categories(),
            draft,
        )
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog._voided)
        self.assertFalse(dialog._cleared)
        self.assertFalse(dialog._reconciled)
        self.assertTrue(dialog.status_buttons["voided"].isChecked())
        self.assertFalse(dialog.status_buttons["reconciled"].isChecked())

    def test_income_to_transfer_makes_the_income_account_receive(self) -> None:
        self.dialog._set_type("income")
        self.select_account(self.checking)
        self.dialog.amount_spin.setValue(250.0)

        self.dialog._set_type("transfer")

        self.assertEqual(
            self.dialog.account_combo.currentData(), self.savings
        )
        self.assertEqual(
            self.dialog.to_account_combo.currentData(), self.checking
        )

        self.dialog._save()
        draft = self.dialog.draft()
        assert draft is not None
        self.assertEqual(draft.account_id, self.savings)
        self.assertEqual(draft.transfer_account_id, self.checking)

        group = self.store.add_transfer(draft, draft.transfer_account_id)
        legs = self.store.transfer_legs(group)
        checking_leg = next(
            row for row in legs if row.account_id == self.checking
        )
        savings_leg = next(
            row for row in legs if row.account_id == self.savings
        )
        self.assertEqual(checking_leg.amount, 250.0)
        self.assertEqual(savings_leg.amount, -250.0)

    def test_transfer_mode_keeps_the_transfer_tag_with_extra_tags(self) -> None:
        self.dialog._set_type("income")
        self.dialog.tags_combo.setEditText("move")

        self.dialog._set_type("transfer")

        self.assertEqual(
            self.dialog.tags_combo.resolved_text(), "move transfer"
        )

    def test_expense_to_transfer_keeps_the_expense_account_as_source(self) -> None:
        self.dialog._set_type("expense")
        self.select_account(self.checking)
        self.dialog.amount_spin.setValue(250.0)

        self.dialog._set_type("transfer")

        self.assertEqual(
            self.dialog.account_combo.currentData(), self.checking
        )
        self.assertEqual(
            self.dialog.to_account_combo.currentData(), self.savings
        )

        self.dialog._save()
        draft = self.dialog.draft()
        assert draft is not None
        self.assertEqual(draft.account_id, self.checking)
        self.assertEqual(draft.transfer_account_id, self.savings)
        self.assertEqual(draft.amount, -250.0)

    def test_leaving_transfer_restores_the_original_income_account(self) -> None:
        self.dialog._set_type("income")
        self.select_account(self.checking)
        self.dialog.amount_spin.setValue(250.0)
        self.dialog._set_type("transfer")

        self.dialog._set_type("income")

        self.assertEqual(
            self.dialog.account_combo.currentData(), self.checking
        )
        self.assertTrue(self.dialog.to_account_row.isHidden())

    def test_ctrl_shortcuts_switch_the_transaction_type(self) -> None:
        shortcuts = {
            shortcut.key().toString(): shortcut
            for shortcut in self.dialog.findChildren(QShortcut)
        }
        for sequence, expected in (
            ("Ctrl+I", "income"),
            ("Ctrl+T", "transfer"),
            ("Ctrl+E", "expense"),
        ):
            self.assertIn(sequence, shortcuts)
            shortcuts[sequence].activated.emit()
            self.assertEqual(self.dialog._type, expected)


if __name__ == "__main__":
    unittest.main()


class TransactionDialogPayeeCategoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "categories.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 0)
        self.food = self.store.add_category("Food", "expense")
        self.drinks = self.store.add_category("Drinks", "expense")
        self.salary = self.store.add_category("Salary", "income")

    def add_transaction(
        self,
        payee: str,
        category_id: int | None,
        amount: float,
        *,
        date: str = "2026-12-01",
        voided: bool = False,
    ) -> int:
        return self.store.add_transaction(
            TransactionDraft(
                date=date,
                account_id=self.account,
                payee=payee,
                category_id=category_id,
                amount=amount,
                cleared=not voided,
                voided=voided,
            )
        )

    def dialog(self, draft: TransactionDraft | None = None) -> TransactionDialog:
        dialog = TransactionDialog(
            self.store, self.store.accounts(), self.store.categories(), draft
        )
        self.addCleanup(dialog.deleteLater)
        return dialog

    def seed_coffee_history(self) -> None:
        self.store.add_payee("Coffee Shop")
        self.add_transaction("Coffee Shop", self.food, -10, date="2026-12-01")
        self.add_transaction("Coffee Shop", self.food, -15, date="2026-12-02")
        self.add_transaction("Coffee Shop", self.drinks, -5, date="2026-12-03")
        self.add_transaction("Coffee Shop", self.salary, 100, date="2026-12-04")
        # Voided rows and other payees must not influence the result.
        self.add_transaction(
            "Coffee Shop", self.drinks, -20, date="2026-12-05", voided=True
        )
        self.add_transaction("Corner Store", self.drinks, -8, date="2026-12-05")

    def test_store_picks_most_used_category_for_type(self) -> None:
        self.seed_coffee_history()
        self.assertEqual(
            self.store.payee_default_category("coffee shop", "expense"),
            self.food,
        )
        self.assertEqual(
            self.store.payee_default_category("Coffee Shop", "income"),
            self.salary,
        )
        self.assertIsNone(
            self.store.payee_default_category("Unknown", "expense")
        )

    def test_typing_payee_prefills_empty_expense_category(self) -> None:
        self.seed_coffee_history()
        dialog = self.dialog()
        self.assertEqual(dialog.category_combo.currentData(), None)
        dialog.payee_combo.setEditText("Coffee Shop")

        self.assertEqual(dialog.category_combo.currentData(), self.food)
        self.assertEqual(dialog.category_combo.currentText(), "Food")

    def test_selecting_payee_prefills_income_category(self) -> None:
        self.seed_coffee_history()
        dialog = self.dialog()
        dialog._set_type("income")
        index = dialog.payee_combo.findText("Coffee Shop")
        self.assertGreaterEqual(index, 0)
        dialog.payee_combo.setCurrentIndex(index)

        self.assertEqual(dialog.category_combo.currentData(), self.salary)
        self.assertEqual(dialog.category_combo.currentText(), "Salary")

    def test_keyboard_typed_payee_prefills_empty_category(self) -> None:
        self.seed_coffee_history()
        dialog = self.dialog()
        QTest.keyClicks(dialog.payee_combo.lineEdit(), "Coffee Shop")

        self.assertEqual(dialog.category_combo.currentData(), self.food)
        self.assertEqual(dialog.category_combo.currentText(), "Food")

    def test_auto_filled_category_can_be_replaced_manually(self) -> None:
        self.seed_coffee_history()
        dialog = self.dialog()
        dialog.payee_combo.setEditText("Coffee Shop")
        self.assertEqual(dialog.category_combo.currentData(), self.food)

        drinks_index = dialog.category_combo.findData(self.drinks)
        dialog.category_combo.setCurrentIndex(drinks_index)
        dialog.payee_combo.setEditText("Coffee Shop")
        self.assertEqual(dialog.category_combo.currentData(), self.drinks)

    def test_user_chosen_category_is_never_overwritten(self) -> None:
        self.seed_coffee_history()
        dialog = self.dialog()
        drinks_index = dialog.category_combo.findData(self.drinks)
        dialog.category_combo.setCurrentIndex(drinks_index)
        dialog.payee_combo.setEditText("Coffee Shop")

        self.assertEqual(dialog.category_combo.currentData(), self.drinks)
        self.assertEqual(dialog.category_combo.currentText(), "Drinks")

    def test_loaded_transaction_category_is_never_overwritten(self) -> None:
        self.seed_coffee_history()
        draft = TransactionDraft(
            date="2026-12-10",
            account_id=self.account,
            payee="Corner Store",
            category_id=self.drinks,
            amount=-8,
        )
        dialog = self.dialog(draft)
        self.assertEqual(dialog.category_combo.currentData(), self.drinks)

        dialog.payee_combo.setEditText("Coffee Shop")
        self.assertEqual(dialog.category_combo.currentData(), self.drinks)

    def test_loading_an_uncategorized_draft_does_not_prefill(self) -> None:
        self.seed_coffee_history()
        draft = TransactionDraft(
            date="2026-12-10",
            account_id=self.account,
            payee="Coffee Shop",
            category_id=None,
            amount=-10,
        )
        dialog = self.dialog(draft)
        self.assertIsNone(dialog.category_combo.currentData())
        self.assertEqual(dialog.category_combo.currentText(), "Uncategorized")

    def test_unknown_payee_leaves_uncategorized(self) -> None:
        self.seed_coffee_history()
        dialog = self.dialog()
        dialog.payee_combo.setEditText("Brand New Shop")

        self.assertIsNone(dialog.category_combo.currentData())
        self.assertEqual(dialog.category_combo.currentText(), "Uncategorized")

    def test_switching_type_prefills_for_the_new_type_when_empty(self) -> None:
        self.seed_coffee_history()
        dialog = self.dialog()
        dialog.payee_combo.setEditText("Coffee Shop")
        self.assertEqual(dialog.category_combo.currentData(), self.food)

        dialog._set_type("income")
        self.assertEqual(dialog.category_combo.currentData(), self.salary)
