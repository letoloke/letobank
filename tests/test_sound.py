"""Tests for transaction-edit sounds, configuration and data-store hooks."""

from __future__ import annotations

import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contapy import sound
from contapy.config import (
    edit_sound_enabled,
    edit_sound_file,
    edit_sound_volume,
    remember_edit_sound_choice,
    remember_edit_sound_enabled,
    remember_edit_sound_file,
    remember_edit_sound_volume,
)
from contapy.db import DataStore
from contapy.models import TransactionDraft


class SoundModuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"XDG_CONFIG_HOME": str(Path(self.tmp.name) / "config")}

    def test_built_in_presets_are_generated_as_valid_wavs(self) -> None:
        for choice in ("chime", "click", "bell", "soft"):
            path = sound.preset_sound_path(choice)
            self.assertTrue(path.is_file())
            self.assertGreater(path.stat().st_size, 500)
            with wave.open(str(path), "rb") as handle:
                self.assertEqual(handle.getnchannels(), 1)
                self.assertEqual(handle.getsampwidth(), 2)
                self.assertEqual(handle.getframerate(), sound.SAMPLE_RATE)
                self.assertGreater(handle.getnframes(), 100)

    def test_custom_sound_resolves_existing_file_and_falls_back(self) -> None:
        custom = Path(self.tmp.name) / "sound.wav"
        custom.write_bytes(b"RIFF")
        self.assertEqual(
            sound.resolve_sound_path("custom", str(custom)), custom
        )
        fallback = sound.resolve_sound_path(
            "custom", str(Path(self.tmp.name) / "missing.mp3")
        )
        self.assertEqual(fallback, sound.preset_sound_path("chime"))

    def test_play_sound_respects_enabled_volume_and_force(self) -> None:
        with mock.patch.dict(os.environ, self.env):
            remember_edit_sound_enabled(False)
            remember_edit_sound_choice("bell")
            remember_edit_sound_volume(40)
            self.assertFalse(edit_sound_enabled())
            with mock.patch.object(sound, "_play_file", return_value=True) as play:
                self.assertFalse(sound.play_sound())
                play.assert_not_called()
                self.assertTrue(sound.play_sound(force=True))
                play.assert_called_once_with(
                    sound.preset_sound_path("bell"), 40
                )

            custom = Path(self.tmp.name) / "alert.wav"
            custom.write_bytes(b"RIFF")
            with mock.patch.object(sound, "_play_file", return_value=True) as play:
                self.assertTrue(
                    sound.play_sound(
                        choice="custom",
                        custom_path=str(custom),
                        volume=15,
                        force=True,
                    )
                )
                play.assert_called_once_with(custom, 15)

    def test_transaction_sound_is_suppressed_in_offscreen_sessions(self) -> None:
        QApplication.instance() or QApplication([])
        self.assertFalse(sound.play_transaction_sound())


class TransactionChangeNotificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DataStore(Path(self.tmp.name) / "sound.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 0)
        self.category = self.store.add_category("Food", "expense")

    def draft(self, **overrides) -> TransactionDraft:
        values = dict(
            date="2026-12-01",
            account_id=self.account,
            payee="Shop",
            category_id=self.category,
            amount=-10,
        )
        values.update(overrides)
        return TransactionDraft(**values)

    def test_every_transaction_mutation_notifies_once(self) -> None:
        with mock.patch(
            "contapy.sound.play_transaction_sound"
        ) as notify:
            first = self.store.add_transaction(self.draft())
            self.assertEqual(notify.call_count, 1)

            self.store.update_transaction(first, self.draft(amount=-25))
            self.assertEqual(notify.call_count, 2)

            self.store.update_transactions([first], tags="lunch")
            self.assertEqual(notify.call_count, 3)

            self.store.update_transaction_flags([first], flagged=True)
            self.assertEqual(notify.call_count, 4)

            second = self.store.add_transaction(self.draft(amount=-30))
            self.assertEqual(notify.call_count, 5)

            self.store.add_transfer(self.draft(amount=50), self.account)
            self.assertEqual(notify.call_count, 6)

            # Batched downstream mutations still produce one cue per action.
            before = self.store.snapshot_transactions([first])
            self.store.delete_transaction(first)
            self.assertEqual(notify.call_count, 7)
            self.store.restore_transactions(before, [first])
            self.assertEqual(notify.call_count, 8)

            before_update = self.store.snapshot_transactions([second])
            # No transaction selected / nothing changed is silent.
            self.store.update_transaction_flags([])
            self.assertEqual(notify.call_count, 8)
            # A failed validation in ingest is silent.
            self.store.ingest_sync_transactions(
                [{"uuid": "bad", "date": "not-a-date"}]
            )
            self.assertEqual(notify.call_count, 8)

    def test_imports_and_rule_batches_play_once(self) -> None:
        self.store.add_rule(
            __import__("contapy.models", fromlist=["Rule"]).Rule(
                search="Shop", match_payee=True, assign_tags="batch"
            )
        )
        first = self.store.add_transaction(self.draft(), apply_rules=False)
        second = self.store.add_transaction(
            self.draft(amount=-20), apply_rules=False
        )
        csv_path = Path(self.tmp.name) / "rows.csv"
        csv_path.write_text(
            "date,amount,payee,memo\n"
            "2026-12-02,-12,Cafe,Morning\n"
            "2026-12-03,-13,Bakery,Bread\n",
            encoding="utf-8",
        )
        with mock.patch(
            "contapy.sound.play_transaction_sound"
        ) as notify:
            self.store.apply_rules_to_transactions([first, second])
            self.assertEqual(notify.call_count, 1)
            self.store.import_csv(csv_path, account_id=self.account)
            self.assertEqual(notify.call_count, 2)
            self.store.ingest_sync_transactions(
                [
                    {
                        "uuid": "phone-1",
                        "date": "2026-12-04",
                        "account": "Checking",
                        "payee": "Phone 1",
                        "amount": -5,
                    },
                    {
                        "uuid": "phone-2",
                        "date": "2026-12-04",
                        "account": "Checking",
                        "payee": "Phone 2",
                        "amount": -6,
                    },
                ]
            )
            self.assertEqual(notify.call_count, 3)

    def test_sound_hooks_ignore_internal_notify_suppression(self) -> None:
        first = self.store.add_transaction(self.draft())
        with mock.patch(
            "contapy.sound.play_transaction_sound"
        ) as notify:
            self.store.update_transaction(first, self.draft(amount=-50), _notify=False)
            notify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
