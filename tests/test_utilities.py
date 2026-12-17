"""Tests for the desktop utilities module: storage, math, alerts and UI."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contapy.db import DataStore
from contapy.models import (
    TransactionDraft,
    UtilityBill,
    UtilityMeter,
    UtilityReading,
)
from contapy.utilities import (
    consumption_between,
    reading_uses,
    utility_insights,
)
from contapy.widgets.utilities import UtilitiesWindow


def add_category(store: DataStore, name: str, kind: str = "expense") -> int:
    cur = store.conn.execute(
        "INSERT INTO categories(name, kind, color, sort_order) VALUES (?,?,?,0)",
        (name, kind, "#336699"),
    )
    store.conn.commit()
    return int(cur.lastrowid)


def add_account(store: DataStore, name: str = "Bank") -> int:
    cur = store.conn.execute(
        "INSERT INTO accounts(name, kind, opening, sort_order) VALUES (?,?,?,0)",
        (name, "Bank", 0),
    )
    store.conn.commit()
    return int(cur.lastrowid)


class UtilityMathTests(unittest.TestCase):
    def meter(self, kind: str = "Electricity", **kwargs) -> UtilityMeter:
        unit = "kWh" if kind == "Electricity" else "m³"
        values = dict(
            id=1,
            name="Home",
            kind=kind,
            unit=unit,
            cycle_days=30,
            multiplier=1.0,
        )
        values.update(kwargs)
        return UtilityMeter(**values)

    def reading(self, index: int, day: str, value: float) -> UtilityReading:
        return UtilityReading(
            id=index, meter_id=1, taken_on=day, value=value
        )

    def test_reading_uses_computes_period_consumption_and_days(self) -> None:
        meter = self.meter()
        readings = [
            self.reading(1, "2026-01-01", 100),
            self.reading(2, "2026-01-03", 104),
            self.reading(3, "2026-01-04", 107),
        ]
        uses = reading_uses(readings, meter)
        self.assertIsNone(uses[0].consumption)
        self.assertAlmostEqual(uses[1].consumption, 4)
        self.assertEqual(uses[1].days, 2)
        self.assertAlmostEqual(uses[1].daily, 2)
        self.assertAlmostEqual(uses[2].consumption, 3)
        self.assertEqual(uses[2].days, 1)

    def test_multiplier_scales_consumption(self) -> None:
        meter = self.meter(multiplier=10)
        uses = reading_uses(
            [
                self.reading(1, "2026-01-01", 10),
                self.reading(2, "2026-01-02", 12),
            ],
            meter,
        )
        self.assertAlmostEqual(uses[1].consumption, 20)

    def test_lower_reading_is_not_negative_consumption_and_alerts(self) -> None:
        meter = self.meter()
        readings = [
            self.reading(1, "2026-01-01", 500),
            self.reading(2, "2026-01-02", 498),
        ]
        insights = utility_insights(
            meter, readings, [], today=date(2026, 1, 2)
        )
        self.assertIsNone(insights.uses[1].consumption)
        self.assertEqual(insights.average_daily, 0.0)
        self.assertTrue(
            any("lower than the previous" in alert for alert in insights.alerts)
        )

    def test_water_leak_detection_needs_three_consecutive_short_days(self) -> None:
        meter = self.meter("Water")
        readings = [
            self.reading(1, "2026-01-01", 100),
            self.reading(2, "2026-01-02", 100.5),
            self.reading(3, "2026-01-03", 101.1),
            self.reading(4, "2026-01-04", 101.8),
        ]
        insights = utility_insights(
            meter, readings, [], today=date(2026, 1, 4)
        )
        self.assertTrue(
            any("Possible water leak" in alert for alert in insights.alerts)
        )
        # A gap longer than two days breaks the continuous-flow pattern.
        spread = [
            self.reading(1, "2026-01-01", 100),
            self.reading(2, "2026-01-05", 104),
            self.reading(3, "2026-01-06", 104.5),
            self.reading(4, "2026-01-07", 105.0),
        ]
        relaxed = utility_insights(
            meter, spread, [], today=date(2026, 1, 7)
        )
        self.assertFalse(
            any("Possible water leak" in alert for alert in relaxed.alerts)
        )

    def test_electricity_excess_compares_latest_daily_to_median(self) -> None:
        meter = self.meter()
        readings = [
            self.reading(1, "2026-01-01", 100),
            self.reading(2, "2026-01-02", 101),
            self.reading(3, "2026-01-03", 102),
            self.reading(4, "2026-01-04", 103),
            self.reading(5, "2026-01-05", 120),
        ]
        insights = utility_insights(
            meter, readings, [], today=date(2026, 1, 5)
        )
        self.assertTrue(
            any("High electricity use" in alert for alert in insights.alerts)
        )

    def test_estimate_uses_meter_rate_and_fixed_charge(self) -> None:
        meter = self.meter(
            unit_rate=2.5, fixed_charge=10.0, cycle_days=30
        )
        readings = [
            self.reading(1, "2026-01-01", 100),
            self.reading(2, "2026-01-03", 106),
        ]
        insights = utility_insights(
            meter, readings, [], today=date(2026, 1, 3)
        )
        self.assertAlmostEqual(insights.average_daily, 3.0)
        self.assertAlmostEqual(insights.estimated_usage, 90.0)
        self.assertAlmostEqual(insights.estimated_cost, 235.0)
        self.assertEqual(insights.rate_source, "meter rate")
        self.assertEqual(insights.estimated_end, date(2026, 2, 2))

    def test_estimate_can_derive_rate_from_latest_linked_bill(self) -> None:
        meter = self.meter(cycle_days=10)
        readings = [
            self.reading(1, "2026-01-01", 100),
            self.reading(2, "2026-01-02", 102),
        ]
        bills = [
            UtilityBill(
                id=1,
                meter_id=1,
                period_start="2025-12-01",
                period_end="2025-12-31",
                usage=50,
                bill_amount=200,
            )
        ]
        insights = utility_insights(
            meter, readings, bills, today=date(2026, 1, 2)
        )
        self.assertAlmostEqual(insights.rate, 4.0)
        self.assertEqual(insights.rate_source, "latest bill")
        self.assertAlmostEqual(insights.estimated_usage, 20.0)
        self.assertAlmostEqual(insights.estimated_cost, 80.0)

    def test_stale_reading_alert(self) -> None:
        meter = self.meter()
        readings = [self.reading(1, "2026-01-01", 100)]
        insights = utility_insights(
            meter, readings, [], today=date(2026, 1, 5)
        )
        self.assertTrue(
            any("No reading since" in alert for alert in insights.alerts)
        )

    def test_consumption_between_uses_baseline_before_period(self) -> None:
        meter = self.meter()
        readings = [
            self.reading(1, "2026-01-01", 100),
            self.reading(2, "2026-01-10", 130),
            self.reading(3, "2026-01-31", 190),
        ]
        usage = consumption_between(
            readings, meter, date(2026, 1, 5), date(2026, 1, 31)
        )
        self.assertAlmostEqual(usage, 90)
        # Period without readings returns zero rather than failing.
        self.assertEqual(
            consumption_between(
                readings, meter, date(2025, 12, 1), date(2025, 12, 15)
            ),
            0.0,
        )
        # A lower end reading is treated as rollover/error, not negative use.
        lower = [
            self.reading(1, "2026-01-01", 500),
            self.reading(2, "2026-01-31", 10),
        ]
        self.assertEqual(
            consumption_between(
                lower, meter, date(2026, 1, 1), date(2026, 1, 31)
            ),
            0.0,
        )


class UtilityStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DataStore(
            Path(self.tmp.name) / "utilities.db", seed=False
        )
        self.account_id = add_account(self.store)
        self.other_account_id = add_account(self.store, "Other")
        self.electricity = add_category(self.store, "Electricity")
        self.water = add_category(self.store, "Water")
        self.other = add_category(self.store, "Groceries")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_meter_crud_and_units(self) -> None:
        meter_id = self.store.add_utility_meter(
            "House power",
            "Electricity",
            property="Home",
            account_id=self.account_id,
            category_id=self.electricity,
            cycle_days=60,
            unit_rate=1.25,
            fixed_charge=8,
            meter_number="M-1",
            multiplier=2,
        )
        meter = self.store.utility_meter(meter_id)
        self.assertIsNotNone(meter)
        self.assertEqual(meter.kind, "Electricity")
        self.assertEqual(meter.unit, "kWh")
        self.assertEqual(meter.category_id, self.electricity)
        self.assertEqual(meter.account_name, "Bank")
        self.assertEqual(meter.category_name, "Electricity")
        self.assertEqual(meter.cycle_days, 60)
        self.assertAlmostEqual(meter.unit_rate, 1.25)
        self.assertAlmostEqual(meter.multiplier, 2)

        self.store.update_utility_meter(
            meter_id,
            "Garden water",
            "Water",
            account_id=self.account_id,
            category_id=self.water,
            cycle_days=30,
        )
        updated = self.store.utility_meter(meter_id)
        self.assertEqual(updated.kind, "Water")
        self.assertEqual(updated.unit, "m³")
        with self.assertRaises(ValueError):
            self.store.add_utility_meter("   ", "Water")
        self.store.delete_utility_meter(meter_id)
        self.assertIsNone(self.store.utility_meter(meter_id))

    def test_reading_upsert_same_date_and_validation(self) -> None:
        meter_id = self.store.add_utility_meter("Power", "Electricity")
        self.store.add_utility_reading(
            meter_id, "2026-01-01", 100.0, "first"
        )
        self.store.add_utility_reading(
            meter_id, "2026-01-01", 101.5, "corrected"
        )
        readings = self.store.utility_readings(meter_id)
        self.assertEqual(len(readings), 1)
        self.assertAlmostEqual(readings[0].value, 101.5)
        self.assertEqual(readings[0].note, "corrected")
        with self.assertRaises(ValueError):
            self.store.add_utility_reading(meter_id, "not-a-date", 1)

        other_id = self.store.add_utility_reading(
            meter_id, "2026-01-02", 103.0
        )
        with self.assertRaises(ValueError):
            self.store.update_utility_reading(
                other_id, "2026-01-01", 104.0
            )
        self.store.update_utility_reading(
            other_id, "2026-01-03", 104.0, "edited"
        )
        self.store.delete_utility_reading(other_id)
        self.assertEqual(len(self.store.utility_readings(meter_id)), 1)

    def _transaction(self, category_id: int, account_id: int | None = None) -> int:
        row_id = self.store.add_transaction(
            TransactionDraft(
                date="2026-01-31",
                account_id=account_id or self.account_id,
                payee="Power Co",
                category_id=category_id,
                amount=-250.0,
                memo="January power",
            )
        )
        self.assertIsNotNone(row_id)
        return int(row_id)

    def test_bill_link_is_one_to_one_category_matched_and_advisory(self) -> None:
        meter_id = self.store.add_utility_meter(
            "Power",
            "Electricity",
            account_id=self.account_id,
            category_id=self.electricity,
        )
        bill_tx = self._transaction(self.electricity)
        wrong_category = self._transaction(self.other)
        wrong_account = self._transaction(
            self.electricity, self.other_account_id
        )
        before = self.store.transaction(bill_tx)

        with self.assertRaises(ValueError):
            self.store.link_utility_bill(
                meter_id, wrong_category, "2026-01-01", "2026-01-31", 10
            )
        with self.assertRaises(ValueError):
            self.store.link_utility_bill(
                meter_id, wrong_account, "2026-01-01", "2026-01-31", 10
            )
        with self.assertRaises(ValueError):
            self.store.link_utility_bill(
                meter_id, bill_tx, "2026-02-01", "2026-01-31", 10
            )

        bill_id = self.store.link_utility_bill(
            meter_id, bill_tx, "2026-01-01", "2026-01-31", 123.45, "Jan"
        )
        bills = self.store.utility_bills(meter_id)
        self.assertEqual(len(bills), 1)
        self.assertEqual(bills[0].transaction_id, bill_tx)
        self.assertAlmostEqual(bills[0].bill_amount, 250.0)
        self.assertAlmostEqual(bills[0].usage, 123.45)
        self.assertEqual(bills[0].transaction_payee, "Power Co")

        after = self.store.transaction(bill_tx)
        self.assertAlmostEqual(after.amount, before.amount)
        self.assertEqual(after.category_id, before.category_id)

        # A transaction can only be linked to one bill, even from another meter.
        second_meter = self.store.add_utility_meter(
            "Power 2", "Electricity", category_id=self.electricity
        )
        with self.assertRaises(ValueError):
            self.store.link_utility_bill(
                second_meter, bill_tx, "2026-01-01", "2026-01-31", 1
            )
        # The transaction can no longer appear as unlinked but is still listed
        # as a utility-category candidate (the window filters linked ids).
        candidates = self.store.utility_category_transactions(meter_id)
        self.assertIn(bill_tx, [row.id for row in candidates])

        self.store.unlink_utility_bill(bill_id)
        self.assertEqual(self.store.utility_bills(meter_id), [])
        self.assertIsNotNone(self.store.transaction(bill_tx))

    def test_utility_category_transactions_exclude_voided_and_other_categories(
        self,
    ) -> None:
        meter_id = self.store.add_utility_meter(
            "Power", "Electricity", category_id=self.electricity
        )
        good = self._transaction(self.electricity)
        other = self._transaction(self.other)
        voided = self._transaction(self.electricity)
        self.store.conn.execute(
            "UPDATE transactions SET voided=1 WHERE id=?", (voided,)
        )
        self.store.conn.commit()
        ids = [
            row.id
            for row in self.store.utility_category_transactions(meter_id)
        ]
        self.assertIn(good, ids)
        self.assertNotIn(other, ids)
        self.assertNotIn(voided, ids)

    def test_v155_utility_tables_get_uuid_and_ocr_columns(self) -> None:
        path = Path(self.tmp.name) / "v155.db"
        store = DataStore(path, seed=False)
        meter_id = store.add_utility_meter("Legacy meter", "Electricity")
        store.add_utility_reading(meter_id, "2026-01-01", 100)
        store.close()
        # Recreate the v1.55 shape: utility rows without phone-sync columns.
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            DROP INDEX IF EXISTS idx_utility_meters_uuid;
            DROP INDEX IF EXISTS idx_utility_readings_uuid;
            ALTER TABLE utility_meters DROP COLUMN uuid;
            ALTER TABLE utility_readings DROP COLUMN uuid;
            ALTER TABLE utility_readings DROP COLUMN source;
            ALTER TABLE utility_readings DROP COLUMN ocr_text;
            ALTER TABLE utility_readings DROP COLUMN ocr_confidence;
            """
        )
        conn.commit()
        conn.close()

        migrated = DataStore(path, seed=False)
        try:
            meter = migrated.utility_meter(meter_id)
            self.assertTrue(meter.uuid)
            reading = migrated.utility_readings(meter_id)[0]
            self.assertTrue(reading.uuid)
            self.assertEqual(reading.source, "")
            self.assertIsNone(reading.ocr_confidence)
        finally:
            migrated.close()

    def test_old_database_gets_utility_tables_on_open(self) -> None:
        path = Path(self.tmp.name) / "old.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE accounts (id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'Bank',
                opening REAL NOT NULL DEFAULT 0,
                sort_order INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'expense',
                color TEXT NOT NULL DEFAULT '#888888',
                sort_order INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER NOT NULL, date TEXT NOT NULL,
                payee TEXT NOT NULL DEFAULT '', category_id INTEGER,
                amount REAL NOT NULL, memo TEXT NOT NULL DEFAULT '',
                cleared INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE scheduled (id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER NOT NULL, next_date TEXT NOT NULL,
                payee TEXT NOT NULL DEFAULT '', category_id INTEGER,
                amount REAL NOT NULL, memo TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'scheduled');
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            """
        )
        conn.commit()
        conn.close()
        migrated = DataStore(path, seed=False)
        try:
            tables = {
                row[0]
                for row in migrated.conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertTrue(
                {"utility_meters", "utility_readings", "utility_bills"}
                <= tables
            )
            meter_id = migrated.add_utility_meter(
                "Migrated", "Water", cycle_days=15
            )
            self.assertEqual(migrated.utility_meter(meter_id).unit, "m³")
        finally:
            migrated.close()


class UtilitiesWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_window_lists_meters_readings_alerts_and_estimate(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "ui.db", seed=False)
        self.addCleanup(store.close)
        account_id = add_account(store)
        category_id = add_category(store, "Electricity")
        meter_id = store.add_utility_meter(
            "Home power",
            "Electricity",
            account_id=account_id,
            category_id=category_id,
            cycle_days=30,
            unit_rate=2.0,
        )
        today = date.today()
        for offset, value in ((2, 100), (1, 102), (0, 104)):
            store.add_utility_reading(
                meter_id,
                (today - timedelta(days=offset)).isoformat(),
                value,
            )

        window = UtilitiesWindow(store)
        self.addCleanup(window.deleteLater)
        self.assertEqual(window.meter_table.rowCount(), 1)
        self.assertEqual(window.readings_table.rowCount(), 3)
        self.assertEqual(window.bills_table.rowCount(), 0)
        self.assertIn("Home power", window.meter_title.text())
        self.assertIn("Electricity", window.meter_details.text())
        self.assertIn("$", window.estimate_value.text())
        self.assertEqual(window.alert_value.text(), "0")

    def test_window_shows_water_leak_and_updates_on_reload(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "leak.db", seed=False)
        self.addCleanup(store.close)
        meter_id = store.add_utility_meter("Water", "Water", cycle_days=30)
        window = UtilitiesWindow(store)
        self.addCleanup(window.deleteLater)
        self.assertEqual(window.meter_table.rowCount(), 1)
        for index, value in enumerate((10, 10.5, 11.1, 11.8), start=1):
            store.add_utility_reading(
                meter_id, f"2026-01-0{index}", value
            )
        window.reload(select_meter_id=meter_id)
        self.assertEqual(window.readings_table.rowCount(), 4)
        self.assertGreater(int(window.alert_value.text()), 0)
        self.assertIn("Possible water leak", window.alerts_label.text())

    def test_main_window_menu_opens_utilities(self) -> None:
        from contapy.main_window import MainWindow

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DataStore(Path(tmp.name) / "main.db", seed=False)
        self.addCleanup(store.close)
        window = MainWindow(store)
        self.addCleanup(window.close)
        self.assertEqual(window.act_utilities.text(), "Utilities…")
        window.open_utilities()
        self.assertIsNotNone(window.utilities_window)
        self.assertTrue(window.utilities_window.isVisible())
        window.utilities_window.close()


if __name__ == "__main__":
    unittest.main()
