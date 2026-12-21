"""Tests for btop-style titled frames on the main dashboard panels."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from contapy.db import DataStore
from contapy.main_window import MainWindow
from contapy.theme import apply_theme
from contapy.widgets.rounded_frame import (
    RADIUS,
    TERMINAL_RADIUS,
    TITLE_INSET,
    TITLE_LEFT_MARGIN,
    RoundedFrame,
)


def count_color(image, color: str, x0: int, y0: int, x1: int, y1: int) -> int:
    target = QColor(color)
    count = 0
    for y in range(max(0, y0), min(image.height(), y1)):
        for x in range(max(0, x0), min(image.width(), x1)):
            pixel = image.pixelColor(x, y)
            if (
                abs(pixel.red() - target.red()) <= 3
                and abs(pixel.green() - target.green()) <= 3
                and abs(pixel.blue() - target.blue()) <= 3
            ):
                count += 1
    return count


class RoundedFrameTitleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.parent.setStyleSheet("background:#123456;")
        self.parent.resize(340, 96)

    def test_title_gap_is_transparent_and_title_uses_frame_color(self) -> None:
        frame = RoundedFrame(
            self.parent,
            title="Accounts",
            radius=4,
            color="#ff00ff",
        )
        self.parent.show()
        self.app.processEvents()
        self.assertTrue(
            frame.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        )
        self.assertEqual(frame.title, "Accounts")

        image = self.parent.grab().toImage()
        line_y = 1
        # Top edge exists before the title gap and continues after it.
        left_line = image.pixelColor(7, line_y)
        right_line = image.pixelColor(self.parent.width() - 20, line_y)
        self.assertEqual(left_line.name(), "#ff00ff")
        self.assertEqual(right_line.name(), "#ff00ff")
        # The gap really exposes the parent's panel background.
        self.assertEqual(
            image.pixelColor(TITLE_LEFT_MARGIN + 3, line_y).name(),
            "#123456",
        )
        # Title glyphs are painted in the same frame color.
        self.assertGreater(
            count_color(image, "#ff00ff", 14, 0, 130, TITLE_INSET),
            10,
        )

    def test_set_color_and_set_title_repaint_line_and_title(self) -> None:
        frame = RoundedFrame(
            self.parent,
            title="Budgets",
            radius=4,
            color="#ff00ff",
        )
        self.parent.show()
        self.app.processEvents()
        frame.set_color("#00ff00")
        frame.set_title("Spending & Revenue")
        self.app.processEvents()
        self.assertEqual(frame.title, "Spending & Revenue")

        image = self.parent.grab().toImage()
        self.assertEqual(image.pixelColor(7, 1).name(), "#00ff00")
        self.assertGreater(
            count_color(image, "#00ff00", 14, 0, 250, TITLE_INSET),
            10,
        )
        self.assertEqual(
            count_color(image, "#ff00ff", 0, 0, self.parent.width(), 70),
            0,
        )

    def test_terminal_theme_keeps_four_pixel_radius(self) -> None:
        with mock.patch(
            "contapy.widgets.rounded_frame.terminal_theme",
            return_value=True,
        ):
            terminal = RoundedFrame(self.parent, title="Accounts")
        with mock.patch(
            "contapy.widgets.rounded_frame.terminal_theme",
            return_value=False,
        ):
            regular = RoundedFrame(self.parent, title="Accounts")
        self.assertEqual(terminal.radius, TERMINAL_RADIUS)
        self.assertEqual(regular.radius, RADIUS)


class TitledPanelsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_main_panels_have_titles_and_no_duplicate_inner_title(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "titled.db", seed=True)
        self.addCleanup(store.close)
        window = MainWindow(store)
        self.addCleanup(window.close)
        window.resize(1500, 870)
        window.show()
        self.app.processEvents()

        expected = (
            (window.accounts_panel, "Accounts"),
            (window.donut_card, "Top 10 Spending"),
            (window.bar_card, "Spending & Revenue"),
            (window.scheduled_panel, "Scheduled"),
            (window.budgets_panel, "Budgets"),
        )
        for panel, title in expected:
            self.assertEqual(panel.frame.title, title)
            self.assertEqual(panel.frame.geometry(), panel.rect())
            self.assertEqual(
                panel.layout().contentsMargins().top(), TITLE_INSET
            )
            self.assertTrue(
                panel.frame.testAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents
                )
            )

        self.assertFalse(
            any(
                label.text() == "Budgets"
                for label in window.budgets_panel.findChildren(QLabel)
            )
        )
        self.assertEqual(
            set(window.scheduled_panel.tabs.order),
            {"Scheduled", "Future", "Remind"},
        )
        # Controls and readouts are retained.
        self.assertIsNotNone(window.accounts_panel.header.gear)
        self.assertIsNotNone(window.accounts_panel.footer)
        self.assertTrue(window.donut_card.footer.combo.count())
        self.assertTrue(window.bar_card.footer.combo.count())
        self.assertTrue(window.budgets_panel.this_month.text())
        self.assertTrue(window.budgets_panel.settings_button.text())
        self.assertEqual(window.scheduled_panel.post_btn.text(), "Post")

        # The donut title updates its overlay when switching to Income.
        window.donut_card.set_title("Top 10 Income")
        self.assertEqual(window.donut_card.frame.title, "Top 10 Income")

        # Per-panel colors update the overlay line and title source color.
        for panel, color in zip(
            (p for p, _title in expected),
            ("#112233", "#223344", "#334455", "#445566", "#556677"),
        ):
            panel.set_frame_color(color)
            self.assertEqual(panel.frame.color.name(), color)

    def test_panels_fit_at_minimum_window_size_with_inset(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "minimum.db", seed=True)
        self.addCleanup(store.close)
        window = MainWindow(store)
        self.addCleanup(window.close)
        window.resize(1400, 760)
        window.show()
        self.app.processEvents()

        accounts = window.accounts_panel
        self.assertGreaterEqual(accounts.header.geometry().top(), TITLE_INSET)
        self.assertGreater(accounts.scroll.height(), 0)
        self.assertGreater(accounts.footer.height(), 0)

        for panel, content in (
            (window.donut_card, window.donut),
            (window.bar_card, window.bars),
        ):
            self.assertGreaterEqual(content.geometry().top(), TITLE_INSET)
            self.assertGreater(content.height(), 0)
            self.assertGreaterEqual(
                panel.footer.geometry().top(), TITLE_INSET
            )
            self.assertGreaterEqual(
                panel.footer.geometry().bottom(), panel.height() - 4
            )

        scheduled = window.scheduled_panel
        self.assertGreaterEqual(
            scheduled.tabs.mapTo(scheduled, QPoint(0, 0)).y(), TITLE_INSET
        )
        self.assertGreaterEqual(
            scheduled.scroll.mapTo(scheduled, QPoint(0, 0)).y(), TITLE_INSET
        )
        self.assertGreater(scheduled.scroll.height(), 0)
        self.assertGreater(scheduled.action_bar.height(), 0)
        self.assertLessEqual(
            scheduled.action_bar.mapTo(scheduled, QPoint(0, 0)).y()
            + scheduled.action_bar.height(),
            scheduled.height(),
        )

        budgets_header = window.budgets_panel.prev_button.parentWidget()
        self.assertGreaterEqual(
            budgets_header.mapTo(window.budgets_panel, QPoint(0, 0)).y(),
            TITLE_INSET,
        )
        self.assertGreater(window.budgets_panel.scroll.height(), 0)

        text = window.budgets_panel.month_label.text()
        self.assertTrue(text)


if __name__ == "__main__":
    unittest.main()
