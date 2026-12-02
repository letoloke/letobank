"""Tests for the Mercado Pago CSV export transform."""

from __future__ import annotations

import csv
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from contapy.mercadopago import is_csv_export, transform_csv

RAW_EXPORT = """\
TRANSACTION_DATE,SOURCE_ID,SALE_DETAIL,POI_ID,TRANSACTION_TYPE,STORE_NAME,TRANSACTION_AMOUNT,FEE_AMOUNT,SETTLEMENT_NET_AMOUNT,EXTERNAL_REFERENCE
2026-10-15,123,Venta mostrador,POI1,PAYMENT,Antillas,100.00,-5.00,95.00,EXT1
2026-10-16,124,,,PAYOUTS,,-200.00,0,-200.00,EXT2
2026-10-17,125,Propina,POI2,PAYMENT,Six Contoy,50.00,0,50.00,EXT3
"""


class MercadoPagoCsvTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "mercadopago.csv"
        self.src.write_text(RAW_EXPORT, encoding="utf-8")
        self.dst = self.root / "import.csv"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_transform_writes_transactions_fees_and_tags(self) -> None:
        written, skipped, net, settled = transform_csv(self.src, self.dst)
        self.assertEqual(written, 4)
        self.assertEqual(skipped, 0)
        self.assertEqual(net, Decimal("-55.00"))
        self.assertEqual(settled, Decimal("-55.00"))

        with self.dst.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))

        self.assertEqual(rows[0]["Fecha"], "2026-10-15")
        self.assertEqual(rows[0]["Pago"], "MercadoPago")
        self.assertEqual(
            rows[0]["Memo"], "123 - Venta mostrador - POI1 - EXT1"
        )
        self.assertEqual(rows[0]["Importe"], "100.00")
        self.assertEqual(rows[0]["Etiquetas"], "antillas")

        self.assertEqual(
            rows[1]["Memo"],
            "123 - Comisión - Venta mostrador - POI1 - EXT1",
        )
        self.assertEqual(rows[1]["Importe"], "-5.00")
        self.assertEqual(rows[1]["Etiquetas"], "antillas")

        self.assertEqual(rows[2]["Fecha"], "2026-10-16")
        self.assertEqual(rows[2]["Memo"], "124 - Retiro - EXT2")
        self.assertEqual(rows[2]["Importe"], "-200.00")
        self.assertEqual(rows[2]["Etiquetas"], "")

        self.assertEqual(rows[3]["Memo"], "125 - Propina - POI2 - EXT3")
        self.assertEqual(rows[3]["Importe"], "50.00")
        self.assertEqual(rows[3]["Etiquetas"], "six")
        self.assertEqual(len(rows), 4)

    def test_detects_only_the_raw_export(self) -> None:
        self.assertTrue(is_csv_export(self.src))
        transform_csv(self.src, self.dst)
        self.assertFalse(is_csv_export(self.dst))

    def test_missing_headers_raise(self) -> None:
        bad = self.root / "bad.csv"
        bad.write_text("date,amount\n2026-01-01,10.00\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            transform_csv(bad, self.dst)

    def test_external_reference_is_optional(self) -> None:
        old_export = self.root / "old.csv"
        old_export.write_text(
            "TRANSACTION_DATE,SOURCE_ID,SALE_DETAIL,POI_ID,"
            "TRANSACTION_TYPE,STORE_NAME,TRANSACTION_AMOUNT,"
            "FEE_AMOUNT,SETTLEMENT_NET_AMOUNT\n"
            "2026-10-15,123,Venta mostrador,POI1,PAYMENT,"
            "Antillas,100.00,-5.00,95.00\n",
            encoding="utf-8",
        )

        transform_csv(old_export, self.dst)

        with self.dst.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[0]["Memo"], "123 - Venta mostrador - POI1")
        self.assertEqual(rows[1]["Memo"], "123 - Comisión - Venta mostrador - POI1")

    def test_empty_export_raises(self) -> None:
        empty = self.root / "empty.csv"
        empty.write_text(
            "TRANSACTION_DATE,TRANSACTION_AMOUNT\n", encoding="utf-8"
        )
        with self.assertRaises(ValueError):
            transform_csv(empty, self.dst)


if __name__ == "__main__":
    unittest.main()
