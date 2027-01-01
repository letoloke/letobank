"""SQLite persistence for accounts, transactions and schedules.

Everything the dashboard shows is derived from the ledger: account balances,
the category donut and the monthly income/expense bars.  No figures are stored
as display-only snapshots.
"""

from __future__ import annotations

import calendar
import csv
import json
from contextlib import contextmanager
import math
import os
import shutil
import sqlite3
import uuid
from datetime import datetime
from datetime import date, timedelta
from pathlib import Path

from .csv_io import (
    header_signature,
    normalize,
    normalize_for_duplicates,
    parse_amount,
    parse_date,
    read_csv_plan,
    statuses_from_row,
)
from .search_text import fold_search
from .models import (
    Account,
    Balance,
    BudgetStatus,
    Category,
    Loan,
    LoanAlert,
    LoanInstallment,
    LoanPayment,
    MonthFlow,
    Payee,
    ReportRow,
    Rule,
    RuleCondition,
    ScheduledItem,
    Slice,
    SplitDraft,
    Template,
    TransactionDraft,
    TransactionRow,
    UtilityBill,
    UtilityMeter,
    UtilityReading,
)
from .prestamos import (
    add_months,
    build_schedule,
    late_fee,
    monthly_payment,
    opening_commission,
)
from .loan_contract import LoanContract
from .omarchy import theme_category_color
from .paths import data_dir, is_windows

#: Marker for bulk updates that should leave a column untouched.  ``None`` is a
#: real value for nullable columns such as ``category_id``.
_UNCHANGED = object()

TRANSACTION_COLUMNS = (
    "id",
    "account_id",
    "date",
    "payee",
    "category_id",
    "amount",
    "memo",
    "cleared",
    "reconciled",
    "remind",
    "flagged",
    "voided",
    "payment",
    "number",
    "tags",
    "source",
    "transfer_id",
    "refund_of_id",
)

SPLIT_COLUMNS = (
    "id",
    "transaction_id",
    "category_id",
    "amount",
    "memo",
    "tags",
    "sort_order",
)

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL,
    opening         REAL NOT NULL DEFAULT 0,
    warning         INTEGER NOT NULL DEFAULT 0,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    last_reconciled TEXT,
    duplicate_window_enabled INTEGER NOT NULL DEFAULT 0,
    duplicate_window_days    INTEGER NOT NULL DEFAULT 7
);

CREATE TABLE IF NOT EXISTS categories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'expense',
    color       TEXT NOT NULL DEFAULT '#888888',
    sort_order  INTEGER NOT NULL DEFAULT 0,
    parent_id   INTEGER REFERENCES categories(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS budgets (
    category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
    amount      REAL NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS utility_meters (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'Electricity',
    property      TEXT NOT NULL DEFAULT '',
    unit          TEXT NOT NULL DEFAULT 'kWh',
    account_id    INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    category_id   INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    cycle_days    INTEGER NOT NULL DEFAULT 30,
    unit_rate     REAL NOT NULL DEFAULT 0,
    fixed_charge  REAL NOT NULL DEFAULT 0,
    meter_number  TEXT NOT NULL DEFAULT '',
    multiplier    REAL NOT NULL DEFAULT 1,
    sort_order    INTEGER NOT NULL DEFAULT 0,
    uuid          TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS utility_readings (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    meter_id       INTEGER NOT NULL REFERENCES utility_meters(id) ON DELETE CASCADE,
    taken_on       TEXT NOT NULL,
    value          REAL NOT NULL,
    note           TEXT NOT NULL DEFAULT '',
    uuid           TEXT NOT NULL DEFAULT '',
    source         TEXT NOT NULL DEFAULT '',
    ocr_text       TEXT NOT NULL DEFAULT '',
    ocr_confidence REAL,
    UNIQUE(meter_id, taken_on)
);

CREATE TABLE IF NOT EXISTS utility_bills (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    meter_id       INTEGER NOT NULL REFERENCES utility_meters(id) ON DELETE CASCADE,
    transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    period_start   TEXT NOT NULL DEFAULT '',
    period_end     TEXT NOT NULL DEFAULT '',
    usage          REAL NOT NULL DEFAULT 0,
    bill_amount    REAL NOT NULL DEFAULT 0,
    note           TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL DEFAULT ''
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_utility_bills_transaction
    ON utility_bills(transaction_id) WHERE transaction_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS personal_loans (
    account_id               INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    institution              TEXT NOT NULL DEFAULT '',
    first_payment_date       TEXT NOT NULL DEFAULT '',
    principal                REAL NOT NULL DEFAULT 0,
    financed_principal       REAL NOT NULL DEFAULT 0,
    contract_mode            TEXT NOT NULL DEFAULT 'estimate',
    total_to_pay             REAL NOT NULL DEFAULT 0,
    term_months              INTEGER NOT NULL DEFAULT 0,
    annual_rate              REAL NOT NULL DEFAULT 0,
    rate_type                TEXT NOT NULL DEFAULT 'fixed',
    rate_includes_vat        INTEGER NOT NULL DEFAULT 0,
    cat                      REAL,
    late_rate                REAL NOT NULL DEFAULT 0,
    grace_days               INTEGER NOT NULL DEFAULT 0,
    opening_commission_pct   REAL NOT NULL DEFAULT 0,
    commission_base          TEXT NOT NULL DEFAULT 'principal',
    commission_includes_vat  INTEGER NOT NULL DEFAULT 1,
    commission_timing        TEXT NOT NULL DEFAULT 'separate',
    commission_posted        INTEGER NOT NULL DEFAULT 0,
    prepay_partial_pct       REAL NOT NULL DEFAULT 0,
    prepay_total_pct         REAL NOT NULL DEFAULT 0,
    vat_rate                 REAL NOT NULL DEFAULT 0.16,
    payment_account_id       INTEGER NOT NULL REFERENCES accounts(id),
    interest_category_id     INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    vat_category_id          INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    late_fee_category_id     INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    prepay_fee_category_id   INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    payment                  REAL NOT NULL DEFAULT 0,
    notes                    TEXT NOT NULL DEFAULT '',
    created_at               TEXT NOT NULL DEFAULT '',
    updated_at               TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_loans_payment_account
    ON personal_loans(payment_account_id);

CREATE TABLE IF NOT EXISTS personal_loan_payments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id     INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    installment_id INTEGER,
    date           TEXT NOT NULL,
    amount         REAL NOT NULL DEFAULT 0,
    interest       REAL NOT NULL DEFAULT 0,
    vat            REAL NOT NULL DEFAULT 0,
    late_fee       REAL NOT NULL DEFAULT 0,
    principal      REAL NOT NULL DEFAULT 0,
    commission     REAL NOT NULL DEFAULT 0,
    transfer_id    TEXT NOT NULL DEFAULT '',
    notes          TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_loan_payments_account
    ON personal_loan_payments(account_id, date);

CREATE TABLE IF NOT EXISTS personal_loan_installments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id     INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    number         INTEGER NOT NULL,
    due_date       TEXT NOT NULL,
    payment        REAL NOT NULL DEFAULT 0,
    interest       REAL NOT NULL DEFAULT 0,
    vat            REAL NOT NULL DEFAULT 0,
    principal      REAL NOT NULL DEFAULT 0,
    balance        REAL NOT NULL DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'pending',
    paid_date      TEXT NOT NULL DEFAULT '',
    paid_amount    REAL NOT NULL DEFAULT 0,
    paid_interest  REAL NOT NULL DEFAULT 0,
    paid_vat       REAL NOT NULL DEFAULT 0,
    paid_late_fee  REAL NOT NULL DEFAULT 0,
    paid_principal REAL NOT NULL DEFAULT 0,
    payment_id     INTEGER REFERENCES personal_loan_payments(id) ON DELETE SET NULL,
    UNIQUE(account_id, number)
);

CREATE INDEX IF NOT EXISTS idx_loan_installments_account
    ON personal_loan_installments(account_id, due_date);

CREATE TABLE IF NOT EXISTS payees (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name  TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_payees_name
    ON payees(name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    date        TEXT NOT NULL,
    payee       TEXT NOT NULL DEFAULT '',
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    amount      REAL NOT NULL,
    memo        TEXT NOT NULL DEFAULT '',
    cleared     INTEGER NOT NULL DEFAULT 1,
    reconciled  INTEGER NOT NULL DEFAULT 0,
    remind      INTEGER NOT NULL DEFAULT 0,
    flagged     INTEGER NOT NULL DEFAULT 0,
    voided      INTEGER NOT NULL DEFAULT 0,
    payment     TEXT NOT NULL DEFAULT '',
    number      TEXT NOT NULL DEFAULT '',
    tags        TEXT NOT NULL DEFAULT '',
    source      TEXT NOT NULL DEFAULT '',
    transfer_id TEXT,
    uuid        TEXT,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    refund_of_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS transaction_splits (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    category_id    INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    amount         REAL NOT NULL,
    memo           TEXT NOT NULL DEFAULT '',
    tags           TEXT NOT NULL DEFAULT '',
    sort_order     INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_transaction_splits_transaction
    ON transaction_splits(transaction_id);

-- Reporting view: split parents contribute their split lines, while ordinary
-- transactions contribute themselves.
CREATE VIEW IF NOT EXISTS transaction_lines AS
SELECT t.id AS source_id,
       t.account_id AS account_id,
       t.date AS date,
       t.payee AS payee,
       s.category_id AS category_id,
       s.amount AS amount,
       s.memo AS memo,
       s.tags AS tags,
       t.source AS source,
       t.voided AS voided,
       t.cleared AS cleared,
       t.reconciled AS reconciled,
       t.remind AS remind,
       t.flagged AS flagged,
       t.payment AS payment,
       t.number AS number,
       t.transfer_id AS transfer_id,
       t.refund_of_id AS refund_of_id,
       1 AS is_split
FROM transactions t
JOIN transaction_splits s ON s.transaction_id = t.id
UNION ALL
SELECT t.id,
       t.account_id,
       t.date,
       t.payee,
       t.category_id,
       t.amount,
       t.memo,
       t.tags,
       t.source,
       t.voided,
       t.cleared,
       t.reconciled,
       t.remind,
       t.flagged,
       t.payment,
       t.number,
       t.transfer_id,
       t.refund_of_id,
       0
FROM transactions t
WHERE NOT EXISTS (
    SELECT 1 FROM transaction_splits s WHERE s.transaction_id = t.id
);

CREATE TABLE IF NOT EXISTS scheduled (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    next_date   TEXT NOT NULL,
    payee       TEXT NOT NULL DEFAULT '',
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    amount      REAL NOT NULL,
    memo        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'scheduled'
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS rules (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    name              TEXT NOT NULL DEFAULT '',
    enabled           INTEGER NOT NULL DEFAULT 1,
    sort_order        INTEGER NOT NULL DEFAULT 0,
    search            TEXT NOT NULL DEFAULT '',
    match_memo        INTEGER NOT NULL DEFAULT 1,
    match_payee       INTEGER NOT NULL DEFAULT 0,
    case_sensitive    INTEGER NOT NULL DEFAULT 0,
    regex             INTEGER NOT NULL DEFAULT 0,
    amount_enabled    INTEGER NOT NULL DEFAULT 0,
    amount_and        INTEGER NOT NULL DEFAULT 1,
    amount_op         TEXT NOT NULL DEFAULT '=',
    amount            REAL NOT NULL DEFAULT 0,
    conditions        TEXT NOT NULL DEFAULT '',
    condition_mode    TEXT NOT NULL DEFAULT 'any',
    assign_payee      TEXT NOT NULL DEFAULT '',
    payee_overwrite   INTEGER NOT NULL DEFAULT 0,
    category_id       INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    category_overwrite INTEGER NOT NULL DEFAULT 0,
    assign_payment    TEXT NOT NULL DEFAULT '',
    payment_overwrite INTEGER NOT NULL DEFAULT 0,
    assign_tags       TEXT NOT NULL DEFAULT '',
    tags_overwrite    INTEGER NOT NULL DEFAULT 0,
    assign_memo       TEXT NOT NULL DEFAULT '',
    memo_overwrite    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS templates (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    name               TEXT NOT NULL DEFAULT '',
    sort_order         INTEGER NOT NULL DEFAULT 0,
    payee              TEXT NOT NULL DEFAULT '',
    payee_overwrite    INTEGER NOT NULL DEFAULT 0,
    category_id        INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    category_set       INTEGER NOT NULL DEFAULT 0,
    category_overwrite INTEGER NOT NULL DEFAULT 0,
    payment            TEXT NOT NULL DEFAULT '',
    payment_overwrite  INTEGER NOT NULL DEFAULT 0,
    tags               TEXT NOT NULL DEFAULT '',
    tags_overwrite     INTEGER NOT NULL DEFAULT 0,
    tags_mode          TEXT NOT NULL DEFAULT '',
    memo               TEXT NOT NULL DEFAULT '',
    memo_mode          TEXT NOT NULL DEFAULT 'empty',
    status             TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS import_profiles (
    signature  TEXT PRIMARY KEY,
    headers    TEXT NOT NULL,
    mapping    TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);
CREATE INDEX IF NOT EXISTS idx_tx_account ON transactions(account_id);
CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions(category_id);
CREATE INDEX IF NOT EXISTS idx_sched_date ON scheduled(next_date);

-- Register existing free-text payees once, then keep the registry in sync.
INSERT OR IGNORE INTO payees(name)
SELECT DISTINCT TRIM(payee) FROM transactions WHERE TRIM(payee) <> ''
UNION
SELECT DISTINCT TRIM(payee) FROM scheduled WHERE TRIM(payee) <> '';

CREATE TRIGGER IF NOT EXISTS payees_after_transaction_insert
AFTER INSERT ON transactions
WHEN TRIM(NEW.payee) <> ''
BEGIN
    INSERT OR IGNORE INTO payees(name) VALUES (TRIM(NEW.payee));
END;

CREATE TRIGGER IF NOT EXISTS payees_after_transaction_update
AFTER UPDATE OF payee ON transactions
WHEN TRIM(NEW.payee) <> ''
BEGIN
    INSERT OR IGNORE INTO payees(name) VALUES (TRIM(NEW.payee));
END;

CREATE TRIGGER IF NOT EXISTS payees_after_scheduled_insert
AFTER INSERT ON scheduled
WHEN TRIM(NEW.payee) <> ''
BEGIN
    INSERT OR IGNORE INTO payees(name) VALUES (TRIM(NEW.payee));
END;

CREATE TRIGGER IF NOT EXISTS payees_after_scheduled_update
AFTER UPDATE OF payee ON scheduled
WHEN TRIM(NEW.payee) <> ''
BEGIN
    INSERT OR IGNORE INTO payees(name) VALUES (TRIM(NEW.payee));
END;

-- Transactions that land in a Loan account are automatically reconciled.
CREATE TRIGGER IF NOT EXISTS reconcile_loan_transaction_insert
AFTER INSERT ON transactions
WHEN (SELECT kind FROM accounts WHERE id = NEW.account_id) = 'Loan'
  AND (NEW.reconciled = 0 OR NEW.cleared = 0)
BEGIN
    UPDATE transactions SET cleared = 1, reconciled = 1 WHERE id = NEW.id;
END;

CREATE TRIGGER IF NOT EXISTS reconcile_loan_transaction_account
AFTER UPDATE OF account_id ON transactions
WHEN (SELECT kind FROM accounts WHERE id = NEW.account_id) = 'Loan'
  AND (NEW.reconciled = 0 OR NEW.cleared = 0)
BEGIN
    UPDATE transactions SET cleared = 1, reconciled = 1 WHERE id = NEW.id;
END;
"""

KIND_LABELS = ["Bank", "Cash", "Credit card", "Loan", "Savings"]

TRANSFER_TAG = "transfer"
LEGACY_SOURCE_TAGS = {
    "srccsv": "CSV",
    "srcairbnb": "Airbnb",
    "srcbooking": "Booking",
    "srcbanamex": "Banamex",
    "srcnubank": "Nubank",
    "srcmercadopago": "Mercado Pago",
    "srcletobankgo": "LetoBank GO",
}


def _legacy_source_label(tag: str) -> str:
    """Read an old permanent ``src…`` marker as a source label."""
    text = tag.strip(",;")
    key = text.casefold()
    if not key.startswith("src") or len(key) == 3:
        return ""
    return LEGACY_SOURCE_TAGS.get(key, text[3:])


def with_transfer_tag(tags: str) -> str:
    """Return tags with the permanent transfer tag included once."""
    parts = [
        part
        for part in (tags or "").split()
        if part.strip(",;").casefold() != TRANSFER_TAG
    ]
    return " ".join([*parts, TRANSFER_TAG]) if parts else TRANSFER_TAG


def _rule_condition_data(condition: RuleCondition) -> dict:
    """Serialise one rule condition for the ``rules.conditions`` JSON column."""
    return {
        "search": condition.search,
        "match_memo": 1 if condition.match_memo else 0,
        "match_payee": 1 if condition.match_payee else 0,
        "case_sensitive": 1 if condition.case_sensitive else 0,
        "regex": 1 if condition.regex else 0,
        "amount_enabled": 1 if condition.amount_enabled else 0,
        "amount_and": 1 if condition.amount_and else 0,
        "amount_op": condition.amount_op,
        "amount": float(condition.amount),
    }


def _rule_conditions_from_json(value: str) -> list[RuleCondition]:
    """Read conditions from a JSON column, ignoring malformed entries."""
    try:
        data = json.loads(value) if value else []
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    conditions: list[RuleCondition] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            conditions.append(
                RuleCondition(
                    search=str(item.get("search", "")),
                    match_memo=bool(item.get("match_memo", 1)),
                    match_payee=bool(item.get("match_payee", 0)),
                    case_sensitive=bool(item.get("case_sensitive", 0)),
                    regex=bool(item.get("regex", 0)),
                    amount_enabled=bool(item.get("amount_enabled", 0)),
                    amount_and=bool(item.get("amount_and", 1)),
                    amount_op=str(item.get("amount_op", "=")),
                    amount=float(item.get("amount", 0.0) or 0.0),
                )
            )
        except (TypeError, ValueError):
            continue
    return conditions


def _migrate_legacy_database(old_path: Path, new_path: Path) -> None:
    """Copy a pre-rename database to the ContaPy location on first run.

    Only runs when the ContaPy database does not exist yet and the old Budget
    one does. The original file is left untouched. A failed copy is rolled back
    so the next launch can try again.
    """
    if new_path.exists() or not old_path.exists():
        return

    copied: list[Path] = []
    try:
        new_path.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            source = old_path.with_name(old_path.name + suffix)
            if source.exists():
                target = new_path.with_name(new_path.name + suffix)
                shutil.copy2(source, target)
                copied.append(target)
    except OSError:
        for target in copied:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass


def default_db_path() -> Path:
    # CONTAPY_DB is the current name; BUDGET_DB is honoured for older setups.
    override = os.environ.get("CONTAPY_DB") or os.environ.get("BUDGET_DB")
    if override:
        return Path(override).expanduser()
    path = data_dir() / "contapy.db"
    if not is_windows():
        legacy_base = Path(
            os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")
        )
        _migrate_legacy_database(legacy_base / "budget" / "budget.db", path)
    return path


BACKUP_DIR_NAME = "dailylbaka"
IMPORT_BACKUP_DIR_NAME = "import-backups"
LAST_IMPORT_KEY = "last_import"
ImportAmountKey = tuple[int, str, str, float]
ImportFingerprint = tuple[int, str, str, str, float]
SMALL_AMOUNT_DUPLICATE_LIMIT = 0.05
IMPORT_AMOUNT_TOLERANCE = 0.9


def daily_backup_dir(db_path: str | Path) -> Path:
    """Folder for the automatic daily copies, beside the active database."""
    return Path(db_path).expanduser().parent / BACKUP_DIR_NAME


def import_backup_dir(db_path: str | Path) -> Path:
    """Folder for the full copies written before each import."""
    return Path(db_path).expanduser().parent / IMPORT_BACKUP_DIR_NAME


def _shift_month_start(day: date, months: int) -> date:
    """First day of the month ``months`` away from ``day``."""
    index = day.year * 12 + day.month - 1 + months
    year, month0 = divmod(index, 12)
    return date(year, month0 + 1, 1)


def _period_start(anchor: date, start_day: int) -> date:
    """First day of the budget period starting in ``anchor``'s month.

    Days that do not exist in a month are clamped to its last day, so a start
    day of 31 works in February.
    """
    last_day = calendar.monthrange(anchor.year, anchor.month)[1]
    return date(anchor.year, anchor.month, min(max(1, start_day), last_day))


def _budget_period(anchor: date, start_day: int) -> tuple[date, date]:
    """Inclusive ``(first, last)`` day of a budget period.

    The period is anchored to ``anchor``'s calendar month and runs from
    ``start_day`` to the day before the next month's start day. With the
    default start day of 1 it is simply the calendar month.
    """
    start = _period_start(anchor, start_day)
    next_start = _period_start(_shift_month_start(start, 1), start_day)
    return start, next_start - timedelta(days=1)


def normalize_status_flags(
    cleared: bool, reconciled: bool, voided: bool
) -> tuple[bool, bool, bool]:
    """Keep voided exclusive from cleared and reconciled states."""
    if voided:
        return False, False, True
    if reconciled:
        cleared = True
    return bool(cleared), bool(reconciled), False


def import_amount_key(
    account_id: int, amount: float, memo: str, payee: str
) -> ImportAmountKey:
    """Memo/payee + signed amount, without the date.

    Used by the optional per-account date window, where the same row may arrive
    with a slightly different posting date.
    """
    memo_key = normalize_for_duplicates(memo)
    if memo_key:
        kind, text = "memo", memo_key
    else:
        payee_key = normalize_for_duplicates(payee)
        if payee_key:
            kind, text = "payee", payee_key
        else:
            kind, text = "blank", ""
    return (int(account_id), kind, text, round(float(amount), 2))


def is_small_duplicate_amount(amount: float) -> bool:
    """Whether an amount is at or below the small-amount duplicate limit."""
    return (
        abs(round(float(amount), 2))
        <= SMALL_AMOUNT_DUPLICATE_LIMIT + 1e-9
    )


def duplicate_memos_match(first: str, second: str) -> bool:
    """Whether two bank memos describe the same transaction.

    One normalized memo may be wrapped with extra reference text (for example
    a leading numeric id or an ``AUT.`` suffix). The shorter memo must be a
    specific contiguous token sequence inside the longer one.
    """
    left = [
        part
        for part in normalize_for_duplicates(first).split()
        if part
    ]
    right = [
        part
        for part in normalize_for_duplicates(second).split()
        if part
    ]
    if not left or not right:
        return False
    if left == right:
        return True
    short, longer = (left, right) if len(left) <= len(right) else (right, left)
    if len(short) < 3 or len(" ".join(short)) < 12:
        return False
    size = len(short)
    return any(
        longer[start : start + size] == short
        for start in range(len(longer) - size + 1)
    )


def import_fingerprint(
    account_id: int, date_text: str, amount: float, memo: str, payee: str
) -> ImportFingerprint:
    """Identity used to spot CSV rows already present in a ledger.

    The memo is the primary field. Date and amount disambiguate recurring
    payments that happen to share a memo. When the memo is empty the payee is
    used instead, so rows without a description still get a useful check.
    """
    key = import_amount_key(account_id, amount, memo, payee)
    return (key[0], key[1], key[2], date_text, key[3])


_SYNC_STATUS_FLAGS: dict[str, dict[str, bool]] = {
    "none": {"cleared": False},
    "cleared": {"cleared": True},
    "reconciled": {"cleared": True, "reconciled": True},
    "remind": {"cleared": True, "remind": True},
    "flagged": {"cleared": True, "flagged": True},
    "voided": {"cleared": True, "voided": True},
}


class DataStore:
    def __init__(
        self, path: str | Path | None = None, seed: bool = True, prepare: bool = True
    ):
        self.path = Path(path).expanduser() if path else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        # A LAN sync request may briefly overlap a UI write; wait instead of
        # failing immediately with "database is locked".
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self.session_modified_ids: set[int] = set()
        self.session_go_ids: set[int] = set()
        self._transaction_change_depth = 0
        self._transaction_change_pending = False
        if prepare:
            self.conn.executescript(SCHEMA)
            self._migrate()
            self._migrate_utilities()
            self._refresh_transfer_tags()
            self._migrate_source_tags_to_column()
            self._normalize_void_statuses()
            self._reconcile_loan_transactions()
            self.conn.commit()
            if seed:
                from .seed import seed_if_empty

                if seed_if_empty(self.conn):
                    self.conn.commit()

    def _migrate(self) -> None:
        """Add ledger state columns to databases created before they existed."""
        category_columns = {
            row[1] for row in self.conn.execute("PRAGMA table_info(categories)")
        }
        if "parent_id" not in category_columns:
            self.conn.execute(
                "ALTER TABLE categories ADD COLUMN parent_id INTEGER "
                "REFERENCES categories(id) ON DELETE SET NULL"
            )
        account_columns = {
            row[1] for row in self.conn.execute("PRAGMA table_info(accounts)")
        }
        if "duplicate_window_enabled" not in account_columns:
            self.conn.execute(
                "ALTER TABLE accounts ADD COLUMN duplicate_window_enabled "
                "INTEGER NOT NULL DEFAULT 0"
            )
        if "duplicate_window_days" not in account_columns:
            self.conn.execute(
                "ALTER TABLE accounts ADD COLUMN duplicate_window_days "
                "INTEGER NOT NULL DEFAULT 7"
            )
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(transactions)")}
        if "reconciled" not in columns:
            self.conn.execute(
                "ALTER TABLE transactions ADD COLUMN reconciled INTEGER NOT NULL DEFAULT 0"
            )
            # Older builds had no separate reconcile concept; everything that
            # was cleared is treated as reconciled to keep balances stable.
            self.conn.execute("UPDATE transactions SET reconciled = cleared")
        if "remind" not in columns:
            self.conn.execute(
                "ALTER TABLE transactions ADD COLUMN remind INTEGER NOT NULL DEFAULT 0"
            )
        if "flagged" not in columns:
            self.conn.execute(
                "ALTER TABLE transactions ADD COLUMN flagged INTEGER NOT NULL DEFAULT 0"
            )
        if "voided" not in columns:
            self.conn.execute(
                "ALTER TABLE transactions ADD COLUMN voided INTEGER NOT NULL DEFAULT 0"
            )
        for name in ("payment", "number", "tags", "source"):
            if name not in columns:
                self.conn.execute(
                    f"ALTER TABLE transactions ADD COLUMN {name} TEXT NOT NULL DEFAULT ''"
                )
        if "transfer_id" not in columns:
            self.conn.execute("ALTER TABLE transactions ADD COLUMN transfer_id TEXT")
        if "uuid" not in columns:
            self.conn.execute("ALTER TABLE transactions ADD COLUMN uuid TEXT")
        if "sort_order" not in columns:
            self.conn.execute(
                "ALTER TABLE transactions ADD COLUMN sort_order "
                "INTEGER NOT NULL DEFAULT 0"
            )
        if "refund_of_id" not in columns:
            self.conn.execute(
                "ALTER TABLE transactions ADD COLUMN refund_of_id INTEGER "
                "REFERENCES transactions(id) ON DELETE SET NULL"
            )
        view_columns = {
            row[1]
            for row in self.conn.execute(
                "PRAGMA table_info(transaction_lines)"
            )
        }
        if view_columns and (
            "source" not in view_columns
            or "refund_of_id" not in view_columns
        ):
            self.conn.execute("DROP VIEW IF EXISTS transaction_lines")
            self.conn.executescript(SCHEMA)
        # Give every existing row a stable identity so the phone companion can
        # deduplicate what it sends without relying on the autoincrement id.
        self.conn.execute(
            "UPDATE transactions SET uuid = lower(hex(randomblob(16))) "
            "WHERE uuid IS NULL OR uuid = ''"
        )
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_tx_uuid "
            "ON transactions(uuid) WHERE uuid IS NOT NULL"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tx_transfer ON transactions(transfer_id)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tx_refund "
            "ON transactions(refund_of_id)"
        )
        template_columns = {
            row[1] for row in self.conn.execute("PRAGMA table_info(templates)")
        }
        if "status" not in template_columns:
            self.conn.execute(
                "ALTER TABLE templates ADD COLUMN status TEXT NOT NULL DEFAULT ''"
            )
        rule_columns = {
            row[1] for row in self.conn.execute("PRAGMA table_info(rules)")
        }
        if "assign_memo" in rule_columns:
            # The memo is the primary duplicate-detection field; legacy rule
            # memo assignments are retired so stored rows keep their original
            # bank descriptions.
            self.conn.execute(
                "UPDATE rules SET assign_memo='', memo_overwrite=0 "
                "WHERE assign_memo <> '' OR memo_overwrite <> 0"
            )
        if "memo" in template_columns:
            self.conn.execute(
                "UPDATE templates SET memo='', memo_mode='empty' "
                "WHERE memo <> '' OR COALESCE(memo_mode, '') NOT IN "
                "('', 'empty')"
            )
        if "tags_mode" not in template_columns:
            self.conn.execute(
                "ALTER TABLE templates ADD COLUMN tags_mode TEXT NOT NULL "
                "DEFAULT ''"
            )
        self.conn.execute(
            "UPDATE templates SET tags_mode = CASE "
            "WHEN tags_overwrite=1 THEN 'overwrite' ELSE 'empty' END "
            "WHERE tags_mode=''"
        )
        rule_columns = {
            row[1] for row in self.conn.execute("PRAGMA table_info(rules)")
        }
        if "conditions" not in rule_columns:
            self.conn.execute(
                "ALTER TABLE rules ADD COLUMN conditions TEXT NOT NULL DEFAULT ''"
            )
        if "condition_mode" not in rule_columns:
            self.conn.execute(
                "ALTER TABLE rules ADD COLUMN condition_mode TEXT NOT NULL "
                "DEFAULT 'any'"
            )
        loan_columns = {
            row[1] for row in self.conn.execute("PRAGMA table_info(personal_loans)")
        }
        if "commission_posted" not in loan_columns:
            self.conn.execute(
                "ALTER TABLE personal_loans ADD COLUMN commission_posted INTEGER NOT NULL "
                "DEFAULT 0"
            )
        if "financed_principal" not in loan_columns:
            self.conn.execute(
                "ALTER TABLE personal_loans ADD COLUMN financed_principal REAL "
                "NOT NULL DEFAULT 0"
            )
        if "contract_mode" not in loan_columns:
            self.conn.execute(
                "ALTER TABLE personal_loans ADD COLUMN contract_mode TEXT "
                "NOT NULL DEFAULT 'estimate'"
            )

    def _reconcile_loan_transactions(self) -> None:
        """Every posted transaction in a Loan account is reconciled."""
        self.conn.execute(
            "UPDATE transactions SET cleared=1, reconciled=1 "
            "WHERE account_id IN (SELECT id FROM accounts WHERE kind='Loan')"
        )

    def _refresh_transfer_tags(
        self, transaction_ids: list[int] | None = None
    ) -> None:
        """Keep the transfer tag on every transfer leg, including old rows."""
        rows: list[sqlite3.Row] = []
        if transaction_ids is None:
            rows = self.conn.execute(
                "SELECT id, tags FROM transactions WHERE transfer_id IS NOT NULL"
            ).fetchall()
        else:
            ids = sorted({int(value) for value in transaction_ids})
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows.extend(
                    self.conn.execute(
                        f"SELECT id, tags FROM transactions "
                        f"WHERE transfer_id IS NOT NULL AND id IN ({placeholders})",
                        chunk,
                    ).fetchall()
                )
        changed = False
        for row in rows:
            current = row["tags"] or ""
            tagged = with_transfer_tag(current)
            if tagged != current:
                self.conn.execute(
                    "UPDATE transactions SET tags=? WHERE id=?",
                    (tagged, row["id"]),
                )
                changed = True
        if changed:
            self.conn.commit()

    def _migrate_source_tags_to_column(self) -> None:
        """Move old permanent ``src…`` tags into the dedicated source column."""
        rows = self.conn.execute(
            "SELECT id, tags, source FROM transactions WHERE tags LIKE '%src%'"
        ).fetchall()
        changed = False
        for row in rows:
            parts = str(row["tags"] or "").split()
            labels = [
                label
                for label in (_legacy_source_label(part) for part in parts)
                if label
            ]
            if not labels:
                continue
            tags = " ".join(
                part for part in parts if not _legacy_source_label(part)
            )
            source = str(row["source"] or "").strip() or labels[0]
            self.conn.execute(
                "UPDATE transactions SET tags=?, source=? WHERE id=?",
                (tags, source, row["id"]),
            )
            changed = True
        if changed:
            self.conn.commit()

    def _normalize_void_statuses(self) -> None:
        """Voided rows cannot also be cleared or reconciled."""
        self.conn.execute(
            "UPDATE transactions SET cleared=0, reconciled=0 "
            "WHERE voided=1 AND (cleared<>0 OR reconciled<>0)"
        )

    # ---------------------------------------------------------------- basics
    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    def backup_to(self, path: str | Path) -> Path:
        """Write a consistent snapshot of this database to ``path``.

        The copy is written to a temporary file first and moved into place, so
        an interrupted save never leaves a half-written database behind. The
        live database stays open and usable throughout.
        """
        target = Path(path).expanduser()
        if target.resolve() == self.path.resolve():
            return self.path
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
        try:
            destination = sqlite3.connect(temporary)
            try:
                self.conn.backup(destination)
            finally:
                destination.close()
            os.replace(temporary, target)
        except BaseException:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        # A replaced database must not inherit stale sidecars from an older file.
        for suffix in ("-wal", "-shm"):
            try:
                target.with_name(target.name + suffix).unlink(missing_ok=True)
            except OSError:
                pass
        return target

    def ensure_daily_backup(
        self, directory: str | Path | None = None, day: date | None = None
    ) -> Path | None:
        """Create today's backup once; return its path only when newly written."""
        if directory is None:
            folder = daily_backup_dir(self.path)
        else:
            folder = Path(directory).expanduser()
        day = day or date.today()
        target = folder / f"{self.path.stem}-{day.isoformat()}.db"
        if target.exists():
            return None
        return self.backup_to(target)

    def backup_before_import(self, source: str | Path | None = None) -> Path:
        """Write a full, timestamped database copy before an import.

        The copy lives in ``import-backups`` beside the active database. The
        import is aborted by the caller when this raises.
        """
        folder = import_backup_dir(self.path)
        source_name = Path(source).stem if source else "import"
        label = "".join(
            char if char.isalnum() or char in "._-" else "-"
            for char in source_name
        ).strip("-._") or "import"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = folder / f"{self.path.stem}-{label}-{stamp}.db"
        counter = 2
        while target.exists():
            target = folder / (
                f"{self.path.stem}-{label}-{stamp}-{counter}.db"
            )
            counter += 1
        return self.backup_to(target)

    def last_import(self) -> dict | None:
        """The most recent main-window import, including its created row ids."""
        raw = self.get_setting(LAST_IMPORT_KEY)
        if not raw:
            return None
        try:
            record = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(record, dict):
            return None
        ids = [
            int(value)
            for value in record.get("ids", [])
            if str(value).isdigit()
        ]
        if not ids:
            return None
        record["ids"] = ids
        return record

    def record_last_import(
        self,
        path: str | Path,
        transaction_ids: list[int],
        *,
        backup_path: str | Path | None = None,
        added: int = 0,
        skipped: int = 0,
        duplicates: int = 0,
    ) -> None:
        record = {
            "path": str(path),
            "ids": [int(transaction_id) for transaction_id in transaction_ids],
            "backup": str(backup_path) if backup_path else "",
            "added": int(added),
            "skipped": int(skipped),
            "duplicates": int(duplicates),
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        self.set_setting(LAST_IMPORT_KEY, json.dumps(record))

    def clear_last_import(self) -> None:
        self.conn.execute(
            "DELETE FROM settings WHERE key=?", (LAST_IMPORT_KEY,)
        )
        self.conn.commit()

    def revert_last_import(self) -> int:
        """Delete every transaction created by the last main-window import."""
        record = self.last_import()
        if record is None:
            return 0
        ids = sorted(set(record.get("ids", [])))
        if not ids:
            self.clear_last_import()
            return 0

        transfer_ids: set[str] = set()
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            for row in self.conn.execute(
                f"SELECT DISTINCT transfer_id FROM transactions "
                f"WHERE id IN ({placeholders}) AND transfer_id IS NOT NULL",
                chunk,
            ):
                transfer_ids.add(str(row[0]))
        if transfer_ids:
            groups = sorted(transfer_ids)
            for start in range(0, len(groups), 500):
                chunk = groups[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                ids.extend(
                    int(row[0])
                    for row in self.conn.execute(
                        f"SELECT id FROM transactions "
                        f"WHERE transfer_id IN ({placeholders})",
                        chunk,
                    )
                )
        ids = sorted(set(ids))

        removed = 0
        with self.conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                cursor = self.conn.execute(
                    f"DELETE FROM transactions WHERE id IN ({placeholders})",
                    chunk,
                )
                removed += (
                    cursor.rowcount if cursor.rowcount >= 0 else len(chunk)
                )
        self.clear_last_import()
        if removed:
            self._notify_transaction_changed()
        return removed

    def _rows(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return list(self.conn.execute(sql, params))

    # -------------------------------------------------------------- accounts
    def accounts(self) -> list[Account]:
        # The warning marker is derived, not stored: an account needs
        # attention while it has posted transactions that are not reconciled.
        # Future-dated entries are excluded because they have not happened yet.
        today = date.today().isoformat()
        rows = self._rows(
            """
            SELECT a.id, a.name, a.kind, a.opening, a.sort_order,
                   a.duplicate_window_enabled, a.duplicate_window_days,
                   (
                       SELECT COUNT(*)
                       FROM transactions t
                       WHERE t.account_id = a.id
                         AND t.reconciled = 0
                         AND t.voided = 0
                         AND t.date <= ?
                   ) AS unreconciled
            FROM accounts a
            ORDER BY a.sort_order, a.id
            """,
            (today,),
        )
        return [
            Account(
                id=r["id"],
                name=r["name"],
                kind=r["kind"],
                opening=float(r["opening"]),
                unreconciled=int(r["unreconciled"] or 0),
                sort_order=r["sort_order"],
                duplicate_window_enabled=bool(r["duplicate_window_enabled"]),
                duplicate_window_days=int(r["duplicate_window_days"]),
            )
            for r in rows
        ]

    def account(self, account_id: int) -> Account | None:
        for account in self.accounts():
            if account.id == account_id:
                return account
        return None

    def add_account(
        self,
        name: str,
        kind: str,
        opening: float = 0.0,
        duplicate_window_enabled: bool = False,
        duplicate_window_days: int = 7,
    ) -> int:
        row = self.conn.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM accounts").fetchone()
        cur = self.conn.execute(
            "INSERT INTO accounts(name, kind, opening, sort_order, "
            "duplicate_window_enabled, duplicate_window_days) "
            "VALUES (?,?,?,?,?,?)",
            (
                name.strip(),
                kind,
                float(opening),
                row[0],
                1 if duplicate_window_enabled else 0,
                max(1, int(duplicate_window_days)),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_account(
        self,
        account_id: int,
        name: str,
        kind: str,
        opening: float,
        duplicate_window_enabled: bool = False,
        duplicate_window_days: int = 7,
    ) -> None:
        self.conn.execute(
            "UPDATE accounts SET name=?, kind=?, opening=?, "
            "duplicate_window_enabled=?, duplicate_window_days=? WHERE id=?",
            (
                name.strip(),
                kind,
                float(opening),
                1 if duplicate_window_enabled else 0,
                max(1, int(duplicate_window_days)),
                account_id,
            ),
        )
        if kind != "Loan":
            self.conn.execute(
                "DELETE FROM personal_loan_installments WHERE account_id=?",
                (account_id,),
            )
            self.conn.execute(
                "DELETE FROM personal_loan_payments WHERE account_id=?",
                (account_id,),
            )
            self.conn.execute(
                "DELETE FROM personal_loans WHERE account_id=?", (account_id,)
            )
        else:
            self._reconcile_loan_transactions()
        self.conn.commit()

    def delete_account(self, account_id: int) -> None:
        loan_ids = [
            int(row["account_id"])
            for row in self.conn.execute(
                "SELECT account_id FROM personal_loans "
                "WHERE account_id=? OR payment_account_id=?",
                (account_id, account_id),
            )
        ]
        for loan_id in loan_ids:
            self.conn.execute(
                "DELETE FROM personal_loan_installments WHERE account_id=?",
                (loan_id,),
            )
            self.conn.execute(
                "DELETE FROM personal_loan_payments WHERE account_id=?",
                (loan_id,),
            )
            self.conn.execute(
                "DELETE FROM personal_loans WHERE account_id=?", (loan_id,)
            )
        self.conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        self.conn.commit()

    def move_account(self, account_id: int, direction: int) -> None:
        account = self.account(account_id)
        if account is None:
            return
        siblings = [a for a in self.accounts() if a.kind == account.kind]
        index = next((i for i, a in enumerate(siblings) if a.id == account_id), -1)
        target = index + direction
        if index < 0 or target < 0 or target >= len(siblings):
            return
        siblings[index], siblings[target] = siblings[target], siblings[index]
        for order, item in enumerate(siblings):
            self.conn.execute("UPDATE accounts SET sort_order=? WHERE id=?", (order, item.id))
        self.conn.commit()

    # ---------------------------------------------------------------- loans
    def loans(self) -> list[Loan]:
        """Configured loans with their balance and installment status."""
        result: list[Loan] = []
        for row in self._rows(
            "SELECT account_id FROM personal_loans ORDER BY account_id"
        ):
            loan = self.loan(int(row["account_id"]))
            if loan is not None:
                result.append(loan)
        return result

    def loan(self, account_id: int) -> Loan | None:
        row = self.conn.execute(
            """
            SELECT l.*, a.name AS account_name,
                   p.name AS payment_account_name
            FROM personal_loans l
            JOIN accounts a ON a.id = l.account_id
            JOIN accounts p ON p.id = l.payment_account_id
            WHERE l.account_id=?
            """,
            (account_id,),
        ).fetchone()
        if row is None:
            return None
        installments = self.loan_installments(account_id)
        paid = [item for item in installments if item.status == "paid"]
        pending = [item for item in installments if item.status != "paid"]
        balance = self.balances().get(account_id)
        return Loan(
            account_id=int(row["account_id"]),
            account_name=str(row["account_name"]),
            institution=str(row["institution"] or row["account_name"]),
            first_payment_date=str(row["first_payment_date"]),
            principal=float(row["principal"]),
            financed_principal=float(row["financed_principal"] or row["principal"]),
            contract_mode=str(row["contract_mode"] or "estimate"),
            total_to_pay=float(row["total_to_pay"]),
            term_months=int(row["term_months"]),
            annual_rate=float(row["annual_rate"]),
            rate_type=str(row["rate_type"] or "fixed"),
            rate_includes_vat=bool(row["rate_includes_vat"]),
            cat=float(row["cat"]) if row["cat"] is not None else None,
            late_rate=float(row["late_rate"]),
            grace_days=int(row["grace_days"]),
            opening_commission_pct=float(row["opening_commission_pct"]),
            commission_base=str(row["commission_base"] or "principal"),
            commission_includes_vat=bool(row["commission_includes_vat"]),
            commission_timing=str(row["commission_timing"] or "separate"),
            commission_posted=bool(row["commission_posted"]),
            prepay_partial_pct=float(row["prepay_partial_pct"]),
            prepay_total_pct=float(row["prepay_total_pct"]),
            vat_rate=float(row["vat_rate"]),
            payment_account_id=int(row["payment_account_id"]),
            payment_account_name=str(row["payment_account_name"]),
            payment=float(row["payment"]),
            notes=str(row["notes"] or ""),
            balance=(
                max(0.0, -balance.today) if balance is not None else 0.0
            ),
            paid_count=len(paid),
            remaining_count=len(pending),
            next_due=pending[0].due_date if pending else "",
        )

    def loan_installments(self, account_id: int) -> list[LoanInstallment]:
        rows = self._rows(
            "SELECT * FROM personal_loan_installments WHERE account_id=? "
            "ORDER BY number, id",
            (account_id,),
        )
        return [
            LoanInstallment(
                id=int(r["id"]),
                account_id=int(r["account_id"]),
                number=int(r["number"]),
                due_date=str(r["due_date"]),
                payment=float(r["payment"]),
                interest=float(r["interest"]),
                vat=float(r["vat"]),
                principal=float(r["principal"]),
                balance=float(r["balance"]),
                status=str(r["status"]),
                paid_date=str(r["paid_date"] or ""),
                paid_amount=float(r["paid_amount"]),
                paid_interest=float(r["paid_interest"]),
                paid_vat=float(r["paid_vat"]),
                paid_late_fee=float(r["paid_late_fee"]),
                paid_principal=float(r["paid_principal"]),
                payment_id=(
                    int(r["payment_id"])
                    if r["payment_id"] is not None
                    else None
                ),
            )
            for r in rows
        ]

    def loan_installment(
        self, account_id: int, installment_id: int
    ) -> LoanInstallment | None:
        for item in self.loan_installments(account_id):
            if item.id == installment_id:
                return item
        return None

    def loan_payments(self, account_id: int) -> list[LoanPayment]:
        rows = self._rows(
            "SELECT * FROM personal_loan_payments WHERE account_id=? "
            "ORDER BY date, id",
            (account_id,),
        )
        return [
            LoanPayment(
                id=int(r["id"]),
                account_id=int(r["account_id"]),
                installment_id=(
                    int(r["installment_id"])
                    if r["installment_id"] is not None
                    else None
                ),
                date=str(r["date"]),
                amount=float(r["amount"]),
                interest=float(r["interest"]),
                vat=float(r["vat"]),
                late_fee=float(r["late_fee"]),
                principal=float(r["principal"]),
                commission=float(r["commission"]),
                transfer_id=str(r["transfer_id"] or ""),
                notes=str(r["notes"] or ""),
            )
            for r in rows
        ]

    def add_loan(
        self,
        institution: str,
        principal: float,
        total_to_pay: float,
        term_months: int,
        first_payment_date: str,
        payment_account_id: int,
        *,
        annual_rate: float = 0.0,
        rate_type: str = "fixed",
        rate_includes_vat: bool = False,
        cat: float | None = None,
        late_rate: float = 0.0,
        grace_days: int = 0,
        opening_commission_pct: float = 0.0,
        commission_base: str = "principal",
        commission_includes_vat: bool = True,
        commission_timing: str = "separate",
        prepay_partial_pct: float = 0.0,
        prepay_total_pct: float = 0.0,
        vat_rate: float = 0.16,
        payment: float = 0.0,
        notes: str = "",
        account_id: int | None = None,
    ) -> int:
        """Create the Loan account, contract and installments."""
        name = institution.strip()
        if not name:
            raise ValueError("Institution name is required.")
        principal = round(float(principal), 2)
        total_to_pay = round(float(total_to_pay), 2)
        term_months = int(term_months)
        if principal <= 0:
            raise ValueError("The loan amount must be greater than zero.")
        if total_to_pay <= 0:
            raise ValueError("The total to pay must be greater than zero.")
        if term_months <= 0:
            raise ValueError("The term must have at least one payment.")
        if payment_account_id is None:
            raise ValueError("Choose a valid payment account.")
        payment_account = self.account(int(payment_account_id))
        if payment_account is None or payment_account.kind == "Loan":
            raise ValueError("Choose a valid payment account.")
        payment = (
            round(float(payment), 2)
            if payment > 0
            else monthly_payment(total_to_pay, term_months)
        )
        rows = build_schedule(
            principal,
            annual_rate,
            rate_includes_vat,
            vat_rate,
            total_to_pay,
            term_months,
            payment,
            date.fromisoformat(first_payment_date),
        )

        existing = {account.name.casefold() for account in self.accounts()}
        if account_id is None:
            if name.casefold() in existing:
                raise ValueError(f"An account named “{name}” already exists.")
            account_id = self.add_account(name, "Loan", -principal)
        else:
            account = self.account(account_id)
            if account is None or account.kind != "Loan":
                raise ValueError("The account is not a Loan account.")
            if self.loan(account_id) is not None:
                raise ValueError("This account already has a contract.")
            has_transactions = self.conn.execute(
                "SELECT 1 FROM transactions WHERE account_id=? LIMIT 1",
                (account_id,),
            ).fetchone()
            if not has_transactions:
                self.conn.execute(
                    "UPDATE accounts SET opening=? WHERE id=?",
                    (-principal, account_id),
                )

        interest_id = self.ensure_category("Interest", "expense")
        vat_id = self.ensure_category("VAT", "expense")
        late_id = self.ensure_category("Late fees", "expense")
        prepay_id = self.ensure_category("Prepayment fees", "expense")
        now = datetime.now().isoformat(timespec="seconds")
        self.conn.execute(
            """
            INSERT INTO personal_loans(
                account_id, institution, first_payment_date, principal,
                financed_principal, contract_mode,
                total_to_pay, term_months, annual_rate, rate_type,
                rate_includes_vat, cat, late_rate, grace_days,
                opening_commission_pct, commission_base,
                commission_includes_vat, commission_timing,
                prepay_partial_pct, prepay_total_pct, vat_rate,
                payment_account_id, interest_category_id, vat_category_id,
                late_fee_category_id, prepay_fee_category_id, payment,
                notes, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                account_id,
                name,
                first_payment_date,
                principal,
                principal,
                "estimate",
                total_to_pay,
                term_months,
                float(annual_rate),
                rate_type,
                1 if rate_includes_vat else 0,
                cat,
                float(late_rate),
                int(grace_days),
                float(opening_commission_pct),
                commission_base,
                1 if commission_includes_vat else 0,
                commission_timing,
                float(prepay_partial_pct),
                float(prepay_total_pct),
                float(vat_rate),
                payment_account_id,
                interest_id,
                vat_id,
                late_id,
                prepay_id,
                payment,
                notes.strip(),
                now,
                now,
            ),
        )
        self._insert_installments(account_id, rows)
        self.conn.commit()
        return account_id

    def add_loan_from_table(
        self,
        contract: LoanContract,
        name: str,
        payment_account_id: int,
    ) -> int:
        """Create a loan using the official amortization table from a PDF."""
        name = name.strip()
        if not name:
            raise ValueError("Institution name is required.")
        if not contract.installments:
            raise ValueError("The contract has no amortization table.")
        existing = {account.name.casefold() for account in self.accounts()}
        if name.casefold() in existing:
            raise ValueError(f"An account named “{name}” already exists.")
        payment_account = self.account(int(payment_account_id))
        if payment_account is None or payment_account.kind == "Loan":
            raise ValueError("Choose a valid payment account.")

        account_id = self.add_account(
            name, "Loan", -contract.financed_principal
        )
        interest_id = self.ensure_category("Interest", "expense")
        vat_id = self.ensure_category("VAT", "expense")
        late_id = self.ensure_category("Late fees", "expense")
        prepay_id = self.ensure_category("Prepayment fees", "expense")
        now = datetime.now().isoformat(timespec="seconds")
        notes = f"Mercado Pago loan {contract.loan_number}".strip()
        self.conn.execute(
            """
            INSERT INTO personal_loans(
                account_id, institution, first_payment_date, principal,
                financed_principal, contract_mode, total_to_pay,
                term_months, annual_rate, rate_type, rate_includes_vat,
                cat, late_rate, grace_days, opening_commission_pct,
                commission_base, commission_includes_vat, commission_timing,
                prepay_partial_pct, prepay_total_pct, vat_rate,
                payment_account_id, interest_category_id, vat_category_id,
                late_fee_category_id, prepay_fee_category_id, payment,
                notes, created_at, updated_at
            ) VALUES (
                :account_id, :institution, :first_payment, :principal,
                :financed_principal, 'official', :total_to_pay,
                :term_months, :annual_rate, 'fixed', 0,
                :cat, :late_rate, 0, :commission_pct,
                'principal', 1, :commission_timing,
                :prepay_partial, :prepay_total, :vat_rate,
                :payment_account_id, :interest_id, :vat_id,
                :late_id, :prepay_id, :payment,
                :notes, :created_at, :updated_at
            )
            """,
            {
                "account_id": account_id,
                "institution": name,
                "first_payment": contract.first_payment_date.isoformat(),
                "principal": contract.principal,
                "financed_principal": contract.financed_principal,
                "total_to_pay": contract.total_to_pay,
                "term_months": contract.term_months,
                "annual_rate": contract.annual_rate,
                "cat": contract.cat,
                "late_rate": contract.late_rate,
                "commission_pct": contract.opening_commission_pct,
                "commission_timing": (
                    "financed"
                    if contract.commission_financed
                    else "separate"
                ),
                "prepay_partial": contract.prepay_partial_pct,
                "prepay_total": contract.prepay_total_pct,
                "vat_rate": contract.vat_rate,
                "payment_account_id": int(payment_account_id),
                "interest_id": interest_id,
                "vat_id": vat_id,
                "late_id": late_id,
                "prepay_id": prepay_id,
                "payment": contract.payment,
                "notes": notes,
                "created_at": now,
                "updated_at": now,
            },
        )
        balance = round(contract.financed_principal, 2)
        for installment in contract.installments:
            balance = round(balance - installment.capital, 2)
            self.conn.execute(
                """
                INSERT INTO personal_loan_installments(
                    account_id, number, due_date, payment, interest, vat,
                    principal, balance, status
                ) VALUES (?,?,?,?,?,?,?,?, 'pending')
                """,
                (
                    account_id,
                    installment.number,
                    installment.due_date.isoformat(),
                    installment.payment,
                    installment.interest,
                    installment.vat,
                    installment.capital,
                    balance,
                ),
            )
        self.conn.commit()
        return account_id

    def apply_contract_table(
        self, account_id: int, contract: LoanContract
    ) -> None:
        """Replace an estimated loan with an official contract table."""
        loan = self.loan(account_id)
        if loan is None:
            raise ValueError("The loan does not exist.")
        if loan.contract_mode == "official":
            raise ValueError(
                "This loan already uses an official contract table."
            )
        if not contract.installments:
            raise ValueError("The contract has no amortization table.")
        installments = self.loan_installments(account_id)
        paid = [item for item in installments if item.status == "paid"]
        paid_by_number = {item.number: item for item in paid}
        numbers = {row.number for row in contract.installments}
        if any(number not in numbers for number in paid_by_number):
            raise ValueError(
                "The paid installments do not match the contract table."
            )
        payments = {item.id: item for item in self.loan_payments(account_id)}
        ledger: dict[int, int] = {}
        for item in paid:
            if item.payment_id is None:
                continue
            payment = payments.get(item.payment_id)
            if payment is None:
                continue
            old_cost = round(payment.interest + payment.vat, 2)
            if old_cost <= 0.005:
                continue
            matches = self._rows(
                """
                SELECT id FROM transactions
                WHERE account_id=? AND date=? AND tags='loan' AND voided=0
                  AND amount < 0 AND lower(memo) LIKE '%interest%'
                  AND ABS(amount + ?) < 0.02
                ORDER BY id
                """,
                (account_id, payment.date, old_cost),
            )
            if len(matches) != 1:
                raise ValueError(
                    "Could not match the interest transaction for the payment "
                    f"on {payment.date}. Correct the loan manually."
                )
            ledger[item.payment_id] = int(matches[0]["id"])

        now = datetime.now().isoformat(timespec="seconds")
        self.conn.execute(
            """
            UPDATE personal_loans SET
                first_payment_date=?, principal=?, financed_principal=?,
                contract_mode='official', total_to_pay=?, term_months=?,
                annual_rate=?, rate_type='fixed', rate_includes_vat=0,
                cat=?, late_rate=?, grace_days=?, opening_commission_pct=?,
                commission_base='principal', commission_includes_vat=1,
                commission_timing=?, prepay_partial_pct=?, prepay_total_pct=?,
                vat_rate=?, payment=?, notes=?, updated_at=?
            WHERE account_id=?
            """,
            (
                contract.first_payment_date.isoformat(),
                contract.principal,
                contract.financed_principal,
                contract.total_to_pay,
                contract.term_months,
                contract.annual_rate,
                contract.cat,
                contract.late_rate,
                0,
                contract.opening_commission_pct,
                (
                    "financed"
                    if contract.commission_financed
                    else "separate"
                ),
                contract.prepay_partial_pct,
                contract.prepay_total_pct,
                contract.vat_rate,
                contract.payment,
                f"Mercado Pago loan {contract.loan_number}".strip(),
                now,
                account_id,
            ),
        )
        self.conn.execute(
            "UPDATE accounts SET opening=? WHERE id=?",
            (-contract.financed_principal, account_id),
        )
        self.conn.execute(
            "DELETE FROM personal_loan_installments WHERE account_id=?",
            (account_id,),
        )
        balance = round(contract.financed_principal, 2)
        for row in contract.installments:
            balance = round(balance - row.capital, 2)
            old = paid_by_number.get(row.number)
            if old is None:
                self.conn.execute(
                    """
                    INSERT INTO personal_loan_installments(
                        account_id, number, due_date, payment, interest, vat,
                        principal, balance, status
                    ) VALUES (?,?,?,?,?,?,?,?, 'pending')
                    """,
                    (
                        account_id,
                        row.number,
                        row.due_date.isoformat(),
                        row.payment,
                        row.interest,
                        row.vat,
                        row.capital,
                        balance,
                    ),
                )
                continue
            payment = (
                payments.get(old.payment_id)
                if old.payment_id is not None
                else None
            )
            paid_principal = row.capital
            if payment is not None:
                paid_principal = round(
                    payment.amount
                    - row.interest
                    - row.vat
                    - payment.late_fee,
                    2,
                )
                self.conn.execute(
                    """
                    UPDATE personal_loan_payments SET
                        interest=?, vat=?, principal=?
                    WHERE id=?
                    """,
                    (
                        row.interest,
                        row.vat,
                        paid_principal,
                        payment.id,
                    ),
                )
            cursor = self.conn.execute(
                """
                INSERT INTO personal_loan_installments(
                    account_id, number, due_date, payment, interest, vat,
                    principal, balance, status, paid_date, paid_amount,
                    paid_interest, paid_vat, paid_late_fee, paid_principal,
                    payment_id
                ) VALUES (?,?,?,?,?,?,?,?, 'paid', ?,?,?,?,?,?,?)
                """,
                (
                    account_id,
                    row.number,
                    row.due_date.isoformat(),
                    row.payment,
                    row.interest,
                    row.vat,
                    row.capital,
                    balance,
                    old.paid_date,
                    old.paid_amount,
                    row.interest,
                    row.vat,
                    old.paid_late_fee,
                    paid_principal,
                    old.payment_id,
                ),
            )
            if old.payment_id is not None:
                self.conn.execute(
                    "UPDATE personal_loan_payments SET installment_id=? "
                    "WHERE id=?",
                    (int(cursor.lastrowid), old.payment_id),
                )
                expense_id = ledger.get(old.payment_id)
                if expense_id is not None:
                    self._update_loan_expense(
                        expense_id,
                        row.interest,
                        row.vat,
                        old.paid_late_fee,
                    )
        self.conn.commit()

    def _update_loan_expense(
        self,
        expense_id: int,
        interest: float,
        vat: float,
        late_fee: float,
    ) -> None:
        cost = round(interest + vat + late_fee, 2)
        self.conn.execute(
            "UPDATE transactions SET amount=? WHERE id=?",
            (-cost, expense_id),
        )
        splits: list[SplitDraft] = []
        if interest > 0.005:
            splits.append(
                SplitDraft(
                    category_id=self.ensure_category("Interest", "expense"),
                    amount=-round(interest, 2),
                    memo="Interest",
                )
            )
        if vat > 0.005:
            splits.append(
                SplitDraft(
                    category_id=self.ensure_category("VAT", "expense"),
                    amount=-round(vat, 2),
                    memo="VAT",
                )
            )
        if late_fee > 0.005:
            splits.append(
                SplitDraft(
                    category_id=self.ensure_category("Late fees", "expense"),
                    amount=-round(late_fee, 2),
                    memo="Late fee",
                )
            )
        self._insert_splits(expense_id, splits)

    def update_loan(
        self,
        account_id: int,
        institution: str,
        principal: float,
        total_to_pay: float,
        term_months: int,
        first_payment_date: str,
        payment_account_id: int,
        *,
        annual_rate: float = 0.0,
        rate_type: str = "fixed",
        rate_includes_vat: bool = False,
        cat: float | None = None,
        late_rate: float = 0.0,
        grace_days: int = 0,
        opening_commission_pct: float = 0.0,
        commission_base: str = "principal",
        commission_includes_vat: bool = True,
        commission_timing: str = "separate",
        prepay_partial_pct: float = 0.0,
        prepay_total_pct: float = 0.0,
        vat_rate: float = 0.16,
        payment: float = 0.0,
        notes: str = "",
    ) -> None:
        loan = self.loan(account_id)
        if loan is None:
            raise ValueError("The loan does not exist.")
        if loan.contract_mode == "official":
            raise ValueError(
                "This loan uses an official contract table and cannot be "
                "recalculated."
            )
        principal = round(float(principal), 2)
        total_to_pay = round(float(total_to_pay), 2)
        term_months = int(term_months)
        payment = (
            round(float(payment), 2)
            if payment > 0
            else monthly_payment(total_to_pay, term_months)
        )
        payments = self.loan_payments(account_id)
        if payments:
            # Keep the original principal and opening balance once payments
            # exist; the user corrects the payment, not the history.
            principal = loan.principal
            total_to_pay = max(total_to_pay, principal)
        if payment_account_id is None:
            raise ValueError("Choose a valid payment account.")
        payment_account = self.account(int(payment_account_id))
        if payment_account is None or payment_account.kind == "Loan":
            raise ValueError("Choose a valid payment account.")

        pending = []
        balance = 0.0
        next_due = date.fromisoformat(first_payment_date)
        if payments:
            pending = [
                item
                for item in self.loan_installments(account_id)
                if item.status != "paid"
            ]
            if pending:
                balance = max(0.0, -self.balances()[account_id].today)
                next_due = date.fromisoformat(pending[0].due_date)
                if balance > 0.005:
                    build_schedule(
                        balance,
                        annual_rate,
                        rate_includes_vat,
                        vat_rate,
                        total_to_pay,
                        len(pending),
                        payment,
                        next_due,
                    )
        else:
            rows = build_schedule(
                principal,
                annual_rate,
                rate_includes_vat,
                vat_rate,
                total_to_pay,
                term_months,
                payment,
                date.fromisoformat(first_payment_date),
            )
        now = datetime.now().isoformat(timespec="seconds")
        self.conn.execute(
            """
            UPDATE personal_loans SET
                institution=?, first_payment_date=?, principal=?,
                financed_principal=?, total_to_pay=?, term_months=?,
                annual_rate=?, rate_type=?,
                rate_includes_vat=?, cat=?, late_rate=?, grace_days=?,
                opening_commission_pct=?, commission_base=?,
                commission_includes_vat=?, commission_timing=?,
                prepay_partial_pct=?, prepay_total_pct=?, vat_rate=?,
                payment_account_id=?, payment=?, notes=?, updated_at=?
            WHERE account_id=?
            """,
            (
                institution.strip(),
                first_payment_date,
                principal,
                principal,
                total_to_pay,
                term_months,
                float(annual_rate),
                rate_type,
                1 if rate_includes_vat else 0,
                cat,
                float(late_rate),
                int(grace_days),
                float(opening_commission_pct),
                commission_base,
                1 if commission_includes_vat else 0,
                commission_timing,
                float(prepay_partial_pct),
                float(prepay_total_pct),
                float(vat_rate),
                payment_account_id,
                payment,
                notes.strip(),
                now,
                account_id,
            ),
        )
        if not payments:
            self.conn.execute(
                "UPDATE accounts SET opening=? WHERE id=?",
                (-principal, account_id),
            )
            self.conn.execute(
                "DELETE FROM personal_loan_installments WHERE account_id=?",
                (account_id,),
            )
            self._insert_installments(account_id, rows)
        else:
            if pending:
                start_number = pending[0].number
                self.conn.execute(
                    "DELETE FROM personal_loan_installments "
                    "WHERE account_id=? AND status!='paid'",
                    (account_id,),
                )
                if balance > 0.005:
                    rebuilt = build_schedule(
                        balance,
                        annual_rate,
                        rate_includes_vat,
                        vat_rate,
                        total_to_pay,
                        len(pending),
                        payment,
                        next_due,
                    )
                    self._insert_installments(
                        account_id, rebuilt, start_number=start_number
                    )
        self.conn.commit()

    def delete_loan(self, account_id: int) -> None:
        """Delete the contract and installments; keep the account."""
        self.conn.execute("DELETE FROM personal_loan_installments WHERE account_id=?", (account_id,))
        self.conn.execute("DELETE FROM personal_loan_payments WHERE account_id=?", (account_id,))
        self.conn.execute("DELETE FROM personal_loans WHERE account_id=?", (account_id,))
        self.conn.commit()

    def _insert_installments(
        self, account_id: int, rows, start_number: int = 1
    ) -> None:
        for index, plan in enumerate(rows):
            self.conn.execute(
                """
                INSERT INTO personal_loan_installments(
                    account_id, number, due_date, payment, interest, vat,
                    principal, balance, status
                ) VALUES (?,?,?,?,?,?,?,?, 'pending')
                """,
                (
                    account_id,
                    start_number + index,
                    plan.due_date.isoformat(),
                    plan.payment,
                    plan.interest,
                    plan.vat,
                    plan.principal,
                    plan.balance,
                ),
            )

    def _rebuild_pending_installments(
        self,
        account_id: int,
        loan: Loan,
        balance: float,
    ) -> None:
        pending = [
            item
            for item in self.loan_installments(account_id)
            if item.status != "paid"
        ]
        if not pending:
            return
        next_due = pending[0].due_date
        start_number = pending[0].number
        self.conn.execute(
            "DELETE FROM personal_loan_installments "
            "WHERE account_id=? AND status!='paid'",
            (account_id,),
        )
        if balance <= 0.005 or loan.remaining_count <= 0:
            return
        rows = build_schedule(
            balance,
            loan.annual_rate,
            loan.rate_includes_vat,
            loan.vat_rate,
            loan.total_to_pay,
            len(pending),
            loan.payment,
            date.fromisoformat(next_due),
        )
        self._insert_installments(account_id, rows, start_number=start_number)

    def _match_loan_transfer(
        self,
        group: str,
        draft: TransactionDraft,
        to_account_id: int,
    ) -> int | None:
        """Apply a transfer into a loan as the matching monthly installment.

        A transfer counts when its amount covers the scheduled installment and
        its date is on or before that installment's due date. The transfer
        itself remains the cash movement; the scheduled interest and VAT are
        recorded as a split expense so only the principal reduces the debt.
        """
        loan = self.loan(to_account_id)
        if loan is None:
            return None
        if draft.date > date.today().isoformat():
            # A future-dated transfer is a plan, not a payment yet.
            return None
        amount = round(abs(float(draft.amount)), 2)
        if amount <= 0:
            return None
        pending = [
            item
            for item in self.loan_installments(to_account_id)
            if not item.paid
        ]
        if not pending:
            return None
        matched = pending[0]
        if draft.date > matched.due_date:
            return None
        if amount + 0.005 < matched.payment:
            return None

        interest = round(matched.interest, 2)
        vat = round(matched.vat, 2)
        cost = round(interest + vat, 2)
        principal = round(amount - cost, 2)
        if principal <= 0:
            return None
        balance_before = max(0.0, loan.balance + amount)

        if cost > 0.005:
            cursor = self.conn.execute(
                "INSERT INTO transactions("
                "account_id, date, payee, category_id, amount, memo, cleared, "
                "reconciled, remind, flagged, voided, payment, number, tags, "
                "source, transfer_id, uuid"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    to_account_id,
                    draft.date,
                    loan.institution,
                    None,
                    -cost,
                    f"Loan interest and VAT · {loan.institution}",
                    1,
                    1,
                    0,
                    0,
                    0,
                    "Bank transfer",
                    "",
                    "loan",
                    "",
                    None,
                    uuid.uuid4().hex,
                ),
            )
            expense_id = int(cursor.lastrowid)
            splits: list[SplitDraft] = []
            if interest > 0.005:
                splits.append(
                    SplitDraft(
                        category_id=self.ensure_category(
                            "Interest", "expense"
                        ),
                        amount=-interest,
                        memo="Interest",
                    )
                )
            if vat > 0.005:
                splits.append(
                    SplitDraft(
                        category_id=self.ensure_category("VAT", "expense"),
                        amount=-vat,
                        memo="VAT",
                    )
                )
            self._insert_splits(expense_id, splits)

        now = datetime.now().isoformat(timespec="seconds")
        cursor = self.conn.execute(
            """
            INSERT INTO personal_loan_payments(
                account_id, installment_id, date, amount, interest, vat,
                late_fee, principal, commission, transfer_id, notes, created_at
            ) VALUES (?,?,?,?,?,?,0,?,0,?,?,?)
            """,
            (
                to_account_id,
                matched.id,
                draft.date,
                amount,
                interest,
                vat,
                principal,
                group,
                "Matched transfer",
                now,
            ),
        )
        payment_id = int(cursor.lastrowid)
        self.conn.execute(
            """
            UPDATE personal_loan_installments SET
                status='paid', paid_date=?, paid_amount=?, paid_interest=?,
                paid_vat=?, paid_late_fee=0, paid_principal=?, payment_id=?
            WHERE id=?
            """,
            (
                draft.date,
                amount,
                interest,
                vat,
                principal,
                payment_id,
                matched.id,
            ),
        )
        balance_after = max(0.0, balance_before - principal)
        if loan.contract_mode != "official":
            self._rebuild_pending_installments(
                to_account_id, self.loan(to_account_id) or loan, balance_after
            )
        return payment_id

    def post_loan_payment(
        self,
        account_id: int,
        installment_id: int,
        amount: float,
        interest: float,
        vat: float,
        late_fee: float,
        *,
        payment_date: date | None = None,
        payment_account_id: int | None = None,
        notes: str = "",
    ) -> LoanPayment:
        """Record an installment through a transfer and expense splits."""
        loan = self.loan(account_id)
        if loan is None:
            raise ValueError("This loan has no contract.")
        installment = self.loan_installment(account_id, installment_id)
        if installment is None:
            raise ValueError("The installment does not exist.")
        if installment.status == "paid":
            raise ValueError("This installment is already paid.")
        amount = round(float(amount), 2)
        interest = round(max(0.0, float(interest)), 2)
        vat = round(max(0.0, float(vat)), 2)
        late_fee = round(max(0.0, float(late_fee)), 2)
        if amount <= 0:
            raise ValueError("The payment amount must be greater than zero.")
        principal = round(amount - interest - vat - late_fee, 2)
        balance_before = max(
            0.0, -self.balances()[account_id].today
        )
        if balance_before <= 0.005:
            raise ValueError("The loan is already paid off.")
        if principal > balance_before + 0.01:
            raise ValueError(
                "The payment exceeds the outstanding principal. Use Early payment."
            )
        source = payment_account_id or loan.payment_account_id
        if source == account_id:
            raise ValueError(
                "The payment account must be different from the loan account."
            )
        txn_date = (payment_date or date.today()).isoformat()
        group = uuid.uuid4().hex
        self._insert_transfer(
            TransactionDraft(
                date=txn_date,
                account_id=int(source),
                payee=loan.institution,
                category_id=None,
                amount=amount,
                memo=f"Loan payment · {loan.institution}",
                cleared=True,
                payment="Bank transfer",
            ),
            account_id,
            group,
        )
        cost = round(interest + vat + late_fee, 2)
        if cost > 0.005:
            cursor = self.conn.execute(
                "INSERT INTO transactions("
                "account_id, date, payee, category_id, amount, memo, cleared, "
                "reconciled, remind, flagged, voided, payment, number, tags, "
                "source, transfer_id, uuid"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    account_id,
                    txn_date,
                    loan.institution,
                    None,
                    -cost,
                    f"Interest and fees · {loan.institution}",
                    1,
                    0,
                    0,
                    0,
                    0,
                    "Bank transfer",
                    "",
                    "loan",
                    "",
                    None,
                    uuid.uuid4().hex,
                ),
            )
            expense_id = int(cursor.lastrowid)
            splits: list[SplitDraft] = []
            if interest > 0.005:
                splits.append(
                    SplitDraft(
                        category_id=self.ensure_category(
                            "Interest", "expense"
                        ),
                        amount=-interest,
                        memo="Interest",
                    )
                )
            if vat > 0.005:
                splits.append(
                    SplitDraft(
                        category_id=self.ensure_category("VAT", "expense"),
                        amount=-vat,
                        memo="VAT",
                    )
                )
            if late_fee > 0.005:
                splits.append(
                    SplitDraft(
                        category_id=self.ensure_category(
                            "Late fees", "expense"
                        ),
                        amount=-late_fee,
                        memo="Late fee",
                    )
                )
            self._insert_splits(expense_id, splits)

        now = datetime.now().isoformat(timespec="seconds")
        cursor = self.conn.execute(
            """
            INSERT INTO personal_loan_payments(
                account_id, installment_id, date, amount, interest, vat,
                late_fee, principal, commission, transfer_id, notes, created_at
            ) VALUES (?,?,?,?,?,?,?,?,0,?,?,?)
            """,
            (
                account_id,
                installment_id,
                txn_date,
                amount,
                interest,
                vat,
                late_fee,
                principal,
                group,
                notes.strip(),
                now,
            ),
        )
        payment_id = int(cursor.lastrowid)
        self.conn.execute(
            """
            UPDATE personal_loan_installments SET
                status='paid', paid_date=?, paid_amount=?, paid_interest=?,
                paid_vat=?, paid_late_fee=?, paid_principal=?, payment_id=?
            WHERE id=?
            """,
            (
                txn_date,
                amount,
                interest,
                vat,
                late_fee,
                principal,
                payment_id,
                installment_id,
            ),
        )
        balance_after = max(0.0, balance_before - principal)
        if loan.contract_mode != "official":
            self._rebuild_pending_installments(
                account_id, self.loan(account_id) or loan, balance_after
            )
        self.conn.commit()
        self._notify_transaction_changed()
        return self.loan_payments(account_id)[-1]

    def post_loan_early_payment(
        self,
        account_id: int,
        amount: float,
        *,
        payment_date: date | None = None,
        payment_account_id: int | None = None,
        notes: str = "",
    ) -> LoanPayment:
        """Principal payment with prepayment commission and balance recalculation."""
        loan = self.loan(account_id)
        if loan is None:
            raise ValueError("This loan has no contract.")
        balance_before = max(0.0, -self.balances()[account_id].today)
        if balance_before <= 0.005:
            raise ValueError("The loan is already paid off.")
        amount = round(min(float(amount), balance_before), 2)
        if amount <= 0:
            raise ValueError("The principal payment must be greater than zero.")
        total_payoff = amount >= balance_before - 0.01
        pct = (
            loan.prepay_total_pct
            if total_payoff
            else loan.prepay_partial_pct
        )
        commission = round(amount * max(0.0, pct) / 100.0, 2)
        commission_vat = round(commission * loan.vat_rate, 2)
        source = payment_account_id or loan.payment_account_id
        if source == account_id:
            raise ValueError(
                "The payment account must be different from the loan account."
            )
        txn_date = (payment_date or date.today()).isoformat()
        group = uuid.uuid4().hex
        self._insert_transfer(
            TransactionDraft(
                date=txn_date,
                account_id=int(source),
                payee=loan.institution,
                category_id=None,
                amount=amount,
                memo=f"Principal payment · {loan.institution}",
                cleared=True,
                payment="Bank transfer",
            ),
            account_id,
            group,
        )
        commission_total = round(commission + commission_vat, 2)
        if commission_total > 0.005:
            cursor = self.conn.execute(
                "INSERT INTO transactions("
                "account_id, date, payee, category_id, amount, memo, cleared, "
                "reconciled, remind, flagged, voided, payment, number, tags, "
                "source, transfer_id, uuid"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    int(source),
                    txn_date,
                    loan.institution,
                    None,
                    -commission_total,
                    f"Prepayment commission · {loan.institution}",
                    1,
                    0,
                    0,
                    0,
                    0,
                    "Bank transfer",
                    "",
                    "loan",
                    "",
                    None,
                    uuid.uuid4().hex,
                ),
            )
            expense_id = int(cursor.lastrowid)
            splits: list[SplitDraft] = []
            if commission > 0.005:
                splits.append(
                    SplitDraft(
                        category_id=self.ensure_category(
                            "Prepayment fees", "expense"
                        ),
                        amount=-commission,
                        memo="Prepayment commission",
                    )
                )
            if commission_vat > 0.005:
                splits.append(
                    SplitDraft(
                        category_id=self.ensure_category("VAT", "expense"),
                        amount=-commission_vat,
                        memo="Commission VAT",
                    )
                )
            self._insert_splits(expense_id, splits)

        now = datetime.now().isoformat(timespec="seconds")
        cursor = self.conn.execute(
            """
            INSERT INTO personal_loan_payments(
                account_id, installment_id, date, amount, interest, vat,
                late_fee, principal, commission, transfer_id, notes, created_at
            ) VALUES (?,NULL,?,?,0,0,0,?,?,?,?,?)
            """,
            (
                account_id,
                txn_date,
                round(amount + commission_total, 2),
                amount,
                commission_total,
                group,
                notes.strip(),
                now,
            ),
        )
        payment_id = int(cursor.lastrowid)
        balance_after = max(0.0, balance_before - amount)
        if loan.contract_mode != "official":
            self._rebuild_pending_installments(
                account_id, self.loan(account_id) or loan, balance_after
            )
        self.conn.commit()
        self._notify_transaction_changed()
        payment = next(
            item for item in self.loan_payments(account_id) if item.id == payment_id
        )
        return payment

    def post_loan_commission(
        self, account_id: int, payment_date: date | None = None
    ) -> float:
        """Record the opening commission as an expense when charged separately."""
        loan = self.loan(account_id)
        if loan is None:
            raise ValueError("The loan does not exist.")
        if loan.commission_posted:
            raise ValueError("The opening commission is already posted.")
        if loan.commission_timing == "financed":
            raise ValueError(
                "The commission is financed; it is part of the loan."
            )
        commission = opening_commission(
            loan.principal,
            loan.total_to_pay,
            loan.opening_commission_pct,
            loan.commission_includes_vat,
            loan.vat_rate,
            loan.commission_base,
        )
        if commission.total <= 0.005:
            raise ValueError("The contract has no opening commission.")
        txn_date = (payment_date or date.today()).isoformat()
        cursor = self.conn.execute(
            "INSERT INTO transactions("
            "account_id, date, payee, category_id, amount, memo, cleared, "
            "reconciled, remind, flagged, voided, payment, number, tags, "
            "source, transfer_id, uuid"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                loan.payment_account_id,
                txn_date,
                loan.institution,
                None,
                -commission.total,
                f"Opening commission · {loan.institution}",
                1,
                0,
                0,
                0,
                0,
                "Bank transfer",
                "",
                "loan",
                "",
                None,
                uuid.uuid4().hex,
            ),
        )
        expense_id = int(cursor.lastrowid)
        splits: list[SplitDraft] = []
        if commission.fee > 0.005:
            splits.append(
                SplitDraft(
                    category_id=self.ensure_category(
                        "Loan fees", "expense"
                    ),
                    amount=-commission.fee,
                    memo="Opening commission",
                )
            )
        if commission.vat > 0.005:
            splits.append(
                SplitDraft(
                    category_id=self.ensure_category("VAT", "expense"),
                    amount=-commission.vat,
                    memo="Commission VAT",
                )
            )
        self._insert_splits(expense_id, splits)
        self.conn.execute(
            "UPDATE personal_loans SET commission_posted=1, updated_at=? "
            "WHERE account_id=?",
            (
                datetime.now().isoformat(timespec="seconds"),
                account_id,
            ),
        )
        self.conn.commit()
        self._notify_transaction_changed()
        return commission.total

    def loan_alerts(
        self,
        alert_days: list[int] | tuple[int, ...] = (7, 3, 0),
        *,
        include_overdue: bool = True,
    ) -> list[LoanAlert]:
        """Due-date and overdue alerts with an estimated late fee."""
        today = date.today()
        wanted = {int(day) for day in alert_days}
        alerts: list[LoanAlert] = []
        rows = self._rows(
            """
            SELECT i.*, l.institution, l.late_rate, l.grace_days,
                   l.vat_rate, l.rate_includes_vat, a.name AS account_name
            FROM personal_loan_installments i
            JOIN personal_loans l ON l.account_id=i.account_id
            JOIN accounts a ON a.id=i.account_id
            WHERE i.status!='paid'
            ORDER BY i.due_date, i.account_id, i.number
            """
        )
        for row in rows:
            due = date.fromisoformat(str(row["due_date"]))
            days_until = (due - today).days
            if days_until < 0:
                if not include_overdue:
                    continue
                _interest, _vat, total_fee = late_fee(
                    float(row["payment"]),
                    float(row["late_rate"]),
                    -days_until,
                    int(row["grace_days"]),
                    float(row["vat_rate"]),
                    bool(row["rate_includes_vat"]),
                )
                kind = "overdue"
                message = (
                    f"Overdue by {abs(days_until)} day(s)"
                    + (
                        f" · estimated late fee $ {total_fee:,.2f}"
                        if total_fee
                        else ""
                    )
                )
            elif days_until == 0:
                if 0 not in wanted:
                    continue
                kind = "due"
                message = "Due today"
                total_fee = 0.0
            elif days_until in wanted:
                kind = "upcoming"
                message = f"Due in {days_until} day(s)"
                total_fee = 0.0
            else:
                continue
            alerts.append(
                LoanAlert(
                    account_id=int(row["account_id"]),
                    account_name=str(row["account_name"]),
                    installment_number=int(row["number"]),
                    due_date=due.isoformat(),
                    days_until=days_until,
                    kind=kind,
                    message=message,
                    late_fee=total_fee,
                )
            )
        return alerts

    def balances(self, as_of: date | None = None) -> dict[int, Balance]:
        today = (as_of or date.today()).isoformat()
        rows = self._rows(
            """
            SELECT a.id AS account_id,
                   a.opening AS opening,
                   COALESCE(SUM(CASE WHEN t.reconciled = 1 AND t.voided = 0 AND t.date <= ? THEN t.amount END), 0) AS reconciled_sum,
                   COALESCE(SUM(CASE WHEN (t.cleared = 1 OR t.reconciled = 1) AND t.voided = 0 AND t.date <= ? THEN t.amount END), 0) AS cleared_sum,
                   COALESCE(SUM(CASE WHEN t.voided = 0 AND t.date <= ? THEN t.amount END), 0) AS today_sum
            FROM accounts a
            LEFT JOIN transactions t ON t.account_id = a.id
            GROUP BY a.id
            """,
            (today, today, today),
        )
        # Scheduled items are not part of the ledger until posted, so the
        # "Future" column is today plus already-posted future-dated transactions.
        posted_future = {
            r["account_id"]: float(r["amount"])
            for r in self._rows(
                "SELECT account_id, COALESCE(SUM(amount), 0) AS amount "
                "FROM transactions WHERE date > ? AND voided = 0 GROUP BY account_id",
                (today,),
            )
        }

        result: dict[int, Balance] = {}
        for r in rows:
            opening = float(r["opening"])
            reconciled = opening + float(r["reconciled_sum"])
            cleared = opening + float(r["cleared_sum"])
            current = opening + float(r["today_sum"])
            result[r["account_id"]] = Balance(
                account_id=r["account_id"],
                reconciled=reconciled,
                cleared=cleared,
                today=current,
                future=current + posted_future.get(r["account_id"], 0.0),
            )
        return result

    # ------------------------------------------------------------ categories
    def categories(self) -> list[Category]:
        rows = self._rows(
            """
            SELECT c.id, c.name, c.kind, c.color, c.sort_order, c.parent_id,
                   p.name AS parent_name
            FROM categories c
            LEFT JOIN categories p ON p.id = c.parent_id
            ORDER BY c.kind DESC, c.name COLLATE NOCASE, c.id
            """
        )
        return [
            Category(
                id=r["id"],
                name=r["name"],
                kind=r["kind"],
                color=r["color"],
                sort_order=r["sort_order"],
                parent_id=r["parent_id"],
                parent_name=r["parent_name"] or "",
            )
            for r in rows
        ]

    def category(self, category_id: int | None) -> Category | None:
        if category_id is None:
            return None
        for category in self.categories():
            if category.id == category_id:
                return category
        return None

    def category_transaction_counts(self) -> dict[int, tuple[int, int]]:
        """Posted transaction counts per category.

        Returns ``category_id -> (direct, including_subcategories)``. Voided
        transactions are excluded. Counts are distinct transaction ids, so a
        split transaction that uses the same category twice is counted once;
        a parent's inclusive count also counts a split transaction once even
        when its allocations fall under several children.
        """
        categories = self.categories()
        children: dict[int, list[int]] = {}
        for category in categories:
            if category.parent_id is not None:
                children.setdefault(category.parent_id, []).append(category.id)

        direct = {
            int(row["category_id"]): int(row["tx_count"])
            for row in self._rows(
                """
                SELECT category_id, COUNT(DISTINCT source_id) AS tx_count
                FROM transaction_lines
                WHERE voided = 0 AND category_id IS NOT NULL
                GROUP BY category_id
                """
            )
        }

        result: dict[int, tuple[int, int]] = {}
        for category in categories:
            direct_count = direct.get(category.id, 0)
            if category.parent_id is not None:
                result[category.id] = (direct_count, direct_count)
                continue
            ids = [category.id, *children.get(category.id, [])]
            placeholders = ",".join("?" for _ in ids)
            row = self.conn.execute(
                f"SELECT COUNT(DISTINCT source_id) AS tx_count "
                f"FROM transaction_lines "
                f"WHERE voided = 0 AND category_id IN ({placeholders})",
                ids,
            ).fetchone()
            total = int(row["tx_count"]) if row is not None else direct_count
            result[category.id] = (direct_count, total)
        return result

    def category_usage(self) -> list[tuple[str, str, float, int]]:
        """Amount and transaction count per top-level category.

        Returns ``(name, stored_color, total_amount, uses)`` for every
        top-level category, including ones with no transactions.
        """
        amounts = {
            int(row["top_id"]): float(row["total_amount"])
            for row in self._rows(
                """
                SELECT COALESCE(p.id, c.id) AS top_id,
                       SUM(ABS(l.amount)) AS total_amount
                FROM transaction_lines l
                JOIN categories c ON c.id = l.category_id
                LEFT JOIN categories p ON p.id = c.parent_id
                WHERE l.voided = 0
                GROUP BY top_id
                """
            )
        }
        counts = self.category_transaction_counts()
        usage: list[tuple[str, str, float, int]] = []
        for category in self.categories():
            if category.parent_id is not None:
                continue
            _direct, total = counts.get(category.id, (0, 0))
            usage.append(
                (
                    category.name,
                    category.color,
                    amounts.get(category.id, 0.0),
                    total,
                )
            )
        return usage

    def _next_category_order(self) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM categories"
        ).fetchone()
        return int(row[0])

    def _validate_category(
        self,
        name: str,
        kind: str,
        parent_id: int | None,
        *,
        exclude_id: int | None = None,
    ) -> Category | None:
        """Check a category's name/kind/parent, returning its parent."""
        if not name:
            raise ValueError("Category names cannot be empty")
        if kind not in ("expense", "income"):
            raise ValueError(f"unknown category kind: {kind}")
        parent = self.category(parent_id) if parent_id is not None else None
        if parent is not None:
            if parent.parent_id is not None:
                raise ValueError(
                    "Subcategories cannot have subcategories of their own"
                )
            if parent.kind != kind:
                raise ValueError("A subcategory must share its parent's type")
        duplicate = any(
            category.id != exclude_id
            and category.parent_id == parent_id
            and category.name.casefold() == name.casefold()
            for category in self.categories()
        )
        if duplicate:
            raise ValueError(f"A category named “{name}” already exists")
        return parent

    def add_category(
        self,
        name: str,
        kind: str = "expense",
        parent_id: int | None = None,
        color: str | None = None,
    ) -> int:
        """Create a category, or a subcategory when ``parent_id`` is given."""
        name = name.strip()
        parent = self._validate_category(name, kind, parent_id)
        if color is None:
            color = parent.color if parent is not None else theme_category_color(
                name, "#8a8a8a"
            )
        # Subcategories share their parent's sort order so reports list them
        # directly under the parent they belong to.
        sort_order = (
            parent.sort_order
            if parent is not None
            else self._next_category_order()
        )
        cur = self.conn.execute(
            "INSERT INTO categories(name, kind, color, sort_order, parent_id) "
            "VALUES (?,?,?,?,?)",
            (name, kind, color, sort_order, parent_id),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_category(
        self,
        category_id: int,
        name: str,
        kind: str,
        parent_id: int | None,
        color: str | None = None,
    ) -> None:
        """Rename, retype or move a category; children follow its type."""
        category = self.category(category_id)
        if category is None:
            raise ValueError("That category no longer exists")
        if parent_id == category_id:
            raise ValueError("A category cannot be its own subcategory")
        name = name.strip()
        parent = self._validate_category(
            name, kind, parent_id, exclude_id=category_id
        )
        if color is None:
            color = parent.color if parent is not None else category.color
        sort_order = (
            parent.sort_order
            if parent is not None
            else self._next_category_order()
        )
        self.conn.execute(
            """
            UPDATE categories
            SET name=?, kind=?, parent_id=?, color=?, sort_order=?
            WHERE id=?
            """,
            (name, kind, parent_id, color, sort_order, category_id),
        )
        # Children always share their parent's type.
        self.conn.execute(
            "UPDATE categories SET kind=? WHERE parent_id=?", (kind, category_id)
        )
        self.conn.commit()

    def set_category_order(self, category_ids: list[int]) -> None:
        """Persist a manual order for sibling categories."""
        for order, category_id in enumerate(category_ids):
            self.conn.execute(
                "UPDATE categories SET sort_order=? WHERE id=?",
                (order, category_id),
            )
        self.conn.commit()

    def delete_category(self, category_id: int) -> int:
        """Remove a category, moving its transactions to the parent.

        Subcategories of a deleted parent become top-level categories; a
        deleted subcategory's transactions move to its parent. Returns how
        many posted transactions were reassigned.
        """
        category = self.category(category_id)
        if category is None:
            return 0
        target = category.parent_id
        moved_ids = [
            int(row["id"])
            for row in self.conn.execute(
                "SELECT id FROM transactions WHERE category_id=?", (category_id,)
            )
        ]
        moved = len(moved_ids)
        self.conn.execute(
            "UPDATE transactions SET category_id=? WHERE category_id=?",
            (target, category_id),
        )
        self.conn.execute(
            "UPDATE scheduled SET category_id=? WHERE category_id=?",
            (target, category_id),
        )
        for column in (
            "interest_category_id",
            "vat_category_id",
            "late_fee_category_id",
            "prepay_fee_category_id",
        ):
            self.conn.execute(
                f"UPDATE personal_loans SET {column}=? WHERE {column}=?",
                (target, category_id),
            )
        self.conn.execute(
            "UPDATE categories SET parent_id=NULL WHERE parent_id=?", (category_id,)
        )
        self.conn.execute("DELETE FROM budgets WHERE category_id=?", (category_id,))
        self.conn.execute("DELETE FROM categories WHERE id=?", (category_id,))
        self.conn.commit()
        self._mark_modified(*moved_ids)
        if moved_ids:
            self._notify_transaction_changed()
        return int(moved)


    # ---------------------------------------------------------------- budgets
    def budgets(self) -> dict[int, float]:
        """Monthly budget amount per category, ignoring removed/zero budgets."""
        rows = self._rows(
            "SELECT category_id, amount FROM budgets WHERE amount > 0 ORDER BY category_id"
        )
        return {int(row["category_id"]): float(row["amount"]) for row in rows}

    def budget_amount(self, category_id: int) -> float:
        row = self.conn.execute(
            "SELECT amount FROM budgets WHERE category_id = ?", (category_id,)
        ).fetchone()
        return float(row["amount"]) if row is not None else 0.0

    def budget_start_day(self) -> int:
        """Day of the month a budget period starts (1–31, default 1)."""
        raw = self.get_setting("budget_start_day", "1")
        try:
            day = int(raw or 1)
        except (TypeError, ValueError):
            day = 1
        return min(31, max(1, day))

    def set_budget_start_day(self, day: int) -> None:
        """Remember the day of the month budget periods start."""
        self.set_setting("budget_start_day", str(min(31, max(1, int(day)))))

    def budget_period(
        self, anchor: date, start_day: int | None = None
    ) -> tuple[date, date]:
        """Inclusive ``(first, last)`` day of the period anchored to ``anchor``."""
        if start_day is None:
            start_day = self.budget_start_day()
        return _budget_period(anchor, start_day)

    def current_budget_period(self, today: date | None = None) -> date:
        """First day of the calendar month whose budget period contains today."""
        today = today or date.today()
        start_day = self.budget_start_day()
        start = _period_start(today, start_day)
        if today >= start:
            return today.replace(day=1)
        return _shift_month_start(today.replace(day=1), -1)

    def set_budget(self, category_id: int, amount: float) -> None:
        """Set or clear one category's monthly budget."""
        amount = round(float(amount), 2)
        if amount <= 0:
            self.conn.execute(
                "DELETE FROM budgets WHERE category_id = ?", (category_id,)
            )
        else:
            self.conn.execute(
                """
                INSERT INTO budgets(category_id, amount, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(category_id) DO UPDATE SET
                    amount = excluded.amount,
                    updated_at = excluded.updated_at
                """,
                (category_id, amount, datetime.now().isoformat(timespec="seconds")),
            )
        self.conn.commit()

    def budget_report(
        self, month_start: date, months: int = 6
    ) -> list[BudgetStatus]:
        """Budgeted expense categories with period spend and a trend.

        ``month_start`` anchors the last period; its first day selects the
        calendar month. Periods honour :meth:`budget_start_day`, so a start day
        of 15 reports 15 January – 14 February as January.
        """
        months = max(1, int(months))
        start_day = self.budget_start_day()
        anchor = month_start.replace(day=1)
        periods: list[tuple[str, str, date, date]] = []
        for index in range(months):
            current = _shift_month_start(anchor, -(months - 1) + index)
            first, last = _budget_period(current, start_day)
            periods.append(
                (
                    current.strftime("%Y-%m"),
                    calendar.month_abbr[current.month],
                    first,
                    last,
                )
            )
        month_keys = [(key, label) for key, label, _first, _last in periods]

        rows = self._rows(
            """
            SELECT COALESCE(rc.id, l.category_id) AS category_id,
                   l.date AS date,
                   SUM(-l.amount) AS spent
            FROM transaction_lines l
            JOIN transactions t ON t.id = l.source_id
            LEFT JOIN transactions orig ON orig.id = t.refund_of_id
            LEFT JOIN categories rc ON rc.id = orig.category_id
            JOIN categories c ON c.id = COALESCE(rc.id, l.category_id)
            WHERE l.voided = 0
              AND c.kind = 'expense'
              AND (
                    l.amount < 0
                    OR (t.refund_of_id IS NOT NULL AND l.amount > 0)
              )
              AND l.date BETWEEN ? AND ?
            GROUP BY COALESCE(rc.id, l.category_id), l.date
            """,
            (periods[0][2].isoformat(), periods[-1][3].isoformat()),
        )
        by_category: dict[int, dict[str, float]] = {}
        for row in rows:
            when = date.fromisoformat(str(row["date"]))
            for key, _label, first, last in periods:
                if first <= when <= last:
                    category_id = int(row["category_id"])
                    bucket = by_category.setdefault(category_id, {})
                    bucket[key] = bucket.get(key, 0.0) + float(row["spent"])
                    break

        # A budget on a category also covers its subcategories' spending.
        children_of: dict[int, list[int]] = {}
        for category in self.categories():
            if category.parent_id is not None:
                children_of.setdefault(category.parent_id, []).append(category.id)

        budgets = self.budgets()
        statuses: list[BudgetStatus] = []
        for category in self.categories():
            if category.kind != "expense" or category.id not in budgets:
                continue
            covered = [category.id, *children_of.get(category.id, [])]
            monthly = {
                key: sum(
                    by_category.get(child_id, {}).get(key, 0.0)
                    for child_id in covered
                )
                for key, _ in month_keys
            }
            trend = [
                (label, monthly.get(key, 0.0)) for key, label in month_keys
            ]
            statuses.append(
                BudgetStatus(
                    category_id=category.id,
                    category_name=category.full_name,
                    color=category.color,
                    budget=budgets[category.id],
                    spent=trend[-1][1],
                    trend=trend,
                )
            )
        # Show the most-used budgets first; ties stay alphabetical.
        statuses.sort(
            key=lambda status: (-status.ratio, status.category_name.casefold())
        )
        return statuses

    def _migrate_utilities(self) -> None:
        """Give utility rows stable identities for phone-companion sync."""
        meter_columns = {
            row[1]
            for row in self.conn.execute("PRAGMA table_info(utility_meters)")
        }
        if "uuid" not in meter_columns:
            self.conn.execute(
                "ALTER TABLE utility_meters ADD COLUMN uuid TEXT NOT NULL DEFAULT ''"
            )
        reading_columns = {
            row[1]
            for row in self.conn.execute("PRAGMA table_info(utility_readings)")
        }
        additions = {
            "uuid": "TEXT NOT NULL DEFAULT ''",
            "source": "TEXT NOT NULL DEFAULT ''",
            "ocr_text": "TEXT NOT NULL DEFAULT ''",
            "ocr_confidence": "REAL",
        }
        for name, definition in additions.items():
            if name not in reading_columns:
                self.conn.execute(
                    f"ALTER TABLE utility_readings ADD COLUMN {name} {definition}"
                )
        for table in ("utility_meters", "utility_readings"):
            rows = self.conn.execute(
                f"SELECT id FROM {table} WHERE uuid IS NULL OR uuid = ''"
            ).fetchall()
            for row in rows:
                self.conn.execute(
                    f"UPDATE {table} SET uuid = ? WHERE id = ?",
                    (uuid.uuid4().hex, int(row["id"])),
                )
            self.conn.execute(
                f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{table}_uuid "
                f"ON {table}(uuid) WHERE uuid <> ''"
            )

    # ------------------------------------------------------------- utilities
    def _utility_meter_from_row(self, row: sqlite3.Row) -> UtilityMeter:
        return UtilityMeter(
            id=int(row["id"]),
            name=str(row["name"] or ""),
            kind=str(row["kind"] or "Electricity"),
            property=str(row["property"] or ""),
            unit=str(row["unit"] or "kWh"),
            account_id=(
                int(row["account_id"])
                if row["account_id"] is not None
                else None
            ),
            category_id=(
                int(row["category_id"])
                if row["category_id"] is not None
                else None
            ),
            cycle_days=int(row["cycle_days"] or 30),
            unit_rate=float(row["unit_rate"] or 0),
            fixed_charge=float(row["fixed_charge"] or 0),
            meter_number=str(row["meter_number"] or ""),
            multiplier=float(row["multiplier"] or 1),
            sort_order=int(row["sort_order"] or 0),
            account_name=str(row["account_name"] or ""),
            category_name=str(row["category_name"] or ""),
            uuid=str(row["uuid"] or ""),
        )

    def utility_meters(self) -> list[UtilityMeter]:
        rows = self._rows(
            """
            SELECT m.*, COALESCE(a.name, '') AS account_name,
                   CASE WHEN p.name IS NOT NULL AND p.name <> ''
                        THEN p.name || ' : ' || c.name
                        ELSE COALESCE(c.name, '') END AS category_name
            FROM utility_meters m
            LEFT JOIN accounts a ON a.id = m.account_id
            LEFT JOIN categories c ON c.id = m.category_id
            LEFT JOIN categories p ON p.id = c.parent_id
            ORDER BY m.sort_order, m.id
            """
        )
        return [self._utility_meter_from_row(row) for row in rows]

    def utility_meter(self, meter_id: int) -> UtilityMeter | None:
        for meter in self.utility_meters():
            if meter.id == int(meter_id):
                return meter
        return None

    @staticmethod
    def _utility_unit(kind: str) -> str:
        return "kWh" if kind == "Electricity" else "m³"

    def add_utility_meter(
        self,
        name: str,
        kind: str = "Electricity",
        *,
        property: str = "",
        account_id: int | None = None,
        category_id: int | None = None,
        cycle_days: int = 30,
        unit_rate: float = 0.0,
        fixed_charge: float = 0.0,
        meter_number: str = "",
        multiplier: float = 1.0,
    ) -> int:
        label = name.strip()
        if not label:
            raise ValueError("Meter name cannot be empty.")
        kind = kind if kind in ("Electricity", "Water") else "Electricity"
        row = self.conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM utility_meters"
        ).fetchone()
        cur = self.conn.execute(
            """
            INSERT INTO utility_meters(
                name, kind, property, unit, account_id, category_id,
                cycle_days, unit_rate, fixed_charge, meter_number,
                multiplier, sort_order, uuid
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                label,
                kind,
                property.strip(),
                self._utility_unit(kind),
                account_id,
                category_id,
                max(1, int(cycle_days)),
                max(0.0, float(unit_rate)),
                max(0.0, float(fixed_charge)),
                meter_number.strip(),
                max(0.0001, float(multiplier)),
                int(row[0]),
                uuid.uuid4().hex,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_utility_meter(
        self,
        meter_id: int,
        name: str,
        kind: str = "Electricity",
        *,
        property: str = "",
        account_id: int | None = None,
        category_id: int | None = None,
        cycle_days: int = 30,
        unit_rate: float = 0.0,
        fixed_charge: float = 0.0,
        meter_number: str = "",
        multiplier: float = 1.0,
    ) -> None:
        label = name.strip()
        if not label:
            raise ValueError("Meter name cannot be empty.")
        kind = kind if kind in ("Electricity", "Water") else "Electricity"
        self.conn.execute(
            """
            UPDATE utility_meters SET
                name=?, kind=?, property=?, unit=?, account_id=?,
                category_id=?, cycle_days=?, unit_rate=?, fixed_charge=?,
                meter_number=?, multiplier=?
            WHERE id=?
            """,
            (
                label,
                kind,
                property.strip(),
                self._utility_unit(kind),
                account_id,
                category_id,
                max(1, int(cycle_days)),
                max(0.0, float(unit_rate)),
                max(0.0, float(fixed_charge)),
                meter_number.strip(),
                max(0.0001, float(multiplier)),
                int(meter_id),
            ),
        )
        self.conn.commit()

    def delete_utility_meter(self, meter_id: int) -> None:
        self.conn.execute(
            "DELETE FROM utility_meters WHERE id=?", (int(meter_id),)
        )
        self.conn.commit()

    def utility_readings(self, meter_id: int) -> list[UtilityReading]:
        rows = self.conn.execute(
            """
            SELECT id, meter_id, taken_on, value, note, uuid, source,
                   ocr_text, ocr_confidence
            FROM utility_readings WHERE meter_id=?
            ORDER BY taken_on, id
            """,
            (int(meter_id),),
        ).fetchall()
        return [
            UtilityReading(
                id=int(row["id"]),
                meter_id=int(row["meter_id"]),
                taken_on=str(row["taken_on"]),
                value=float(row["value"]),
                note=str(row["note"] or ""),
                uuid=str(row["uuid"] or ""),
                source=str(row["source"] or ""),
                ocr_text=str(row["ocr_text"] or ""),
                ocr_confidence=(
                    float(row["ocr_confidence"])
                    if row["ocr_confidence"] is not None
                    else None
                ),
            )
            for row in rows
        ]

    def add_utility_reading(
        self,
        meter_id: int,
        taken_on: str,
        value: float,
        note: str = "",
        *,
        source: str = "Desktop",
    ) -> int:
        try:
            day = date.fromisoformat(str(taken_on).strip()).isoformat()
        except ValueError as exc:
            raise ValueError("Choose a valid reading date.") from exc
        self.conn.execute(
            """
            INSERT INTO utility_readings(
                meter_id, taken_on, value, note, uuid, source
            ) VALUES (?,?,?,?,?,?)
            ON CONFLICT(meter_id, taken_on) DO UPDATE SET
                value=excluded.value, note=excluded.note,
                source=excluded.source, ocr_text='', ocr_confidence=NULL
            """,
            (
                int(meter_id),
                day,
                float(value),
                note.strip(),
                uuid.uuid4().hex,
                source.strip(),
            ),
        )
        self.conn.commit()
        row = self.conn.execute(
            "SELECT id FROM utility_readings WHERE meter_id=? AND taken_on=?",
            (int(meter_id), day),
        ).fetchone()
        return int(row["id"])

    def update_utility_reading(
        self,
        reading_id: int,
        taken_on: str,
        value: float,
        note: str = "",
    ) -> None:
        try:
            day = date.fromisoformat(str(taken_on).strip()).isoformat()
        except ValueError as exc:
            raise ValueError("Choose a valid reading date.") from exc
        try:
            self.conn.execute(
                """
                UPDATE utility_readings
                SET taken_on=?, value=?, note=? WHERE id=?
                """,
                (day, float(value), note.strip(), int(reading_id)),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "There is already a reading for this meter on that date."
            ) from exc
        self.conn.commit()

    def delete_utility_reading(self, reading_id: int) -> None:
        self.conn.execute(
            "DELETE FROM utility_readings WHERE id=?", (int(reading_id),)
        )
        self.conn.commit()

    def utility_bills(self, meter_id: int | None = None) -> list[UtilityBill]:
        sql = """
            SELECT b.*, COALESCE(t.payee, '') AS transaction_payee,
                   COALESCE(t.date, '') AS transaction_date,
                   COALESCE(t.memo, '') AS transaction_memo
            FROM utility_bills b
            LEFT JOIN transactions t ON t.id = b.transaction_id
        """
        params: tuple = ()
        if meter_id is not None:
            sql += " WHERE b.meter_id=?"
            params = (int(meter_id),)
        sql += " ORDER BY b.period_end DESC, b.id DESC"
        rows = self._rows(sql, params)
        return [
            UtilityBill(
                id=int(row["id"]),
                meter_id=int(row["meter_id"]),
                transaction_id=(
                    int(row["transaction_id"])
                    if row["transaction_id"] is not None
                    else None
                ),
                period_start=str(row["period_start"] or ""),
                period_end=str(row["period_end"] or ""),
                usage=float(row["usage"] or 0),
                bill_amount=float(row["bill_amount"] or 0),
                note=str(row["note"] or ""),
                created_at=str(row["created_at"] or ""),
                transaction_payee=str(row["transaction_payee"] or ""),
                transaction_date=str(row["transaction_date"] or ""),
                transaction_memo=str(row["transaction_memo"] or ""),
            )
            for row in rows
        ]

    def link_utility_bill(
        self,
        meter_id: int,
        transaction_id: int,
        period_start: str,
        period_end: str,
        usage: float,
        note: str = "",
    ) -> int:
        meter = self.utility_meter(meter_id)
        if meter is None:
            raise ValueError("Meter not found.")
        if meter.category_id is None:
            raise ValueError(
                "Set a utility category on the meter before linking bills."
            )
        transaction = self.transaction(transaction_id)
        if transaction is None:
            raise ValueError("Transaction not found.")
        if transaction.is_split_child:
            raise ValueError("Split lines cannot be linked as utility bills.")
        if transaction.category_id != meter.category_id:
            raise ValueError(
                "The transaction category does not match this meter's "
                "utility category."
            )
        if (
            meter.account_id is not None
            and transaction.account_id != meter.account_id
        ):
            raise ValueError(
                "The transaction is not in the meter's configured account."
            )
        try:
            start_day = date.fromisoformat(str(period_start).strip()).isoformat()
            end_day = date.fromisoformat(str(period_end).strip()).isoformat()
        except ValueError as exc:
            raise ValueError("Choose a valid billing period.") from exc
        if start_day > end_day:
            raise ValueError("The billing period start must be before its end.")
        try:
            cur = self.conn.execute(
                """
                INSERT INTO utility_bills(
                    meter_id, transaction_id, period_start, period_end,
                    usage, bill_amount, note, created_at
                ) VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    int(meter_id),
                    int(transaction_id),
                    start_day,
                    end_day,
                    max(0.0, float(usage)),
                    abs(float(transaction.amount)),
                    note.strip(),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "That transaction is already linked to a utility bill."
            ) from exc
        self.conn.commit()
        return int(cur.lastrowid)

    def unlink_utility_bill(self, bill_id: int) -> None:
        self.conn.execute(
            "DELETE FROM utility_bills WHERE id=?", (int(bill_id),)
        )
        self.conn.commit()

    def utility_category_transactions(
        self, meter_id: int, limit: int = 100
    ) -> list[TransactionRow]:
        meter = self.utility_meter(meter_id)
        if meter is None or meter.category_id is None:
            return []
        clauses = ["t.category_id = ?", "t.voided = 0"]
        params: list = [int(meter.category_id)]
        if meter.account_id is not None:
            clauses.append("t.account_id = ?")
            params.append(int(meter.account_id))
        rows = self._transaction_query(
            "WHERE " + " AND ".join(clauses), tuple(params)
        )
        transactions = [
            self._to_transaction_row(row)
            for row in rows
            if not self._to_transaction_row(row).is_split_child
        ]
        transactions.sort(key=lambda row: (row.date, row.id), reverse=True)
        return transactions[: max(1, int(limit))]

    def utility_sync_meta(self) -> list[dict]:
        """Meters plus their latest known reading for LetoMeter."""
        result: list[dict] = []
        for meter in self.utility_meters():
            latest = self.conn.execute(
                """
                SELECT taken_on, value FROM utility_readings
                WHERE meter_id=? ORDER BY taken_on DESC, id DESC LIMIT 1
                """,
                (meter.id,),
            ).fetchone()
            result.append(
                {
                    "uuid": meter.uuid,
                    "name": meter.name,
                    "kind": meter.kind,
                    "property": meter.property,
                    "unit": meter.unit,
                    "meter_number": meter.meter_number,
                    "cycle_days": meter.cycle_days,
                    "latest_date": str(latest["taken_on"]) if latest else "",
                    "latest_value": (
                        float(latest["value"]) if latest else None
                    ),
                }
            )
        return result

    def ingest_sync_readings(self, items: list[dict]) -> list[dict]:
        """Insert meter readings posted by LetoMeter; safe to retry."""
        return [self._ingest_sync_reading(item) for item in items]

    def _ingest_sync_reading(self, item: dict) -> dict:
        if not isinstance(item, dict):
            return {
                "uuid": None,
                "status": "error",
                "id": None,
                "error": "reading must be a JSON object",
            }
        sync_id = str(item.get("uuid") or "").strip()
        if not sync_id:
            return {
                "uuid": None,
                "status": "error",
                "id": None,
                "error": "uuid is required",
            }
        existing = self.conn.execute(
            "SELECT id FROM utility_readings WHERE uuid = ?", (sync_id,)
        ).fetchone()
        if existing is not None:
            return {
                "uuid": sync_id,
                "status": "duplicate",
                "id": int(existing["id"]),
                "error": None,
            }
        meter = None
        meter_uuid = str(item.get("meter_uuid") or "").strip()
        if meter_uuid:
            meter = next(
                (
                    entry
                    for entry in self.utility_meters()
                    if entry.uuid == meter_uuid
                ),
                None,
            )
        else:
            meter_name = str(item.get("meter") or "").strip()
            if meter_name:
                meter = next(
                    (
                        entry
                        for entry in self.utility_meters()
                        if entry.name.casefold() == meter_name.casefold()
                    ),
                    None,
                )
        if meter is None:
            return {
                "uuid": sync_id,
                "status": "error",
                "id": None,
                "error": "unknown meter",
            }
        raw_date = str(
            item.get("taken_on") or item.get("date") or ""
        ).strip()
        try:
            day = date.fromisoformat(raw_date).isoformat()
        except ValueError:
            return {
                "uuid": sync_id,
                "status": "error",
                "id": None,
                "error": "date must be YYYY-MM-DD",
            }
        try:
            value = float(item.get("value"))
        except (TypeError, ValueError):
            return {
                "uuid": sync_id,
                "status": "error",
                "id": None,
                "error": "value must be a number",
            }
        if not math.isfinite(value):
            return {
                "uuid": sync_id,
                "status": "error",
                "id": None,
                "error": "value must be finite",
            }
        raw_confidence = item.get("ocr_confidence")
        try:
            confidence = (
                float(raw_confidence)
                if raw_confidence is not None
                else None
            )
        except (TypeError, ValueError):
            confidence = None
        try:
            cur = self.conn.execute(
                """
                INSERT INTO utility_readings(
                    meter_id, taken_on, value, note, uuid, source,
                    ocr_text, ocr_confidence
                ) VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    meter.id,
                    day,
                    value,
                    str(item.get("note") or "").strip(),
                    sync_id,
                    str(item.get("source") or "LetoMeter").strip(),
                    str(item.get("ocr_text") or "").strip(),
                    confidence,
                ),
            )
        except sqlite3.IntegrityError:
            return {
                "uuid": sync_id,
                "status": "error",
                "id": None,
                "error": (
                    "a reading already exists for this meter on that date"
                ),
            }
        self.conn.commit()
        return {
            "uuid": sync_id,
            "status": "inserted",
            "id": int(cur.lastrowid),
            "error": None,
        }

    # --------------------------------------------------------------- reports
    def date_span(self) -> tuple[date, date]:
        """First and last transaction date, or today when the ledger is empty."""
        row = self.conn.execute("SELECT MIN(date), MAX(date) FROM transactions WHERE voided = 0").fetchone()
        if row is None or row[0] is None or row[1] is None:
            today = date.today()
            return today, today
        return date.fromisoformat(row[0]), date.fromisoformat(row[1])

    def _report_transactions(
        self,
        start: date,
        end: date,
        account_id: int | None = None,
        search: str = "",
    ) -> list[sqlite3.Row]:
        params: list = [start.isoformat(), end.isoformat()]
        clauses = [
            "l.date BETWEEN ? AND ?",
            "l.voided = 0",
            "l.transfer_id IS NULL",
        ]
        text = search.strip()
        if account_id is not None:
            clauses.append("l.account_id = ?")
            params.append(account_id)
        rows = self._rows(
            f"""
            SELECT l.date, l.amount,
                   CASE WHEN t.refund_of_id IS NOT NULL AND orig.id IS NOT NULL
                        THEN orig.payee ELSE l.payee END AS payee,
                   l.memo, l.tags,
                   a.id AS account_id, a.name AS account_name,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN rc.id ELSE c.id END AS category_id,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN rc.name ELSE c.name END AS category_name,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN rc.kind ELSE c.kind END AS category_kind,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN rc.color ELSE c.color END AS category_color,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN rc.sort_order ELSE c.sort_order END AS category_sort,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN rp.name ELSE p.name END AS parent_name,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN COALESCE(rp.id, rc.id) ELSE COALESCE(p.id, c.id) END AS top_id,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN COALESCE(rp.name, rc.name)
                        ELSE COALESCE(p.name, c.name) END AS top_name,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN COALESCE(rp.color, rc.color)
                        ELSE COALESCE(p.color, c.color) END AS top_color,
                   CASE WHEN t.refund_of_id IS NOT NULL AND rc.id IS NOT NULL
                        THEN COALESCE(rp.sort_order, rc.sort_order)
                        ELSE COALESCE(p.sort_order, c.sort_order) END AS top_sort,
                   t.refund_of_id AS refund_of_id
            FROM transaction_lines l
            JOIN transactions t ON t.id = l.source_id
            JOIN accounts a ON a.id = l.account_id
            LEFT JOIN categories c ON c.id = l.category_id
            LEFT JOIN categories p ON p.id = c.parent_id
            LEFT JOIN transactions orig ON orig.id = t.refund_of_id
            LEFT JOIN categories rc ON rc.id = orig.category_id
            LEFT JOIN categories rp ON rp.id = rc.parent_id
            WHERE {' AND '.join(clauses)}
            """,
            tuple(params),
        )
        if not text:
            return rows
        needle = fold_search(text)
        return [
            row
            for row in rows
            if any(
                needle in fold_search(str(row[field] or ""))
                for field in (
                    "payee",
                    "memo",
                    "tags",
                    "category_name",
                    "parent_name",
                )
            )
        ]

    @staticmethod
    def _report_includes(row: sqlite3.Row, kind: str) -> bool:
        # Uncategorised transactions appear in both reports, as HomeBank does.
        if row["category_id"] is None:
            return True
        return (row["category_kind"] or "expense") == kind

    def report_rows(
        self,
        start: date,
        end: date,
        kind: str = "expense",
        view_by: str = "category",
        account_id: int | None = None,
        search: str = "",
        sort_by_amount: bool = False,
        rollup: bool = False,
    ) -> list[ReportRow]:
        """Aggregate a date range into report rows (category, payee or account).

        Category views can either list every subcategory (``rollup=False``)
        or fold subcategories into their parent (``rollup=True``).
        """
        groups: dict[str, ReportRow] = {}
        for row in self._report_transactions(start, end, account_id, search):
            if not self._report_includes(row, kind):
                continue
            if view_by == "payee":
                label = str(row["payee"] or "").strip() or "(no payee)"
                key = f"payee:{normalize(label)}"
                color, sort_order = "", 0
            elif view_by == "account":
                label = str(row["account_name"] or "(no account)")
                key = f"account:{row['account_id']}"
                color, sort_order = "", 0
            elif rollup:
                name = row["top_name"]
                label = str(name or "(no category)")
                key = f"category:{row['top_id'] or 'none'}"
                color = (
                    theme_category_color(str(name), str(row["top_color"]))
                    if name
                    else theme_category_color("", None)
                )
                sort_order = int(row["top_sort"] or 0)
            else:
                name = row["category_name"]
                parent_name = row["parent_name"]
                if name and parent_name:
                    label = f"{parent_name} : {name}"
                else:
                    label = str(name or "(no category)")
                key = f"category:{row['category_id'] or 'none'}"
                color = (
                    theme_category_color(str(name), str(row["category_color"]))
                    if name
                    else theme_category_color("", None)
                )
                sort_order = int(row["category_sort"] or 0)

            group = groups.get(key)
            if group is None:
                group = ReportRow(
                    key=key, label=label, color=color, sort_order=sort_order
                )
                groups[key] = group
            amount = float(row["amount"])
            linked_refund = (
                row["refund_of_id"] is not None
                if "refund_of_id" in row.keys()
                else False
            )
            if linked_refund and amount > 0:
                if kind != "expense":
                    continue
                # Expenses are stored as negative sums, so a positive refund
                # moves the aggregate toward zero.
                group.expense += amount
            elif amount < 0:
                group.expense += amount
            else:
                group.income += amount

        rows = list(groups.values())
        if sort_by_amount:
            rows.sort(key=lambda item: (-item.magnitude, item.label.casefold()))
        else:
            rows.sort(key=lambda item: item.label.casefold())
        return rows

    def report_sankey(
        self,
        start: date,
        end: date,
        kind: str = "expense",
        view_by: str = "category",
        account_id: int | None = None,
        search: str = "",
    ) -> list[tuple[str, str, float]]:
        """Account-to-group flows for the report Sankey chart."""
        flows: dict[tuple[str, str], float] = {}
        for row in self._report_transactions(start, end, account_id, search):
            if not self._report_includes(row, kind):
                continue
            amount = float(row["amount"])
            linked_refund = (
                row["refund_of_id"] is not None
                if "refund_of_id" in row.keys()
                else False
            )
            if kind == "expense":
                if linked_refund and amount > 0:
                    value = -amount
                elif amount < 0:
                    value = -amount
                else:
                    continue
            else:
                if linked_refund or amount <= 0:
                    continue
                value = amount
            if view_by == "category":
                right = str(row["top_name"] or "(no category)")
            elif view_by == "payee":
                right = str(row["payee"] or "").strip() or "(no payee)"
            else:
                right = "Total"
            left = str(row["account_name"] or "(no account)")
            flows[(left, right)] = flows.get((left, right), 0.0) + value
        return [
            (left, right, value)
            for (left, right), value in sorted(
                flows.items(),
                key=lambda item: (
                    -item[1],
                    item[0][0].casefold(),
                    item[0][1].casefold(),
                ),
            )
            if value > 0
        ]

    def report_months(
        self,
        start: date,
        end: date,
        kind: str = "expense",
        account_id: int | None = None,
        search: str = "",
        sort_by_amount: bool = False,
    ) -> list[MonthFlow]:
        """Monthly totals for the Time report."""
        buckets: dict[str, list[float]] = {}
        for row in self._report_transactions(start, end, account_id, search):
            if not self._report_includes(row, kind):
                continue
            key = str(row["date"])[:7]
            income, expense = buckets.setdefault(key, [0.0, 0.0])
            amount = float(row["amount"])
            linked_refund = (
                row["refund_of_id"] is not None
                if "refund_of_id" in row.keys()
                else False
            )
            if linked_refund and amount > 0:
                if kind != "expense":
                    continue
                expense -= amount
            elif amount < 0:
                expense += -amount
            else:
                income += amount
            buckets[key] = [income, expense]

        import calendar as _calendar

        flows: list[MonthFlow] = []
        for key in sorted(buckets):
            year, month = (int(part) for part in key.split("-"))
            income, expense = buckets[key]
            flows.append(
                MonthFlow(
                    year=year,
                    month=month,
                    label=_calendar.month_abbr[month],
                    income=income,
                    expense=expense,
                )
            )
        if sort_by_amount:
            flows.sort(key=lambda flow: -abs(flow.net))
        return flows

    # ---------------------------------------------------------------- charts
    def spend_by_category(
        self,
        start: date,
        end: date,
        account_id: int | None = None,
    ) -> tuple[list[Slice], float]:
        return self.category_slices(start, end, "expense", account_id)

    def category_slices(
        self,
        start: date,
        end: date,
        kind: str = "expense",
        account_id: int | None = None,
    ) -> tuple[list[Slice], float]:
        """Top ten categories of ``kind`` in a date range, plus an Other slice."""
        if kind not in ("expense", "income"):
            raise ValueError(f"unknown category kind: {kind}")
        expense = kind == "expense"
        sign = "-" if expense else ""
        comparison = "<" if expense else ">"
        params: list = [start.isoformat(), end.isoformat(), kind]
        account_sql = ""
        if account_id is not None:
            account_sql = " AND l.account_id = ?"
            params.append(account_id)
        linked_clause = (
            "OR (t.refund_of_id IS NOT NULL AND l.amount > 0 "
            "AND COALESCE(rc.kind, c.kind) = 'expense')"
            if expense
            else ""
        )
        income_refund_clause = (
            "" if expense else "AND t.refund_of_id IS NULL"
        )
        rows = self._rows(
            f"""
            SELECT COALESCE(rp.id, rc.id, p.id, c.id) AS top_id,
                   COALESCE(rp.name, rc.name, p.name, c.name) AS name,
                   COALESCE(rp.color, rc.color, p.color, c.color) AS color,
                   SUM({sign}l.amount) AS total_amount
            FROM transaction_lines l
            JOIN transactions t ON t.id = l.source_id
            LEFT JOIN categories c ON c.id = l.category_id
            LEFT JOIN categories p ON p.id = c.parent_id
            LEFT JOIN transactions orig ON orig.id = t.refund_of_id
            LEFT JOIN categories rc ON rc.id = orig.category_id
            LEFT JOIN categories rp ON rp.id = rc.parent_id
            WHERE l.date BETWEEN ? AND ?
              AND l.voided = 0
              AND (
                    (l.amount {comparison} 0 AND c.kind = ?)
                    {linked_clause}
              )
              {income_refund_clause}
              {account_sql}
            GROUP BY top_id
            HAVING total_amount > 0
            ORDER BY total_amount DESC
            """,
            tuple(params),
        )
        items = [(r["name"], float(r["total_amount"]), r["color"]) for r in rows]
        total = sum(v for _, v, _ in items)
        if not items:
            return [], 0.0

        # Up to ten named categories plus an "Other" slice.
        named = [item for item in items if item[0] != "Other"]
        other = sum(v for n, v, _ in items if n == "Other")
        if len(named) > 10:
            other += sum(v for _, v, _ in named[10:])
            named = named[:10]
        slices = [
            Slice(name=n, amount=v, color=theme_category_color(n, color))
            for n, v, color in named
        ]
        if other > 0:
            slices.append(
                Slice(
                    name="Other",
                    amount=other,
                    color=theme_category_color("Other", "#77544d"),
                )
            )
        for item in slices:
            item.percent = item.amount / total if total else 0.0
        return slices, total

    def monthly_cashflow(
        self,
        months: int = 12,
        account_id: int | None = None,
        as_of: date | None = None,
    ) -> list[MonthFlow]:
        today = as_of or date.today()
        start_month = today.year * 12 + (today.month - 1) - (months - 1)
        start_year, start_m0 = divmod(start_month, 12)
        first = date(start_year, start_m0 + 1, 1)
        params: list = [first.isoformat()]
        account_sql = ""
        if account_id is not None:
            account_sql = " AND l.account_id = ?"
            params.append(account_id)
        rows = self._rows(
            f"""
            SELECT substr(l.date, 1, 7) AS ym,
                   SUM(CASE WHEN l.amount > 0 AND t.refund_of_id IS NULL
                            THEN l.amount ELSE 0 END) AS income,
                   SUM(CASE WHEN l.amount < 0 THEN -l.amount
                            WHEN t.refund_of_id IS NOT NULL AND l.amount > 0
                            THEN -l.amount
                            ELSE 0 END) AS expense
            FROM transaction_lines l
            JOIN transactions t ON t.id = l.source_id
            WHERE l.date >= ? AND l.voided = 0
              AND (l.category_id IS NOT NULL OR t.refund_of_id IS NOT NULL)
              {account_sql}
            GROUP BY ym
            """,
            tuple(params),
        )
        by_month = {r["ym"]: (float(r["income"]), float(r["expense"])) for r in rows}

        import calendar as _calendar

        flows: list[MonthFlow] = []
        for offset in range(months):
            index = start_month + offset
            year, month0 = divmod(index, 12)
            month = month0 + 1
            income, expense = by_month.get(f"{year:04d}-{month:02d}", (0.0, 0.0))
            flows.append(
                MonthFlow(
                    year=year,
                    month=month,
                    label=_calendar.month_abbr[month],
                    income=income,
                    expense=expense,
                )
            )
        return flows

    # ------------------------------------------------------------- scheduled
    def scheduled_items(self, account_id: int | None = None) -> list[ScheduledItem]:
        params: tuple = ()
        where = ""
        if account_id is not None:
            where = "WHERE s.account_id = ?"
            params = (account_id,)
        rows = self._rows(
            f"""
            SELECT s.*, a.name AS account_name,
                   CASE WHEN p.name IS NOT NULL AND p.name <> ''
                        THEN p.name || ' : ' || c.name ELSE c.name END
                       AS category_name,
                   c.color AS category_color, c.kind AS category_kind
            FROM scheduled s
            JOIN accounts a ON a.id = s.account_id
            LEFT JOIN categories c ON c.id = s.category_id
            LEFT JOIN categories p ON p.id = c.parent_id
            {where}
            ORDER BY s.next_date, s.id
            """,
            params,
        )
        return [
            ScheduledItem(
                id=r["id"],
                account_id=r["account_id"],
                account_name=r["account_name"],
                next_date=r["next_date"],
                payee=r["payee"],
                category_id=r["category_id"],
                category_name=r["category_name"] or "Uncategorized",
                category_color=theme_category_color(r["category_name"], r["category_color"]),
                amount=float(r["amount"]),
                memo=r["memo"],
                status=r["status"],
                kind=r["category_kind"] or "expense",
            )
            for r in rows
        ]

    def scheduled_item(self, item_id: int) -> ScheduledItem | None:
        for item in self.scheduled_items():
            if item.id == item_id:
                return item
        return None

    def add_scheduled(self, draft: TransactionDraft) -> int:
        cur = self.conn.execute(
            "INSERT INTO scheduled(account_id, next_date, payee, category_id, amount, memo, status) "
            "VALUES (?,?,?,?,?,?, 'scheduled')",
            (
                draft.account_id,
                draft.date,
                draft.payee.strip(),
                draft.category_id,
                float(draft.amount),
                draft.memo.strip(),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def post_scheduled(self, item_id: int) -> int:
        item = self.scheduled_item(item_id)
        if item is None:
            raise KeyError(f"No scheduled transaction {item_id}")
        cur = self.conn.execute(
            "INSERT INTO transactions(account_id, date, payee, category_id, amount, memo, "
            "cleared, reconciled, remind, flagged) "
            "VALUES (?,?,?,?,?,?,1,0,0,0)",
            (
                item.account_id,
                item.next_date,
                item.payee,
                item.category_id,
                item.amount,
                item.memo,
            ),
        )
        self.conn.execute("DELETE FROM scheduled WHERE id=?", (item_id,))
        self.conn.commit()
        return int(cur.lastrowid)

    def skip_scheduled(self, item_id: int) -> None:
        self.conn.execute("DELETE FROM scheduled WHERE id=?", (item_id,))
        self.conn.commit()

    def _mark_modified(self, *transaction_ids: int | None) -> None:
        """Remember rows changed in this session for the ledger EDIT badge."""
        for transaction_id in transaction_ids:
            if transaction_id is not None:
                self.session_modified_ids.add(int(transaction_id))

    def _mark_go_import(self, *transaction_ids: int | None) -> None:
        """Remember rows received from LetoBank GO for the GO badge."""
        for transaction_id in transaction_ids:
            if transaction_id is not None:
                self.session_go_ids.add(int(transaction_id))

    @contextmanager
    def _batch_transaction_changes(self):
        """Coalesce a composite transaction edit into one sound cue."""
        self._transaction_change_depth += 1
        try:
            yield
        finally:
            self._transaction_change_depth -= 1
            if (
                self._transaction_change_depth == 0
                and self._transaction_change_pending
            ):
                self._transaction_change_pending = False
                self._notify_transaction_changed()

    def _notify_transaction_changed(self) -> None:
        if self._transaction_change_depth:
            self._transaction_change_pending = True
            return
        try:
            from .sound import play_transaction_sound

            play_transaction_sound()
        except Exception:
            # Audio feedback must never interfere with saving a transaction.
            pass

    # ----------------------------------------------------------- transactions
    def add_transaction(
        self,
        draft: TransactionDraft,
        *,
        apply_rules: bool = True,
        sync_uuid: str | None = None,
        source: str = "",
    ) -> int:
        if apply_rules and not draft.splits:
            draft = self.apply_rules(draft)
        tags = draft.tags.strip()
        source_value = source.strip() or draft.source.strip()
        cleared, reconciled, voided = normalize_status_flags(
            draft.cleared, draft.reconciled, draft.voided
        )
        cur = self.conn.execute(
            "INSERT INTO transactions(account_id, date, payee, category_id, amount, memo, "
            "cleared, reconciled, remind, flagged, voided, payment, number, tags, "
            "source, transfer_id, uuid) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                draft.account_id,
                draft.date,
                draft.payee.strip(),
                None if draft.splits else draft.category_id,
                float(draft.amount),
                draft.memo.strip(),
                1 if cleared else 0,
                1 if reconciled else 0,
                1 if draft.remind else 0,
                1 if draft.flagged else 0,
                1 if voided else 0,
                draft.payment.strip(),
                draft.number.strip(),
                (with_transfer_tag(tags) if draft.transfer_id else tags),
                source_value,
                draft.transfer_id,
                sync_uuid or uuid.uuid4().hex,
            ),
        )
        transaction_id = int(cur.lastrowid)
        if draft.splits:
            self._insert_splits(transaction_id, draft.splits)
        self.conn.commit()
        self._notify_transaction_changed()
        return transaction_id

    def add_transfer(self, draft: TransactionDraft, to_account_id: int) -> str:
        group = uuid.uuid4().hex
        self._insert_transfer(draft, to_account_id, group)
        self._match_loan_transfer(group, draft, to_account_id)
        self.conn.commit()
        self._notify_transaction_changed()
        return group

    def update_transfer(self, transfer_id: str, draft: TransactionDraft, to_account_id: int) -> str:
        current = self.conn.execute(
            "SELECT tags, source FROM transactions WHERE transfer_id=? LIMIT 1",
            (transfer_id,),
        ).fetchone()
        if current is not None:
            draft.source = str(current["source"] or "")
        self.conn.execute("DELETE FROM transactions WHERE transfer_id=?", (transfer_id,))
        self._insert_transfer(draft, to_account_id, transfer_id)
        self.conn.commit()
        self._mark_modified(
            *(row.id for row in self.transfer_legs(transfer_id))
        )
        self._notify_transaction_changed()
        return transfer_id

    def _insert_transfer(self, draft: TransactionDraft, to_account_id: int, group: str) -> None:
        amount = abs(float(draft.amount))
        cleared, reconciled, voided = normalize_status_flags(
            draft.cleared, draft.reconciled, draft.voided
        )
        payee = draft.payee.strip() or "Transfer"
        for account_id, signed_amount in (
            (draft.account_id, -amount),
            (to_account_id, amount),
        ):
            self.conn.execute(
                "INSERT INTO transactions(account_id, date, payee, category_id, amount, memo, "
                "cleared, reconciled, remind, flagged, voided, payment, number, tags, "
                "source, transfer_id, uuid) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    account_id,
                    draft.date,
                    payee,
                    None,
                    signed_amount,
                    draft.memo.strip(),
                    1 if cleared else 0,
                    1 if reconciled else 0,
                    1 if draft.remind else 0,
                    1 if draft.flagged else 0,
                    1 if voided else 0,
                    draft.payment.strip(),
                    draft.number.strip(),
                    with_transfer_tag(draft.tags.strip()),
                    draft.source.strip(),
                    group,
                    uuid.uuid4().hex,
                ),
            )

    def transfer_legs(self, transfer_id: str) -> list[TransactionRow]:
        return [
            self._to_transaction_row(r)
            for r in self._transaction_query("WHERE t.transfer_id = ?", (transfer_id,))
        ]

    def update_transaction(
        self, transaction_id: int, draft: TransactionDraft, *, _notify: bool = True
    ) -> None:
        cleared, reconciled, voided = normalize_status_flags(
            draft.cleared, draft.reconciled, draft.voided
        )
        tags = draft.tags.strip()
        self.conn.execute(
            "UPDATE transactions SET account_id=?, date=?, payee=?, category_id=?, amount=?, "
            "memo=?, cleared=?, reconciled=?, remind=?, flagged=?, voided=?, payment=?, number=?, tags=? "
            "WHERE id=?",
            (
                draft.account_id,
                draft.date,
                draft.payee.strip(),
                None if draft.splits else draft.category_id,
                float(draft.amount),
                draft.memo.strip(),
                1 if cleared else 0,
                1 if reconciled else 0,
                1 if draft.remind else 0,
                1 if draft.flagged else 0,
                1 if voided else 0,
                draft.payment.strip(),
                draft.number.strip(),
                tags,
                transaction_id,
            ),
        )
        self._insert_splits(transaction_id, draft.splits)
        self.conn.commit()
        self._refresh_transfer_tags([transaction_id])
        self._mark_modified(transaction_id)
        if _notify:
            self._notify_transaction_changed()

    def _insert_splits(
        self, transaction_id: int, splits: list[SplitDraft]
    ) -> None:
        self.conn.execute(
            "DELETE FROM transaction_splits WHERE transaction_id=?",
            (transaction_id,),
        )
        for index, split in enumerate(splits):
            self.conn.execute(
                "INSERT INTO transaction_splits("
                "transaction_id, category_id, amount, memo, tags, sort_order"
                ") VALUES (?,?,?,?,?,?)",
                (
                    transaction_id,
                    split.category_id,
                    float(split.amount),
                    split.memo.strip(),
                    split.tags.strip(),
                    index,
                ),
            )

    def splits_for_transactions(
        self, transaction_ids: list[int]
    ) -> dict[int, list[SplitDraft]]:
        """Split lines keyed by parent transaction id, with category metadata."""
        ids = sorted({int(transaction_id) for transaction_id in transaction_ids})
        result: dict[int, list[SplitDraft]] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            if not chunk:
                continue
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"""
                SELECT s.id, s.transaction_id, s.category_id, s.amount,
                       s.memo, s.tags, s.sort_order,
                       CASE WHEN p.name IS NOT NULL AND p.name <> ''
                            THEN p.name || ' : ' || c.name ELSE c.name END
                           AS category_name,
                       c.color AS category_color, c.kind AS category_kind
                FROM transaction_splits s
                LEFT JOIN categories c ON c.id = s.category_id
                LEFT JOIN categories p ON p.id = c.parent_id
                WHERE s.transaction_id IN ({placeholders})
                ORDER BY s.transaction_id, s.sort_order, s.id
                """,
                chunk,
            )
            for row in rows:
                parent_id = int(row["transaction_id"])
                result.setdefault(parent_id, []).append(
                    SplitDraft(
                        id=int(row["id"]),
                        category_id=row["category_id"],
                        amount=float(row["amount"]),
                        memo=row["memo"] or "",
                        tags=row["tags"] or "",
                        category_name=row["category_name"] or "Uncategorized",
                        category_color=row["category_color"] or "",
                        category_kind=row["category_kind"] or "expense",
                    )
                )
        return result

    def splits_for(self, transaction_id: int) -> list[SplitDraft]:
        return self.splits_for_transactions([transaction_id]).get(
            int(transaction_id), []
        )

    def snapshot_splits(self, transaction_ids: list[int]) -> list[dict]:
        ids = sorted({int(transaction_id) for transaction_id in transaction_ids})
        snapshot: list[dict] = []
        columns = ", ".join(SPLIT_COLUMNS)
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            if not chunk:
                continue
            placeholders = ",".join("?" for _ in chunk)
            snapshot.extend(
                dict(row)
                for row in self.conn.execute(
                    f"SELECT {columns} FROM transaction_splits "
                    f"WHERE transaction_id IN ({placeholders})",
                    chunk,
                )
            )
        return snapshot

    def update_transactions(
        self,
        transaction_ids: list[int],
        *,
        payee: object = _UNCHANGED,
        category_id: object = _UNCHANGED,
        payment: object = _UNCHANGED,
        number: object = _UNCHANGED,
        tags: object = _UNCHANGED,
        memo: object = _UNCHANGED,
    ) -> None:
        """Update only the supplied fields on every listed transaction."""
        if not transaction_ids:
            return
        assignments: list[str] = []
        params: list = []
        for column, value in (
            ("payee", payee),
            ("category_id", category_id),
            ("payment", payment),
            ("number", number),
            ("memo", memo),
        ):
            if value is _UNCHANGED:
                continue
            assignments.append(f"{column}=?")
            params.append(value.strip() if isinstance(value, str) else value)
        tags_requested = tags is not _UNCHANGED
        if assignments:
            for start in range(0, len(transaction_ids), 500):
                chunk = transaction_ids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                self.conn.execute(
                    f"UPDATE transactions SET {', '.join(assignments)} "
                    f"WHERE id IN ({placeholders})",
                    (*params, *chunk),
                )
        if tags_requested:
            requested = tags.strip() if isinstance(tags, str) else ""
            for transaction_id in transaction_ids:
                self.conn.execute(
                    "UPDATE transactions SET tags=? WHERE id=?",
                    (requested, transaction_id),
                )
        if not assignments and not tags_requested:
            return
        self.conn.commit()
        if tags_requested:
            self._refresh_transfer_tags(transaction_ids)
        self._mark_modified(*transaction_ids)
        self._notify_transaction_changed()

    def reorder_transactions(self, ordered_ids: list[int]) -> None:
        """Persist a manual within-day order for ledger transactions.

        ``ordered_ids`` is ordered from the lowest canonical position to the
        highest; the ledger applies it according to the active Date sort
        direction.
        """
        ids = [int(transaction_id) for transaction_id in ordered_ids]
        if not ids:
            return
        for order, transaction_id in enumerate(ids):
            self.conn.execute(
                "UPDATE transactions SET sort_order=? WHERE id=?",
                (order, transaction_id),
            )
        self.conn.commit()
        self._notify_transaction_changed()

    def update_transaction_flags(
        self,
        transaction_ids: list[int],
        *,
        cleared: bool | None = None,
        reconciled: bool | None = None,
        remind: bool | None = None,
        flagged: bool | None = None,
        voided: bool | None = None,
    ) -> None:
        if not transaction_ids:
            return
        updates: dict[str, int] = {}
        if voided is True:
            updates["voided"] = 1
            updates["cleared"] = 0
            updates["reconciled"] = 0
        else:
            if reconciled is not None:
                updates["reconciled"] = 1 if reconciled else 0
                if reconciled:
                    updates["cleared"] = 1
            if cleared is not None:
                updates["cleared"] = 1 if cleared else 0
                if not cleared:
                    updates["reconciled"] = 0
            if voided is not None:
                updates["voided"] = 1 if voided else 0
            if reconciled is True or cleared is True:
                updates["voided"] = 0
        if remind is not None:
            updates["remind"] = 1 if remind else 0
        if flagged is not None:
            updates["flagged"] = 1 if flagged else 0
        if not updates:
            return
        related = (
            self.refund_related_ids(transaction_ids)
            if voided is True
            else set(int(transaction_id) for transaction_id in transaction_ids)
        )
        columns = list(updates)
        assignments = ", ".join(f"{column}=?" for column in columns)
        params = [updates[column] for column in columns]
        sql = f"UPDATE transactions SET {assignments} WHERE id=?"
        for transaction_id in transaction_ids:
            self.conn.execute(sql, (*params, transaction_id))
        if voided is True and related:
            ordered = sorted(related)
            placeholders = ",".join("?" for _ in ordered)
            self.conn.execute(
                f"UPDATE transactions SET refund_of_id=NULL "
                f"WHERE id IN ({placeholders}) OR refund_of_id IN ({placeholders})",
                (*ordered, *ordered),
            )
        self.conn.commit()
        self._mark_modified(*sorted(related))
        self._notify_transaction_changed()

    def delete_transaction(self, transaction_id: int) -> None:
        row = self.conn.execute(
            "SELECT transfer_id FROM transactions WHERE id=?", (transaction_id,)
        ).fetchone()
        if row is not None and row["transfer_id"]:
            removed = [
                int(item["id"])
                for item in self.conn.execute(
                    "SELECT id FROM transactions WHERE transfer_id=?",
                    (row["transfer_id"],),
                )
            ]
            self.conn.execute(
                "DELETE FROM transactions WHERE transfer_id=?", (row["transfer_id"],)
            )
        else:
            removed = [int(transaction_id)]
            self.conn.execute("DELETE FROM transactions WHERE id=?", (transaction_id,))
        if removed:
            placeholders = ",".join("?" for _ in removed)
            self.conn.execute(
                f"UPDATE transactions SET refund_of_id=NULL "
                f"WHERE refund_of_id IN ({placeholders})",
                tuple(removed),
            )
        self.conn.commit()
        self.session_modified_ids.difference_update(removed)
        self.session_go_ids.difference_update(removed)
        self._notify_transaction_changed()

    def snapshot_transactions(self, transaction_ids: list[int]) -> list[dict]:
        """Return complete row values for the requested transaction ids."""
        ids = sorted({int(transaction_id) for transaction_id in transaction_ids})
        snapshot: list[dict] = []
        columns = ", ".join(TRANSACTION_COLUMNS)
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            if not chunk:
                continue
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"SELECT {columns} FROM transactions WHERE id IN ({placeholders})",
                chunk,
            )
            snapshot.extend(dict(row) for row in rows)
        return snapshot

    def restore_transactions(
        self,
        snapshot: list[dict],
        remove_ids: list[int],
        split_snapshot: list[dict] | None = None,
    ) -> None:
        """Replace the current rows with a previous snapshot.

        ``remove_ids`` lists every id the undone action created or changed, so
        replacements added by the action are deleted before the old rows return.
        """
        ids = sorted(
            {int(transaction_id) for transaction_id in remove_ids}
            | {int(row["id"]) for row in snapshot}
        )
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            self.conn.execute(
                f"DELETE FROM transactions WHERE id IN ({placeholders})", chunk
            )
        if snapshot:
            self.conn.execute("PRAGMA defer_foreign_keys = ON")
            columns = ", ".join(TRANSACTION_COLUMNS)
            placeholders = ",".join("?" for _ in TRANSACTION_COLUMNS)
            self.conn.executemany(
                f"INSERT INTO transactions ({columns}) VALUES ({placeholders})",
                [
                    tuple(row[column] for column in TRANSACTION_COLUMNS)
                    for row in snapshot
                ],
            )
        if split_snapshot:
            split_ids = sorted({int(row["id"]) for row in split_snapshot})
            parent_ids = sorted(
                {int(row["transaction_id"]) for row in split_snapshot}
            )
            for start in range(0, len(split_ids), 500):
                chunk = split_ids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                self.conn.execute(
                    f"DELETE FROM transaction_splits WHERE id IN ({placeholders})",
                    chunk,
                )
            for start in range(0, len(parent_ids), 500):
                chunk = parent_ids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                self.conn.execute(
                    f"DELETE FROM transaction_splits "
                    f"WHERE transaction_id IN ({placeholders})",
                    chunk,
                )
            columns = ", ".join(SPLIT_COLUMNS)
            placeholders = ",".join("?" for _ in SPLIT_COLUMNS)
            self.conn.executemany(
                f"INSERT INTO transaction_splits ({columns}) VALUES ({placeholders})",
                [
                    tuple(row[column] for column in SPLIT_COLUMNS)
                    for row in split_snapshot
                ],
            )
        self.conn.commit()
        restored = {int(row["id"]) for row in snapshot}
        self.session_modified_ids.difference_update(
            set(int(value) for value in remove_ids) - restored
        )
        self._refresh_transfer_tags(list(restored))
        self._mark_modified(*restored)
        self._notify_transaction_changed()

    def max_transaction_id(self) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(MAX(id), 0) AS max_id FROM transactions"
        ).fetchone()
        return int(row["max_id"])

    def transaction_ids_after(self, transaction_id: int) -> list[int]:
        return [
            int(row["id"])
            for row in self.conn.execute(
                "SELECT id FROM transactions WHERE id > ? ORDER BY id",
                (int(transaction_id),),
            )
        ]

    def _transaction_query(self, where: str = "", params: tuple = ()) -> list[sqlite3.Row]:
        return self._rows(
            f"""
            SELECT t.*, a.name AS account_name,
                   CASE WHEN p.name IS NOT NULL AND p.name <> ''
                        THEN p.name || ' : ' || c.name ELSE c.name END
                       AS category_name,
                   c.color AS category_color, c.kind AS category_kind,
                   (
                       SELECT a2.name
                       FROM transactions t2
                       JOIN accounts a2 ON a2.id = t2.account_id
                       WHERE t2.transfer_id = t.transfer_id
                         AND t.transfer_id IS NOT NULL
                         AND t2.id <> t.id
                       ORDER BY t2.id
                       LIMIT 1
                   ) AS transfer_counterpart,
                   (
                       SELECT CASE WHEN TRIM(t2.payee) <> ''
                                   THEN t2.date || ' · ' || t2.payee
                                   ELSE t2.date END
                       FROM transactions t2
                       WHERE t2.id = t.refund_of_id
                   ) AS refund_parent_label,
                   (
                       SELECT COUNT(*)
                       FROM transactions t3
                       WHERE t3.refund_of_id = t.id AND t3.voided = 0
                   ) AS refund_count,
                   (
                       SELECT COALESCE(SUM(t3.amount), 0)
                       FROM transactions t3
                       WHERE t3.refund_of_id = t.id AND t3.voided = 0
                   ) AS refunded_total
            FROM transactions t
            JOIN accounts a ON a.id = t.account_id
            LEFT JOIN categories c ON c.id = t.category_id
            LEFT JOIN categories p ON p.id = c.parent_id
            {where}
            ORDER BY t.date, t.id
            """,
            params,
        )

    @staticmethod
    def _to_transaction_row(r: sqlite3.Row, balance: float = 0.0) -> TransactionRow:
        transfer_id = r["transfer_id"]
        amount = float(r["amount"])
        counterpart = (
            r["transfer_counterpart"]
            if "transfer_counterpart" in r.keys()
            else ""
        ) or ""
        if transfer_id and counterpart:
            if amount < 0:
                transfer_label = f"{r['account_name']}->{counterpart}"
            else:
                transfer_label = f"{counterpart}->{r['account_name']}"
        else:
            transfer_label = ""
        category_name = r["category_name"] or (
            "Transfer"
            if transfer_id and r["category_id"] is None
            else "Uncategorized"
        )
        return TransactionRow(
            id=r["id"],
            account_id=r["account_id"],
            account_name=r["account_name"],
            date=r["date"],
            payee=r["payee"],
            category_id=r["category_id"],
            category_name=category_name,
            category_color=theme_category_color(r["category_name"], r["category_color"]),
            category_kind=r["category_kind"] or "expense",
            amount=amount,
            memo=r["memo"],
            cleared=bool(r["cleared"]),
            reconciled=bool(r["reconciled"]),
            remind=bool(r["remind"]),
            flagged=bool(r["flagged"]),
            voided=bool(r["voided"]),
            payment=r["payment"] or "",
            number=r["number"] or "",
            tags=r["tags"] or "",
            source=r["source"] or "",
            transfer_id=transfer_id,
            transfer_label=transfer_label,
            balance=balance,
            sort_order=int(r["sort_order"] or 0)
            if "sort_order" in r.keys()
            else 0,
            refund_of_id=(
                int(r["refund_of_id"])
                if "refund_of_id" in r.keys() and r["refund_of_id"] is not None
                else None
            ),
            refund_parent_label=(
                str(r["refund_parent_label"] or "")
                if "refund_parent_label" in r.keys()
                else ""
            ),
            refund_count=(
                int(r["refund_count"] or 0)
                if "refund_count" in r.keys()
                else 0
            ),
            refunded_total=(
                float(r["refunded_total"] or 0)
                if "refunded_total" in r.keys()
                else 0.0
            ),
        )

    def ledger_rows(self, account_id: int) -> list[TransactionRow]:
        """All transactions for one account, with a running balance.

        Split transactions appear as their parent row followed by one child row
        per category allocation. Only the parent changes the running balance.
        """
        account = self.account(account_id)
        if account is None:
            return []
        raw_rows = self._transaction_query("WHERE t.account_id = ?", (account_id,))
        split_map = self.splits_for_transactions(
            [int(raw["id"]) for raw in raw_rows]
        )
        running = account.opening
        rows: list[TransactionRow] = []
        for raw in raw_rows:
            if not raw["voided"]:
                running += float(raw["amount"])
            parent = self._to_transaction_row(raw, running)
            splits = split_map.get(parent.id, [])
            if splits:
                parent.splits = splits
                parent.category_id = None
                parent.category_name = f"Split · {len(splits)} parts"
                parent.category_color = theme_category_color("", None)
            rows.append(parent)
            for split in splits:
                rows.append(
                    TransactionRow(
                        id=parent.id,
                        account_id=parent.account_id,
                        account_name=parent.account_name,
                        date=parent.date,
                        payee=parent.payee,
                        category_id=split.category_id,
                        category_name=split.category_name,
                        category_color=theme_category_color(
                            split.category_name, split.category_color or None
                        ),
                        category_kind=split.category_kind,
                        amount=split.amount,
                        memo=split.memo,
                        cleared=parent.cleared,
                        reconciled=parent.reconciled,
                        remind=parent.remind,
                        flagged=parent.flagged,
                        voided=parent.voided,
                        payment=parent.payment,
                        number=parent.number,
                        tags=split.tags,
                        source=parent.source,
                        transfer_id=parent.transfer_id,
                        transfer_label=parent.transfer_label,
                        balance=0.0,
                        is_split_child=True,
                        split_parent_id=parent.id,
                        split_id=split.id,
                    )
                )
        return rows

    def _line_transactions(
        self, where: str, params: tuple = ()
    ) -> list[TransactionRow]:
        rows = self._rows(
            f"""
            SELECT l.source_id AS id, l.account_id, a.name AS account_name,
                   l.date, l.payee, l.category_id,
                   CASE WHEN p.name IS NOT NULL AND p.name <> ''
                        THEN p.name || ' : ' || c.name ELSE c.name END
                       AS category_name,
                   c.color AS category_color, c.kind AS category_kind,
                   l.amount, l.memo, l.cleared, l.reconciled, l.remind,
                   l.flagged, l.voided, l.payment, l.number, l.tags,
                   l.source, l.transfer_id,
                   (
                       SELECT a2.name
                       FROM transactions t2
                       JOIN accounts a2 ON a2.id = t2.account_id
                       WHERE t2.transfer_id = l.transfer_id
                         AND l.transfer_id IS NOT NULL
                         AND t2.id <> l.source_id
                       ORDER BY t2.id
                       LIMIT 1
                   ) AS transfer_counterpart
            FROM transaction_lines l
            JOIN accounts a ON a.id = l.account_id
            LEFT JOIN categories c ON c.id = l.category_id
            LEFT JOIN categories p ON p.id = c.parent_id
            {where}
            """,
            params,
        )
        transactions = [self._to_transaction_row(row) for row in rows]
        transactions.sort(key=lambda row: (row.date, row.id), reverse=True)
        return transactions

    def category_transactions(
        self,
        category_id: int,
        include_subcategories: bool = True,
    ) -> list[TransactionRow]:
        """Transactions filed under a category, newest first.

        For a top-level category ``include_subcategories`` also returns its
        children's transactions; a subcategory only ever returns its own rows.
        """
        category = self.category(category_id)
        if category is None:
            return []
        ids = [category_id]
        if include_subcategories and category.parent_id is None:
            ids.extend(
                child.id
                for child in self.categories()
                if child.parent_id == category_id
            )
        placeholders = ",".join("?" for _ in ids)
        return self._line_transactions(
            f"WHERE l.category_id IN ({placeholders})", tuple(ids)
        )

    def uncategorized_transactions(self) -> list[TransactionRow]:
        """Posted non-transfer transactions without a category, newest first."""
        return self._line_transactions(
            "WHERE l.category_id IS NULL AND l.transfer_id IS NULL"
        )

    def transaction(self, transaction_id: int) -> TransactionRow | None:
        rows = self._transaction_query("WHERE t.id = ?", (transaction_id,))
        if not rows:
            return None
        row = self._to_transaction_row(rows[0])
        splits = self.splits_for(row.id)
        if splits:
            row.splits = splits
            row.category_id = None
            row.category_name = f"Split · {len(splits)} parts"
            row.category_color = theme_category_color("", None)
        return row

    def match_credit_card_transfer(
        self,
        account_id: int,
        when: str,
        amount: float,
        days: int = 5,
    ) -> TransactionRow | None:
        """Find an existing transfer leg matching a card-statement row.

        Statement payments arrive a day or two after the bank transfer, so the
        match allows a small date window while requiring the exact amount.
        """
        try:
            target = date.fromisoformat(when)
        except (TypeError, ValueError):
            return None
        start = (target - timedelta(days=days)).isoformat()
        end = (target + timedelta(days=days)).isoformat()
        rows = self._rows(
            """
            SELECT id FROM transactions
            WHERE account_id=? AND transfer_id IS NOT NULL AND voided=0
              AND date BETWEEN ? AND ?
              AND ABS(amount - ?) < 0.01
            ORDER BY ABS(julianday(date) - julianday(?)), id
            LIMIT 1
            """,
            (account_id, start, end, float(amount), when),
        )
        if not rows:
            return None
        return self.transaction(int(rows[0]["id"]))

    def strip_transactions(self) -> tuple[list[TransactionRow], list[TransactionRow]]:
        """Future-dated and remind-flagged posted transactions for the home strip."""
        today = date.today().isoformat()
        future = [
            self._to_transaction_row(r)
            for r in self._transaction_query("WHERE t.date > ? AND t.voided = 0", (today,))
        ]
        remind = [
            self._to_transaction_row(r)
            for r in self._transaction_query("WHERE t.remind = 1 AND t.voided = 0", ())
        ]
        return future, remind

    def payments(self) -> list[str]:
        rows = self._rows(
            "SELECT DISTINCT payment FROM transactions WHERE payment <> '' ORDER BY 1"
        )
        return [r[0] for r in rows]

    def tags(self) -> list[str]:
        rows = self._rows(
            "SELECT tags FROM transactions WHERE tags <> '' "
            "UNION ALL SELECT tags FROM transaction_splits WHERE tags <> ''"
        )
        values: set[str] = set()
        for row in rows:
            values.update(part for part in row[0].split() if part)
        return sorted(values)

    def payees(self) -> list[str]:
        return [
            str(row["name"])
            for row in self._rows(
                "SELECT name FROM payees ORDER BY name COLLATE NOCASE"
            )
        ]

    def payee_records(self) -> list[Payee]:
        """Registered payees with posted + scheduled transaction counts."""
        rows = self._rows(
            """
            SELECT p.id, p.name, p.notes,
                   (SELECT COUNT(*) FROM transactions t
                    WHERE TRIM(t.payee) = p.name COLLATE NOCASE) +
                   (SELECT COUNT(*) FROM scheduled s
                    WHERE TRIM(s.payee) = p.name COLLATE NOCASE)
                   AS transaction_count
            FROM payees p
            ORDER BY p.name COLLATE NOCASE, p.id
            """
        )
        return [
            Payee(
                id=int(row["id"]),
                name=row["name"],
                notes=row["notes"] or "",
                transaction_count=int(row["transaction_count"]),
            )
            for row in rows
        ]

    def payee(self, payee_id: int) -> Payee | None:
        row = self.conn.execute(
            "SELECT id, name, notes FROM payees WHERE id = ?",
            (int(payee_id),),
        ).fetchone()
        if row is None:
            return None
        return Payee(
            id=int(row["id"]),
            name=row["name"],
            notes=row["notes"] or "",
            transaction_count=self.payee_usage(int(row["id"])),
        )

    def payee_by_name(self, name: str) -> Payee | None:
        row = self.conn.execute(
            "SELECT id FROM payees WHERE name = ? COLLATE NOCASE",
            (name.strip(),),
        ).fetchone()
        return self.payee(int(row["id"])) if row is not None else None

    def payee_usage(self, payee_id: int) -> int:
        row = self.conn.execute(
            "SELECT name FROM payees WHERE id = ?",
            (int(payee_id),),
        ).fetchone()
        if row is None:
            return 0
        name = row["name"]
        count = self.conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM transactions
                 WHERE TRIM(payee) = ? COLLATE NOCASE) +
                (SELECT COUNT(*) FROM scheduled
                 WHERE TRIM(payee) = ? COLLATE NOCASE)
            """,
            (name, name),
        ).fetchone()
        return int(count[0])

    def payee_default_category(
        self, payee: str, kind: str = "expense"
    ) -> int | None:
        """Most-used non-voided category for ``payee`` and transaction type."""
        name = payee.strip()
        if not name or kind not in ("expense", "income"):
            return None
        row = self.conn.execute(
            """
            SELECT l.category_id AS category_id,
                   COUNT(*) AS uses,
                   MAX(l.date) AS last_used
            FROM transaction_lines l
            JOIN categories c ON c.id = l.category_id
            WHERE l.voided = 0
              AND l.transfer_id IS NULL
              AND l.category_id IS NOT NULL
              AND c.kind = ?
              AND TRIM(l.payee) = ? COLLATE NOCASE
            GROUP BY l.category_id
            ORDER BY uses DESC, last_used DESC, l.category_id ASC
            LIMIT 1
            """,
            (kind, name),
        ).fetchone()
        return int(row["category_id"]) if row is not None else None

    def add_payee(self, name: str, notes: str = "") -> int:
        name = name.strip()
        if not name:
            raise ValueError("Payee name cannot be empty.")
        if self.payee_by_name(name) is not None:
            raise ValueError("A payee with that name already exists.")
        cur = self.conn.execute(
            "INSERT INTO payees(name, notes) VALUES (?, ?)",
            (name, notes.strip()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_payee(self, payee_id: int, name: str, notes: str = "") -> None:
        current = self.payee(payee_id)
        if current is None:
            raise ValueError("That payee no longer exists.")
        name = name.strip()
        if not name:
            raise ValueError("Payee name cannot be empty.")
        existing = self.payee_by_name(name)
        if existing is not None and existing.id != int(payee_id):
            raise ValueError("A payee with that name already exists.")
        renamed_ids: list[int] = []
        if name != current.name:
            renamed_ids = [
                int(row["id"])
                for row in self.conn.execute(
                    "SELECT id FROM transactions "
                    "WHERE TRIM(payee) = ? COLLATE NOCASE",
                    (current.name,),
                )
            ]
        with self.conn:
            self.conn.execute(
                "UPDATE payees SET name = ?, notes = ? WHERE id = ?",
                (name, notes.strip(), int(payee_id)),
            )
            if name != current.name:
                self.conn.execute(
                    "UPDATE transactions SET payee = ? "
                    "WHERE TRIM(payee) = ? COLLATE NOCASE",
                    (name, current.name),
                )
                self.conn.execute(
                    "UPDATE scheduled SET payee = ? "
                    "WHERE TRIM(payee) = ? COLLATE NOCASE",
                    (name, current.name),
                )
        self._mark_modified(*renamed_ids)
        if renamed_ids:
            self._notify_transaction_changed()

    def delete_payee(
        self, payee_id: int, replacement_id: int | None = None
    ) -> int:
        """Delete a payee, optionally reassigning its transactions first."""
        payee = self.payee(payee_id)
        if payee is None:
            raise ValueError("That payee no longer exists.")
        usage = self.payee_usage(payee_id)
        reassigned_ids: list[int] = []
        with self.conn:
            if usage:
                if replacement_id is None:
                    raise ValueError(
                        "Choose a replacement payee for the associated transactions."
                    )
                if int(replacement_id) == int(payee_id):
                    raise ValueError("Choose a different replacement payee.")
                replacement = self.payee(int(replacement_id))
                if replacement is None:
                    raise ValueError("The replacement payee no longer exists.")
                reassigned_ids = [
                    int(row["id"])
                    for row in self.conn.execute(
                        "SELECT id FROM transactions "
                        "WHERE TRIM(payee) = ? COLLATE NOCASE",
                        (payee.name,),
                    )
                ]
                self.conn.execute(
                    "UPDATE transactions SET payee = ? "
                    "WHERE TRIM(payee) = ? COLLATE NOCASE",
                    (replacement.name, payee.name),
                )
                self.conn.execute(
                    "UPDATE scheduled SET payee = ? "
                    "WHERE TRIM(payee) = ? COLLATE NOCASE",
                    (replacement.name, payee.name),
                )
            self.conn.execute("DELETE FROM payees WHERE id = ?", (int(payee_id),))
        self._mark_modified(*reassigned_ids)
        if reassigned_ids:
            self._notify_transaction_changed()
        return usage

    # ----------------------------------------------------------------- rules
    @staticmethod
    def _rule_from_row(row: sqlite3.Row) -> Rule:
        return Rule(
            id=int(row["id"]),
            name=row["name"],
            enabled=bool(row["enabled"]),
            sort_order=int(row["sort_order"]),
            search=row["search"],
            match_memo=bool(row["match_memo"]),
            match_payee=bool(row["match_payee"]),
            case_sensitive=bool(row["case_sensitive"]),
            regex=bool(row["regex"]),
            amount_enabled=bool(row["amount_enabled"]),
            amount_and=bool(row["amount_and"]),
            amount_op=row["amount_op"],
            amount=float(row["amount"]),
            assign_payee=row["assign_payee"],
            payee_overwrite=bool(row["payee_overwrite"]),
            category_id=row["category_id"],
            category_overwrite=bool(row["category_overwrite"]),
            assign_payment=row["assign_payment"],
            payment_overwrite=bool(row["payment_overwrite"]),
            assign_tags=row["assign_tags"],
            tags_overwrite=bool(row["tags_overwrite"]),
            assign_memo=row["assign_memo"],
            memo_overwrite=bool(row["memo_overwrite"]),
            conditions=_rule_conditions_from_json(row["conditions"]),
            condition_mode=row["condition_mode"] or "any",
        )

    def rules(self) -> list[Rule]:
        """All assignment rules in the order they are applied."""
        rows = self._rows("SELECT * FROM rules ORDER BY sort_order, id")
        return [self._rule_from_row(row) for row in rows]

    def rule(self, rule_id: int) -> Rule | None:
        row = self.conn.execute("SELECT * FROM rules WHERE id=?", (rule_id,)).fetchone()
        return self._rule_from_row(row) if row is not None else None

    def add_rule(self, rule: Rule) -> int:
        rule.validate()
        conditions = rule.effective_conditions()
        primary = conditions[0]
        conditions_json = json.dumps(
            [_rule_condition_data(condition) for condition in conditions],
            ensure_ascii=False,
        )
        order = rule.sort_order
        if not order:
            row = self.conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM rules"
            ).fetchone()
            order = int(row[0])
        cur = self.conn.execute(
            "INSERT INTO rules(name, enabled, sort_order, search, match_memo, "
            "match_payee, case_sensitive, regex, amount_enabled, amount_and, "
            "amount_op, amount, conditions, condition_mode, assign_payee, "
            "payee_overwrite, category_id, category_overwrite, assign_payment, "
            "payment_overwrite, assign_tags, tags_overwrite, assign_memo, "
            "memo_overwrite) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                rule.name,
                1 if rule.enabled else 0,
                order,
                primary.search,
                1 if primary.match_memo else 0,
                1 if primary.match_payee else 0,
                1 if primary.case_sensitive else 0,
                1 if primary.regex else 0,
                1 if primary.amount_enabled else 0,
                1 if primary.amount_and else 0,
                primary.amount_op,
                float(primary.amount),
                conditions_json,
                rule.condition_mode,
                rule.assign_payee,
                1 if rule.payee_overwrite else 0,
                rule.category_id,
                1 if rule.category_overwrite else 0,
                rule.assign_payment,
                1 if rule.payment_overwrite else 0,
                rule.assign_tags,
                1 if rule.tags_overwrite else 0,
                rule.assign_memo,
                1 if rule.memo_overwrite else 0,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_rule(self, rule: Rule) -> None:
        rule.validate()
        conditions = rule.effective_conditions()
        primary = conditions[0]
        conditions_json = json.dumps(
            [_rule_condition_data(condition) for condition in conditions],
            ensure_ascii=False,
        )
        self.conn.execute(
            "UPDATE rules SET name=?, enabled=?, search=?, match_memo=?, "
            "match_payee=?, case_sensitive=?, regex=?, amount_enabled=?, "
            "amount_and=?, amount_op=?, amount=?, conditions=?, "
            "condition_mode=?, assign_payee=?, payee_overwrite=?, category_id=?, "
            "category_overwrite=?, assign_payment=?, payment_overwrite=?, "
            "assign_tags=?, tags_overwrite=?, assign_memo=?, memo_overwrite=? "
            "WHERE id=?",
            (
                rule.name,
                1 if rule.enabled else 0,
                primary.search,
                1 if primary.match_memo else 0,
                1 if primary.match_payee else 0,
                1 if primary.case_sensitive else 0,
                1 if primary.regex else 0,
                1 if primary.amount_enabled else 0,
                1 if primary.amount_and else 0,
                primary.amount_op,
                float(primary.amount),
                conditions_json,
                rule.condition_mode,
                rule.assign_payee,
                1 if rule.payee_overwrite else 0,
                rule.category_id,
                1 if rule.category_overwrite else 0,
                rule.assign_payment,
                1 if rule.payment_overwrite else 0,
                rule.assign_tags,
                1 if rule.tags_overwrite else 0,
                rule.assign_memo,
                1 if rule.memo_overwrite else 0,
                rule.id,
            ),
        )
        self.conn.commit()

    def delete_rule(self, rule_id: int) -> None:
        self.conn.execute("DELETE FROM rules WHERE id=?", (rule_id,))
        self.conn.commit()

    def set_rule_enabled(self, rule_id: int, enabled: bool) -> None:
        self.conn.execute(
            "UPDATE rules SET enabled=? WHERE id=?", (1 if enabled else 0, rule_id)
        )
        self.conn.commit()

    def _apply_rule(self, rule: Rule, draft: TransactionDraft) -> None:
        """Apply one matching rule's assignments, honouring overwrite flags."""
        if rule.assign_payee and (rule.payee_overwrite or not draft.payee.strip()):
            draft.payee = rule.assign_payee
        if rule.category_id is not None and self.category(rule.category_id) is not None:
            if rule.category_overwrite or draft.category_id is None:
                draft.category_id = rule.category_id
        if rule.assign_payment and (
            rule.payment_overwrite or not draft.payment.strip()
        ):
            draft.payment = rule.assign_payment
        if rule.assign_tags and (rule.tags_overwrite or not draft.tags.strip()):
            draft.tags = rule.assign_tags
        # Rules intentionally never change the memo: it identifies duplicates.

    def apply_rules(self, draft: TransactionDraft) -> TransactionDraft:
        """Run every enabled rule against a new transaction and assign fields.

        Rules run in sort order, so a later overwrite rule wins. The draft is
        changed in place and returned for convenience.
        """
        for rule in self.rules():
            if not rule.enabled:
                continue
            if rule.matches(draft.payee, draft.memo, draft.amount):
                self._apply_rule(rule, draft)
        return draft

    def apply_rules_to_transactions(self, transaction_ids: list[int]) -> list[int]:
        """Apply assignment rules to existing transactions.

        Transfer legs and split transactions are skipped because changing just
        one side or the parent would break their linked data. Returns the ids
        whose fields actually changed.
        """
        changed: list[int] = []
        for transaction_id in transaction_ids:
            row = self.transaction(int(transaction_id))
            if row is None or row.transfer_id or row.splits:
                continue
            draft = TransactionDraft(
                date=row.date,
                account_id=row.account_id,
                payee=row.payee,
                category_id=row.category_id,
                amount=row.amount,
                memo=row.memo,
                cleared=row.cleared,
                reconciled=row.reconciled,
                remind=row.remind,
                flagged=row.flagged,
                voided=row.voided,
                payment=row.payment,
                number=row.number,
                tags=row.tags,
            )
            before = (
                draft.payee,
                draft.category_id,
                draft.payment,
                draft.tags,
                draft.memo,
            )
            self.apply_rules(draft)
            after = (
                draft.payee,
                draft.category_id,
                draft.payment,
                draft.tags,
                draft.memo,
            )
            if after != before:
                self.update_transaction(
                    int(transaction_id), draft, _notify=False
                )
                changed.append(int(transaction_id))
        if changed:
            self._notify_transaction_changed()
        return changed

    # --------------------------------------------------------------- templates
    @staticmethod
    def _template_from_row(row: sqlite3.Row) -> Template:
        return Template(
            id=int(row["id"]),
            name=row["name"],
            sort_order=int(row["sort_order"]),
            payee=row["payee"],
            payee_overwrite=bool(row["payee_overwrite"]),
            category_id=row["category_id"],
            category_set=bool(row["category_set"]),
            category_overwrite=bool(row["category_overwrite"]),
            payment=row["payment"],
            payment_overwrite=bool(row["payment_overwrite"]),
            tags=row["tags"],
            tags_overwrite=bool(row["tags_overwrite"]),
            tags_mode=str(
                row["tags_mode"]
                or ("overwrite" if row["tags_overwrite"] else "empty")
            ),
            memo="",
            memo_mode="empty",
            status=row["status"] or "",
        )

    def templates(self) -> list[Template]:
        """All saved templates in display order."""
        return [
            self._template_from_row(row)
            for row in self._rows(
                "SELECT * FROM templates ORDER BY sort_order, id"
            )
        ]

    def template(self, template_id: int) -> Template | None:
        row = self.conn.execute(
            "SELECT * FROM templates WHERE id=?", (template_id,)
        ).fetchone()
        return self._template_from_row(row) if row is not None else None

    def add_template(self, template: Template) -> int:
        template.validate()
        order = template.sort_order
        if not order:
            row = self.conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM templates"
            ).fetchone()
            order = int(row[0])
        cur = self.conn.execute(
            "INSERT INTO templates(name, sort_order, payee, payee_overwrite, "
            "category_id, category_set, category_overwrite, payment, "
            "payment_overwrite, tags, tags_overwrite, tags_mode, memo, "
            "memo_mode, status) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                template.name,
                order,
                template.payee,
                1 if template.payee_overwrite else 0,
                template.category_id,
                1 if template.category_set else 0,
                1 if template.category_overwrite else 0,
                template.payment,
                1 if template.payment_overwrite else 0,
                template.tags,
                1 if template.tags_overwrite else 0,
                template.tags_mode or (
                    "overwrite" if template.tags_overwrite else "empty"
                ),
                "",
                "empty",
                template.status,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_template(self, template: Template) -> None:
        template.validate()
        self.conn.execute(
            "UPDATE templates SET name=?, payee=?, payee_overwrite=?, "
            "category_id=?, category_set=?, category_overwrite=?, payment=?, "
            "payment_overwrite=?, tags=?, tags_overwrite=?, tags_mode=?, "
            "memo=?, memo_mode=?, status=? WHERE id=?",
            (
                template.name,
                template.payee,
                1 if template.payee_overwrite else 0,
                template.category_id,
                1 if template.category_set else 0,
                1 if template.category_overwrite else 0,
                template.payment,
                1 if template.payment_overwrite else 0,
                template.tags,
                1 if template.tags_overwrite else 0,
                template.tags_mode or (
                    "overwrite" if template.tags_overwrite else "empty"
                ),
                "",
                "empty",
                template.status,
                template.id,
            ),
        )
        self.conn.commit()

    def delete_template(self, template_id: int) -> None:
        self.conn.execute("DELETE FROM templates WHERE id=?", (template_id,))
        self.conn.commit()

    @staticmethod
    def _merge_tags(current: str, extra: str) -> str:
        parts = current.split()
        seen = {part.casefold() for part in parts}
        for part in extra.split():
            key = part.casefold()
            if key not in seen:
                parts.append(part)
                seen.add(key)
        return " ".join(parts)

    @staticmethod
    def _template_changes(
        row: sqlite3.Row, values: Template
    ) -> dict[str, object]:
        """Column updates for one transaction, honouring overwrite/fill rules."""
        updates: dict[str, object] = {}

        def is_empty(value: object) -> bool:
            return not str(value or "").strip()

        if values.payee and (
            values.payee_overwrite or is_empty(row["payee"])
        ):
            if str(row["payee"] or "").strip() != values.payee:
                updates["payee"] = values.payee
        if values.category_set and (
            values.category_overwrite or row["category_id"] is None
        ):
            if row["category_id"] != values.category_id:
                updates["category_id"] = values.category_id
        if values.payment and (
            values.payment_overwrite or is_empty(row["payment"])
        ):
            if str(row["payment"] or "").strip() != values.payment:
                updates["payment"] = values.payment
        if values.tags:
            current = str(row["tags"] or "").strip()
            tag_mode = values.tags_mode or (
                "overwrite" if values.tags_overwrite else "empty"
            )
            if tag_mode == "overwrite":
                new_tags = values.tags
            elif tag_mode == "append":
                new_tags = DataStore._merge_tags(current, values.tags)
            else:
                new_tags = values.tags if not current else None
            if new_tags is not None and str(row["tags"] or "") != new_tags:
                updates["tags"] = new_tags
        if values.status:
            status_flags = {
                "none": (0, 0, 0, 0, 0),
                "cleared": (1, 0, 0, 0, 0),
                "reconciled": (1, 1, 0, 0, 0),
                "remind": (0, 0, 1, 0, 0),
                "flagged": (0, 0, 0, 1, 0),
                "voided": (0, 0, 0, 0, 1),
            }.get(values.status)
            if status_flags is not None:
                for column, flag in zip(
                    ("cleared", "reconciled", "remind", "flagged", "voided"),
                    status_flags,
                ):
                    if int(row[column] or 0) != flag:
                        updates[column] = flag
        return updates

    def apply_template_to_transactions(
        self,
        transaction_ids: list[int],
        values: Template,
    ) -> list[int]:
        """Apply template values directly to existing transactions.

        Transfer legs and split transactions are skipped because changing one
        side or the parent would break their linked data. All updates run in a
        single database transaction. Returns the ids that actually changed.
        """
        values.validate()
        ids = sorted({int(transaction_id) for transaction_id in transaction_ids})
        if not ids or not values.has_values():
            return []

        eligible: set[int] = set()
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            for row in self.conn.execute(
                f"SELECT t.id FROM transactions t "
                f"WHERE t.id IN ({placeholders}) AND t.transfer_id IS NULL "
                f"AND NOT EXISTS (SELECT 1 FROM transaction_splits s "
                f"WHERE s.transaction_id = t.id)",
                chunk,
            ):
                eligible.add(int(row[0]))
        if not eligible:
            return []
        ids = [transaction_id for transaction_id in ids if transaction_id in eligible]

        changes: dict[int, dict[str, object]] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            for row in self.conn.execute(
                f"SELECT id, payee, category_id, payment, tags, memo, "
                f"cleared, reconciled, remind, flagged, voided "
                f"FROM transactions WHERE id IN ({placeholders})",
                chunk,
            ):
                updates = self._template_changes(row, values)
                if updates:
                    changes[int(row["id"])] = updates
        if not changes:
            return []

        with self.conn:
            for column in (
                "payee",
                "category_id",
                "payment",
                "tags",
                "cleared",
                "reconciled",
                "remind",
                "flagged",
                "voided",
            ):
                pairs = [
                    (transaction_id, updates[column])
                    for transaction_id, updates in changes.items()
                    if column in updates
                ]
                for start in range(0, len(pairs), 500):
                    chunk = pairs[start : start + 500]
                    cases = " ".join("WHEN ? THEN ?" for _ in chunk)
                    params = [value for pair in chunk for value in pair]
                    placeholders = ",".join("?" for _ in chunk)
                    self.conn.execute(
                        f"UPDATE transactions SET {column} = CASE id {cases} "
                        f"ELSE {column} END WHERE id IN ({placeholders})",
                        (*params, *(pair[0] for pair in chunk)),
                    )
        self._mark_modified(*changes)
        self._notify_transaction_changed()
        return sorted(changes)

    # ------------------------------------------------------------------ meta
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()

    # ------------------------------------------------------------------- csv
    def export_csv(self, path: str | Path) -> int:
        rows = self._rows(
            """
            SELECT t.date, a.name AS account, t.payee,
                   CASE WHEN p.name IS NOT NULL AND p.name <> ''
                        THEN p.name || ' : ' || c.name ELSE c.name END
                       AS category,
                   t.memo, t.amount, t.cleared, t.reconciled, t.remind, t.flagged,
                   t.voided, t.payment, t.number, t.tags, t.source
            FROM transactions t
            JOIN accounts a ON a.id = t.account_id
            LEFT JOIN categories c ON c.id = t.category_id
            LEFT JOIN categories p ON p.id = c.parent_id
            ORDER BY t.date, t.id
            """
        )
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                ["date", "account", "payee", "category", "memo", "amount",
                 "cleared", "reconciled", "remind", "flagged", "voided",
                 "payment", "number", "tags", "source"]
            )
            for r in rows:
                writer.writerow(
                    [
                        r["date"],
                        r["account"],
                        r["payee"],
                        r["category"] or "",
                        r["memo"],
                        f"{r['amount']:.2f}",
                        "yes" if r["cleared"] else "no",
                        "yes" if r["reconciled"] else "no",
                        "yes" if r["remind"] else "no",
                        "yes" if r["flagged"] else "no",
                        "yes" if r["voided"] else "no",
                        r["payment"] or "",
                        r["number"] or "",
                        r["tags"] or "",
                        r["source"] or "",
                    ]
                )
        return len(rows)

    def import_profile(self, headers: list[str]) -> dict[str, str] | None:
        """Return a saved field→header mapping for this header set."""
        row = self.conn.execute(
            "SELECT mapping FROM import_profiles WHERE signature=?",
            (header_signature(headers),),
        ).fetchone()
        if row is None:
            return None
        try:
            saved = json.loads(row["mapping"])
        except (TypeError, ValueError):
            return None
        actual = {normalize(header): header for header in headers}
        mapped: dict[str, str] = {}
        for field, normalized_header in saved.items():
            if normalized_header in actual:
                mapped[field] = actual[normalized_header]
        return mapped or None

    def remember_import_profile(self, headers: list[str], mapping: dict[str, str]) -> None:
        """Persist a mapping keyed by the file's normalized header set."""
        normalized = {
            field: normalize(header)
            for field, header in mapping.items()
            if header
        }
        self.conn.execute(
            "INSERT INTO import_profiles(signature, headers, mapping, updated_at) "
            "VALUES (?,?,?,?) ON CONFLICT(signature) DO UPDATE SET "
            "headers=excluded.headers, mapping=excluded.mapping, "
            "updated_at=excluded.updated_at",
            (
                header_signature(headers),
                json.dumps(headers),
                json.dumps(normalized),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        self.conn.commit()

    def forget_import_profile(self, headers: list[str]) -> None:
        self.conn.execute(
            "DELETE FROM import_profiles WHERE signature=?",
            (header_signature(headers),),
        )
        self.conn.commit()

    # ---------------------------------------------------------- refund links
    def refund_related_ids(self, transaction_ids: list[int]) -> set[int]:
        """Selected ids plus their linked purchases/refunds (one link level)."""
        ids = {
            int(transaction_id)
            for transaction_id in transaction_ids
            if transaction_id is not None
        }
        if not ids:
            return set()
        placeholders = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"""
            SELECT id, refund_of_id FROM transactions
            WHERE id IN ({placeholders})
               OR refund_of_id IN ({placeholders})
            """,
            (*sorted(ids), *sorted(ids)),
        ).fetchall()
        related = set(ids)
        parent_ids: set[int] = set()
        for row in rows:
            row_id = int(row["id"])
            parent_id = row["refund_of_id"]
            if row_id in ids and parent_id is not None:
                parent_ids.add(int(parent_id))
            if parent_id is not None and int(parent_id) in ids:
                related.add(row_id)
        related.update(parent_ids)
        if related:
            ordered = sorted(related)
            placeholders = ",".join("?" for _ in ordered)
            for row in self.conn.execute(
                f"SELECT id FROM transactions WHERE refund_of_id IN ({placeholders})",
                ordered,
            ):
                related.add(int(row["id"]))
        return related

    def link_refund(
        self, purchase_id: int, refund_ids: list[int]
    ) -> None:
        """Link one or more positive refund rows to a negative purchase."""
        purchase = self.transaction(int(purchase_id))
        if purchase is None:
            raise ValueError("The purchase transaction was not found.")
        if purchase.amount >= 0:
            raise ValueError(
                "Refunds can only be linked to an expense (negative amount)."
            )
        if purchase.voided:
            raise ValueError("Voided transactions cannot be linked.")
        if purchase.refund_of_id is not None:
            raise ValueError("That transaction is itself a linked refund.")
        unique_ids = list(
            dict.fromkeys(int(refund_id) for refund_id in refund_ids)
        )
        if not unique_ids:
            raise ValueError("Choose at least one refund transaction.")
        refunds: list[TransactionRow] = []
        for refund_id in unique_ids:
            if refund_id == purchase.id:
                raise ValueError("A transaction cannot refund itself.")
            refund = self.transaction(refund_id)
            if refund is None:
                raise ValueError("A selected refund transaction was not found.")
            if refund.amount <= 0:
                raise ValueError(
                    "Refund links require positive refund transactions."
                )
            if refund.voided:
                raise ValueError("Voided transactions cannot be linked.")
            refunds.append(refund)
        existing_row = self.conn.execute(
            f"""
            SELECT COALESCE(SUM(amount), 0)
            FROM transactions
            WHERE refund_of_id = ? AND voided = 0
              AND id NOT IN ({','.join('?' for _ in unique_ids)})
            """,
            (purchase.id, *unique_ids),
        ).fetchone()
        existing = float(existing_row[0] or 0)
        new_total = sum(refund.amount for refund in refunds)
        if existing + new_total > abs(purchase.amount) + 0.01:
            raise ValueError(
                "Linked refunds cannot exceed the original expense "
                f"({abs(purchase.amount):.2f})."
            )
        for refund_id in unique_ids:
            self.conn.execute(
                "UPDATE transactions SET refund_of_id=? WHERE id=?",
                (purchase.id, refund_id),
            )
        self.conn.commit()
        self._mark_modified(purchase.id, *unique_ids)
        self._notify_transaction_changed()

    def unlink_refunds(self, transaction_ids: list[int]) -> int:
        """Remove refund links touching the selected purchase/refund rows."""
        ids = {int(transaction_id) for transaction_id in transaction_ids}
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT id, refund_of_id FROM transactions WHERE id IN ({placeholders})",
            tuple(sorted(ids)),
        ).fetchall()
        unlink_ids: set[int] = set()
        for row in rows:
            if row["refund_of_id"] is not None:
                unlink_ids.add(int(row["id"]))
        child_rows = self.conn.execute(
            f"SELECT id FROM transactions WHERE refund_of_id IN ({placeholders})",
            tuple(sorted(ids)),
        ).fetchall()
        unlink_ids.update(int(row["id"]) for row in child_rows)
        if not unlink_ids:
            return 0
        child_placeholders = ",".join("?" for _ in unlink_ids)
        self.conn.execute(
            f"UPDATE transactions SET refund_of_id=NULL "
            f"WHERE id IN ({child_placeholders})",
            tuple(sorted(unlink_ids)),
        )
        self.conn.commit()
        self._mark_modified(*sorted(unlink_ids))
        self._notify_transaction_changed()
        return len(unlink_ids)

    def refund_child_ids(self, purchase_id: int) -> list[int]:
        return [
            int(row["id"])
            for row in self.conn.execute(
                "SELECT id FROM transactions "
                "WHERE refund_of_id=? AND voided=0 ORDER BY date, id",
                (int(purchase_id),),
            )
        ]

    def refund_candidates(
        self,
        refund_ids: int | list[int],
        window_days: int = 365,
    ) -> list[TransactionRow]:
        """Suggest purchases for one or more positive refund rows."""
        if isinstance(refund_ids, int):
            ids = [refund_ids]
        else:
            ids = list(dict.fromkeys(int(value) for value in refund_ids))
        refunds = [
            row
            for refund_id in ids
            if (row := self.transaction(refund_id)) is not None
        ]
        if not refunds or any(row.amount <= 0 for row in refunds):
            return []
        refund_total = sum(row.amount for row in refunds)
        refund_memo = " ".join(row.memo for row in refunds if row.memo.strip())
        refund_payee = " ".join(
            row.payee for row in refunds if row.payee.strip()
        )
        refund_date = refunds[0].date
        try:
            anchor_day = date.fromisoformat(refund_date)
        except ValueError:
            anchor_day = date.today()
        existing_rows = self.conn.execute(
            "SELECT refund_of_id, COALESCE(SUM(amount), 0) "
            "FROM transactions WHERE refund_of_id IS NOT NULL AND voided = 0 "
            "GROUP BY refund_of_id"
        ).fetchall()
        existing_refunds = {
            int(row["refund_of_id"]): float(row[1] or 0)
            for row in existing_rows
        }
        purchase_rows = self._transaction_query(
            "WHERE t.amount < 0 AND t.voided = 0 "
            "AND t.transfer_id IS NULL AND t.refund_of_id IS NULL"
        )
        purchases = [self._to_transaction_row(row) for row in purchase_rows]
        scored: list[tuple[int, int, int, TransactionRow]] = []
        refund_folded = fold_search(refund_memo)
        payee_folded = fold_search(refund_payee)
        for purchase in purchases:
            if purchase.id in ids:
                continue
            remaining = abs(purchase.amount) - existing_refunds.get(
                purchase.id, 0.0
            )
            if remaining + 0.01 < refund_total:
                continue
            try:
                purchase_day = date.fromisoformat(purchase.date)
                day_gap = abs((anchor_day - purchase_day).days)
            except ValueError:
                day_gap = window_days + 1
            score = 0
            if purchase.account_id == refunds[0].account_id:
                score += 12
            if day_gap <= window_days:
                if day_gap == 0:
                    score += 14
                elif day_gap <= 7:
                    score += 10
                elif day_gap <= 30:
                    score += 6
                elif day_gap <= 90:
                    score += 3
            if refund_memo.strip() and purchase.memo.strip():
                if duplicate_memos_match(refund_memo, purchase.memo):
                    score += 32
                else:
                    tokens = {
                        token
                        for token in fold_search(purchase.memo).split()
                        if len(token) >= 3
                    }
                    shared = tokens & {
                        token
                        for token in refund_folded.split()
                        if len(token) >= 3
                    }
                    score += min(12, len(shared) * 3)
            if payee_folded and purchase.payee.strip():
                candidate_payee = fold_search(purchase.payee)
                if candidate_payee == payee_folded:
                    score += 24
                elif candidate_payee in payee_folded or payee_folded in candidate_payee:
                    score += 12
            amount_gap = abs(abs(purchase.amount) - refund_total)
            if amount_gap <= 0.05:
                score += 28
            elif amount_gap <= 0.9:
                score += 20
            elif abs(purchase.amount) >= refund_total:
                score += 6
            if score <= 0:
                continue
            scored.append((-score, day_gap, purchase.id, purchase))
        scored.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[3] for item in scored[:100]]

    def import_duplicate_rows(
        self, account_ids: list[int] | None = None
    ) -> list[tuple[int, str, float, str, str]]:
        """Existing ledger rows for occurrence-aware duplicate matching.

        Returns ``(account_id, date, amount, memo, payee)`` tuples. Each row
        can be consumed at most once while previewing an import, so repeated
        incoming rows remain valid until they exhaust matching ledger rows.
        Voided transactions are included for audit-safe duplicate detection.
        """
        sql = (
            "SELECT account_id, date, amount, memo, payee "
            "FROM transactions WHERE 1 = 1"
        )
        params: tuple = ()
        if account_ids is not None:
            ids = list(
                dict.fromkeys(int(account_id) for account_id in account_ids)
            )
            if not ids:
                return []
            sql += f" AND account_id IN ({','.join('?' * len(ids))})"
            params = tuple(ids)
        return [
            (
                int(row["account_id"]),
                str(row["date"]),
                float(row["amount"]),
                str(row["memo"] or ""),
                str(row["payee"] or ""),
            )
            for row in self.conn.execute(sql, params)
        ]

    def import_duplicate_index(
        self, account_ids: list[int] | None = None
    ) -> tuple[
        set[ImportFingerprint],
        dict[ImportAmountKey, list[str]],
        dict[tuple[int, float], list[tuple[str, str]]],
    ]:
        """Exact fingerprints, date windows, and memo containment candidates.

        Voided transactions are included: they remain in the ledger for audit
        purposes and should still be recognised when the same bank row is
        imported again.
        """
        sql = (
            "SELECT account_id, date, memo, payee, amount "
            "FROM transactions WHERE 1 = 1"
        )
        params: tuple = ()
        if account_ids is not None:
            ids = list(dict.fromkeys(int(account_id) for account_id in account_ids))
            if not ids:
                return set(), {}, {}
            sql += f" AND account_id IN ({','.join('?' * len(ids))})"
            params = tuple(ids)
        fingerprints: set[ImportFingerprint] = set()
        dates: dict[ImportAmountKey, list[str]] = {}
        memo_dates: dict[tuple[int, float], list[tuple[str, str]]] = {}
        for row in self.conn.execute(sql, params):
            account_id = int(row["account_id"])
            date_text = str(row["date"])
            amount = float(row["amount"])
            memo = str(row["memo"] or "")
            payee = str(row["payee"] or "")
            fingerprints.add(
                import_fingerprint(
                    account_id, date_text, amount, memo, payee
                )
            )
            key = import_amount_key(account_id, amount, memo, payee)
            dates.setdefault(key, []).append(date_text)
            if memo.strip():
                memo_dates.setdefault(
                    (account_id, round(amount, 2)), []
                ).append((memo, date_text))
        return fingerprints, dates, memo_dates

    def import_fingerprints(self, account_ids: list[int] | None = None) -> set[ImportFingerprint]:
        """Fingerprints for duplicate detection during CSV import."""
        return self.import_duplicate_index(account_ids)[0]

    def import_small_amount_memos(
        self, account_ids: list[int] | None = None
    ) -> dict[int, list[str]]:
        """Memos of existing 0.05-or-less transactions grouped by account.

        Tiny amounts are matched by memo alone during import, regardless of
        posting date or small rounding differences between statements.
        """
        sql = (
            "SELECT account_id, memo FROM transactions "
            "WHERE TRIM(memo) != '' AND ABS(amount) <= ?"
        )
        params: list = [SMALL_AMOUNT_DUPLICATE_LIMIT + 1e-9]
        if account_ids is not None:
            ids = list(
                dict.fromkeys(int(account_id) for account_id in account_ids)
            )
            if not ids:
                return {}
            sql += f" AND account_id IN ({','.join('?' * len(ids))})"
            params.extend(ids)
        memos: dict[int, list[str]] = {}
        for row in self.conn.execute(sql, tuple(params)):
            memos.setdefault(int(row["account_id"]), []).append(
                str(row["memo"] or "")
            )
        return memos

    def import_near_amount_rows(
        self, account_ids: list[int] | None = None
    ) -> dict[tuple[int, str], list[tuple[float, str]]]:
        """Existing dated memo rows used for cent-tolerance deduplication."""
        sql = (
            "SELECT account_id, date, amount, memo FROM transactions "
            "WHERE TRIM(memo) != ''"
        )
        params: list = []
        if account_ids is not None:
            ids = list(
                dict.fromkeys(int(account_id) for account_id in account_ids)
            )
            if not ids:
                return {}
            sql += f" AND account_id IN ({','.join('?' * len(ids))})"
            params.extend(ids)
        rows: dict[tuple[int, str], list[tuple[float, str]]] = {}
        for row in self.conn.execute(sql, tuple(params)):
            rows.setdefault(
                (int(row["account_id"]), str(row["date"])), []
            ).append((float(row["amount"]), str(row["memo"] or "")))
        return rows

    def import_csv(
        self,
        path: str | Path,
        account_id: int | None = None,
        memo_as_payee: bool = False,
        mapping: dict[str, str] | None = None,
        skip_rows: set[int] | None = None,
        apply_rules: bool = True,
        invert_credit_card: bool = False,
        source: str = "",
    ) -> tuple[int, int, int]:
        """Import a CSV, auto-detecting English/Spanish bank header names.

        Files with an account column use the account names in the file. Files
        without one (such as HomeBank bank exports) use ``account_id`` as the
        target account. ``skip_rows`` lets the import dialog leave out rows it
        already marked as duplicates; set ``apply_rules`` to false to import the
        raw rows without running the automatic assignment rules.
        ``invert_credit_card`` turns statement-style credit-card rows (charges
        positive) into LetoBank's liability signs (charges negative).
        ``source`` records the import origin (CSV, Airbnb, Banamex, …) on
        every imported row. Returns added, unreadable, duplicates.
        """
        source = source.strip()
        plan = read_csv_plan(path)
        if mapping is not None:
            plan.mapping = mapping
        if plan.missing_required:
            missing = ", ".join(plan.missing_required)
            raise ValueError(
                f"Could not find the required {missing} column(s) in the CSV. "
                "Supported names include Date/Fecha, Amount/Importe and "
                "Memo/Concepto/Descripción."
            )
        added = 0
        skipped = 0
        duplicates = 0
        for index, row in enumerate(plan.rows):
            if skip_rows is not None and index in skip_rows:
                duplicates += 1
                continue
            try:
                parsed = parse_date(plan.value(row, "date"))
                if parsed is None:
                    raise ValueError("date")
                amount = parse_amount(plan.value(row, "amount"))
                if amount is None or abs(amount) < 1e-9:
                    raise ValueError("amount")
                file_account = plan.value(row, "account")
                if file_account:
                    row_account_id = self._ensure_account(file_account)
                elif account_id is not None:
                    row_account_id = account_id
                else:
                    row_account_id = self._ensure_account("Imported")
                row_account = self.account(row_account_id)
                credit_card = (
                    row_account is not None
                    and row_account.kind == "Credit card"
                )
                stored_amount = (
                    -amount if invert_credit_card and credit_card else amount
                )
                payee = plan.value(row, "payee")
                memo = plan.value(row, "memo")
                if memo_as_payee and not payee and memo:
                    payee = memo
                category_name = plan.value(row, "category")
                category_id = None
                if category_name:
                    try:
                        category_id = self.ensure_category(
                            category_name,
                            "income" if stored_amount > 0 else "expense",
                        )
                    except ValueError:
                        # Unreadable category text should not abort the import;
                        # keep the row and leave it uncategorized.
                        category_id = None
                cleared, reconciled, remind, flagged, voided = statuses_from_row(plan, row)
                draft = TransactionDraft(
                    date=parsed.isoformat(),
                    account_id=row_account_id,
                    payee=payee,
                    category_id=category_id,
                    amount=stored_amount,
                    memo=memo,
                    cleared=cleared,
                    reconciled=reconciled,
                    remind=remind,
                    flagged=flagged,
                    voided=voided,
                    payment=plan.value(row, "payment"),
                    number=plan.value(row, "number"),
                    tags=plan.value(row, "tags"),
                )
                if apply_rules:
                    draft = self.apply_rules(draft)
                cleared, reconciled, voided = normalize_status_flags(
                    draft.cleared, draft.reconciled, draft.voided
                )
                self.conn.execute(
                    "INSERT INTO transactions(account_id, date, payee, category_id, amount, memo, "
                    "cleared, reconciled, remind, flagged, voided, payment, number, tags, "
                    "source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        draft.account_id,
                        draft.date,
                        draft.payee.strip(),
                        draft.category_id,
                        float(draft.amount),
                        draft.memo.strip(),
                        1 if cleared else 0,
                        1 if reconciled else 0,
                        1 if draft.remind else 0,
                        1 if draft.flagged else 0,
                        1 if voided else 0,
                        draft.payment.strip(),
                        draft.number.strip(),
                        draft.tags.strip(),
                        source or plan.value(row, "source").strip(),
                    ),
                )
                added += 1
            except Exception:
                skipped += 1
        self.conn.commit()
        if added:
            self._notify_transaction_changed()
        return added, skipped, duplicates

    def _ensure_account(self, name: str) -> int:
        row = self.conn.execute("SELECT id FROM accounts WHERE name=?", (name.strip(),)).fetchone()
        if row:
            return int(row[0])
        return self.add_account(name.strip() or "Imported", "Bank", 0.0)

    def ensure_category(self, name: str, kind: str = "expense") -> int:
        """Find or create a category from typed text.

        A plain name creates a top-level category; ``parent:child`` (with or
        without spaces around the colon) creates the parent when needed and
        returns the child. Matching is case-insensitive, so typing an existing
        name reuses that category instead of creating a duplicate.
        """
        label = name.strip()
        if not label:
            raise ValueError("Category names cannot be empty")

        parent_name, child_name = "", label
        if ":" in label:
            head, _, tail = label.partition(":")
            head, tail = head.strip(), tail.strip()
            if head and tail:
                parent_name, child_name = head, tail
            elif head:
                # A trailing colon is harmless while typing: keep the name.
                child_name = head
            elif tail:
                child_name = tail
            else:
                raise ValueError("Category names cannot be empty")

        parent_id = None
        if parent_name:
            parent_id = self.ensure_category(parent_name, kind)

        folded = child_name.casefold()
        for category in self.categories():
            if category.parent_id == parent_id and category.name.casefold() == folded:
                return category.id

        parent = self.category(parent_id)
        if parent is not None:
            kind = parent.kind
        color = (
            parent.color
            if parent is not None
            else theme_category_color(child_name, "#8a8a8a")
        )
        cur = self.conn.execute(
            "INSERT INTO categories(name, kind, color, sort_order, parent_id) "
            "VALUES (?,?,?,?,?)",
            (
                child_name,
                kind,
                color,
                parent.sort_order
                if parent is not None
                else self._next_category_order(),
                parent_id,
            ),
        )
        return int(cur.lastrowid)

    # --------------------------------------------------------------- LAN sync
    def transaction_uuid(self, transaction_id: int) -> str | None:
        """Return the sync identity stored for a row, if it has one."""
        row = self.conn.execute(
            "SELECT uuid FROM transactions WHERE id = ?", (int(transaction_id),)
        ).fetchone()
        return None if row is None else row["uuid"]

    def sync_meta(self) -> dict:
        """Reference data the phone companion needs to label its form.

        Categories are flattened to HomeBank's ``Parent : Child`` form so the
        phone can send back a single display name.
        """
        categories = []
        for category in self.categories():
            name = (
                f"{category.parent_name} : {category.name}"
                if category.parent_name
                else category.name
            )
            categories.append({"name": name, "kind": category.kind})
        return {
            "accounts": [{"name": a.name, "kind": a.kind} for a in self.accounts()],
            "categories": categories,
            "payees": self.payees(),
            "payments": self.payments(),
            "tags": self.tags(),
            "statuses": list(_SYNC_STATUS_FLAGS),
            "utility_meters": self.utility_sync_meta(),
        }

    def ingest_sync_transactions(
        self, items: list[dict], *, apply_rules: bool = True
    ) -> list[dict]:
        """Insert transactions posted by the phone; safe to retry.

        Each item is validated and inserted independently, so one bad row does
        not block the rest. A repeated ``uuid`` is reported as ``duplicate``
        without touching the database.
        """
        with self._batch_transaction_changes():
            return [
                self._ingest_sync_transaction(item, apply_rules=apply_rules)
                for item in items
            ]

    def _ingest_sync_transaction(
        self, item: dict, *, apply_rules: bool = True
    ) -> dict:
        if not isinstance(item, dict):
            return {
                "uuid": None,
                "status": "error",
                "id": None,
                "error": "transaction must be a JSON object",
            }
        raw_uuid = item.get("uuid")
        if not isinstance(raw_uuid, str) or not raw_uuid.strip():
            return {
                "uuid": None,
                "status": "error",
                "id": None,
                "error": "uuid is required",
            }
        sync_id = raw_uuid.strip()
        existing = self.conn.execute(
            "SELECT id FROM transactions WHERE uuid = ?", (sync_id,)
        ).fetchone()
        if existing is not None:
            return {
                "uuid": sync_id,
                "status": "duplicate",
                "id": int(existing["id"]),
                "error": None,
            }
        try:
            draft = self._sync_draft(item)
        except ValueError as exc:
            return {
                "uuid": sync_id,
                "status": "error",
                "id": None,
                "error": str(exc),
            }
        try:
            transaction_id = self.add_transaction(
                draft,
                apply_rules=apply_rules,
                sync_uuid=sync_id,
                source="LetoBank GO",
            )
        except sqlite3.IntegrityError:
            # Two phone batches raced on the same uuid; the other one won.
            row = self.conn.execute(
                "SELECT id FROM transactions WHERE uuid = ?", (sync_id,)
            ).fetchone()
            if row is not None:
                return {
                    "uuid": sync_id,
                    "status": "duplicate",
                    "id": int(row["id"]),
                    "error": None,
                }
            raise
        self._mark_go_import(transaction_id)
        return {
            "uuid": sync_id,
            "status": "inserted",
            "id": transaction_id,
            "error": None,
        }

    def _sync_draft(self, item: dict) -> TransactionDraft:
        """Turn one phone payload into a draft, raising ``ValueError`` on junk."""
        date_text = str(item.get("date") or "").strip()
        try:
            parsed_date = date.fromisoformat(date_text)
        except ValueError as exc:
            raise ValueError("date must be YYYY-MM-DD") from exc

        account_name = str(item.get("account") or "").strip()
        if not account_name:
            raise ValueError("account is required")
        account_id = next(
            (
                account.id
                for account in self.accounts()
                if account.name.casefold() == account_name.casefold()
            ),
            None,
        )
        if account_id is None:
            raise ValueError(f"unknown account: {account_name}")

        try:
            amount = round(float(item.get("amount")), 2)
        except (TypeError, ValueError) as exc:
            raise ValueError("amount must be a number") from exc
        if amount == 0:
            raise ValueError("amount cannot be zero")

        status = str(item.get("status") or "cleared").strip().lower()
        flags = _SYNC_STATUS_FLAGS.get(status)
        if flags is None:
            raise ValueError(f"unknown status: {status}")

        category_name = str(item.get("category") or "").strip()

        return TransactionDraft(
            date=parsed_date.isoformat(),
            account_id=account_id,
            payee=str(item.get("payee") or "").strip(),
            category_id=(
                self.ensure_category(
                    category_name, "income" if amount > 0 else "expense"
                )
                if category_name
                else None
            ),
            amount=amount,
            memo=str(item.get("memo") or "").strip(),
            payment=str(item.get("payment") or "").strip(),
            number=str(item.get("number") or "").strip(),
            tags=str(item.get("tags") or "").strip(),
            **flags,
        )

    # ----------------------------------------------------------------- reset
    def reset_demo_data(self) -> None:
        self.conn.execute("DELETE FROM utility_bills")
        self.conn.execute("DELETE FROM utility_readings")
        self.conn.execute("DELETE FROM utility_meters")
        self.conn.execute("DELETE FROM transactions")
        self.conn.execute("DELETE FROM scheduled")
        self.conn.execute("DELETE FROM accounts")
        self.conn.execute("DELETE FROM categories")
        self.conn.execute("DELETE FROM sqlite_sequence WHERE name IN "
                          "('transactions','scheduled','accounts','categories')")
        self.conn.commit()
        self.session_modified_ids.clear()
        self.session_go_ids.clear()
        from .seed import seed_if_empty

        seed_if_empty(self.conn, force=True)
        self.conn.commit()

    def summary_line(self) -> str:
        accounts = len(self.accounts())
        tx = self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        return f"{accounts} accounts · {tx} transactions"

