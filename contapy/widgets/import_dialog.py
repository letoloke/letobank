"""CSV import dialog with editable, remembered header mappings."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..csv_io import (
    CsvPlan,
    parse_amount,
    parse_date,
    read_csv_plan,
    status_is_pending,
    statuses_from_row,
)
from ..dates import format_date
from ..db import (
    IMPORT_AMOUNT_TOLERANCE,
    DataStore,
    duplicate_memos_match,
    import_amount_key,
    import_fingerprint,
    is_small_duplicate_amount,
)
from ..models import Account, TransactionDraft
from ..money import money
from ..theme import C, font, radius


class _SortItem(QTableWidgetItem):
    """Table item that sorts by an explicit key instead of its display text."""

    def __init__(self, text: str, sort_key):
        super().__init__(text)
        self._sort_key = sort_key

    def __lt__(self, other) -> bool:
        if isinstance(other, _SortItem):
            return self._sort_key < other._sort_key
        return super().__lt__(other)


class _ExistingDuplicateIndex:
    """Match each incoming row to at most one existing ledger row."""

    def __init__(self, rows: list[tuple[int, str, float, str, str]]):
        self.rows = list(rows)
        self.used: set[int] = set()
        self.exact: dict[object, list[int]] = {}
        self.by_key: dict[object, list[int]] = {}
        self.by_day: dict[tuple[int, str], list[int]] = {}
        self.by_small: dict[int, list[int]] = {}
        self.by_account_amount: dict[tuple[int, float], list[int]] = {}
        for row_id, (account_id, date_text, amount, memo, payee) in enumerate(
            self.rows
        ):
            self.exact.setdefault(
                import_fingerprint(account_id, date_text, amount, memo, payee),
                [],
            ).append(row_id)
            key = import_amount_key(account_id, amount, memo, payee)
            self.by_key.setdefault(key, []).append(row_id)
            self.by_day.setdefault((account_id, date_text), []).append(row_id)
            if is_small_duplicate_amount(amount):
                self.by_small.setdefault(account_id, []).append(row_id)
            self.by_account_amount.setdefault(
                (account_id, round(amount, 2)), []
            ).append(row_id)

    def _take(self, candidates, predicate) -> bool:
        for row_id in candidates or ():
            if row_id in self.used:
                continue
            if predicate(row_id):
                self.used.add(row_id)
                return True
        return False

    def take(
        self,
        account_id: int,
        date_text: str,
        amount: float,
        payee: str,
        memo: str,
        target_day: date | None,
        window_days: int,
    ) -> bool:
        """Consume and report one matching existing row, if any."""
        if account_id is None:
            return False
        fingerprint = import_fingerprint(
            account_id, date_text, amount, memo, payee
        )
        if self._take(self.exact.get(fingerprint, ()), lambda _row: True):
            return True
        if memo.strip():
            def near(row_id: int) -> bool:
                _account, _date, existing_amount, existing_memo, _payee = (
                    self.rows[row_id]
                )
                return (
                    abs(round(amount - existing_amount, 2))
                    <= IMPORT_AMOUNT_TOLERANCE + 1e-9
                    and duplicate_memos_match(memo, existing_memo)
                )

            if self._take(
                self.by_day.get((account_id, date_text), ()), near
            ):
                return True
            if is_small_duplicate_amount(amount):
                def small(row_id: int) -> bool:
                    return duplicate_memos_match(
                        memo, self.rows[row_id][3]
                    )

                if self._take(self.by_small.get(account_id, ()), small):
                    return True
        if window_days > 0 and target_day is not None:
            key = import_amount_key(account_id, amount, memo, payee)

            def in_window(row_id: int) -> bool:
                try:
                    existing_day = date.fromisoformat(self.rows[row_id][1])
                except (TypeError, ValueError):
                    return False
                return abs((target_day - existing_day).days) <= window_days

            if self._take(self.by_key.get(key, ()), in_window):
                return True
        if memo.strip():
            def memo_match(row_id: int) -> bool:
                _account, existing_date, _amount, existing_memo, _payee = (
                    self.rows[row_id]
                )
                if not duplicate_memos_match(memo, existing_memo):
                    return False
                if existing_date == date_text:
                    return True
                if window_days > 0 and target_day is not None:
                    try:
                        existing_day = date.fromisoformat(existing_date)
                    except (TypeError, ValueError):
                        return False
                    return (
                        abs((target_day - existing_day).days) <= window_days
                    )
                return False

            if self._take(
                self.by_account_amount.get(
                    (account_id, round(amount, 2)), ()
                ),
                memo_match,
            ):
                return True
        return False


class CsvImportDialog(QDialog):
    FIELDS = (
        ("date", "Date", True),
        ("amount", "Amount", True),
        ("payee", "Payee", False),
        ("memo", "Memo", True),
        ("payment", "Payment", False),
        ("number", "Number", False),
        ("category", "Category", False),
        ("tags", "Tags", False),
        ("source", "Source", False),
        ("account", "Account", False),
        ("status", "Status", False),
        ("cleared", "Cleared", False),
        ("reconciled", "Reconciled", False),
        ("remind", "Remind", False),
        ("flagged", "Flagged", False),
        ("voided", "Voided", False),
    )

    def __init__(
        self,
        store: DataStore,
        accounts: list[Account],
        path: str | Path,
        default_account_id: int | None = None,
        parent: QWidget | None = None,
        *,
        display_name: str | None = None,
        source_paths: list[str | Path] | None = None,
        credit_card_statement: bool = False,
        source: str = "",
    ):
        super().__init__(parent)
        self.store = store
        self.accounts = accounts
        self.path = Path(path)
        self.display_name = display_name or self.path.name
        self.credit_card_statement = bool(credit_card_statement)
        self.source = source.strip()
        self.source_paths = (
            [Path(source) for source in source_paths]
            if source_paths
            else [self.path]
        )
        self.plan: CsvPlan = read_csv_plan(path)
        self._saved_profile = self.store.import_profile(self.plan.headers)
        if self._saved_profile is not None:
            self.plan.mapping = dict(self._saved_profile)
        self._mapping_dirty = False
        self._valid_count = 0
        self._skipped_count = 0
        self._duplicate_count = 0
        self._duplicate_rows: set[int] = set()
        self._pending_count = 0
        self._pending_rows: set[int] = set()
        self._valid_rows: set[int] = set()
        self._updating_preview = False
        self._sort_column = -1
        self._sort_order = Qt.SortOrder.AscendingOrder
        self.field_combos: dict[str, QComboBox] = {}
        self.mapping_cells: dict[str, QWidget] = {}
        self._show_unmapped = False

        self.setWindowTitle("Import transactions")
        self.setModal(True)
        self.setMinimumSize(900, 680)
        self.resize(940, 720)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 16)
        root.setSpacing(9)

        heading = QLabel("Import transactions")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        file_label = QLabel(self.display_name)
        file_label.setFont(font(14, 600))
        file_label.setWordWrap(True)
        file_label.setToolTip("\n".join(str(path) for path in self.source_paths))
        root.addWidget(file_label)
        if self.source:
            source_label = QLabel(f"Source: {self.source}")
            source_label.setFont(font(11, 400))
            source_label.setStyleSheet(f"color:{C.MUTED};")
            source_label.setWordWrap(True)
            root.addWidget(source_label)

        self.account_banner = QFrame()
        self.account_banner.setObjectName("importAccountBanner")
        self.account_banner.setStyleSheet(
            f"""
            QFrame#importAccountBanner {{
                background: {C.PANEL_RAISED};
                border: 2px solid {C.ACCENT};
                border-radius: {radius(6)};
            }}
            QLabel#importAccountCaption {{
                color: {C.ACCENT};
                background: transparent;
            }}
            QLabel#importAccountHelp {{
                color: {C.MUTED};
                background: transparent;
            }}
            QComboBox {{
                background: {C.INPUT_BG};
                color: {C.TEXT};
                border: 1px solid {C.INPUT_BORDER};
                border-radius: {radius(4)};
                padding: 6px 10px;
            }}
            """
        )
        account_layout = QVBoxLayout(self.account_banner)
        account_layout.setContentsMargins(14, 10, 14, 10)
        account_layout.setSpacing(5)
        account_row = QHBoxLayout()
        account_row.setSpacing(10)
        self.account_label = QLabel("IMPORTING INTO ACCOUNT")
        self.account_label.setObjectName("importAccountCaption")
        self.account_label.setFont(font(11, 700))
        account_row.addWidget(self.account_label)
        self.account_combo = QComboBox()
        self.account_combo.setMinimumWidth(300)
        self.account_combo.setMinimumHeight(38)
        self.account_combo.setFont(font(14, 600))
        for account in accounts:
            self.account_combo.addItem(account.name, account.id)
        if default_account_id is not None:
            index = self.account_combo.findData(default_account_id)
            if index >= 0:
                self.account_combo.setCurrentIndex(index)
        account_row.addWidget(self.account_combo)
        self.account_kind_label = QLabel("")
        self.account_kind_label.setFont(font(12, 600))
        self.account_kind_label.setStyleSheet(f"color:{C.MUTED};")
        account_row.addWidget(self.account_kind_label)
        account_row.addStretch(1)
        account_layout.addLayout(account_row)
        self.account_help = QLabel()
        self.account_help.setObjectName("importAccountHelp")
        self.account_help.setWordWrap(True)
        self.account_help.setFont(font(11, 400))
        account_layout.addWidget(self.account_help)
        root.addWidget(self.account_banner)
        self.account_combo.currentIndexChanged.connect(self._account_changed)

        mapping_title = QHBoxLayout()
        title = QLabel("Header mapping")
        title.setFont(font(12, 600))
        mapping_title.addWidget(title)
        mapping_title.addStretch(1)
        self.unmapped_toggle = QPushButton("Show optional fields")
        self.unmapped_toggle.setCheckable(True)
        self.unmapped_toggle.setFont(font(11, 400))
        self.unmapped_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.unmapped_toggle.setToolTip(
            "Reveal optional mapping fields such as Payee, Category, Tags, "
            "Payment, Number, Account and status flags."
        )
        self.unmapped_toggle.toggled.connect(self._toggle_unmapped_fields)
        mapping_title.addWidget(self.unmapped_toggle)
        mapping_title.addSpacing(10)
        required_hint = QLabel("* required")
        required_hint.setFont(font(11, 400))
        required_hint.setStyleSheet(f"color:{C.MUTED_DARK};")
        mapping_title.addWidget(required_hint)
        root.addLayout(mapping_title)

        self.mapping_status = QLabel()
        self.mapping_status.setFont(font(11, 400))
        self.mapping_status.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(self.mapping_status)

        mapping = QGridLayout()
        mapping.setContentsMargins(0, 0, 0, 2)
        mapping.setHorizontalSpacing(14)
        mapping.setVerticalSpacing(6)
        required_fields = [
            field for field, _label, required in self.FIELDS if required
        ]
        optional_fields = [
            field for field, _label, required in self.FIELDS if not required
        ]
        for _index, (field, label, required) in enumerate(self.FIELDS):
            cell = QWidget()
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.setSpacing(6)
            label_widget = QLabel(f"{label} *" if required else label)
            label_widget.setFont(font(11, 400))
            label_widget.setStyleSheet(
                f"color:{C.TEXT_SOFT if required else C.MUTED};"
            )
            label_widget.setFixedWidth(72)
            label_widget.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            combo = QComboBox()
            combo.setMinimumWidth(120)
            combo.addItem("(not mapped)", "")
            for header in self.plan.headers:
                combo.addItem(header, header)
            selected = self.plan.mapping.get(field, "")
            selected_index = combo.findData(selected) if selected else 0
            combo.setCurrentIndex(selected_index if selected_index >= 0 else 0)
            combo.currentIndexChanged.connect(self._mapping_changed)
            cell_layout.addWidget(label_widget)
            cell_layout.addWidget(combo, 1)
            self.field_combos[field] = combo
            self.mapping_cells[field] = cell
            if required:
                position = required_fields.index(field)
                mapping.addWidget(cell, 0, position)
            else:
                position = optional_fields.index(field)
                mapping.addWidget(cell, 1 + position // 3, position % 3)
        root.addLayout(mapping)
        self._apply_mapping_visibility()

        options = QHBoxLayout()
        options.setSpacing(8)
        self.memo_payee = QCheckBox("Use Memo as payee when Beneficiario/Payee is empty")
        self.memo_payee.setChecked(False)
        self.memo_payee.toggled.connect(self._refresh_preview)
        options.addWidget(self.memo_payee)
        options.addSpacing(12)
        duplicate_hint = QLabel("Duplicates and pending start unchecked")
        duplicate_hint.setFont(font(11, 400))
        duplicate_hint.setStyleSheet(f"color:{C.MUTED_DARK};")
        duplicate_hint.setToolTip(
            "Rows that match an existing transaction or are pending start "
            "unchecked. Tick them to import them anyway."
        )
        options.addWidget(duplicate_hint)
        options.addStretch(1)
        root.addLayout(options)

        rules_row = QHBoxLayout()
        rules_row.setSpacing(8)
        self.rules_check = QCheckBox("Apply automatic assignment rules")
        self.rules_check.setChecked(True)
        self.rules_check.setToolTip(
            "Run the rules from Manage → Rules… on every imported transaction. "
            "Uncheck to import the rows exactly as they appear in the file."
        )
        self.rules_check.toggled.connect(self._refresh_preview)
        rules_row.addWidget(self.rules_check)
        rules_hint = QLabel(
            "Matching rules can fill payee, category, payment, tags and notes."
        )
        rules_hint.setFont(font(11, 400))
        rules_hint.setStyleSheet(f"color:{C.MUTED_DARK};")
        rules_row.addWidget(rules_hint)
        rules_row.addStretch(1)
        root.addLayout(rules_row)

        preview_title = QHBoxLayout()
        preview_label = QLabel("Preview")
        preview_label.setFont(font(12, 600))
        preview_title.addWidget(preview_label)
        preview_title.addStretch(1)

        self.uncheck_button = QPushButton("Uncheck selected")
        self.uncheck_button.setFont(font(11, 400))
        self.uncheck_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.uncheck_button.setToolTip(
            "Ctrl/Shift-click several rows, then uncheck them all."
        )
        self.uncheck_button.setEnabled(False)
        self.uncheck_button.clicked.connect(self._uncheck_selected)
        preview_title.addWidget(self.uncheck_button)

        selection_hint = QLabel("Ctrl/Shift-click rows · Space toggles")
        selection_hint.setFont(font(11, 400))
        selection_hint.setStyleSheet(f"color:{C.MUTED_DARK};")
        preview_title.addWidget(selection_hint)
        sort_hint = QLabel("Click a header to sort")
        sort_hint.setFont(font(11, 400))
        sort_hint.setStyleSheet(f"color:{C.MUTED_DARK};")
        preview_title.addWidget(sort_hint)
        root.addLayout(preview_title)

        self.preview = QTableWidget(0, 7)
        self.preview.setHorizontalHeaderLabels(
            ["Import", "Date", "Payee", "Memo", "Amount", "Category", "Status"]
        )
        self.preview.horizontalHeaderItem(0).setToolTip(
            "Tick the rows you want to import. Duplicates and pending rows start unchecked."
        )
        self.preview.verticalHeader().setVisible(False)
        self.preview.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.preview.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.preview.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.preview.setAlternatingRowColors(True)
        self.preview.setShowGrid(False)
        self.preview.setWordWrap(False)
        self.preview.verticalHeader().setDefaultSectionSize(27)
        self.preview.itemChanged.connect(self._selection_changed)
        self.preview.itemSelectionChanged.connect(self._update_bulk_buttons)
        self.preview.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.preview.customContextMenuRequested.connect(
            self._preview_context_menu
        )
        self.preview.installEventFilter(self)
        header = self.preview.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(0, 56)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 100)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(2, 230)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(4, 120)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(5, 140)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(6, 90)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)
        header.sectionClicked.connect(self._header_clicked)
        self.preview.setStyleSheet(
            f"QTableWidget {{ background:{C.PANEL}; alternate-background-color:{C.ALT_ROW};"
            f" border:none; }}"
        )
        root.addWidget(self.preview, 1)

        self.status_label = QLabel()
        self.status_label.setFont(font(12, 400))
        root.addWidget(self.status_label)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setAutoDefault(False)
        self.import_button = buttons.addButton(
            "Import transactions", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.import_button.setProperty("role", "primary")
        self.import_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_button.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

        self._update_account_help()
        self._update_mapping_status()
        self._refresh_preview()

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setFont(font(12, 400))
        label.setStyleSheet(f"color:{C.MUTED};")
        return label

    def current_mapping(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for field, combo in self.field_combos.items():
            header = combo.currentData()
            if header:
                mapping[field] = header
        return mapping

    def _mapping_changed(self, *_args) -> None:
        self.plan.mapping = self.current_mapping()
        self._mapping_dirty = True
        self._apply_mapping_visibility()
        self._update_account_help()
        self._update_mapping_status()
        self._refresh_preview()

    def _toggle_unmapped_fields(self, checked: bool) -> None:
        self._show_unmapped = bool(checked)
        self._apply_mapping_visibility()

    def _apply_mapping_visibility(self) -> None:
        required = {
            field for field, _label, is_required in self.FIELDS if is_required
        }
        for field, combo in self.field_combos.items():
            # Only necessary fields are visible by default; optional mappings
            # stay hidden behind the toggle. Required fields stay visible even
            # when unmapped so non-standard headers can still be corrected.
            visible = field in required or self._show_unmapped
            combo.setVisible(visible)
            cell = self.mapping_cells.get(field)
            if cell is not None:
                cell.setVisible(visible)
        if hasattr(self, "unmapped_toggle"):
            self.unmapped_toggle.blockSignals(True)
            self.unmapped_toggle.setChecked(self._show_unmapped)
            self.unmapped_toggle.blockSignals(False)
            self.unmapped_toggle.setText(
                "Hide optional fields"
                if self._show_unmapped
                else "Show optional fields"
            )
            self.unmapped_toggle.setVisible(
                any(field not in required for field in self.field_combos)
            )

    def _update_mapping_status(self) -> None:
        if self._mapping_dirty:
            self.mapping_status.setText(
                "Custom mapping — it will be saved for these columns when you import."
            )
        elif self._saved_profile is not None:
            self.mapping_status.setText(
                "Saved mapping loaded for these columns. Change any dropdown to update it."
            )
        else:
            self.mapping_status.setText(
                "Auto-detected mapping. It will be saved for these columns when you import."
            )

    def _update_account_kind(self) -> None:
        account_id = self.account_combo.currentData()
        account = next(
            (item for item in self.accounts if item.id == account_id),
            None,
        )
        self.account_kind_label.setText(
            f"· {account.kind}" if account is not None else ""
        )

    def _account_changed(self, *_args) -> None:
        self._update_account_kind()
        self._refresh_preview()

    def _update_account_help(self) -> None:
        self._update_account_kind()
        if self.plan.has("account"):
            self.account_label.setText("FALLBACK ACCOUNT")
            self.account_help.setText(
                "The file contains account names; those accounts are used per row, "
                "with the selected account as a fallback."
            )
        else:
            self.account_label.setText("IMPORTING INTO ACCOUNT")
            self.account_help.setText(
                "This file has no Account/Cuenta column, so every row will be "
                "imported into the selected account."
            )

    def _row_account_id(self, row: dict[str, str]) -> int | None:
        """Mirror the account selection the importer will use for this row."""
        file_account = self.plan.value(row, "account").strip()
        if file_account:
            for account in self.accounts:
                if account.name.strip() == file_account:
                    return account.id
            return None
        return self.account_combo.currentData()

    def _row_is_credit_card(self, row: dict[str, str]) -> bool:
        account_id = self._row_account_id(row)
        return any(
            account.id == account_id and account.kind == "Credit card"
            for account in self.accounts
        )

    def invert_credit_card(self) -> bool:
        """Whether statement-style credit-card signs should be inverted."""
        return self.credit_card_statement

    def _preview_row(self, row: dict[str, str]) -> tuple[str, str, str, float, str] | None:
        parsed_date = parse_date(self.plan.value(row, "date"))
        amount = parse_amount(self.plan.value(row, "amount"))
        if parsed_date is None or amount is None:
            return None
        payee = self.plan.value(row, "payee")
        memo = self.plan.value(row, "memo")
        if self.memo_payee.isChecked() and not payee and memo:
            payee = memo
        category = self.plan.value(row, "category") or "Uncategorized"
        return parsed_date.isoformat(), payee, memo, amount, category

    def _preview_status(self, row: dict[str, str]) -> str:
        """The status label shown in the import preview."""
        raw = self.plan.value(row, "status").strip()
        if raw:
            return raw
        cleared, reconciled, remind, flagged, voided = statuses_from_row(
            self.plan, row
        )
        if voided:
            return "Voided"
        if reconciled:
            return "Reconciled"
        if remind:
            return "Remind"
        if flagged:
            return "Flagged"
        if not cleared:
            return "Uncleared"
        return ""

    def _header_clicked(self, column: int) -> None:
        if column == 0:
            return
        if column == self._sort_column:
            self._sort_order = (
                Qt.SortOrder.DescendingOrder
                if self._sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self._sort_column = column
            self._sort_order = (
                Qt.SortOrder.DescendingOrder
                if column in (1, 4)
                else Qt.SortOrder.AscendingOrder
            )
        self._apply_sort()

    def _apply_sort(self) -> None:
        if self._sort_column < 0:
            return
        header = self.preview.horizontalHeader()
        header.setSortIndicator(self._sort_column, self._sort_order)
        header.setSortIndicatorShown(True)
        self.preview.sortItems(self._sort_column, self._sort_order)
        self._update_bulk_buttons()

    def _refresh_preview(self, *_args) -> None:
        account_ids = [account.id for account in self.accounts]
        duplicate_index = _ExistingDuplicateIndex(
            self.store.import_duplicate_rows(account_ids)
        )
        accounts_by_id = {account.id: account for account in self.accounts}
        preview_rows: list[
            tuple[int, str, str, str, float, str, bool, str, bool]
        ] = []
        duplicate_rows: set[int] = set()
        pending_rows: set[int] = set()
        skipped = 0
        for index, row in enumerate(self.plan.rows):
            parsed = self._preview_row(row)
            if parsed is None:
                skipped += 1
                continue
            date_text, payee, memo, amount, category = parsed
            account_id = self._row_account_id(row)
            stored_amount = amount
            if self.credit_card_statement and self._row_is_credit_card(row):
                stored_amount = -amount
            is_duplicate = False
            if account_id is not None:
                account = accounts_by_id.get(account_id)
                try:
                    target_day = date.fromisoformat(date_text)
                except (TypeError, ValueError):
                    target_day = None
                window_days = (
                    account.duplicate_window_days
                    if account is not None
                    and account.duplicate_window_enabled
                    else 0
                )

                def matches_existing(
                    candidate_payee: str,
                    candidate_memo: str,
                ) -> bool:
                    return duplicate_index.take(
                        account_id,
                        date_text,
                        stored_amount,
                        candidate_payee,
                        candidate_memo,
                        target_day,
                        window_days,
                    )

                is_duplicate = matches_existing(payee, memo)
                # Some assignment rules rewrite the memo or create a payee
                # before the row is stored. Compare the post-rule identity as
                # well so re-importing the same bank statement still detects
                # the stored row.
                if not is_duplicate and self.rules_check.isChecked():
                    adjusted = self.store.apply_rules(
                        TransactionDraft(
                            date=date_text,
                            account_id=account_id,
                            payee=payee,
                            category_id=None,
                            amount=stored_amount,
                            memo=memo,
                        )
                    )
                    if (adjusted.payee, adjusted.memo) != (payee, memo):
                        is_duplicate = matches_existing(
                            adjusted.payee, adjusted.memo
                        )
            status_text = self._preview_status(row)
            is_pending = status_is_pending(status_text)
            if (
                not is_duplicate
                and self.credit_card_statement
                and self._row_is_credit_card(row)
                and account_id is not None
            ):
                matched = self.store.match_credit_card_transfer(
                    account_id, date_text, stored_amount
                )
                if matched is not None:
                    is_duplicate = True
                    status_text = "Transfer match"
            if is_duplicate:
                duplicate_rows.add(index)
            if is_pending:
                pending_rows.add(index)
            preview_rows.append(
                (
                    index,
                    date_text,
                    payee,
                    memo,
                    amount,
                    category,
                    is_duplicate,
                    status_text,
                    is_pending,
                )
            )

        self._valid_count = len(preview_rows)
        self._skipped_count = skipped
        self._duplicate_count = len(duplicate_rows)
        self._duplicate_rows = duplicate_rows
        self._pending_count = len(pending_rows)
        self._pending_rows = pending_rows
        self._valid_rows = {row[0] for row in preview_rows}

        tint = QColor(C.ORANGE)
        tint.setAlpha(32)
        duplicate_background = QBrush(tint)
        duplicate_foreground = QBrush(QColor(C.ORANGE))

        self._updating_preview = True
        try:
            self.preview.setRowCount(0)
            for (
                plan_index,
                date_text,
                payee,
                memo,
                amount,
                category,
                is_duplicate,
                status_text,
                is_pending,
            ) in preview_rows:
                row_index = self.preview.rowCount()
                self.preview.insertRow(row_index)
                check = QTableWidgetItem()
                check.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                )
                check.setCheckState(
                    Qt.CheckState.Unchecked
                    if is_duplicate or is_pending
                    else Qt.CheckState.Checked
                )
                check.setData(Qt.ItemDataRole.UserRole, plan_index)
                check.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if is_duplicate and is_pending:
                    check_tip = "Duplicate and pending — tick to import it anyway."
                elif is_duplicate:
                    check_tip = "Duplicate — tick to import it anyway."
                elif is_pending:
                    check_tip = "Pending / in process — tick to import it anyway."
                else:
                    check_tip = "Tick to import this row."
                check.setToolTip(check_tip)
                self.preview.setItem(row_index, 0, check)

                status = status_text or ("Duplicate" if is_duplicate else "")
                values = (
                    (1, format_date(date_text), date_text),
                    (2, payee, payee.casefold()),
                    (3, memo, memo.casefold()),
                    (4, money(amount), amount),
                    (5, category, category.casefold()),
                    (6, status, status.casefold()),
                )
                for column, value, sort_key in values:
                    item = _SortItem(value, sort_key)
                    if column == 4:
                        item.setTextAlignment(
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                        )
                    if column == 6:
                        if is_duplicate:
                            item.setForeground(duplicate_foreground)
                            if status_text == "Transfer match":
                                tooltip = (
                                    "Matches an existing transfer already "
                                    "recorded in this account. Leave it "
                                    "unchecked to keep only the transfer, or "
                                    "tick it to import another copy."
                                )
                            else:
                                tooltip = (
                                    "Same memo, date and amount as an existing "
                                    "transaction in this account."
                                )
                                if status_text:
                                    tooltip = f"{status_text} · {tooltip}"
                            item.setToolTip(tooltip)
                        elif is_pending:
                            item.setForeground(QColor(C.ORANGE))
                            item.setToolTip(
                                "Pending / in process — starts unchecked; "
                                "when ticked it imports with a Remind flag."
                            )
                    if is_duplicate:
                        item.setBackground(duplicate_background)
                    self.preview.setItem(row_index, column, item)
                if is_duplicate:
                    check.setBackground(duplicate_background)
        finally:
            self._updating_preview = False

        self._apply_sort()
        self._update_selection_summary()
        self._update_bulk_buttons()

    def _checked_rows(self) -> set[int]:
        checked: set[int] = set()
        for row in range(self.preview.rowCount()):
            item = self.preview.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                checked.add(int(item.data(Qt.ItemDataRole.UserRole)))
        return checked

    def _selected_preview_rows(self) -> list[int]:
        selection = self.preview.selectionModel()
        if selection is None:
            return []
        return sorted({index.row() for index in selection.selectedRows()})

    def _set_rows_checked(self, rows: list[int], checked: bool) -> None:
        state = (
            Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        )
        changed = False
        self.preview.blockSignals(True)
        try:
            for row in rows:
                if not 0 <= row < self.preview.rowCount():
                    continue
                item = self.preview.item(row, 0)
                if item is not None and item.checkState() != state:
                    item.setCheckState(state)
                    changed = True
        finally:
            self.preview.blockSignals(False)
        if changed:
            self._update_selection_summary()
        self._update_bulk_buttons()

    def _check_selected(self) -> None:
        rows = self._selected_preview_rows()
        if rows:
            self._set_rows_checked(rows, True)

    def _uncheck_selected(self) -> None:
        rows = self._selected_preview_rows()
        if rows:
            self._set_rows_checked(rows, False)

    def _toggle_selected_rows(self) -> None:
        rows = self._selected_preview_rows()
        if not rows and self.preview.currentRow() >= 0:
            rows = [self.preview.currentRow()]
        items = [
            self.preview.item(row, 0)
            for row in rows
            if 0 <= row < self.preview.rowCount()
        ]
        items = [item for item in items if item is not None]
        if not items:
            return
        all_checked = all(
            item.checkState() == Qt.CheckState.Checked for item in items
        )
        self._set_rows_checked(rows, not all_checked)

    def _update_bulk_buttons(self) -> None:
        self.uncheck_button.setEnabled(bool(self._selected_preview_rows()))

    def _preview_context_menu(self, pos) -> None:
        index = self.preview.indexAt(pos)
        selection = self.preview.selectionModel()
        if index.isValid() and selection is not None:
            selected_rows = {i.row() for i in selection.selectedRows()}
            if index.row() not in selected_rows:
                self.preview.selectRow(index.row())
        menu = QMenu(self)
        menu.addAction("Check selected", self._check_selected)
        menu.addAction("Uncheck selected", self._uncheck_selected)
        menu.addSeparator()
        menu.addAction(
            "Check all",
            lambda: self._set_rows_checked(
                list(range(self.preview.rowCount())), True
            ),
        )
        menu.addAction(
            "Uncheck all",
            lambda: self._set_rows_checked(
                list(range(self.preview.rowCount())), False
            ),
        )
        menu.exec(self.preview.viewport().mapToGlobal(pos))

    def eventFilter(self, watched, event):  # noqa: N802
        if (
            watched is self.preview
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Space
        ):
            self._toggle_selected_rows()
            return True
        return super().eventFilter(watched, event)

    def _selection_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_preview or item.column() != 0:
            return
        self._update_selection_summary()

    def _update_selection_summary(self) -> None:
        checked = self._checked_rows()
        selected = len(checked)
        unchecked_duplicates = len(self._duplicate_rows - checked)
        unchecked_pending = len(self._pending_rows - checked)
        has_required = not self.plan.missing_required
        self.import_button.setEnabled(
            has_required and selected > 0 and bool(self.accounts)
        )
        if not self.accounts:
            self.status_label.setText("Create an account before importing.")
            self.status_label.setStyleSheet(f"color:{C.ORANGE};")
            return
        if self.plan.missing_required:
            self.status_label.setText(
                "Map Date, Amount and Memo to continue."
            )
            self.status_label.setStyleSheet(f"color:{C.ORANGE};")
            return
        if selected == 0 and (unchecked_duplicates or unchecked_pending):
            parts: list[str] = []
            if unchecked_duplicates:
                parts.append(
                    f"{unchecked_duplicates} duplicate(s) not selected"
                )
            if unchecked_pending:
                parts.append(
                    f"{unchecked_pending} pending row(s) not selected"
                )
            self.status_label.setText(
                f"0 of {self._valid_count} row(s) selected · "
                + " · ".join(parts)
            )
            self.status_label.setStyleSheet(f"color:{C.ORANGE};")
            return
        if selected == 0:
            self.status_label.setText(
                "No rows selected — tick the rows you want to import."
            )
            self.status_label.setStyleSheet(f"color:{C.ORANGE};")
            return
        suffix = (
            f" · {self._skipped_count} unreadable row(s)"
            if self._skipped_count
            else ""
        )
        not_selected_parts: list[str] = []
        if unchecked_duplicates:
            not_selected_parts.append(
                f"{unchecked_duplicates} duplicate(s) not selected"
            )
        if unchecked_pending:
            not_selected_parts.append(
                f"{unchecked_pending} pending row(s) not selected"
            )
        if not_selected_parts:
            text = (
                f"{selected} of {self._valid_count} row(s) selected · "
                + " · ".join(not_selected_parts)
                + suffix
            )
            self.status_label.setStyleSheet(f"color:{C.ORANGE};")
        elif self._duplicate_count or self._pending_count:
            included_parts: list[str] = []
            if self._duplicate_count:
                included_parts.append(
                    f"{self._duplicate_count} duplicate(s) included"
                )
            if self._pending_count:
                included_parts.append(
                    f"{self._pending_count} pending row(s) included"
                )
            text = (
                f"{selected} of {self._valid_count} row(s) selected · "
                + " · ".join(included_parts)
                + suffix
            )
            self.status_label.setStyleSheet(f"color:{C.ORANGE};")
        elif selected == self._valid_count:
            text = f"{selected} transactions ready to import{suffix}"
            self.status_label.setStyleSheet(
                f"color:{C.ORANGE if self._skipped_count else C.MUTED};"
            )
        else:
            text = f"{selected} of {self._valid_count} row(s) selected{suffix}"
            self.status_label.setStyleSheet(
                f"color:{C.ORANGE if self._skipped_count else C.MUTED};"
            )
        self.status_label.setText(text)

    def skip_row_indexes(self) -> set[int]:
        return self._valid_rows - self._checked_rows()

    def accept(self) -> None:
        if not self.import_button.isEnabled():
            return
        self.store.remember_import_profile(self.plan.headers, self.current_mapping())
        super().accept()

    def account_id(self) -> int | None:
        return self.account_combo.currentData()

    def memo_as_payee(self) -> bool:
        return self.memo_payee.isChecked()

    def apply_rules(self) -> bool:
        return self.rules_check.isChecked()
