"""Linked hover between the dashboard donut and the reports window."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contapy.db import DataStore
from contapy.main_window import MainWindow
from contapy.theme import apply_theme


class ReportHoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def _window(self) -> tuple[MainWindow, DataStore, tempfile.TemporaryDirectory]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "hover.db", seed=True)
        window = MainWindow(store)
        window.show()
        self.app.processEvents()
        window.open_reports()
        for _ in range(5):
            self.app.processEvents()
        return window, store, tmp

    def test_dashboard_donut_and_report_table_link_both_ways(self) -> None:
        window, store, _tmp = self._window()
        report = window.reports_window
        try:
            self.assertIsNotNone(report)
            renta_row = report._table_row_for_label("renta")
            self.assertGreaterEqual(renta_row, 0)

            window.donut.categoryHovered.emit("renta")
            self.app.processEvents()
            self.assertEqual(report._hover_table_row, renta_row)

            nomina_row = report._table_row_for_label("nomina")
            report._table_cell_entered(nomina_row, 0)
            self.app.processEvents()
            names = [item.name for item in window.donut.slices]
            self.assertGreaterEqual(window.donut._hover, 0)
            self.assertEqual(names[window.donut._hover], "nomina")
        finally:
            if report is not None:
                report.close()
            window.close()
            store.close()

    def test_report_pie_legend_links_to_its_donut(self) -> None:
        window, store, _tmp = self._window()
        report = window.reports_window
        try:
            self.assertIsNotNone(report)
            report.set_view("pie")
            for _ in range(5):
                self.app.processEvents()

            report.pie_view.donut.categoryHovered.emit("manto")
            self.app.processEvents()
            row = report.pie_view._row_for_name("manto")
            self.assertGreaterEqual(row, 0)
            self.assertEqual(report.pie_view._hover_row, row)
        finally:
            if report is not None:
                report.close()
            window.close()
            store.close()


if __name__ == "__main__":
    unittest.main()
