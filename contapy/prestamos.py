"""Loan contract and amortization calculations.

Amounts are rounded to cents. The contract always prevails over the estimate:
the schedule is an editable reference, not the official table.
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
    """Add whole months, clamping the day to the target month."""
    index = value.year * 12 + value.month - 1 + months
    year, month0 = divmod(index, 12)
    month = month0 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def monthly_payment(total_to_pay: float, term_months: int) -> float:
    """Contract monthly payment: total to pay ÷ term."""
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
    """Opening commission, with optional VAT on the fee."""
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
    """Build the estimated schedule using the contract monthly payment.

    Interest is outstanding balance × annual rate ÷ 12. VAT is calculated on
    the interest unless the rate already includes it. The last installment
    absorbs the remaining balance so it closes at zero.
    """
    principal = round(float(principal), 2)
    term_months = int(term_months)
    if principal <= 0:
        raise ValueError("The loan amount must be greater than zero.")
    if term_months <= 0:
        raise ValueError("The term must have at least one payment.")
    if payment <= 0:
        payment = monthly_payment(total_to_pay, term_months)
    if payment <= 0:
        raise ValueError("The monthly payment must be greater than zero.")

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
                "The monthly payment does not cover the first month's interest "
                "and VAT. Adjust the payment, rate or term."
            )
        if principal_part >= balance - 0.005:
            principal_part = balance
            scheduled = round(principal_part + interest + vat, 2)
        elif number == term_months:
            # Last installment: absorb the remaining balance.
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
        raise ValueError("Could not build the amortization schedule.")
    return rows


def late_fee(
    overdue_amount: float,
    annual_rate: float,
    days_late: int,
    grace_days: int,
    vat_rate: float,
    rate_includes_vat: bool = False,
) -> tuple[float, float, float]:
    """Late interest, VAT and total; only after the grace days."""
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
    """Estimated interest + VAT + opening commission."""
    return round(
        sum(row.interest + row.vat for row in rows)
        + float(commission_total),
        2,
    )
