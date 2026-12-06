"""Convert a Nubank Mexico credit-card PDF statement into LetoBank's CSV format.

The statement's transaction section lists the operation date, the charge date,
a description and a signed amount. Purchases are positive and payments or
credits are negative, matching LetoBank's credit-card convention. Extra lines
such as ``Tarjeta virtual **** 9613`` or ``Abono (Transferencia SPEI)`` are
kept at the end of the memo.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

COLUMNS = [
    "Fecha",
    "Pago",
    "Número",
    "Beneficiario",
    "Memo",
    "Importe",
    "Categoría",
    "Etiquetas",
    "Status",
]

PAYMENT = "Nubank"

MONTHS = {
    "ENE": 1,
    "FEB": 2,
    "MAR": 3,
    "ABR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AGO": 8,
    "SEP": 9,
    "SET": 9,
    "OCT": 10,
    "NOV": 11,
    "DIC": 12,
}

TRANSACTION = re.compile(
    r"^\s*"
    r"(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})\s+"
    r"(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})\s+"
    r"(.+?)\s+"
    r"([+-])\s*\$\s*([\d,]+\.\d{2})\s*$"
)

PERIOD = re.compile(
    r"Periodo:\s*"
    r"(\d{1,2}\s+[A-Z]{3}\s+\d{4}\s+al\s+\d{1,2}\s+[A-Z]{3})"
    r"(?:\s+(\d{4}))?"
)

CARD = re.compile(r"Número de tarjeta:\s*[\dXx-]*?(\d{4})")

TOTAL_CHARGES = re.compile(
    r"Total de cargos\s+([+-])\s*\$\s*([\d,]+\.\d{2})"
)
TOTAL_PAYMENTS = re.compile(
    r"Total de abonos\s+([+-])\s*\$\s*([\d,]+\.\d{2})"
)

EXTRA_PREFIXES = (
    "Tarjeta ",
    "Abono ",
    "Compra ",
    "Meses ",
    "Diferido ",
    "MSI ",
)


@dataclass(frozen=True, slots=True)
class NubankTransaction:
    date: date
    memo: str
    amount: float


@dataclass(frozen=True, slots=True)
class NubankStatement:
    transactions: tuple[NubankTransaction, ...]
    period: str
    card_last4: str
    total_charges: float | None
    total_payments: float | None

    @property
    def net(self) -> float:
        return round(sum(item.amount for item in self.transactions), 2)

    @property
    def expected_net(self) -> float | None:
        if self.total_charges is None and self.total_payments is None:
            return None
        return round(
            (self.total_charges or 0.0) + (self.total_payments or 0.0),
            2,
        )

    @property
    def totals_match(self) -> bool | None:
        expected = self.expected_net
        if expected is None:
            return None
        return abs(self.net - expected) < 0.01


def _parse_date(day: str, month: str, year: str) -> date | None:
    month_number = MONTHS.get(month.upper())
    if month_number is None:
        return None
    try:
        return date(int(year), month_number, int(day))
    except ValueError:
        return None


def _parse_amount(sign: str, digits: str) -> float:
    value = float(digits.replace(",", ""))
    return -value if sign == "-" else value


def _clean_description(value: str) -> str:
    text = re.split(r"\s*\|\s*RFC:", value, maxsplit=1)[0]
    return re.sub(r"\s+", " ", text).strip()


def _period(text: str, fallback_year: int) -> str:
    match = PERIOD.search(text)
    if match:
        period = match.group(1)
        year = match.group(2) or str(fallback_year)
        return f"{period} {year}"
    match = re.search(
        r"estado de cuenta de\s+([A-Za-zÁÉÍÓÚáéíóú]+)", text
    )
    if match:
        return f"{match.group(1).capitalize()} {fallback_year}"
    return ""


def _card_last4(text: str) -> str:
    match = CARD.search(text)
    return match.group(1) if match else ""


def _totals(
    text: str,
) -> tuple[float | None, float | None]:
    charges = [
        _parse_amount(sign, digits)
        for sign, digits in TOTAL_CHARGES.findall(text)
    ]
    payments = [
        _parse_amount(sign, digits)
        for sign, digits in TOTAL_PAYMENTS.findall(text)
    ]
    return (
        round(sum(charges), 2) if charges else None,
        round(sum(payments), 2) if payments else None,
    )


def parse_statement_text(text: str, source: str = "") -> NubankStatement:
    """Parse a Nubank Mexico credit-card statement from extracted PDF text."""
    if not text.strip():
        raise ValueError("The Nubank PDF has no readable text.")

    records: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        match = TRANSACTION.match(line)
        if match:
            parsed = _parse_date(match.group(1), match.group(2), match.group(3))
            if parsed is None:
                current = None
                continue
            amount = _parse_amount(match.group(8), match.group(9))
            current = {
                "date": parsed,
                "memo": _clean_description(match.group(7)),
                "extras": [],
                "amount": amount,
            }
            records.append(current)
            continue

        stripped = line.strip()
        if stripped.startswith(("Total de cargos", "Total de abonos")):
            current = None
            continue
        if current is not None and stripped.startswith(EXTRA_PREFIXES):
            current["extras"].append(stripped)

    if not records:
        raise ValueError(
            "No Nubank transactions were found. Is this a Nubank Mexico "
            "credit-card statement PDF?"
        )

    transactions = tuple(
        NubankTransaction(
            date=record["date"],
            memo=" · ".join(
                part for part in (record["memo"], *record["extras"]) if part
            ),
            amount=round(record["amount"], 2),
        )
        for record in records
    )
    charges, payments = _totals(text)
    return NubankStatement(
        transactions=transactions,
        period=_period(text, transactions[0].date.year),
        card_last4=_card_last4(text),
        total_charges=charges,
        total_payments=payments,
    )


def _read_pdf_statement(path: str | Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError(
            "Nubank PDF statements require the pypdf package. Install it "
            "with: python -m pip install pypdf"
        ) from exc
    try:
        reader = PdfReader(str(path))
        text = "\n".join(
            page.extract_text(extraction_mode="layout") or ""
            for page in reader.pages
        )
    except Exception as exc:
        raise ValueError(f"Could not read the PDF statement: {exc}") from exc
    if not text.strip():
        raise ValueError(
            "The Nubank PDF has no readable text. If it is a scanned image, "
            "download a text-based statement first."
        )
    return text


def write_csv(statement: NubankStatement, dst: str | Path) -> None:
    with Path(dst).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=COLUMNS, quoting=csv.QUOTE_MINIMAL
        )
        writer.writeheader()
        for item in statement.transactions:
            writer.writerow(
                {
                    "Fecha": item.date.isoformat(),
                    "Pago": PAYMENT,
                    "Número": "",
                    "Beneficiario": "",
                    "Memo": item.memo,
                    "Importe": f"{item.amount:.2f}",
                    "Categoría": "",
                    "Etiquetas": "",
                    "Status": "",
                }
            )


def transform(src: str | Path, dst: str | Path) -> NubankStatement:
    """Convert a Nubank credit-card PDF at ``src`` into a CSV at ``dst``."""
    statement = parse_statement_text(
        _read_pdf_statement(src), str(src)
    )
    write_csv(statement, dst)
    return statement
