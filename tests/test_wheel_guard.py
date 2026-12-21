"""Tests for the app-wide wheel guard on inputs inside scroll areas."""

from __future__ import annotations

import os
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QDate, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDateEdit,
    QDateTimeEdit,
    QDoubleSpinBox,
    QLabel,
    QScrollArea,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from contapy.wheel_guard import install_wheel_guard
from contapy.widgets.dialogs import SearchCombo


def send_wheel(widget: QWidget, dy: int = -120, *, pixel: bool = False) -> None:
    pos = QPointF(widget.rect().center())
    global_pos = QPointF(widget.mapToGlobal(widget.rect().center()))
    event = QWheelEvent(
        pos,
        global_pos,
        QPoint(0, dy if pixel else 0),
        QPoint(0, 0 if pixel else dy),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


class WheelGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.guard = install_wheel_guard(self.app)
        self.addCleanup(self.app.removeEventFilter, self.guard)
        self.addCleanup(
            setattr, self.app, "_letobank_wheel_guard", None
        )
        self.area = QScrollArea()
        self.addCleanup(self.area.deleteLater)
        self.area.setWidgetResizable(True)
        self.content = QWidget()
        layout = QVBoxLayout(self.content)
        for index in range(25):
            layout.addWidget(QLabel(f"Filler {index}"))

        self.combo = QComboBox()
        self.combo.addItems(["Account A", "Account B", "Account C"])
        layout.addWidget(self.combo)

        self.search = SearchCombo("Type to search")
        self.search.set_choices([("Coffee", "coffee"), ("Bakery", "bakery")])
        self.search.setEditText("Coffee")
        layout.addWidget(self.search)

        self.spin = QSpinBox()
        self.spin.setRange(0, 100)
        self.spin.setValue(5)
        layout.addWidget(self.spin)

        self.double_spin = QDoubleSpinBox()
        self.double_spin.setRange(0.0, 1000.0)
        self.double_spin.setValue(12.5)
        layout.addWidget(self.double_spin)

        self.date = QDateEdit()
        self.date.setCalendarPopup(True)
        self.date.setDate(QDate(2026, 1, 15))
        layout.addWidget(self.date)

        self.datetime = QDateTimeEdit()
        self.datetime.setDate(QDate(2026, 1, 15))
        layout.addWidget(self.datetime)

        self.time = QTimeEdit()
        layout.addWidget(self.time)

        for index in range(25):
            layout.addWidget(QLabel(f"Bottom {index}"))

        self.area.setWidget(self.content)
        self.area.resize(420, 260)
        self.area.show()
        self.app.processEvents()
        self.bar = self.area.verticalScrollBar()
        self.assertGreater(self.bar.maximum(), 0)

    def test_closed_controls_ignore_wheel_and_scroll_form(self) -> None:
        combo_index_changes: list[int] = []
        combo_text_changes: list[str] = []
        activated: list[int] = []
        self.combo.currentIndexChanged.connect(combo_index_changes.append)
        self.combo.currentTextChanged.connect(combo_text_changes.append)
        self.combo.activated.connect(activated.append)

        search_index: list[int] = []
        search_text: list[str] = []
        self.search.activated.connect(search_index.append)
        self.search.currentIndexChanged.connect(search_index.append)
        self.search.currentTextChanged.connect(search_text.append)

        self.combo.setCurrentIndex(0)
        self.search.setEditText("Coffee")
        combo_text_changes.clear()
        search_text.clear()
        date = self.date.date()
        datetime_value = self.datetime.dateTime()
        time_value = self.time.time()

        self.assertIsNotNone(self.search.lineEdit())
        for widget in (
            self.combo,
            self.search,
            self.search.lineEdit(),
            self.spin,
            self.spin.lineEdit(),
            self.double_spin,
            self.date,
            self.datetime,
            self.time,
        ):
            if widget is None:
                continue
            self.bar.setValue(0)
            self.app.processEvents()
            send_wheel(widget)
            self.assertGreater(
                self.bar.value(), 0, f"wheel did not scroll past {widget}"
            )

        self.assertEqual(self.combo.currentIndex(), 0)
        self.assertEqual(self.combo.currentText(), "Account A")
        self.assertEqual(combo_index_changes, [])
        self.assertEqual(combo_text_changes, [])
        self.assertEqual(activated, [])
        self.assertEqual(self.search.currentText(), "Coffee")
        self.assertEqual(search_index, [])
        self.assertEqual(search_text, [])
        self.assertEqual(self.spin.value(), 5)
        self.assertAlmostEqual(self.double_spin.value(), 12.5)
        self.assertEqual(self.date.date(), date)
        self.assertEqual(self.datetime.dateTime(), datetime_value)
        self.assertEqual(self.time.time(), time_value)

    def test_pixel_delta_scrolls_form_without_changing_values(self) -> None:
        self.bar.setValue(0)
        send_wheel(self.combo, pixel=True)
        self.assertGreater(self.bar.value(), 0)
        self.assertEqual(self.combo.currentIndex(), 0)

    def test_guarded_controls_use_strong_focus_not_wheel_focus(self) -> None:
        for widget in (
            self.combo,
            self.search,
            self.spin,
            self.double_spin,
            self.date,
            self.datetime,
            self.time,
        ):
            self.assertEqual(
                widget.focusPolicy(), Qt.FocusPolicy.StrongFocus
            )

    def test_standalone_control_without_scroll_area_stays_unchanged(self) -> None:
        combo = QComboBox()
        self.addCleanup(combo.deleteLater)
        combo.addItems(["One", "Two"])
        combo.show()
        self.app.processEvents()
        send_wheel(combo)
        self.assertEqual(combo.currentIndex(), 0)

    def test_open_popup_wheel_scrolls_the_list(self) -> None:
        combo = QComboBox()
        self.addCleanup(combo.deleteLater)
        for index in range(60):
            combo.addItem(f"Choice {index}")
        combo.show()
        self.app.processEvents()
        combo.showPopup()
        self.app.processEvents()
        view = combo.view()
        self.assertTrue(view.isVisible())
        list_bar = view.verticalScrollBar()
        self.assertGreater(list_bar.maximum(), 0)
        before = list_bar.value()
        send_wheel(view.viewport())
        self.assertGreater(list_bar.value(), before)
        combo.hidePopup()

    def test_keyboard_selection_still_works(self) -> None:
        self.combo.setFocus()
        self.area.activateWindow()
        self.app.processEvents()
        QTest.keyClick(self.combo, Qt.Key.Key_Down)
        self.assertEqual(self.combo.currentIndex(), 1)
        self.spin.setFocus()
        self.app.processEvents()
        QTest.keyClick(self.spin, Qt.Key.Key_Up)
        self.assertEqual(self.spin.value(), 6)


if __name__ == "__main__":
    unittest.main()
