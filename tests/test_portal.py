"""Tests for the portal file chooser dispatch and fallback."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from contapy.portal import _should_use_portal, choose_file


class PortalChooserTests(unittest.TestCase):
    def test_offscreen_skips_the_portal(self) -> None:
        with mock.patch.dict(
            os.environ, {"QT_QPA_PLATFORM": "offscreen"}, clear=False
        ):
            self.assertFalse(_should_use_portal())

    def test_no_portal_override_skips_the_portal(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"LETOBANK_NO_PORTAL": "1", "QT_QPA_PLATFORM": "wayland"},
            clear=False,
        ):
            self.assertFalse(_should_use_portal())

    def test_choose_file_uses_the_portal_when_available(self) -> None:
        chosen = Path("/tmp/chosen.db")
        with mock.patch(
            "contapy.portal._should_use_portal", return_value=True
        ), mock.patch(
            "contapy.portal._portal_open_file", return_value=chosen
        ) as portal:
            self.assertEqual(
                choose_file(None, "Choose", Path.home()), chosen
            )
            portal.assert_called_once()

    def test_choose_file_falls_back_to_qt(self) -> None:
        chosen = "/tmp/fallback.db"
        with mock.patch(
            "contapy.portal._should_use_portal", return_value=False
        ), mock.patch(
            "contapy.portal.QFileDialog.getOpenFileName",
            return_value=(chosen, ""),
        ):
            self.assertEqual(
                choose_file(None, "Choose", Path.home()), Path(chosen)
            )


if __name__ == "__main__":
    unittest.main()
