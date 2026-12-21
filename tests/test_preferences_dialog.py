"""PreferencesDialog uses the available screen height."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QFrame

from contapy.config import (
    edit_sound_choice,
    edit_sound_enabled,
    edit_sound_file,
    edit_sound_volume,
    remember_config_backup_dir,
)
from contapy.db import DataStore
from contapy.theme import apply_theme
from contapy.widgets.dialogs import PreferencesDialog


class PreferencesDialogSizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_dialog_uses_the_available_height(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "prefs.db", seed=False)
        self.addCleanup(store.close)
        dialog = PreferencesDialog(store)
        self.addCleanup(dialog.deleteLater)

        screen = dialog.screen()
        assert screen is not None
        available = screen.availableGeometry()
        self.assertLessEqual(dialog.height(), available.height())
        self.assertGreaterEqual(
            dialog.height(), available.height() - 64
        )
        self.assertLessEqual(dialog.width(), available.width())

    def test_file_chooser_can_switch_between_letobank_qt_and_portal(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "prefs.db", seed=False)
        self.addCleanup(store.close)
        dialog = PreferencesDialog(store)
        self.addCleanup(dialog.deleteLater)

        labels = [
            dialog.file_chooser_combo.itemText(index)
            for index in range(dialog.file_chooser_combo.count())
        ]
        self.assertIn("LetoBank chooser (superfile style)", labels)
        self.assertIn("Qt file dialog (reliable)", labels)
        self.assertIn("System portal (Folio on Omarchy)", labels)


    def test_preference_sections_are_separated_by_thin_dividers(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "prefs.db", seed=False)
        self.addCleanup(store.close)
        dialog = PreferencesDialog(store)
        self.addCleanup(dialog.deleteLater)
        dividers = dialog.findChildren(QFrame, "preferencesSeparator")
        self.assertEqual(len(dividers), 9)
        for divider in dividers:
            self.assertEqual(divider.height(), 1)
            self.assertEqual(divider.styleSheet(), "")
        from contapy.theme import C, stylesheet

        css = stylesheet()
        rule = css.split("QFrame#preferencesSeparator", 1)[1].split("}", 1)[0]
        self.assertIn(f"background: {C.BORDER};", rule)
        self.assertIn("border: none;", rule)

    def test_config_backup_folder_is_shown(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config_home = root / "config"
        backups = root / "backups"
        backups.mkdir()
        with mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": str(config_home)}
        ):
            remember_config_backup_dir(backups)
            store = DataStore(root / "prefs.db", seed=False)
            self.addCleanup(store.close)
            dialog = PreferencesDialog(store)
            self.addCleanup(dialog.deleteLater)
            self.assertEqual(
                dialog.config_backup_path_label.text(), str(backups)
            )


class PreferencesSoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_sound_controls_edit_preview_and_save(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        env = {"XDG_CONFIG_HOME": str(root / "config")}
        with mock.patch.dict(os.environ, env):
            store = DataStore(root / "prefs.db", seed=False)
            self.addCleanup(store.close)
            dialog = PreferencesDialog(store)
            self.addCleanup(dialog.deleteLater)

            self.assertTrue(dialog.sound_enabled_check.isChecked())
            self.assertEqual(dialog.sound_choice_combo.currentData(), "chime")
            self.assertEqual(dialog.sound_volume_spin.value(), 70)
            self.assertFalse(dialog.sound_path_edit.isEnabled())
            self.assertFalse(dialog.sound_choose_button.isEnabled())

            dialog.sound_choice_combo.setCurrentIndex(
                dialog.sound_choice_combo.findData("custom")
            )
            self.assertTrue(dialog.sound_path_edit.isEnabled())
            self.assertTrue(dialog.sound_choose_button.isEnabled())
            custom = root / "custom.ogg"
            custom.write_bytes(b"OggS")
            with mock.patch(
                "contapy.widgets.dialogs.choose_file",
                return_value=custom,
            ) as choose:
                dialog.sound_choose_button.click()
            choose.assert_called_once()
            self.assertEqual(dialog.sound_path_edit.text(), str(custom))

            dialog.sound_enabled_check.setChecked(False)
            dialog.sound_volume_spin.setValue(40)
            with mock.patch(
                "contapy.widgets.dialogs.play_sound"
            ) as preview:
                dialog.sound_test_button.click()
            preview.assert_called_once_with(
                choice="custom",
                volume=40,
                custom_path=str(custom),
                force=True,
            )

            dialog.accept()
            self.assertTrue(dialog.changed_sound)
            self.assertFalse(edit_sound_enabled())
            self.assertEqual(edit_sound_choice(), "custom")
            self.assertEqual(edit_sound_volume(), 40)
            self.assertEqual(edit_sound_file(), str(custom))


if __name__ == "__main__":
    unittest.main()
