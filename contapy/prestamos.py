"""Cálculos del contrato de crédito y de la tabla de amortización.

Los importes se redondean a centavos. El contrato siempre prevalece sobre la
estimación: la tabla es una referencia editable, no una tabla oficial.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date

MONTHS_PER_YEAR = 12
DAYS_PER_YEAR = 360


@dataclass(frozen=True, slots=True)
class Commission:
    base: float
    fee: float
    vat: float
    total: float


@dataclass(frozen=True, slots=True)
class InstallmentPlan:
    number: int
    due_date: date
    payment: float
    interest: float
    vat: float
    principal: float
    balance: float


def add_months(value: date, months: int) -> date:
    """Suma meses conservando el día, ajustado al último del mes destino."""
    index = value.year * 12 + value.month - 1 + months
    year, month0 = divmod(index, 12)
    month = month0 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def monthly_payment(total_to_pay: float, term_months: int) -> float:
    """Pago mensual del contrato: total a pagar ÷ plazo."""
    if total_to_pay <= 0 or term_months <= 0:
        return 0.0
    return round(float(total_to_pay) / int(term_months), 2)


def opening_commission(
    principal: float,
    total_to_pay: float,
    percent: float,
    includes_vat: bool,
    vat_rate: float,
    base: str = "principal",
) -> Commission:
    """Comisión de apertura, con IVA opcional sobre la comisión."""
    amount = (
        float(total_to_pay)
        if base == "total"
        else float(principal)
    )
    fee = round(max(0.0, float(percent)) / 100.0 * amount, 2)
    vat = round(fee * max(0.0, float(vat_rate)), 2) if includes_vat else 0.0
    return Commission(
        base=amount,
        fee=fee,
        vat=vat,
        total=round(fee + vat, 2),
    )


def build_schedule(
    principal: float,
    annual_rate: float,
    rate_includes_vat: bool,
    vat_rate: float,
    total_to_pay: float,
    term_months: int,
    payment: float,
    first_payment: date,
) -> list[InstallmentPlan]:
    """Genera la tabla estimada con el pago mensual del contrato.

    El interés es saldo insoluto × tasa anual ÷ 12. El IVA se calcula sobre el
    interés, salvo que la tasa ya lo incluya. La última mensualidad absorbe el
    saldo restante para cerrar en cero.
    """
    principal = round(float(principal), 2)
    term_months = int(term_months)
    if principal <= 0:
        raise ValueError("El monto del crédito debe ser mayor que cero.")
    if term_months <= 0:
        raise ValueError("El plazo debe tener al menos una mensualidad.")
    if payment <= 0:
        payment = monthly_payment(total_to_pay, term_months)
    if payment <= 0:
        raise ValueError("El pago mensual debe ser mayor que cero.")

    rate = max(0.0, float(annual_rate)) / 100.0 / MONTHS_PER_YEAR
    vat_rate = max(0.0, float(vat_rate))
    rows: list[InstallmentPlan] = []
    balance = principal

    for number in range(1, term_months + 1):
        interest = round(balance * rate, 2)
        vat = 0.0 if rate_includes_vat else round(interest * vat_rate, 2)
        scheduled = round(float(payment), 2)
        principal_part = round(scheduled - interest - vat, 2)
        if principal_part <= 0:
            raise ValueError(
                "El pago mensual no cubre los intereses y el IVA del primer "
                "mes. Ajusta el pago, la tasa o el plazo."
            )
        if principal_part >= balance - 0.005:
            principal_part = balance
            scheduled = round(principal_part + interest + vat, 2)
        elif number == term_months:
            # Última mensualidad: absorbe el saldo restante.
            principal_part = balance
            scheduled = round(principal_part + interest + vat, 2)

        balance = round(balance - principal_part, 2)
        rows.append(
            InstallmentPlan(
                number=number,
                due_date=add_months(first_payment, number - 1),
                payment=scheduled,
                interest=interest,
                vat=vat,
                principal=principal_part,
                balance=max(0.0, balance),
            )
        )
        if balance <= 0.005:
            break

    if not rows:
        raise ValueError("No se pudo generar la tabla de amortización.")
    return rows


def late_fee(
    overdue_amount: float,
    annual_rate: float,
    days_late: int,
    grace_days: int,
    vat_rate: float,
    rate_includes_vat: bool = False,
) -> tuple[float, float, float]:
    """Interés moratorio, IVA y total; solo después de los días de gracia."""
    days = max(0, int(days_late) - max(0, int(grace_days)))
    if days <= 0 or overdue_amount <= 0 or annual_rate <= 0:
        return 0.0, 0.0, 0.0
    interest = round(
        float(overdue_amount)
        * max(0.0, float(annual_rate))
        / 100.0
        * days
        / DAYS_PER_YEAR,
        2,
    )
    vat = (
        0.0
        if rate_includes_vat
        else round(interest * max(0.0, float(vat_rate)), 2)
    )
    return interest, vat, round(interest + vat, 2)


def estimated_cost(
    rows: list[InstallmentPlan], commission_total: float = 0.0
) -> float:
    """Intereses + IVA + comisión de apertura de la estimación."""
    return round(
        sum(row.interest + row.vat for row in rows)
        + float(commission_total),
        2,
    )
