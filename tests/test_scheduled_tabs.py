"""Tests for the Scheduled / Future / Remind tab ordering."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contapy.config import SCHEDULED_COLUMN_KEYS
from contapy.models import ScheduledItem
from contapy.theme import apply_theme
from contapy.widgets.scheduled import ScheduledPanel


class ScheduledTabOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_remind_is_first_by_default(self) -> None:
        panel = ScheduledPanel(
            tab_order=["Remind", "Scheduled", "Future"],
            columns=["date", "payee"],
        )
        try:
            self.assertEqual(panel.tabs.active, "Remind")
            self.assertEqual(
                panel.tabs.order, ["Remind", "Scheduled", "Future"]
            )
        finally:
            panel.deleteLater()

    def test_custom_order_selects_its_first_tab(self) -> None:
        panel = ScheduledPanel(
            tab_order=["Future", "Remind", "Scheduled"],
            columns=["date", "payee"],
        )
        try:
            self.assertEqual(panel.tabs.active, "Future")
            self.assertEqual(
                panel.tabs.order, ["Future", "Remind", "Scheduled"]
            )
        finally:
            panel.deleteLater()

    def test_columns_can_be_hidden_and_reflow(self) -> None:
        panel = ScheduledPanel(columns=["date", "payee", "memo"])
        try:
            self.assertEqual(
                panel.column_positions(1000),
                {
                    "date": (37.0, 110),
                    "payee": (147.0, 115),
                    "memo": (262.0, 80),
                },
            )
            with patch(
                "contapy.widgets.scheduled.remember_scheduled_columns"
            ):
                panel.set_column_visible("payee", False)
            self.assertEqual(panel.visible_columns, {"date", "memo"})
            self.assertEqual(
                panel.column_positions(1000),
                {"date": (37.0, 110), "memo": (147.0, 80)},
            )
        finally:
            panel.deleteLater()

    def test_show_all_columns_enables_every_column(self) -> None:
        panel = ScheduledPanel(columns=["date", "payee"])
        try:
            with patch(
                "contapy.widgets.scheduled.remember_scheduled_columns"
            ):
                panel.show_all_columns()
            self.assertEqual(
                panel.visible_columns, set(SCHEDULED_COLUMN_KEYS)
            )
        finally:
            panel.deleteLater()

    def test_the_last_column_cannot_be_hidden(self) -> None:
        panel = ScheduledPanel(columns=["date"])
        try:
            with patch(
                "contapy.widgets.scheduled.remember_scheduled_columns"
            ):
                panel.set_column_visible("date", False)
            self.assertEqual(panel.visible_columns, {"date"})
            self.assertEqual(
                panel.column_positions(1000), {"date": (37.0, 110)}
            )
        finally:
            panel.deleteLater()

    def test_hidden_columns_still_paint_the_remaining_rows(self) -> None:
        panel = ScheduledPanel(
            columns=["date", "payee", "expense", "account"]
        )
        item = ScheduledItem(
            id=1,
            account_id=1,
            account_name="Bank",
            next_date="2026-12-01",
            payee="Rent",
            category_id=None,
            category_name="Housing",
            category_color="#123456",
            amount=-100.0,
            memo="December",
            status="scheduled",
            kind="expense",
            source="scheduled",
        )
        try:
            panel.resize(900, 400)
            panel.set_data([item], [])
            panel.header.grab()
            panel.canvas.grab()
        finally:
            panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
