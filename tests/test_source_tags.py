"""Permanent src… tags on imported transactions."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from contapy.db import (
    DataStore,
    is_source_tag,
    source_tags_last,
    with_source_tag,
    with_source_tags,
    with_transfer_tag,
)
from contapy.models import Rule, Template, TransactionDraft


class SourceTagHelperTests(unittest.TestCase):
    def test_only_src_prefixed_tags_are_sources(self) -> None:
        self.assertTrue(is_source_tag("srcAirbnb"))
        self.assertTrue(is_source_tag("srcMercadoPago"))
        self.assertFalse(is_source_tag("airbnb"))
        self.assertFalse(is_source_tag("src"))

    def test_source_tags_cannot_be_replaced(self) -> None:
        self.assertEqual(
            with_source_tags("coffee srcAirbnb", "edited srcBooking"),
            "edited srcAirbnb",
        )

    def test_new_source_tags_survive_when_none_existed(self) -> None:
        self.assertEqual(
            with_source_tags("", "custom srcCustom"),
            "custom srcCustom",
        )

    def test_with_source_tag_replaces_the_marker(self) -> None:
        self.assertEqual(
            with_source_tag("coffee srcOld", "srcCSV"),
            "coffee srcCSV",
        )

    def test_source_tag_is_always_last(self) -> None:
        self.assertEqual(
            with_source_tags("coffee srcCSV", "work travel"),
            "work travel srcCSV",
        )
        self.assertEqual(
            source_tags_last("srcCSV coffee work"),
            "coffee work srcCSV",
        )
        self.assertEqual(
            source_tags_last("coffee srcCSV work srcAirbnb"),
            "coffee work srcCSV srcAirbnb",
        )

    def test_transfer_tag_stays_before_the_source_tag(self) -> None:
        self.assertEqual(
            with_transfer_tag("coffee srcCSV"),
            "coffee transfer srcCSV",
        )
        self.assertEqual(
            with_transfer_tag("coffee srcCSV transfer"),
            "coffee transfer srcCSV",
        )
        self.assertEqual(with_transfer_tag("srcCSV"), "transfer srcCSV")
        self.assertEqual(with_transfer_tag(""), "transfer")


class SourceTagStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = DataStore(self.root / "source.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 0)

    def import_row(self, tags: str = "coffee") -> int:
        source = self.root / "import.csv"
        source.write_text(
            "Date,Amount,Memo,Tags\n"
            f"2026-02-14,-12.34,Imported,{tags}\n",
            encoding="utf-8",
        )
        added, skipped, duplicates = self.store.import_csv(
            source,
            account_id=self.account,
            source_tag="srcCSV",
        )
        self.assertEqual((added, skipped, duplicates), (1, 0, 0))
        return self.store.ledger_rows(self.account)[0].id

    def test_import_adds_the_source_tag_to_every_row(self) -> None:
        transaction_id = self.import_row()
        row = self.store.transaction(transaction_id)
        self.assertEqual(row.tags, "coffee srcCSV")

    def test_existing_source_tags_are_moved_to_the_end_on_open(self) -> None:
        transaction_id = self.import_row()
        self.store.conn.execute(
            "UPDATE transactions SET tags=? WHERE id=?",
            ("srcCSV coffee", transaction_id),
        )
        self.store.conn.commit()
        self.store.close()

        self.store = DataStore(self.root / "source.db", seed=False)
        self.addCleanup(self.store.close)
        self.assertEqual(
            self.store.transaction(transaction_id).tags,
            "coffee srcCSV",
        )

    def test_manual_add_keeps_source_tags_last(self) -> None:
        transaction_id = self.store.add_transaction(
            TransactionDraft(
                date="2026-02-14",
                account_id=self.account,
                payee="Manual",
                category_id=None,
                amount=-1,
                tags="srcCSV coffee",
            )
        )
        self.assertEqual(
            self.store.transaction(transaction_id).tags,
            "coffee srcCSV",
        )

    def test_source_tag_survives_transaction_edit(self) -> None:
        transaction_id = self.import_row()
        row = self.store.transaction(transaction_id)
        draft = TransactionDraft(
            date=row.date,
            account_id=row.account_id,
            payee=row.payee,
            category_id=row.category_id,
            amount=row.amount,
            memo=row.memo,
            cleared=row.cleared,
            reconciled=row.reconciled,
            remind=row.remind,
            flagged=row.flagged,
            voided=row.voided,
            payment=row.payment,
            number=row.number,
            tags="edited",
        )
        self.store.update_transaction(transaction_id, draft)
        self.assertEqual(
            self.store.transaction(transaction_id).tags, "edited srcCSV"
        )

    def test_source_tag_survives_bulk_edit(self) -> None:
        transaction_id = self.import_row()
        self.store.update_transactions([transaction_id], tags="bulk")
        self.assertEqual(
            self.store.transaction(transaction_id).tags, "bulk srcCSV"
        )

    def test_source_tag_survives_template_overwrite(self) -> None:
        transaction_id = self.import_row()
        template = Template(
            name="Overwrite",
            tags="template",
            tags_mode="overwrite",
        )
        self.store.apply_template_to_transactions([transaction_id], template)
        self.assertEqual(
            self.store.transaction(transaction_id).tags,
            "template srcCSV",
        )

    def test_source_tag_survives_rule_overwrite(self) -> None:
        transaction_id = self.import_row()
        self.store.add_rule(
            Rule(
                name="Mark imported",
                search="Imported",
                assign_tags="ruled",
                tags_overwrite=True,
            )
        )
        changed = self.store.apply_rules_to_transactions([transaction_id])
        self.assertEqual(changed, [transaction_id])
        self.assertEqual(
            self.store.transaction(transaction_id).tags, "ruled srcCSV"
        )


if __name__ == "__main__":
    unittest.main()
