"""The bundled LetoBank mark is used for the window and launcher icons."""

from __future__ import annotations

import unittest

from PySide6.QtWidgets import QApplication

from contapy.app import build_app_icon
from contapy.resources import asset_dir


class BrandIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_logo_asset_is_bundled(self) -> None:
        path = asset_dir() / "letobank-logo.png"
        self.assertTrue(path.is_file())
        self.assertGreater(path.stat().st_size, 1000)

    def test_icon_exposes_the_sizes_qt_requests(self) -> None:
        icon = build_app_icon()
        self.assertFalse(icon.isNull())
        sizes = {size.width() for size in icon.availableSizes()}
        self.assertTrue({16, 32, 48, 64, 128, 256}.issubset(sizes))

    def test_icon_keeps_transparent_corners(self) -> None:
        image = build_app_icon(256).pixmap(256, 256).toImage()
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(
            image.pixelColor(image.width() - 1, image.height() - 1).alpha(), 0
        )


if __name__ == "__main__":
    unittest.main()
