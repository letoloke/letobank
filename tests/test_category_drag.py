"""Tests for drag-style category moves and tag colors."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contapy.db import DataStore
from contapy.omarchy import set_category_color_overrides
from contapy.theme import apply_theme
from contapy.widgets.dialogs import CategoriesDialog


class CategoryDragTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DataStore(Path(self.tmp.name) / "categories.db", seed=False)
        self.dialog = CategoriesDialog(self.store)
        self.warnings: list[str] = []
        self.dialog._warn = lambda error: self.warnings.append(str(error))

    def tearDown(self) -> None:
        self.dialog.close()
        self.store.close()
        self.tmp.cleanup()

    def _top_level(self) -> list[int]:
        return [
            category.id
            for category in sorted(
                (
                    category
                    for category in self.store.categories()
                    if category.parent_id is None
                ),
                key=lambda category: (
                    category.sort_order,
                    category.name.casefold(),
                ),
            )
        ]

    def test_moving_a_category_onto_another_makes_it_a_child(self) -> None:
        alpha = self.store.add_category("Alpha")
        beta = self.store.add_category("Beta")
        child = self.store.add_category("Charlie", parent_id=alpha)

        self.assertTrue(self.dialog._move_category(child, beta, "on"))
        self.assertEqual(self.store.category(child).parent_id, beta)

    def test_reordering_top_level_categories(self) -> None:
        alpha = self.store.add_category("Alpha")
        beta = self.store.add_category("Beta")

        self.assertTrue(self.dialog._move_category(beta, alpha, "above"))
        self.assertEqual(self._top_level(), [beta, alpha])

    def test_moving_a_child_to_the_top_level(self) -> None:
        alpha = self.store.add_category("Alpha")
        beta = self.store.add_category("Beta")
        child = self.store.add_category("Charlie", parent_id=alpha)

        self.assertTrue(self.dialog._move_category(child, beta, "above"))
        self.assertIsNone(self.store.category(child).parent_id)
        self.assertEqual(self._top_level(), [alpha, child, beta])

    def test_rejects_a_third_level(self) -> None:
        alpha = self.store.add_category("Alpha")
        beta = self.store.add_category("Beta")
        self.store.add_category("Charlie", parent_id=alpha)

        self.assertFalse(self.dialog._move_category(alpha, beta, "on"))
        self.assertTrue(self.warnings)

    def test_category_item_uses_the_color_override(self) -> None:
        category_id = self.store.add_category("Colorful")
        category = self.store.category(category_id)
        set_category_color_overrides({"Colorful": "#123456"})
        try:
            item = CategoriesDialog._item(category, 0, 0, False)
            image = item.icon(0).pixmap(12, 12).toImage()
            self.assertEqual(image.pixelColor(6, 6).name(), "#123456")
        finally:
            set_category_color_overrides({})


if __name__ == "__main__":
    unittest.main()
