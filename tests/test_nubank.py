"""Tests for the Nubank Mexico credit-card statement converter."""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from contapy.nubank import COLUMNS, parse_statement_text, write_csv

STATEMENT = """
Número de tarjeta:  XXXX-XXXX-XXXX-3012
Periodo:                                 29 OCT 2026 al 27 NOV
                                         2026

CARGOS, ABONOS Y COMPRAS REGULARES (NO A MESES)
Tarjeta titular: Ricardo Molina Peña

   Fecha de la     Fecha de cargo             Descripción del movimiento                         Monto
   operación

  04 NOV 2026       04 NOV 2026                  Aki Isla Mujeres | RFC: S.I.                  +$64.33

                                                     Tarjeta virtual **** 9613

  08 NOV 2026       08 NOV 2026                  ¡Gracias por tu pago! | RFC: S.I.            -$560.00

                                                     Abono (Transferencia SPEI)

  13 NOV 2026        14 NOV 2026                 Ticket Tours Mxn | RFC: S.I.                 +$220.00

                                                                     Total de cargos             +$284.33

                                                                     Total de abonos             -$560.00
"""


class NubankStatementTests(unittest.TestCase):
    def test_parses_transactions_period_card_and_totals(self) -> None:
        statement = parse_statement_text(STATEMENT)

        self.assertEqual(statement.period, "29 OCT 2026 al 27 NOV 2026")
        self.assertEqual(statement.card_last4, "3012")
        self.assertEqual(len(statement.transactions), 3)
        self.assertEqual(statement.total_charges, 284.33)
        self.assertEqual(statement.total_payments, -560.00)
        self.assertEqual(statement.net, -275.67)
        self.assertEqual(statement.expected_net, -275.67)
        self.assertTrue(statement.totals_match)

        first = statement.transactions[0]
        self.assertEqual(first.date.isoformat(), "2026-11-04")
        self.assertEqual(first.amount, 64.33)
        self.assertEqual(
            first.memo, "Aki Isla Mujeres · Tarjeta virtual **** 9613"
        )
        self.assertEqual(
            statement.transactions[1].memo,
            "¡Gracias por tu pago! · Abono (Transferencia SPEI)",
        )
        self.assertEqual(statement.transactions[1].amount, -560.00)

    def test_writes_the_standard_import_csv(self) -> None:
        statement = parse_statement_text(STATEMENT)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "nubank.csv"
            write_csv(statement, target)
            with target.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))

        self.assertEqual(list(rows[0]), COLUMNS)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["Fecha"], "2026-11-04")
        self.assertEqual(rows[0]["Importe"], "64.33")
        self.assertEqual(rows[0]["Pago"], "Nubank")
        self.assertEqual(rows[1]["Importe"], "-560.00")
        self.assertEqual(rows[2]["Memo"], "Ticket Tours Mxn")

    def test_reports_a_total_mismatch(self) -> None:
        statement = parse_statement_text(
            STATEMENT.replace("+$284.33", "+$999.99")
        )
        self.assertFalse(statement.totals_match)

    def test_rejects_text_without_transactions(self) -> None:
        with self.assertRaises(ValueError):
            parse_statement_text("Nubank\nNo transactions here")


if __name__ == "__main__":
    unittest.main()
