"""Choose an import document and match it against one account's ledger."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..airbnb import transform as transform_airbnb
from ..banamex import transform as transform_banamex
from ..booking import transform as transform_booking
from ..csv_io import combine_csv_documents, read_csv_plan
from ..db import DataStore
from ..mercadopago import (
    is_csv_export as is_mercadopago_csv,
    transform as transform_mercadopago,
    transform_csv as transform_mercadopago_csv,
    transform_html as transform_mercadopago_html,
)
from ..models import Account, TransactionRow
from ..money import money
from ..nubank import transform as transform_nubank
from ..portal import choose_file, choose_files
from ..statement_match import (
    StatementMatch,
    StatementRow,
    match_statement_rows,
    statement_rows_from_plan,
    statement_rows_in_range,
)
from ..theme import C, font

MATCH_SOURCES = (
    ("csv", "CSV…"),
    ("airbnb", "Airbnb…"),
    ("booking", "Booking…"),
    ("banamex", "Banamex…"),
    ("nubank", "Nubank…"),
    ("mercadopago", "Mercado Pago…"),
)

_SOURCE_LABELS = {
    "csv": "CSV",
    "airbnb": "Airbnb",
    "booking": "Booking",
    "banamex": "Banamex",
    "nubank": "Nubank",
    "mercadopago": "Mercado Pago",
}

_DATE_PADDING = timedelta(days=7)


@dataclass(frozen=True, slots=True)
class StatementDocument:
    source: str
    documents: list[Path]
    rows: list[StatementRow]


def _document_label(documents: list[Path], source: str) -> str:
    if len(documents) == 1:
        return documents[0].name
    if len(documents) <= 3:
        return " + ".join(document.name for document in documents)
    return f"{len(documents)} {source} documents"


def _combined_plan(converted: list[Path], folder: Path) -> Path:
    if len(converted) == 1:
        return converted[0]
    target = folder / "combined.csv"
    combine_csv_documents(converted, target)
    return target


def _matches_credit_card_source(source: str) -> bool:
    return source in {"nubank", "mercadopago"}


def load_statement_document(
    parent: QWidget | None, account: Account, source_key: str
) -> StatementDocument | None:
    """Choose one document and turn it into standard statement rows.

    Uses the same converters and CSV field names as the import workflow, but
    never calls ``DataStore.import_csv()``.
    """
    source_key = source_key.strip().lower()
    source = _SOURCE_LABELS.get(source_key)
    if source is None:
        return None
    documents: list[Path] = []
    try:
        with tempfile.TemporaryDirectory(prefix=f"contapy-match-{source_key}-") as raw:
            folder = Path(raw)
            converted: list[Path] = []
            if source_key == "csv":
                documents = choose_files(
                    parent,
                    "Match CSV document",
                    Path.home(),
                    "CSV files (*.csv);;All files (*)",
                    key="import.csv",
                )
                converted = list(documents)
            elif source_key == "airbnb":
                documents = choose_files(
                    parent,
                    "Match Airbnb export",
                    Path.home(),
                    "Airbnb exports (*.csv);;All files (*)",
                    key="import.airbnb",
                )
                for index, document in enumerate(documents):
                    target = folder / f"{index}_{document.stem}_airbnb.csv"
                    transform_airbnb(document, target)
                    converted.append(target)
            elif source_key == "booking":
                payout = choose_file(
                    parent,
                    "Match Booking payouts",
                    Path.home(),
                    "Booking exports (*.csv);;All files (*)",
                    key="import.booking.payouts",
                )
                if payout is None:
                    return None
                sabee = choose_file(
                    parent,
                    "Match Booking Sabee reservations",
                    Path.home(),
                    "Sabee exports (*.csv);;All files (*)",
                    key="import.booking.sabee",
                )
                if sabee is None:
                    return None
                documents = [payout, sabee]
                target = folder / f"{payout.stem}_booking.csv"
                transform_booking(payout, sabee, target)
                converted = [target]
            elif source_key == "banamex":
                documents = choose_files(
                    parent,
                    "Match Banamex statements",
                    Path.home(),
                    "Banamex statements (*.html *.htm);;All files (*)",
                    key="import.banamex",
                )
                for index, document in enumerate(documents):
                    target = folder / f"{index}_{document.stem}_banamex.csv"
                    transform_banamex(document, target)
                    converted.append(target)
            elif source_key == "nubank":
                documents = choose_files(
                    parent,
                    "Match Nubank statements",
                    Path.home(),
                    "Nubank statements (*.pdf);;All files (*)",
                    key="import.nubank",
                )
                for index, document in enumerate(documents):
                    target = folder / f"{index}_{document.stem}_nubank.csv"
                    transform_nubank(document, target)
                    converted.append(target)
            elif source_key == "mercadopago":
                documents = choose_files(
                    parent,
                    "Match Mercado Pago documents",
                    Path.home(),
                    "Mercado Pago documents (*.pdf *.csv *.html *.htm);;"
                    "All files (*)",
                    key="import.mercadopago",
                )
                for index, document in enumerate(documents):
                    target = folder / f"{index}_{document.stem}_mercadopago.csv"
                    if document.suffix.lower() in (".html", ".htm"):
                        transform_mercadopago_html(document, target)
                    elif is_mercadopago_csv(document):
                        transform_mercadopago_csv(document, target)
                    else:
                        transform_mercadopago(document, target)
                    converted.append(target)

            if not documents:
                return None
            plan_path = _combined_plan(converted, folder)
            plan = read_csv_plan(plan_path)
            if plan.missing_required:
                raise ValueError(
                    "This document does not contain readable Date, Amount and "
                    "Memo columns."
                )
            html_documents = any(
                document.suffix.lower() in (".html", ".htm")
                for document in documents
            )
            invert = (
                _matches_credit_card_source(source_key)
                and account.kind == "Credit card"
                and not html_documents
            )
            rows = statement_rows_from_plan(plan, invert_credit_card=invert)
            if not rows:
                raise ValueError("No readable transactions were found.")
            return StatementDocument(
                source=source,
                documents=list(documents),
                rows=rows,
            )
    except Exception as exc:  # pragma: no cover - shown to the user
        QMessageBox.warning(
            parent,
            "Could not read document",
            f"{_document_label(documents, source)}\n\n{exc}",
        )
        return None


def _ledger_status(row: TransactionRow) -> str:
    parts: list[str] = []
    if row.reconciled:
        parts.append("Reconciled")
    elif row.cleared:
        parts.append("Cleared")
    else:
        parts.append("Uncleared")
    if row.remind:
        parts.append("Remind")
    if row.flagged:
        parts.append("Flagged")
    return " · ".join(parts)


def _entry_text(payee: str, memo: str) -> str:
    payee = payee.strip()
    memo = memo.strip()
    if payee and memo:
        return f"{payee} · {memo}"
    return payee or memo or "(blank)"


class StatementMatchDialog(QDialog):
    """Review one-to-one document ↔ ledger matches before applying them."""

    def __init__(
        self,
        store: DataStore,
        account: Account,
        statement: StatementDocument,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.account = account
        self.statement = statement
        self._matches: list[StatementMatch] = []
        self._updating = False

        self.setWindowTitle(f"Match document — {account.name}")
        self.setModal(True)
        self.setMinimumSize(1100, 620)
        self.resize(1260, 760)
        self.setStyleSheet(f"QDialog {{ background:{C.BG}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        heading = QLabel("Match document to ledger")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        subtitle = QLabel(
            f"{self.account.name} · {statement.source} · "
            f"{_document_label(statement.documents, statement.source)} · "
            "review only until Apply matches"
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        dates = QHBoxLayout()
        dates.setSpacing(8)
        dates.addWidget(QLabel("Ledger date range"))
        known_dates: list[date] = []
        for row in statement.rows:
            try:
                known_dates.append(date.fromisoformat(row.date))
            except (TypeError, ValueError):
                continue
        if known_dates:
            first = min(known_dates) - _DATE_PADDING
            last = max(known_dates) + _DATE_PADDING
        else:
            first = last = date.today()
        self.start_edit = QDateEdit(QDate(first.year, first.month, first.day))
        self.end_edit = QDateEdit(QDate(last.year, last.month, last.day))
        for editor in (self.start_edit, self.end_edit):
            editor.setCalendarPopup(True)
            editor.setDisplayFormat("yyyy-MM-dd")
            editor.setFixedWidth(195)
        dates.addWidget(self.start_edit)
        dates.addWidget(QLabel("to"))
        dates.addWidget(self.end_edit)
        dates.addStretch(1)
        self.reconcile_check = QCheckBox(
            "Also mark matches as reconciled"
        )
        dates.addWidget(self.reconcile_check)
        root.addLayout(dates)

        self.table = QTableWidget(0, 11)
        self.table.setHorizontalHeaderLabels(
            [
                "Match",
                "Stmt date",
                "Stmt amount",
                "Statement",
                "Ledger date",
                "Ledger amount",
                "Ledger",
                "Status",
                "Δ amount",
                "Δ days",
                "Reason",
            ]
        )
        self.table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )
        self.table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setFont(font(12, 400))
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(0, 58)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 96)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(2, 108)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(3, 150)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(4, 96)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(5, 108)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(6, 150)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(7, 100)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(8, 92)
        header.setSectionResizeMode(9, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(9, 72)
        header.setSectionResizeMode(10, QHeaderView.ResizeMode.Stretch)
        self.table.itemChanged.connect(self._item_changed)
        root.addWidget(self.table, 1)

        self.summary = QLabel("")
        self.summary.setFont(font(11, 400))
        self.summary.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(self.summary)

        note = QLabel(
            "Checked matches are marked cleared. Ticking the option above "
            "also marks them reconciled. No transactions are created or "
            "deleted."
        )
        note.setWordWrap(True)
        note.setFont(font(11, 400))
        note.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(note)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        self.apply_button = buttons.addButton(
            "Apply matches", QDialogButtonBox.ButtonRole.AcceptRole
        )
        for button in (cancel, self.apply_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAutoDefault(False)
        self.apply_button.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self._apply)
        root.addWidget(buttons)

        self.start_edit.dateChanged.connect(
            lambda _value: self._refresh_matches()
        )
        self.end_edit.dateChanged.connect(
            lambda _value: self._refresh_matches()
        )
        self._refresh_matches()

    def _range(self) -> tuple[date, date]:
        start = self.start_edit.date()
        end = self.end_edit.date()
        return (
            date(start.year(), start.month(), start.day()),
            date(end.year(), end.month(), end.day()),
        )

    def _refresh_matches(self) -> None:
        if self._updating:
            return
        start, end = self._range()
        if start > end:
            self._matches = []
            self.table.setRowCount(0)
            self.summary.setText("The start date must be on or before the end date.")
            self.apply_button.setEnabled(False)
            return
        selected = statement_rows_in_range(self.statement.rows, start, end)
        ledger_rows: list[TransactionRow] = []
        for row in self.store.ledger_rows(self.account.id):
            if row.is_split_child or row.voided:
                continue
            try:
                row_day = date.fromisoformat(row.date)
            except (TypeError, ValueError):
                continue
            if start <= row_day <= end:
                ledger_rows.append(row)
        self._matches = match_statement_rows(selected, ledger_rows)
        self._populate()

    def _populate(self) -> None:
        self._updating = True
        try:
            self.table.setRowCount(len(self._matches))
            for index, match in enumerate(self._matches):
                statement = match.statement
                ledger = match.ledger
                check = QTableWidgetItem()
                if ledger is None:
                    check.setFlags(Qt.ItemFlag.NoItemFlags)
                    check.setCheckState(Qt.CheckState.Unchecked)
                else:
                    check.setFlags(
                        Qt.ItemFlag.ItemIsEnabled
                        | Qt.ItemFlag.ItemIsUserCheckable
                    )
                    check.setCheckState(Qt.CheckState.Checked)
                check.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(index, 0, check)

                values = (
                    (1, statement.date),
                    (2, money(statement.amount)),
                    (3, _entry_text(statement.payee, statement.memo)),
                    (4, ledger.date if ledger is not None else "—"),
                    (5, money(ledger.amount) if ledger is not None else "—"),
                    (
                        6,
                        _entry_text(ledger.payee, ledger.memo)
                        if ledger is not None
                        else "—",
                    ),
                    (7, _ledger_status(ledger) if ledger is not None else "—"),
                    (
                        8,
                        money(match.amount_delta)
                        if ledger is not None
                        else "—",
                    ),
                    (9, str(match.days_delta) if ledger is not None else "—"),
                    (10, match.reason),
                )
                for column, text in values:
                    item = QTableWidgetItem(text)
                    if column in (2, 5, 8):
                        item.setTextAlignment(
                            Qt.AlignmentFlag.AlignRight
                            | Qt.AlignmentFlag.AlignVCenter
                        )
                    if column in (3, 6, 10):
                        item.setToolTip(text)
                    if ledger is None:
                        item.setForeground(QBrush(QColor(C.MUTED)))
                    self.table.setItem(index, column, item)
                if ledger is None:
                    for column in range(1, 11):
                        item = self.table.item(index, column)
                        if item is not None:
                            item.setForeground(QBrush(QColor(C.MUTED)))
        finally:
            self._updating = False
        self._update_summary()

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if not self._updating and item.column() == 0:
            self._update_summary()

    def _selected_matches(self) -> list[StatementMatch]:
        selected: list[StatementMatch] = []
        for index, match in enumerate(self._matches):
            item = self.table.item(index, 0)
            if (
                match.ledger is not None
                and item is not None
                and item.checkState() == Qt.CheckState.Checked
            ):
                selected.append(match)
        return selected

    def _update_summary(self) -> None:
        matched = sum(1 for match in self._matches if match.ledger is not None)
        selected = len(self._selected_matches())
        unmatched = len(self._matches) - matched
        self.summary.setText(
            f"{matched} matched · {selected} selected · "
            f"{unmatched} statement row(s) unmatched"
        )
        self.apply_button.setEnabled(selected > 0)

    def selected_matches(self) -> list[StatementMatch]:
        return self._selected_matches()

    def mark_reconciled(self) -> bool:
        return self.reconcile_check.isChecked()

    def _apply(self) -> None:
        if self._selected_matches():
            self.accept()
