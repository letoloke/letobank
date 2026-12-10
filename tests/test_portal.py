"""Tests for the file chooser dispatch: LetoBank, portal and Qt."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from contapy.portal import (
    _should_use_letobank,
    _should_use_portal,
    choose_directory,
    choose_file,
    choose_files,
    save_file,
)


class FileChooserDispatchTests(unittest.TestCase):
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

    def test_letobank_is_selected_by_the_preference(self) -> None:
        with mock.patch(
            "contapy.portal.file_chooser_choice", return_value="letobank"
        ):
            self.assertTrue(_should_use_letobank())
        with mock.patch(
            "contapy.portal.file_chooser_choice", return_value="qt"
        ):
            self.assertFalse(_should_use_letobank())

    def test_choose_file_uses_the_letobank_chooser(self) -> None:
        chosen = Path("/tmp/chosen.db")
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=True
        ), mock.patch(
            "contapy.portal._letobank_choose", return_value=[chosen]
        ) as chooser:
            self.assertEqual(
                choose_file(None, "Choose", Path.home()), chosen
            )
            chooser.assert_called_once()

    def test_choose_file_passes_the_location_key_to_letobank(self) -> None:
        chosen = Path("/tmp/chosen.csv")
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=True
        ), mock.patch(
            "contapy.portal._letobank_choose", return_value=[chosen]
        ) as chooser:
            choose_file(
                None,
                "Choose",
                Path.home(),
                key="import.mercadopago",
            )
            self.assertEqual(
                chooser.call_args.kwargs["key"], "import.mercadopago"
            )

    def test_choose_directory_uses_the_letobank_chooser(self) -> None:
        chosen = Path("/tmp/backups")
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=True
        ), mock.patch(
            "contapy.portal._letobank_choose", return_value=[chosen]
        ) as chooser:
            self.assertEqual(
                choose_directory(
                    None,
                    "Choose folder",
                    Path.home(),
                    key="settings.config_backup",
                ),
                chosen,
            )
            self.assertTrue(chooser.call_args.kwargs["directory"])
            self.assertEqual(
                chooser.call_args.kwargs["key"],
                "settings.config_backup",
            )

    def test_qt_directory_fallback_remembers_the_folder(self) -> None:
        remembered = Path("/tmp/remembered")
        chosen = "/tmp/remembered/backups"
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=False
        ), mock.patch(
            "contapy.portal._should_use_portal", return_value=False
        ), mock.patch(
            "contapy.portal.last_chooser_location",
            return_value=remembered,
        ), mock.patch(
            "contapy.portal.remember_chooser_location"
        ) as remember, mock.patch(
            "contapy.portal.QFileDialog.getExistingDirectory",
            return_value=chosen,
        ) as qt:
            self.assertEqual(
                choose_directory(
                    None,
                    "Choose folder",
                    Path.home(),
                    key="settings.config_backup",
                ),
                Path(chosen),
            )
            self.assertEqual(qt.call_args.args[2], str(remembered))
            remember.assert_called_once_with(
                "settings.config_backup", Path(chosen)
            )

    def test_qt_fallback_uses_and_remembers_the_chooser_location(
        self,
    ) -> None:
        remembered = Path("/tmp/remembered")
        chosen = "/tmp/remembered/one.csv"
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=False
        ), mock.patch(
            "contapy.portal._should_use_portal", return_value=False
        ), mock.patch(
            "contapy.portal.last_chooser_location",
            return_value=remembered,
        ) as last, mock.patch(
            "contapy.portal.remember_chooser_location"
        ) as remember, mock.patch(
            "contapy.portal.QFileDialog.getOpenFileName",
            return_value=(chosen, ""),
        ) as qt:
            self.assertEqual(
                choose_file(
                    None,
                    "Choose",
                    Path.home(),
                    key="import.mercadopago",
                ),
                Path(chosen),
            )
            last.assert_called_once_with("import.mercadopago")
            self.assertEqual(qt.call_args.args[2], str(remembered))
            remember.assert_called_once_with(
                "import.mercadopago", Path(chosen)
            )

    def test_choose_file_uses_the_portal_when_available(self) -> None:
        chosen = Path("/tmp/chosen.db")
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=False
        ), mock.patch(
            "contapy.portal._should_use_portal", return_value=True
        ), mock.patch(
            "contapy.portal._portal_choose", return_value=[chosen]
        ) as portal:
            self.assertEqual(
                choose_file(None, "Choose", Path.home()), chosen
            )
            portal.assert_called_once()

    def test_choose_file_falls_back_to_qt(self) -> None:
        chosen = "/tmp/fallback.db"
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=False
        ), mock.patch(
            "contapy.portal._should_use_portal", return_value=False
        ), mock.patch(
            "contapy.portal.QFileDialog.getOpenFileName",
            return_value=(chosen, ""),
        ):
            self.assertEqual(
                choose_file(None, "Choose", Path.home()), Path(chosen)
            )

    def test_choose_files_uses_the_letobank_chooser(self) -> None:
        chosen = [Path("/tmp/one.csv"), Path("/tmp/two.csv")]
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=True
        ), mock.patch(
            "contapy.portal._letobank_choose", return_value=chosen
        ) as chooser:
            self.assertEqual(
                choose_files(None, "Choose", Path.home()), chosen
            )
            chooser.assert_called_once()
            self.assertTrue(chooser.call_args.kwargs["multiple"])

    def test_choose_files_uses_the_portal_when_available(self) -> None:
        chosen = [Path("/tmp/one.csv"), Path("/tmp/two.csv")]
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=False
        ), mock.patch(
            "contapy.portal._should_use_portal", return_value=True
        ), mock.patch(
            "contapy.portal._portal_choose", return_value=chosen
        ) as portal:
            self.assertEqual(
                choose_files(None, "Choose", Path.home()), chosen
            )
            portal.assert_called_once()

    def test_save_file_uses_the_letobank_chooser_and_adds_a_suffix(
        self,
    ) -> None:
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=True
        ), mock.patch(
            "contapy.portal._letobank_choose",
            return_value=[Path("/tmp/export")],
        ) as chooser:
            self.assertEqual(
                save_file(
                    None,
                    "Save",
                    "export.csv",
                    default_suffix=".csv",
                ),
                Path("/tmp/export.csv"),
            )
            self.assertTrue(chooser.call_args.kwargs["save"])

    def test_save_file_uses_the_portal_and_adds_a_suffix(self) -> None:
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=False
        ), mock.patch(
            "contapy.portal._should_use_portal", return_value=True
        ), mock.patch(
            "contapy.portal._portal_choose",
            return_value=[Path("/tmp/export")],
        ):
            self.assertEqual(
                save_file(
                    None,
                    "Save",
                    "export.csv",
                    default_suffix=".csv",
                ),
                Path("/tmp/export.csv"),
            )

    def test_save_file_falls_back_and_adds_a_suffix(self) -> None:
        with mock.patch(
            "contapy.portal._should_use_letobank", return_value=False
        ), mock.patch(
            "contapy.portal._should_use_portal", return_value=False
        ), mock.patch(
            "contapy.portal.QFileDialog.getSaveFileName",
            return_value=("/tmp/export", ""),
        ):
            self.assertEqual(
                save_file(
                    None,
                    "Save",
                    "export.csv",
                    default_suffix=".csv",
                ),
                Path("/tmp/export.csv"),
            )


if __name__ == "__main__":
    unittest.main()
