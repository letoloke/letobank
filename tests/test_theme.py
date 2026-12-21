"""Global theme stylesheet rules."""

from __future__ import annotations

import os
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from contapy.theme import C, apply_theme, stylesheet


class CheckboxFocusStylesheetTests(unittest.TestCase):
    def test_focused_indicator_uses_the_hover_border(self) -> None:
        css = stylesheet()
        focus_selector = "QCheckBox::indicator:focus"
        checked_selector = "QCheckBox::indicator:checked"

        self.assertIn(focus_selector, css)
        self.assertNotIn("QCheckBox:focus::indicator", css)
        self.assertLess(
            css.index(checked_selector),
            css.index(focus_selector),
        )

        rule = css.split(focus_selector, 1)[1].split("}", 1)[0]
        self.assertIn(f"border-color: {C.CHECK_HOVER};", rule)


class ScrollbarHidingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_stylesheet_hides_both_scrollbar_orientations(self) -> None:
        css = stylesheet()
        marker = "QScrollBar:vertical, QScrollBar:horizontal"
        self.assertIn(marker, css)
        scrollbar_css = css[
            css.index(marker) : css.index("QCheckBox::indicator", css.index(marker))
        ]
        self.assertNotIn("width: 10px;", scrollbar_css)
        self.assertNotIn("height: 10px;", scrollbar_css)
        self.assertIn("width: 0px;", scrollbar_css)
        self.assertIn("height: 0px;", scrollbar_css)

    def test_table_scrollbars_hidden_but_wheel_and_keyboard_still_scroll(
        self,
    ) -> None:
        model = QStandardItemModel(100, 4)
        for row in range(100):
            for column in range(4):
                model.setItem(row, column, QStandardItem(f"{row},{column}"))
        view = QTableView()
        self.addCleanup(view.deleteLater)
        view.setModel(model)
        view.resize(420, 220)
        view.show()
        self.app.processEvents()

        vertical = view.verticalScrollBar()
        horizontal = view.horizontalScrollBar()
        self.assertFalse(vertical.isVisible())
        self.assertFalse(horizontal.isVisible())
        self.assertGreater(vertical.maximum(), 0)
        self.assertGreater(horizontal.maximum(), 0)

        pos = QPointF(view.viewport().rect().center())
        global_pos = QPointF(
            view.viewport().mapToGlobal(view.viewport().rect().center())
        )
        wheel = QWheelEvent(
            pos,
            global_pos,
            QPoint(),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(view.viewport(), wheel)
        self.app.processEvents()
        self.assertGreater(vertical.value(), 0)

        view.setFocus()
        view.activateWindow()
        self.app.processEvents()
        before_row = view.currentIndex().row()
        QTest.keyClick(view, Qt.Key.Key_PageDown)
        self.app.processEvents()
        self.assertGreater(view.currentIndex().row(), before_row)

    def test_scroll_area_scrollbar_hidden_full_viewport_and_wheel_works(
        self,
    ) -> None:
        area = QScrollArea()
        self.addCleanup(area.deleteLater)
        content = QWidget()
        layout = QVBoxLayout(content)
        for index in range(60):
            layout.addWidget(QLabel(f"Row {index}"))
        area.setWidget(content)
        area.resize(320, 200)
        area.show()
        self.app.processEvents()

        bar = area.verticalScrollBar()
        self.assertFalse(bar.isVisible())
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(area.viewport().width(), area.width())
        self.assertEqual(area.viewport().height(), area.height())

        before = bar.value()
        pos = QPointF(area.viewport().rect().center())
        global_pos = QPointF(
            area.viewport().mapToGlobal(area.viewport().rect().center())
        )
        wheel = QWheelEvent(
            pos,
            global_pos,
            QPoint(),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(area.viewport(), wheel)
        self.app.processEvents()
        self.assertGreater(bar.value(), before)

    def test_explicit_always_on_scrollbars_collapse_to_zero_size(self) -> None:
        view = QTableView()
        self.addCleanup(view.deleteLater)
        model = QStandardItemModel(20, 3)
        view.setModel(model)
        view.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )
        view.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )
        view.resize(360, 200)
        view.show()
        self.app.processEvents()
        self.assertEqual(view.verticalScrollBar().width(), 0)
        self.assertEqual(view.horizontalScrollBar().height(), 0)


if __name__ == "__main__":
    unittest.main()
