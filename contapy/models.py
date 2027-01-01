"""Plain data containers shared by the store and the widgets."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(slots=True)
class Account:
    id: int
    name: str
    kind: str
    opening: float = 0.0
    unreconciled: int = 0
    sort_order: int = 0
    duplicate_window_enabled: bool = False
    duplicate_window_days: int = 7

    @property
    def warning(self) -> bool:
        """True when any posted transaction still needs reconciliation."""
        return self.unreconciled > 0


@dataclass(slots=True)
class Payee:
    id: int
    name: str
    notes: str = ""
    transaction_count: int = 0


@dataclass(slots=True)
class Category:
    id: int
    name: str
    kind: str = "expense"
    color: str = "#888888"
    sort_order: int = 0
    parent_id: int | None = None
    parent_name: str = ""

    @property
    def full_name(self) -> str:
        """HomeBank-style label, e.g. ``Bills : Electricity``."""
        return f"{self.parent_name} : {self.name}" if self.parent_name else self.name


def ordered_categories(categories: list[Category]) -> list[Category]:
    """Parents alphabetically, each followed by its alphabetically sorted subs."""
    by_parent: dict[int | None, list[Category]] = {}
    for category in categories:
        by_parent.setdefault(category.parent_id, []).append(category)
    ordered: list[Category] = []

    def emit(parent_id: int | None) -> None:
        for category in sorted(
            by_parent.pop(parent_id, []),
            key=lambda item: (item.name.casefold(), item.id),
        ):
            ordered.append(category)
            if parent_id is None:
                emit(category.id)

    emit(None)
    # Anything left over belongs to a category that no longer exists; keep it
    # visible at the end rather than dropping rows from the UI.
    for remaining in by_parent.values():
        ordered.extend(sorted(remaining, key=lambda item: item.name.casefold()))
    return ordered


@dataclass(slots=True)
class BudgetStatus:
    """Monthly budget progress for one category."""

    category_id: int
    category_name: str
    color: str
    budget: float
    spent: float
    trend: list[tuple[str, float]] = field(default_factory=list)

    @property
    def remaining(self) -> float:
        return self.budget - self.spent

    @property
    def ratio(self) -> float:
        return self.spent / self.budget if self.budget > 0 else 0.0

    @property
    def over(self) -> bool:
        return self.budget > 0 and self.spent > self.budget + 0.005


@dataclass(slots=True)
class Balance:
    account_id: int
    reconciled: float = 0.0
    cleared: float = 0.0
    today: float = 0.0
    future: float = 0.0


@dataclass(slots=True)
class Loan:
    """Contrato de crédito asociado a una cuenta de tipo Loan."""

    account_id: int
    account_name: str
    institution: str
    first_payment_date: str
    principal: float
    financed_principal: float
    contract_mode: str
    total_to_pay: float
    term_months: int
    annual_rate: float
    rate_type: str
    rate_includes_vat: bool
    cat: float | None
    late_rate: float
    grace_days: int
    opening_commission_pct: float
    commission_base: str
    commission_includes_vat: bool
    commission_timing: str
    commission_posted: bool
    prepay_partial_pct: float
    prepay_total_pct: float
    vat_rate: float
    payment_account_id: int
    payment_account_name: str
    payment: float
    notes: str = ""
    balance: float = 0.0
    paid_count: int = 0
    remaining_count: int = 0
    next_due: str = ""


@dataclass(slots=True)
class LoanInstallment:
    id: int
    account_id: int
    number: int
    due_date: str
    payment: float
    interest: float
    vat: float
    principal: float
    balance: float
    status: str = "pending"
    paid_date: str = ""
    paid_amount: float = 0.0
    paid_interest: float = 0.0
    paid_vat: float = 0.0
    paid_late_fee: float = 0.0
    paid_principal: float = 0.0
    payment_id: int | None = None

    @property
    def paid(self) -> bool:
        return self.status == "paid"


@dataclass(slots=True)
class LoanPayment:
    id: int
    account_id: int
    installment_id: int | None
    date: str
    amount: float
    interest: float
    vat: float
    late_fee: float
    principal: float
    commission: float = 0.0
    transfer_id: str = ""
    notes: str = ""


@dataclass(slots=True)
class LoanAlert:
    account_id: int
    account_name: str
    installment_number: int
    due_date: str
    days_until: int
    kind: str
    message: str
    late_fee: float = 0.0


@dataclass(slots=True)
class ScheduledItem:
    id: int
    account_id: int
    account_name: str
    next_date: str
    payee: str
    category_id: int | None
    category_name: str
    category_color: str
    amount: float
    memo: str = ""
    status: str = "scheduled"
    kind: str = "expense"
    source: str = "scheduled"


@dataclass(slots=True)
class SplitDraft:
    """One category allocation inside a split transaction."""

    category_id: int | None
    amount: float
    memo: str = ""
    tags: str = ""
    category_name: str = ""
    category_color: str = ""
    category_kind: str = "expense"
    id: int = 0


@dataclass(slots=True)
class TransactionRow:
    id: int
    account_id: int
    account_name: str
    date: str
    payee: str
    category_id: int | None
    category_name: str
    category_color: str
    category_kind: str
    amount: float
    memo: str = ""
    cleared: bool = True
    reconciled: bool = False
    remind: bool = False
    flagged: bool = False
    voided: bool = False
    payment: str = ""
    number: str = ""
    tags: str = ""
    source: str = ""
    transfer_id: str | None = None
    transfer_label: str = ""
    balance: float = 0.0
    splits: list[SplitDraft] = field(default_factory=list)
    is_split_child: bool = False
    split_parent_id: int | None = None
    split_id: int | None = None
    sort_order: int = 0
    refund_of_id: int | None = None
    refund_parent_label: str = ""
    refund_count: int = 0
    refunded_total: float = 0.0

    @property
    def split_count(self) -> int:
        return len(self.splits)


@dataclass(slots=True)
class Slice:
    name: str
    amount: float
    color: str
    percent: float = 0.0


@dataclass(slots=True)
class ReportRow:
    key: str
    label: str
    expense: float = 0.0
    income: float = 0.0
    color: str = ""
    sort_order: int = 0

    @property
    def total(self) -> float:
        return self.income + self.expense

    @property
    def magnitude(self) -> float:
        return abs(self.total)


@dataclass(slots=True)
class MonthFlow:
    year: int
    month: int
    label: str
    income: float
    expense: float

    @property
    def net(self) -> float:
        return self.income - self.expense


@dataclass(slots=True)
class TransactionDraft:
    date: str
    account_id: int
    payee: str
    category_id: int | None
    amount: float
    memo: str = ""
    cleared: bool = True
    reconciled: bool = False
    remind: bool = False
    flagged: bool = False
    voided: bool = False
    payment: str = ""
    number: str = ""
    tags: str = ""
    source: str = ""
    transfer_account_id: int | None = None
    transfer_id: str | None = None
    scheduled: bool = False
    splits: list[SplitDraft] = field(default_factory=list)


@dataclass(slots=True)
class RuleCondition:
    """One text and/or amount condition inside an assignment rule."""

    search: str = ""
    match_memo: bool = True
    match_payee: bool = False
    case_sensitive: bool = False
    regex: bool = False
    amount_enabled: bool = False
    amount_and: bool = True
    amount_op: str = "="
    amount: float = 0.0

    def text_matches(self, payee: str, memo: str) -> bool:
        """Whether the search text appears in the selected fields."""
        if not self.search:
            return False
        fields: list[str] = []
        if self.match_payee:
            fields.append(payee or "")
        if self.match_memo:
            fields.append(memo or "")
        if not fields:
            return False
        if self.regex:
            flags = 0 if self.case_sensitive else re.IGNORECASE
            try:
                pattern = re.compile(self.search, flags)
            except re.error:
                return False
            return any(pattern.search(value) for value in fields)
        if self.case_sensitive:
            return any(self.search in value for value in fields)
        needle = self.search.casefold()
        return any(needle in value.casefold() for value in fields)

    def amount_matches(self, amount: float) -> bool:
        """Whether the signed amount satisfies the optional filter."""
        if not self.amount_enabled:
            return False
        if self.amount_op == "-":
            return amount <= self.amount + 1e-9
        if self.amount_op == "+":
            return amount >= self.amount - 1e-9
        return abs(amount - self.amount) < 0.005

    def matches(self, payee: str, memo: str, amount: float) -> bool:
        """Match a transaction, combining this condition's text and amount."""
        has_text = bool(self.search) and (self.match_payee or self.match_memo)
        text_ok = self.text_matches(payee, memo) if has_text else None
        amount_ok = self.amount_matches(amount) if self.amount_enabled else None
        if amount_ok is None:
            return bool(text_ok)
        if text_ok is None:
            return amount_ok
        return (text_ok and amount_ok) if self.amount_and else (text_ok or amount_ok)

    def validate(self) -> None:
        """Raise ``ValueError`` for a condition that cannot match anything."""
        if not self.search and not self.amount_enabled:
            raise ValueError("Add search text or enable the amount condition.")
        if self.search and not (self.match_memo or self.match_payee):
            raise ValueError(
                "Choose at least one field to search in (Memo or Payee)."
            )
        if self.regex and self.search:
            try:
                re.compile(self.search)
            except re.error as error:
                raise ValueError(
                    f"Invalid regular expression: {error}"
                ) from error


@dataclass(slots=True)
class Rule:
    """A set of conditions plus the assignments applied to a transaction.

    ``conditions`` are combined using ``condition_mode``: ``any`` means OR and
    ``all`` means AND. Older callers can keep using the single-condition
    fields; they act as the first condition when ``conditions`` is empty.
    """

    id: int = 0
    name: str = ""
    enabled: bool = True
    sort_order: int = 0
    search: str = ""
    match_memo: bool = True
    match_payee: bool = False
    case_sensitive: bool = False
    regex: bool = False
    amount_enabled: bool = False
    amount_and: bool = True
    amount_op: str = "="
    amount: float = 0.0
    assign_payee: str = ""
    payee_overwrite: bool = False
    category_id: int | None = None
    category_overwrite: bool = False
    assign_payment: str = ""
    payment_overwrite: bool = False
    assign_tags: str = ""
    tags_overwrite: bool = False
    assign_memo: str = ""
    memo_overwrite: bool = False
    conditions: list[RuleCondition] = field(default_factory=list)
    condition_mode: str = "any"

    def legacy_condition(self) -> RuleCondition:
        """Build the single-condition form used by older rules and callers."""
        return RuleCondition(
            search=self.search,
            match_memo=self.match_memo,
            match_payee=self.match_payee,
            case_sensitive=self.case_sensitive,
            regex=self.regex,
            amount_enabled=self.amount_enabled,
            amount_and=self.amount_and,
            amount_op=self.amount_op,
            amount=self.amount,
        )

    def effective_conditions(self) -> list[RuleCondition]:
        """The configured conditions, falling back to the legacy fields."""
        return list(self.conditions) if self.conditions else [self.legacy_condition()]

    def text_matches(self, payee: str, memo: str) -> bool:
        """Whether the legacy search text appears in the selected fields."""
        return self.legacy_condition().text_matches(payee, memo)

    def amount_matches(self, amount: float) -> bool:
        """Whether the legacy amount filter matches the signed amount."""
        return self.legacy_condition().amount_matches(amount)

    def matches(self, payee: str, memo: str, amount: float) -> bool:
        """Match a transaction against any or all configured conditions."""
        results = [
            condition.matches(payee, memo, amount)
            for condition in self.effective_conditions()
        ]
        if self.condition_mode == "all":
            return all(results)
        return any(results)

    def validate(self) -> None:
        """Raise ``ValueError`` for a condition or assignment that cannot work."""
        if self.assign_memo.strip():
            raise ValueError(
                "Rules cannot change the memo: the memo identifies duplicate "
                "transactions."
            )
        conditions = self.effective_conditions()
        if not conditions:
            raise ValueError("Add at least one condition.")
        for index, condition in enumerate(conditions, 1):
            try:
                condition.validate()
            except ValueError as error:
                if len(conditions) > 1:
                    raise ValueError(
                        f"Condition {index}: {error}"
                    ) from error
                raise


@dataclass(slots=True)
class Template:
    """A saved set of assignment values applied directly to transactions.

    Unlike a :class:`Rule`, a template has no condition. Each text field is
    skipped when empty. ``overwrite`` replaces the current value; otherwise the
    value is only written where the transaction field is still empty.
    ``category_set`` distinguishes "leave the category alone" from "set
    Uncategorized".
    """

    id: int = 0
    name: str = ""
    sort_order: int = 0
    payee: str = ""
    payee_overwrite: bool = False
    category_id: int | None = None
    category_set: bool = False
    category_overwrite: bool = False
    payment: str = ""
    payment_overwrite: bool = False
    tags: str = ""
    tags_overwrite: bool = False
    tags_mode: str = ""  # "empty", "append" or "overwrite"
    # Kept only so older database rows load; templates never change the memo.
    memo: str = ""
    memo_mode: str = "empty"
    status: str = ""  # "", "none", "cleared", "reconciled", "remind", "flagged", "voided"

    def validate(self) -> None:
        if self.memo.strip():
            raise ValueError(
                "Templates cannot change the memo: the memo identifies "
                "duplicate transactions."
            )

    def has_values(self) -> bool:
        return bool(
            self.payee
            or self.category_set
            or self.payment
            or self.tags
            or self.status
        )


@dataclass(slots=True)
class UtilityMeter:
    """One electricity or water meter tracked by the utilities module."""

    id: int = 0
    name: str = ""
    kind: str = "Electricity"
    property: str = ""
    unit: str = "kWh"
    account_id: int | None = None
    category_id: int | None = None
    cycle_days: int = 30
    unit_rate: float = 0.0
    fixed_charge: float = 0.0
    meter_number: str = ""
    multiplier: float = 1.0
    sort_order: int = 0
    account_name: str = ""
    category_name: str = ""
    uuid: str = ""


@dataclass(slots=True)
class UtilityReading:
    """One daily meter reading."""

    id: int = 0
    meter_id: int = 0
    taken_on: str = ""
    value: float = 0.0
    note: str = ""
    uuid: str = ""
    source: str = ""
    ocr_text: str = ""
    ocr_confidence: float | None = None


@dataclass(slots=True)
class UtilityBill:
    """A ledger transaction linked to a meter's billing period."""

    id: int = 0
    meter_id: int = 0
    transaction_id: int | None = None
    period_start: str = ""
    period_end: str = ""
    usage: float = 0.0
    bill_amount: float = 0.0
    note: str = ""
    created_at: str = ""
    transaction_payee: str = ""
    transaction_date: str = ""
    transaction_memo: str = ""
