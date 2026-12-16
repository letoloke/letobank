"""Meter reading calculations, leak alerts and bill projection."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median

from .models import UtilityBill, UtilityMeter, UtilityReading


@dataclass(slots=True)
class ReadingUse:
    """One meter reading and the consumption since the previous reading."""

    reading: UtilityReading
    consumption: float | None = None
    days: int = 0

    @property
    def daily(self) -> float | None:
        if self.consumption is None or self.days <= 0:
            return None
        return self.consumption / self.days


@dataclass(slots=True)
class UtilityInsights:
    uses: list[ReadingUse] = field(default_factory=list)
    latest_reading: ReadingUse | None = None
    average_daily: float = 0.0
    estimated_usage: float = 0.0
    estimated_cost: float | None = None
    rate: float = 0.0
    rate_source: str = ""
    estimated_end: date | None = None
    latest_bill: UtilityBill | None = None
    alerts: list[str] = field(default_factory=list)


def reading_uses(
    readings: list[UtilityReading], meter: UtilityMeter
) -> list[ReadingUse]:
    """Compute consumption between consecutive readings in date order."""
    ordered = sorted(readings, key=lambda item: (item.taken_on, item.id))
    uses: list[ReadingUse] = []
    previous: UtilityReading | None = None
    for reading in ordered:
        if previous is None:
            uses.append(ReadingUse(reading=reading))
        else:
            try:
                days = (
                    date.fromisoformat(reading.taken_on)
                    - date.fromisoformat(previous.taken_on)
                ).days
                delta = reading.value - previous.value
            except (TypeError, ValueError):
                days = 0
                delta = -1
            consumption = (
                delta * meter.multiplier
                if delta >= 0 and days > 0
                else None
            )
            uses.append(
                ReadingUse(
                    reading=reading,
                    consumption=consumption,
                    days=max(0, days),
                )
            )
        previous = reading
    return uses


def consumption_between(
    readings: list[UtilityReading],
    meter: UtilityMeter,
    start: date,
    end: date,
) -> float:
    """Meter increase between the baseline before ``start`` and ``end``."""
    ordered = sorted(readings, key=lambda item: (item.taken_on, item.id))
    dated: list[tuple[date, UtilityReading]] = []
    for reading in ordered:
        try:
            dated.append((date.fromisoformat(reading.taken_on), reading))
        except (TypeError, ValueError):
            continue
    if not dated or start > end:
        return 0.0
    baseline = None
    for reading_day, reading in dated:
        if reading_day <= start:
            baseline = (reading_day, reading)
        else:
            break
    if baseline is None:
        baseline = next(
            ((reading_day, reading) for reading_day, reading in dated if reading_day >= start),
            None,
        )
    if baseline is None:
        return 0.0
    end_reading = None
    for reading_day, reading in dated:
        if reading_day <= end:
            end_reading = (reading_day, reading)
        else:
            break
    if end_reading is None or end_reading[1].id == baseline[1].id:
        return 0.0
    delta = end_reading[1].value - baseline[1].value
    if delta < 0:
        return 0.0
    return delta * meter.multiplier


def average_daily_usage(uses: list[ReadingUse], window_days: int) -> float:
    """Daily consumption over the recent portion of the reading history."""
    valid = [
        use
        for use in uses
        if use.consumption is not None and use.days > 0
    ]
    if not valid:
        return 0.0
    try:
        latest_day = date.fromisoformat(valid[-1].reading.taken_on)
    except (TypeError, ValueError):
        return 0.0
    cutoff = latest_day - timedelta(days=max(1, int(window_days)))
    selected: list[ReadingUse] = []
    for use in valid:
        try:
            day = date.fromisoformat(use.reading.taken_on)
        except (TypeError, ValueError):
            continue
        if day >= cutoff:
            selected.append(use)
    if not selected:
        selected = [valid[-1]]
    total = sum(use.consumption or 0.0 for use in selected)
    days = sum(use.days for use in selected)
    return total / days if days > 0 else 0.0


def utility_insights(
    meter: UtilityMeter,
    readings: list[UtilityReading],
    bills: list[UtilityBill],
    today: date | None = None,
) -> UtilityInsights:
    """Build recent usage, estimated next bill and warning messages."""
    today = today or date.today()
    uses = reading_uses(readings, meter)
    latest = uses[-1] if uses else None
    avg_daily = average_daily_usage(uses, meter.cycle_days)
    estimated_usage = avg_daily * max(1, meter.cycle_days)
    latest_bill = (
        max(bills, key=lambda bill: (bill.period_end, bill.id))
        if bills
        else None
    )

    rate = 0.0
    rate_source = ""
    if meter.unit_rate > 0:
        rate = meter.unit_rate
        rate_source = "meter rate"
    elif latest_bill is not None and latest_bill.usage > 0:
        rate = latest_bill.bill_amount / latest_bill.usage
        rate_source = "latest bill"
    estimated_cost = (
        meter.fixed_charge + estimated_usage * rate if rate > 0 else None
    )
    estimated_end = None
    if latest is not None:
        try:
            estimated_end = date.fromisoformat(
                latest.reading.taken_on
            ) + timedelta(days=max(1, meter.cycle_days))
        except (TypeError, ValueError):
            estimated_end = None

    alerts: list[str] = []
    ordered = sorted(readings, key=lambda item: (item.taken_on, item.id))
    for previous, current in zip(ordered, ordered[1:]):
        if current.value < previous.value:
            alerts.append(
                f"Reading on {current.taken_on} is lower than the previous "
                "one; check the meter or rollover."
            )
    valid = [
        use
        for use in uses
        if use.consumption is not None
        and use.days > 0
        and use.daily is not None
    ]

    if meter.kind == "Water" and len(valid) >= 3:
        recent = valid[-3:]
        if all(use.days <= 2 and (use.consumption or 0) > 0.005 for use in recent):
            avg = sum(use.daily or 0 for use in recent) / len(recent)
            alerts.append(
                "Possible water leak or continuous flow: the meter increased "
                f"on each of the last 3 readings ({avg:.3f} {meter.unit}/day)."
            )
    elif meter.kind == "Electricity" and len(valid) >= 4:
        latest_use = valid[-1]
        previous_rates = [
            use.daily for use in valid[-15:-1] if use.daily is not None
        ]
        latest_daily = latest_use.daily
        if latest_daily is not None and len(previous_rates) >= 3:
            baseline = median(previous_rates)
            if latest_daily > max(baseline * 1.6, baseline + 0.5):
                alerts.append(
                    "High electricity use: "
                    f"{latest_daily:.2f} {meter.unit}/day vs recent median "
                    f"{baseline:.2f} {meter.unit}/day."
                )

    if latest is not None:
        try:
            latest_day = date.fromisoformat(latest.reading.taken_on)
        except (TypeError, ValueError):
            latest_day = None
        if latest_day is not None and (today - latest_day).days >= 2:
            alerts.append(
                f"No reading since {latest_day.isoformat()} "
                f"({(today - latest_day).days} days ago)."
            )

    return UtilityInsights(
        uses=uses,
        latest_reading=latest,
        average_daily=avg_daily,
        estimated_usage=estimated_usage,
        estimated_cost=estimated_cost,
        rate=rate,
        rate_source=rate_source,
        estimated_end=estimated_end,
        latest_bill=latest_bill,
        alerts=alerts,
    )
