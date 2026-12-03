"""Read Mercado Pago loan contracts and their official amortization table."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ContractInstallment:
    number: int
    due_date: date
    capital: float
    interest: float
    vat: float
    payment: float

    @property
    def total(self) -> float:
        return round(self.capital + self.interest + self.vat, 2)


@dataclass(frozen=True, slots=True)
class LoanContract:
    institution: str
    loan_number: str
    principal: float
    financed_principal: float
    total_to_pay: float
    term_months: int
    annual_rate: float
    cat: float | None
    late_rate: float
    opening_commission_pct: float
    commission_total: float
    prepay_partial_pct: float
    prepay_total_pct: float
    vat_rate: float
    payment: float
    first_payment_date: date
    installments: tuple[ContractInstallment, ...]
    source: str = ""

    @property
    def commission_financed(self) -> bool:
        return self.financed_principal > self.principal + 0.01


TABLE_ROW = re.compile(
    r"^\s*(\d{1,2})\s+"
    r"(\d{2}/\d{2}/\d{4})\s+"
    r"\$?\s*([\d,]+\.\d{2})\s+"
    r"\$?\s*([\d,]+\.\d{2})\s+"
    r"\$?\s*([\d,]+\.\d{2})\s+"
    r"\$?\s*([\d,]+\.\d{2})\s*$",
    re.MULTILINE,
)


def _amount(value: str) -> float:
    return float(value.replace(",", ""))


def _date(value: str) -> date:
    return datetime.strptime(value, "%d/%m/%Y").date()


def parse_contract_text(text: str, source: str = "") -> LoanContract:
    """Parse the carátula and amortization table from a Mercado Pago PDF."""
    rows = [
        ContractInstallment(
            number=int(number),
            due_date=_date(due),
            capital=_amount(capital),
            interest=_amount(interest),
            vat=_amount(vat),
            payment=_amount(payment),
        )
        for number, due, capital, interest, vat, payment in TABLE_ROW.findall(
            text
        )
    ]
    if not rows:
        raise ValueError(
            "No amortization table was found. Is this a Mercado Pago loan "
            "contract PDF?"
        )
    rows.sort(key=lambda row: (row.due_date, row.number))

    loan_number = ""
    match = re.search(r"No\. de Préstamo:\s*(\d+)", text)
    if match:
        loan_number = match.group(1)

    header_amounts = re.search(
        r"Monto del[\s\S]{0,500}?\$\s*([\d,]+\.\d{2})\s*M\.N\."
        r"[\s\S]{0,200}?\$\s*([\d,]+\.\d{2})\s*M\.N\.",
        text,
    )
    financed_principal = round(sum(row.capital for row in rows), 2)
    total_to_pay = round(sum(row.payment for row in rows), 2)

    percentages = [
        float(value) for value in re.findall(r"(\d+\.\d+)%", text)
    ]
    cat = percentages[0] if len(percentages) > 0 else None
    annual_rate = percentages[1] if len(percentages) > 1 else 0.0
    late_rate = percentages[2] if len(percentages) > 2 else 0.0
    commission_pct = 0.0
    match = re.search(r"Apertura\s+([\d.]+)%", text)
    if match:
        commission_pct = float(match.group(1))
    prepay_partial = 0.0
    match = re.search(r"Monto Libre:\s*([\d.]+)%", text)
    if match:
        prepay_partial = float(match.group(1))
    prepay_total = 0.0
    match = re.search(r"Pago Total:\s*([\d.]+)%", text)
    if match:
        prepay_total = float(match.group(1))

    if header_amounts:
        principal = _amount(header_amounts.group(1))
        total_to_pay = _amount(header_amounts.group(2))
    else:
        factor = 1.0 + (commission_pct / 100.0) * 1.16
        principal = (
            round(financed_principal / factor, 2)
            if factor > 0
            else financed_principal
        )

    commission_total = round(
        max(0.0, financed_principal - principal), 2
    )
    vat_rate = 0.16
    interest_total = sum(row.interest for row in rows)
    vat_total = sum(row.vat for row in rows)
    if interest_total > 0:
        vat_rate = round(vat_total / interest_total, 4)
        if not 0.0 <= vat_rate <= 0.5:
            vat_rate = 0.16

    institution = "Mercado Pago"
    first = rows[0]
    return LoanContract(
        institution=institution,
        loan_number=loan_number,
        principal=principal,
        financed_principal=financed_principal,
        total_to_pay=total_to_pay,
        term_months=len(rows),
        annual_rate=annual_rate,
        cat=cat,
        late_rate=late_rate,
        opening_commission_pct=commission_pct,
        commission_total=commission_total,
        prepay_partial_pct=prepay_partial,
        prepay_total_pct=prepay_total,
        vat_rate=vat_rate,
        payment=first.payment,
        first_payment_date=first.due_date,
        installments=tuple(rows),
        source=source,
    )


def read_contract_pdf(path: str | Path) -> LoanContract:
    """Extract a Mercado Pago loan contract PDF and parse its table."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError(
            "Reading contract PDFs requires pypdf. Install it with: "
            "python -m pip install pypdf"
        ) from exc
    source = Path(path)
    try:
        reader = PdfReader(str(source))
        text = "\n".join(
            page.extract_text(extraction_mode="layout") or ""
            for page in reader.pages
        )
    except Exception as exc:
        raise ValueError(f"Could not read the contract PDF: {exc}") from exc
    if not text.strip():
        raise ValueError("The contract PDF has no readable text.")
    return parse_contract_text(text, str(source))
