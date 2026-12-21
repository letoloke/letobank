"""PreferencesDialog uses the available screen height."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea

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


    def test_dialog_content_scrolls_with_wheel_and_keyboard(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "scroll.db", seed=False)
        self.addCleanup(store.close)
        dialog = PreferencesDialog(store)
        self.addCleanup(dialog.close)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()

        self.assertIsInstance(dialog.scroll, QScrollArea)
        self.assertIs(dialog.scroll.widget(), dialog.content)
        bar = dialog.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertFalse(bar.isVisible())

        viewport = dialog.scroll.viewport()
        pos = QPointF(viewport.rect().center())
        global_pos = QPointF(viewport.mapToGlobal(viewport.rect().center()))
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
        QApplication.sendEvent(viewport, wheel)
        self.app.processEvents()
        after_wheel = bar.value()
        self.assertGreater(after_wheel, 0)

        bar.setValue(0)
        dialog.scroll.setFocus()
        dialog.scroll.activateWindow()
        self.app.processEvents()
        QTest.keyClick(dialog.scroll, Qt.Key.Key_PageDown)
        self.app.processEvents()
        self.assertGreater(bar.value(), 0)

    def test_divider_token_defaults_to_cyan_and_can_be_themed(self) -> None:
        from contapy.omarchy import parse_colors, tokens_from_colors

        colors = parse_colors(
            'mode = "dark"\n'
            'background = "#101010"\n'
            'foreground = "#eeeeee"\n'
        )
        self.assertEqual(tokens_from_colors(colors)["DIVIDER"], "#4BCCD8")
        colors["divider"] = "#abcdef"
        self.assertEqual(tokens_from_colors(colors)["DIVIDER"], "#abcdef")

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
        self.assertEqual(C.DIVIDER.lower(), "#4bccd8")
        self.assertIn(f"background: {C.DIVIDER};", rule)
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
