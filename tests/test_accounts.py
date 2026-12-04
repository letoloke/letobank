"""Tests for the responsive account-sidebar columns."""

from __future__ import annotations

import os
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contapy.widgets.accounts import (
    NAME_LEFT,
    RIGHT_PAD,
    VALUE_WIDTH,
    AccountRow,
    _required_name_width,
    _value_column_width,
    _visible_value_columns,
)


def rows(*names: str) -> list[AccountRow]:
    return [AccountRow(kind="account", name=name) for name in names]


class AccountColumnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def assert_names_fit(self, width: int, account_rows: list[AccountRow]) -> None:
        columns = _visible_value_columns(width, account_rows)
        room = width - NAME_LEFT - RIGHT_PAD - len(columns) * VALUE_WIDTH
        self.assertGreaterEqual(room, _required_name_width(account_rows))

    def test_short_names_keep_all_balance_columns(self) -> None:
        account_rows = rows("Checking", "Savings", "Cash", "Credit card")
        columns = _visible_value_columns(615, account_rows)
        self.assertEqual(columns, [0, 1, 2, 3])
        self.assert_names_fit(615, account_rows)

    def test_long_names_drop_columns_instead_of_eliding(self) -> None:
        account_rows = rows("Banco Nacional de México Cuenta de Nómina")
        columns = _visible_value_columns(615, account_rows)
        self.assertLess(len(columns), 4)
        self.assert_names_fit(615, account_rows)

    def test_narrow_panel_keeps_only_reconciled(self) -> None:
        account_rows = rows("Checking", "Savings")
        columns = _visible_value_columns(300, account_rows)
        self.assertEqual(columns, [0])

    def test_reconciled_and_today_survive_longest(self) -> None:
        account_rows = rows("Checking", "Savings")
        self.assertEqual(_visible_value_columns(450, account_rows), [0, 2])

    def test_user_selection_is_respected(self) -> None:
        account_rows = rows("Checking", "Savings")
        self.assertEqual(
            _visible_value_columns(615, account_rows, [0, 1]), [0, 1]
        )
        self.assertEqual(
            _visible_value_columns(615, account_rows, [3]), [0, 3]
        )
        self.assertEqual(
            _visible_value_columns(300, account_rows, [0, 1, 2, 3]), [0]
        )

    def test_wide_balances_widen_columns_so_the_dollar_sign_fits(self) -> None:
        account_rows = [
            AccountRow(
                kind="account",
                name="Checking",
                values=(1_234_567.89, -1_234_567.89, 0.0, 42.0),
            )
        ]
        value_width = _value_column_width(account_rows)
        self.assertGreater(value_width, VALUE_WIDTH)
        columns = _visible_value_columns(
            615, account_rows, value_width=value_width
        )
        room = (
            615 - NAME_LEFT - RIGHT_PAD - len(columns) * value_width
        )
        self.assertGreaterEqual(room, _required_name_width(account_rows))
