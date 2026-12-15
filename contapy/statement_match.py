"""One-to-one statement matching for a single account.

The import converters already normalise every document into a ``CsvPlan``.
This module turns those rows into statement rows and pairs them with ledger
transactions without touching the database.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher

from .csv_io import CsvPlan, normalize, parse_amount, parse_date, statuses_from_row
from .models import TransactionRow

ONE_TO_ONE_WINDOW_DAYS = 35
MATCH_TOLERANCE = 0.005
_CANDIDATE_WINDOW_DAYS = 36500
ONE_TO_ONE_MATCH_FIELDS = (
    "memo",
    "payee",
    "category",
    "payment",
    "tags",
    "number",
)


@dataclass(frozen=True, slots=True)
class OneToOneOptions:
    """User preferences for the ledger's one-to-one exact-amount mode."""

    window_days: int = ONE_TO_ONE_WINDOW_DAYS
    include_voided: bool = True
    require_same_sign: bool = False
    match_fields: tuple[str, ...] = ()


def exact_amount_ids(
    rows: list[TransactionRow],
    selected_ids: set[int],
    total: float,
    tolerance: float = 0.005,
    *,
    include_voided: bool = False,
) -> list[int]:
    """Ids of rows whose signed amount exactly matches ``total``."""
    return [
        row.id
        for row in rows
        if row.id not in selected_ids
        and (include_voided or not row.voided)
        and abs(row.amount - total) <= tolerance
    ]


def _one_to_one_field_matches(
    row: TransactionRow, target: TransactionRow, field: str
) -> bool:
    if field == "category":
        return row.category_id == target.category_id
    if field == "tags":
        left = {
            part
            for part in (
                normalize(getattr(row, "tags", "") or "").split()
            )
            if part
        }
        right = {
            part
            for part in (
                normalize(getattr(target, "tags", "") or "").split()
            )
            if part
        }
        return bool(left) and bool(right) and sorted(left) == sorted(right)
    left = normalize(str(getattr(row, field, "") or ""))
    right = normalize(str(getattr(target, field, "") or ""))
    return bool(left) and bool(right) and left == right


def one_to_one_match_ids(
    rows: list[TransactionRow],
    target_id: int,
    window_days: int = ONE_TO_ONE_WINDOW_DAYS,
    tolerance: float = 0.005,
    options: OneToOneOptions | None = None,
) -> list[int]:
    """Ids of single rows matching the target's amount and options.

    Without ``options`` the historical behaviour is kept: ±35 days, sign
    ignored, voided candidates included, and no field comparison. When
    ``options`` is supplied its window and criteria take precedence.
    """
    target = next((row for row in rows if row.id == target_id), None)
    if target is None:
        return []
    resolved = (
        options
        if options is not None
        else OneToOneOptions(window_days=window_days)
    )
    try:
        target_day = date.fromisoformat(target.date)
    except (TypeError, ValueError):
        return []
    target_amount = abs(target.amount)
    if target_amount <= tolerance:
        return []
    max_days = max(0, int(resolved.window_days))
    fields = [
        field
        for field in resolved.match_fields
        if field in ONE_TO_ONE_MATCH_FIELDS
    ]
    matches: list[int] = []
    for row in rows:
        if row.id == target_id or row.is_split_child:
            continue
        if not resolved.include_voided and row.voided:
            continue
        if abs(row.amount) <= tolerance:
            continue
        if abs(abs(row.amount) - target_amount) > tolerance:
            continue
        if resolved.require_same_sign and (
            (row.amount >= 0) != (target.amount >= 0)
        ):
            continue
        try:
            row_day = date.fromisoformat(row.date)
        except (TypeError, ValueError):
            continue
        if abs((row_day - target_day).days) > max_days:
            continue
        if any(
            not _one_to_one_field_matches(row, target, field)
            for field in fields
        ):
            continue
        matches.append(row.id)
    return matches


@dataclass(frozen=True, slots=True)
class StatementRow:
    """One normalised row from an import document."""

    index: int
    date: str
    amount: float
    payee: str = ""
    memo: str = ""
    status: str = ""


@dataclass(slots=True)
class StatementMatch:
    """A statement row, its selected ledger row, and the reason it matched."""

    statement: StatementRow
    ledger: TransactionRow | None
    amount_delta: float = 0.0
    days_delta: int = 0
    text_similarity: float = 0.0
    reason: str = ""


def statement_rows_from_plan(
    plan: CsvPlan, invert_credit_card: bool = False
) -> list[StatementRow]:
    """Normalise CSV rows using the standard import field names."""
    rows: list[StatementRow] = []
    for index, row in enumerate(plan.rows):
        parsed = parse_date(plan.value(row, "date"))
        amount = parse_amount(plan.value(row, "amount"))
        if parsed is None or amount is None or abs(amount) <= MATCH_TOLERANCE:
            continue
        if invert_credit_card:
            amount = -amount
        payee = plan.value(row, "payee")
        memo = plan.value(row, "memo")
        status = plan.value(row, "status")
        if not status:
            cleared, reconciled, remind, flagged, voided = statuses_from_row(
                plan, row
            )
            if voided:
                status = "Voided"
            elif reconciled:
                status = "Reconciled"
            elif remind:
                status = "Remind"
            elif flagged:
                status = "Flagged"
        rows.append(
            StatementRow(
                index=index,
                date=parsed.isoformat(),
                amount=float(amount),
                payee=payee,
                memo=memo,
                status=status,
            )
        )
    return rows


def statement_rows_in_range(
    rows: list[StatementRow], start: date, end: date
) -> list[StatementRow]:
    """Rows whose ``date`` falls inside the inclusive range."""
    selected: list[StatementRow] = []
    for row in rows:
        try:
            row_day = date.fromisoformat(row.date)
        except (TypeError, ValueError):
            continue
        if start <= row_day <= end:
            selected.append(row)
    return selected


def _row_text(payee: str, memo: str) -> str:
    return normalize(f"{payee} {memo}").strip()


def _similarity(first: str, second: str) -> float:
    if not first or not second:
        return 0.0
    return SequenceMatcher(None, first, second).ratio()


def _statement_target(row: StatementRow, account_id: int) -> TransactionRow:
    return TransactionRow(
        id=-1,
        account_id=account_id,
        account_name="",
        date=row.date,
        payee=row.payee,
        category_id=None,
        category_name="",
        category_color="",
        category_kind="",
        amount=row.amount,
        memo=row.memo,
    )


def _reason(
    statement: StatementRow,
    ledger: TransactionRow,
    amount_delta: float,
    days_delta: int,
    text_score: float,
) -> str:
    parts: list[str] = []
    if amount_delta > 0.0005:
        parts.append(f"amount Δ {amount_delta:.2f}")
    if (statement.amount >= 0) == (ledger.amount >= 0):
        parts.append("same sign")
    else:
        parts.append("opposite sign")
    parts.append("same date" if days_delta == 0 else f"{days_delta} d apart")
    if text_score >= 0.60:
        parts.append("text match")
    return " · ".join(parts)


def match_statement_rows(
    statement_rows: list[StatementRow],
    ledger_rows: list[TransactionRow],
    tolerance: float = MATCH_TOLERANCE,
) -> list[StatementMatch]:
    """Pair statement rows one-to-one with non-voided ledger rows.

    Absolute amounts must differ by at most ``tolerance``. Pairs are ranked by
    amount difference, same-sign preference, date distance, then payee/memo
    similarity. Greedy assignment prevents a statement row or ledger row from
    being used twice.
    """
    candidates = [
        row
        for row in ledger_rows
        if not row.is_split_child and not row.voided and abs(row.amount) > tolerance
    ]
    candidates_by_id = {row.id: row for row in candidates}
    account_id = candidates[0].account_id if candidates else 0
    pairs: list[tuple[tuple, StatementRow, TransactionRow, float, int, float]] = []

    for statement in statement_rows:
        target = _statement_target(statement, account_id)
        signed_ids = exact_amount_ids(
            candidates, set(), statement.amount, tolerance=tolerance
        )
        absolute_ids = one_to_one_match_ids(
            [target, *candidates],
            target.id,
            window_days=_CANDIDATE_WINDOW_DAYS,
            tolerance=tolerance,
        )
        for ledger_id in dict.fromkeys([*signed_ids, *absolute_ids]):
            ledger = candidates_by_id.get(ledger_id)
            if ledger is None:
                continue
            amount_delta = abs(abs(statement.amount) - abs(ledger.amount))
            if amount_delta > tolerance:
                continue
            try:
                statement_day = date.fromisoformat(statement.date)
                ledger_day = date.fromisoformat(ledger.date)
            except (TypeError, ValueError):
                continue
            days_delta = abs((statement_day - ledger_day).days)
            sign_penalty = 0 if (
                (statement.amount >= 0) == (ledger.amount >= 0)
            ) else 1
            text_score = _similarity(
                _row_text(statement.payee, statement.memo),
                _row_text(ledger.payee, ledger.memo),
            )
            key = (
                round(amount_delta, 6),
                sign_penalty,
                days_delta,
                -round(text_score, 6),
                statement.index,
                ledger.id,
            )
            pairs.append(
                (
                    key,
                    statement,
                    ledger,
                    amount_delta,
                    days_delta,
                    text_score,
                )
            )

    pairs.sort(key=lambda item: item[0])
    used_statements: set[int] = set()
    used_ledger: set[int] = set()
    by_statement: dict[int, StatementMatch] = {}
    for _key, statement, ledger, amount_delta, days_delta, text_score in pairs:
        if (
            statement.index in used_statements
            or ledger.id in used_ledger
        ):
            continue
        used_statements.add(statement.index)
        used_ledger.add(ledger.id)
        by_statement[statement.index] = StatementMatch(
            statement=statement,
            ledger=ledger,
            amount_delta=amount_delta,
            days_delta=days_delta,
            text_similarity=text_score,
            reason=_reason(
                statement,
                ledger,
                amount_delta,
                days_delta,
                text_score,
            ),
        )

    return [
        by_statement.get(
            statement.index,
            StatementMatch(
                statement=statement,
                ledger=None,
                reason="No amount match in range",
            ),
        )
        for statement in statement_rows
    ]
