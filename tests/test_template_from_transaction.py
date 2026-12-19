"""Create a template from one ledger transaction."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from contapy.db import DataStore
from contapy.models import Template, TransactionDraft, TransactionRow
from contapy.theme import apply_theme
from contapy.widgets.ledger import LedgerWindow
from contapy.widgets.rules import (
    TemplateFromTransactionDialog,
    template_status_for,
)


class TemplateFromTransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "templates.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 0)
        self.category_id = self.store.ensure_category("Food : Coffee")

    def source_row(self, **overrides) -> TransactionRow:
        values = {
            "id": 1,
            "account_id": self.account,
            "account_name": "Checking",
            "date": "2026-02-14",
            "payee": "Coffee shop",
            "category_id": self.category_id,
            "category_name": "Food : Coffee",
            "category_color": "#ffffff",
            "category_kind": "expense",
            "amount": -10.0,
            "memo": "Latte",
            "payment": "Card",
            "tags": "morning",
            "cleared": True,
            "reconciled": False,
            "remind": False,
            "flagged": False,
            "voided": False,
        }
        values.update(overrides)
        return TransactionRow(**values)

    def dialog(self, row: TransactionRow) -> TemplateFromTransactionDialog:
        dialog = TemplateFromTransactionDialog(self.store, row)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_non_empty_fields_start_checked_and_map_verbatim(self) -> None:
        row = self.source_row(remind=True, flagged=True)
        dialog = self.dialog(row)

        for name in dialog.FIELD_NAMES:
            self.assertTrue(dialog.checks[name].isChecked(), name)
            self.assertTrue(dialog.checks[name].isEnabled(), name)

        dialog.name_edit.setText("Coffee template")
        dialog.accept()
        template = dialog.template()

        self.assertIsNotNone(template)
        self.assertEqual(template.name, "Coffee template")
        self.assertEqual(template.payee, "Coffee shop")
        self.assertEqual(template.category_id, self.category_id)
        self.assertTrue(template.category_set)
        self.assertEqual(template.payment, "Card")
        self.assertEqual(template.tags, "morning")
        self.assertEqual(template.memo, "")
        self.assertEqual(template.status, "cleared")
        self.assertFalse(template.payee_overwrite)
        self.assertFalse(template.category_overwrite)
        self.assertFalse(template.payment_overwrite)
        self.assertFalse(template.tags_overwrite)
        self.assertEqual(template.tags_mode, "empty")
        self.assertEqual(template.memo_mode, "empty")
        self.assertNotIn("Memo", dialog.FIELD_NAMES)
        self.assertTrue(template.has_values())

    def test_empty_fields_start_unchecked_and_disabled(self) -> None:
        row = self.source_row(
            payee="",
            category_id=None,
            category_name="Uncategorized",
            payment="",
            tags="",
            memo="",
            cleared=False,
            reconciled=False,
            remind=False,
            flagged=False,
            voided=False,
        )
        dialog = self.dialog(row)

        for name in dialog.FIELD_NAMES:
            self.assertFalse(dialog.checks[name].isChecked(), name)
            self.assertFalse(dialog.checks[name].isEnabled(), name)

        dialog.name_edit.setText("Empty template")
        with mock.patch(
            "contapy.widgets.rules.QMessageBox.warning"
        ) as warning:
            dialog.accept()
        warning.assert_called_once()
        self.assertEqual(warning.call_args.args[1], "Incomplete template")
        self.assertIsNone(dialog.template())

    def test_unchecked_fields_are_not_stored(self) -> None:
        row = self.source_row()
        dialog = self.dialog(row)
        dialog.checks["Payee"].setChecked(False)
        dialog.checks["Tags"].setChecked(False)
        dialog.name_edit.setText("Partial template")
        dialog.accept()
        template = dialog.template()

        self.assertIsNotNone(template)
        self.assertEqual(template.payee, "")
        self.assertEqual(template.tags, "")
        self.assertEqual(template.payment, "Card")
        self.assertEqual(template.category_id, self.category_id)
        self.assertTrue(template.category_set)
        self.assertEqual(template.memo, "")
        self.assertEqual(template.status, "cleared")

    def test_name_is_required(self) -> None:
        dialog = self.dialog(self.source_row())
        with mock.patch(
            "contapy.widgets.rules.QMessageBox.warning"
        ) as warning:
            dialog.accept()
        warning.assert_called_once()
        self.assertEqual(warning.call_args.args[1], "Incomplete template")
        self.assertIsNone(dialog.template())

    def test_status_mapping_uses_the_strongest_flag(self) -> None:
        plain = self.source_row(
            cleared=False,
            reconciled=False,
            remind=False,
            flagged=False,
            voided=False,
        )
        self.assertEqual(template_status_for(plain), ("", "No status"))
        self.assertEqual(
            template_status_for(self.source_row(cleared=True)),
            ("cleared", "Cleared"),
        )
        self.assertEqual(
            template_status_for(
                self.source_row(cleared=True, remind=True, flagged=True)
            ),
            ("cleared", "Cleared"),
        )
        self.assertEqual(
            template_status_for(
                self.source_row(cleared=True, reconciled=True)
            ),
            ("reconciled", "Reconciled"),
        )
        self.assertEqual(
            template_status_for(
                self.source_row(cleared=True, reconciled=True, voided=True)
            ),
            ("voided", "Voided"),
        )

    def test_created_template_is_saved_and_can_be_applied(self) -> None:
        row = self.source_row()
        dialog = self.dialog(row)
        dialog.name_edit.setText("Coffee template")
        dialog.accept()
        template = dialog.template()
        self.assertIsNotNone(template)
        self.store.add_template(template)

        self.assertIn("Coffee template", [t.name for t in self.store.templates()])

        target_id = self.store.add_transaction(
            TransactionDraft(
                date="2026-02-15",
                account_id=self.account,
                payee="",
                category_id=None,
                amount=-5,
                memo="",
                payment="",
                tags="",
            )
        )
        changed = self.store.apply_template_to_transactions(
            [target_id], template
        )
        self.assertEqual(changed, [target_id])
        target = self.store.transaction(target_id)
        self.assertEqual(target.payee, "Coffee shop")
        self.assertEqual(target.category_id, self.category_id)
        self.assertEqual(target.payment, "Card")
        self.assertEqual(target.tags, "morning")
        self.assertEqual(target.memo, "")
        self.assertTrue(target.cleared)

    def test_action_is_enabled_only_for_one_selected_row(self) -> None:
        first = self.store.add_transaction(
            TransactionDraft(
                date="2026-02-14",
                account_id=self.account,
                payee="One",
                category_id=None,
                amount=-1,
            )
        )
        second = self.store.add_transaction(
            TransactionDraft(
                date="2026-02-14",
                account_id=self.account,
                payee="Two",
                category_id=None,
                amount=-2,
            )
        )
        window = LedgerWindow(self.store, self.account)
        self.addCleanup(window.close)

        window._select_ids([first])
        self.assertTrue(window.act_create_template.isEnabled())

        window._select_ids([first, second])
        self.assertFalse(window.act_create_template.isEnabled())

        window.table.clearSelection()
        window._selection_changed()
        self.assertFalse(window.act_create_template.isEnabled())

    def test_action_saves_the_template_and_shows_a_toast(self) -> None:
        first = self.store.add_transaction(
            TransactionDraft(
                date="2026-02-14",
                account_id=self.account,
                payee="One",
                category_id=None,
                amount=-1,
            )
        )
        window = LedgerWindow(self.store, self.account)
        self.addCleanup(window.close)
        window._select_ids([first])

        template = Template(name="From action", payee="Coffee shop")
        with mock.patch(
            "contapy.widgets.ledger.TemplateFromTransactionDialog"
        ) as dialog_cls, mock.patch.object(window, "show_toast") as toast:
            instance = dialog_cls.return_value
            instance.exec.return_value = QDialog.DialogCode.Accepted
            instance.template.return_value = template
            window.create_template_from_transaction()

        self.assertIn(
            "From action", [t.name for t in self.store.templates()]
        )
        toast.assert_called_once_with("Template saved: From action")
        self.assertEqual(
            window._action_history[-1][1],
            "Created template from transaction: From action",
        )


if __name__ == "__main__":
    unittest.main()
