"""HomeBank-style account ledger window."""

from __future__ import annotations

import calendar
import json
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPen,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QTableView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..activity import transaction_detail
from ..csv_io import normalize
from ..config import ledger_status_choice
from ..dates import format_date
from ..db import DataStore
from ..models import Account, Balance, SplitDraft, TransactionDraft, TransactionRow
from ..money import money
from ..portal import choose_file, save_file
from ..search_text import fold_search
from ..statement_match import (
    ONE_TO_ONE_MATCH_FIELDS,
    ONE_TO_ONE_WINDOW_DAYS,
    OneToOneOptions,
    exact_amount_ids,
    one_to_one_match_ids,
)
from ..theme import C, font, terminal_theme
from .dialogs import BulkEditDialog, DateRangeDialog, TransactionDialog
from .icons import (
    IconButton,
    draw_bell,
    draw_check_circle,
    draw_flag,
    draw_reconciled,
    draw_void,
)
from .import_dialog import CsvImportDialog
from .rules import TemplateFromTransactionDialog, TemplatesDialog
from .statement_match import (
    MATCH_SOURCES,
    StatementMatchDialog,
    load_statement_document,
)
from .toast import Toast

ROWS = 11
(
    DATE,
    PAYEE,
    CATEGORY,
    TAGS,
    SOURCE,
    NUMBER,
    STATUS,
    EXPENSE,
    INCOME,
    BALANCE,
    MEMO,
) = range(ROWS)
HEADERS = (
    "Date",
    "Payee",
    "Category",
    "Tags",
    "Source",
    "Number",
    "Status",
    "Expense",
    "Income",
    "Balance",
    "Memo",
)
COLUMN_KEYS = (
    "date",
    "payee",
    "category",
    "tags",
    "source",
    "number",
    "status",
    "expense",
    "income",
    "balance",
    "memo",
)
COLUMNS_SETTING = "ledger_columns"
COLUMN_ORDER_SETTING = "ledger_column_order"
COLUMN_TOGGLE_KEYS = (
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
    "9",
    "0",
    "-",
)
COLUMN_TOGGLE_KEY_CODES = {
    Qt.Key.Key_1: DATE,
    Qt.Key.Key_2: PAYEE,
    Qt.Key.Key_3: CATEGORY,
    Qt.Key.Key_4: TAGS,
    Qt.Key.Key_5: SOURCE,
    Qt.Key.Key_6: NUMBER,
    Qt.Key.Key_7: STATUS,
    Qt.Key.Key_8: EXPENSE,
    Qt.Key.Key_9: INCOME,
    Qt.Key.Key_0: BALANCE,
    Qt.Key.Key_Minus: MEMO,
}
SOURCE_COLUMN_INTRO = "ledger_source_column_intro"
MATCH_MODE_SETTING = "ledger_match_mode"
MATCH_OPTIONS_SETTING = "ledger_match_options"
COMBINED_SETTING = "ledger_combined_amount"
FILTER_DAY = 24
CUSTOM_RANGE = "Custom range…"
UNDO_LIMIT = 50
DUPLICATE_WINDOW_DAYS = 7
DUPLICATE_MIN_PREFIX_TOKENS = 3
DUPLICATE_MIN_PREFIX_CHARS = 12
ACTION_HISTORY_LIMIT = 100
DAY_DIVIDER_COLOR = "#4BCCD8"
_COPIED_TRANSACTIONS: list[TransactionDraft] = []


@dataclass(slots=True)
class _UndoEntry:
    label: str
    before: list[dict]
    remove_ids: list[int]
    splits_before: list[dict]


def ledger_date(iso: str) -> str:
    return format_date(iso)


MISSING_PAYEE_TEXT = "(no payee)"
UNTAGGED_TEXT = "Untagged"


def display_tags(row: TransactionRow) -> str:
    """Stored tags plus a derived ``source->target`` label for transfers."""
    tags = row.tags.strip()
    if not row.transfer_label:
        return tags
    kept = [
        part
        for part in tags.split()
        if part.strip(",;").casefold() != "transfer"
    ]
    kept.append(row.transfer_label)
    return " ".join(kept)


def display_payee(row: TransactionRow) -> str:
    """Show a visible marker when a transaction has no payee."""
    return row.payee if row.payee.strip() else MISSING_PAYEE_TEXT


def display_tags_label(row: TransactionRow) -> str:
    """Show a visible marker when a transaction has no tags."""
    tags = display_tags(row)
    return tags if tags.strip() else UNTAGGED_TEXT


def _missing_field_color(selected: bool) -> QColor:
    color = QColor(C.RED_BAR)
    return color.lighter(135) if selected else color


def category_text_color(
    row: TransactionRow, text_color: QColor, selected: bool
) -> QColor:
    """Paint uncategorized transactions red so they are easy to spot."""
    if row.voided or (row.transfer_id and row.category_id is None):
        color = QColor(C.MUTED)
        return color.lighter(135) if selected else color
    if row.category_id is not None:
        return text_color
    return _missing_field_color(selected)


def payee_text_color(
    row: TransactionRow, text_color: QColor, selected: bool
) -> QColor:
    """Paint missing-payee transactions red like uncategorized rows."""
    if row.voided or row.payee.strip():
        return text_color
    return _missing_field_color(selected)


def tags_text_color(
    row: TransactionRow, text_color: QColor, selected: bool
) -> QColor:
    """Paint untagged transactions red like uncategorized rows."""
    if row.voided or display_tags(row).strip():
        return text_color
    return _missing_field_color(selected)


@dataclass(slots=True)
class _AmountFilter:
    op: str
    value: float
    upper: float | None = None

    def matches(self, amount: float) -> bool:
        if self.op == "=":
            return abs(amount - self.value) < 0.005
        if self.op == ">":
            return amount > self.value + 1e-9
        if self.op == ">=":
            return amount >= self.value - 1e-9
        if self.op == "<":
            return amount < self.value - 1e-9
        if self.op == "<=":
            return amount <= self.value + 1e-9
        if self.op == "..":
            upper = self.value if self.upper is None else self.upper
            return (
                self.value - 1e-9
                <= amount
                <= upper + 1e-9
            )
        return False


def _amount_number(text: str) -> float | None:
    cleaned = text.strip().replace(",", "")
    if cleaned.startswith("$"):
        cleaned = cleaned[1:]
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _amount_filter(expression: str) -> _AmountFilter | None:
    expression = expression.strip()
    if not expression:
        return None
    for prefix, op in (
        (">=", ">="),
        ("<=", "<="),
        (">", ">"),
        ("<", "<"),
        ("=", "="),
    ):
        if expression.startswith(prefix):
            value = _amount_number(expression[len(prefix) :])
            return _AmountFilter(op, value) if value is not None else None
    if ".." in expression:
        low_text, high_text = expression.split("..", 1)
        low = _amount_number(low_text)
        high = _amount_number(high_text)
        if low is None or high is None:
            return None
        low, high = sorted((low, high))
        return _AmountFilter("..", low, high)
    value = _amount_number(expression)
    return _AmountFilter("=", value) if value is not None else None


def _numeric_query(text: str) -> str | None:
    """Return the unsigned number in a bare query, ignoring sign/cents."""
    cleaned = text.strip().replace(",", "")
    if cleaned.startswith("$"):
        cleaned = cleaned[1:]
    if cleaned.startswith(("+", "-")):
        cleaned = cleaned[1:]
    if not cleaned or cleaned.count(".") > 1:
        return None
    if not cleaned.replace(".", "").isdigit():
        return None
    return cleaned


def _amount_matches_number(amount: float, number: str) -> bool:
    """Match the absolute amount as a live prefix, ignoring sign."""
    return f"{abs(amount):.2f}".startswith(number)


def _numeric_text_match(text: str, number: str) -> bool:
    normalized = (
        text.replace(",", "").replace("$", "").replace(" ", "")
    )
    return number in normalized


def parse_ledger_search(
    text: str,
) -> tuple[str, list[_AmountFilter] | None, str | None]:
    """Split a ledger query into free text, amount filters and a bare number.

    ``None`` amount filters mean an ``amount:`` expression was invalid, so
    nothing should match. ``number`` is set for a single bare numeric query;
    it matches either the absolute amount or the same digits in the text.
    """
    text_words: list[str] = []
    filters: list[_AmountFilter] = []
    invalid = False
    for word in text.split():
        if word.casefold().startswith("amount:"):
            parsed = _amount_filter(word[len("amount:") :])
            if parsed is None:
                invalid = True
            else:
                filters.append(parsed)
        else:
            text_words.append(word)
    text_search = fold_search(" ".join(text_words))
    number = (
        _numeric_query(text_words[0])
        if len(text_words) == 1
        else None
    )
    return text_search, None if invalid else filters, number


def _memo_token(token: str) -> str:
    """Normalize all-digit references so leading zeros do not hide a match."""
    return token.lstrip("0") or "0" if token.isdigit() else token


def memo_probably_matches(first: str, second: str) -> bool:
    """Whether one memo is a specific prefix of the other.

    Numeric-only tokens are compared with leading zeros removed, so
    ``AUT 0034798`` matches ``AUT 34798``. Different authorization numbers do
    not match merely because the words before them are the same.
    """
    left = [_memo_token(part) for part in normalize(first).split()]
    right = [_memo_token(part) for part in normalize(second).split()]
    if not left or not right:
        return False
    if left == right:
        return True
    short, longer = (left, right) if len(left) <= len(right) else (right, left)
    if len(short) < DUPLICATE_MIN_PREFIX_TOKENS:
        return False
    if len(" ".join(short)) < DUPLICATE_MIN_PREFIX_CHARS:
        return False
    return longer[: len(short)] == short


def probable_duplicate_groups(
    rows: list[TransactionRow],
    window_days: int = DUPLICATE_WINDOW_DAYS,
    tolerance: float = 0.005,
) -> list[list[TransactionRow]]:
    """Group rows that look like the same transaction recorded twice.

    Rows must share the same absolute amount, be within ``window_days`` of each
    other, and have a specific memo prefix. The sign is ignored because bank
    statements sometimes reverse the sign of the same charge. Split children,
    transfer legs and zero amounts are skipped.
    """
    candidates: list[tuple[TransactionRow, date]] = []
    for row in rows:
        if row.is_split_child or row.transfer_id or abs(row.amount) <= tolerance:
            continue
        try:
            row_day = date.fromisoformat(row.date)
        except (TypeError, ValueError):
            continue
        candidates.append((row, row_day))

    buckets: dict[int, list[tuple[TransactionRow, date]]] = {}
    for row, row_day in candidates:
        cents = int(round(abs(row.amount) * 100))
        buckets.setdefault(cents, []).append((row, row_day))

    groups: list[list[TransactionRow]] = []
    for bucket in buckets.values():
        if len(bucket) < 2:
            continue
        parent = list(range(len(bucket)))

        def find(index: int) -> int:
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = parent[index]
            return index

        def union(first: int, second: int) -> None:
            first_root, second_root = find(first), find(second)
            if first_root != second_root:
                parent[second_root] = first_root

        for first in range(len(bucket)):
            first_row, first_day = bucket[first]
            for second in range(first + 1, len(bucket)):
                second_row, second_day = bucket[second]
                if abs((first_day - second_day).days) > window_days:
                    continue
                if memo_probably_matches(first_row.memo, second_row.memo):
                    union(first, second)

        components: dict[int, list[int]] = {}
        for index in range(len(bucket)):
            components.setdefault(find(index), []).append(index)
        for indexes in components.values():
            if len(indexes) < 2:
                continue
            group = [bucket[index][0] for index in indexes]
            group.sort(key=lambda row: (row.date, row.id))
            groups.append(group)

    groups.sort(
        key=lambda group: (
            max(row.date for row in group),
            abs(group[0].amount),
        ),
        reverse=True,
    )
    return groups


@dataclass(frozen=True)
class MatchingSubsets:
    """Transactions that participate in a subset matching a target amount."""

    ids: frozenset[int]
    subset_count: int
    truncated: bool = False


def matching_subset_ids(
    rows: list[TransactionRow],
    target_id: int,
    window_days: int = 7,
    *,
    max_subsets: int = 50,
    max_nodes: int = 200_000,
) -> MatchingSubsets:
    """Find subsets of transactions whose amounts sum to the target amount.

    Candidates must be on or before the target date and no more than
    ``window_days`` earlier, inclusive. The search is read-only and returns
    the union of every matching subset.
    """
    target = next((row for row in rows if row.id == target_id), None)
    if target is None:
        return MatchingSubsets(frozenset(), 0)
    try:
        target_day = date.fromisoformat(target.date)
    except (TypeError, ValueError):
        return MatchingSubsets(frozenset(), 0)
    target_cents = int(round(target.amount * 100))
    candidates: list[tuple[int, int, int]] = []
    for row in rows:
        if row.id == target_id or row.is_split_child:
            continue
        try:
            row_day = date.fromisoformat(row.date)
        except (TypeError, ValueError):
            continue
        days_before = (target_day - row_day).days
        if days_before < 0 or days_before > window_days:
            continue
        amount = int(round(row.amount * 100))
        if amount == 0:
            continue
        candidates.append((amount, row.id, days_before))
    candidates.sort(key=lambda item: (-abs(item[0]), item[2], item[1]))
    amounts = [item[0] for item in candidates]
    ids = [item[1] for item in candidates]
    count = len(amounts)
    suffix_max = [0] * (count + 1)
    suffix_min = [0] * (count + 1)
    for index in range(count - 1, -1, -1):
        amount = amounts[index]
        suffix_max[index] = suffix_max[index + 1] + max(amount, 0)
        suffix_min[index] = suffix_min[index + 1] + min(amount, 0)

    matched: set[int] = set()
    chosen: list[int] = []
    subsets = 0
    nodes = 0
    stopped = False

    def search(index: int, remaining: int) -> None:
        nonlocal subsets, nodes, stopped
        if stopped:
            return
        if remaining == 0 and chosen:
            matched.update(chosen)
            subsets += 1
            if subsets >= max_subsets:
                stopped = True
            return
        if index >= count:
            return
        nodes += 1
        if nodes > max_nodes:
            stopped = True
            return
        if remaining > suffix_max[index] or remaining < suffix_min[index]:
            return
        amount = amounts[index]
        chosen.append(ids[index])
        search(index + 1, remaining - amount)
        chosen.pop()
        if stopped:
            return
        search(index + 1, remaining)

    search(0, target_cents)
    return MatchingSubsets(frozenset(matched), subsets, stopped)


def date_bounds(
    period: str, custom: tuple[date, date] | None = None
) -> tuple[date | None, date | None]:
    if period == CUSTOM_RANGE:
        return custom if custom else (None, None)
    today = date.today()
    if period == "This month":
        start = today.replace(day=1)
        last_day = calendar.monthrange(today.year, today.month)[1]
        return start, today.replace(day=last_day)
    if period == "Last month":
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last
    if period == "This year":
        return date(today.year, 1, 1), date(today.year, 12, 31)
    if period == "Last year":
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    return None, None


class LedgerModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[TransactionRow] = []
        self.combined_amount = False
        self.credit_card = False

    def _display_amount(self, amount: float) -> float:
        return -amount if self.credit_card else amount

    def _display_balance(self, balance: float) -> float:
        return -balance if self.credit_card else balance

    def set_rows(self, rows: list[TransactionRow]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def row_at(self, row: int) -> TransactionRow:
        return self.rows[row]

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else ROWS

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        row = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if row.is_split_child:
                if col == CATEGORY:
                    return row.category_name
                if col == TAGS:
                    return display_tags_label(row)
                if col == SOURCE:
                    return row.source
                if col == NUMBER:
                    return row.number
                if col == EXPENSE:
                    if self.combined_amount:
                        return (
                            money(self._display_amount(row.amount))
                            if row.amount
                            else ""
                        )
                    return (
                        money(self._display_amount(row.amount))
                        if row.amount < 0
                        else ""
                    )
                if col == INCOME:
                    return (
                        money(self._display_amount(row.amount))
                        if row.amount > 0
                        else ""
                    )
                if col == MEMO:
                    return row.memo
                return ""
            if col == DATE:
                return ledger_date(row.date)
            if col == PAYEE:
                return display_payee(row)
            if col == CATEGORY:
                return row.category_name
            if col == TAGS:
                return display_tags_label(row)
            if col == SOURCE:
                return row.source
            if col == NUMBER:
                return row.number
            if col == EXPENSE:
                if self.combined_amount:
                    return (
                        money(self._display_amount(row.amount))
                        if row.amount
                        else ""
                    )
                return (
                    money(self._display_amount(row.amount))
                    if row.amount < 0
                    else ""
                )
            if col == INCOME:
                return (
                    money(self._display_amount(row.amount))
                    if row.amount > 0
                    else ""
                )
            if col == BALANCE:
                return money(self._display_balance(row.balance))
            if col == MEMO:
                return row.memo
            return ""
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col in (EXPENSE, INCOME, BALANCE):
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        return None

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            if section == EXPENSE and self.combined_amount:
                label = "Amount"
            elif self.credit_card and section == EXPENSE:
                label = "Charge"
            elif self.credit_card and section == INCOME:
                label = "Payment"
            else:
                label = HEADERS[section]
            return f"{label}[{section + 1}]"
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if section in (EXPENSE, INCOME, BALANCE):
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        return None


class LedgerDelegate(QStyledItemDelegate):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._value_font = font(13, 400)
        self._payee_font = font(14, 400)
        self._small_font = font(12, 400)
        self._badge_font = font(10, 600)
        self.highlight_ids: set[int] = set()
        self.matching_ids: set[int] = set()
        self.recent_ids: set[int] = set()
        self.modified_ids: set[int] = set()
        self.go_ids: set[int] = set()

    def sizeHint(self, option, index):  # noqa: N802
        return QSize(option.rect.width(), 27)

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        if not index.isValid():
            return
        model = index.model()
        row: TransactionRow = model.row_at(index.row())
        col = index.column()
        credit_card = bool(getattr(model, "credit_card", False))
        display_amount = -row.amount if credit_card else row.amount
        display_balance = -row.balance if credit_card else row.balance
        rect = option.rect
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        highlighted = (
            not selected
            and not row.is_split_child
            and row.id in self.highlight_ids
        )
        matching = (
            not selected
            and not row.is_split_child
            and row.id in self.matching_ids
        )
        recent = not row.is_split_child and row.id in self.recent_ids
        modified = not row.is_split_child and row.id in self.modified_ids
        go_import = not row.is_split_child and row.id in self.go_ids
        combined = bool(getattr(model, "combined_amount", False))

        bg = QColor(C.ROW_SELECTED) if selected else QColor(
            C.PANEL if index.row() % 2 == 0 else C.ALT_ROW
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(rect, bg)
        if matching:
            tint = QColor(C.INFO)
            tint.setAlpha(42)
            painter.fillRect(rect, tint)
            painter.fillRect(
                QRectF(rect.left(), rect.top(), 3, rect.height()),
                QColor(C.INFO),
            )
        if highlighted:
            tint = QColor(C.ACCENT)
            tint.setAlpha(52)
            painter.fillRect(rect, tint)
            painter.fillRect(
                QRectF(rect.left(), rect.top(), 3, rect.height()),
                QColor(C.ACCENT),
            )
        painter.setClipRect(rect)

        pad = 8
        text_color = QColor(C.ROW_SELECTED_TEXT) if selected else QColor("#ffffff")
        muted = QColor(C.ROW_SELECTED_TEXT) if selected else QColor("#ffffff")
        if row.voided and not selected:
            text_color = QColor(C.MUTED_DARK)
            muted = QColor(C.MUTED_DARK)
        category_color = category_text_color(row, text_color, selected)
        payee_color = payee_text_color(row, text_color, selected)
        tags_color = tags_text_color(row, muted, selected)

        if row.is_split_child:
            child_text = (
                QColor(C.ROW_SELECTED_TEXT) if selected else QColor(C.TEXT_SOFT)
            )
            child_muted = QColor(C.ROW_SELECTED_TEXT) if selected else QColor(C.MUTED)
            if row.voided and not selected:
                child_text = QColor(C.MUTED_DARK)
                child_muted = QColor(C.MUTED_DARK)
            if col == CATEGORY:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(row.category_color or C.MUTED))
                painter.drawEllipse(
                    QRectF(rect.left() + pad + 4, rect.top() + 10, 7, 7)
                )
                self._text(
                    painter,
                    rect,
                    pad + 18,
                    row.category_name,
                    self._value_font,
                    child_text,
                )
            elif col == TAGS:
                self._text(
                    painter,
                    rect,
                    pad,
                    display_tags(row),
                    self._small_font,
                    child_muted,
                )
            elif col == SOURCE:
                self._text(
                    painter,
                    rect,
                    pad,
                    row.source,
                    self._small_font,
                    child_muted,
                )
            elif col == EXPENSE and (
                row.amount < 0 or (combined and row.amount > 0)
            ):
                if row.voided and not selected:
                    color = QColor(C.MUTED_DARK)
                elif selected:
                    color = QColor(C.ROW_SELECTED_TEXT)
                else:
                    color = QColor(C.RED_BAR if row.amount < 0 else C.GREEN)
                self._text(
                    painter,
                    rect,
                    pad,
                    money(display_amount),
                    self._value_font,
                    color,
                    Qt.AlignmentFlag.AlignRight,
                )
            elif col == INCOME and row.amount > 0:
                color = (
                    QColor(C.ROW_SELECTED_TEXT)
                    if selected
                    else QColor(C.MUTED_DARK if row.voided else C.GREEN)
                )
                self._text(
                    painter,
                    rect,
                    pad,
                    money(display_amount),
                    self._value_font,
                    color,
                    Qt.AlignmentFlag.AlignRight,
                )
            elif col == MEMO:
                self._text(
                    painter, rect, pad, row.memo, self._small_font, child_muted
                )
            painter.restore()
            return

        if col == DATE:
            self._text(painter, rect, pad, ledger_date(row.date), self._small_font, muted)
        elif col == PAYEE:
            text_pad = pad
            badges: list[tuple[str, str]] = []
            if recent:
                badges.append(("NEW", C.GREEN))
            if go_import:
                badges.append(("GO", C.ACCENT))
            if modified:
                badges.append(("EDIT", C.ORANGE))
            if row.refund_of_id is not None:
                badges.append(("REFUND", C.INFO))
            elif row.refund_count:
                badges.append(("REFUNDED", C.GREEN))
            if badges and rect.width() > 90:
                metrics = QFontMetrics(self._badge_font)
                for label, color in badges:
                    chip_width = metrics.horizontalAdvance(label) + 12
                    chip = QRectF(
                        rect.left() + text_pad,
                        rect.top() + 6,
                        chip_width,
                        15,
                    )
                    fill = QColor(color)
                    fill.setAlpha(40)
                    painter.setBrush(fill)
                    painter.setPen(QPen(QColor(color), 1))
                    painter.drawRoundedRect(chip, 7, 7)
                    painter.setFont(self._badge_font)
                    painter.setPen(QColor(color))
                    painter.drawText(
                        chip, Qt.AlignmentFlag.AlignCenter, label
                    )
                    text_pad += int(chip_width) + 4
                text_pad += 2
            self._text(
                painter,
                rect,
                text_pad,
                display_payee(row),
                self._payee_font,
                payee_color,
                right_pad=pad,
            )
        elif col == CATEGORY:
            if row.split_count:
                self._draw_split_chip(painter, rect, row, selected)
            else:
                self._text(
                    painter,
                    rect,
                    pad,
                    row.category_name,
                    self._value_font,
                    category_color,
                )
        elif col == TAGS:
            self._text(
                painter,
                rect,
                pad,
                display_tags_label(row),
                self._small_font,
                tags_color,
            )
        elif col == SOURCE:
            self._text(painter, rect, pad, row.source, self._small_font, muted)
        elif col == NUMBER:
            self._text(painter, rect, pad, row.number, self._small_font, muted)
        elif col == STATUS:
            x = rect.left() + 7
            if row.voided:
                draw_void(
                    painter,
                    QRectF(x, rect.top() + 7, 14, 14),
                    QColor(C.MUTED_DARK),
                )
                x += 18
            elif row.reconciled:
                draw_reconciled(painter, QRectF(x, rect.top() + 7, 14, 14), QColor(C.RECONCILED))
                x += 18
            elif row.cleared:
                draw_check_circle(painter, QRectF(x, rect.top() + 7, 14, 14), QColor(C.CLEARED))
                x += 18
            if row.remind and not row.voided:
                draw_bell(painter, QRectF(x, rect.top() + 7, 14, 14), QColor(C.WARNING))
                x += 18
            if row.flagged:
                draw_flag(
                    painter,
                    QRectF(x, rect.top() + 7, 14, 13),
                    QColor(C.WARNING),
                    1.4,
                )
        elif col == EXPENSE:
            if row.amount < 0 or (combined and row.amount > 0):
                if row.voided and not selected:
                    color = QColor(C.MUTED_DARK)
                elif selected:
                    color = QColor(C.ROW_SELECTED_TEXT)
                else:
                    color = QColor(C.RED_BAR if row.amount < 0 else C.GREEN)
                self._text(
                    painter,
                    rect,
                    pad,
                    money(display_amount),
                    self._value_font,
                    color,
                    Qt.AlignmentFlag.AlignRight,
                )
        elif col == INCOME:
            if row.amount > 0:
                if row.voided and not selected:
                    color = QColor(C.MUTED_DARK)
                else:
                    color = QColor(C.ROW_SELECTED_TEXT) if selected else QColor(C.GREEN)
                self._text(
                    painter,
                    rect,
                    pad,
                    money(display_amount),
                    self._value_font,
                    color,
                    Qt.AlignmentFlag.AlignRight,
                )
        elif col == BALANCE:
            if row.voided and not selected:
                color = QColor(C.MUTED_DARK)
            elif selected:
                color = QColor(C.ROW_SELECTED_TEXT)
            else:
                color = QColor(C.GREEN) if row.balance > 0 else QColor(C.RED_BAR)
            self._text(
                painter,
                rect,
                pad,
                money(display_balance),
                self._value_font,
                color,
                Qt.AlignmentFlag.AlignRight,
            )
        elif col == MEMO:
            self._text(painter, rect, pad, row.memo, self._small_font, muted)

        painter.restore()

    def _draw_split_chip(
        self,
        painter: QPainter,
        rect,
        row: TransactionRow,
        selected: bool,
    ) -> None:
        text = f"Split · {row.split_count} parts"
        metrics = QFontMetrics(self._small_font)
        width = min(
            metrics.horizontalAdvance(text) + 18,
            max(40, rect.width() - 16),
        )
        chip = QRectF(rect.left() + 8, rect.top() + 5, width, rect.height() - 10)
        fill = QColor(C.INFO)
        fill.setAlpha(28 if not selected else 52)
        painter.setBrush(fill)
        painter.setPen(QPen(QColor(C.INFO), 1))
        painter.drawRoundedRect(chip, 8, 8)
        painter.setFont(self._small_font)
        painter.setPen(
            QColor(C.ROW_SELECTED_TEXT) if selected else QColor(C.INFO)
        )
        label = metrics.elidedText(
            text, Qt.TextElideMode.ElideRight, int(chip.width() - 12)
        )
        painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, label)

    @staticmethod
    def _text(
        painter: QPainter,
        rect,
        pad: int,
        text: str,
        text_font,
        color: QColor,
        align=Qt.AlignmentFlag.AlignLeft,
        right_pad: int | None = None,
    ) -> None:
        if not text:
            return
        right = pad if right_pad is None else right_pad
        inner = QRectF(
            rect.left() + pad,
            rect.top(),
            rect.width() - pad - right,
            rect.height(),
        )
        metrics = QFontMetrics(text_font)
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(inner.width()))
        painter.setFont(text_font)
        painter.setPen(color)
        painter.drawText(
            inner,
            align | Qt.AlignmentFlag.AlignVCenter,
            text,
        )


class LedgerTable(QTableView):
    emptyMessage = "No transactions match these filters"
    editRequested = Signal()
    deleteRequested = Signal()

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.editRequested.emit()
            return
        if event.key() == Qt.Key.Key_Delete:
            self.deleteRequested.emit()
            return
        if event.key() in (Qt.Key.Key_Home, Qt.Key.Key_End) and self.model().rowCount():
            row = 0 if event.key() == Qt.Key.Key_Home else self.model().rowCount() - 1
            self.selectRow(row)
            self.setCurrentIndex(self.model().index(row, 0))
            return
        super().keyPressEvent(event)

    @staticmethod
    def day_boundary_rows(model) -> list[int]:
        """Row indexes whose date differs from the row directly above them."""
        if model is None:
            return []
        count = model.rowCount()
        if count <= 1:
            return []
        boundaries: list[int] = []
        previous_date = model.row_at(0).date
        for row in range(1, count):
            current_date = model.row_at(row).date
            if current_date != previous_date:
                boundaries.append(row)
            previous_date = current_date
        return boundaries

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        model = self.model()
        if model is not None and model.rowCount() == 0:
            p = QPainter(self.viewport())
            p.setPen(QColor(C.MUTED))
            p.setFont(font(14, 400))
            p.drawText(
                self.viewport().rect(),
                Qt.AlignmentFlag.AlignCenter,
                self.emptyMessage,
            )
            p.end()
            return
        if model is None:
            return
        boundaries = self.day_boundary_rows(model)
        if not boundaries:
            return
        painter = QPainter(self.viewport())
        painter.setClipRect(event.rect())
        painter.setPen(QPen(QColor(DAY_DIVIDER_COLOR), 1))
        width = self.viewport().width()
        for row in boundaries:
            top = self.rowViewportPosition(row)
            if top < 0 or top > self.viewport().height():
                continue
            painter.drawLine(0, top - 1, width - 1, top - 1)
        painter.end()


class LedgerSummary(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedHeight(32)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 3, 12, 3)
        layout.setSpacing(6)

        self.left = QLabel("")
        self.left.setTextFormat(Qt.TextFormat.RichText)
        self.left.setFont(font(12, 400))
        layout.addWidget(self.left)
        layout.addStretch(1)

        self.balance_labels: dict[str, QLabel] = {}
        for key, text in (
            ("reconciled", "Reconciled"),
            ("cleared", "Cleared"),
            ("today", "Today"),
            ("future", "Future"),
        ):
            label = QLabel(text)
            label.setFont(font(11, 400))
            label.setStyleSheet(f"color:{C.MUTED};")
            self.balance_labels[key + "_label"] = label
            layout.addWidget(label)
            value = QLabel("")
            value.setFont(font(12, 400))
            self.balance_labels[key] = value
            layout.addWidget(value)
            if key != "future":
                layout.addSpacing(12)

    def set_data(
        self,
        count: int,
        selected_count: int,
        selected_sum: float,
        balances: Balance | None,
        total_sum: float,
        credit_card: bool = False,
    ) -> None:
        parts = [f"<span style='color:{C.MUTED}'>{count} transactions</span>"]
        if selected_count:
            parts.append(f"<span style='color:{C.MUTED}'>{selected_count} selected</span>")
        amount = selected_sum if selected_count else total_sum
        if credit_card:
            amount = -amount
        color = C.GREEN if amount > 0 else (C.RED_BAR if amount < 0 else C.TEXT_SOFT)
        parts.append(f"<span style='color:{C.MUTED}'>sum:</span> <span style='color:{color}'>{money(amount)}</span>")
        self.left.setText(" &nbsp;·&nbsp; ".join(parts))

        values = {
            "reconciled": balances.reconciled if balances else 0.0,
            "cleared": balances.cleared if balances else 0.0,
            "today": balances.today if balances else 0.0,
            "future": balances.future if balances else 0.0,
        }
        for key, value in values.items():
            if credit_card:
                value = -value
            label = self.balance_labels[key]
            color = C.GREEN if value > 0.004 else (C.RED_BAR if value < -0.004 else C.TEXT_SOFT)
            label.setText(money(value))
            label.setStyleSheet(f"color:{color};")

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C.PANEL))
        p.setPen(QPen(QColor(C.BORDER), 1))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        p.end()


class ActionHintLabel(QLabel):
    """The contextual action-bar hint, clickable to show recent actions."""

    clicked = Signal()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class LedgerActionHistoryDialog(QDialog):
    """Read-only list of the recent actions in one ledger window."""

    def __init__(
        self,
        entries: list[tuple[datetime, str]],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Ledger action history")
        self.setModal(True)
        self.setMinimumSize(640, 440)
        self.resize(720, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        heading = QLabel("Recent ledger actions")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        subtitle = QLabel(
            f"Newest first · last {ACTION_HISTORY_LIMIT} actions in this "
            "ledger window. The list is cleared when the window closes."
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        if entries:
            listing = QListWidget()
            listing.setFont(font(12, 400))
            listing.setWordWrap(True)
            listing.setSpacing(2)
            for when, message in reversed(entries):
                listing.addItem(
                    f"{when:%Y-%m-%d %H:%M:%S}  {message}"
                )
            root.addWidget(listing, 1)
        else:
            empty = QLabel("No ledger actions yet in this window.")
            empty.setFont(font(13, 400))
            empty.setStyleSheet(f"color:{C.MUTED};")
            root.addWidget(empty)
            root.addStretch(1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)


class ProbableDuplicatesDialog(QDialog):
    """Review duplicate groups and act on their transactions."""

    def __init__(
        self,
        groups: list[list[TransactionRow]],
        parent: QWidget | None = None,
        ledger=None,
    ):
        super().__init__(parent)
        self.ledger = ledger
        self._updating = False
        self.setWindowTitle("Probable duplicates")
        self.setModal(True)
        self.setMinimumSize(900, 500)
        self.resize(1040, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        heading = QLabel("Probable duplicates")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        subtitle = QLabel(
            "Same absolute amount, matching memo prefix, within ±7 days. "
            "Opposite signs are shown too because bank statements sometimes "
            "reverse the same charge. Select a group or individual rows, then "
            "edit, void, clear, reconcile or open them in the ledger."
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        self.listing = QTreeWidget()
        self.listing.setColumnCount(5)
        self.listing.setHeaderLabels(
            ["Date", "Payee", "Memo", "Amount", "Source"]
        )
        self.listing.setRootIsDecorated(True)
        self.listing.setAlternatingRowColors(True)
        self.listing.setUniformRowHeights(True)
        self.listing.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.listing.setFont(font(12, 400))
        header = self.listing.header()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.listing.setColumnWidth(0, 145)
        self.listing.setColumnWidth(1, 190)
        self.listing.setColumnWidth(3, 110)
        self.listing.setColumnWidth(4, 130)
        self.listing.itemSelectionChanged.connect(self._update_actions)
        root.addWidget(self.listing, 1)

        self.empty = QLabel("No probable duplicates found in this account.")
        self.empty.setFont(font(13, 400))
        self.empty.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(self.empty)

        self.count_label = QLabel("")
        self.count_label.setFont(font(11, 400))
        self.count_label.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(self.count_label)

        self.edit_button = QPushButton("Edit")
        self.edit_button.setToolTip("Edit the selected transaction(s)")
        self.void_button = QPushButton("Void / Unvoid")
        self.void_button.setToolTip("Toggle void on the selected transaction(s)")
        self.clear_button = QPushButton("Mark cleared")
        self.clear_button.setToolTip("Mark the selected transaction(s) cleared")
        self.reconcile_button = QPushButton("Mark reconciled")
        self.reconcile_button.setToolTip(
            "Mark the selected transaction(s) reconciled"
        )
        self.select_button = QPushButton("Select in ledger")
        self.select_button.setToolTip(
            "Close this list and select the transactions in the ledger"
        )
        self.refresh_button = QPushButton("Refresh list")
        self.refresh_button.setToolTip("Recalculate probable duplicate groups")
        for button in (
            self.edit_button,
            self.void_button,
            self.clear_button,
            self.reconcile_button,
            self.select_button,
            self.refresh_button,
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAutoDefault(False)
        self.edit_button.clicked.connect(self._edit_selected)
        self.void_button.clicked.connect(self._void_selected)
        self.clear_button.clicked.connect(self._clear_selected)
        self.reconcile_button.clicked.connect(self._reconcile_selected)
        self.select_button.clicked.connect(self._select_in_ledger)
        self.refresh_button.clicked.connect(self._reload_groups)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        for button in (
            self.edit_button,
            self.void_button,
            self.clear_button,
            self.reconcile_button,
            self.select_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        actions.addWidget(self.refresh_button)
        root.addLayout(actions)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)

        self._set_groups(groups)
        self._update_actions()

    def _set_groups(self, groups: list[list[TransactionRow]]) -> None:
        selected = set(self._selected_transaction_ids())
        self._updating = True
        self.listing.setUpdatesEnabled(False)
        try:
            self.listing.clear()
            self.empty.setVisible(not groups)
            self.listing.setVisible(bool(groups))
            for index, group in enumerate(groups, start=1):
                amount = abs(group[0].amount)
                top = QTreeWidgetItem(
                    [
                        f"Group {index} · {len(group)} transactions · "
                        f"{money(amount)}",
                        "",
                        "",
                        "",
                        "",
                    ]
                )
                top.setFont(0, font(12, 600))
                top.setForeground(0, QColor(C.WARNING))
                for row in group:
                    child = QTreeWidgetItem(
                        [
                            format_date(row.date),
                            row.payee,
                            row.memo,
                            money(row.amount),
                            row.source,
                        ]
                    )
                    child.setData(0, Qt.ItemDataRole.UserRole, row.id)
                    child.setToolTip(2, row.memo)
                    top.addChild(child)
                self.listing.addTopLevelItem(top)
                top.setFirstColumnSpanned(True)
                top.setExpanded(True)
                for child_index in range(top.childCount()):
                    child = top.child(child_index)
                    if child.data(0, Qt.ItemDataRole.UserRole) in selected:
                        child.setSelected(True)
            self.count_label.setText(
                f"{len(groups)} group(s) · "
                f"{sum(len(group) for group in groups)} transaction(s)"
            )
        finally:
            self.listing.setUpdatesEnabled(True)
            self._updating = False
        self._update_actions()

    def _selected_transaction_ids(self) -> list[int]:
        ids: list[int] = []
        seen: set[int] = set()
        for item in self.listing.selectedItems():
            direct = item.data(0, Qt.ItemDataRole.UserRole)
            if direct is not None:
                candidates = [direct]
            else:
                candidates = [
                    item.child(index).data(0, Qt.ItemDataRole.UserRole)
                    for index in range(item.childCount())
                ]
            for raw in candidates:
                if raw is None:
                    continue
                transaction_id = int(raw)
                if transaction_id not in seen:
                    seen.add(transaction_id)
                    ids.append(transaction_id)
        return ids

    def _update_actions(self) -> None:
        if self._updating:
            return
        enabled = bool(self._selected_transaction_ids()) and self.ledger is not None
        for button in (
            self.edit_button,
            self.void_button,
            self.clear_button,
            self.reconcile_button,
            self.select_button,
        ):
            button.setEnabled(enabled)

    def _run_ledger_action(self, action) -> None:
        ids = self._selected_transaction_ids()
        if not ids or self.ledger is None:
            return
        self.ledger._select_ids(ids)
        action()
        self._reload_groups()

    def _edit_selected(self) -> None:
        self._run_ledger_action(self.ledger.edit_transaction)

    def _void_selected(self) -> None:
        self._run_ledger_action(self.ledger._toggle_void)

    def _clear_selected(self) -> None:
        self._run_ledger_action(lambda: self.ledger._set_cleared(True))

    def _reconcile_selected(self) -> None:
        self._run_ledger_action(lambda: self.ledger._set_reconciled(True))

    def _select_in_ledger(self) -> None:
        ids = self._selected_transaction_ids()
        if not ids or self.ledger is None:
            return
        self.ledger._select_ids(ids)
        self.accept()

    def _reload_groups(self) -> None:
        if self.ledger is not None:
            self._set_groups(probable_duplicate_groups(self.ledger.all_rows))
        self._update_actions()


class OneToOneOptionsDialog(QDialog):
    """Edit the one-to-one exact-amount matching criteria."""

    FIELD_LABELS = {
        "memo": "Memo must match",
        "payee": "Payee must match",
        "category": "Category must match",
        "payment": "Payment must match",
        "tags": "Tags must match",
        "number": "Number must match",
    }

    def __init__(
        self, options: OneToOneOptions, parent: QWidget | None = None
    ):
        super().__init__(parent)
        self.setWindowTitle("Exact match options")
        self.setModal(True)
        self.setMinimumWidth(380)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(9)

        heading = QLabel("Exact match options")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        note = QLabel(
            "Applies to the Exact amount (one-to-one) highlight only. "
            "The defaults keep the standard ±35 days, sign-agnostic, "
            "voided-included behaviour."
        )
        note.setWordWrap(True)
        note.setFont(font(11, 400))
        note.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(note)

        self.include_voided_check = QCheckBox(
            "Include voided transactions"
        )
        self.include_voided_check.setChecked(options.include_voided)
        root.addWidget(self.include_voided_check)

        self.same_sign_check = QCheckBox("Sign must match")
        self.same_sign_check.setChecked(options.require_same_sign)
        root.addWidget(self.same_sign_check)

        self.field_checks: dict[str, QCheckBox] = {}
        for field in ONE_TO_ONE_MATCH_FIELDS:
            check = QCheckBox(self.FIELD_LABELS[field])
            check.setChecked(field in options.match_fields)
            self.field_checks[field] = check
            root.addWidget(check)

        days_row = QHBoxLayout()
        days_row.setSpacing(8)
        days_label = QLabel("Date window")
        days_label.setFont(font(12, 400))
        days_row.addWidget(days_label)
        self.days_spin = QSpinBox()
        self.days_spin.setRange(1, 365)
        self.days_spin.setSuffix(" days")
        self.days_spin.setPrefix("± ")
        self.days_spin.setValue(
            max(1, min(365, int(options.window_days)))
        )
        days_row.addWidget(self.days_spin)
        days_row.addStretch(1)
        root.addLayout(days_row)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        ok = buttons.addButton(
            "OK", QDialogButtonBox.ButtonRole.AcceptRole
        )
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

    def options(self) -> OneToOneOptions:
        return OneToOneOptions(
            window_days=self.days_spin.value(),
            include_voided=self.include_voided_check.isChecked(),
            require_same_sign=self.same_sign_check.isChecked(),
            match_fields=tuple(
                field
                for field, check in self.field_checks.items()
                if check.isChecked()
            ),
        )


class LedgerWindow(QMainWindow):
    changed = Signal()
    activity = Signal(str)
    revealRequested = Signal(int, int)
    recentImport = Signal(list)

    def __init__(
        self,
        store: DataStore,
        account_id: int,
        parent: QWidget | None = None,
    ):
        super().__init__(parent, Qt.WindowType.Window)
        self.store = store
        self.account_id = account_id
        self.account: Account | None = store.account(account_id)
        self.credit_card = (
            self.account is not None and self.account.kind == "Credit card"
        )
        self.all_rows: list[TransactionRow] = []
        self.balance_snapshot: Balance | None = None
        self._custom_range: tuple[date, date] | None = None
        self._previous_period = "All date"
        self._recent_import_ids: set[int] = set()
        self._highlight_ids: set[int] = set()
        self._highlight_live_ids: set[int] = set()
        self._highlight_voided_ids: set[int] = set()
        self._matching_ids: set[int] = set()
        self._match_filter_active = False
        self._match_filter_ids: set[int] = set()
        self._match_filter_source_id: int | None = None
        self._one_to_one_options = self._load_one_to_one_options()
        self._match_mode = self.store.get_setting(
            MATCH_MODE_SETTING, "one_to_one"
        )
        if self._match_mode not in ("one_to_one", "subset"):
            self._match_mode = "one_to_one"
        self._suspend_highlight = False
        self._match_timer = QTimer(self)
        self._match_timer.setSingleShot(True)
        self._match_timer.setInterval(120)
        self._match_timer.timeout.connect(self._refresh_matching_highlight)
        self._closing = False
        self._undo_stack: list[_UndoEntry] = []
        self._action_history: deque[tuple[datetime, str]] = deque(
            maxlen=ACTION_HISTORY_LIMIT
        )
        self._sort_column = DATE
        self._sort_order = Qt.SortOrder.DescendingOrder
        self._sort_selection_ids: list[int] | None = None
        self._visible_columns = self._load_visible_columns()
        self._column_order = self._load_column_order()
        self._applying_column_order = False
        self._combined_amount = (
            self.store.get_setting(COMBINED_SETTING, "0") == "1"
        )
        self._column_actions: dict[int, QAction] = {}
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMinimumSize(1180, 540)
        self.resize(1260, 680)
        self.setWindowTitle(
            f"{self.account.name} — Account" if self.account else "Account"
        )
        self.setStyleSheet(f"QMainWindow {{ background: {C.BG}; }}")

        self.toast = Toast(self)
        self._build_menus()
        self._build_ui()
        self.model.combined_amount = self._combined_amount
        self._apply_column_visibility()
        self.reload()
        self._restore_last_transaction()

    # ------------------------------------------------------------------ menus
    def _column_label(self, column: int) -> str:
        if self.credit_card:
            if column == EXPENSE:
                return "Charge"
            if column == INCOME:
                return "Payment"
        return HEADERS[column]

    def _toast_action(self, action: QAction) -> None:
        action.triggered.connect(
            lambda _checked=False, target=action: self.show_toast(
                target.text()
            )
        )

    def _action(self, text: str, slot, shortcut: str | None = None) -> QAction:
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        self._toast_action(action)
        action.triggered.connect(lambda _checked=False: slot())
        self.addAction(action)
        return action

    def show_toast(self, text: str) -> None:
        self.toast.show_message(text)

    def _build_menus(self) -> None:
        bar = self.menuBar()
        bar.setNativeMenuBar(False)
        bar.setFont(font(14, 400))

        self.act_new = self._action("New Transaction…", self.add_transaction, "Ctrl+N")
        self.act_edit = self._action("Edit Transaction…", self.edit_transaction)
        self.act_apply_template = self._action(
            "Apply Template…", self.apply_template_to_selected, "Ctrl+T"
        )
        self.act_create_template = self._action(
            "Create Template from Transaction…",
            self.create_template_from_transaction,
        )
        self.act_inherit = self._action("Inherit Transaction…", self.inherit_transaction, "Ctrl+D")
        self.act_delete = self._action("Delete Transaction", self.delete_transaction)
        self.act_select_all = self._action("Select All", self._select_all)
        self.act_undo = self._action("Undo", self.undo, "Ctrl+Z")
        self.act_undo.setEnabled(False)
        self.act_import = self._action("Import CSV…", self.import_csv)
        self.act_export = self._action("Export CSV…", self.export_csv)
        self.act_close = self._action("Close", self.close)
        self.act_close.setShortcuts([QKeySequence("Ctrl+W"), QKeySequence("Escape")])

        account_menu = bar.addMenu("Account")
        account_menu.addAction(self.act_new)
        account_menu.addSeparator()
        account_menu.addAction(self.act_import)
        match_menu = account_menu.addMenu("Match Document")
        for source_key, label in MATCH_SOURCES:
            action = QAction(label, self)
            self._toast_action(action)
            action.triggered.connect(
                lambda _checked=False, key=source_key: self.match_document(
                    key
                )
            )
            match_menu.addAction(action)
        account_menu.addAction(self.act_export)
        account_menu.addSeparator()
        account_menu.addAction(self.act_close)

        self.act_copy = QAction("Copy Transaction", self)
        self.act_copy.setShortcut(QKeySequence("Ctrl+C"))
        self.act_copy.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._toast_action(self.act_copy)
        self.act_copy.triggered.connect(
            lambda _checked=False: self.copy_transactions()
        )
        self.act_paste = QAction("Paste Transaction", self)
        self.act_paste.setShortcut(QKeySequence("Ctrl+Shift+V"))
        self.act_paste.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._toast_action(self.act_paste)
        self.act_paste.triggered.connect(
            lambda _checked=False: self.paste_transactions()
        )
        self.act_copy_memo = QAction("Copy Memo", self)
        self.act_copy_memo.setShortcut(QKeySequence("Ctrl+Shift+C"))
        self.act_copy_memo.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self._toast_action(self.act_copy_memo)
        self.act_copy_memo.triggered.connect(
            lambda _checked=False: self.copy_memos()
        )
        self.act_copy_amount = QAction("Copy Amount", self)
        self.act_copy_amount.setShortcut(QKeySequence("Ctrl+Shift+A"))
        self.act_copy_amount.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self._toast_action(self.act_copy_amount)
        self.act_copy_amount.triggered.connect(
            lambda _checked=False: self.copy_amounts()
        )
        self.act_copy_id = QAction("Copy Transaction ID", self)
        self.act_copy_id.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.act_copy_id.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self._toast_action(self.act_copy_id)
        self.act_copy_id.triggered.connect(
            lambda _checked=False: self.copy_transaction_ids()
        )
        self.act_move_up = QAction("Move Transaction Up", self)
        self.act_move_up.setShortcut(QKeySequence("Ctrl+Up"))
        self.act_move_up.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self._toast_action(self.act_move_up)
        self.act_move_up.triggered.connect(
            lambda _checked=False: self._move_selected_transaction(-1)
        )
        self.act_move_down = QAction("Move Transaction Down", self)
        self.act_move_down.setShortcut(QKeySequence("Ctrl+Down"))
        self.act_move_down.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self._toast_action(self.act_move_down)
        self.act_move_down.triggered.connect(
            lambda _checked=False: self._move_selected_transaction(1)
        )

        self.act_link_refund = self._action(
            "Link Refund to Purchase…", self.link_refund
        )
        self.act_unlink_refund = self._action(
            "Unlink Refund", self.unlink_refund
        )
        self.act_open_refund = self._action(
            "Open Linked Transaction", self.open_linked_transaction
        )

        edit_menu = bar.addMenu("Edit")
        edit_menu.addAction(self.act_copy)
        edit_menu.addAction(self.act_paste)
        edit_menu.addAction(self.act_copy_memo)
        edit_menu.addAction(self.act_copy_amount)
        edit_menu.addAction(self.act_copy_id)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_undo)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_edit)
        edit_menu.addAction(self.act_apply_template)
        edit_menu.addAction(self.act_create_template)
        edit_menu.addAction(self.act_inherit)
        edit_menu.addAction(self.act_delete)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_move_up)
        edit_menu.addAction(self.act_move_down)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_link_refund)
        edit_menu.addAction(self.act_unlink_refund)
        edit_menu.addAction(self.act_open_refund)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_select_all)

        view_menu = bar.addMenu("View")
        self.act_combined_amount = QAction(
            "Combine Income and Expense", self
        )
        self.act_combined_amount.setCheckable(True)
        self.act_combined_amount.setChecked(self._combined_amount)
        self._toast_action(self.act_combined_amount)
        self.act_combined_amount.toggled.connect(
            self._set_combined_amount
        )
        view_menu.addAction(self.act_combined_amount)
        view_menu.addSeparator()
        columns_menu = view_menu.addMenu("Columns")
        for column, _key in enumerate(COLUMN_KEYS):
            action = QAction(self._column_label(column), self)
            action.setCheckable(True)
            action.setChecked(column in self._visible_columns)
            self._toast_action(action)
            action.toggled.connect(
                lambda checked, col=column: self._set_column_visible(
                    col, checked
                )
            )
            columns_menu.addAction(action)
            self._column_actions[column] = action
        columns_menu.addSeparator()
        columns_menu.addAction(
            self._action("Reset Column Order", self._reset_column_order)
        )
        self._sync_column_actions()
        view_menu.addSeparator()
        view_menu.addAction(
            self._action("Show All Columns", self._show_all_columns)
        )

        tools_menu = bar.addMenu("Tools")
        tools_menu.addAction(self._action("Mark Cleared", lambda: self._set_cleared(True)))
        self.act_reconcile = self._action(
            "Mark Reconciled", lambda: self._set_reconciled(True), "Ctrl+R"
        )
        tools_menu.addAction(self.act_reconcile)
        tools_menu.addAction(self._action("Mark Uncleared", lambda: self._set_cleared(False)))
        tools_menu.addSeparator()
        self.act_toggle_remind = self._action(
            "Toggle Remind", self._toggle_remind, "Ctrl+B"
        )
        tools_menu.addAction(self.act_toggle_remind)
        tools_menu.addAction(self._action("Toggle Flag", self._toggle_flag))
        self.act_toggle_void = self._action(
            "Toggle Void", self._toggle_void, "Ctrl+V"
        )
        tools_menu.addAction(self.act_toggle_void)
        tools_menu.addSeparator()
        self.act_void_highlighted = self._action(
            "Void Highlighted & Reconcile Selected", self._void_highlighted, "Alt+V"
        )
        self.act_void_highlighted.setEnabled(False)
        tools_menu.addAction(self.act_void_highlighted)
        self.act_highlight_matches = self._action(
            "Highlight Matching Transactions",
            self._toggle_highlight_matches,
            "Alt+H",
        )
        self.act_highlight_matches.setCheckable(True)
        self.act_highlight_matches.setChecked(True)
        tools_menu.addAction(self.act_highlight_matches)

        self.match_mode_group = QActionGroup(self)
        self.match_mode_group.setExclusive(True)
        self.act_match_one_to_one = QAction("Exact amount (one-to-one)", self)
        self.act_match_one_to_one.setCheckable(True)
        self.act_match_subset = QAction("Subset sum (current)", self)
        self.act_match_subset.setCheckable(True)
        self.act_match_one_to_one.setChecked(
            self._match_mode == "one_to_one"
        )
        self.act_match_subset.setChecked(self._match_mode == "subset")
        for action in (self.act_match_one_to_one, self.act_match_subset):
            action.triggered.connect(self._match_mode_changed)
            self.match_mode_group.addAction(action)
            tools_menu.addAction(action)
        self.act_match_options = self._action(
            "Exact match options…", self.configure_one_to_one_options
        )
        tools_menu.addAction(self.act_match_options)
        self.act_probable_duplicates = self._action(
            "Probable duplicates…", self.show_probable_duplicates
        )
        tools_menu.addAction(self.act_probable_duplicates)

        tools_menu.addSeparator()
        apply_menu = tools_menu.addMenu("Apply Rules")
        self.act_apply_rules_selected = self._action(
            "To Selected Transactions",
            self.apply_rules_to_selected,
        )
        self.act_apply_rules_all = self._action(
            "To All Transactions in Account",
            self.apply_rules_to_all,
        )
        apply_menu.addAction(self.act_apply_rules_selected)
        apply_menu.addAction(self.act_apply_rules_all)

    # -------------------------------------------------------------- columns
    def _load_visible_columns(self) -> set[int]:
        raw = self.store.get_setting(COLUMNS_SETTING, "") or ""
        if not raw:
            return set(range(ROWS))
        try:
            names = json.loads(raw)
        except (TypeError, ValueError):
            return set(range(ROWS))
        if not isinstance(names, list):
            return set(range(ROWS))
        visible = {
            index
            for index, key in enumerate(COLUMN_KEYS)
            if key in names
        }
        if self.store.get_setting(SOURCE_COLUMN_INTRO, "") != "1":
            visible.add(SOURCE)
        return visible or {PAYEE}

    def _load_column_order(self) -> list[int]:
        default = list(range(ROWS))
        raw = self.store.get_setting(COLUMN_ORDER_SETTING, "") or ""
        if not raw:
            return default
        try:
            names = json.loads(raw)
        except (TypeError, ValueError):
            return default
        if not isinstance(names, list):
            return default
        lookup = {key: index for index, key in enumerate(COLUMN_KEYS)}
        order: list[int] = []
        for key in names:
            if not isinstance(key, str):
                continue
            index = lookup.get(key)
            if index is not None and index not in order:
                order.append(index)
        for index in default:
            if index not in order:
                order.append(index)
        return order

    def _apply_column_order(self, order: list[int] | None = None) -> None:
        if not hasattr(self, "table"):
            return
        wanted = list(order or self._column_order)
        header = self.table.horizontalHeader()
        self._applying_column_order = True
        try:
            for target, logical in enumerate(wanted):
                current = header.visualIndex(logical)
                if current >= 0 and current != target:
                    header.moveSection(current, target)
        finally:
            self._applying_column_order = False
        self._column_order = [
            header.logicalIndex(visual) for visual in range(header.count())
        ]

    def _column_moved(self, *_args) -> None:
        if self._applying_column_order or not hasattr(self, "table"):
            return
        header = self.table.horizontalHeader()
        self._column_order = [
            header.logicalIndex(visual) for visual in range(header.count())
        ]
        self._save_column_order()

    def _save_column_order(self) -> None:
        names = [COLUMN_KEYS[index] for index in self._column_order]
        self.store.set_setting(COLUMN_ORDER_SETTING, json.dumps(names))

    def _reset_column_order(self) -> None:
        self._apply_column_order(list(range(ROWS)))
        self._save_column_order()

    def _apply_column_visibility(self) -> None:
        if not hasattr(self, "table"):
            return
        visible = set(self._visible_columns)
        if self._combined_amount:
            visible.add(EXPENSE)
            visible.discard(INCOME)
        for column in range(ROWS):
            self.table.setColumnHidden(column, column not in visible)

    def _sync_column_actions(self) -> None:
        expense = self._column_actions.get(EXPENSE)
        income = self._column_actions.get(INCOME)
        for action in (expense, income):
            if action is not None:
                action.blockSignals(True)
        if self._combined_amount:
            if expense is not None:
                expense.setText("Amount")
                expense.setEnabled(False)
                expense.setChecked(True)
            if income is not None:
                income.setText(self._column_label(INCOME))
                income.setEnabled(False)
                income.setChecked(False)
        else:
            if expense is not None:
                expense.setText(self._column_label(EXPENSE))
                expense.setEnabled(True)
                expense.setChecked(EXPENSE in self._visible_columns)
            if income is not None:
                income.setText(self._column_label(INCOME))
                income.setEnabled(True)
                income.setChecked(INCOME in self._visible_columns)
        for action in (expense, income):
            if action is not None:
                action.blockSignals(False)

    def _set_combined_amount(self, enabled: bool) -> None:
        self._combined_amount = bool(enabled)
        if hasattr(self, "model"):
            self.model.combined_amount = self._combined_amount
            self.model.headerDataChanged.emit(
                Qt.Orientation.Horizontal, EXPENSE, EXPENSE
            )
        self._sync_column_actions()
        self._apply_column_visibility()
        if hasattr(self, "table"):
            if self._combined_amount and self._sort_column == INCOME:
                self._sort_column = EXPENSE
                self.table.horizontalHeader().setSortIndicator(
                    EXPENSE, self._sort_order
                )
            self.table.viewport().update()
        self.store.set_setting(
            COMBINED_SETTING, "1" if self._combined_amount else "0"
        )

    def _set_column_visible(self, column: int, visible: bool) -> None:
        if self._combined_amount and column in (EXPENSE, INCOME):
            return
        if visible:
            self._visible_columns.add(column)
        else:
            self._visible_columns.discard(column)
        if not self._visible_columns:
            self._visible_columns.add(PAYEE)
            action = self._column_actions.get(PAYEE)
            if action is not None and not action.isChecked():
                action.blockSignals(True)
                action.setChecked(True)
                action.blockSignals(False)
        for col, action in self._column_actions.items():
            action.blockSignals(True)
            action.setChecked(col in self._visible_columns)
            action.blockSignals(False)
        self._sync_column_actions()
        self._apply_column_visibility()
        self._save_visible_columns()

    def _toggle_column_visible(self, column: int) -> None:
        if not 0 <= column < ROWS:
            return
        if self._combined_amount and column in (EXPENSE, INCOME):
            return
        self._set_column_visible(
            column, column not in self._visible_columns
        )

    def _show_all_columns(self) -> None:
        self._visible_columns = set(range(ROWS))
        for action in self._column_actions.values():
            action.blockSignals(True)
            action.setChecked(True)
            action.blockSignals(False)
        self._sync_column_actions()
        self._apply_column_visibility()
        self._save_visible_columns()

    def _save_visible_columns(self) -> None:
        self.store.set_setting(SOURCE_COLUMN_INTRO, "1")
        names = [
            key
            for index, key in enumerate(COLUMN_KEYS)
            if index in self._visible_columns
        ]
        self.store.set_setting(COLUMNS_SETTING, json.dumps(names))

    # --------------------------------------------------------------------- ui
    def _build_ui(self) -> None:
        central = QWidget()
        central.setStyleSheet(f"background:{C.BG};")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Filter bar
        filter_bar = QWidget()
        filter_bar.setFixedHeight(48)
        filter_bar.setStyleSheet(
            f"background:{C.BG}; border-bottom:1px solid {C.BORDER};"
        )
        filter_layout = QHBoxLayout(filter_bar)
        filter_layout.setContentsMargins(10, 8, 10, 8)
        filter_layout.setSpacing(8)

        self.account_label = QLabel(self.account.name if self.account else "Account")
        self.account_label.setFont(font(15, 600))
        self.account_label.setStyleSheet(f"color:{C.TEXT};")
        self.account_label.setMinimumWidth(90)
        self.account_label.setMaximumWidth(170)
        filter_layout.addWidget(self.account_label)

        self.date_combo = QComboBox()
        self.date_combo.addItems(
            [
                "All date",
                "This month",
                "Last month",
                "This year",
                "Last year",
                CUSTOM_RANGE,
            ]
        )
        self.date_combo.setFixedWidth(132)
        filter_layout.addWidget(self.date_combo)

        self.last_import_combo = QComboBox()
        self.last_import_combo.addItem("All transactions", None)
        self.last_import_combo.addItem("Last import", "last_import")
        self.last_import_combo.setFixedWidth(150)
        self.last_import_combo.setToolTip(
            "Show all transactions or only those created by the most recent "
            "import."
        )
        filter_layout.addWidget(self.last_import_combo)

        self.type_combo = QComboBox()
        self.type_combo.addItem("Any type", None)
        self.type_combo.addItem("Expense", "expense")
        self.type_combo.addItem("Income", "income")
        self.type_combo.setFixedWidth(112)
        filter_layout.addWidget(self.type_combo)

        self.status_combo = QComboBox()
        self.status_combo.addItem("Any status", None)
        self.status_combo.addItem("Unreconciled", "unreconciled")
        self.status_combo.addItem("Cleared", "cleared")
        self.status_combo.addItem("Reconciled", "reconciled")
        self.status_combo.addItem("Remind", "remind")
        self.status_combo.addItem("Flagged", "flagged")
        self.status_combo.addItem("Voided", "voided")
        self.status_combo.addItem("No tags", "no_tags")
        default_status = ledger_status_choice()
        status_index = self.status_combo.findData(
            None if default_status == "any" else default_status
        )
        if status_index >= 0:
            self.status_combo.setCurrentIndex(status_index)
        self.status_combo.setFixedWidth(134)
        filter_layout.addWidget(self.status_combo)

        filter_layout.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search text, memo or 2830…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(230)
        filter_layout.addWidget(self.search_edit)

        root.addWidget(filter_bar)

        self.summary = LedgerSummary()
        root.addWidget(self.summary)

        self.model = LedgerModel(self)
        self.model.credit_card = self.credit_card
        self.table = LedgerTable()
        self.table.setModel(self.model)
        self.delegate = LedgerDelegate(self.table)
        self.table.setItemDelegate(self.delegate)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSortingEnabled(False)
        for action in (
            self.act_copy,
            self.act_paste,
            self.act_copy_memo,
            self.act_copy_amount,
            self.act_copy_id,
            self.act_move_up,
            self.act_move_down,
        ):
            self.table.addAction(action)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.edit_key = QShortcut(QKeySequence("E"), self.table)
        self.edit_key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.edit_key.activated.connect(self.act_edit.trigger)
        self.column_shortcuts: dict[int, QShortcut] = {}
        for column, sequence in enumerate(COLUMN_TOGGLE_KEYS):
            shortcut = QShortcut(QKeySequence(sequence), self.table)
            shortcut.setContext(
                Qt.ShortcutContext.WidgetWithChildrenShortcut
            )
            shortcut.activated.connect(
                lambda col=column: self._toggle_column_visible(col)
            )
            self.column_shortcuts[column] = shortcut
        self.search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        self.search_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self.search_shortcut.activated.connect(
            lambda: self.show_toast("Search")
        )
        self.search_shortcut.activated.connect(self._focus_search)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(27)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setFixedHeight(31)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionsClickable(True)
        header.setSectionsMovable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(DATE, self._sort_order)
        header.sectionPressed.connect(self._remember_sort_selection)
        header.sectionClicked.connect(self._header_clicked)
        header.setSectionResizeMode(DATE, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(DATE, 112)
        header.setSectionResizeMode(PAYEE, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(PAYEE, 195)
        header.setSectionResizeMode(CATEGORY, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(CATEGORY, 170)
        header.setSectionResizeMode(TAGS, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(TAGS, 180)
        header.setSectionResizeMode(SOURCE, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(SOURCE, 130)
        header.setSectionResizeMode(NUMBER, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(NUMBER, 110)
        header.setSectionResizeMode(STATUS, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(STATUS, 80)
        header.setSectionResizeMode(EXPENSE, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(EXPENSE, 104)
        header.setSectionResizeMode(INCOME, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(INCOME, 104)
        header.setSectionResizeMode(BALANCE, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(BALANCE, 112)
        header.setSectionResizeMode(MEMO, QHeaderView.ResizeMode.Stretch)
        self._apply_column_order(self._column_order)
        header.sectionMoved.connect(self._column_moved)
        self.table.setStyleSheet(
            f"QTableView {{ background:{C.PANEL}; border:none; "
            f"selection-background-color: transparent; }}"
        )
        root.addWidget(self.table, 1)

        # Action bar
        action_bar = QWidget()
        action_bar.setFixedHeight(50)
        action_bar.setStyleSheet(
            f"background:{C.BG}; border-top:1px solid {C.BORDER};"
        )
        action_layout = QHBoxLayout(action_bar)
        action_layout.setContentsMargins(10, 8, 12, 8)
        action_layout.setSpacing(8)

        self.add_btn = QPushButton("Add")
        self.inherit_btn = QPushButton("Inherit")
        self.edit_btn = QPushButton("Edit")
        self.delete_btn = QPushButton("Delete")
        self.apply_template_btn = QPushButton("Apply Template…")
        for button in (
            self.add_btn,
            self.inherit_btn,
            self.edit_btn,
            self.delete_btn,
            self.apply_template_btn,
        ):
            button.setProperty("role", "action")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFont(font(13, 400))
            action_layout.addWidget(button)
        self.add_btn.setFixedWidth(58)
        self.inherit_btn.setFixedWidth(72)
        self.inherit_btn.setToolTip(
            "Make another one like this, dated today, and let me edit it "
            "before saving."
        )
        self.inherit_btn.setToolTipDuration(1000)
        self.edit_btn.setFixedWidth(58)
        self.delete_btn.setFixedWidth(66)
        self.apply_template_btn.setFixedWidth(128)

        action_layout.addWidget(self._separator())

        self.clear_btn = IconButton(
            draw_check_circle, 30, "", color=C.CLEARED, parent=self
        )
        self.reconcile_btn = IconButton(
            draw_reconciled, 30, "", parent=self
        )
        self.remind_btn = IconButton(
            draw_bell, 30, "", color=C.WARNING, parent=self
        )
        self.flag_btn = IconButton(
            draw_flag, 30, "", color=C.WARNING, parent=self
        )
        self.void_btn = IconButton(
            draw_void, 30, "", color=C.MUTED_DARK, parent=self
        )
        for button, name in (
            (self.clear_btn, "Mark selected cleared"),
            (self.reconcile_btn, "Mark selected reconciled (Ctrl+R)"),
            (self.remind_btn, "Toggle remind for selected"),
            (self.flag_btn, "Toggle flag for selected"),
            (self.void_btn, "Toggle void for selected"),
        ):
            button.setAccessibleName(name)
        for button in (
            self.clear_btn,
            self.reconcile_btn,
            self.remind_btn,
            self.flag_btn,
            self.void_btn,
        ):
            action_layout.addWidget(button)

        action_layout.addStretch(1)
        self.keyboard_hint = ActionHintLabel(
            "↑↓ move · Enter open · Del delete"
        )
        self.keyboard_hint.setFont(font(11, 400))
        self.keyboard_hint.setStyleSheet(f"color:{C.MUTED_DARK};")
        self.keyboard_hint.setCursor(Qt.CursorShape.PointingHandCursor)
        self.keyboard_hint.setToolTip(
            "Click to view the last 100 ledger actions in this window"
        )
        self.keyboard_hint.clicked.connect(self.show_action_history)
        action_layout.addWidget(self.keyboard_hint)
        self.match_filter_btn = QPushButton("Show matches")
        self.match_filter_btn.setProperty("role", "action")
        self.match_filter_btn.setFont(font(11, 500))
        self.match_filter_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.match_filter_btn.setFixedWidth(116)
        self.match_filter_btn.setAutoDefault(False)
        self.match_filter_btn.setVisible(False)
        self.match_filter_btn.setToolTip(
            "Filter the ledger to only the matched transactions"
        )
        action_layout.addWidget(self.match_filter_btn)
        action_layout.addSpacing(8)
        self.selected_label = QLabel("0 selected")
        self.selected_label.setFont(font(12, 400))
        self.selected_label.setStyleSheet(f"color:{C.MUTED};")
        action_layout.addWidget(self.selected_label)

        root.addWidget(action_bar)
        self.setCentralWidget(central)

        # wiring
        self.add_btn.clicked.connect(self.add_transaction)
        self.inherit_btn.clicked.connect(self.inherit_transaction)
        self.edit_btn.clicked.connect(self.edit_transaction)
        self.delete_btn.clicked.connect(self.delete_transaction)
        self.apply_template_btn.clicked.connect(self.apply_template_to_selected)
        self.clear_btn.clicked.connect(lambda: self._set_cleared(True))
        self.reconcile_btn.clicked.connect(lambda: self._set_reconciled(True))
        self.remind_btn.clicked.connect(self._toggle_remind)
        self.flag_btn.clicked.connect(self._toggle_flag)
        self.void_btn.clicked.connect(self._toggle_void)
        self.match_filter_btn.clicked.connect(self._toggle_match_filter)

        self.date_combo.activated.connect(self._date_filter_changed)
        self.last_import_combo.currentIndexChanged.connect(
            lambda _v: self._apply_filters()
        )
        self.type_combo.currentIndexChanged.connect(lambda _v: self._apply_filters())
        self.status_combo.currentIndexChanged.connect(lambda _v: self._apply_filters())
        self.search_edit.textChanged.connect(lambda _v: self._apply_filters())
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._selection_changed())
        self.table.doubleClicked.connect(lambda _index: self.edit_transaction())
        self.table.editRequested.connect(self._edit_selected_from_keyboard)
        self.table.deleteRequested.connect(self.delete_transaction)
        self.search_edit.returnPressed.connect(self._focus_table)

        self._update_buttons()

    @staticmethod
    def _separator() -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.Shape.VLine)
        line.setFixedHeight(24)
        line.setStyleSheet(f"color:{C.SEPARATOR}; background:{C.SEPARATOR}; max-width:1px;")
        return line

    # --------------------------------------------------------------- keyboard
    def keyPressEvent(self, event):  # noqa: N802
        if (
            not event.isAutoRepeat()
            and event.modifiers()
            in (
                Qt.KeyboardModifier.NoModifier,
                Qt.KeyboardModifier.KeypadModifier,
            )
            and event.key() in COLUMN_TOGGLE_KEY_CODES
        ):
            self._toggle_column_visible(
                COLUMN_TOGGLE_KEY_CODES[event.key()]
            )
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self.focus_table)

    def _focus_search(self) -> None:
        self.search_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search_edit.selectAll()

    def focus_table(self) -> None:
        if self._closing:
            return
        if not self._selected_rows():
            self._restore_last_transaction()
        self._focus_table()

    def closeEvent(self, event):  # noqa: N802
        self._closing = True
        self._match_timer.stop()
        super().closeEvent(event)

    def set_recent_import_ids(self, transaction_ids: set[int]) -> None:
        """Mark rows imported in this session and refresh the last-import filter."""
        self._recent_import_ids = {
            int(transaction_id) for transaction_id in transaction_ids
        }
        self.delegate.recent_ids = set(self._recent_import_ids)
        self.delegate.modified_ids = set(self.store.session_modified_ids)
        self.delegate.go_ids = set(self.store.session_go_ids)
        self.table.viewport().update()
        self._sync_import_filter()
        if (
            hasattr(self, "last_import_combo")
            and self.last_import_combo.currentData() == "last_import"
        ):
            self._apply_filters()

    def _last_import_ids(self) -> set[int]:
        if self._recent_import_ids:
            return set(self._recent_import_ids)
        record = self.store.last_import()
        if record is None:
            return set()
        return {int(value) for value in record.get("ids", [])}

    def _sync_import_filter(self) -> None:
        if not hasattr(self, "last_import_combo"):
            return
        ids = self._last_import_ids()
        if ids:
            tooltip = (
                f"{len(ids)} transaction(s) created by the most recent import."
            )
        else:
            tooltip = "No imported transactions are recorded yet."
        for index in range(self.last_import_combo.count()):
            self.last_import_combo.setItemData(
                index, tooltip, Qt.ItemDataRole.ToolTipRole
            )
        self.last_import_combo.setToolTip(tooltip)

    def _focus_table(self, select_first: bool = True) -> None:
        if self._closing:
            return
        if select_first and self.model.rowCount() and not self._selected_rows():
            self.table.selectRow(0)
            self.table.setCurrentIndex(self.model.index(0, PAYEE))
        self.table.setFocus(Qt.FocusReason.OtherFocusReason)

    def _edit_selected_from_keyboard(self) -> None:
        if not self._selected_rows():
            if not self.model.rowCount():
                return
            self.table.selectRow(0)
            self.table.setCurrentIndex(self.model.index(0, PAYEE))
        self.edit_transaction()

    # ------------------------------------------------------------------- data
    def reload(self, preserve_selection: bool = True) -> None:
        selected = self._selected_ids() if preserve_selection else []
        self.account = self.store.account(self.account_id)
        if self.account is None:
            self.close()
            return
        self.setWindowTitle(f"{self.account.name} — Account")
        self.account_label.setText(self.account.name)
        self.all_rows = self.store.ledger_rows(self.account_id)
        self.delegate.modified_ids = set(self.store.session_modified_ids)
        self.delegate.go_ids = set(self.store.session_go_ids)
        self.balance_snapshot = self.store.balances().get(self.account_id)

        self._sync_import_filter()
        self._apply_filters(selected)

    def _last_transaction_key(self, account_id: int | None = None) -> str:
        return f"ledger_last_transaction:{self.account_id if account_id is None else account_id}"

    def _remember_last_transactions(self, transaction_ids: list[int]) -> None:
        """Remember the edited transaction for each account it belongs to."""
        last_by_account: dict[int, int] = {}
        for transaction_id in transaction_ids:
            row = self.store.transaction(int(transaction_id))
            if row is not None:
                last_by_account[row.account_id] = row.id
        for account_id, transaction_id in last_by_account.items():
            self.store.set_setting(
                self._last_transaction_key(account_id), str(transaction_id)
            )

    def _remembered_transaction_id(self) -> int | None:
        value = self.store.get_setting(self._last_transaction_key())
        if not value:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _restore_last_transaction(self) -> bool:
        """Select the last edited transaction when the ledger opens."""
        if self._closing:
            return False
        transaction_id = self._remembered_transaction_id()
        if transaction_id is None:
            return False
        row = self.store.transaction(transaction_id)
        if row is None or row.account_id != self.account_id:
            return False
        if self._select_ids([transaction_id]):
            return True
        # The remembered row is hidden by a saved filter; reveal it.
        self._clear_filters()
        return self._select_ids([transaction_id])

    def _date_filter_changed(self, _index: int) -> None:
        period = self.date_combo.currentText()
        if period == CUSTOM_RANGE:
            start, end = self._ask_custom_range()
            if start is None or end is None:
                self.date_combo.blockSignals(True)
                self.date_combo.setCurrentText(self._previous_period)
                self.date_combo.blockSignals(False)
                return
            self._custom_range = (start, end)
        else:
            self._custom_range = None
        self._previous_period = period
        self._apply_filters()

    def _ask_custom_range(self) -> tuple[date | None, date | None]:
        if self._custom_range:
            start, end = self._custom_range
        else:
            start, end = date_bounds(self._previous_period)
            if start is None or end is None:
                days = [date.fromisoformat(row.date) for row in self.all_rows]
                if days:
                    start, end = min(days), max(days)
                else:
                    today = date.today()
                    start = today.replace(day=1)
                    end = today
        dialog = DateRangeDialog(start, end, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None, None
        return dialog.values()

    def _default_sort_order(self, column: int) -> Qt.SortOrder:
        if column in (DATE, BALANCE, INCOME):
            return Qt.SortOrder.DescendingOrder
        if column == EXPENSE:
            return Qt.SortOrder.AscendingOrder
        return Qt.SortOrder.AscendingOrder

    def _remember_sort_selection(self, _column: int) -> None:
        self._sort_selection_ids = self._selected_ids()

    def _header_clicked(self, column: int) -> None:
        selected_ids = self._sort_selection_ids
        self._sort_selection_ids = None
        if column == self._sort_column:
            self._sort_order = (
                Qt.SortOrder.DescendingOrder
                if self._sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self._sort_column = column
            self._sort_order = self._default_sort_order(column)
        header = self.table.horizontalHeader()
        header.setSortIndicator(self._sort_column, self._sort_order)
        header.setSortIndicatorShown(True)
        self._apply_filters(selected_ids)

    @staticmethod
    def _status_rank(row: TransactionRow) -> int:
        if row.voided:
            return 0
        if row.reconciled:
            return 1
        if row.cleared:
            return 2
        if row.remind:
            return 3
        if row.flagged:
            return 4
        return 5

    def _sort_key(self, row: TransactionRow):
        column = self._sort_column
        if column == DATE:
            primary = row.date
        elif column == PAYEE:
            primary = row.payee.casefold()
        elif column == CATEGORY:
            primary = row.category_name.casefold()
        elif column == TAGS:
            primary = row.tags.casefold()
        elif column == SOURCE:
            primary = row.source.casefold()
        elif column == NUMBER:
            primary = row.number.casefold()
        elif column == STATUS:
            primary = self._status_rank(row)
        elif column in (EXPENSE, INCOME):
            primary = row.amount
        elif column == BALANCE:
            primary = row.balance
        elif column == MEMO:
            primary = row.memo.casefold()
        else:
            primary = row.date
        return (primary, row.date, row.sort_order, row.id)

    def _apply_filters(self, selected_ids: list[int] | None = None) -> None:
        if selected_ids is None:
            selected_ids = self._selected_ids()
        start, end = date_bounds(self.date_combo.currentText(), self._custom_range)
        import_only = self.last_import_combo.currentData() == "last_import"
        import_ids = self._last_import_ids() if import_only else set()
        type_filter = self.type_combo.currentData()
        status_filter = self.status_combo.currentData()
        text_search, amount_filters, number_query = parse_ledger_search(
            self.search_edit.text()
        )

        parents: list[TransactionRow] = []
        children: dict[int, list[TransactionRow]] = {}
        for row in self.all_rows:
            if row.is_split_child:
                if row.split_parent_id is not None:
                    children.setdefault(row.split_parent_id, []).append(row)
            else:
                parents.append(row)

        def searchable(row: TransactionRow) -> str:
            return fold_search(
                " ".join(
                    (
                        row.payee,
                        row.category_name,
                        row.memo,
                        row.payment,
                        row.number,
                        row.tags,
                        row.source,
                        row.transfer_label,
                    )
                )
            )

        groups: list[tuple[TransactionRow, list[TransactionRow]]] = []
        if amount_filters is not None:
            for row in parents:
                day = date.fromisoformat(row.date)
                if start and day < start:
                    continue
                if end and day > end:
                    continue
                if import_only and row.id not in import_ids:
                    continue
                if type_filter == "expense" and row.amount >= 0:
                    continue
                if type_filter == "income" and row.amount <= 0:
                    continue
                if status_filter == "voided":
                    if not row.voided:
                        continue
                elif status_filter and row.voided:
                    continue
                if status_filter == "unreconciled" and (
                    row.cleared or row.reconciled
                ):
                    continue
                if status_filter == "cleared" and (
                    not row.cleared or row.reconciled
                ):
                    continue
                if status_filter == "reconciled" and not row.reconciled:
                    continue
                if status_filter == "remind" and not row.remind:
                    continue
                if status_filter == "flagged" and not row.flagged:
                    continue
                if status_filter == "no_tags":
                    tagged = row.tags.strip() or any(
                        child.tags.strip()
                        for child in children.get(row.id, [])
                    )
                    if tagged:
                        continue
                if amount_filters and not all(
                    amount_filter.matches(row.amount)
                    for amount_filter in amount_filters
                ):
                    continue
                group = [row, *children.get(row.id, [])]
                if number_query is not None:
                    amount_match = _amount_matches_number(
                        row.amount, number_query
                    )
                    text_match = any(
                        _numeric_text_match(searchable(item), number_query)
                        for item in group
                    )
                    if not amount_match and not text_match:
                        continue
                elif text_search and not any(
                    text_search in searchable(item) for item in group
                ):
                    continue
                groups.append((row, group[1:]))

        if self._match_filter_active:
            groups = [
                group
                for group in groups
                if group[0].id in self._match_filter_ids
            ]

        # HomeBank shows the newest activity first by default. Split children
        # share their parent's key and stay directly beneath it.
        groups.sort(
            key=lambda item: self._sort_key(item[0]),
            reverse=self._sort_order == Qt.SortOrder.DescendingOrder,
        )
        visible = [
            row
            for parent, children_rows in groups
            for row in (parent, *children_rows)
        ]
        self.model.set_rows(visible)
        self._restore_selection(selected_ids)
        self._update_summary()
        self._update_buttons()
        self._refresh_highlight()
        self._update_match_filter_button()

    def _restore_selection(self, ids: list[int]) -> None:
        if not ids:
            return
        selection = QItemSelection()
        current_index = None
        for row_index, row in enumerate(self.model.rows):
            if row.id in ids:
                selection.select(
                    self.model.index(row_index, 0),
                    self.model.index(row_index, ROWS - 1),
                )
                if current_index is None:
                    current_index = self.model.index(row_index, PAYEE)
        if not selection.isEmpty():
            self.table.selectionModel().select(
                selection,
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )
            if current_index is not None:
                self.table.selectionModel().setCurrentIndex(
                    current_index,
                    QItemSelectionModel.SelectionFlag.NoUpdate,
                )
                self.table.scrollTo(current_index)

    def _selected_rows(self) -> list[TransactionRow]:
        rows: list[TransactionRow] = []
        parents = {
            row.id: row for row in self.model.rows if not row.is_split_child
        }
        selection = self.table.selectionModel()
        if selection is None:
            return rows
        seen: set[int] = set()
        for index in selection.selectedRows(0):
            if not (0 <= index.row() < len(self.model.rows)):
                continue
            row = self.model.rows[index.row()]
            parent_id = row.split_parent_id if row.is_split_child else row.id
            parent = parents.get(parent_id)
            if parent is not None and parent.id not in seen:
                rows.append(parent)
                seen.add(parent.id)
        return rows

    def _selected_ids(self) -> list[int]:
        return [row.id for row in self._selected_rows()]

    def _selection_changed(self) -> None:
        self._update_summary()
        self._update_buttons()
        self._refresh_highlight()

    def _set_normal_hint(self) -> None:
        hint = "↑↓ move · Enter open · Del delete"
        if self._undo_stack:
            hint += " · Ctrl+Z undo"
        self.keyboard_hint.setText(hint)
        self.keyboard_hint.setStyleSheet(f"color:{C.MUTED_DARK};")

    def _clear_alt_v_highlight(self) -> None:
        self._highlight_ids = set()
        self._highlight_live_ids = set()
        self._highlight_voided_ids = set()
        self.delegate.highlight_ids = set()
        self.act_void_highlighted.setEnabled(False)
        self.act_void_highlighted.setText(
            "Void Highlighted & Reconcile Selected"
        )

    def _toggle_highlight_matches(self) -> None:
        if not self.act_highlight_matches.isChecked():
            self._match_timer.stop()
            self._matching_ids = set()
            self.delegate.matching_ids = set()
        self._refresh_highlight()

    def _load_one_to_one_options(self) -> OneToOneOptions:
        defaults = OneToOneOptions()
        raw = self.store.get_setting(MATCH_OPTIONS_SETTING, "") or ""
        if not raw:
            return defaults
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return defaults
        if not isinstance(data, dict):
            return defaults
        window = data.get("window_days", defaults.window_days)
        if isinstance(window, bool) or not isinstance(window, int):
            window = defaults.window_days
        window = max(1, min(365, window))

        def bool_value(key: str, fallback: bool) -> bool:
            value = data.get(key, fallback)
            return value if isinstance(value, bool) else fallback

        raw_fields = data.get("match_fields", [])
        fields: tuple[str, ...] = ()
        if isinstance(raw_fields, list):
            selected = {
                field for field in raw_fields if isinstance(field, str)
            }
            fields = tuple(
                field
                for field in ONE_TO_ONE_MATCH_FIELDS
                if field in selected
            )
        return OneToOneOptions(
            window_days=window,
            include_voided=bool_value(
                "include_voided", defaults.include_voided
            ),
            require_same_sign=bool_value(
                "require_same_sign", defaults.require_same_sign
            ),
            match_fields=fields,
        )

    def _save_one_to_one_options(self, options: OneToOneOptions) -> None:
        self.store.set_setting(
            MATCH_OPTIONS_SETTING,
            json.dumps(
                {
                    "window_days": int(options.window_days),
                    "include_voided": bool(options.include_voided),
                    "require_same_sign": bool(options.require_same_sign),
                    "match_fields": list(options.match_fields),
                }
            ),
        )

    def configure_one_to_one_options(self) -> None:
        dialog = OneToOneOptionsDialog(
            self._one_to_one_options, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        options = dialog.options()
        self._one_to_one_options = options
        self._save_one_to_one_options(options)
        self._refresh_highlight()
        if len(self._selected_rows()) == 1:
            self._match_timer.stop()
            self._refresh_matching_highlight()

    @staticmethod
    def _one_to_one_criteria_parts(
        options: OneToOneOptions,
    ) -> list[str]:
        parts: list[str] = []
        if not options.include_voided:
            parts.append("no voided")
        if options.require_same_sign:
            parts.append("same sign")
        for field in options.match_fields:
            if field in ONE_TO_ONE_MATCH_FIELDS:
                parts.append(f"{field} match")
        return parts

    def _match_mode_changed(self, _checked: bool = False) -> None:
        mode = (
            "one_to_one"
            if self.act_match_one_to_one.isChecked()
            else "subset"
        )
        if mode != self._match_mode:
            self._match_mode = mode
            self.store.set_setting(MATCH_MODE_SETTING, mode)
        self._refresh_highlight()

    def _update_match_filter_button(self) -> None:
        if self._match_filter_active:
            self.match_filter_btn.setVisible(True)
            self.match_filter_btn.setText("Clear filter")
            self.match_filter_btn.setToolTip(
                "Clear the matched-only filter and restore the full ledger"
            )
            return
        has_matches = bool(self._matching_ids)
        self.match_filter_btn.setVisible(has_matches)
        if not has_matches:
            return
        count = len(self._matching_ids)
        self.match_filter_btn.setText("Show matches")
        self.match_filter_btn.setToolTip(
            f"Filter the ledger to only the {count} matched "
            f"transaction{'s' if count != 1 else ''}"
        )

    def _toggle_match_filter(self) -> None:
        if self._match_filter_active:
            source_id = self._match_filter_source_id
            self._match_filter_active = False
            self._match_filter_ids = set()
            self._match_filter_source_id = None
            self._update_match_filter_button()
            selected = (
                [source_id]
                if source_id is not None
                and any(row.id == source_id for row in self.all_rows)
                else None
            )
            self._apply_filters(selected)
            return
        if not self._matching_ids or len(self._selected_rows()) != 1:
            return
        self._match_filter_ids = set(self._matching_ids)
        self._match_filter_source_id = self._selected_rows()[0].id
        self._match_filter_active = True
        self._update_match_filter_button()
        self._apply_filters(selected_ids=[])

    def _refresh_matching_highlight(self) -> None:
        if self._suspend_highlight:
            return
        selected = self._selected_rows()
        if (
            len(selected) != 1
            or not self.act_highlight_matches.isChecked()
        ):
            self._matching_ids = set()
            self.delegate.matching_ids = set()
            self.table.viewport().update()
            self._set_normal_hint()
            self._update_match_filter_button()
            return
        target = selected[0]
        if self._match_mode == "one_to_one":
            options = self._one_to_one_options
            self._matching_ids = set(
                one_to_one_match_ids(
                    self.model.rows, target.id, options=options
                )
            )
            self.delegate.matching_ids = self._matching_ids
            self.table.viewport().update()
            criteria = self._one_to_one_criteria_parts(options)
            if self._matching_ids:
                count = len(self._matching_ids)
                noun = "match" if count == 1 else "matches"
                details = [
                    *criteria,
                    f"±{options.window_days} days",
                    "read-only",
                ]
                self.keyboard_hint.setText(
                    " · ".join(
                        [f"{count} exact-amount {noun}", *details]
                    )
                )
                self.keyboard_hint.setStyleSheet(
                    f"color:{C.INFO}; font-weight:"
                    f"{200 if terminal_theme() else 600};"
                )
            else:
                if criteria:
                    self.keyboard_hint.setText(
                        "No exact-amount match · "
                        + " · ".join(
                            [*criteria, f"±{options.window_days} days"]
                        )
                    )
                else:
                    self.keyboard_hint.setText(
                        "No exact-amount match within "
                        f"±{options.window_days} days"
                    )
                self.keyboard_hint.setStyleSheet(f"color:{C.MUTED_DARK};")
            self._update_match_filter_button()
            return
        result = matching_subset_ids(self.model.rows, target.id)
        self._matching_ids = set(result.ids)
        self.delegate.matching_ids = self._matching_ids
        self.table.viewport().update()
        if result.ids:
            transactions = (
                "transaction"
                if len(result.ids) == 1
                else "transactions"
            )
            subsets = (
                "subset"
                if result.subset_count == 1
                else "subsets"
            )
            hint = (
                f"{len(result.ids)} matching {transactions} in "
                f"{result.subset_count} {subsets} · 7 days before · read-only"
            )
            if result.truncated:
                hint += " · search truncated"
            self.keyboard_hint.setText(hint)
            self.keyboard_hint.setStyleSheet(
                f"color:{C.INFO}; font-weight:"
                f"{200 if terminal_theme() else 600};"
            )
        else:
            self.keyboard_hint.setText(
                "No exact subset in the 7 days before"
            )
            self.keyboard_hint.setStyleSheet(f"color:{C.MUTED_DARK};")
        self._update_match_filter_button()

    def _refresh_highlight(self) -> None:
        """Highlight subsets or one-to-one pairs, or Alt+V matches."""
        self._match_timer.stop()
        self._matching_ids = set()
        self.delegate.matching_ids = set()
        selected = self._selected_rows()
        if self._suspend_highlight or len(selected) < 2:
            self._clear_alt_v_highlight()
            self.table.viewport().update()
            if (
                len(selected) == 1
                and not self._suspend_highlight
                and self.act_highlight_matches.isChecked()
            ):
                self._match_timer.start()
            self._set_normal_hint()
            self._update_match_filter_button()
            return
        selected_live = [row for row in selected if not row.voided]
        selected_ids = {row.id for row in selected}
        selected_sum = sum(row.amount for row in selected_live)
        parent_rows = [
            row for row in self.model.rows if not row.is_split_child
        ]
        matches = exact_amount_ids(
            parent_rows,
            selected_ids,
            selected_sum,
            include_voided=True,
        )
        by_id = {row.id: row for row in parent_rows}
        live_ids = {
            row_id for row_id in matches if not by_id[row_id].voided
        }
        voided_ids = set(matches) - live_ids
        self._highlight_ids = live_ids | voided_ids
        self._highlight_live_ids = live_ids
        self._highlight_voided_ids = voided_ids
        self.delegate.highlight_ids = self._highlight_ids
        self.table.viewport().update()
        self.act_void_highlighted.setEnabled(bool(self._highlight_ids))
        if self._highlight_ids:
            selected_count = len(selected_live)
            selected_rows = "row" if selected_count == 1 else "rows"
            if live_ids:
                self.act_void_highlighted.setText(
                    "Void Highlighted & Reconcile Selected"
                )
                live_count = len(live_ids)
                live_rows = "row" if live_count == 1 else "rows"
                hint = (
                    f"Alt+V voids {live_count} highlighted {live_rows} · "
                    f"reconciles {selected_count} selected {selected_rows}"
                )
                if voided_ids:
                    hint += f" · {len(voided_ids)} match already void"
            else:
                self.act_void_highlighted.setText("Reconcile Selected")
                match_count = len(voided_ids)
                match_rows = "row" if match_count == 1 else "rows"
                hint = (
                    f"Alt+V reconciles {selected_count} selected "
                    f"{selected_rows} · matching {match_rows} already void"
                )
            self.keyboard_hint.setText(hint)
            self.keyboard_hint.setStyleSheet(
                f"color:{C.WARNING}; font-weight:"
                f"{200 if terminal_theme() else 600};"
            )
        else:
            self.act_void_highlighted.setText(
                "Void Highlighted & Reconcile Selected"
            )
            self._set_normal_hint()

    def _update_summary(self) -> None:
        selected = self._selected_rows()
        selected_sum = sum(row.amount for row in selected)
        parents = [row for row in self.model.rows if not row.is_split_child]
        total_sum = sum(row.amount for row in parents if not row.voided)
        self.summary.set_data(
            len(parents),
            len(selected),
            selected_sum,
            self.balance_snapshot,
            total_sum,
            self.credit_card,
        )
        self.selected_label.setText(f"{len(selected)} selected")

    def _update_buttons(self) -> None:
        selected = self._selected_rows()
        has_selection = bool(selected)
        self.act_edit.setText(
            "Edit Transactions…" if len(selected) > 1 else "Edit Transaction…"
        )
        for button in (
            self.inherit_btn,
            self.edit_btn,
            self.delete_btn,
            self.apply_template_btn,
            self.clear_btn,
            self.reconcile_btn,
            self.remind_btn,
            self.flag_btn,
            self.void_btn,
        ):
            button.setEnabled(has_selection)
        for action in (
            self.act_edit,
            self.act_apply_template,
            self.act_inherit,
            self.act_delete,
        ):
            action.setEnabled(has_selection)
        self.act_create_template.setEnabled(len(selected) == 1)
        self.act_copy.setEnabled(has_selection)
        self.act_copy_memo.setEnabled(has_selection)
        self.act_copy_amount.setEnabled(has_selection)
        self.act_copy_id.setEnabled(has_selection)
        self.act_move_up.setEnabled(has_selection)
        self.act_move_down.setEnabled(has_selection)
        positive = [row for row in selected if row.amount > 0]
        negative = [row for row in selected if row.amount < 0]
        can_link = bool(selected) and not any(
            row.transfer_id for row in selected
        ) and bool(
            (len(negative) == 1 and positive)
            or (not negative and len(positive) == len(selected))
        )
        self.act_link_refund.setEnabled(can_link)
        has_link = any(
            row.refund_of_id is not None or row.refund_count > 0
            for row in selected
        )
        self.act_unlink_refund.setEnabled(has_link)
        self.act_open_refund.setEnabled(
            len(selected) == 1
            and (
                selected[0].refund_of_id is not None
                or selected[0].refund_count > 0
            )
        )
        self.act_apply_rules_selected.setEnabled(has_selection)
        self.act_apply_rules_all.setEnabled(bool(self.model.rows))
        self.act_select_all.setEnabled(bool(self.model.rows))

    # ---------------------------------------------------------------- actions
    def _select_all(self) -> None:
        self.table.selectAll()

    def _show_context_menu(self, pos) -> None:
        index = self.table.indexAt(pos)
        selection = self.table.selectionModel()
        if index.isValid() and selection is not None:
            selected_rows = {i.row() for i in selection.selectedRows(0)}
            if index.row() not in selected_rows:
                self.table.selectRow(index.row())
                selection.setCurrentIndex(
                    index, QItemSelectionModel.SelectionFlag.NoUpdate
                )
        self._update_buttons()
        menu = QMenu(self)
        menu.addAction(self.act_edit)
        menu.addAction(self.act_apply_template)
        menu.addAction(self.act_create_template)
        menu.addAction(self.act_inherit)
        menu.addAction(self.act_delete)
        menu.addSeparator()
        menu.addAction(self.act_copy)
        menu.addAction(self.act_copy_id)
        menu.addAction(self.act_paste)
        menu.addSeparator()
        menu.addAction(self.act_move_up)
        menu.addAction(self.act_move_down)
        menu.addSeparator()
        menu.addAction(self.act_link_refund)
        menu.addAction(self.act_unlink_refund)
        menu.addAction(self.act_open_refund)
        menu.addSeparator()
        menu.addAction(self.act_select_all)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _dialog_for(self, draft, title: str) -> TransactionDialog:
        return TransactionDialog(
            self.store,
            self.store.accounts(),
            self.store.categories(),
            draft=draft,
            title=title,
            parent=self,
        )

    def add_transaction(self) -> None:
        dialog = self._dialog_for(None, "New Transaction")
        index = dialog.account_combo.findData(self.account_id)
        if index >= 0:
            dialog.account_combo.setCurrentIndex(index)
        if dialog.exec() != TransactionDialog.DialogCode.Accepted:
            return
        draft = dialog.draft()
        if draft is None:
            return
        if draft.transfer_account_id is not None:
            group = self.store.add_transfer(draft, draft.transfer_account_id)
            legs = self.store.transfer_legs(group)
            self.reload(preserve_selection=False)
            ids = [
                row.id for row in legs
                if row.account_id == self.account_id
            ]
            self._remember_last_transactions([row.id for row in legs])
            self._select_ids(ids)
            self._push_undo("new transfer", [], [row.id for row in legs])
            self._log_activity(
                f"New transfer: {transaction_detail(draft.payee, draft.amount, draft.memo)}"
            )
        else:
            new_id = self.store.add_transaction(draft)
            self._remember_last_transactions([new_id])
            self.reload(preserve_selection=False)
            self._select_ids([new_id])
            self._push_undo("new transaction", [], [new_id])
            kind = "New split transaction" if draft.splits else "New transaction"
            self._log_activity(
                f"{kind}: {transaction_detail(draft.payee, draft.amount, draft.memo)}"
            )
        self.changed.emit()
        QTimer.singleShot(0, self._focus_table)

    def inherit_transaction(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        source = selected[0]
        from ..models import TransactionDraft

        draft = TransactionDraft(
            date=date.today().isoformat(),
            account_id=source.account_id,
            payee=source.payee,
            category_id=source.category_id,
            amount=source.amount,
            memo=source.memo,
            cleared=True,
            reconciled=False,
            payment=source.payment,
            number=source.number,
            tags=source.tags,
            source=source.source,
            splits=list(source.splits),
        )
        dialog = self._dialog_for(draft, "Inherit Transaction")
        if dialog.exec() != TransactionDialog.DialogCode.Accepted:
            return
        new_draft = dialog.draft()
        if new_draft is None:
            return
        if new_draft.transfer_account_id is not None:
            group = self.store.add_transfer(new_draft, new_draft.transfer_account_id)
            legs = self.store.transfer_legs(group)
            self.reload(preserve_selection=False)
            ids = [
                row.id for row in legs
                if row.account_id == self.account_id
            ]
            self._remember_last_transactions([row.id for row in legs])
            self._select_ids(ids)
            self._push_undo("new transfer", [], [row.id for row in legs])
            self._log_activity(
                f"New transfer: {transaction_detail(new_draft.payee, new_draft.amount, new_draft.memo)}"
            )
        else:
            new_id = self.store.add_transaction(new_draft)
            self._remember_last_transactions([new_id])
            self.reload(preserve_selection=False)
            self._select_ids([new_id])
            self._push_undo("new transaction", [], [new_id])
            kind = (
                "Inherited split transaction"
                if new_draft.splits
                else "Inherited transaction"
            )
            self._log_activity(
                f"{kind}: {transaction_detail(new_draft.payee, new_draft.amount, new_draft.memo)}"
            )
        self.changed.emit()
        QTimer.singleShot(0, self._focus_table)

    def edit_transaction(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        if len(selected) > 1:
            self._bulk_edit_transactions(selected)
            return
        source = selected[0]
        from ..models import TransactionDraft

        transfer_id = source.transfer_id
        transfer_account_id = None
        edit_source = source
        if transfer_id:
            legs = self.store.transfer_legs(transfer_id)
            outgoing = next((r for r in legs if r.amount < 0), None)
            incoming = next((r for r in legs if r.amount > 0), None)
            if outgoing is not None and incoming is not None:
                edit_source = outgoing
                transfer_account_id = incoming.account_id

        draft = TransactionDraft(
            date=edit_source.date,
            account_id=edit_source.account_id,
            payee=edit_source.payee,
            category_id=edit_source.category_id,
            amount=edit_source.amount,
            memo=edit_source.memo,
            cleared=source.cleared,
            reconciled=source.reconciled,
            remind=source.remind,
            flagged=source.flagged,
            voided=source.voided,
            payment=edit_source.payment,
            number=edit_source.number,
            tags=edit_source.tags,
            source=edit_source.source,
            transfer_account_id=transfer_account_id,
            transfer_id=transfer_id,
            splits=list(source.splits) if not transfer_id else [],
        )
        dialog = self._dialog_for(draft, "Edit Transaction")
        if dialog.exec() != TransactionDialog.DialogCode.Accepted:
            return
        new_draft = dialog.draft()
        if new_draft is None:
            return

        before_ids = (
            [row.id for row in self.store.transfer_legs(transfer_id)]
            if transfer_id
            else [source.id]
        )
        before = self.store.snapshot_transactions(before_ids)
        splits_before = self.store.snapshot_splits(before_ids)

        if transfer_id:
            if new_draft.transfer_account_id is not None:
                self.store.update_transfer(
                    transfer_id, new_draft, new_draft.transfer_account_id
                )
                legs = self.store.transfer_legs(transfer_id)
                remove_ids = [row.id for row in legs]
                saved_ids = [
                    row.id
                    for row in legs
                    if row.account_id == self.account_id
                ]
            else:
                self.store.delete_transaction(source.id)
                new_id = self.store.add_transaction(new_draft)
                remove_ids = [new_id]
                saved_ids = [new_id]
        elif new_draft.transfer_account_id is not None:
            self.store.delete_transaction(source.id)
            group = self.store.add_transfer(
                new_draft, new_draft.transfer_account_id
            )
            legs = self.store.transfer_legs(group)
            remove_ids = [row.id for row in legs]
            saved_ids = [
                row.id for row in legs if row.account_id == self.account_id
            ]
        else:
            self.store.update_transaction(source.id, new_draft)
            remove_ids = [source.id]
            saved_ids = [source.id]
        self._push_undo(
            "transaction edit", before, remove_ids, splits_before
        )
        kind = (
            "Edited transfer"
            if transfer_id or new_draft.transfer_account_id is not None
            else ("Edited split transaction" if new_draft.splits else "Edited transaction")
        )
        self._log_activity(
            f"{kind}: {transaction_detail(new_draft.payee, new_draft.amount, new_draft.memo)}"
        )
        self._keep_selection_after_change(saved_ids)

    def _keep_selection_after_change(self, ids: list[int]) -> None:
        """Reload, let the main window refresh, then restore the selection."""
        self._remember_last_transactions(ids)
        self.reload(preserve_selection=False)
        self.changed.emit()
        self._select_ids(ids)
        QTimer.singleShot(
            0, lambda: self._finish_selection_after_change(ids)
        )

    def _clear_filters(self) -> None:
        for combo in (
            self.date_combo,
            self.last_import_combo,
            self.type_combo,
            self.status_combo,
        ):
            combo.blockSignals(True)
        self.date_combo.setCurrentIndex(0)
        self.last_import_combo.setCurrentIndex(0)
        self.type_combo.setCurrentIndex(0)
        self.status_combo.setCurrentIndex(0)
        for combo in (
            self.date_combo,
            self.last_import_combo,
            self.type_combo,
            self.status_combo,
        ):
            combo.blockSignals(False)
        self._custom_range = None
        self._previous_period = "All date"
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self._apply_filters([])

    def _finish_selection_after_change(self, ids: list[int]) -> None:
        if not ids:
            self._focus_table(select_first=False)
            return
        if self._select_ids(ids):
            self._focus_table(select_first=False)
            return

        # The editor can move a transaction to another account. Follow it
        # there instead of leaving the old ledger on the first row.
        for transaction_id in ids:
            row = self.store.transaction(transaction_id)
            if row is not None and row.account_id != self.account_id:
                self.revealRequested.emit(row.account_id, transaction_id)
                return

        # The transaction is still in this account but hidden by an active
        # filter. Keep the filter in place; the user chose it.
        self._focus_table(select_first=False)
        self._show_hint("Saved transaction is hidden by the active filters")

    def _bulk_edit_transactions(self, selected: list[TransactionRow]) -> None:
        editable = [
            row for row in selected if not row.transfer_id and not row.splits
        ]
        skipped = len(selected) - len(editable)
        if not editable:
            self._show_message(
                "Bulk edit",
                "The selected rows are transfers or split transactions. "
                "Edit them one at a time so their linked lines stay in sync.",
            )
            return

        dialog = BulkEditDialog(
            self.store,
            self.store.categories(),
            len(editable),
            self,
            rows=editable,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        changes = dialog.changes()
        if not changes:
            return

        ids = [row.id for row in editable]
        before = self.store.snapshot_transactions(ids)
        tags_mode = changes.pop("tags_mode", "set")
        if "tags" in changes and tags_mode == "add":
            extra = str(changes.pop("tags", "")).strip()
            if extra:
                for row in editable:
                    current = row.tags.strip()
                    merged = f"{current} {extra}".strip() if current else extra
                    self.store.update_transactions([row.id], tags=merged)
        if changes:
            self.store.update_transactions(ids, **changes)
        self._push_undo("bulk edit", before, ids)
        self._log_activity(f"Bulk edited {len(editable)} transaction(s)")
        if skipped:
            self._show_message(
                "Bulk edit",
                f"Updated {len(editable)} transactions.\n"
                f"Skipped {skipped} transfer or split row(s).",
            )
        self._keep_selection_after_change(ids)

    def delete_transaction(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        label = "this transaction" if len(selected) == 1 else f"{len(selected)} transactions"
        answer = QMessageBox.question(
            self,
            "Delete transaction?",
            f"Delete {label}? You can undo this with Ctrl+Z.",
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        affected_ids: set[int] = set()
        for row in selected:
            if row.transfer_id:
                affected_ids.update(
                    leg.id for leg in self.store.transfer_legs(row.transfer_id)
                )
            else:
                affected_ids.add(row.id)
        affected_ids.update(
            self.store.refund_related_ids(sorted(affected_ids))
        )
        before = self.store.snapshot_transactions(sorted(affected_ids))
        splits_before = self.store.snapshot_splits(sorted(affected_ids))
        for row in selected:
            self.store.delete_transaction(row.id)
        undo_label = (
            "delete transaction"
            if len(selected) == 1
            else f"delete {len(selected)} transactions"
        )
        self._push_undo(
            undo_label, before, sorted(affected_ids), splits_before
        )
        for row in selected:
            self._log_activity(
                "Deleted transaction: "
                f"{transaction_detail(row.payee, row.amount, row.memo)}"
            )
        self.reload(preserve_selection=False)
        self.changed.emit()
        QTimer.singleShot(0, self._focus_table)

    def _set_cleared(self, cleared: bool) -> None:
        ids = self._selected_ids()
        if not ids:
            return
        before = self.store.snapshot_transactions(ids)
        self.store.update_transaction_flags(
            ids, cleared=cleared, reconciled=False
        )
        self._push_undo("clear" if cleared else "unclear", before, ids)
        self._log_activity(
            f"{'Cleared' if cleared else 'Marked uncleared'} "
            f"{len(ids)} transaction(s)"
        )
        self._keep_selection_after_change(ids)

    def _set_reconciled(self, reconciled: bool) -> None:
        ids = self._selected_ids()
        if not ids:
            return
        before = self.store.snapshot_transactions(ids)
        if reconciled:
            self.store.update_transaction_flags(ids, cleared=True, reconciled=True)
        else:
            self.store.update_transaction_flags(ids, cleared=True, reconciled=False)
        self._push_undo("reconcile" if reconciled else "unreconcile", before, ids)
        self._log_activity(
            f"{'Reconciled' if reconciled else 'Unreconciled'} "
            f"{len(ids)} transaction(s)"
        )
        self._keep_selection_after_change(ids)

    def _toggle_remind(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        ids = [row.id for row in selected]
        before = self.store.snapshot_transactions(ids)
        target = not all(row.remind for row in selected)
        self.store.update_transaction_flags(ids, remind=target)
        self._push_undo("remind change", before, ids)
        self._log_activity(
            f"{'Set' if target else 'Cleared'} remind on {len(ids)} transaction(s)"
        )
        self._keep_selection_after_change(ids)

    def _toggle_flag(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        ids = [row.id for row in selected]
        before = self.store.snapshot_transactions(ids)
        target = not all(row.flagged for row in selected)
        self.store.update_transaction_flags(ids, flagged=target)
        self._push_undo("flag change", before, ids)
        self._log_activity(
            f"{'Flagged' if target else 'Unflagged'} {len(ids)} transaction(s)"
        )
        self._keep_selection_after_change(ids)

    def _toggle_void(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        ids = [row.id for row in selected]
        target = not all(row.voided for row in selected)
        affected = (
            self.store.refund_related_ids(ids) if target else set(ids)
        )
        before = self.store.snapshot_transactions(sorted(affected))
        self.store.update_transaction_flags(ids, voided=target)
        self._push_undo("void change", before, sorted(affected))
        self._log_activity(
            f"{'Voided' if target else 'Unvoided'} {len(ids)} transaction(s)"
        )
        self._keep_selection_after_change(ids)

    def _void_highlighted(self) -> None:
        live_ids = sorted(self._highlight_live_ids)
        voided_ids = sorted(self._highlight_voided_ids)
        if not live_ids and not voided_ids:
            return
        selected_ids = [
            row.id for row in self._selected_rows() if not row.voided
        ]
        if not live_ids and not selected_ids:
            return
        affected_ids = sorted(
            self.store.refund_related_ids(
                sorted(set(live_ids) | set(selected_ids))
            )
        )
        before = self.store.snapshot_transactions(affected_ids)
        self._suspend_highlight = True
        try:
            if live_ids:
                self.store.update_transaction_flags(live_ids, voided=True)
            if selected_ids:
                self.store.update_transaction_flags(
                    selected_ids, cleared=True, reconciled=True
                )
            self._push_undo(
                "void highlighted" if live_ids else "reconcile selected",
                before,
                affected_ids,
            )
            if live_ids:
                detail = (
                    f"Voided {len(live_ids)} highlighted row(s) and "
                    f"reconciled {len(selected_ids)} selected row(s)"
                )
                if voided_ids:
                    detail += (
                        f"; {len(voided_ids)} matching row(s) already voided"
                    )
            else:
                detail = (
                    f"Reconciled {len(selected_ids)} selected row(s) "
                    f"using {len(voided_ids)} already-voided match(es)"
                )
            self._log_activity(detail)
            self._keep_selection_after_change(selected_ids)
        finally:
            self._suspend_highlight = False
        self._highlight_ids = set()
        self._highlight_live_ids = set()
        self._highlight_voided_ids = set()
        self.delegate.highlight_ids = set()
        self.table.viewport().update()
        self.act_void_highlighted.setEnabled(False)
        self.act_void_highlighted.setText(
            "Void Highlighted & Reconcile Selected"
        )

    # ------------------------------------------------------------------ rules
    @staticmethod
    def _rule_eligible(rows: list[TransactionRow]) -> list[TransactionRow]:
        return [
            row
            for row in rows
            if not row.is_split_child and not row.transfer_id and not row.splits
        ]

    def _apply_rules_to_rows(
        self, source_rows: list[TransactionRow], scope: str
    ) -> None:
        eligible = self._rule_eligible(source_rows)
        skipped = len(source_rows) - len(eligible)
        if not eligible:
            self._show_message(
                "Apply rules",
                "No eligible transactions. Transfer legs, split transactions "
                "and their child rows are not changed by the ledger rule action.",
            )
            return
        if not any(rule.enabled for rule in self.store.rules()):
            self._show_message(
                "Apply rules",
                "There are no enabled assignment rules. Create or enable rules "
                "in Manage → Rules….",
            )
            return

        message = (
            f"Apply assignment rules to {len(eligible)} {scope}?"
        )
        if skipped:
            message += (
                f"\n\n{skipped} transfer or split transaction(s) will be skipped."
            )
        answer = QMessageBox.question(
            self,
            "Apply rules",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        selected_ids = self._selected_ids()
        ids = [row.id for row in eligible]
        before = self.store.snapshot_transactions(ids)
        splits_before = self.store.snapshot_splits(ids)
        try:
            changed_ids = self.store.apply_rules_to_transactions(ids)
        except Exception as exc:
            self.store.restore_transactions(before, ids, splits_before)
            QMessageBox.warning(self, "Apply rules failed", str(exc))
            return
        if not changed_ids:
            self._show_hint("Rules made no changes")
            return

        self._push_undo("apply rules", before, ids, splits_before)
        self._log_activity(
            f"Applied rules to {len(changed_ids)} transaction(s)"
        )
        count = len(changed_ids)
        noun = "transaction" if count == 1 else "transactions"
        self._keep_selection_after_change(selected_ids)
        QMessageBox.information(
            self,
            "Apply rules",
            f"Rules applied. {count} {noun} modified.",
        )

    def apply_rules_to_selected(self) -> None:
        self._apply_rules_to_rows(
            self._selected_rows(), "selected transaction(s)"
        )

    def apply_rules_to_all(self) -> None:
        parents = [row for row in self.all_rows if not row.is_split_child]
        self._apply_rules_to_rows(
            parents, "transaction(s) in this account"
        )

    def create_template_from_transaction(self) -> None:
        """Create a saved template from exactly one selected transaction."""
        selected = self._selected_rows()
        if len(selected) != 1:
            return
        dialog = TemplateFromTransactionDialog(
            self.store, selected[0], self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        template = dialog.template()
        if template is None:
            return
        try:
            self.store.add_template(template)
        except Exception as exc:
            QMessageBox.warning(
                self, "Could not create template", str(exc)
            )
            return
        self._log_activity(
            f"Created template from transaction: {template.name}"
        )
        self.show_toast(f"Template saved: {template.name}")

    def apply_template_to_selected(self) -> None:
        """Apply a template to the selected transactions."""
        selected = self._selected_rows()
        eligible = self._rule_eligible(selected)
        skipped = len(selected) - len(eligible)
        if not eligible:
            self._show_message(
                "Apply template",
                "No eligible transactions. Transfer legs, split transactions "
                "and their child rows cannot be changed by the ledger action.",
            )
            return

        dialog = TemplatesDialog(self.store, self, count=len(eligible))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        template = dialog.template_values()
        if template is None:
            return

        selected_ids = self._selected_ids()
        ids = [row.id for row in eligible]
        before = self.store.snapshot_transactions(ids)
        splits_before = self.store.snapshot_splits(ids)
        try:
            changed_ids = self.store.apply_template_to_transactions(
                ids, template
            )
        except Exception as exc:
            self.store.restore_transactions(before, ids, splits_before)
            QMessageBox.warning(self, "Apply template failed", str(exc))
            return
        if not changed_ids:
            hint = "Template made no changes"
            if skipped:
                hint += f" · {skipped} skipped"
            self._show_hint(hint)
            return

        self._push_undo("apply template", before, ids, splits_before)
        self._log_activity(
            f"Applied template “{template.name}” to "
            f"{len(changed_ids)} transaction(s)"
        )
        self._keep_selection_after_change(selected_ids)
        hint = f"Template applied · {len(changed_ids)} changed"
        if skipped:
            hint += f" · {skipped} skipped"
        self._show_hint(hint)

    def _log_activity(self, message: str) -> None:
        self._action_history.append((datetime.now(), message))
        self.activity.emit(message)

    def show_action_history(self) -> None:
        """Open the read-only list of actions performed in this window."""
        dialog = LedgerActionHistoryDialog(
            list(self._action_history), self
        )
        dialog.exec()

    def show_probable_duplicates(self) -> None:
        """Open the read-only list of probable duplicate transactions."""
        dialog = ProbableDuplicatesDialog(
            probable_duplicate_groups(self.all_rows), self, ledger=self
        )
        dialog.exec()

    # ------------------------------------------------------------------- undo
    def _push_undo(
        self,
        label: str,
        before: list[dict],
        remove_ids: list[int],
        splits_before: list[dict] | None = None,
    ) -> None:
        self._undo_stack.append(
            _UndoEntry(
                label=label,
                before=before,
                remove_ids=[int(transaction_id) for transaction_id in remove_ids],
                splits_before=list(splits_before or []),
            )
        )
        if len(self._undo_stack) > UNDO_LIMIT:
            del self._undo_stack[0]
        self._update_undo_action()
        if not self._highlight_ids and hasattr(self, "keyboard_hint"):
            self.keyboard_hint.setText("↑↓ move · Enter open · Ctrl+Z undo")
            self.keyboard_hint.setStyleSheet(f"color:{C.MUTED_DARK};")

    def _update_undo_action(self) -> None:
        if self._undo_stack:
            self.act_undo.setText(f"Undo {self._undo_stack[-1].label}")
            self.act_undo.setEnabled(True)
        else:
            self.act_undo.setText("Undo")
            self.act_undo.setEnabled(False)

    def undo(self) -> None:
        focus = QApplication.focusWidget()
        if isinstance(focus, QLineEdit):
            focus.undo()
            return
        if not self._undo_stack:
            return
        entry = self._undo_stack.pop()
        try:
            self.store.restore_transactions(
                entry.before, entry.remove_ids, entry.splits_before
            )
        except Exception as exc:
            self._undo_stack.append(entry)
            self._show_message("Undo failed", str(exc))
            self._update_undo_action()
            return
        self._log_activity(f"Undid {entry.label}")
        self.reload()
        self.changed.emit()
        self._update_undo_action()
        QTimer.singleShot(0, self._focus_table)

    def _select_ids(self, ids: list[int]) -> bool:
        self._restore_selection(ids)
        found = False
        selection = self.table.selectionModel()
        if selection is not None:
            for index, row in enumerate(self.model.rows):
                if row.id in ids:
                    found = True
                    model_index = self.model.index(index, PAYEE)
                    selection.setCurrentIndex(
                        model_index,
                        QItemSelectionModel.SelectionFlag.NoUpdate,
                    )
                    self.table.scrollTo(model_index)
                    break
        self._selection_changed()
        return found

    # ------------------------------------------------------------- clipboard
    def _show_hint(self, text: str) -> None:
        self.keyboard_hint.setText(text)
        self.keyboard_hint.setStyleSheet(f"color:{C.MUTED};")

    def _copy_draft(
        self, row: TransactionRow | TransactionDraft, account_id: int
    ) -> TransactionDraft:
        return TransactionDraft(
            date=row.date,
            account_id=account_id,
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
            source=row.source,
            splits=[
                SplitDraft(
                    id=0,
                    category_id=split.category_id,
                    amount=split.amount,
                    memo=split.memo,
                    tags=split.tags,
                    category_name=split.category_name,
                    category_color=split.category_color,
                    category_kind=split.category_kind,
                )
                for split in row.splits
            ],
        )

    def copy_transactions(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        copied: list[TransactionDraft] = []
        skipped = 0
        for row in selected:
            if row.transfer_id:
                skipped += 1
                continue
            copied.append(self._copy_draft(row, self.account_id))
        if not copied:
            self._show_hint(
                "Transfers cannot be copied — edit the transfer instead"
            )
            return
        _COPIED_TRANSACTIONS[:] = copied
        self._log_activity(f"Copied {len(copied)} transaction(s)")
        if skipped:
            self._show_hint(
                f"Copied {len(copied)} · skipped {skipped} transfer row(s)"
            )
        else:
            self._show_hint(
                f"Copied {len(copied)} transaction(s) — Ctrl+Shift+V to paste"
            )

    def copy_memos(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        memos = [row.memo.strip() for row in selected if row.memo.strip()]
        if not memos:
            self._show_hint("No memo on the selected transaction(s)")
            return
        QApplication.clipboard().setText("\n".join(memos))
        self._log_activity("Copied transaction memo")
        self._show_hint("Memo copied to clipboard")

    def copy_amounts(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        amounts = [
            f"{-row.amount if self.credit_card else row.amount:,.2f}"
            for row in selected
        ]
        QApplication.clipboard().setText("\n".join(amounts))
        self._log_activity("Copied transaction amount")
        self._show_hint("Amount copied to clipboard")

    def copy_transaction_ids(self) -> None:
        """Copy the unique database ID number of each selected transaction."""
        selected = self._selected_rows()
        if not selected:
            return
        ids = [str(row.id) for row in selected]
        QApplication.clipboard().setText("\n".join(ids))
        self._log_activity("Copied transaction ID")
        if len(ids) == 1:
            self._show_hint(f"Transaction ID {ids[0]} copied to clipboard")
        else:
            self._show_hint(
                f"{len(ids)} transaction IDs copied to clipboard"
            )

    def _move_selected_transaction(self, direction: int) -> None:
        """Move selected same-day ledger row(s) up (-1) or down (+1)."""
        selected = self._selected_rows()
        if not selected:
            return
        if self._sort_column != DATE:
            self._show_hint("Sort by Date to move transactions within a day")
            return
        if len({row.date for row in selected}) != 1:
            self._show_hint("Select transactions from the same day to move them")
            return
        day = selected[0].date
        day_rows = sorted(
            (
                row
                for row in self.all_rows
                if not row.is_split_child and row.date == day
            ),
            key=lambda row: (row.sort_order, row.id),
        )
        if len(day_rows) < 2:
            self._show_hint("No other transaction on this day")
            return
        canonical_ids = [row.id for row in day_rows]
        display_ids = list(canonical_ids)
        descending = self._sort_order == Qt.SortOrder.DescendingOrder
        if descending:
            display_ids.reverse()
        selected_ids = [row.id for row in selected if row.id in canonical_ids]
        selected_set = set(selected_ids)
        positions = [
            index
            for index, transaction_id in enumerate(display_ids)
            if transaction_id in selected_set
        ]
        if not positions:
            return
        start = positions[0]
        end = positions[-1] + 1
        if positions != list(range(start, end)):
            self._show_hint(
                "Select consecutive transactions to move them together"
            )
            return
        block = display_ids[start:end]
        if direction < 0:
            if start == 0:
                self._show_hint("Already first for this day")
                return
            new_display = (
                display_ids[: start - 1]
                + block
                + [display_ids[start - 1]]
                + display_ids[end:]
            )
            verb = "up"
        else:
            if end >= len(display_ids):
                self._show_hint("Already last for this day")
                return
            new_display = (
                display_ids[:start]
                + [display_ids[end]]
                + block
                + display_ids[end + 1 :]
            )
            verb = "down"
        canonical = list(reversed(new_display)) if descending else new_display
        self.store.reorder_transactions(canonical)
        self._log_activity(
            f"Moved {len(block)} transaction(s) {verb}"
        )
        self.reload()
        current = self.table.currentIndex()
        if current.isValid():
            self.table.scrollTo(current)
        self._show_hint(
            f"Moved {len(block)} transaction(s) {verb} within {day}"
        )

    def _choose_refund_purchase(
        self, refunds: list[TransactionRow]
    ) -> TransactionRow | None:
        candidates = self.store.refund_candidates(
            [row.id for row in refunds]
        )
        if not candidates:
            self._show_hint("No matching purchase found for this refund")
            return None
        labels = [
            f"{row.date} · {row.account_name} · "
            f"{row.payee or '(no payee)'} · {money(row.amount)} · "
            f"{row.memo}".strip()
            for row in candidates
        ]
        choice, accepted = QInputDialog.getItem(
            self,
            "Link Refund",
            "Choose the original purchase:",
            labels,
            0,
            False,
        )
        if not accepted:
            return None
        try:
            index = labels.index(choice)
        except ValueError:
            return None
        return candidates[index]

    def link_refund(self) -> None:
        selected = self._selected_rows()
        if not selected:
            return
        if any(row.transfer_id for row in selected):
            self._show_hint("Transfers cannot be linked as refunds")
            return
        positive = [row for row in selected if row.amount > 0]
        negative = [row for row in selected if row.amount < 0]
        if positive and len(negative) == 1 and (
            len(positive) + 1 == len(selected)
        ):
            purchase = negative[0]
            refunds = positive
        elif positive and not negative and len(positive) == len(selected):
            purchase = self._choose_refund_purchase(positive)
            if purchase is None:
                return
            refunds = positive
        else:
            self._show_hint(
                "Select a purchase plus its refund(s), or select refund(s) "
                "to choose a purchase"
            )
            return
        ids = [purchase.id, *[row.id for row in refunds]]
        before = self.store.snapshot_transactions(sorted(set(ids)))
        try:
            self.store.link_refund(
                purchase.id, [row.id for row in refunds]
            )
        except ValueError as exc:
            self._show_message("Link refund", str(exc))
            return
        self._push_undo("link refund", before, sorted(set(ids)))
        self._log_activity(
            f"Linked {len(refunds)} refund(s) to "
            f"{purchase.payee or 'purchase'}"
        )
        self._keep_selection_after_change(ids)
        self._show_hint(
            f"Linked {len(refunds)} refund(s) to "
            f"{purchase.payee or 'purchase'}"
        )

    def unlink_refund(self) -> None:
        ids = self._selected_ids()
        if not ids:
            return
        related = self.store.refund_related_ids(ids)
        before = self.store.snapshot_transactions(sorted(related))
        count = self.store.unlink_refunds(ids)
        if count == 0:
            self._show_hint("No linked refunds on the selected transaction(s)")
            return
        self._push_undo(
            "unlink refund", before, sorted(related)
        )
        self._log_activity(f"Unlinked {count} refund link(s)")
        self._keep_selection_after_change(ids)
        self._show_hint(f"Unlinked {count} refund link(s)")

    def open_linked_transaction(self) -> None:
        selected = self._selected_rows()
        if len(selected) != 1:
            return
        row = selected[0]
        target_id: int | None = None
        if row.refund_of_id is not None:
            target_id = row.refund_of_id
        elif row.refund_count:
            children = self.store.refund_child_ids(row.id)
            if children:
                target_id = children[0]
        if target_id is None:
            return
        target = self.store.transaction(target_id)
        if target is None:
            self._show_hint("Linked transaction no longer exists")
            return
        if target.account_id == self.account_id:
            self._select_ids([target.id])
            self._focus_table(select_first=False)
        else:
            self.revealRequested.emit(target.account_id, target.id)

    def paste_transactions(self) -> None:
        if not _COPIED_TRANSACTIONS:
            self._show_hint("No copied transaction — press Ctrl+C first")
            return
        new_ids: list[int] = []
        try:
            for source in _COPIED_TRANSACTIONS:
                draft = self._copy_draft(source, self.account_id)
                new_ids.append(
                    self.store.add_transaction(draft, apply_rules=False)
                )
        except Exception as exc:  # pragma: no cover - database failure path
            QMessageBox.warning(self, "Paste failed", str(exc))
            return
        self._log_activity(
            f"Pasted {len(new_ids)} transaction(s) into this account"
        )
        self._keep_selection_after_change(new_ids)
        self._show_hint(f"Pasted {len(new_ids)} transaction(s)")

    def match_document(self, source_key: str) -> None:
        """Match one imported document against this ledger account."""
        if self.account is None:
            return
        document = load_statement_document(self, self.account, source_key)
        if document is None:
            return
        dialog = StatementMatchDialog(
            self.store, self.account, document, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        matches = dialog.selected_matches()
        ids = list(
            dict.fromkeys(
                match.ledger.id
                for match in matches
                if match.ledger is not None
            )
        )
        if not ids:
            return
        before = self.store.snapshot_transactions(ids)
        reconciled = dialog.mark_reconciled()
        self.store.update_transaction_flags(
            ids,
            cleared=True,
            reconciled=True if reconciled else None,
        )
        self._push_undo("match statement", before, ids)
        self._log_activity(
            f"Matched {len(ids)} transaction(s) to {document.source} "
            f"document · marked {'reconciled' if reconciled else 'cleared'}"
        )
        self.reload()
        self.changed.emit()
        self.show_toast(f"Matched {len(ids)} transaction(s)")

    def import_csv(self) -> None:
        path = choose_file(
            self,
            "Import transactions",
            Path.home(),
            "CSV files (*.csv);;All files (*)",
            key="import.csv",
        )
        if path is None:
            return
        try:
            dialog = CsvImportDialog(
                self.store,
                self.store.accounts(),
                path,
                self.account_id,
                self,
                source="CSV",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            backup_path = self.store.backup_before_import(path.name)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Import cancelled",
                "The import was not started because the pre-import backup "
                f"could not be written.\n\n{exc}",
            )
            return
        max_before = self.store.max_transaction_id()
        try:
            added, skipped, duplicates = self.store.import_csv(
                path,
                account_id=dialog.account_id(),
                memo_as_payee=dialog.memo_as_payee(),
                mapping=dialog.current_mapping(),
                skip_rows=dialog.skip_row_indexes(),
                apply_rules=dialog.apply_rules(),
                source="CSV",
            )
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Import failed",
                f"{exc}\n\nA full backup from before the import is here:\n"
                f"{backup_path}",
            )
            return
        new_ids = self.store.transaction_ids_after(max_before)
        if new_ids:
            self._push_undo("CSV import", [], new_ids)
        # Ledger imports are reverted with Ctrl+Z in this window. Do not leave
        # the main window's global "last import" pointing at an older import.
        self.store.clear_last_import()
        self._log_activity(
            f"Imported {added} transactions from {Path(path).name}"
        )
        self.reload()
        self.changed.emit()
        self.recentImport.emit([int(transaction_id) for transaction_id in new_ids])
        self._show_message(
            "Import finished",
            f"Imported {added} transactions."
            + (f"\nSkipped {duplicates} duplicate(s)." if duplicates else "")
            + (
                f"\nSkipped {skipped} rows that could not be parsed."
                if skipped
                else ""
            ),
        )

    def export_csv(self) -> None:
        path = save_file(
            self,
            "Export transactions",
            "contapy-export.csv",
            "CSV files (*.csv)",
            default_suffix=".csv",
            key="export.csv",
        )
        if path is None:
            return
        count = self.store.export_csv(path)
        self._show_message("Export finished", f"Exported {count} transactions.")

    @staticmethod
    def _show_message(title: str, text: str) -> None:
        box = QMessageBox()
        box.setWindowTitle(title)
        box.setText(text)
        box.exec()
