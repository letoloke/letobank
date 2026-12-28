"""Tests for the ledger's date filters and amount highlighting."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QListWidget,
    QMessageBox,
    QTreeWidget,
)

from contapy.db import DataStore
from contapy.models import (
    Rule,
    SplitDraft,
    Template,
    TransactionDraft,
    TransactionRow,
)
from contapy.money import money
from contapy.statement_match import OneToOneOptions
from contapy.theme import C
from contapy.widgets.dialogs import BulkEditDialog, DateRangeDialog
from contapy.widgets.ledger import (
    ACTION_HISTORY_LIMIT,
    COLUMN_KEYS,
    COLUMNS_SETTING,
    COLUMN_ORDER_SETTING,
    COLUMN_TOGGLE_KEYS,
    CUSTOM_RANGE,
    DATE,
    EXPENSE,
    HEADERS,
    INCOME,
    MEMO,
    NUMBER,
    PAYEE,
    SOURCE,
    STATUS,
    TAGS,
    LedgerActionHistoryDialog,
    LedgerModel,
    LedgerWindow,
    OneToOneOptionsDialog,
    ProbableDuplicatesDialog,
    category_text_color,
    date_bounds,
    display_payee,
    display_tags,
    display_tags_label,
    exact_amount_ids,
    matching_subset_ids,
    memo_probably_matches,
    one_to_one_match_ids,
    payee_text_color,
    probable_duplicate_groups,
    tags_text_color,
)


def row(row_id: int, amount: float, voided: bool = False) -> TransactionRow:
    return TransactionRow(
        id=row_id,
        account_id=1,
        account_name="Checking",
        date="2026-02-14",
        payee="Payee",
        category_id=None,
        category_name="Uncategorized",
        category_color="#ffffff",
        category_kind="expense",
        amount=amount,
        voided=voided,
    )


class StatusColumnTests(unittest.TestCase):
    def test_flag_shares_the_status_column(self) -> None:
        self.assertNotIn("Flag", HEADERS)
        self.assertNotIn("flag", COLUMN_KEYS)
        self.assertEqual(HEADERS[STATUS], "Status")
        self.assertEqual(COLUMN_KEYS[STATUS], "status")
        self.assertEqual(len(HEADERS), len(COLUMN_KEYS))

    def test_status_sort_orders_flag_below_remind(self) -> None:
        window = LedgerWindow.__new__(LedgerWindow)
        remind = row(1, -10)
        remind.cleared = False
        remind.remind = True
        flagged = row(2, -10)
        flagged.cleared = False
        flagged.flagged = True
        plain = row(3, -10)
        plain.cleared = False
        self.assertLess(
            window._status_rank(remind), window._status_rank(flagged)
        )
        self.assertLess(
            window._status_rank(flagged), window._status_rank(plain)
        )


class DateBoundsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_custom_range_is_returned_as_is(self) -> None:
        custom = (date(2026, 9, 1), date(2026, 11, 8))
        self.assertEqual(date_bounds(CUSTOM_RANGE, custom), custom)

    def test_custom_range_without_a_selection_has_no_bounds(self) -> None:
        self.assertEqual(date_bounds(CUSTOM_RANGE, None), (None, None))

    def test_custom_range_dialog_returns_the_selected_dates(self) -> None:
        dialog = DateRangeDialog(date(2026, 1, 5), date(2026, 2, 10))
        self.assertEqual(dialog.values(), (date(2026, 1, 5), date(2026, 2, 10)))
        dialog.deleteLater()


class CategoryColorTests(unittest.TestCase):
    def test_uncategorized_transactions_use_red_letters(self) -> None:
        uncategorized = row(1, -10)
        color = category_text_color(uncategorized, QColor("#ffffff"), False)
        self.assertEqual(color.name(), QColor(C.RED_BAR).name())

    def test_assigned_categories_keep_the_normal_text_color(self) -> None:
        assigned = row(1, -10)
        assigned.category_id = 7
        color = category_text_color(assigned, QColor("#ffffff"), False)
        self.assertEqual(color.name(), "#ffffff")

    def test_transfer_category_uses_muted_gray(self) -> None:
        transfer = row(1, -10)
        transfer.transfer_id = "transfer-group"
        color = category_text_color(transfer, QColor("#ffffff"), False)
        self.assertEqual(color.name(), QColor(C.MUTED).name())

    def test_voided_category_uses_muted_gray(self) -> None:
        voided = row(1, -10, voided=True)
        voided.category_id = 7
        color = category_text_color(voided, QColor("#ffffff"), False)
        self.assertEqual(color.name(), QColor(C.MUTED).name())

        uncategorized = row(2, -10, voided=True)
        color = category_text_color(uncategorized, QColor("#ffffff"), False)
        self.assertEqual(color.name(), QColor(C.MUTED).name())


class MissingFieldColorTests(unittest.TestCase):
    def test_missing_payee_uses_red_letters(self) -> None:
        missing = row(1, -10)
        missing.payee = "   "
        color = payee_text_color(missing, QColor("#ffffff"), False)
        self.assertEqual(color.name(), QColor(C.RED_BAR).name())

    def test_present_payee_keeps_the_normal_text_color(self) -> None:
        present = row(1, -10)
        present.payee = "Coffee shop"
        color = payee_text_color(present, QColor("#ffffff"), False)
        self.assertEqual(color.name(), "#ffffff")

    def test_untagged_transaction_uses_red_letters(self) -> None:
        untagged = row(1, -10)
        untagged.tags = "  "
        color = tags_text_color(untagged, QColor("#ffffff"), False)
        self.assertEqual(color.name(), QColor(C.RED_BAR).name())

    def test_tagged_transaction_keeps_the_normal_text_color(self) -> None:
        tagged = row(1, -10)
        tagged.tags = "coffee"
        color = tags_text_color(tagged, QColor("#ffffff"), False)
        self.assertEqual(color.name(), "#ffffff")

    def test_transfer_target_label_counts_as_a_tag(self) -> None:
        transfer = row(1, -10)
        transfer.tags = ""
        transfer.transfer_label = "Checking->Savings"
        color = tags_text_color(transfer, QColor("#ffffff"), False)
        self.assertEqual(color.name(), "#ffffff")

    def test_selected_missing_fields_use_lighter_red(self) -> None:
        missing = row(1, -10)
        missing.payee = ""
        missing.tags = ""
        expected = QColor(C.RED_BAR).lighter(135).name()
        self.assertEqual(
            payee_text_color(missing, QColor("#ffffff"), True).name(),
            expected,
        )
        self.assertEqual(
            tags_text_color(missing, QColor("#ffffff"), True).name(),
            expected,
        )

    def test_voided_missing_fields_stay_muted(self) -> None:
        voided = row(1, -10, voided=True)
        voided.payee = ""
        voided.tags = ""
        self.assertEqual(
            payee_text_color(voided, QColor(C.MUTED_DARK), False).name(),
            QColor(C.MUTED_DARK).name(),
        )
        self.assertEqual(
            tags_text_color(voided, QColor(C.MUTED_DARK), False).name(),
            QColor(C.MUTED_DARK).name(),
        )


class MissingFieldLabelTests(unittest.TestCase):
    def test_missing_payee_label_is_visible(self) -> None:
        missing = row(1, -10)
        missing.payee = "   "
        self.assertEqual(display_payee(missing), "(no payee)")
        self.assertEqual(display_payee(row(2, -10)), "Payee")

    def test_untagged_label_is_visible_but_transfer_label_still_counts(self) -> None:
        untagged = row(1, -10)
        untagged.tags = ""
        self.assertEqual(display_tags_label(untagged), "Untagged")
        untagged.tags = "coffee"
        self.assertEqual(display_tags_label(untagged), "coffee")
        untagged.tags = ""
        untagged.transfer_label = "Checking->Savings"
        self.assertEqual(display_tags_label(untagged), "Checking->Savings")

    def test_ledger_model_exposes_the_placeholders(self) -> None:
        missing = row(1, -10)
        missing.payee = ""
        missing.tags = ""
        model = LedgerModel()
        model.set_rows([missing])
        payee = model.data(
            model.index(0, PAYEE), Qt.ItemDataRole.DisplayRole
        )
        tags = model.data(
            model.index(0, TAGS), Qt.ItemDataRole.DisplayRole
        )
        self.assertEqual(payee, "(no payee)")
        self.assertEqual(tags, "Untagged")


class DisplayTagsTests(unittest.TestCase):
    def test_regular_tags_are_shown_verbatim(self) -> None:
        item = row(1, -10)
        item.tags = "coffee work travel"
        self.assertEqual(display_tags(item), "coffee work travel")

    def test_transfer_label_is_added_after_regular_tags(self) -> None:
        item = row(1, -10)
        item.tags = "coffee transfer"
        item.transfer_label = "Checking->Savings"
        self.assertEqual(display_tags(item), "coffee Checking->Savings")


class ProbableDuplicateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def dated(
        row_id: int,
        amount: float,
        memo: str,
        day: str,
        transfer_id: str | None = None,
    ) -> TransactionRow:
        item = row(row_id, amount)
        item.date = day
        item.memo = memo
        item.transfer_id = transfer_id
        return item

    def test_bank_descriptions_with_a_missing_suffix_match(self) -> None:
        rows = [
            self.dated(1, -230.79, "AKI ISLA MUJERES", "2026-12-01"),
            self.dated(
                2,
                230.79,
                "AKI ISLA MUJERES SSF83091273800",
                "2026-12-04",
            ),
        ]
        groups = probable_duplicate_groups(rows)
        self.assertEqual(len(groups), 1)
        self.assertEqual({item.id for item in groups[0]}, {1, 2})

    def test_outside_seven_days_does_not_match(self) -> None:
        rows = [
            self.dated(1, -230.79, "AKI ISLA MUJERES", "2026-12-01"),
            self.dated(2, 230.79, "AKI ISLA MUJERES", "2026-12-09"),
        ]
        self.assertEqual(probable_duplicate_groups(rows), [])

    def test_different_amount_or_memo_does_not_match(self) -> None:
        rows = [
            self.dated(1, -230.79, "AKI ISLA MUJERES", "2026-12-01"),
            self.dated(2, 230.80, "AKI ISLA MUJERES", "2026-12-02"),
            self.dated(3, 230.79, "OXXO CENTRO", "2026-12-02"),
        ]
        self.assertEqual(probable_duplicate_groups(rows), [])

    def test_short_or_generic_memos_need_a_specific_prefix(self) -> None:
        self.assertFalse(memo_probably_matches("UBER", "UBER TRIP"))
        self.assertTrue(
            memo_probably_matches(
                "AKI ISLA MUJERES", "aki isla mujeres ssf83091273800"
            )
        )
        self.assertTrue(
            memo_probably_matches(
                "Café Ñandú Centro", "CAFE NANDU CENTRO SUCURSAL 2"
            )
        )

    def test_authorization_numbers_must_agree(self) -> None:
        self.assertTrue(
            memo_probably_matches(
                "PAGO INTERBANCARIO AUT 0034798",
                "PAGO INTERBANCARIO AUT 34798",
            )
        )
        self.assertFalse(
            memo_probably_matches(
                "PAGO INTERBANCARIO AUT 0722705",
                "PAGO INTERBANCARIO AUT 0722156",
            )
        )
        self.assertFalse(
            memo_probably_matches(
                "AKI ISLA MUJERES SSF83091273801",
                "AKI ISLA MUJERES SSF83091273800",
            )
        )

    def test_split_children_and_transfers_are_skipped(self) -> None:
        child = self.dated(2, -230.79, "AKI ISLA MUJERES", "2026-12-02")
        child.is_split_child = True
        rows = [
            self.dated(1, -230.79, "AKI ISLA MUJERES", "2026-12-01"),
            child,
            self.dated(
                3,
                230.79,
                "AKI ISLA MUJERES",
                "2026-12-02",
                transfer_id="transfer-1",
            ),
        ]
        self.assertEqual(probable_duplicate_groups(rows), [])

    def test_group_selection_actions_drive_the_ledger(self) -> None:
        rows = [
            self.dated(1, -230.79, "AKI ISLA MUJERES", "2026-12-01"),
            self.dated(
                2,
                230.79,
                "AKI ISLA MUJERES SSF83091273800",
                "2026-12-04",
            ),
        ]

        class FakeLedger:
            def __init__(self) -> None:
                self.all_rows = rows
                self.calls: list[tuple] = []

            def _select_ids(self, ids: list[int]) -> bool:
                self.calls.append(("select", tuple(ids)))
                return True

            def edit_transaction(self) -> None:
                self.calls.append(("edit",))

            def _toggle_void(self) -> None:
                self.calls.append(("void",))

        ledger = FakeLedger()
        dialog = ProbableDuplicatesDialog([rows], ledger=ledger)
        self.addCleanup(dialog.deleteLater)
        top = dialog.listing.topLevelItem(0)
        top.setSelected(True)

        self.assertEqual(dialog._selected_transaction_ids(), [1, 2])
        self.assertTrue(dialog.edit_button.isEnabled())
        self.assertTrue(dialog.void_button.isEnabled())

        dialog._void_selected()
        self.assertEqual(
            ledger.calls,
            [("select", (1, 2)), ("void",)],
        )

        dialog._edit_selected()
        self.assertEqual(
            ledger.calls[-2:],
            [("select", (1, 2)), ("edit",)],
        )

    def test_dialog_lists_each_group_and_its_rows(self) -> None:
        rows = [
            self.dated(1, -230.79, "AKI ISLA MUJERES", "2026-12-01"),
            self.dated(
                2,
                230.79,
                "AKI ISLA MUJERES SSF83091273800",
                "2026-12-04",
            ),
        ]
        dialog = ProbableDuplicatesDialog([rows])
        self.addCleanup(dialog.deleteLater)
        tree = dialog.findChild(QTreeWidget)
        self.assertIsNotNone(tree)
        self.assertEqual(tree.topLevelItemCount(), 1)
        top = tree.topLevelItem(0)
        self.assertIn("2 transactions", top.text(0))
        self.assertIn("230.79", top.text(0))
        self.assertEqual(top.childCount(), 2)
        self.assertIn("SSF83091273800", top.child(1).text(2))


class LedgerColumnOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "order.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 1_000)
        self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.account,
                payee="Test",
                category_id=None,
                amount=-25,
            )
        )
        self.window = LedgerWindow(self.store, self.account)
        self.addCleanup(self.window.close)

    @staticmethod
    def visual_order(window: LedgerWindow) -> list[int]:
        header = window.table.horizontalHeader()
        return [header.logicalIndex(index) for index in range(header.count())]

    def test_header_drag_moves_and_persists_column_order(self) -> None:
        header = self.window.table.horizontalHeader()
        self.assertTrue(header.sectionsMovable())
        self.assertEqual(self.visual_order(self.window), list(range(len(HEADERS))))

        header.moveSection(header.visualIndex(MEMO), 0)
        expected = [MEMO] + [
            column for column in range(len(HEADERS)) if column != MEMO
        ]
        self.assertEqual(self.visual_order(self.window), expected)
        self.assertEqual(header.logicalIndex(0), MEMO)
        self.assertEqual(
            self.store.get_setting(COLUMN_ORDER_SETTING),
            json.dumps([COLUMN_KEYS[column] for column in expected]),
        )

        reopened = LedgerWindow(self.store, self.account)
        self.addCleanup(reopened.close)
        self.assertEqual(self.visual_order(reopened), expected)
        self.assertEqual(
            reopened.model.headerData(MEMO, Qt.Orientation.Horizontal),
            "Memo[11]",
        )

    def test_reset_column_order_restores_default(self) -> None:
        header = self.window.table.horizontalHeader()
        header.moveSection(header.visualIndex(MEMO), 0)
        self.window._reset_column_order()

        self.assertEqual(
            self.visual_order(self.window), list(range(len(HEADERS)))
        )
        self.assertEqual(
            json.loads(self.store.get_setting(COLUMN_ORDER_SETTING)),
            list(COLUMN_KEYS),
        )

    def test_partial_saved_order_keeps_the_remaining_columns(self) -> None:
        self.store.set_setting(COLUMN_ORDER_SETTING, json.dumps(["memo", "date"]))
        window = LedgerWindow(self.store, self.account)
        self.addCleanup(window.close)
        expected = [MEMO, DATE] + [
            column for column in range(len(HEADERS)) if column not in (MEMO, DATE)
        ]
        self.assertEqual(self.visual_order(window), expected)

    def test_reordering_keeps_hidden_columns_hidden(self) -> None:
        self.window._set_column_visible(NUMBER, False)
        header = self.window.table.horizontalHeader()
        header.moveSection(header.visualIndex(MEMO), 0)
        self.assertTrue(self.window.table.isColumnHidden(NUMBER))
        self.assertEqual(header.logicalIndex(0), MEMO)


class LedgerColumnShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "column-keys.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 1_000)
        self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.account,
                payee="Test",
                category_id=None,
                amount=-25,
            )
        )
        self.window = LedgerWindow(self.store, self.account)
        self.addCleanup(self.window.close)
        self.window.show()
        self.window.table.setFocus()
        QTest.qWait(30)

    def test_every_header_shows_its_bracketed_column_number(self) -> None:
        for column in range(len(HEADERS)):
            self.assertEqual(
                self.window.model.headerData(
                    column, Qt.Orientation.Horizontal
                ),
                f"{HEADERS[column]}[{column + 1}]",
            )

    def test_number_key_toggles_and_persists_column_visibility(self) -> None:
        self.assertFalse(self.window.table.isColumnHidden(DATE))
        self.assertTrue(self.window._column_actions[DATE].isChecked())

        QTest.keyClick(self.window.table, Qt.Key.Key_1)
        self.app.processEvents()
        self.assertTrue(self.window.table.isColumnHidden(DATE))
        self.assertNotIn(DATE, self.window._visible_columns)
        self.assertFalse(self.window._column_actions[DATE].isChecked())
        self.assertNotIn(
            '"date"', self.store.get_setting(COLUMNS_SETTING, "")
        )

        QTest.keyClick(self.window.table, Qt.Key.Key_1)
        self.app.processEvents()
        self.assertFalse(self.window.table.isColumnHidden(DATE))
        self.assertIn(DATE, self.window._visible_columns)
        self.assertTrue(self.window._column_actions[DATE].isChecked())
        self.assertIn(
            '"date"', self.store.get_setting(COLUMNS_SETTING, "")
        )

    def test_all_column_keys_toggle_their_columns(self) -> None:
        shortcuts = {
            shortcut.key().toString(): shortcut
            for shortcut in self.window.column_shortcuts.values()
        }
        self.assertEqual(set(shortcuts), set(COLUMN_TOGGLE_KEYS))
        for column, sequence in enumerate(COLUMN_TOGGLE_KEYS):
            if column in (EXPENSE, INCOME):
                self.window._set_combined_amount(False)
            self.assertFalse(
                self.window.table.isColumnHidden(column), sequence
            )
            shortcuts[sequence].activated.emit()
            self.app.processEvents()
            self.assertTrue(
                self.window.table.isColumnHidden(column), sequence
            )
            shortcuts[sequence].activated.emit()
            self.app.processEvents()
            self.assertFalse(
                self.window.table.isColumnHidden(column), sequence
            )

    def test_column_keys_do_not_fire_while_typing_in_search(self) -> None:
        self.window.search_edit.setFocus()
        QTest.keyClicks(self.window.search_edit, "1")
        self.app.processEvents()
        self.assertEqual(self.window.search_edit.text(), "1")
        self.assertFalse(self.window.table.isColumnHidden(DATE))
        for shortcut in self.window.column_shortcuts.values():
            self.assertEqual(
                shortcut.context(),
                Qt.ShortcutContext.WidgetWithChildrenShortcut,
            )
            self.assertIs(shortcut.parent(), self.window.table)

    def test_combined_amount_mode_keeps_amount_keys_locked(self) -> None:
        self.window._set_combined_amount(True)
        QTest.keyClick(self.window.table, Qt.Key.Key_8)
        self.app.processEvents()
        self.assertFalse(self.window.table.isColumnHidden(EXPENSE))
        self.assertTrue(self.window.table.isColumnHidden(INCOME))

    def test_column_shortcuts_are_not_global(self) -> None:
        other = LedgerWindow(self.store, self.account)
        self.addCleanup(other.close)
        self.assertIsNot(other.column_shortcuts[0].parent(), self.window.table)
        self.window.table.setFocus()
        QTest.keyClick(self.window.table, Qt.Key.Key_2)
        self.app.processEvents()
        self.assertTrue(self.window.table.isColumnHidden(PAYEE))
        self.assertFalse(other.table.isColumnHidden(PAYEE))


class LedgerSameDayMoveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(
            Path(self.tmp.name) / "same-day-order.db", seed=False
        )
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 0)
        self.day_ids = [
            self.store.add_transaction(
                TransactionDraft(
                    date="2026-12-01",
                    account_id=self.account,
                    payee=f"Day item {index}",
                    category_id=None,
                    amount=-10 - index,
                )
            )
            for index in range(3)
        ]
        self.next_day_id = self.store.add_transaction(
            TransactionDraft(
                date="2026-12-02",
                account_id=self.account,
                payee="Next day",
                category_id=None,
                amount=-50,
            )
        )
        self.window = LedgerWindow(self.store, self.account)
        self.addCleanup(self.window.close)
        self.window.show()
        self.window.table.setFocus()
        QTest.qWait(30)

    def visible_parent_ids(self, window: LedgerWindow | None = None) -> list[int]:
        window = window or self.window
        return [
            row.id
            for row in window.model.rows
            if not row.is_split_child
        ]

    def visible_day_order(
        self, window: LedgerWindow | None = None
    ) -> list[int]:
        return [
            transaction_id
            for transaction_id in self.visible_parent_ids(window)
            if transaction_id != self.next_day_id
        ]

    def test_shift_arrows_move_same_day_and_persist(self) -> None:
        top, middle, bottom = reversed(self.day_ids)
        self.assertEqual(
            self.visible_day_order(), [top, middle, bottom]
        )
        self.assertEqual(
            self.window.act_move_up.shortcut().toString(), "Ctrl+Up"
        )
        self.assertEqual(
            self.window.act_move_down.shortcut().toString(), "Ctrl+Down"
        )
        self.assertIn(self.window.act_move_up, self.window.table.actions())
        self.assertIn(
            self.window.act_move_down, self.window.table.actions()
        )

        self.window._select_ids([middle])
        QTest.keyClick(
            self.window.table, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier
        )
        self.app.processEvents()
        self.assertEqual(
            self.visible_day_order(), [middle, top, bottom]
        )
        self.assertEqual(self.window._selected_ids(), [middle])

        self.window._select_ids([middle])
        QTest.keyClick(
            self.window.table, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier
        )
        self.app.processEvents()
        self.assertEqual(
            self.visible_day_order(), [top, middle, bottom]
        )

        self.window._select_ids([bottom])
        QTest.keyClick(
            self.window.table, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier
        )
        self.app.processEvents()
        self.assertEqual(
            self.visible_day_order(), [top, bottom, middle]
        )
        orders = {
            row.id: row.sort_order
            for row in self.store.ledger_rows(self.account)
        }
        self.assertEqual(
            sorted(orders[transaction_id] for transaction_id in self.day_ids),
            [0, 1, 2],
        )

        reopened = LedgerWindow(self.store, self.account)
        self.addCleanup(reopened.close)
        self.assertEqual(
            self.visible_day_order(reopened),
            [top, bottom, middle],
        )

    def test_same_day_move_stops_at_day_boundaries(self) -> None:
        top, middle, bottom = reversed(self.day_ids)
        before = self.visible_parent_ids()
        self.assertEqual(
            before, [self.next_day_id, top, middle, bottom]
        )

        # The top row of the older day cannot move above the newer day.
        self.window._select_ids([top])
        QTest.keyClick(
            self.window.table, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier
        )
        self.app.processEvents()
        self.assertEqual(self.visible_parent_ids(), before)
        self.assertIn("Already first for this day", self.window.keyboard_hint.text())

        # The bottom row of the day cannot move into another day either.
        self.window._select_ids([bottom])
        QTest.keyClick(
            self.window.table, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier
        )
        self.app.processEvents()
        self.assertEqual(self.visible_parent_ids(), before)
        self.assertIn("Already last for this day", self.window.keyboard_hint.text())

        # A single-row day is never moved into a neighbouring day.
        self.window._select_ids([self.next_day_id])
        QTest.keyClick(
            self.window.table, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier
        )
        self.app.processEvents()
        self.assertEqual(self.visible_parent_ids(), before)


class LedgerDayDividerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "day-lines.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 1_000)
        for day, payee, amount in (
            ("2026-12-03", "Day 3 A", -11.11),
            ("2026-12-03", "Day 3 B", -22.22),
            ("2026-12-02", "Day 2", -33.33),
            ("2026-12-01", "Day 1 A", -44.44),
            ("2026-12-01", "Day 1 B", -55.55),
        ):
            self.store.add_transaction(
                TransactionDraft(
                    date=day,
                    account_id=self.account,
                    payee=payee,
                    category_id=None,
                    amount=amount,
                )
            )
        self.window = LedgerWindow(self.store, self.account)
        self.addCleanup(self.window.close)
        self.window.status_combo.setCurrentIndex(
            self.window.status_combo.findData(None)
        )
        self.window.resize(1180, 420)
        self.window.show()
        QTest.qWait(40)

    def test_boundary_rows_are_one_per_date_change(self) -> None:
        model = self.window.model
        self.assertEqual(
            [model.row_at(index).date for index in range(model.rowCount())],
            [
                "2026-12-03",
                "2026-12-03",
                "2026-12-02",
                "2026-12-01",
                "2026-12-01",
            ],
        )
        self.assertEqual(
            self.window.table.day_boundary_rows(model), [2, 3]
        )

    def test_day_boundaries_draw_one_full_width_cyan_line(self) -> None:
        table = self.window.table
        table.scrollToTop()
        self.app.processEvents()
        image = table.viewport().grab().toImage()
        cyan = QColor("#4BCCD8").name()

        for row in (2, 3):
            y = table.rowViewportPosition(row) - 1
            self.assertGreaterEqual(y, 0)
            self.assertLess(y, image.height())
            self.assertEqual(image.pixelColor(10, y).name(), cyan)
            self.assertEqual(
                image.pixelColor(image.width() - 10, y).name(), cyan
            )

        for row in (1, 4):
            y = table.rowViewportPosition(row) - 1
            self.assertGreaterEqual(y, 0)
            self.assertNotEqual(image.pixelColor(10, y).name(), cyan)


class LedgerLastImportFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "import-filter.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 1_000)
        today = date.today().isoformat()
        self.old_id = self.store.add_transaction(
            TransactionDraft(
                date=today,
                account_id=self.account,
                payee="Old row",
                category_id=None,
                amount=-10,
            )
        )
        self.import_a = self.store.add_transaction(
            TransactionDraft(
                date=today,
                account_id=self.account,
                payee="Imported A",
                category_id=None,
                amount=-20,
                source="Banamex",
            )
        )
        self.import_b = self.store.add_transaction(
            TransactionDraft(
                date=today,
                account_id=self.account,
                payee="Imported B",
                category_id=None,
                amount=-30,
                source="Banamex",
            )
        )
        self.window = LedgerWindow(self.store, self.account)
        self.addCleanup(self.window.close)

    @staticmethod
    def visible_ids(window: LedgerWindow) -> set[int]:
        return {
            row.id for row in window.model.rows if not row.is_split_child
        }

    def test_payee_filter_is_replaced_by_last_import_filter(self) -> None:
        self.assertFalse(hasattr(self.window, "payee_combo"))
        combo = self.window.last_import_combo
        self.assertEqual(
            [combo.itemText(index) for index in range(combo.count())],
            ["All transactions", "Last import"],
        )
        self.assertIsNone(combo.currentData())
        self.assertEqual(
            self.visible_ids(self.window),
            {self.old_id, self.import_a, self.import_b},
        )

        self.store.record_last_import(
            "statement.csv", [self.import_a, self.import_b]
        )
        self.window.reload()
        combo.setCurrentIndex(combo.findData("last_import"))
        self.assertEqual(
            self.visible_ids(self.window), {self.import_a, self.import_b}
        )

        combo.setCurrentIndex(combo.findData(None))
        self.assertEqual(
            self.visible_ids(self.window),
            {self.old_id, self.import_a, self.import_b},
        )

    def test_last_import_filter_survives_reopening_the_ledger(self) -> None:
        self.store.record_last_import("statement.csv", [self.import_b])
        reopened = LedgerWindow(self.store, self.account)
        self.addCleanup(reopened.close)
        reopened.last_import_combo.setCurrentIndex(
            reopened.last_import_combo.findData("last_import")
        )
        self.assertEqual(self.visible_ids(reopened), {self.import_b})

    def test_session_import_ids_override_the_stored_last_import(self) -> None:
        self.store.record_last_import("statement.csv", [self.import_a])
        self.window.reload()
        combo = self.window.last_import_combo
        combo.setCurrentIndex(combo.findData("last_import"))
        self.assertEqual(self.visible_ids(self.window), {self.import_a})

        self.window.set_recent_import_ids({self.import_b})
        self.assertEqual(self.visible_ids(self.window), {self.import_b})

    def test_reload_refreshes_an_active_last_import_filter(self) -> None:
        self.store.record_last_import("first.csv", [self.import_a])
        self.window.reload()
        combo = self.window.last_import_combo
        combo.setCurrentIndex(combo.findData("last_import"))
        self.assertEqual(self.visible_ids(self.window), {self.import_a})

        self.store.record_last_import("second.csv", [self.import_b])
        self.window.reload()
        self.assertEqual(self.visible_ids(self.window), {self.import_b})

    def test_no_recorded_import_shows_empty_and_clear_filters_resets(self) -> None:
        combo = self.window.last_import_combo
        combo.setCurrentIndex(combo.findData("last_import"))
        self.assertEqual(self.visible_ids(self.window), set())
        self.assertEqual(self.window.model.rowCount(), 0)

        self.window._clear_filters()
        self.assertEqual(combo.currentIndex(), 0)
        self.assertEqual(
            self.visible_ids(self.window),
            {self.old_id, self.import_a, self.import_b},
        )


class LedgerHintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from contapy.widgets import ledger as ledger_module

        ledger_module._COPIED_TRANSACTIONS.clear()
        self.addCleanup(ledger_module._COPIED_TRANSACTIONS.clear)
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DataStore(Path(self.tmp.name) / "hint.db", seed=False)
        account = self.store.add_account("Checking", "Bank", 1_000)
        today = date.today().isoformat()
        for amount in (-400, -600, -1_000):
            self.store.add_transaction(
                TransactionDraft(
                    date=today,
                    account_id=account,
                    payee="Test",
                    category_id=None,
                    amount=amount,
                )
            )
        self.window = LedgerWindow(self.store, account)

    def tearDown(self) -> None:
        self.window.close()
        self.store.close()
        self.tmp.cleanup()

    def test_ctrl_f_selects_the_ledger_search_text(self) -> None:
        self.window.search_edit.setText("Test")
        shortcuts = {
            shortcut.key().toString(): shortcut
            for shortcut in self.window.findChildren(QShortcut)
        }
        self.assertIn("Ctrl+F", shortcuts)
        shortcuts["Ctrl+F"].activated.emit()
        self.app.processEvents()
        self.assertEqual(self.window.search_edit.selectedText(), "Test")

    def test_transfer_rows_show_source_and_target(self) -> None:
        source = self.window.account_id
        target = self.store.add_account("prestamo1", "Loan", 0)
        group = self.store.add_transfer(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=source,
                payee="Transfer",
                category_id=None,
                amount=100,
            ),
            target,
        )

        source_rows = self.store.ledger_rows(source)
        source_transfer = next(
            row for row in source_rows if row.transfer_id == group
        )
        self.assertEqual(
            source_transfer.transfer_label, "Checking->prestamo1"
        )
        self.assertEqual(source_transfer.tags, "transfer")

        target_rows = self.store.ledger_rows(target)
        target_transfer = next(
            row for row in target_rows if row.transfer_id == group
        )
        self.assertEqual(
            target_transfer.transfer_label, "Checking->prestamo1"
        )

        model = LedgerModel()
        model.set_rows(source_rows)
        index = model.index(source_rows.index(source_transfer), TAGS)
        self.assertEqual(
            model.data(index, Qt.ItemDataRole.DisplayRole),
            "Checking->prestamo1",
        )

    def test_search_ignores_accents_and_tildes(self) -> None:
        account = self.window.account_id
        category = self.store.add_category("Café", "expense")
        self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=account,
                payee="Café Ñandú",
                category_id=category,
                amount=-25,
                memo="Crème brûlée",
                tags="viaje",
            )
        )
        self.window.reload()

        for query in ("cafe", "CAFÉ", "nandu", "creme brulee", "viaje", "cafe nandu"):
            self.window.search_edit.setText(query)
            self.app.processEvents()
            self.assertEqual(self.window.model.rowCount(), 1, query)

        self.window.search_edit.setText("zzz")
        self.app.processEvents()
        self.assertEqual(self.window.model.rowCount(), 0)

    def test_store_bulk_update_leaves_other_rows_and_fields_alone(self) -> None:
        rows = self.window.model.rows
        target_ids = [rows[0].id, rows[1].id]
        untouched_id = rows[2].id
        before = {row.id: row for row in self.store.ledger_rows(self.window.account_id)}

        self.store.update_transactions(
            target_ids, payee="Bulk", tags="shared", memo="batch"
        )

        after = {row.id: row for row in self.store.ledger_rows(self.window.account_id)}
        for transaction_id in target_ids:
            self.assertEqual(after[transaction_id].payee, "Bulk")
            self.assertEqual(after[transaction_id].tags, "shared")
            self.assertEqual(after[transaction_id].memo, "batch")
            self.assertEqual(after[transaction_id].amount, before[transaction_id].amount)
            self.assertEqual(
                after[transaction_id].category_id, before[transaction_id].category_id
            )
        self.assertEqual(after[untouched_id].payee, before[untouched_id].payee)
        self.assertEqual(after[untouched_id].tags, before[untouched_id].tags)
        self.assertEqual(after[untouched_id].memo, before[untouched_id].memo)

    def test_bulk_edit_dialog_only_returns_ticked_fields(self) -> None:
        dialog = BulkEditDialog(self.store, self.store.categories(), 2)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.changes(), {})

        dialog.category_check.setChecked(True)
        dialog.category_combo.setCurrentIndex(
            dialog.category_combo.findData(None)
        )
        self.assertTrue(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.changes(), {"category_id": None})

        dialog.tags_check.setChecked(True)
        dialog.tags_combo.setEditText("shared")
        dialog.tags_mode.setCurrentIndex(dialog.tags_mode.findData("add"))
        self.assertEqual(
            dialog.changes(),
            {"category_id": None, "tags": "shared", "tags_mode": "add"},
        )

    def test_bulk_edit_marks_and_warns_about_different_values(self) -> None:
        first = row(1, -10.0)
        second = row(2, -20.0)
        first.memo = "First memo"
        second.memo = "Second memo"
        first.payee = "One"
        second.payee = "Two"
        first.tags = "a"
        second.tags = "b"
        dialog = BulkEditDialog(
            self.store,
            self.store.categories(),
            2,
            rows=[first, second],
        )
        self.addCleanup(dialog.deleteLater)

        dialog.memo_check.setChecked(True)
        self.assertFalse(dialog.memo_mixed.isHidden())
        self.assertIn("Memo (2 different values)", dialog._mixed_fields())

        dialog.payee_check.setChecked(True)
        self.assertIn("Payee (2 different values)", dialog._mixed_fields())

        dialog.tags_check.setChecked(True)
        dialog.tags_mode.setCurrentIndex(
            dialog.tags_mode.findData("add")
        )
        self.assertFalse(
            any("Tags" in field for field in dialog._mixed_fields())
        )
        dialog.tags_mode.setCurrentIndex(
            dialog.tags_mode.findData("set")
        )
        self.assertTrue(
            any("Tags" in field for field in dialog._mixed_fields())
        )

        with mock.patch.object(
            dialog, "_confirm_overwrite", return_value=False
        ) as confirm:
            dialog.accept()
            self.assertEqual(dialog.result(), 0)
            confirm.assert_called_once()

        with mock.patch.object(
            dialog, "_confirm_overwrite", return_value=True
        ):
            dialog.accept()
            self.assertEqual(
                dialog.result(), QDialog.DialogCode.Accepted
            )

    def test_edit_with_multiple_rows_applies_bulk_changes(self) -> None:
        from contapy.widgets import ledger as ledger_module

        rows = self.window.model.rows
        selected_ids = [rows[0].id, rows[1].id]
        self.window._select_ids(selected_ids)

        class FakeDialog:
            def __init__(self, *args, **kwargs):
                pass

            def exec(self) -> QDialog.DialogCode:
                return QDialog.DialogCode.Accepted

            def changes(self) -> dict[str, object]:
                return {"payee": "Bulk", "tags": "batch", "tags_mode": "set"}

        with mock.patch.object(ledger_module, "BulkEditDialog", FakeDialog):
            self.window.edit_transaction()

        updated = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        for transaction_id in selected_ids:
            self.assertEqual(updated[transaction_id].payee, "Bulk")
            self.assertEqual(updated[transaction_id].tags, "batch")

    def test_bulk_edit_can_append_tags(self) -> None:
        from contapy.widgets import ledger as ledger_module

        rows = self.window.model.rows
        selected_ids = [rows[0].id, rows[1].id]
        self.store.update_transactions(selected_ids, tags="existing")
        self.window.reload()
        self.window._select_ids(selected_ids)

        class FakeDialog:
            def __init__(self, *args, **kwargs):
                pass

            def exec(self) -> QDialog.DialogCode:
                return QDialog.DialogCode.Accepted

            def changes(self) -> dict[str, object]:
                return {"tags": "extra", "tags_mode": "add"}

        with mock.patch.object(ledger_module, "BulkEditDialog", FakeDialog):
            self.window.edit_transaction()

        updated = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        for transaction_id in selected_ids:
            self.assertEqual(updated[transaction_id].tags, "existing extra")

    def test_ledger_has_no_tooltips(self) -> None:
        index = self.window.model.index(0, 0)
        self.assertIsNone(
            self.window.model.data(index, Qt.ItemDataRole.ToolTipRole)
        )
        self.assertEqual(self.window.table.toolTip(), "")
        self.assertEqual(self.window.clear_btn.toolTip(), "")
        self.assertEqual(self.window.reconcile_btn.toolTip(), "")

    def test_tags_column_shows_transaction_tags(self) -> None:
        self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Tagged",
                category_id=None,
                amount=-25,
                tags="home, tax",
            )
        )
        self.window.reload()

        tag_col = HEADERS.index("Tags")
        self.assertEqual(
            self.window.model.headerData(tag_col, Qt.Orientation.Horizontal),
            "Tags[4]",
        )
        values = [
            self.window.model.data(self.window.model.index(index, tag_col))
            for index in range(self.window.model.rowCount())
        ]
        self.assertIn("home, tax", values)

    def test_number_column_shows_and_sorts_cheque_or_reference(self) -> None:
        rows = self.window.model.rows[:2]

        for row, number in zip(rows, ("INV-B", "INV-A")):
            self.store.update_transaction(
                row.id,
                TransactionDraft(
                    date=row.date,
                    account_id=row.account_id,
                    payee=row.payee,
                    category_id=row.category_id,
                    amount=row.amount,
                    memo=row.memo,
                    number=number,
                ),
            )
        self.window.reload()

        self.assertEqual(
            self.window.model.headerData(
                NUMBER, Qt.Orientation.Horizontal
            ),
            "Number[6]",
        )
        numbers = [
            self.window.model.data(self.window.model.index(index, NUMBER))
            for index in range(self.window.model.rowCount())
        ]
        self.assertIn("INV-A", numbers)
        self.assertIn("INV-B", numbers)

        self.window._header_clicked(NUMBER)
        self.assertEqual(
            [row.number for row in self.window.model.rows if row.number],
            ["INV-A", "INV-B"],
        )

    def test_columns_menu_hides_and_restores_columns(self) -> None:
        self.window.show()
        QTest.qWait(20)
        self.assertFalse(self.window.table.isColumnHidden(NUMBER))

        self.window._set_column_visible(NUMBER, False)
        self.assertTrue(self.window.table.isColumnHidden(NUMBER))
        self.assertNotIn(NUMBER, self.window._load_visible_columns())
        self.assertNotIn(
            '"number"', self.window.store.get_setting("ledger_columns", "")
        )

        reopened = LedgerWindow(self.store, self.window.account_id)
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.table.isColumnHidden(NUMBER))

        self.window._show_all_columns()
        self.assertFalse(self.window.table.isColumnHidden(NUMBER))
        self.assertIn(
            '"number"', self.window.store.get_setting("ledger_columns", "")
        )

    def test_combined_amount_mode_uses_one_signed_column(self) -> None:
        income_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Income",
                category_id=None,
                amount=1_200,
            )
        )
        self.window.reload()
        self.window.show()
        QTest.qWait(20)

        self.window._set_combined_amount(True)

        self.assertTrue(self.window.model.combined_amount)
        self.assertEqual(
            self.window.model.headerData(
                EXPENSE, Qt.Orientation.Horizontal
            ),
            "Amount[8]",
        )
        self.assertFalse(self.window.table.isColumnHidden(EXPENSE))
        self.assertTrue(self.window.table.isColumnHidden(INCOME))
        self.assertFalse(self.window._column_actions[EXPENSE].isEnabled())
        self.assertFalse(self.window._column_actions[INCOME].isEnabled())

        rows = self.window.model.rows
        income_index = next(
            index for index, row in enumerate(rows) if row.id == income_id
        )
        expense_index = next(
            index for index, row in enumerate(rows) if row.amount < 0
        )
        self.assertEqual(
            self.window.model.data(
                self.window.model.index(income_index, EXPENSE)
            ),
            money(1_200),
        )
        self.assertEqual(
            self.window.model.data(
                self.window.model.index(expense_index, EXPENSE)
            ),
            money(rows[expense_index].amount),
        )
        self.assertEqual(
            self.store.get_setting("ledger_combined_amount"), "1"
        )

        reopened = LedgerWindow(self.store, self.window.account_id)
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.model.combined_amount)
        self.assertTrue(reopened.table.isColumnHidden(INCOME))

        self.window._set_combined_amount(False)
        self.assertEqual(
            self.window.model.headerData(
                EXPENSE, Qt.Orientation.Horizontal
            ),
            "Expense[8]",
        )
        self.assertFalse(self.window.table.isColumnHidden(INCOME))

    def test_ctrl_r_reconciles_the_selection(self) -> None:
        ids = [row.id for row in self.window.model.rows]
        self.window._select_ids(ids)
        self.window.changed.connect(self.window.reload)
        self.assertEqual(self.window.act_reconcile.shortcut().toString(), "Ctrl+R")

        self.window.act_reconcile.trigger()

        rows = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        for transaction_id in ids:
            self.assertTrue(rows[transaction_id].cleared)
            self.assertTrue(rows[transaction_id].reconciled)
        self.assertEqual(self.window._selected_ids(), ids)
        current = self.window.table.currentIndex()
        self.assertTrue(current.isValid())
        self.assertIn(self.window.model.rows[current.row()].id, ids)
        self.assertIn("reconcile", self.window.act_undo.text())

        self.window.undo()
        restored = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        for transaction_id in ids:
            self.assertFalse(restored[transaction_id].reconciled)

    def test_activity_messages_include_transaction_memos(self) -> None:
        from contapy.widgets import ledger as ledger_module

        transaction_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Coffee",
                category_id=None,
                amount=-25,
                memo="Oat milk",
            )
        )
        self.window.reload()
        self.window._select_ids([transaction_id])
        messages: list[str] = []
        self.window.activity.connect(messages.append)

        with mock.patch.object(
            ledger_module.QMessageBox,
            "question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            self.window.delete_transaction()

        self.assertTrue(
            any("memo: Oat milk" in message for message in messages)
        )

    def test_transfer_legs_display_as_transfer_category(self) -> None:
        destination = self.store.add_account("Savings", "Bank", 0)
        group = self.store.add_transfer(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Transfer",
                category_id=None,
                amount=-100,
            ),
            destination,
        )
        self.window.reload()
        transfer = next(
            row for row in self.window.model.rows if row.transfer_id == group
        )
        self.assertEqual(transfer.category_name, "Transfer")
        color = category_text_color(transfer, QColor("#ffffff"), False)
        self.assertEqual(color.name(), QColor(C.MUTED).name())

    def test_status_filter_shows_transactions_without_tags(self) -> None:
        tagged_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Tagged",
                category_id=None,
                amount=-10,
                tags="home",
            )
        )
        voided_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Voided untagged",
                category_id=None,
                amount=-20,
                voided=True,
            )
        )
        self.window.reload()

        self.window.status_combo.setCurrentIndex(
            self.window.status_combo.findData("no_tags")
        )

        rows = self.window.model.rows
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(not row.tags.strip() for row in rows))
        self.assertNotIn(tagged_id, [row.id for row in rows])
        self.assertNotIn(voided_id, [row.id for row in rows])

    def test_finish_edit_keeps_filters_when_row_is_hidden(self) -> None:
        target = self.window.model.rows[0]
        self.window.status_combo.setCurrentIndex(
            self.window.status_combo.findData("reconciled")
        )
        self.window._apply_filters()
        self.assertNotIn(
            target.id, [row.id for row in self.window.model.rows]
        )

        self.window._finish_selection_after_change([target.id])

        self.assertEqual(
            self.window.status_combo.currentData(), "reconciled"
        )
        self.assertEqual(self.window._selected_ids(), [])
        self.assertNotIn(
            target.id, [row.id for row in self.window.model.rows]
        )
        self.assertIn(
            "hidden by the active filters",
            self.window.keyboard_hint.text(),
        )

    def test_editing_to_add_tags_keeps_no_tags_filter_active(self) -> None:
        target = self.window.model.rows[0]
        self.window.status_combo.setCurrentIndex(
            self.window.status_combo.findData("no_tags")
        )
        self.assertIn(
            target.id, [row.id for row in self.window.model.rows]
        )

        self.store.update_transactions([target.id], tags="now tagged")
        self.window._keep_selection_after_change([target.id])
        QTest.qWait(30)

        self.assertEqual(
            self.window.status_combo.currentData(), "no_tags"
        )
        self.assertNotIn(
            target.id, [row.id for row in self.window.model.rows]
        )
        self.assertEqual(self.window._selected_ids(), [])

    def test_finish_edit_follows_transaction_to_another_account(self) -> None:
        destination = self.store.add_account("Savings", "Bank", 0)
        transaction_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=destination,
                payee="Moved",
                category_id=None,
                amount=-10,
            )
        )
        moved: list[tuple[int, int]] = []
        self.window.revealRequested.connect(
            lambda account_id, transaction: moved.append(
                (account_id, transaction)
            )
        )

        self.window._finish_selection_after_change([transaction_id])

        self.assertEqual(moved, [(destination, transaction_id)])

    def test_e_key_edits_the_selected_transaction(self) -> None:
        from contapy.widgets import ledger as ledger_module

        target = self.window.model.rows[0]
        self.window._select_ids([target.id])
        self.assertEqual(self.window.edit_key.key().toString(), "E")

        class FakeDialog:
            DialogCode = QDialog.DialogCode

            def __init__(self, *args, **kwargs):
                pass

            def exec(self) -> QDialog.DialogCode:
                return QDialog.DialogCode.Accepted

            def draft(self) -> TransactionDraft:
                return TransactionDraft(
                    date=target.date,
                    account_id=target.account_id,
                    payee="Edited with E",
                    category_id=target.category_id,
                    amount=target.amount,
                )

        with mock.patch.object(ledger_module, "TransactionDialog", FakeDialog):
            self.window.edit_key.activated.emit()

        edited = self.store.transaction(target.id)
        assert edited is not None
        self.assertEqual(edited.payee, "Edited with E")
        self.assertEqual(self.window._selected_ids(), [target.id])

    def test_editing_keeps_the_saved_row_selected(self) -> None:
        from contapy.widgets import ledger as ledger_module

        target = self.window.model.rows[0]
        self.window._select_ids([target.id])
        self.window.changed.connect(self.window.reload)

        class FakeDialog:
            DialogCode = QDialog.DialogCode

            def __init__(self, *args, **kwargs):
                pass

            def exec(self) -> QDialog.DialogCode:
                return QDialog.DialogCode.Accepted

            def draft(self) -> TransactionDraft:
                return TransactionDraft(
                    date=target.date,
                    account_id=target.account_id,
                    payee="Edited payee",
                    category_id=target.category_id,
                    amount=target.amount,
                )

        with mock.patch.object(ledger_module, "TransactionDialog", FakeDialog):
            self.window.edit_transaction()

        self.assertEqual(self.window._selected_ids(), [target.id])
        current = self.window.table.currentIndex()
        self.assertTrue(current.isValid())
        self.assertEqual(self.window.model.rows[current.row()].id, target.id)

    def test_editing_a_transfer_reselects_its_new_leg(self) -> None:
        from contapy.widgets import ledger as ledger_module

        destination = self.store.add_account("Savings", "Bank", 0)
        group = self.store.add_transfer(
            TransactionDraft(
                date=date(2020, 1, 1).isoformat(),
                account_id=self.window.account_id,
                payee="Transfer",
                category_id=None,
                amount=-100,
            ),
            destination,
        )
        account_id = self.window.account_id
        self.window.reload()
        leg = next(
            row
            for row in self.window.model.rows
            if row.transfer_id == group and row.account_id == account_id
        )
        self.window._select_ids([leg.id])
        self.window.changed.connect(self.window.reload)

        class FakeDialog:
            DialogCode = QDialog.DialogCode

            def __init__(self, *args, **kwargs):
                pass

            def exec(self) -> QDialog.DialogCode:
                return QDialog.DialogCode.Accepted

            def draft(self) -> TransactionDraft:
                return TransactionDraft(
                    date=date(2020, 1, 1).isoformat(),
                    account_id=account_id,
                    payee="Transfer",
                    category_id=None,
                    amount=-150,
                    transfer_account_id=destination,
                    transfer_id=group,
                )

        with mock.patch.object(ledger_module, "TransactionDialog", FakeDialog):
            self.window.edit_transaction()

        selected = self.window._selected_rows()
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0].transfer_id, group)
        self.assertEqual(selected[0].account_id, self.window.account_id)
        self.assertAlmostEqual(selected[0].amount, -150)
        current = self.window.table.currentIndex()
        self.assertTrue(current.isValid())
        self.assertEqual(self.window.model.rows[current.row()].id, selected[0].id)

    def test_ledger_emits_activity_messages(self) -> None:
        messages: list[str] = []
        self.window.activity.connect(messages.append)
        ids = [row.id for row in self.window.model.rows]
        self.window._select_ids(ids)

        self.window._set_reconciled(True)
        self.assertIn(f"Reconciled {len(ids)} transaction(s)", messages)

        self.window.undo()
        self.assertTrue(any(message.startswith("Undid reconcile") for message in messages))

    def test_ledger_headers_sort_by_amount_and_keep_selection(self) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        self.window._select_ids([by_amount[-600.0]])
        header = self.window.table.horizontalHeader()
        self.assertTrue(header.sectionsClickable())
        self.assertTrue(header.isSortIndicatorShown())

        self.window._header_clicked(EXPENSE)
        self.assertEqual(
            [row.amount for row in self.window.model.rows],
            [-1_000.0, -600.0, -400.0],
        )
        self.assertEqual(self.window._selected_ids(), [by_amount[-600.0]])

        self.window._header_clicked(EXPENSE)
        self.assertEqual(
            [row.amount for row in self.window.model.rows],
            [-400.0, -600.0, -1_000.0],
        )
        self.assertEqual(self.window._selected_ids(), [by_amount[-600.0]])

    def test_clicking_a_different_header_keeps_the_current_transaction(self) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        target = by_amount[-600.0]
        self.window._select_ids([target])
        self.assertEqual(self.window._selected_ids(), [target])

        # A real header press clears the current row before the sort handler
        # runs, so make sure the captured selection is restored afterwards.
        self.window._remember_sort_selection(PAYEE)
        self.window.table.clearSelection()
        self.window._header_clicked(PAYEE)

        self.assertEqual(self.window._selected_ids(), [target])
        current = self.window.table.currentIndex()
        self.assertTrue(current.isValid())
        self.assertEqual(self.window.model.rows[current.row()].id, target)

    def test_go_import_marker_is_exposed_to_the_ledger(self) -> None:
        target = self.window.model.rows[0]
        self.store.session_go_ids.add(target.id)

        self.window.reload()

        self.assertIn(target.id, self.window.delegate.go_ids)

    def test_editing_marks_a_transaction_as_modified_for_the_session(self) -> None:
        target = self.window.model.rows[0]
        self.assertFalse(self.window.delegate.modified_ids)

        self.store.update_transaction(
            target.id,
            TransactionDraft(
                date=target.date,
                account_id=target.account_id,
                payee="Edited",
                category_id=target.category_id,
                amount=target.amount,
                memo=target.memo,
            ),
        )
        self.window.reload()

        self.assertIn(target.id, self.store.session_modified_ids)
        self.assertIn(target.id, self.window.delegate.modified_ids)

        self.store.update_transaction_flags([target.id], cleared=False)
        self.assertIn(target.id, self.store.session_modified_ids)

        self.store.delete_transaction(target.id)
        self.assertNotIn(target.id, self.store.session_modified_ids)

    def test_selected_sum_includes_voided_transactions(self) -> None:
        voided_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Voided",
                category_id=None,
                amount=-50,
                voided=True,
            )
        )
        self.window.reload()
        by_amount = {row.amount: row.id for row in self.window.model.rows}

        self.window._select_ids([by_amount[-400.0], voided_id])

        self.assertIn(money(-450.0), self.window.summary.left.text())
        self.assertIn("2 selected", self.window.summary.left.text())

    def test_copy_memo_uses_the_system_clipboard(self) -> None:
        target = self.window.model.rows[0]
        self.store.update_transaction(
            target.id,
            TransactionDraft(
                date=target.date,
                account_id=target.account_id,
                payee=target.payee,
                category_id=target.category_id,
                amount=target.amount,
                memo="Remember the receipt",
            ),
        )
        self.window.reload()
        self.window._select_ids([target.id])
        QApplication.clipboard().setText("")

        self.window.copy_memos()

        self.assertEqual(
            QApplication.clipboard().text(), "Remember the receipt"
        )

    def test_copy_amount_uses_thousands_separators(self) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        self.window._select_ids([by_amount[-1_000.0]])
        QApplication.clipboard().setText("")

        self.window.copy_amounts()

        self.assertEqual(QApplication.clipboard().text(), "-1,000.00")
        self.assertEqual(
            self.window.act_copy_amount.shortcut().toString(), "Ctrl+Shift+A"
        )

    def test_copy_transaction_id_uses_shortcut_and_system_clipboard(self) -> None:
        rows = self.window.model.rows[:2]
        self.assertEqual(len(rows), 2)
        self.window._select_ids([row.id for row in rows])
        QApplication.clipboard().setText("old")

        self.assertEqual(
            self.window.act_copy_id.shortcut().toString(), "Ctrl+Shift+S"
        )
        self.assertIn(
            self.window.act_copy_id, self.window.table.actions()
        )
        self.assertTrue(self.window.act_copy_id.isEnabled())

        self.window.copy_transaction_ids()

        self.assertEqual(
            QApplication.clipboard().text(),
            "\n".join(str(row.id) for row in rows),
        )
        self.assertIn(
            "2 transaction IDs copied", self.window.keyboard_hint.text()
        )

        self.window._select_ids([rows[0].id])
        self.window.copy_transaction_ids()
        self.assertEqual(
            QApplication.clipboard().text(), str(rows[0].id)
        )
        self.assertIn(str(rows[0].id), self.window.keyboard_hint.text())

    def test_copy_and_paste_transaction_in_the_same_account(self) -> None:
        target = self.window.model.rows[0]
        before = {
            row.id for row in self.store.ledger_rows(self.window.account_id)
        }
        self.window._select_ids([target.id])

        self.window.copy_transactions()
        self.window.paste_transactions()

        after = {
            row.id for row in self.store.ledger_rows(self.window.account_id)
        }
        new_ids = after - before
        self.assertEqual(len(new_ids), 1)
        pasted = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }[next(iter(new_ids))]
        self.assertEqual(pasted.payee, target.payee)
        self.assertEqual(pasted.amount, target.amount)
        self.assertEqual(pasted.category_id, target.category_id)
        self.assertEqual(pasted.memo, target.memo)
        self.assertEqual(self.window._selected_ids(), list(new_ids))

    def test_copy_and_paste_transaction_into_another_account(self) -> None:
        other_account = self.store.add_account("Savings", "Bank", 0)
        other_window = LedgerWindow(self.store, other_account)
        self.addCleanup(other_window.close)
        target = self.window.model.rows[0]
        self.window._select_ids([target.id])

        self.window.copy_transactions()
        other_window.paste_transactions()

        rows = self.store.ledger_rows(other_account)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].payee, target.payee)
        self.assertEqual(rows[0].amount, target.amount)
        self.assertEqual(other_window._selected_ids(), [rows[0].id])

    def test_copy_and_paste_split_transaction_keeps_allocations(self) -> None:
        category_a = self.store.add_category("Copy A", "expense")
        category_b = self.store.add_category("Copy B", "expense")
        split_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Split copy",
                category_id=None,
                amount=-100,
                splits=[
                    SplitDraft(category_a, -60),
                    SplitDraft(category_b, -40),
                ],
            )
        )
        self.window.reload()
        self.window._select_ids([split_id])

        self.window.copy_transactions()
        self.window.paste_transactions()

        rows = [
            row
            for row in self.store.ledger_rows(self.window.account_id)
            if row.payee == "Split copy"
            and row.id != split_id
            and not row.is_split_child
        ]
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0].splits), 2)
        self.assertAlmostEqual(
            sum(split.amount for split in rows[0].splits), -100
        )

    def test_copy_shortcuts_are_ledger_scoped(self) -> None:
        self.assertEqual(self.window.act_copy.shortcut().toString(), "Ctrl+C")
        self.assertEqual(
            self.window.act_paste.shortcut().toString(), "Ctrl+Shift+V"
        )
        self.assertEqual(
            self.window.act_toggle_void.shortcut().toString(), "Ctrl+V"
        )
        self.assertEqual(
            self.window.act_toggle_remind.shortcut().toString(), "Ctrl+B"
        )
        self.assertEqual(
            self.window.act_copy_memo.shortcut().toString(), "Ctrl+Shift+C"
        )
        self.assertIn(self.window.act_copy, self.window.table.actions())
        self.assertIn(self.window.act_paste, self.window.table.actions())
        self.assertIn(self.window.act_copy_memo, self.window.table.actions())

    def test_apply_rules_to_all_transactions_in_account(self) -> None:
        from contapy.widgets import ledger as ledger_module

        self.store.add_rule(
            Rule(
                name="Tag all test rows",
                search="Test",
                match_payee=True,
                assign_tags="all",
                tags_overwrite=True,
            )
        )

        with mock.patch.object(
            ledger_module.QMessageBox,
            "question",
            return_value=QMessageBox.StandardButton.Yes,
        ), mock.patch.object(
            ledger_module.QMessageBox, "information"
        ) as information:
            self.window.apply_rules_to_all()

        rows = self.store.ledger_rows(self.window.account_id)
        self.assertTrue(rows)
        self.assertTrue(all(row.tags == "all" for row in rows))
        information.assert_called_once()
        self.assertIn(
            f"{len(rows)} transactions modified",
            information.call_args.args[2],
        )

    def test_apply_rules_to_selected_transactions_and_undo(self) -> None:
        from contapy.widgets import ledger as ledger_module

        self.store.add_rule(
            Rule(
                name="Tag test rows",
                search="Test",
                match_payee=True,
                assign_tags="auto",
                tags_overwrite=True,
            )
        )
        target = self.window.model.rows[0]
        self.window._select_ids([target.id])

        with mock.patch.object(
            ledger_module.QMessageBox,
            "question",
            return_value=QMessageBox.StandardButton.Yes,
        ), mock.patch.object(
            ledger_module.QMessageBox, "information"
        ) as information:
            self.window.apply_rules_to_selected()

        row = self.store.transaction(target.id)
        assert row is not None
        self.assertEqual(row.tags, "auto")
        self.assertEqual(self.window._selected_ids(), [target.id])
        self.assertIn("1 transaction modified", information.call_args.args[2])

        self.window.undo()
        restored = self.store.transaction(target.id)
        assert restored is not None
        self.assertEqual(restored.tags, "")

    def test_ctrl_z_undoes_a_flag_change(self) -> None:
        ids = [row.id for row in self.window.model.rows]
        self.window._select_ids(ids)

        self.window._set_cleared(False)
        changed = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        for transaction_id in ids:
            self.assertFalse(changed[transaction_id].cleared)
        self.assertEqual(self.window.act_undo.text(), "Undo unclear")
        self.assertEqual(self.window.act_undo.shortcut().toString(), "Ctrl+Z")

        self.window.undo()

        restored = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        for transaction_id in ids:
            self.assertTrue(restored[transaction_id].cleared)
        self.assertFalse(self.window.act_undo.isEnabled())

    def test_ctrl_z_undoes_a_deleted_transaction(self) -> None:
        from contapy.widgets import ledger as ledger_module

        target = self.window.model.rows[0]
        before = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }[target.id]
        self.window._select_ids([target.id])

        with mock.patch.object(
            ledger_module.QMessageBox,
            "question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            self.window.delete_transaction()

        remaining = {
            row.id for row in self.store.ledger_rows(self.window.account_id)
        }
        self.assertNotIn(target.id, remaining)

        self.window.undo()

        restored = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }[target.id]
        self.assertEqual(restored.payee, before.payee)
        self.assertEqual(restored.amount, before.amount)
        self.assertEqual(restored.date, before.date)

    def test_ctrl_z_undoes_a_new_transaction(self) -> None:
        from contapy.widgets import ledger as ledger_module

        class FakeCombo:
            def findData(self, value) -> int:
                return -1

        class FakeDialog:
            DialogCode = QDialog.DialogCode

            def __init__(self, *args, **kwargs):
                self.account_combo = FakeCombo()

            def exec(self) -> QDialog.DialogCode:
                return QDialog.DialogCode.Accepted

            def draft(self) -> TransactionDraft:
                return TransactionDraft(
                    date=date.today().isoformat(),
                    account_id=self.account_id,
                    payee="Undo me",
                    category_id=None,
                    amount=-12,
                )

        FakeDialog.account_id = self.window.account_id
        with mock.patch.object(ledger_module, "TransactionDialog", FakeDialog):
            self.window.add_transaction()

        created = [
            row
            for row in self.store.ledger_rows(self.window.account_id)
            if row.payee == "Undo me"
        ]
        self.assertEqual(len(created), 1)

        self.window.undo()

        remaining = [
            row
            for row in self.store.ledger_rows(self.window.account_id)
            if row.payee == "Undo me"
        ]
        self.assertEqual(remaining, [])

    def test_ctrl_z_undoes_a_bulk_edit(self) -> None:
        from contapy.widgets import ledger as ledger_module

        rows = self.window.model.rows
        selected_ids = [rows[0].id, rows[1].id]
        self.window._select_ids(selected_ids)
        original = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }

        class FakeDialog:
            def __init__(self, *args, **kwargs):
                pass

            def exec(self) -> QDialog.DialogCode:
                return QDialog.DialogCode.Accepted

            def changes(self) -> dict[str, object]:
                return {"payee": "Changed", "tags": "bulk"}

        with mock.patch.object(ledger_module, "BulkEditDialog", FakeDialog):
            self.window.edit_transaction()

        changed = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        for transaction_id in selected_ids:
            self.assertEqual(changed[transaction_id].payee, "Changed")

        self.window.undo()

        restored = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        for transaction_id in selected_ids:
            self.assertEqual(restored[transaction_id].payee, original[transaction_id].payee)
            self.assertEqual(restored[transaction_id].tags, original[transaction_id].tags)

    def test_undo_history_keeps_multiple_steps(self) -> None:
        ids = [row.id for row in self.window.model.rows]
        self.window._select_ids(ids)
        self.window._set_cleared(False)
        self.window.update()
        self.window._toggle_flag()

        self.assertIn("flag change", self.window.act_undo.text())
        self.window.undo()
        self.assertIn("unclear", self.window.act_undo.text())
        self.window.undo()
        self.assertFalse(self.window.act_undo.isEnabled())

    def test_alt_v_voids_highlighted_and_reconciles_selected(self) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        selected_ids = [by_amount[-400.0], by_amount[-600.0]]
        highlighted_id = by_amount[-1_000.0]
        self.window._select_ids(selected_ids)
        self.assertEqual(self.window._highlight_ids, {highlighted_id})

        self.window._void_highlighted()

        rows = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        self.assertTrue(rows[highlighted_id].voided)
        self.assertFalse(rows[highlighted_id].reconciled)
        for transaction_id in selected_ids:
            self.assertTrue(rows[transaction_id].cleared)
            self.assertTrue(rows[transaction_id].reconciled)
            self.assertFalse(rows[transaction_id].voided)

    def test_ledger_void_and_reconcile_actions_are_mutually_exclusive(
        self,
    ) -> None:
        target_id = self.window.model.rows[0].id
        self.window._select_ids([target_id])

        self.window._set_reconciled(True)
        row = self.store.transaction(target_id)
        assert row is not None
        self.assertTrue(row.cleared)
        self.assertTrue(row.reconciled)
        self.assertFalse(row.voided)

        self.window._toggle_void()
        row = self.store.transaction(target_id)
        assert row is not None
        self.assertTrue(row.voided)
        self.assertFalse(row.cleared)
        self.assertFalse(row.reconciled)

        self.window._set_reconciled(True)
        row = self.store.transaction(target_id)
        assert row is not None
        self.assertTrue(row.cleared)
        self.assertTrue(row.reconciled)
        self.assertFalse(row.voided)

    def test_alt_v_reconciles_when_the_only_match_is_already_voided(
        self,
    ) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        match_id = by_amount[-1_000.0]
        self.store.update_transaction_flags([match_id], voided=True)
        self.window.status_combo.setCurrentIndex(0)
        self.window.reload()
        selected_ids = [by_amount[-400.0], by_amount[-600.0]]

        self.window._select_ids(selected_ids)

        self.assertEqual(self.window._highlight_ids, {match_id})
        self.assertEqual(
            self.window.act_void_highlighted.text(), "Reconcile Selected"
        )
        hint = self.window.keyboard_hint.text()
        self.assertIn("reconciles 2 selected rows", hint)
        self.assertIn("already void", hint)

        self.window._void_highlighted()

        rows = {
            row.id: row
            for row in self.store.ledger_rows(self.window.account_id)
        }
        self.assertTrue(rows[match_id].voided)
        for transaction_id in selected_ids:
            self.assertTrue(rows[transaction_id].cleared)
            self.assertTrue(rows[transaction_id].reconciled)
            self.assertFalse(rows[transaction_id].voided)

    def test_alt_v_still_voids_a_live_match_beside_a_voided_one(
        self,
    ) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        voided_id = by_amount[-1_000.0]
        self.store.update_transaction_flags([voided_id], voided=True)
        self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Test",
                category_id=None,
                amount=-1_000,
            )
        )
        self.window.status_combo.setCurrentIndex(0)
        self.window.reload()
        matches = {
            row.id
            for row in self.window.model.rows
            if not row.is_split_child and abs(row.amount + 1_000) < 0.005
        }
        self.assertEqual(len(matches), 2)
        live_id = next(
            transaction_id
            for transaction_id in matches
            if transaction_id != voided_id
        )
        selected_ids = [by_amount[-400.0], by_amount[-600.0]]

        self.window._select_ids(selected_ids)

        self.assertEqual(self.window._highlight_ids, matches)
        self.assertEqual(
            self.window.act_void_highlighted.text(),
            "Void Highlighted & Reconcile Selected",
        )
        hint = self.window.keyboard_hint.text()
        self.assertIn("voids 1 highlighted row", hint)
        self.assertIn("1 match already void", hint)

        self.window._void_highlighted()

        rows = {
            row.id: row
            for row in self.store.ledger_rows(self.window.account_id)
        }
        self.assertTrue(rows[live_id].voided)
        self.assertTrue(rows[voided_id].voided)
        for transaction_id in selected_ids:
            self.assertTrue(rows[transaction_id].cleared)
            self.assertTrue(rows[transaction_id].reconciled)

    def test_ctrl_z_undoes_alt_v(self) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        selected_ids = [by_amount[-400.0], by_amount[-600.0]]
        highlighted_id = by_amount[-1_000.0]
        self.window._select_ids(selected_ids)
        self.window._void_highlighted()

        self.window.undo()

        rows = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        self.assertFalse(rows[highlighted_id].voided)
        for transaction_id in selected_ids:
            self.assertFalse(rows[transaction_id].reconciled)
            self.assertTrue(rows[transaction_id].cleared)

    def test_hint_announces_alt_v_while_matches_are_highlighted(self) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        self.window._select_ids([by_amount[-400.0], by_amount[-600.0]])
        self.assertEqual(self.window._highlight_ids, {by_amount[-1_000.0]})
        hint = self.window.keyboard_hint.text()
        self.assertIn("Alt+V voids 1 highlighted row", hint)
        self.assertIn("reconciles 2 selected rows", hint)

        self.window.table.clearSelection()
        self.assertNotIn("Alt+V", self.window.keyboard_hint.text())

    def test_matching_highlight_is_on_by_default_in_exact_mode(self) -> None:
        self.assertTrue(self.window.act_highlight_matches.isChecked())
        self.assertTrue(self.window.act_match_one_to_one.isChecked())
        self.assertFalse(self.window.act_match_subset.isChecked())
        self.assertEqual(self.window._match_mode, "one_to_one")

        by_amount = {row.amount: row.id for row in self.window.model.rows}
        self.window._select_ids([by_amount[-1_000.0]])
        self.window._refresh_matching_highlight()
        self.assertEqual(self.window._matching_ids, set())
        self.assertIn("No exact-amount match", self.window.keyboard_hint.text())

        self.window.act_match_subset.trigger()
        self.window._refresh_matching_highlight()
        self.assertEqual(
            self.window._matching_ids,
            {by_amount[-400.0], by_amount[-600.0]},
        )

    def test_match_mode_is_remembered_between_ledger_windows(self) -> None:
        self.window.act_match_subset.trigger()
        self.assertEqual(
            self.store.get_setting("ledger_match_mode", ""), "subset"
        )

        reopened = LedgerWindow(self.store, self.window.account_id)
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.act_highlight_matches.isChecked())
        self.assertTrue(reopened.act_match_subset.isChecked())
        self.assertFalse(reopened.act_match_one_to_one.isChecked())
        self.assertEqual(reopened._match_mode, "subset")

        reopened.act_match_one_to_one.trigger()
        reopened.close()
        third = LedgerWindow(self.store, self.window.account_id)
        self.addCleanup(third.close)
        self.assertTrue(third.act_match_one_to_one.isChecked())
        self.assertEqual(third._match_mode, "one_to_one")

    def test_match_filter_button_shows_and_clears_matched_rows(self) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        target_id = by_amount[-1_000.0]
        self.window.act_highlight_matches.setChecked(True)
        self.window._toggle_highlight_matches()
        self.window.act_match_subset.trigger()
        self.window._select_ids([target_id])
        self.window._refresh_matching_highlight()

        matches = {by_amount[-400.0], by_amount[-600.0]}
        self.assertEqual(self.window._matching_ids, matches)
        self.assertFalse(self.window.match_filter_btn.isHidden())
        self.assertEqual(self.window.match_filter_btn.text(), "Show matches")

        self.window.match_filter_btn.click()
        self.assertTrue(self.window._match_filter_active)
        self.assertEqual(
            {row.id for row in self.window.model.rows}, matches
        )
        self.assertEqual(self.window.match_filter_btn.text(), "Clear filter")
        self.assertFalse(self.window.match_filter_btn.isHidden())

        self.window.match_filter_btn.click()
        self.assertFalse(self.window._match_filter_active)
        self.assertEqual(
            len(self.window.model.rows), len(self.window.all_rows)
        )
        self.assertEqual(self.window._selected_ids(), [target_id])

    def test_match_filter_button_works_in_exact_amount_mode(self) -> None:
        self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Refund",
                category_id=None,
                amount=600,
            )
        )
        self.window.reload()
        self.window.act_match_one_to_one.trigger()
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        target_id = by_amount[-600.0]
        self.window._select_ids([target_id])
        self.window._refresh_matching_highlight()
        self.assertEqual(self.window._matching_ids, {by_amount[600.0]})
        self.assertFalse(self.window.match_filter_btn.isHidden())
        self.assertIn("1 matched transaction", self.window.match_filter_btn.toolTip())

        self.window.match_filter_btn.click()
        self.assertEqual(
            {row.id for row in self.window.model.rows},
            {by_amount[600.0]},
        )
        self.window.match_filter_btn.click()
        self.assertEqual(self.window._selected_ids(), [target_id])

    def test_match_filter_button_is_hidden_without_matches(self) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        self.window._select_ids([by_amount[-1_000.0]])
        self.window._refresh_matching_highlight()
        self.assertTrue(self.window.match_filter_btn.isHidden())

    def test_exact_match_options_dialog_loads_and_returns_options(self) -> None:
        stored = OneToOneOptions(
            window_days=12,
            include_voided=False,
            require_same_sign=True,
            match_fields=("memo", "tags"),
        )
        dialog = OneToOneOptionsDialog(stored)
        self.addCleanup(dialog.deleteLater)

        self.assertFalse(dialog.include_voided_check.isChecked())
        self.assertTrue(dialog.same_sign_check.isChecked())
        self.assertEqual(dialog.days_spin.value(), 12)
        self.assertTrue(dialog.field_checks["memo"].isChecked())
        self.assertFalse(dialog.field_checks["payee"].isChecked())
        self.assertTrue(dialog.field_checks["tags"].isChecked())

        dialog.include_voided_check.setChecked(True)
        dialog.days_spin.setValue(20)
        dialog.field_checks["payee"].setChecked(True)
        self.assertEqual(
            dialog.options(),
            OneToOneOptions(
                window_days=20,
                include_voided=True,
                require_same_sign=True,
                match_fields=("memo", "payee", "tags"),
            ),
        )

    def test_exact_match_options_persist_apply_and_update_hint(self) -> None:
        today = date.today().isoformat()
        target_id = next(
            row.id
            for row in self.store.ledger_rows(self.window.account_id)
            if row.amount == -1_000
        )
        opposite_id = self.store.add_transaction(
            TransactionDraft(
                date=today,
                account_id=self.window.account_id,
                payee="Test",
                category_id=None,
                amount=1_000,
            )
        )
        live_id = self.store.add_transaction(
            TransactionDraft(
                date=today,
                account_id=self.window.account_id,
                payee="Test",
                category_id=None,
                amount=-1_000,
            )
        )
        voided_id = self.store.add_transaction(
            TransactionDraft(
                date=today,
                account_id=self.window.account_id,
                payee="Test",
                category_id=None,
                amount=-1_000,
                voided=True,
            )
        )
        self.window.reload()
        self.window._select_ids([target_id])
        self.window._refresh_matching_highlight()
        self.assertEqual(
            self.window._matching_ids,
            {opposite_id, live_id, voided_id},
        )

        options = OneToOneOptions(
            window_days=10,
            include_voided=False,
            require_same_sign=True,
            match_fields=("payee",),
        )
        before_rows = [
            (row.id, row.amount, row.voided, row.cleared, row.reconciled)
            for row in self.store.ledger_rows(self.window.account_id)
        ]
        self.assertEqual(
            self.window.act_match_options.text(), "Exact match options…"
        )
        with mock.patch(
            "contapy.widgets.ledger.OneToOneOptionsDialog"
        ) as dialog_cls:
            dialog_cls.return_value.exec.return_value = (
                QDialog.DialogCode.Accepted
            )
            dialog_cls.return_value.options.return_value = options
            self.window.configure_one_to_one_options()

        self.assertEqual(self.window._one_to_one_options, options)
        self.assertEqual(self.window._matching_ids, {live_id})
        hint = self.window.keyboard_hint.text()
        self.assertIn("±10 days", hint)
        self.assertIn("no voided", hint)
        self.assertIn("same sign", hint)
        self.assertIn("payee match", hint)
        self.assertIn("read-only", hint)
        saved = self.store.get_setting("ledger_match_options", "")
        self.assertIn('"window_days": 10', saved)
        self.assertIn('"require_same_sign": true', saved)
        after_rows = [
            (row.id, row.amount, row.voided, row.cleared, row.reconciled)
            for row in self.store.ledger_rows(self.window.account_id)
        ]
        self.assertEqual(before_rows, after_rows)

        reopened = LedgerWindow(self.store, self.window.account_id)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened._one_to_one_options, options)
        reopened._select_ids([target_id])
        reopened._refresh_matching_highlight()
        self.assertEqual(reopened._matching_ids, {live_id})

    def test_selecting_one_row_highlights_matching_subsets_read_only(
        self,
    ) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        target_id = by_amount[-1_000.0]
        before = {
            row.id: (row.amount, row.voided, row.cleared, row.reconciled)
            for row in self.store.ledger_rows(self.window.account_id)
        }

        self.window.status_combo.setCurrentIndex(0)
        self.window.act_highlight_matches.setChecked(True)
        self.window._toggle_highlight_matches()
        self.window.act_match_subset.trigger()
        self.window._select_ids([target_id])
        self.window._refresh_matching_highlight()

        self.assertEqual(
            self.window._matching_ids,
            {by_amount[-400.0], by_amount[-600.0]},
        )
        self.assertFalse(self.window.act_void_highlighted.isEnabled())
        hint = self.window.keyboard_hint.text()
        self.assertIn("2 matching transactions", hint)
        self.assertIn("read-only", hint)
        after = {
            row.id: (row.amount, row.voided, row.cleared, row.reconciled)
            for row in self.store.ledger_rows(self.window.account_id)
        }
        self.assertEqual(before, after)

        self.window.act_highlight_matches.setChecked(False)
        self.window._toggle_highlight_matches()
        self.assertEqual(self.window._matching_ids, set())

    def test_one_to_one_mode_highlights_exact_amount_pairs(self) -> None:
        self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Refund",
                category_id=None,
                amount=600,
            )
        )
        self.window.reload()
        self.window.status_combo.setCurrentIndex(0)

        self.window.act_highlight_matches.setChecked(True)
        self.window._toggle_highlight_matches()
        self.window.act_match_one_to_one.setChecked(True)
        self.window._match_mode_changed()

        by_amount = {row.amount: row.id for row in self.window.model.rows}
        self.window._select_ids([by_amount[-600.0]])
        self.window._refresh_matching_highlight()

        self.assertEqual(self.window._matching_ids, {by_amount[600.0]})
        self.assertFalse(self.window.act_void_highlighted.isEnabled())
        hint = self.window.keyboard_hint.text()
        self.assertIn("1 exact-amount match", hint)
        self.assertIn("±35 days", hint)
        self.assertIn("read-only", hint)

        self.window.act_highlight_matches.setChecked(False)
        self.window._toggle_highlight_matches()
        self.assertEqual(self.window._matching_ids, set())

        self.window.act_highlight_matches.setChecked(True)
        self.window.act_match_subset.setChecked(True)
        self.window._match_mode_changed()
        self.window._refresh_matching_highlight()
        self.assertIn("7 days before", self.window.keyboard_hint.text())

    def test_match_mode_actions_are_exclusive(self) -> None:
        self.window.act_match_one_to_one.trigger()
        self.assertTrue(self.window.act_match_one_to_one.isChecked())
        self.assertFalse(self.window.act_match_subset.isChecked())
        self.assertEqual(self.window._match_mode, "one_to_one")

        self.window.act_match_subset.trigger()
        self.assertFalse(self.window.act_match_one_to_one.isChecked())
        self.assertTrue(self.window.act_match_subset.isChecked())
        self.assertEqual(self.window._match_mode, "subset")

    def test_source_column_is_searchable(self) -> None:
        source_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Airbnb guest",
                category_id=None,
                amount=120,
                source="Airbnb",
            )
        )
        self.window.reload()

        model_row = next(
            index
            for index, item in enumerate(self.window.model.rows)
            if item.id == source_id
        )
        self.assertEqual(
            self.window.model.data(self.window.model.index(model_row, SOURCE)),
            "Airbnb",
        )

        self.window.search_edit.setText("airbnb")
        self.assertIn(
            source_id, [row.id for row in self.window.model.rows]
        )

        self.window.search_edit.setText("src")
        self.assertNotIn(
            source_id, [row.id for row in self.window.model.rows]
        )

    def test_probable_duplicates_action_opens_the_dialog(self) -> None:
        texts = [action.text() for action in self.window.findChildren(QAction)]
        self.assertIn("Probable duplicates…", texts)
        with mock.patch(
            "contapy.widgets.ledger.ProbableDuplicatesDialog"
        ) as dialog_cls:
            self.window.show_probable_duplicates()
        dialog_cls.assert_called_once()
        dialog_cls.return_value.exec.assert_called_once()

    def test_amount_search_filters_signed_amounts_and_ranges(self) -> None:
        self.window.search_edit.setText("amount:-400")
        self.assertEqual(
            [row.amount for row in self.window.model.rows], [-400.0]
        )

        self.window.search_edit.setText("amount:<-500")
        self.assertEqual(
            sorted(row.amount for row in self.window.model.rows),
            [-1_000.0, -600.0],
        )

        self.window.search_edit.setText("amount:-1000..-500")
        self.assertEqual(
            sorted(row.amount for row in self.window.model.rows),
            [-1_000.0, -600.0],
        )

        self.window.search_edit.setText("amount:<0 amount:>-1000")
        self.assertEqual(
            sorted(row.amount for row in self.window.model.rows),
            [-600.0, -400.0],
        )

        self.window.search_edit.setText("Test amount:<-500")
        self.assertEqual(
            sorted(row.amount for row in self.window.model.rows),
            [-1_000.0, -600.0],
        )

        self.window.search_edit.setText("Nope amount:<0")
        self.assertEqual(self.window.model.rows, [])

        self.window.search_edit.setText("amount:>")
        self.assertEqual(self.window.model.rows, [])

    def test_numeric_search_matches_magnitude_and_memo_text(self) -> None:
        for payee, amount, memo in (
            ("Income", 2_830.0, ""),
            ("Expense", -2_830.05, ""),
            ("Memo 2830", -50.0, "Amazon 2,830.05"),
            ("Large", -28_300.0, ""),
            ("Small 283", -283.50, ""),
        ):
            self.store.add_transaction(
                TransactionDraft(
                    date=date.today().isoformat(),
                    account_id=self.window.account_id,
                    payee=payee,
                    category_id=None,
                    amount=amount,
                    memo=memo,
                )
            )
        self.window.reload()

        def visible_payees() -> set[str]:
            return {
                row.payee
                for row in self.window.model.rows
                if not row.is_split_child
            }

        self.window.search_edit.setText("283")
        self.assertEqual(
            visible_payees(),
            {"Income", "Expense", "Memo 2830", "Large", "Small 283"},
        )

        self.window.search_edit.setText("2830")
        self.assertEqual(
            visible_payees(),
            {"Income", "Expense", "Memo 2830", "Large"},
        )

        self.window.search_edit.setText("-2830")
        self.assertEqual(
            visible_payees(),
            {"Income", "Expense", "Memo 2830", "Large"},
        )

        self.window.search_edit.setText("2830.05")
        self.assertEqual(visible_payees(), {"Expense", "Memo 2830"})

        self.window.search_edit.setText("283.5")
        self.assertEqual(visible_payees(), {"Small 283"})

        self.window.search_edit.setText("28300")
        self.assertEqual(visible_payees(), {"Large"})

        self.window.search_edit.setText("2831")
        self.assertEqual(visible_payees(), set())

    def test_amount_search_includes_income_and_split_totals(self) -> None:
        self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Income",
                category_id=None,
                amount=2_500.0,
            )
        )
        category = self.store.ensure_category("Test : Split", "expense")
        split_id = self.store.add_transaction(
            TransactionDraft(
                date=date.today().isoformat(),
                account_id=self.window.account_id,
                payee="Split",
                category_id=None,
                amount=-100.0,
                splits=[
                    SplitDraft(category, -60.0),
                    SplitDraft(category, -40.0),
                ],
            )
        )
        self.window.reload()

        self.window.search_edit.setText("amount:>0")
        self.assertEqual(
            [row.amount for row in self.window.model.rows], [2_500.0]
        )

        self.window.search_edit.setText("amount:-100")
        parents = [
            row.id for row in self.window.model.rows if not row.is_split_child
        ]
        self.assertEqual(parents, [split_id])

    def test_apply_template_updates_selection_and_pushes_undo(self) -> None:
        self.assertFalse(self.window.act_apply_template.isEnabled())
        self.assertFalse(self.window.apply_template_btn.isEnabled())
        self.assertEqual(
            self.window.act_apply_template.shortcut().toString(), "Ctrl+T"
        )
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        selected_ids = [by_amount[-400.0], by_amount[-600.0]]
        untouched_id = by_amount[-1_000.0]
        self.window._select_ids(selected_ids)
        self.assertTrue(self.window.act_apply_template.isEnabled())
        self.assertTrue(self.window.apply_template_btn.isEnabled())

        template = Template(
            name="Batch",
            payee="Batch payee",
            payee_overwrite=True,
            tags="bulk",
            tags_overwrite=True,
            status="reconciled",
        )

        class FakeTemplateDialog:
            count = 0

            def __init__(self, store, parent=None, *, count=None) -> None:
                FakeTemplateDialog.count = count

            def exec(self) -> QDialog.DialogCode:
                return QDialog.DialogCode.Accepted

            def template_values(self) -> Template:
                return template

        changed_emitted: list[bool] = []
        self.window.changed.connect(lambda: changed_emitted.append(True))
        with mock.patch(
            "contapy.widgets.ledger.TemplatesDialog", FakeTemplateDialog
        ):
            self.window.apply_template_to_selected()

        self.assertEqual(FakeTemplateDialog.count, 2)
        rows = {
            row.id: row for row in self.store.ledger_rows(self.window.account_id)
        }
        for transaction_id in selected_ids:
            self.assertEqual(rows[transaction_id].payee, "Batch payee")
            self.assertEqual(rows[transaction_id].tags, "bulk")
            self.assertTrue(rows[transaction_id].cleared)
            self.assertTrue(rows[transaction_id].reconciled)
        self.assertEqual(rows[untouched_id].payee, "Test")
        self.assertEqual(rows[untouched_id].tags, "")
        self.assertFalse(rows[untouched_id].reconciled)
        self.assertEqual(
            self.window.act_undo.text(), "Undo apply template"
        )
        self.assertEqual(set(self.window._selected_ids()), set(selected_ids))
        self.assertTrue(changed_emitted)


    def test_remembers_last_edited_transaction_when_reopening(self) -> None:
        by_amount = {row.amount: row.id for row in self.window.model.rows}
        edited_id = by_amount[-600.0]

        class FakeEditDialog:
            DialogCode = QDialog.DialogCode

            def __init__(
                self,
                store,
                accounts,
                categories,
                draft=None,
                title="",
                parent=None,
            ) -> None:
                self._draft = draft

            def exec(self) -> QDialog.DialogCode:
                return QDialog.DialogCode.Accepted

            def draft(self):
                self._draft.memo = "Edited memo"
                return self._draft

        self.window._select_ids([edited_id])
        with mock.patch(
            "contapy.widgets.ledger.TransactionDialog", FakeEditDialog
        ):
            self.window.edit_transaction()

        key = f"ledger_last_transaction:{self.window.account_id}"
        self.assertEqual(self.store.get_setting(key), str(edited_id))

        reopened = LedgerWindow(self.store, self.window.account_id)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened._selected_ids(), [edited_id])

        reopened.status_combo.setCurrentIndex(
            reopened.status_combo.findData("voided")
        )
        self.assertEqual(reopened._selected_ids(), [])
        self.assertTrue(reopened._restore_last_transaction())
        self.assertIsNone(reopened.status_combo.currentData())
        self.assertEqual(reopened._selected_ids(), [edited_id])

        reopened.table.clearSelection()
        reopened.focus_table()
        self.assertEqual(reopened._selected_ids(), [edited_id])

    def test_clicking_the_hint_opens_the_action_history(self) -> None:
        self.window._log_activity("Imported 3 transactions")
        self.window._log_activity("Marked 2 transactions cleared")

        with mock.patch(
            "contapy.widgets.ledger.LedgerActionHistoryDialog"
        ) as dialog_cls:
            QTest.mouseClick(
                self.window.keyboard_hint, Qt.MouseButton.LeftButton
            )
            self.app.processEvents()

        dialog_cls.assert_called_once()
        entries = dialog_cls.call_args.args[0]
        self.assertEqual(
            [message for _when, message in entries],
            [
                "Imported 3 transactions",
                "Marked 2 transactions cleared",
            ],
        )
        dialog_cls.return_value.exec.assert_called_once()

    def test_action_history_keeps_only_the_newest_entries(self) -> None:
        for number in range(ACTION_HISTORY_LIMIT + 5):
            self.window._log_activity(f"Action {number}")

        history = self.window._action_history
        self.assertEqual(len(history), ACTION_HISTORY_LIMIT)
        self.assertEqual(history[0][1], "Action 5")
        self.assertEqual(
            history[-1][1], f"Action {ACTION_HISTORY_LIMIT + 4}"
        )

    def test_action_history_dialog_lists_newest_first(self) -> None:
        dialog = LedgerActionHistoryDialog(
            [
                (datetime(2026, 1, 1, 9, 0, 0), "Older action"),
                (datetime(2026, 1, 1, 10, 0, 0), "Newer action"),
            ]
        )
        self.addCleanup(dialog.deleteLater)

        listing = dialog.findChild(QListWidget)
        self.assertIsNotNone(listing)
        self.assertIn("Newer action", listing.item(0).text())
        self.assertIn("Older action", listing.item(1).text())
        self.assertIn("2026-01-01 10:00:00", listing.item(0).text())

    def test_empty_action_history_dialog_explains_itself(self) -> None:
        dialog = LedgerActionHistoryDialog([])
        self.addCleanup(dialog.deleteLater)

        self.assertIsNone(dialog.findChild(QListWidget))
        labels = [
            label.text() for label in dialog.findChildren(QLabel)
        ]
        self.assertTrue(
            any("No ledger actions yet" in text for text in labels)
        )


class ExactAmountTests(unittest.TestCase):
    def test_picks_only_the_exact_match_not_a_near_amount(self) -> None:
        rows = [row(1, -400), row(2, -600), row(3, -1_000), row(4, -990), row(5, 50)]
        self.assertEqual(
            exact_amount_ids(rows, {1, 2}, -1_000),
            [3],
        )

    def test_returns_every_exact_match(self) -> None:
        rows = [row(1, -400), row(2, -600), row(3, -1_000), row(4, -1_000)]
        self.assertEqual(
            exact_amount_ids(rows, {1, 2}, -1_000),
            [3, 4],
        )

    def test_ignores_selected_voided_and_near_amounts(self) -> None:
        rows = [
            row(1, -400),
            row(2, -600),
            row(3, -1_000, voided=True),
            row(4, -1_000),
            row(5, -1_000),
            row(6, -999.99),
        ]
        self.assertEqual(
            exact_amount_ids(rows, {1, 2, 5}, -1_000),
            [4],
        )

    def test_can_include_already_voided_matches(self) -> None:
        rows = [
            row(1, -400),
            row(2, -600),
            row(3, -1_000, voided=True),
            row(4, -999.99),
        ]
        self.assertEqual(
            exact_amount_ids(
                rows, {1, 2}, -1_000, include_voided=True
            ),
            [3],
        )

    def test_no_exact_match_means_no_highlight(self) -> None:
        rows = [row(1, -400), row(2, -600), row(3, -999.99)]
        self.assertEqual(exact_amount_ids(rows, {1, 2}, -1_000), [])


class MatchingSubsetTests(unittest.TestCase):
    @staticmethod
    def dated(row_id: int, amount: float, day: str) -> TransactionRow:
        item = row(row_id, amount)
        item.date = day
        return item

    def test_finds_every_subset_in_the_seven_days_before(self) -> None:
        rows = [
            self.dated(1, -1_000, "2026-02-14"),
            self.dated(2, -400, "2026-02-10"),
            self.dated(3, -600, "2026-02-11"),
            self.dated(4, -1_000, "2026-02-14"),
            self.dated(5, -300, "2026-02-08"),
            self.dated(6, -700, "2026-02-07"),
            self.dated(7, -1_000, "2026-02-15"),
        ]
        result = matching_subset_ids(rows, 1)

        self.assertEqual(result.ids, frozenset({2, 3, 4, 5, 6}))
        self.assertEqual(result.subset_count, 3)
        self.assertFalse(result.truncated)

    def test_window_includes_the_target_and_seven_days_before(self) -> None:
        rows = [
            self.dated(1, -1_000, "2026-02-14"),
            self.dated(2, -1_000, "2026-02-07"),
            self.dated(3, -1_000, "2026-02-21"),
            self.dated(4, -1_000, "2026-02-14"),
            self.dated(5, -1_000, "2026-02-06"),
            self.dated(6, -1_000, "2026-02-22"),
        ]
        result = matching_subset_ids(rows, 1)

        self.assertEqual(result.ids, frozenset({2, 4}))
        self.assertEqual(result.subset_count, 2)

    def test_returns_nothing_when_no_subset_matches(self) -> None:
        rows = [
            self.dated(1, -1_000, "2026-02-14"),
            self.dated(2, -400, "2026-02-12"),
            self.dated(3, -599.99, "2026-02-10"),
        ]
        result = matching_subset_ids(rows, 1)

        self.assertEqual(result.ids, frozenset())
        self.assertEqual(result.subset_count, 0)


class OneToOneMatchTests(unittest.TestCase):
    @staticmethod
    def dated(
        row_id: int,
        amount: float,
        day: str,
        voided: bool = False,
    ) -> TransactionRow:
        item = row(row_id, amount, voided=voided)
        item.date = day
        return item

    def test_pairs_single_rows_and_ignores_sign(self) -> None:
        rows = [
            self.dated(1, -500, "2026-02-14"),
            self.dated(2, 500, "2026-02-15"),
            self.dated(3, -499.99, "2026-02-14"),
            self.dated(4, -500, "2026-02-13"),
        ]
        self.assertEqual(one_to_one_match_ids(rows, 1), [2, 4])

    def test_window_is_35_days_before_and_after_inclusive(self) -> None:
        rows = [
            self.dated(1, -500, "2026-02-14"),
            self.dated(2, -500, "2026-01-10"),
            self.dated(3, -500, "2026-03-21"),
            self.dated(4, -500, "2026-01-09"),
            self.dated(5, -500, "2026-03-22"),
        ]
        self.assertEqual(one_to_one_match_ids(rows, 1), [2, 3])

    def test_includes_voided_rows_and_voided_targets(self) -> None:
        rows = [
            self.dated(1, -500, "2026-02-14", voided=True),
            self.dated(2, -500, "2026-02-14", voided=True),
        ]
        self.assertEqual(one_to_one_match_ids(rows, 1), [2])

    def test_skips_split_children_and_zero_amounts(self) -> None:
        child = self.dated(2, -500, "2026-02-14")
        child.is_split_child = True
        rows = [
            self.dated(1, -500, "2026-02-14"),
            child,
            self.dated(3, 0, "2026-02-14"),
            self.dated(4, 500, "2026-02-14"),
        ]
        self.assertEqual(one_to_one_match_ids(rows, 1), [4])
        self.assertEqual(one_to_one_match_ids(rows, 3), [])

    def test_no_match_returns_empty(self) -> None:
        rows = [
            self.dated(1, -500, "2026-02-14"),
            self.dated(2, -499.98, "2026-02-14"),
            self.dated(3, -600, "2026-02-14"),
        ]
        self.assertEqual(one_to_one_match_ids(rows, 1), [])
        self.assertEqual(one_to_one_match_ids(rows, 99), [])


if __name__ == "__main__":
    unittest.main()
