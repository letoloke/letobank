"""Tests for saved Mercado Pago Actividad HTML imports."""

from __future__ import annotations

import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contapy.db import DataStore
from contapy.main_window import MainWindow
from contapy.mercadopago import (
    COLUMNS,
    activity_html_items,
    is_activity_html,
    transform_html,
)
from contapy.theme import apply_theme


def activity_item(
    *,
    title: str,
    description: str = "Pago",
    additional: str = "MERCADO PAGO STANDARD",
    payment: str = "Credit Visa",
    fraction: str = "-309",
    cents: str = "40",
    creation: str = "2026-12-25T00:13:55.000Z",
    grouper_key: str = "24 de diciembre",
    short_date: str = "24/dic",
    status_text: str = "Aprobado",
    status_code: str = "approved",
) -> dict:
    return {
        "id": "mp_credit_card-test",
        "title": title,
        "description": description,
        "additionalInfo": additional,
        "amount": {
            "currency_id": "MXN",
            "fraction": fraction,
            "cents": cents,
        },
        "status": {"text": status_text, "code": status_code},
        "paymentMethod": {"text": payment},
        "grouperDate": {"key": grouper_key, "value": "18:13"},
        "date": short_date,
        "creationDate": creation,
    }


def activity_page(items: list[dict]) -> str:
    payload = {
        "title": "Actividad",
        "appProps": {
            "pageProps": {
                "listData": {
                    "total": len(items),
                    "pages": 1,
                    "groups": [{"title": "Actividad", "items": items}],
                }
            }
        },
    }
    return (
        "<!DOCTYPE html><html><head><title>Actividad</title>"
        '<script id="__NORDIC_RENDERING_CTX__">'
        "_n.ctx.r="
        + json.dumps(payload, ensure_ascii=False)
        + ";</script></head><body></body></html>"
    )


class MercadoPagoHtmlTransformTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def read_output(self, path: Path) -> list[dict[str, str]]:
        with path.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_converts_activity_items_dates_amounts_and_statuses(self) -> None:
        items = [
            activity_item(
                title="Aki Isla Mujeres",
                description="Pago",
                payment="Credit Visa",
                fraction="-309",
                cents="40",
            ),
            activity_item(
                title="Venta con Point Smart 2",
                description="",
                additional="MERCADO PAGO WALLET",
                payment="Operación 197553259870",
                fraction="53",
                cents="00",
                creation="2026-12-26T16:32:05.000Z",
                grouper_key="26 de diciembre",
                short_date="26/dic",
            ),
            activity_item(
                title="Amazon",
                description="Devuelto",
                payment="",
                fraction="764",
                cents="26",
                creation="2026-12-27T09:14:22.000Z",
                grouper_key="27 de diciembre",
                short_date="27/dic",
            ),
            activity_item(
                title="Venta con Point Smart 2",
                description="",
                payment="Operación 192777600105",
                fraction="222",
                cents="00",
                status_text="Rechazado",
                status_code="rejected",
            ),
            activity_item(
                title="Year end",
                fraction="10",
                cents="00",
                creation="2027-01-01T03:00:00.000Z",
                grouper_key="31 de diciembre",
                short_date="31/dic",
            ),
        ]
        source = self.folder / "Actividad.html"
        source.write_text(activity_page(items), encoding="utf-8")
        target = self.folder / "out.csv"

        self.assertTrue(is_activity_html(source))
        self.assertEqual(len(activity_html_items(source.read_text())), 5)
        written, skipped, year = transform_html(source, target)

        self.assertEqual((written, skipped, year), (5, 0, 2026))
        rows = self.read_output(target)
        self.assertEqual(list(rows[0]), COLUMNS)
        self.assertEqual(rows[0]["Fecha"], "2026-12-24")
        self.assertEqual(rows[0]["Pago"], "MercadoPago")
        self.assertEqual(rows[0]["Beneficiario"], "Aki Isla Mujeres")
        self.assertEqual(rows[0]["Importe"], "-309.40")
        self.assertIn("Aki Isla Mujeres", rows[0]["Memo"])
        self.assertIn("Credit Visa", rows[0]["Memo"])
        self.assertEqual(rows[0]["Status"], "")

        self.assertEqual(rows[1]["Fecha"], "2026-12-26")
        self.assertEqual(rows[1]["Beneficiario"], "Venta con Point Smart 2")
        self.assertEqual(rows[1]["Importe"], "53.00")
        self.assertIn("Operación 197553259870", rows[1]["Memo"])

        self.assertEqual(rows[2]["Fecha"], "2026-12-27")
        self.assertEqual(rows[2]["Importe"], "764.26")
        self.assertIn("Devuelto", rows[2]["Memo"])

        self.assertEqual(rows[3]["Importe"], "222.00")
        self.assertEqual(rows[3]["Status"], "Voided")
        self.assertEqual(rows[4]["Fecha"], "2026-12-31")
        self.assertEqual(rows[4]["Importe"], "10.00")

    def test_rejects_html_without_embedded_activity_data(self) -> None:
        source = self.folder / "plain.html"
        source.write_text(
            "<html><body>Not a Mercado Pago activity page</body></html>",
            encoding="utf-8",
        )
        self.assertFalse(is_activity_html(source))
        with self.assertRaises(ValueError):
            transform_html(source, self.folder / "out.csv")

    def test_mercadopago_import_routes_activity_html_without_inverting(self) -> None:
        store = DataStore(self.folder / "html-import.db", seed=False)
        self.addCleanup(store.close)
        store.add_account("Mercado", "Bank", 0)
        source = self.folder / "Actividad.html"
        source.write_text(
            activity_page(
                [
                    activity_item(
                        title="Aki Isla Mujeres",
                        fraction="-309",
                        cents="40",
                    )
                ]
            ),
            encoding="utf-8",
        )
        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        window = MainWindow(store)
        self.addCleanup(window.close)
        captured: dict[str, object] = {}

        def capture(converted, **kwargs):
            captured["rows"] = self.read_output(converted[0])
            captured.update(kwargs)

        with mock.patch(
            "contapy.main_window.choose_files", return_value=[source]
        ), mock.patch.object(
            window, "_import_transformed_documents", side_effect=capture
        ):
            window.import_mercadopago()

        self.assertEqual(captured["rows"][0]["Importe"], "-309.40")
        self.assertFalse(captured["credit_card_statement"])
        self.assertIn("Mercado Pago HTML", captured["note"])
        self.assertEqual(captured["source"], "Mercado Pago")


if __name__ == "__main__":
    unittest.main()
