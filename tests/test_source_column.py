"""Dedicated import source column on transactions."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from contapy.db import DataStore, _legacy_source_label
from contapy.models import Rule, Template, TransactionDraft
from contapy.widgets.ledger import HEADERS


class LegacySourceTagTests(unittest.TestCase):
    def test_known_source_tags_map_to_readable_labels(self) -> None:
        self.assertEqual(_legacy_source_label("srcAirbnb"), "Airbnb")
        self.assertEqual(_legacy_source_label("srcMercadoPago"), "Mercado Pago")
        self.assertEqual(_legacy_source_label("srcLetoBankGO"), "LetoBank GO")
        self.assertEqual(_legacy_source_label("srcCustom,"), "Custom")
        self.assertEqual(_legacy_source_label("coffee"), "")

    def test_ledger_has_a_source_column(self) -> None:
        self.assertIn("Source", HEADERS)


class SourceMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = DataStore(self.root / "source.db", seed=False)
        self.addCleanup(self.store.close)
        self.account = self.store.add_account("Checking", "Bank", 0)

    def test_legacy_source_tags_move_to_the_source_column_on_open(self) -> None:
        transaction_id = self.store.add_transaction(
            TransactionDraft(
                date="2026-02-14",
                account_id=self.account,
                payee="Imported",
                category_id=None,
                amount=-12.34,
                tags="coffee srcAirbnb",
            )
        )
        self.store.close()

        self.store = DataStore(self.root / "source.db", seed=False)
        self.addCleanup(self.store.close)
        row = self.store.transaction(transaction_id)
        self.assertEqual(row.tags, "coffee")
        self.assertEqual(row.source, "Airbnb")

    def test_existing_source_is_kept_when_old_tags_are_cleaned(self) -> None:
        transaction_id = self.store.add_transaction(
            TransactionDraft(
                date="2026-02-14",
                account_id=self.account,
                payee="Imported",
                category_id=None,
                amount=-12.34,
                tags="coffee srcAirbnb",
                source="Manual",
            )
        )
        self.store.close()

        self.store = DataStore(self.root / "source.db", seed=False)
        self.addCleanup(self.store.close)
        row = self.store.transaction(transaction_id)
        self.assertEqual(row.tags, "coffee")
        self.assertEqual(row.source, "Manual")


class SourceColumnTests(unittest.TestCase):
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
            source="CSV",
        )
        self.assertEqual((added, skipped, duplicates), (1, 0, 0))
        return self.store.ledger_rows(self.account)[0].id

    def test_import_sets_source_without_touching_tags(self) -> None:
        transaction_id = self.import_row()
        row = self.store.transaction(transaction_id)
        self.assertEqual(row.tags, "coffee")
        self.assertEqual(row.source, "CSV")

    def test_source_survives_transaction_edit(self) -> None:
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
        row = self.store.transaction(transaction_id)
        self.assertEqual(row.tags, "edited")
        self.assertEqual(row.source, "CSV")

    def test_source_survives_bulk_edit(self) -> None:
        transaction_id = self.import_row()
        self.store.update_transactions([transaction_id], tags="bulk")
        row = self.store.transaction(transaction_id)
        self.assertEqual(row.tags, "bulk")
        self.assertEqual(row.source, "CSV")

    def test_source_survives_template_overwrite(self) -> None:
        transaction_id = self.import_row()
        template = Template(
            name="Overwrite",
            tags="template",
            tags_mode="overwrite",
        )
        self.store.apply_template_to_transactions([transaction_id], template)
        row = self.store.transaction(transaction_id)
        self.assertEqual(row.tags, "template")
        self.assertEqual(row.source, "CSV")

    def test_source_survives_rule_overwrite(self) -> None:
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
        row = self.store.transaction(transaction_id)
        self.assertEqual(row.tags, "ruled")
        self.assertEqual(row.source, "CSV")

    def test_csv_round_trip_preserves_source(self) -> None:
        transaction_id = self.store.add_transaction(
            TransactionDraft(
                date="2026-02-14",
                account_id=self.account,
                payee="Airbnb guest",
                category_id=None,
                amount=120,
                tags="reservation",
                source="Airbnb",
            )
        )
        path = self.root / "export.csv"
        self.store.export_csv(path)

        second = DataStore(self.root / "roundtrip.db", seed=False)
        self.addCleanup(second.close)
        second.import_csv(path)
        imported = next(
            row
            for row in second.ledger_rows(second.accounts()[0].id)
            if row.payee == "Airbnb guest"
        )
        self.assertEqual(imported.tags, "reservation")
        self.assertEqual(imported.source, "Airbnb")
        self.assertEqual(
            self.store.transaction(transaction_id).source, "Airbnb"
        )

    def test_transfer_legs_keep_their_source(self) -> None:
        target = self.store.add_account("Savings", "Savings", 0)
        group = self.store.add_transfer(
            TransactionDraft(
                date="2026-02-14",
                account_id=self.account,
                payee="Move",
                category_id=None,
                amount=-100,
                tags="coffee",
                source="Airbnb",
            ),
            target,
        )
        for leg in self.store.transfer_legs(group):
            self.assertEqual(leg.tags, "coffee transfer")
            self.assertEqual(leg.source, "Airbnb")


if __name__ == "__main__":
    unittest.main()
