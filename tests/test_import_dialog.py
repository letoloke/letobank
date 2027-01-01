"""Headless tests for the per-row import selection."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QTableWidgetSelectionRange,
)

from contapy.db import DataStore
from contapy.models import Rule, TransactionDraft
from contapy.theme import apply_theme
from contapy.widgets.import_dialog import CsvImportDialog


class ImportDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.store = DataStore(self.folder / "test.db")
        self.account = self.store.accounts()[0]

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def write_csv(self, name: str, rows: list[str]) -> Path:
        path = self.folder / name
        path.write_text(
            "Fecha,Importe,Memo,Beneficiario\n" + "\n".join(rows) + "\n",
            encoding="utf-8",
        )
        return path

    def dialog(self, path: Path) -> CsvImportDialog:
        return CsvImportDialog(
            self.store,
            self.store.accounts(),
            path,
            self.account.id,
        )

    def test_target_account_banner_shows_account_and_kind(self) -> None:
        account_id = self.store.add_account("Card", "Credit card", 0)
        target = self.write_csv("banner.csv", ["2031-01-01,10,Shop,Coffee"])
        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            target,
            account_id,
        )
        self.assertEqual(dialog.account_label.text(), "IMPORTING INTO ACCOUNT")
        self.assertEqual(dialog.account_combo.currentText(), "Card")
        self.assertEqual(dialog.account_kind_label.text(), "· Credit card")
        self.assertGreaterEqual(dialog.account_combo.minimumHeight(), 38)
        dialog.deleteLater()

    def test_only_required_mapping_fields_are_visible(self) -> None:
        target = self.write_csv("mapping.csv", ["2031-01-01,10,Coffee,Shop"])
        dialog = self.dialog(target)
        self.addCleanup(dialog.deleteLater)

        for field in ("date", "amount", "memo"):
            self.assertFalse(dialog.mapping_cells[field].isHidden(), field)
            self.assertFalse(dialog.field_combos[field].isHidden(), field)
        for field in (
            "payee",
            "payment",
            "number",
            "category",
            "tags",
            "source",
            "account",
            "status",
            "cleared",
            "reconciled",
            "remind",
            "flagged",
            "voided",
        ):
            self.assertTrue(dialog.mapping_cells[field].isHidden(), field)
            self.assertTrue(dialog.field_combos[field].isHidden(), field)
        self.assertFalse(dialog.unmapped_toggle.isHidden())
        self.assertEqual(dialog.unmapped_toggle.text(), "Show optional fields")
        # Hidden optional mappings still take part in the import plan.
        self.assertEqual(dialog.current_mapping()["payee"], "Beneficiario")

    def test_date_amount_and_memo_share_one_mapping_row(self) -> None:
        target = self.write_csv("same-row.csv", ["2031-01-01,10,Coffee,Shop"])
        dialog = self.dialog(target)
        self.addCleanup(dialog.close)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()

        date_cell = dialog.mapping_cells["date"]
        amount_cell = dialog.mapping_cells["amount"]
        memo_cell = dialog.mapping_cells["memo"]
        self.assertEqual(date_cell.geometry().center().y(), amount_cell.geometry().center().y())
        self.assertEqual(date_cell.geometry().center().y(), memo_cell.geometry().center().y())
        self.assertLess(
            date_cell.geometry().center().x(), amount_cell.geometry().center().x()
        )
        self.assertLess(
            amount_cell.geometry().center().x(), memo_cell.geometry().center().x()
        )

        dialog.unmapped_toggle.click()
        self.app.processEvents()
        self.assertGreater(
            dialog.mapping_cells["payee"].geometry().center().y(),
            date_cell.geometry().center().y(),
        )

    def test_toggle_reveals_and_rehides_optional_fields(self) -> None:
        target = self.write_csv("toggle.csv", ["2031-01-01,10,Coffee,Shop"])
        dialog = self.dialog(target)
        self.addCleanup(dialog.deleteLater)

        dialog.unmapped_toggle.click()
        self.assertTrue(dialog._show_unmapped)
        self.assertFalse(dialog.mapping_cells["payee"].isHidden())
        self.assertFalse(dialog.mapping_cells["category"].isHidden())
        self.assertFalse(dialog.field_combos["category"].isHidden())
        self.assertEqual(dialog.unmapped_toggle.text(), "Hide optional fields")

        combo = dialog.field_combos["category"]
        combo.setCurrentIndex(combo.findData("Memo"))
        self.assertEqual(dialog.current_mapping()["category"], "Memo")
        self.assertFalse(dialog.mapping_cells["category"].isHidden())

        dialog.unmapped_toggle.click()
        self.assertFalse(dialog._show_unmapped)
        self.assertTrue(dialog.mapping_cells["payee"].isHidden())
        self.assertTrue(dialog.mapping_cells["category"].isHidden())
        self.assertTrue(dialog.mapping_cells["tags"].isHidden())
        self.assertFalse(dialog.mapping_cells["memo"].isHidden())

        dialog.unmapped_toggle.click()
        self.assertFalse(dialog.mapping_cells["category"].isHidden())
        combo.setCurrentIndex(combo.findData(""))
        self.assertEqual(dialog.current_mapping().get("category"), None)

    def test_unmapped_required_fields_stay_visible(self) -> None:
        path = self.folder / "unknown-headers.csv"
        path.write_text("Foo,Bar\n2031-01-01,10\n", encoding="utf-8")
        dialog = self.dialog(path)
        self.addCleanup(dialog.deleteLater)

        self.assertFalse(dialog.mapping_cells["date"].isHidden())
        self.assertFalse(dialog.mapping_cells["amount"].isHidden())
        self.assertFalse(dialog.mapping_cells["memo"].isHidden())
        self.assertTrue(dialog.mapping_cells["payee"].isHidden())
        self.assertFalse(dialog.unmapped_toggle.isHidden())

        combo = dialog.field_combos["date"]
        combo.setCurrentIndex(combo.findData("Foo"))
        self.assertEqual(dialog.current_mapping()["date"], "Foo")

    def test_memo_is_required_for_mapping_and_import(self) -> None:
        path = self.folder / "no-memo.csv"
        path.write_text(
            "Fecha,Importe,Beneficiario\n2031-01-01,10,Shop\n",
            encoding="utf-8",
        )
        dialog = self.dialog(path)
        self.addCleanup(dialog.deleteLater)

        self.assertEqual(dialog.plan.missing_required, ["memo"])
        self.assertFalse(dialog.mapping_cells["memo"].isHidden())
        self.assertTrue(dialog.mapping_cells["payee"].isHidden())
        self.assertFalse(dialog.import_button.isEnabled())
        self.assertIn("Date, Amount and Memo", dialog.status_label.text())

        with self.assertRaises(ValueError) as caught:
            self.store.import_csv(path, account_id=self.account.id)
        self.assertIn("memo", str(caught.exception).lower())

        combo = dialog.field_combos["memo"]
        combo.setCurrentIndex(combo.findData("Beneficiario"))
        self.assertEqual(dialog.current_mapping()["memo"], "Beneficiario")
        self.assertNotIn("memo", dialog.plan.missing_required)

    def test_multiple_documents_use_the_supplied_heading(self) -> None:
        from contapy.csv_io import combine_csv_documents

        first = self.write_csv("first.csv", ["2031-01-01,10,One,"])
        second = self.write_csv("second.csv", ["2031-01-02,20,Two,"])
        combined = self.folder / "combined.csv"
        combine_csv_documents([first, second], combined)

        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            combined,
            self.account.id,
            display_name="first.csv + second.csv",
            source_paths=[first, second],
        )

        labels = [label.text() for label in dialog.findChildren(QLabel)]
        self.assertIn("first.csv + second.csv", labels)
        self.assertEqual(dialog.source_paths, [first, second])
        self.assertEqual(dialog.preview.rowCount(), 2)
        dialog.deleteLater()

    def test_duplicates_start_unchecked_and_can_be_selected(self) -> None:
        seed = self.write_csv("seed.csv", ["2031-01-01,10,Existing payment,"])
        self.store.import_csv(seed, account_id=self.account.id)
        target = self.write_csv(
            "target.csv",
            [
                "2031-01-01,10,Existing payment,",
                "2031-01-02,20,Fresh payment,Guest",
            ],
        )
        dialog = self.dialog(target)

        duplicate = dialog.preview.item(0, 0)
        fresh = dialog.preview.item(1, 0)
        self.assertEqual(duplicate.checkState(), Qt.CheckState.Unchecked)
        self.assertEqual(fresh.checkState(), Qt.CheckState.Checked)
        self.assertEqual(dialog.skip_row_indexes(), {0})
        self.assertIn("1 duplicate(s) not selected", dialog.status_label.text())

        duplicate.setCheckState(Qt.CheckState.Checked)
        self.assertEqual(dialog.skip_row_indexes(), set())
        self.assertIn("1 duplicate(s) included", dialog.status_label.text())

        for row in range(dialog.preview.rowCount()):
            dialog.preview.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual(dialog.skip_row_indexes(), {0, 1})
        self.assertFalse(dialog.import_button.isEnabled())
        dialog.deleteLater()

    def test_duplicate_detection_ignores_leading_zeros_in_memo(self) -> None:
        seed = self.write_csv(
            "leading-zero-seed.csv",
            ["2031-01-01,10,PAGO INTERBANCARIO AUT 0034798,"],
        )
        self.store.import_csv(seed, account_id=self.account.id)
        target = self.write_csv(
            "leading-zero-target.csv",
            ["2031-01-01,10,PAGO INTERBANCARIO AUT 34798,"],
        )
        dialog = self.dialog(target)

        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertEqual(dialog.skip_row_indexes(), {0})
        self.assertIn("1 duplicate(s) not selected", dialog.status_label.text())
        dialog.deleteLater()

    def test_wrapped_bank_memo_matches_as_duplicate(self) -> None:
        account_id = self.store.add_account("Wrapped bank", "Bank", 0)
        seed = self.write_csv(
            "wrapped-seed.csv",
            ["2031-05-01,-100,MERCADOPAGO *PAMAR MAG 2105031W3,"],
        )
        self.store.import_csv(seed, account_id=account_id)
        same_day = self.write_csv(
            "wrapped-same.csv",
            [
                "2031-05-01,-100,"
                "0000000000082123 MERCADOPAGO *PAMAR MAG 2105031W3 AUT. 1641516,"
            ],
        )
        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            same_day,
            account_id,
        )
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertEqual(dialog.skip_row_indexes(), {0})
        dialog.deleteLater()

        later_day = self.write_csv(
            "wrapped-later.csv",
            [
                "2031-05-04,-100,"
                "0000000000082123 MERCADOPAGO *PAMAR MAG 2105031W3 AUT. 1641516,"
            ],
        )
        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            later_day,
            account_id,
        )
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Checked
        )
        dialog.deleteLater()

        self.store.update_account(
            account_id, "Wrapped bank", "Bank", 0, True, 7
        )
        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            later_day,
            account_id,
        )
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        dialog.deleteLater()

    def test_account_duplicate_window_uses_the_chosen_days(self) -> None:
        account_id = self.store.add_account(
            "Window bank", "Bank", 0, True, 7
        )
        seed = self.write_csv(
            "window-seed.csv", ["2031-01-01,10,Same memo,"]
        )
        self.store.import_csv(seed, account_id=account_id)

        target = self.write_csv(
            "window-target.csv", ["2031-01-04,10,Same memo,"]
        )
        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            target,
            account_id,
        )
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertEqual(dialog.skip_row_indexes(), {0})
        dialog.deleteLater()

        late = self.write_csv(
            "window-late.csv", ["2031-01-09,10,Same memo,"]
        )
        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            late,
            account_id,
        )
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Checked
        )
        dialog.deleteLater()

    def test_account_without_the_window_keeps_exact_date_detection(self) -> None:
        account_id = self.store.add_account(
            "Exact bank", "Bank", 0, False, 7
        )
        seed = self.write_csv(
            "exact-seed.csv", ["2031-02-01,10,Exact memo,"]
        )
        self.store.import_csv(seed, account_id=account_id)
        target = self.write_csv(
            "exact-target.csv", ["2031-02-04,10,Exact memo,"]
        )
        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            target,
            account_id,
        )
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Checked
        )
        dialog.deleteLater()

    def test_multiple_rows_can_be_unchecked_at_once(self) -> None:
        target = self.write_csv(
            "bulk.csv",
            [
                "2031-01-01,10,One,",
                "2031-01-02,20,Two,",
                "2031-01-03,30,Three,",
                "2031-01-04,40,Four,",
            ],
        )
        dialog = self.dialog(target)
        self.assertFalse(dialog.uncheck_button.isEnabled())

        dialog.preview.setRangeSelected(
            QTableWidgetSelectionRange(0, 0, 2, 6), True
        )
        self.assertTrue(dialog.uncheck_button.isEnabled())
        dialog._uncheck_selected()

        states = [
            dialog.preview.item(row, 0).checkState()
            for row in range(dialog.preview.rowCount())
        ]
        self.assertEqual(
            states,
            [
                Qt.CheckState.Unchecked,
                Qt.CheckState.Unchecked,
                Qt.CheckState.Unchecked,
                Qt.CheckState.Checked,
            ],
        )
        self.assertEqual(dialog.skip_row_indexes(), {0, 1, 2})
        self.assertTrue(dialog.import_button.isEnabled())
        self.assertIn("1 of 4 row(s) selected", dialog.status_label.text())
        dialog.deleteLater()

    def test_space_toggles_selected_rows(self) -> None:
        target = self.write_csv(
            "space.csv",
            [
                "2031-01-01,10,One,",
                "2031-01-02,20,Two,",
                "2031-01-03,30,Three,",
            ],
        )
        dialog = self.dialog(target)
        dialog.preview.setRangeSelected(
            QTableWidgetSelectionRange(0, 0, 1, 6), True
        )

        QTest.keyClick(dialog.preview, Qt.Key.Key_Space)

        self.assertEqual(
            [
                dialog.preview.item(row, 0).checkState()
                for row in range(2)
            ],
            [Qt.CheckState.Unchecked, Qt.CheckState.Unchecked],
        )
        self.assertEqual(
            dialog.preview.item(2, 0).checkState(), Qt.CheckState.Checked
        )

        QTest.keyClick(dialog.preview, Qt.Key.Key_Space)
        self.assertEqual(
            [
                dialog.preview.item(row, 0).checkState()
                for row in range(2)
            ],
            [Qt.CheckState.Checked, Qt.CheckState.Checked],
        )
        dialog.deleteLater()

    def test_voided_transactions_are_still_detected_as_duplicates(self) -> None:
        seed = self.write_csv(
            "voided-seed.csv",
            ["2031-01-01,-10,Voided payment,Cafe"],
        )
        self.store.import_csv(seed, account_id=self.account.id)
        transaction = self.store.ledger_rows(self.account.id)[0]
        self.store.update_transaction_flags([transaction.id], voided=True)

        target = self.write_csv(
            "voided-target.csv",
            ["2031-01-01,-10,Voided payment,Cafe"],
        )
        dialog = self.dialog(target)

        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertEqual(dialog.skip_row_indexes(), {0})
        self.assertIn("1 duplicate(s) not selected", dialog.status_label.text())
        dialog.deleteLater()

    def test_small_amount_same_memo_is_duplicate_despite_date_or_cents(self) -> None:
        seed = self.write_csv(
            "small-seed.csv",
            ["2031-01-01,-0.05,Tiny adjustment,Cafe"],
        )
        self.store.import_csv(seed, account_id=self.account.id)
        target = self.write_csv(
            "small-target.csv",
            [
                "2031-02-01,-0.04,Tiny adjustment,Cafe",
                "2031-02-01,-0.06,Tiny adjustment,Cafe",
                "2031-02-01,-0.01,Another adjustment,Cafe",
            ],
        )
        dialog = self.dialog(target)
        self.addCleanup(dialog.deleteLater)

        self.assertEqual(dialog.preview.item(0, 6).text(), "Duplicate")
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertNotEqual(dialog.preview.item(1, 6).text(), "Duplicate")
        self.assertEqual(
            dialog.preview.item(1, 0).checkState(), Qt.CheckState.Checked
        )
        self.assertNotEqual(dialog.preview.item(2, 6).text(), "Duplicate")
        self.assertEqual(dialog.skip_row_indexes(), {0})

    def test_same_memo_date_and_amount_within_cents_is_duplicate(self) -> None:
        memo = (
            "HM34DTDPXP - Antillas-Ballena - Reservación - Mar Pena Torres"
        )
        seed = self.write_csv(
            "rounding-seed.csv",
            [f"2031-11-30,-5259.99,{memo},Mar Pena Torres"],
        )
        self.store.import_csv(seed, account_id=self.account.id)
        target = self.write_csv(
            "rounding-target.csv",
            [
                f"2031-11-30,-5260.89,{memo},Mar Pena Torres",
                f"2031-11-30,-5260.90,{memo},Mar Pena Torres",
                f"2031-12-01,-5260.00,{memo},Mar Pena Torres",
            ],
        )
        dialog = self.dialog(target)
        self.addCleanup(dialog.deleteLater)

        self.assertEqual(dialog.preview.item(0, 6).text(), "Duplicate")
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertNotEqual(dialog.preview.item(1, 6).text(), "Duplicate")
        self.assertEqual(
            dialog.preview.item(1, 0).checkState(), Qt.CheckState.Checked
        )
        self.assertNotEqual(dialog.preview.item(2, 6).text(), "Duplicate")
        self.assertEqual(dialog.skip_row_indexes(), {0})

    def test_repeated_identical_rows_within_one_import_are_all_valid(self) -> None:
        target = self.write_csv(
            "repeated-valid.csv",
            [
                "2031-12-29,-359.10,AMAZON ANE 140618P37,Amazon",
                "2031-12-29,-679.98,AMAZON ANE 140618P37,Amazon",
                "2031-12-29,2830.05,DEP P/DEVOL MERCANCI,Bank",
                "2031-12-29,2830.05,DEP P/DEVOL MERCANCI,Bank",
                "2031-12-29,2830.05,DEP P/DEVOL MERCANCI,Bank",
                "2031-12-29,2830.05,DEP P/DEVOL MERCANCI,Bank",
            ],
        )
        dialog = self.dialog(target)
        self.addCleanup(dialog.deleteLater)

        for row in range(6):
            self.assertNotEqual(
                dialog.preview.item(row, 6).text(), "Duplicate", row
            )
            self.assertEqual(
                dialog.preview.item(row, 0).checkState(),
                Qt.CheckState.Checked,
                row,
            )
        self.assertEqual(dialog.skip_row_indexes(), set())

    def test_repeated_small_amount_rows_within_one_import_are_all_valid(self) -> None:
        target = self.write_csv(
            "small-batch.csv",
            [
                "2031-03-01,-0.03,Tiny fee,Cafe",
                "2031-03-01,-0.03,Tiny fee,Cafe",
                "2031-03-05,-0.02,Tiny fee,Cafe",
            ],
        )
        dialog = self.dialog(target)
        self.addCleanup(dialog.deleteLater)

        for row in range(3):
            self.assertNotEqual(
                dialog.preview.item(row, 6).text(), "Duplicate", row
            )
            self.assertEqual(
                dialog.preview.item(row, 0).checkState(),
                Qt.CheckState.Checked,
                row,
            )
        self.assertEqual(dialog.skip_row_indexes(), set())

    def test_repeated_rows_consume_existing_matches_one_for_one(self) -> None:
        deposit = "2031-12-29,2830.05,DEP P/DEVOL MERCANCI,Bank"
        seed = self.write_csv("repeat-seed.csv", [deposit, deposit])
        self.store.import_csv(seed, account_id=self.account.id)
        target = self.write_csv(
            "repeat-target.csv",
            [deposit, deposit, deposit, deposit],
        )
        dialog = self.dialog(target)
        self.addCleanup(dialog.deleteLater)

        self.assertEqual(
            [
                dialog.preview.item(row, 0).checkState()
                for row in range(4)
            ],
            [
                Qt.CheckState.Unchecked,
                Qt.CheckState.Unchecked,
                Qt.CheckState.Checked,
                Qt.CheckState.Checked,
            ],
        )
        self.assertEqual(
            [
                dialog.preview.item(row, 6).text()
                for row in range(4)
            ],
            ["Duplicate", "Duplicate", "", ""],
        )
        self.assertEqual(dialog.skip_row_indexes(), {0, 1})

    def test_rule_rewritten_payee_still_detects_duplicate(self) -> None:
        self.store.add_rule(
            Rule(
                name="Pool payment",
                search="ALMA ROSA MARTINEZ FITZ",
                match_memo=False,
                match_payee=True,
                case_sensitive=True,
                assign_payee="miguel",
                payee_overwrite=True,
            )
        )
        seed = self.write_csv(
            "rule-seed.csv",
            ["2026-12-16,-1700,,ALMA ROSA MARTINEZ FITZ"],
        )
        self.store.import_csv(
            seed,
            account_id=self.account.id,
            apply_rules=True,
            source="Banamex",
        )
        stored_id = self.store.conn.execute(
            "SELECT MAX(id) FROM transactions"
        ).fetchone()[0]
        stored = self.store.transaction(int(stored_id))
        self.assertEqual(stored.payee, "miguel")
        self.assertEqual(stored.memo, "")

        target = self.write_csv(
            "rule-target.csv",
            ["2026-12-16,-1700,,ALMA ROSA MARTINEZ FITZ"],
        )
        dialog = self.dialog(target)
        self.assertEqual(dialog.preview.item(0, 6).text(), "Duplicate")
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertEqual(dialog.skip_row_indexes(), {0})
        dialog.deleteLater()

        # With rules disabled the preview mirrors what would be stored
        # (raw payee), so it no longer matches the rewritten existing row.
        dialog = self.dialog(target)
        dialog.rules_check.setChecked(False)
        self.assertNotEqual(
            dialog.preview.item(0, 6).text(), "Duplicate"
        )
        dialog.deleteLater()

    def test_unreadable_rows_are_not_marked_as_skipped(self) -> None:
        target = self.write_csv(
            "target.csv",
            [
                "not-a-date,10,Bad date,",
                "2031-02-01,20,Good row,",
            ],
        )
        dialog = self.dialog(target)

        self.assertEqual(dialog.preview.rowCount(), 1)
        self.assertEqual(dialog.skip_row_indexes(), set())
        self.assertIn("1 unreadable row(s)", dialog.status_label.text())
        dialog.deleteLater()

    def test_preview_sorts_by_amount_and_keeps_selection(self) -> None:
        target = self.write_csv(
            "sort.csv",
            [
                "2031-01-01,-10,Small,",
                "2031-01-02,300,Large,",
                "2031-01-03,50,Medium,",
            ],
        )
        dialog = self.dialog(target)
        dialog.preview.item(1, 0).setCheckState(Qt.CheckState.Unchecked)

        dialog._header_clicked(4)
        self.assertEqual(
            [
                dialog.preview.item(row, 3).text()
                for row in range(dialog.preview.rowCount())
            ],
            ["Large", "Medium", "Small"],
        )
        self.assertEqual(dialog.skip_row_indexes(), {1})

        dialog._header_clicked(4)
        self.assertEqual(
            [
                dialog.preview.item(row, 3).text()
                for row in range(dialog.preview.rowCount())
            ],
            ["Small", "Medium", "Large"],
        )
        self.assertEqual(dialog.skip_row_indexes(), {1})
        dialog.deleteLater()

    def test_preview_sorts_dates_chronologically(self) -> None:
        target = self.write_csv(
            "dates.csv",
            [
                "2031-01-01,10,Oldest,",
                "2031-03-01,20,Newest,",
                "2031-02-01,30,Middle,",
            ],
        )
        dialog = self.dialog(target)
        dialog._header_clicked(1)
        self.assertEqual(
            [
                dialog.preview.item(row, 3).text()
                for row in range(dialog.preview.rowCount())
            ],
            ["Newest", "Middle", "Oldest"],
        )
        dialog.deleteLater()

    def test_memo_as_payee_is_off_by_default(self) -> None:
        target = self.write_csv(
            "memo.csv", ["2031-03-01,-20,Bank description,"]
        )
        dialog = self.dialog(target)
        self.assertFalse(dialog.memo_payee.isChecked())
        self.assertFalse(dialog.memo_as_payee())
        self.assertEqual(dialog.preview.item(0, 2).text(), "")
        dialog.memo_payee.setChecked(True)
        self.assertEqual(
            dialog.preview.item(0, 2).text(), "Bank description"
        )
        dialog.deleteLater()

    def test_automatic_rules_apply_by_default_and_can_be_disabled(self) -> None:
        target = self.write_csv("target.csv", ["2031-03-01,20,Fresh row,"])
        dialog = self.dialog(target)
        self.assertTrue(dialog.apply_rules())
        self.assertIn("assignment rules", dialog.rules_check.text().lower())

        dialog.rules_check.setChecked(False)
        self.assertFalse(dialog.apply_rules())
        dialog.deleteLater()

    def test_preview_shows_en_proceso_status(self) -> None:
        path = self.folder / "pending.csv"
        path.write_text(
            "Fecha,Importe,Memo,Beneficiario,Status\n"
            "2031-01-01,-10,Pending payment,,En proceso\n"
            "2031-01-02,-20,Settled payment,,\n",
            encoding="utf-8",
        )
        dialog = self.dialog(path)

        self.assertEqual(dialog.preview.item(0, 6).text(), "En proceso")
        self.assertEqual(dialog.preview.item(1, 6).text(), "")
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertEqual(
            dialog.preview.item(1, 0).checkState(), Qt.CheckState.Checked
        )
        self.assertIn(
            "1 pending row(s) not selected", dialog.status_label.text()
        )
        self.assertIn(
            "Remind flag", dialog.preview.item(0, 6).toolTip()
        )
        dialog.preview.item(0, 0).setCheckState(Qt.CheckState.Checked)
        self.assertIn(
            "1 pending row(s) included", dialog.status_label.text()
        )
        self.assertEqual(dialog.skip_row_indexes(), set())
        dialog.deleteLater()

    def test_pending_and_in_process_statuses_start_unchecked(self) -> None:
        path = self.folder / "pending-variants.csv"
        path.write_text(
            "Date,Amount,Memo,Status\n"
            "2031-04-01,-10,Pending payment,Pending\n"
            "2031-04-02,-20,Processing payment,In process\n"
            "2031-04-03,-30,Settled payment,\n",
            encoding="utf-8",
        )
        dialog = self.dialog(path)
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertEqual(
            dialog.preview.item(1, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertEqual(
            dialog.preview.item(2, 0).checkState(), Qt.CheckState.Checked
        )
        self.assertIn(
            "2 pending row(s) not selected", dialog.status_label.text()
        )
        dialog.deleteLater()

    def test_credit_card_statement_signs_match_stored_duplicates(self) -> None:
        card = self.store.add_account("Nu", "Credit card", 0.0)
        self.store.add_transaction(
            TransactionDraft(
                date="2031-01-01",
                account_id=card,
                payee="Test",
                category_id=None,
                amount=-100.0,
                memo="Existing charge",
            )
        )
        path = self.folder / "card.csv"
        path.write_text(
            "Fecha,Importe,Memo,Beneficiario\n"
            "2031-01-01,100.00,Existing charge,Test\n",
            encoding="utf-8",
        )
        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            path,
            card,
            credit_card_statement=True,
        )
        self.assertTrue(dialog.invert_credit_card())
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        dialog.deleteLater()

        plain = CsvImportDialog(
            self.store, self.store.accounts(), path, card
        )
        self.assertFalse(plain.invert_credit_card())
        self.assertEqual(
            plain.preview.item(0, 0).checkState(), Qt.CheckState.Checked
        )
        plain.deleteLater()

    def test_credit_card_payment_matches_an_existing_transfer(self) -> None:
        bank = self.store.add_account("Bank", "Bank", 1_000.0)
        card = self.store.add_account("Nu", "Credit card", 0.0)
        self.store.add_transfer(
            TransactionDraft(
                date="2031-01-01",
                account_id=bank,
                payee="Transfer",
                category_id=None,
                amount=560.0,
                memo="PAGO INTERBANCARIO AUT 0807593",
            ),
            card,
        )
        path = self.folder / "payment.csv"
        path.write_text(
            "Fecha,Importe,Memo\n"
            "2031-01-02,-560.00,¡Gracias por tu pago! Abono\n",
            encoding="utf-8",
        )
        dialog = CsvImportDialog(
            self.store,
            self.store.accounts(),
            path,
            card,
            credit_card_statement=True,
        )
        self.assertEqual(
            dialog.preview.item(0, 0).checkState(), Qt.CheckState.Unchecked
        )
        self.assertEqual(
            dialog.preview.item(0, 6).text(), "Transfer match"
        )
        self.assertIn(
            "existing transfer", dialog.preview.item(0, 6).toolTip()
        )
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
