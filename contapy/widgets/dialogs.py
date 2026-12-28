"""Modal dialogs: transactions, schedules, accounts, preferences."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import (
    QDate,
    QEvent,
    QRectF,
    QSize,
    QStringListModel,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QFontDatabase,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QCompleter,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..branding import APP_NAME
from ..backup import backup_config, backup_setup
from ..config import (
    ACCOUNT_COLUMNS,
    DEFAULT_FRAME_COLORS,
    FRAME_PANEL_KEYS,
    STRIP_TABS,
    account_columns_choice,
    apply_theme_snapshot,
    category_color_overrides,
    config_backup_dir,
    custom_themes,
    date_format_choice,
    delete_custom_theme,
    edit_sound_choice,
    edit_sound_enabled,
    edit_sound_file,
    edit_sound_volume,
    file_chooser_choice,
    font_family_choice,
    font_weights_choice,
    frame_color_settings,
    ledger_status_choice,
    ledger_window_mode,
    remember_account_columns,
    remember_category_colors,
    remember_config_backup_dir,
    remember_custom_theme,
    remember_date_format,
    remember_edit_sound_choice,
    remember_edit_sound_enabled,
    remember_edit_sound_file,
    remember_edit_sound_volume,
    remember_file_chooser,
    remember_font_family,
    remember_font_weights,
    remember_frame_colors,
    remember_ledger_status,
    remember_ledger_window_mode,
    remember_strip_tab_order,
    remember_theme,
    strip_tab_order,
    theme_choice,
    theme_snapshot,
)
from ..omarchy import (
    base_category_color,
    set_category_color_overrides,
    theme_category_color,
)
from ..dates import DATE_FORMATS, qt_date_format
from ..db import KIND_LABELS, DataStore, with_transfer_tag
from ..models import (
    Account,
    Category,
    SplitDraft,
    TransactionDraft,
    TransactionRow,
    ordered_categories,
)
from ..money import friendly_date, money
from ..portal import choose_directory, choose_file, save_file
from ..sound import play_sound
from ..search_text import fold_search
from ..knowledge import KnowledgeArticle, article_snippet, parse_articles, search_articles
from ..theme import (
    C,
    CLEARED,
    font,
    font_family,
    radius,
    role_weight,
    theme_options,
)
from .icons import (
    IconButton,
    draw_bell,
    draw_check_circle,
    draw_flag,
    draw_info,
    draw_reconciled,
    draw_void,
)


class SearchCombo(QComboBox):
    """Editable combo with a contains-style completion popup."""

    def __init__(
        self,
        placeholder: str = "",
        parent: QWidget | None = None,
        auto_match: bool = True,
        keep_text_unselected: bool = False,
    ):
        super().__init__(parent)
        self._auto_match = auto_match
        self._keep_text_unselected = keep_text_unselected
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMaxVisibleItems(12)
        self.lineEdit().setPlaceholderText(placeholder)
        self.lineEdit().setStyleSheet(
            f"background: transparent; border: none; padding: 0px; color: {C.TEXT};"
        )
        self._completion_model = QStringListModel(self)
        self._choices: list[str] = []
        self._completer = QCompleter(self._completion_model, self)
        self._completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._completer.setMaxVisibleItems(12)
        self.setCompleter(self._completer)
        popup = self._completer.popup()
        popup.setStyleSheet(
            f"QListView {{ background:{C.POPUP_BG}; color:{C.POPUP_TEXT};"
            f" border:1px solid {C.POPUP_BORDER};"
            f" selection-background-color:{C.SELECTION};"
            f" selection-color:{C.SELECTION_TEXT}; outline:0; padding:3px; }}"
        )
        self.lineEdit().textEdited.connect(self._update_completion)
        self._completer.activated[str].connect(self._apply_completion)

    def set_choices(
        self,
        choices: list[tuple[str, object]],
        preserve_text: bool = True,
        select_first: bool = True,
    ) -> None:
        old_text = self.currentText() if preserve_text else ""
        self.blockSignals(True)
        self.clear()
        for text, data in choices:
            self.addItem(text, data)
        self.blockSignals(False)
        self._completion_model.setStringList(
            [self.itemText(i) for i in range(self.count())]
        )
        self._choices = list(self._completion_model.stringList())
        if preserve_text and old_text:
            index = self.findText(old_text, Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchCaseSensitive)
            if index < 0:
                index = self.findText(old_text, Qt.MatchFlag.MatchExactly)
            if index >= 0:
                self.setCurrentIndex(index)
                self.setEditText(self.itemText(index))
            else:
                self.setCurrentIndex(-1)
                self.setEditText(old_text)
        elif select_first and self.count():
            self.setCurrentIndex(0)
        elif not select_first:
            self.setCurrentIndex(-1)
            self.setEditText("")

    def _update_completion(self, text: str) -> None:
        text = text.strip()
        if not text:
            self._completion_model.setStringList(self._choices)
            self._completer.popup().hide()
            return
        needle = fold_search(text)
        matches = [
            choice for choice in self._choices if needle in fold_search(choice)
        ]
        self._completion_model.setStringList(matches)
        # The model is already filtered, so don't let QCompleter re-filter it
        # with a case-insensitive but accent-sensitive prefix match.
        self._completer.setCompletionPrefix("")
        if matches:
            self._completer.complete()
        else:
            self._completer.popup().hide()

    def _apply_completion(self, text: str) -> None:
        index = self.findText(text, Qt.MatchFlag.MatchExactly)
        if index >= 0:
            self.setCurrentIndex(index)
        self.setEditText(text)
        self._completer.popup().hide()

    def commit_completion(self) -> None:
        """Resolve an exact item, but never replace typed text with a guess."""
        text = self.currentText().strip()
        index = self.findText(
            text,
            Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchCaseSensitive,
        )
        if index < 0:
            index = self.findText(text, Qt.MatchFlag.MatchExactly)
        if index >= 0:
            self.setCurrentIndex(index)
            self.setEditText(self.itemText(index))
        else:
            self.setCurrentIndex(-1)
            self.setEditText(text)

    def select_popup_completion(self) -> bool:
        """Apply the highlighted suggestion only when the user asks for it."""
        popup = self._completer.popup()
        if not popup.isVisible():
            return False
        index = popup.currentIndex()
        if not index.isValid():
            return False
        self._apply_completion(str(index.data()))
        return True

    def resolved_data(self):
        self.commit_completion()
        text = self.currentText().strip()
        index = self.findText(text, Qt.MatchFlag.MatchExactly)
        return self.itemData(index) if index >= 0 else None

    def resolved_text(self) -> str:
        self.commit_completion()
        return self.currentText().strip()

    def focusInEvent(self, event):  # noqa: N802
        super().focusInEvent(event)
        if not self._keep_text_unselected:
            return
        line = self.lineEdit()
        if event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        ):
            # Keyboard focus starts at the end without selecting the value.
            line.end(False)
        else:
            # Preserve the click position and remove any automatic selection.
            position = line.cursorPosition()
            line.deselect()
            line.setCursorPosition(position)


def _info_button(text: str, parent: QWidget) -> IconButton:
    button = IconButton(draw_info, 22, text, color=C.INFO, parent=parent)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return button


def _drawer_icon(draw_fn, color: str, size: int = 18) -> QIcon:
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    draw_fn(p, QRectF(2, 2, size * scale - 4, size * scale - 4), QColor(color), 1.7)
    p.end()
    pixmap.setDevicePixelRatio(scale)
    return QIcon(pixmap)


class _SplitDistributionBar(QWidget):
    """Thin stacked bar showing how the split total is distributed."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.parts: list[tuple[float, str]] = []
        self.setFixedHeight(9)
        self.setStyleSheet("background:transparent;")

    def set_parts(self, parts: list[tuple[float, str]]) -> None:
        self.parts = parts
        self.update()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        total = sum(value for value, _color in self.parts) or 1.0
        x = 0.0
        width = self.width()
        for index, (value, color) in enumerate(self.parts):
            segment = width * value / total
            gap = 2 if index < len(self.parts) - 1 else 0
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(
                QRectF(x, 0, max(1.0, segment - gap), self.height()), 4, 4
            )
            x += segment
        painter.end()


class SplitEditorRow(QFrame):
    """One editable category allocation inside a split transaction."""

    def __init__(
        self,
        categories: list[Category],
        split: SplitDraft,
        on_changed,
        on_remove,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("splitEditorRow")
        self.setStyleSheet(
            f"QFrame#splitEditorRow {{ background:{C.INPUT_BG};"
            f" border:1px solid {C.INPUT_BORDER}; border-radius:{radius(7)}; }}"
        )
        self._category_colors = {
            category.id: category.color for category in categories
        }
        self._on_changed = on_changed
        self._on_remove = on_remove
        self.split_id = split.id

        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 6, 9, 6)
        layout.setSpacing(9)

        self.dot = QLabel()
        self.dot.setFixedSize(9, 9)
        layout.addWidget(self.dot)

        self.category_combo = QComboBox()
        self.category_combo.setFixedWidth(220)
        self.category_combo.setFont(font(13, 400))
        self.category_combo.addItem("Choose a category…", None)
        for category in ordered_categories(categories):
            self.category_combo.addItem(category.full_name, category.id)
        index = self.category_combo.findData(split.category_id)
        self.category_combo.setCurrentIndex(index if index >= 0 else 0)
        self.category_combo.currentIndexChanged.connect(self._category_changed)
        layout.addWidget(self.category_combo)

        self.memo_edit = QLineEdit(split.memo)
        self.memo_edit.setPlaceholderText("What was this part for?")
        self.memo_edit.setFont(font(13, 400))
        layout.addWidget(self.memo_edit, 1)

        self.tags_edit = QLineEdit(split.tags)
        self.tags_edit.setPlaceholderText("Tags")
        self.tags_edit.setFixedWidth(135)
        self.tags_edit.setFont(font(12, 400))
        layout.addWidget(self.tags_edit)

        self.amount_spin = QDoubleSpinBox()
        self.amount_spin.setDecimals(2)
        self.amount_spin.setRange(0.0, 999_999_999.0)
        self.amount_spin.setSingleStep(1.0)
        self.amount_spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.amount_spin.setGroupSeparatorShown(True)
        self.amount_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.amount_spin.setFixedWidth(126)
        self.amount_spin.lineEdit().setMinimumWidth(110)
        self.amount_spin.setFont(font(14, 600))
        self.amount_spin.setValue(abs(float(split.amount)))
        self.amount_spin.valueChanged.connect(lambda _value: self._on_changed())
        layout.addWidget(self.amount_spin)

        self.percent_label = QLabel("—")
        self.percent_label.setFixedWidth(44)
        self.percent_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.percent_label.setFont(font(12, 500))
        self.percent_label.setStyleSheet(f"color:{C.MUTED};")
        layout.addWidget(self.percent_label)

        self.remove_button = QPushButton("×")
        self.remove_button.setProperty("role", "action")
        self.remove_button.setFixedSize(28, 28)
        self.remove_button.setFont(font(16, 400))
        self.remove_button.setToolTip("Remove this split")
        self.remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_button.clicked.connect(lambda: self._on_remove(self))
        layout.addWidget(self.remove_button)

        self._category_changed()

    def _category_changed(self) -> None:
        color = self._category_colors.get(self.category_combo.currentData())
        self.dot.setStyleSheet(
            f"background:{color or C.MUTED_DARK}; border-radius:4px;"
        )
        self._on_changed()

    def values(self) -> SplitDraft:
        return SplitDraft(
            id=self.split_id,
            category_id=self.category_combo.currentData(),
            amount=float(self.amount_spin.value()),
            memo=self.memo_edit.text().strip(),
            tags=self.tags_edit.text().strip(),
        )

    def set_percent(self, percent: float) -> None:
        self.percent_label.setText(f"{percent:.0f}%" if percent > 0 else "—")

    def set_remove_enabled(self, enabled: bool) -> None:
        self.remove_button.setEnabled(enabled)


class SplitDialog(QDialog):
    """Editor for dividing one transaction across several categories."""

    def __init__(
        self,
        store: DataStore,
        categories: list[Category],
        total: float,
        splits: list[SplitDraft] | None = None,
        currency_code: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.categories = ordered_categories(categories)
        self.total = abs(float(total))
        self.currency_code = currency_code
        self.rows: list[SplitEditorRow] = []
        self._result: list[SplitDraft] = []

        self.setWindowTitle("Split transaction")
        self.setModal(True)
        self.setMinimumSize(1040, 560)
        self.resize(1120, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 16)
        root.setSpacing(12)

        heading = QLabel("Split transaction")
        heading.setFont(font(20, 600))
        root.addWidget(heading)

        note = QLabel(
            f"Divide {money(self.total)} across two or more categories. "
            "The parent transaction keeps the bank amount; these splits feed "
            "reports, budgets and category totals."
        )
        note.setWordWrap(True)
        note.setFont(font(12, 400))
        note.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(note)

        summary_row = QHBoxLayout()
        summary_row.setSpacing(18)
        summary_row.addWidget(self._stat("Bank amount", money(self.total)))
        self.count_label = QLabel("")
        self.count_label.setFont(font(12, 400))
        self.count_label.setStyleSheet(f"color:{C.MUTED};")
        summary_row.addWidget(self.count_label)
        summary_row.addStretch(1)
        distribute = QPushButton("Distribute remainder")
        distribute.setProperty("role", "action")
        distribute.setCursor(Qt.CursorShape.PointingHandCursor)
        distribute.setFont(font(12, 400))
        distribute.clicked.connect(self._distribute_remainder)
        summary_row.addWidget(distribute)
        root.addLayout(summary_row)

        self.bar = _SplitDistributionBar()
        root.addWidget(self.bar)

        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(9, 0, 9, 0)
        header_layout.setSpacing(9)
        for text, width in (
            ("", 9),
            ("Category", 220),
            ("Memo", 0),
            ("Tags", 135),
            ("Amount", 126),
            ("%", 44),
            ("", 28),
        ):
            label = QLabel(text)
            label.setFont(font(10, 600))
            label.setStyleSheet(f"color:{C.MUTED};")
            if width:
                label.setFixedWidth(width)
            if text in ("Amount", "%"):
                label.setAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
            header_layout.addWidget(label, 1 if width == 0 else 0)
        root.addWidget(header)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setMaximumHeight(280)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet(
            f"QScrollArea {{ background:transparent; border:none; }}"
        )
        self.rows_widget = QWidget()
        self.rows_widget.setStyleSheet("background:transparent;")
        self.rows_layout = QVBoxLayout(self.rows_widget)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(7)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.rows_widget)
        root.addWidget(self.scroll, 1)

        add_button = QPushButton("+  Add another split")
        add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        add_button.setFont(font(13, 500))
        add_button.setFixedHeight(36)
        add_button.setStyleSheet(
            f"QPushButton {{ background:transparent; border:1px dashed {C.INPUT_BORDER};"
            f" border-radius:{radius(7)}; color:{C.MUTED}; text-align:left; padding-left:12px; }}"
            f"QPushButton:hover {{ background:{C.ROW_HOVER}; color:{C.TEXT}; }}"
        )
        add_button.clicked.connect(lambda: self.add_row(focus=True))
        root.addWidget(add_button)

        self.balance_label = QLabel("")
        self.balance_label.setFont(font(13, 500))
        root.addWidget(self.balance_label)
        root.addStretch(1)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        self.save_button = buttons.addButton(
            "Save split", QDialogButtonBox.ButtonRole.AcceptRole
        )
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setAutoDefault(False)
        self.save_button.setProperty("role", "primary")
        self.save_button.setDefault(True)
        self.save_button.setAutoDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

        initial = list(splits or [])
        if not initial:
            initial = [
                SplitDraft(category_id=None, amount=self.total),
                SplitDraft(category_id=None, amount=0.0),
            ]
        elif len(initial) == 1:
            initial.append(SplitDraft(category_id=None, amount=0.0))
        for split in initial:
            self.add_row(split)
        self._update_state()

    @staticmethod
    def _stat(label_text: str, value: str) -> QWidget:
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        label = QLabel(label_text.upper())
        label.setFont(font(10, 500))
        label.setStyleSheet(f"color:{C.MUTED};")
        value_label = QLabel(value)
        value_label.setFont(font(15, 600))
        value_label.setStyleSheet(f"color:{C.TEXT};")
        layout.addWidget(label)
        layout.addWidget(value_label)
        return box

    def _category_metadata(self, category_id: int | None) -> tuple[str, str, str]:
        for category in self.categories:
            if category.id == category_id:
                return category.full_name, category.color, category.kind
        return "Uncategorized", "", "expense"

    def add_row(
        self, split: SplitDraft | None = None, focus: bool = False
    ) -> SplitEditorRow:
        row = SplitEditorRow(
            self.categories,
            split or SplitDraft(category_id=None, amount=0.0),
            self._update_state,
            self.remove_row,
            self.rows_widget,
        )
        self.rows.append(row)
        self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
        self._update_state()
        if focus:
            row.category_combo.setFocus(Qt.FocusReason.OtherFocusReason)
        return row

    def remove_row(self, row: SplitEditorRow) -> None:
        if len(self.rows) <= 1:
            return
        self.rows.remove(row)
        self.rows_layout.removeWidget(row)
        row.deleteLater()
        self._update_state()

    def _update_state(self) -> None:
        if not self.rows:
            return
        assigned = sum(row.amount_spin.value() for row in self.rows)
        remaining = self.total - assigned
        for row in self.rows:
            row.set_percent(
                (row.amount_spin.value() / self.total * 100)
                if self.total > 0
                else 0.0
            )
            row.set_remove_enabled(len(self.rows) > 1)
        self.count_label.setText(
            f"{len(self.rows)} parts · {money(assigned)} assigned"
        )
        self.bar.set_parts(
            [
                (
                    row.amount_spin.value(),
                    self._category_metadata(row.category_combo.currentData())[1]
                    or C.MUTED,
                )
                for row in self.rows
                if row.amount_spin.value() > 0.005
            ]
        )
        if abs(remaining) <= 0.005:
            self.balance_label.setText(
                f"✓ Balanced · {money(assigned)} of {money(self.total)} assigned"
            )
            self.balance_label.setStyleSheet(f"color:{C.GREEN};")
        elif remaining > 0:
            self.balance_label.setText(
                f"Remaining to assign: {money(remaining)}"
            )
            self.balance_label.setStyleSheet(f"color:{C.WARNING};")
        else:
            self.balance_label.setText(
                f"Over-assigned by {money(-remaining)}"
            )
            self.balance_label.setStyleSheet(f"color:{C.RED_BAR};")

    def _distribute_remainder(self) -> None:
        if not self.rows:
            return
        assigned = sum(row.amount_spin.value() for row in self.rows)
        remaining = round(self.total - assigned, 2)
        if abs(remaining) < 0.005:
            return
        last = self.rows[-1]
        value = round(last.amount_spin.value() + remaining, 2)
        last.amount_spin.setValue(max(0.0, value))

    def _validation_error(self) -> str | None:
        if len(self.rows) < 2:
            return "A split transaction needs at least two allocations."
        for index, row in enumerate(self.rows, start=1):
            if row.category_combo.currentData() is None:
                return f"Choose a category for split {index}."
            if row.amount_spin.value() <= 0.005:
                return f"Enter an amount greater than zero for split {index}."
        assigned = sum(row.amount_spin.value() for row in self.rows)
        if abs(assigned - self.total) > 0.005:
            return (
                f"The split total is {money(assigned)}, but the transaction "
                f"amount is {money(self.total)}."
            )
        return None

    def accept(self) -> None:
        error = self._validation_error()
        if error:
            QMessageBox.warning(self, "Split is not balanced", error)
            return
        self._result = []
        for row in self.rows:
            values = row.values()
            name, color, kind = self._category_metadata(values.category_id)
            values.category_name = name
            values.category_color = color
            values.category_kind = kind
            self._result.append(values)
        super().accept()

    def splits(self) -> list[SplitDraft]:
        return list(self._result)


class TransactionDialog(QDialog):
    def __init__(
        self,
        store: DataStore,
        accounts: list[Account],
        categories: list[Category],
        draft: TransactionDraft | None = None,
        scheduled: bool = False,
        title: str | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.accounts = accounts
        self.categories = categories
        self._scheduled = scheduled
        self._draft: TransactionDraft | None = None
        self._type = "expense"
        self._income_transfer_account_id: int | None = None
        self._income_transfer_source_id: int | None = None
        self._cleared = True
        self._reconciled = False
        self._remind = False
        self._flagged = False
        self._voided = False
        self._transfer_id = draft.transfer_id if draft else None
        self._source = draft.source if draft else ""
        self._splits: list[SplitDraft] = list(draft.splits) if draft else []
        self._loading = draft is not None
        self.currency_code = store.get_setting("currency_code", "MXN") or "MXN"

        self.setWindowTitle(
            title or ("Scheduled Transaction" if scheduled else "Transaction")
        )
        self.setModal(True)
        self.setMinimumWidth(780)
        self.resize(820, 560 if not scheduled else 430)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 32, 14)
        root.setSpacing(10)

        tabs_row = QHBoxLayout()
        tabs_row.addStretch(1)
        tabs_row.addWidget(self._build_type_tabs())
        tabs_row.addStretch(1)
        root.addLayout(tabs_row)

        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat(qt_date_format())
        self.date_edit.setDate(
            QDate.currentDate().addDays(7) if scheduled else QDate.currentDate()
        )
        self.date_edit.setFixedWidth(194)
        root.addWidget(
            self._field_row(
                "Date",
                self.date_edit,
                "Transaction date. Type a date or use the calendar popup.",
                fixed=194,
            )
        )

        self.amount_spin = QDoubleSpinBox()
        self.amount_spin.setDecimals(2)
        self.amount_spin.setRange(-999_999_999.0, 999_999_999.0)
        self.amount_spin.setSingleStep(1.0)
        self.amount_spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.amount_spin.setGroupSeparatorShown(False)
        self.amount_spin.setFixedWidth(194)
        self.amount_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.amount_spin.lineEdit().setMinimumWidth(180)
        self.amount_spin.editingFinished.connect(self._normalize_amount_sign)
        amount_wrap = QWidget()
        amount_layout = QHBoxLayout(amount_wrap)
        amount_layout.setContentsMargins(0, 0, 0, 0)
        amount_layout.setSpacing(8)
        amount_layout.addWidget(self.amount_spin)
        currency = QLabel(self.currency_code)
        currency.setFont(font(13, 400))
        currency.setStyleSheet(f"color:{C.MUTED};")
        amount_layout.addWidget(currency)
        amount_layout.addStretch(1)
        root.addWidget(self._field_row("Amount", amount_wrap))

        self.account_combo = QComboBox()
        for account in accounts:
            self.account_combo.addItem(account.name, account.id)
        self.account_combo.currentIndexChanged.connect(self._account_changed)
        root.addWidget(
            self._field_row(
                "Account",
                self.account_combo,
                "The account this transaction belongs to.",
            )
        )

        self.to_account_row = self._field_row(
            "To account",
            self._build_to_account(),
            "The destination account for an internal transfer.",
        )
        self.to_account_row.setVisible(False)
        root.addWidget(self.to_account_row)

        self.payment_combo = SearchCombo("(none)", auto_match=False)
        payment_choices = [("(none)", "")]
        presets = [
            "Cash",
            "Credit card",
            "Debit card",
            "Bank transfer",
            "Check",
            "Direct debit",
            "Standing order",
            "Electronic payment",
            "Deposit",
            "Financial institution fee",
        ]
        seen = {""}
        for item in presets + store.payments():
            if item and item not in seen:
                payment_choices.append((item, item))
                seen.add(item)
        self.payment_combo.set_choices(payment_choices)
        self.payment_row = self._field_row("Payment", self.payment_combo, fixed=380)
        root.addWidget(self.payment_row)

        self.number_edit = QLineEdit()
        self.number_edit.setPlaceholderText("Cheque, invoice or reference number")
        self.number_edit.setFixedWidth(380)
        self.number_row = self._field_row("Number", self.number_edit, fixed=380)
        root.addWidget(self.number_row)

        self.payee_combo = SearchCombo("Type to search or add a payee", auto_match=False)
        self.payee_combo.set_choices([(p, p) for p in store.payees()], select_first=False)
        self.payee_row = self._field_row(
            "Payee",
            self.payee_combo,
            "Who paid or was paid. Start typing to search existing payees.",
        )
        root.addWidget(self.payee_row)

        self.category_combo = SearchCombo(
            "Type a category, or Parent : Child to add one",
            keep_text_unselected=True,
        )
        self._rebuild_categories("expense")
        self.category_row = self._field_row(
            "Category",
            self.category_combo,
            "Start typing to filter and choose a match. Text that is not in the "
            "list becomes a new category when you save; type Parent : Child to "
            "create a subcategory.",
        )
        root.addWidget(self.category_row)
        self.payee_combo.currentTextChanged.connect(self._payee_changed)

        split_wrap = QWidget()
        split_layout = QHBoxLayout(split_wrap)
        split_layout.setContentsMargins(0, 0, 0, 0)
        split_layout.setSpacing(8)
        self.split_summary = QLabel("One category")
        self.split_summary.setFont(font(12, 400))
        self.split_summary.setStyleSheet(f"color:{C.MUTED};")
        split_layout.addWidget(self.split_summary, 1)
        self.clear_split_button = QPushButton("Remove split")
        self.clear_split_button.setProperty("role", "action")
        self.clear_split_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_split_button.setFont(font(12, 400))
        self.clear_split_button.setAutoDefault(False)
        self.clear_split_button.clicked.connect(self._clear_split)
        self.clear_split_button.setVisible(False)
        split_layout.addWidget(self.clear_split_button)
        self.split_button = QPushButton("Split…")
        self.split_button.setProperty("role", "action")
        self.split_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.split_button.setFont(font(12, 400))
        self.split_button.setAutoDefault(False)
        self.split_button.clicked.connect(self.open_split_dialog)
        split_layout.addWidget(self.split_button)
        self.split_row = self._field_row(
            "Split",
            split_wrap,
            "Divide this transaction across several categories. The split "
            "total must match the transaction amount.",
        )
        root.addWidget(self.split_row)

        self.status_row = self._build_status_row()
        root.addWidget(self.status_row)

        self.memo_edit = QLineEdit()
        self.memo_edit.setPlaceholderText("Optional note")
        root.addWidget(
            self._field_row("Memo", self.memo_edit, "Optional free-text note.")
        )

        self.tags_combo = SearchCombo("Space-separated tags", auto_match=False)
        self.tags_combo.set_choices([(t, t) for t in store.tags()], select_first=False)
        self.tags_row = self._field_row(
            "Tags",
            self.tags_combo,
            "Tags separated by spaces, e.g. work travel.",
        )
        root.addWidget(self.tags_row)

        root.addStretch(1)

        bottom = QHBoxLayout()
        hint = QLabel(
            "Enter saves · Tab moves · Alt/Ctrl+E/I type"
            if scheduled
            else "Enter saves · Tab moves · Alt/Ctrl+E/I/T type · Ctrl+0–5 status · Ctrl+R reconcile"
        )
        hint.setFont(font(11, 400))
        hint.setStyleSheet(f"color:{C.MUTED_DARK};")
        bottom.addWidget(hint)
        bottom.addStretch(1)

        buttons = QDialogButtonBox()
        self.cancel_button = buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.setAutoDefault(False)
        self.ok_button = buttons.addButton(
            "Schedule" if scheduled else "OK",
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        self.ok_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ok_button.setProperty("role", "primary")
        self.ok_button.setDefault(True)
        self.ok_button.setAutoDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self._save)
        bottom.addWidget(buttons)
        root.addLayout(bottom)

        if scheduled:
            for widget in (
                self.payment_row,
                self.number_row,
                self.status_row,
                self.tags_row,
                self.split_row,
            ):
                widget.setVisible(False)
            self.type_buttons["transfer"].setVisible(False)

        self._type_shortcuts()
        self._status_shortcuts()
        self._wire_enter()
        self._set_tab_order()

        if draft is not None:
            self._populate(draft)
        else:
            self._set_type("expense", adjust_amount=False)
            self.amount_spin.setValue(0.0)
            self.payment_combo.setCurrentIndex(0)
            self.date_edit.setFocus()
            self._sync_status_buttons()
        self._sync_split_ui()
        self._sync_type_labels()

    # ------------------------------------------------------------------ pieces
    def _build_type_tabs(self) -> QWidget:
        tabs = QWidget()
        tabs.setObjectName("typeTabs")
        layout = QHBoxLayout(tabs)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.type_group = QButtonGroup(self)
        self.type_group.setExclusive(True)
        self.type_buttons: dict[str, QPushButton] = {}
        for index, (key, text) in enumerate(
            (("expense", "Expense"), ("income", "Income"), ("transfer", "Transfer"))
        ):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setProperty("typeTab", True)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(31)
            button.setMinimumWidth(92)
            button.setToolTip(
                f"{text} (Alt+{text[0]})"
            )
            if index == 2:
                button.setStyleSheet("border-right: none;")
            button.clicked.connect(lambda _checked=False, k=key: self._set_type(k))
            self.type_group.addButton(button, index)
            self.type_buttons[key] = button
            layout.addWidget(button)
        tabs.setStyleSheet(
            f"""
            QWidget#typeTabs {{
                background: {C.PANEL};
                border: 1px solid {C.INPUT_BORDER};
                border-radius: 4px;
            }}
            QPushButton[typeTab="true"] {{
                background: transparent;
                border: none;
                border-right: 1px solid {C.INPUT_BORDER};
                border-radius: 0px;
                padding: 5px 20px;
                color: {C.TEXT_SOFT};
                font-size: 14px;
            }}
            QPushButton[typeTab="true"]:checked {{
                background: {C.TAB_ACTIVE_BG};
                color: {C.TEXT};
                font-weight: {role_weight("emphasis")};
            }}
            """
        )
        return tabs

    def _build_to_account(self) -> QComboBox:
        self.to_account_combo = QComboBox()
        for account in self.accounts:
            self.to_account_combo.addItem(account.name, account.id)
        return self.to_account_combo

    def _field_row(
        self,
        label_text: str,
        widget: QWidget,
        info_text: str | None = None,
        fixed: int | None = None,
    ) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        label = QLabel(f"{label_text}:")
        label.setFixedWidth(78)
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        label.setFont(font(13, 400))
        label.setStyleSheet(f"color:{C.MUTED};")
        layout.addWidget(label)
        if fixed is not None:
            widget.setFixedWidth(fixed)
        layout.addWidget(widget, 0 if fixed is not None else 1)
        if info_text:
            layout.addWidget(_info_button(info_text, self))
        if fixed is not None:
            layout.addStretch(1)
        return row

    def _build_status_row(self) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        label = QLabel("Status:")
        label.setFixedWidth(78)
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        label.setFont(font(13, 400))
        label.setStyleSheet(f"color:{C.MUTED};")
        layout.addWidget(label)

        box = QWidget()
        box.setStyleSheet(
            f"""
            QToolButton {{
                background: {C.INPUT_BG};
                border: 1px solid {C.INPUT_BORDER};
                border-radius: 3px;
                padding: 2px;
            }}
            QToolButton:hover {{ background: {C.ROW_HOVER}; }}
            QToolButton:checked {{
                background: {C.TAB_ACTIVE_BG};
                border-color: {C.FOCUS_BORDER};
            }}
            """
        )
        box_layout = QHBoxLayout(box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        box_layout.setSpacing(4)

        definitions = [
            ("none", QIcon(), "No status (Ctrl+0)"),
            ("flagged", _drawer_icon(draw_flag, C.WARNING), "Flagged (Ctrl+1)"),
            ("cleared", _drawer_icon(draw_check_circle, CLEARED), "Cleared (Ctrl+2)"),
            ("reconciled", _drawer_icon(draw_reconciled, C.RECONCILED), "Reconciled (Ctrl+3)"),
            ("remind", _drawer_icon(draw_bell, C.WARNING), "Remind (Ctrl+4)"),
            ("voided", _drawer_icon(draw_void, C.MUTED_DARK), "Voided (Ctrl+5)"),
        ]
        self.status_buttons: dict[str, QToolButton] = {}
        for key, icon, tooltip in definitions:
            button = QToolButton()
            button.setCheckable(True)
            button.setFixedSize(32, 28)
            button.setIcon(icon)
            button.setIconSize(QSize(17, 17))
            button.setToolTip(tooltip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _checked=False, k=key: self._status_clicked(k))
            self.status_buttons[key] = button
            box_layout.addWidget(button)
        layout.addWidget(box)
        layout.addStretch(1)
        return row

    # ------------------------------------------------------------------- type
    def _type_shortcuts(self) -> None:
        for key, alt, ctrl in (
            ("expense", "Alt+E", "Ctrl+E"),
            ("income", "Alt+I", "Ctrl+I"),
            ("transfer", "Alt+T", "Ctrl+T"),
        ):
            for sequence in (alt, ctrl):
                shortcut = QShortcut(QKeySequence(sequence), self)
                shortcut.activated.connect(
                    lambda k=key: self._set_type(k)
                )

    def _status_shortcuts(self) -> None:
        for key, sequence in (
            ("none", "Ctrl+0"),
            ("flagged", "Ctrl+1"),
            ("cleared", "Ctrl+2"),
            ("reconciled", "Ctrl+3"),
            ("remind", "Ctrl+4"),
            ("voided", "Ctrl+5"),
        ):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(lambda k=key: self._shortcut_status(k))
        if not self._scheduled:
            shortcut = QShortcut(QKeySequence("Ctrl+R"), self)
            shortcut.activated.connect(self._reconcile_shortcut)

    def _reconcile_shortcut(self) -> None:
        if not self._scheduled:
            self._shortcut_status("reconciled")

    def _reverse_transfer_accounts(self) -> None:
        """Make the current account the destination of the transfer."""
        account_id = self.account_combo.currentData()
        to_account_id = self.to_account_combo.currentData()
        if to_account_id is None or to_account_id == account_id:
            return
        self._income_transfer_account_id = account_id
        self._income_transfer_source_id = to_account_id
        for combo, value in (
            (self.account_combo, to_account_id),
            (self.to_account_combo, account_id),
        ):
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)

    def _restore_income_account(self) -> None:
        """Return to the income account when leaving a reversed transfer."""
        original = self._income_transfer_account_id
        source = self._income_transfer_source_id
        self._income_transfer_account_id = None
        self._income_transfer_source_id = None
        if original is None or self.account_combo.currentData() != source:
            return
        index = self.account_combo.findData(original)
        if index >= 0:
            self.account_combo.setCurrentIndex(index)

    def _selected_credit_card(self) -> bool:
        account_id = self.account_combo.currentData()
        return any(
            account.id == account_id and account.kind == "Credit card"
            for account in self.accounts
        )

    def _account_changed(self, _index: int) -> None:
        if self._loading:
            return
        self._sync_type_labels()
        self._normalize_amount_sign()

    def _sync_type_labels(self) -> None:
        credit_card = self._selected_credit_card()
        labels = {
            "expense": ("Charge", "Alt+E")
            if credit_card
            else ("Expense", "Alt+E"),
            "income": ("Payment", "Alt+I")
            if credit_card
            else ("Income", "Alt+I"),
            "transfer": ("Transfer", "Alt+T"),
        }
        for key, (text, shortcut) in labels.items():
            button = self.type_buttons.get(key)
            if button is not None:
                button.setText(text)
                button.setToolTip(f"{text} ({shortcut})")

    def _set_type(self, kind: str, adjust_amount: bool = True) -> None:
        if kind == "transfer" and self._scheduled:
            return
        previous = self._type
        self._type = kind
        if previous != kind and self._splits and not self._loading:
            self._splits = []
        button = self.type_buttons.get(kind)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        is_transfer = kind == "transfer"
        if is_transfer:
            if adjust_amount:
                self.amount_spin.setValue(abs(self.amount_spin.value()))
            self.payee_row.setVisible(False)
            self.category_row.setVisible(False)
            self.to_account_row.setVisible(True)
            if self.to_account_combo.currentData() in (None, self.account_combo.currentData()):
                for i in range(self.to_account_combo.count()):
                    if self.to_account_combo.itemData(i) != self.account_combo.currentData():
                        self.to_account_combo.setCurrentIndex(i)
                        break
            if previous == "income" and not self._loading:
                self._reverse_transfer_accounts()
            self._ensure_transfer_tag()
            self.category_combo.setCurrentIndex(0)
        else:
            if previous == "transfer" and not self._loading:
                self._restore_income_account()
            self.payee_row.setVisible(True)
            self.category_row.setVisible(True)
            self.to_account_row.setVisible(False)
            if adjust_amount:
                value = abs(self.amount_spin.value())
                if kind == "expense":
                    self.amount_spin.setValue(
                        value if self._selected_credit_card() else -value
                    )
                else:
                    self.amount_spin.setValue(
                        -value if self._selected_credit_card() else value
                    )
            self._rebuild_categories(
                kind, preserve_text=self._loading or previous == kind
            )
            if not self._loading and previous != kind:
                self._prefill_category_from_payee()
        if hasattr(self, "split_row"):
            self.split_row.setVisible(not is_transfer and not self._scheduled)
            self._sync_split_ui()

    def _category_is_empty_or_uncategorized(self) -> bool:
        if self._splits:
            return False
        if self.category_combo.currentData() is not None:
            return False
        text = self.category_combo.currentText().strip()
        return not text or text.casefold() == "uncategorized"

    def _prefill_category_from_payee(
        self, payee: str | None = None
    ) -> None:
        if (
            self._loading
            or self._type == "transfer"
            or not self._category_is_empty_or_uncategorized()
        ):
            return
        name = (
            self.payee_combo.currentText() if payee is None else payee
        ).strip()
        if not name:
            return
        category_id = self.store.payee_default_category(name, self._type)
        if category_id is None:
            return
        index = self.category_combo.findData(category_id)
        if index < 0:
            return
        self.category_combo.setCurrentIndex(index)
        self.category_combo.setEditText(self.category_combo.itemText(index))

    def _payee_changed(self, text: str) -> None:
        self._prefill_category_from_payee(text)

    def _rebuild_categories(
        self, kind: str, preserve_text: bool = True
    ) -> None:
        current = self.category_combo.currentData()
        current_text = self.category_combo.currentText().strip()
        choices = [("Uncategorized", None)]
        for category in ordered_categories(self.categories):
            if category.kind == kind:
                choices.append((category.full_name, category.id))
        self.category_combo.set_choices(choices, preserve_text=preserve_text)
        if preserve_text and current_text:
            return
        index = self.category_combo.findData(current)
        if index < 0:
            index = 0
        self.category_combo.setCurrentIndex(index)
        self.category_combo.setEditText(self.category_combo.itemText(index))

    # ------------------------------------------------------------------ split
    def _sync_split_ui(self) -> None:
        has_split = bool(self._splits)
        if not hasattr(self, "split_button"):
            return
        self.category_combo.setEnabled(not has_split)
        if has_split:
            total = sum(abs(split.amount) for split in self._splits)
            self.category_combo.setEditText(f"Split · {len(self._splits)} parts")
            self.split_summary.setText(
                f"{len(self._splits)} parts · {money(total)} assigned"
            )
            self.split_button.setText("Edit split…")
            self.clear_split_button.setVisible(True)
        else:
            self.split_summary.setText("One category")
            self.split_button.setText("Split…")
            self.clear_split_button.setVisible(False)

    def open_split_dialog(self) -> None:
        if self._type == "transfer":
            return
        total = abs(self.amount_spin.value())
        if total < 0.005:
            QMessageBox.warning(
                self, "Missing amount", "Enter the transaction amount first."
            )
            return
        initial = list(self._splits)
        if not initial:
            initial = [
                SplitDraft(
                    category_id=self.category_combo.resolved_data(),
                    amount=total,
                ),
                SplitDraft(category_id=None, amount=0.0),
            ]
        dialog = SplitDialog(
            self.store,
            [category for category in self.categories if category.kind == self._type],
            total,
            initial,
            self.currency_code,
            self,
        )
        if dialog.exec() == SplitDialog.DialogCode.Accepted:
            self._splits = dialog.splits()
            self._sync_split_ui()

    def _clear_split(self) -> None:
        self._splits = []
        self._rebuild_categories(self._type, preserve_text=False)
        self._sync_split_ui()

    def _normalize_amount_sign(self) -> None:
        credit_card = self._selected_credit_card()
        if self._type == "expense":
            self.amount_spin.setValue(
                abs(self.amount_spin.value())
                if credit_card
                else -abs(self.amount_spin.value())
            )
        elif self._type in ("income", "transfer"):
            self.amount_spin.setValue(
                -abs(self.amount_spin.value())
                if credit_card and self._type == "income"
                else abs(self.amount_spin.value())
            )

    def _ensure_transfer_tag(self) -> None:
        if self._type != "transfer":
            return
        current = self.tags_combo.resolved_text().strip()
        tagged = with_transfer_tag(current)
        if tagged != current:
            self.tags_combo.setEditText(tagged)

    # ----------------------------------------------------------------- status
    def _status_clicked(self, key: str) -> None:
        if key == "none":
            self._cleared = self._reconciled = self._remind = self._flagged = False
            self._voided = False
        elif key == "flagged":
            self._flagged = self.status_buttons["flagged"].isChecked()
        elif key == "cleared":
            if self.status_buttons["cleared"].isChecked():
                self._cleared = True
                self._reconciled = False
                self._voided = False
            else:
                self._cleared = False
                self._reconciled = False
        elif key == "reconciled":
            if self.status_buttons["reconciled"].isChecked():
                self._cleared = True
                self._reconciled = True
                self._voided = False
            else:
                self._reconciled = False
                self._cleared = False
        elif key == "remind":
            self._remind = self.status_buttons["remind"].isChecked()
        elif key == "voided":
            self._voided = self.status_buttons["voided"].isChecked()
            if self._voided:
                self._cleared = False
                self._reconciled = False
        self._sync_status_buttons()

    def _shortcut_status(self, key: str) -> None:
        if key == "none":
            self._cleared = self._reconciled = self._remind = self._flagged = False
            self._voided = False
        elif key == "cleared":
            self._cleared, self._reconciled, self._voided = True, False, False
        elif key == "reconciled":
            self._cleared, self._reconciled, self._voided = True, True, False
        elif key == "remind":
            self._remind = not self._remind
        elif key == "flagged":
            self._flagged = not self._flagged
        elif key == "voided":
            self._voided = not self._voided
            if self._voided:
                self._cleared = False
                self._reconciled = False
        self._sync_status_buttons()

    def _sync_status_buttons(self) -> None:
        if not hasattr(self, "status_buttons"):
            return
        states = {
            "none": not (
                self._cleared
                or self._reconciled
                or self._remind
                or self._flagged
                or self._voided
            ),
            "flagged": self._flagged,
            "cleared": self._cleared and not self._reconciled and not self._voided,
            "reconciled": self._reconciled and not self._voided,
            "remind": self._remind,
            "voided": self._voided,
        }
        for key, state in states.items():
            button = self.status_buttons[key]
            button.blockSignals(True)
            button.setChecked(state)
            button.blockSignals(False)

    # ------------------------------------------------------------------ enter
    def _wire_enter(self) -> None:
        targets: list[QWidget] = [self, self.cancel_button, self.ok_button]
        for widget in (
            self.date_edit,
            self.amount_spin,
            self.account_combo,
            self.to_account_combo,
            self.payment_combo,
            self.number_edit,
            self.payee_combo,
            self.category_combo,
            self.memo_edit,
            self.tags_combo,
        ):
            targets.append(widget)
            line_edit = getattr(widget, "lineEdit", lambda: None)()
            if line_edit is not None:
                targets.append(line_edit)
        targets.extend(self.status_buttons.values())
        for target in targets:
            target.installEventFilter(self)

    def _apply_popup_completion(self, obj) -> bool:
        for combo in (
            self.payment_combo,
            self.payee_combo,
            self.category_combo,
            self.tags_combo,
        ):
            if obj is combo.lineEdit() and combo.select_popup_completion():
                return True
        return False

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            if event.modifiers() in (
                Qt.KeyboardModifier.NoModifier,
                Qt.KeyboardModifier.KeypadModifier,
            ):
                if self._apply_popup_completion(obj):
                    return True
                self._commit_editors()
                self._save()
                return True
        return super().eventFilter(obj, event)

    def _commit_editors(self) -> None:
        self.date_edit.interpretText()
        self.amount_spin.interpretText()
        for combo in (
            self.payment_combo,
            self.payee_combo,
            self.category_combo,
            self.tags_combo,
        ):
            combo.commit_completion()

    def _set_tab_order(self) -> None:
        order = [
            self.date_edit,
            self.amount_spin,
            self.account_combo,
            self.to_account_combo,
            self.payment_combo,
            self.number_edit,
            self.payee_combo,
            self.category_combo,
            self.split_button,
            self.clear_split_button,
            self.memo_edit,
            self.tags_combo,
            self.cancel_button,
            self.ok_button,
        ]
        for first, second in zip(order, order[1:]):
            self.setTabOrder(first, second)

    # ---------------------------------------------------------------- populate
    def _populate(self, draft: TransactionDraft) -> None:
        if draft.transfer_account_id is not None or draft.transfer_id:
            kind = "transfer"
        else:
            kind = "expense" if draft.amount < 0 else "income"
        self._set_type(kind, adjust_amount=False)

        self.date_edit.setDate(QDate.fromString(draft.date, "yyyy-MM-dd"))
        account_index = self.account_combo.findData(draft.account_id)
        if account_index >= 0:
            self.account_combo.setCurrentIndex(account_index)
        if draft.transfer_account_id is not None:
            to_index = self.to_account_combo.findData(draft.transfer_account_id)
            if to_index >= 0:
                self.to_account_combo.setCurrentIndex(to_index)

        self.amount_spin.setValue(
            -draft.amount if self._selected_credit_card() else draft.amount
        )
        self.payment_combo.setEditText(draft.payment or "(none)")
        payment_index = self.payment_combo.findText(draft.payment or "(none)")
        if payment_index >= 0:
            self.payment_combo.setCurrentIndex(payment_index)
        self.number_edit.setText(draft.number)
        self._set_combo_text(self.payee_combo, draft.payee)
        self._set_combo_text(self.tags_combo, draft.tags)
        self._ensure_transfer_tag()
        # Category belongs to the type; select it by id after the choices exist.
        category_index = self.category_combo.findData(draft.category_id)
        if category_index >= 0:
            self.category_combo.setCurrentIndex(category_index)
        self.memo_edit.setText(draft.memo)

        if draft.voided:
            self._cleared = False
            self._reconciled = False
            self._voided = True
        else:
            self._cleared = draft.reconciled or draft.cleared
            self._reconciled = draft.reconciled
            self._voided = False
        self._remind = draft.remind
        self._flagged = draft.flagged
        self._sync_status_buttons()
        self._normalize_amount_sign()
        self._loading = False
        self._sync_split_ui()
        self.date_edit.setFocus()

    @staticmethod
    def _set_combo_text(combo: SearchCombo, text: str) -> None:
        index = combo.findText(text, Qt.MatchFlag.MatchExactly)
        if index >= 0:
            combo.setCurrentIndex(index)
            combo.setEditText(text)
        elif text:
            combo.setEditText(text)

    # -------------------------------------------------------------------- save
    def _save(self) -> None:
        self._commit_editors()
        amount = self.amount_spin.value()
        if abs(amount) < 0.005:
            QMessageBox.warning(self, "Missing amount", "Enter an amount before saving.")
            return
        account_id = self.account_combo.currentData()
        if account_id is None:
            QMessageBox.warning(self, "Missing account", "Choose an account.")
            return

        transfer_account_id = None
        if self._type == "transfer":
            transfer_account_id = self.to_account_combo.currentData()
            if transfer_account_id is None or transfer_account_id == account_id:
                QMessageBox.warning(
                    self,
                    "Invalid transfer",
                    "Choose a different destination account.",
                )
                return
            payee = "Transfer"
            category_id = None
            signed_amount = -abs(amount)
        else:
            payee = self.payee_combo.resolved_text()
            if self._splits:
                category_id = None
            else:
                category_id = self.category_combo.resolved_data()
                typed_category = self.category_combo.resolved_text()
                if (
                    category_id is None
                    and typed_category
                    and typed_category.casefold() != "uncategorized"
                ):
                    try:
                        category_id = self.store.ensure_category(
                            typed_category, self._type
                        )
                    except ValueError as error:
                        QMessageBox.warning(self, "Invalid category", str(error))
                        return
                    # Pick up the new category so the combo reflects it now.
                    self.categories = self.store.categories()
                    self._rebuild_categories(self._type)
                    index = self.category_combo.findData(category_id)
                    if index >= 0:
                        self.category_combo.setCurrentIndex(index)
            signed_amount = -abs(amount) if self._type == "expense" else abs(amount)

        splits: list[SplitDraft] = []
        if self._splits and self._type != "transfer":
            if len(self._splits) < 2:
                QMessageBox.warning(
                    self,
                    "Split is not balanced",
                    "A split transaction needs at least two allocations.",
                )
                return
            for index, split in enumerate(self._splits, start=1):
                if split.category_id is None:
                    QMessageBox.warning(
                        self,
                        "Split is not balanced",
                        f"Choose a category for split {index}.",
                    )
                    return
                if abs(split.amount) <= 0.005:
                    QMessageBox.warning(
                        self,
                        "Split is not balanced",
                        f"Enter an amount greater than zero for split {index}.",
                    )
                    return
            assigned = sum(abs(split.amount) for split in self._splits)
            if abs(assigned - abs(signed_amount)) > 0.005:
                QMessageBox.warning(
                    self,
                    "Split is not balanced",
                    f"The split total is {money(assigned)}, but the "
                    f"transaction amount is {money(abs(signed_amount))}.",
                )
                return
            sign = -1 if signed_amount < 0 else 1
            for split in self._splits:
                name = split.category_name
                color = split.category_color
                kind = split.category_kind or self._type
                if not name:
                    match = next(
                        (
                            category
                            for category in self.categories
                            if category.id == split.category_id
                        ),
                        None,
                    )
                    if match is not None:
                        name, color, kind = match.full_name, match.color, match.kind
                splits.append(
                    SplitDraft(
                        id=split.id,
                        category_id=split.category_id,
                        amount=sign * abs(split.amount),
                        memo=split.memo.strip(),
                        tags=split.tags.strip(),
                        category_name=name,
                        category_color=color,
                        category_kind=kind,
                    )
                )

        cleared = self._cleared
        reconciled = self._reconciled
        if self._scheduled:
            cleared = True
            reconciled = False
        tags = self.tags_combo.resolved_text().strip()
        if self._type == "transfer":
            tags = with_transfer_tag(tags)
        self._draft = TransactionDraft(
            date=self.date_edit.date().toString("yyyy-MM-dd"),
            account_id=account_id,
            payee=payee,
            category_id=category_id,
            amount=signed_amount,
            memo=self.memo_edit.text().strip(),
            cleared=cleared,
            reconciled=reconciled,
            remind=self._remind if not self._scheduled else False,
            flagged=self._flagged if not self._scheduled else False,
            voided=self._voided if not self._scheduled else False,
            payment=self.payment_combo.resolved_text().strip()
            if self.payment_combo.resolved_text().strip() != "(none)"
            else "",
            number=self.number_edit.text().strip(),
            tags=tags,
            source=self._source,
            transfer_account_id=transfer_account_id,
            transfer_id=self._transfer_id if transfer_account_id is not None else None,
            scheduled=self._scheduled,
            splits=splits,
        )
        super().accept()

    def draft(self) -> TransactionDraft | None:
        return self._draft


class AccountDialog(QDialog):
    def __init__(
        self,
        account: Account | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.account = account
        self.setWindowTitle("Edit Account" if account else "New Account")
        self.setModal(True)
        self.setMinimumWidth(420)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        heading = QLabel("Edit account" if account else "Add an account")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(16)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Account name")
        form.addRow("Name", self.name_edit)

        self.kind_combo = QComboBox()
        for label in KIND_LABELS:
            self.kind_combo.addItem(label, label)
        self.kind_combo.currentIndexChanged.connect(self._kind_changed)
        form.addRow("Type", self.kind_combo)

        self.opening_spin = QDoubleSpinBox()
        self.opening_spin.setPrefix("$ ")
        self.opening_spin.setRange(-999_999_999.0, 999_999_999.0)
        self.opening_spin.setDecimals(2)
        self.opening_spin.setGroupSeparatorShown(True)
        form.addRow("Opening balance", self.opening_spin)

        self.duplicate_window_check = QCheckBox("Use a date window")
        form.addRow("Duplicates", self.duplicate_window_check)
        self.duplicate_window_days = QSpinBox()
        self.duplicate_window_days.setRange(1, 365)
        self.duplicate_window_days.setSuffix(" days")
        self.duplicate_window_days.setValue(7)
        self.duplicate_window_days.setEnabled(False)
        self.duplicate_window_check.toggled.connect(
            self.duplicate_window_days.setEnabled
        )
        form.addRow("Window size", self.duplicate_window_days)
        root.addLayout(form)

        self.note = QLabel(
            "Balances are computed from the opening balance plus all "
            "transactions."
        )
        self.note.setWordWrap(True)
        self.note.setFont(font(12, 400))
        self.note.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(self.note)
        self.duplicate_note = QLabel(
            "With a window, the import preview treats the same memo "
            "(or payee) and amount as a duplicate within the chosen days."
        )
        self.duplicate_note.setWordWrap(True)
        self.duplicate_note.setFont(font(11, 400))
        self.duplicate_note.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(self.duplicate_note)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        save = buttons.addButton("Save account", QDialogButtonBox.ButtonRole.AcceptRole)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        save.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setAutoDefault(False)
        cancel.setDefault(False)
        save.setProperty("role", "primary")
        save.setAutoDefault(True)
        save.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self._save)
        root.addWidget(buttons)

        if account:
            self.name_edit.setText(account.name)
            index = self.kind_combo.findData(account.kind)
            if index >= 0:
                self.kind_combo.setCurrentIndex(index)
            self.opening_spin.setValue(
                -account.opening
                if account.kind == "Credit card"
                else account.opening
            )
            self.duplicate_window_check.setChecked(
                account.duplicate_window_enabled
            )
            self.duplicate_window_days.setValue(
                max(1, account.duplicate_window_days)
            )
            self.duplicate_window_days.setEnabled(
                account.duplicate_window_enabled
            )
        self._kind_changed()

    def _kind_changed(self, _index: int | None = None) -> None:
        if self.kind_combo.currentData() == "Credit card":
            self.note.setText(
                "Enter the amount you owe as a positive number. It is stored "
                "as a liability and shown as debt in the account list."
            )
        else:
            self.note.setText(
                "Balances are computed from the opening balance plus all "
                "transactions."
            )

    def _save(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Missing name", "Give the account a name.")
            return
        super().accept()

    def values(self) -> tuple[str, str, float, bool, int]:
        kind = self.kind_combo.currentData()
        opening = self.opening_spin.value()
        if kind == "Credit card":
            opening = -opening
        return (
            self.name_edit.text().strip(),
            kind,
            opening,
            self.duplicate_window_check.isChecked(),
            self.duplicate_window_days.value(),
        )


class DateRangeDialog(QDialog):
    """Ask for a custom start and end date."""

    def __init__(
        self,
        start: date,
        end: date,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Custom date range")
        self.setModal(True)
        self.setMinimumWidth(380)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        heading = QLabel("Custom date range")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        note = QLabel("Show transactions dated inside this range, inclusive.")
        note.setWordWrap(True)
        note.setFont(font(12, 400))
        note.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(note)

        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(16)
        self.start_edit = QDateEdit(QDate(start.year, start.month, start.day))
        self.end_edit = QDateEdit(QDate(end.year, end.month, end.day))
        for editor in (self.start_edit, self.end_edit):
            editor.setCalendarPopup(True)
            editor.setDisplayFormat(qt_date_format())
            editor.setFixedWidth(170)
        form.addRow("From", self.start_edit)
        form.addRow("To", self.end_edit)
        root.addLayout(form)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        apply = buttons.addButton("Apply", QDialogButtonBox.ButtonRole.AcceptRole)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        apply.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setAutoDefault(False)
        cancel.setDefault(False)
        apply.setProperty("role", "primary")
        apply.setAutoDefault(True)
        apply.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

    def values(self) -> tuple[date, date]:
        start = self.start_edit.date()
        end = self.end_edit.date()
        return (
            date(start.year(), start.month(), start.day()),
            date(end.year(), end.month(), end.day()),
        )

    def accept(self) -> None:
        start, end = self.values()
        if start > end:
            QMessageBox.warning(
                self,
                "Invalid date range",
                "The start date must be on or before the end date.",
            )
            return
        super().accept()


class BulkEditDialog(QDialog):
    """Change fields shared by several selected ledger transactions."""

    def __init__(
        self,
        store: DataStore,
        categories: list[Category],
        count: int,
        parent: QWidget | None = None,
        *,
        rows: list[TransactionRow] | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.count = count
        self.rows = list(rows or [])
        self.setWindowTitle(f"Edit {count} transactions")
        self.setModal(True)
        self.setMinimumWidth(590)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        heading = QLabel(f"Edit {count} transactions")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        note = QLabel(
            "Tick only the fields you want to change. Every other value is kept "
            "exactly as it is, and dates, amounts and accounts are not touched. "
            "Fields with different selected values are marked and will be "
            "overwritten."
        )
        note.setWordWrap(True)
        note.setFont(font(12, 400))
        note.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(note)

        form = QFormLayout()
        form.setVerticalSpacing(9)
        form.setHorizontalSpacing(16)
        form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )

        self.payee_combo = SearchCombo("Type a payee", auto_match=False)
        self.payee_combo.set_choices(
            [(payee, payee) for payee in store.payees()], select_first=False
        )
        self.payee_check, payee_row, self.payee_mixed = self._edit_row(
            self.payee_combo, "Replace the payee on every selected transaction"
        )
        form.addRow("Payee:", payee_row)

        self.category_combo = QComboBox()
        self.category_combo.addItem("Uncategorized", None)
        for category in ordered_categories(categories):
            self.category_combo.addItem(category.full_name, category.id)
        self.category_check, category_row, self.category_mixed = self._edit_row(
            self.category_combo, "Replace the category on every selected transaction"
        )
        form.addRow("Category:", category_row)

        self.payment_combo = SearchCombo("(none)", auto_match=False)
        payment_choices = [("(none)", "")]
        presets = [
            "Cash",
            "Credit card",
            "Debit card",
            "Bank transfer",
            "Check",
            "Direct debit",
            "Standing order",
            "Electronic payment",
            "Deposit",
            "Financial institution fee",
        ]
        seen = {""}
        for item in presets + store.payments():
            if item and item not in seen:
                payment_choices.append((item, item))
                seen.add(item)
        self.payment_combo.set_choices(payment_choices)
        self.payment_check, payment_row, self.payment_mixed = self._edit_row(
            self.payment_combo, "Replace the payment method on every selected transaction"
        )
        form.addRow("Payment:", payment_row)

        self.number_edit = QLineEdit()
        self.number_edit.setPlaceholderText("Cheque, invoice or reference number")
        self.number_check, number_row, self.number_mixed = self._edit_row(
            self.number_edit, "Replace the reference number on every selected transaction"
        )
        form.addRow("Number:", number_row)

        tags_field = QWidget()
        tags_layout = QHBoxLayout(tags_field)
        tags_layout.setContentsMargins(0, 0, 0, 0)
        tags_layout.setSpacing(6)
        self.tags_combo = SearchCombo("Space-separated tags", auto_match=False)
        self.tags_combo.set_choices(
            [(tag, tag) for tag in store.tags()], select_first=False
        )
        tags_layout.addWidget(self.tags_combo, 1)
        self.tags_mode = QComboBox()
        self.tags_mode.addItem("Set to", "set")
        self.tags_mode.addItem("Add to", "add")
        self.tags_mode.setFixedWidth(108)
        self.tags_mode.setToolTip(
            "Set replaces the current tags; Add appends this text to them."
        )
        self.tags_mode.currentIndexChanged.connect(self._update_mixed_labels)
        tags_layout.addWidget(self.tags_mode)
        self.tags_check, tags_row, self.tags_mixed = self._edit_row(
            tags_field, "Change tags on every selected transaction"
        )
        form.addRow("Tags:", tags_row)

        self.memo_edit = QLineEdit()
        self.memo_edit.setPlaceholderText("Optional note")
        self.memo_check, memo_row, self.memo_mixed = self._edit_row(
            self.memo_edit, "Replace the memo on every selected transaction"
        )
        form.addRow("Memo:", memo_row)

        root.addLayout(form)
        root.addStretch(1)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        self.apply_button = buttons.addButton(
            f"Apply to {count}", QDialogButtonBox.ButtonRole.AcceptRole
        )
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_button.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setAutoDefault(False)
        self.apply_button.setProperty("role", "primary")
        self.apply_button.setAutoDefault(True)
        self.apply_button.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

        self._update_apply()
        self._update_mixed_labels()

    # ----------------------------------------------------------------- pieces
    def _mixed_label(self) -> QLabel:
        label = QLabel("Different values")
        label.setFont(font(11, 400))
        label.setStyleSheet(f"color:{C.ORANGE};")
        label.setToolTip(
            "The selected transactions have different values for this field. "
            "Applying the change will overwrite all of them."
        )
        label.hide()
        return label

    def _edit_row(
        self, widget: QWidget, tooltip: str
    ) -> tuple[QCheckBox, QWidget, QLabel]:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        check = QCheckBox()
        check.setToolTip(tooltip)
        widget.setEnabled(False)
        check.toggled.connect(widget.setEnabled)
        check.toggled.connect(self._update_apply)
        check.toggled.connect(self._update_mixed_labels)
        layout.addWidget(check)
        layout.addWidget(widget, 1)
        mixed = self._mixed_label()
        layout.addWidget(mixed)
        return check, row, mixed

    def _update_apply(self) -> None:
        enabled = any(
            check.isChecked()
            for check in (
                self.payee_check,
                self.category_check,
                self.payment_check,
                self.number_check,
                self.tags_check,
                self.memo_check,
            )
        )
        if hasattr(self, "apply_button"):
            self.apply_button.setEnabled(enabled)

    def _field_values(self, field: str) -> list[str]:
        if field == "category":
            return [str(row.category_id) for row in self.rows]
        return [
            str(getattr(row, field, "") or "").strip()
            for row in self.rows
        ]

    def _mixed_count(self, field: str) -> int:
        return len(set(self._field_values(field)))

    def _update_mixed_labels(self) -> None:
        if not hasattr(self, "payee_mixed"):
            return
        self.payee_mixed.setVisible(
            self.payee_check.isChecked() and self._mixed_count("payee") > 1
        )
        self.category_mixed.setVisible(
            self.category_check.isChecked()
            and self._mixed_count("category") > 1
        )
        self.payment_mixed.setVisible(
            self.payment_check.isChecked()
            and self._mixed_count("payment") > 1
        )
        self.number_mixed.setVisible(
            self.number_check.isChecked()
            and self._mixed_count("number") > 1
        )
        self.memo_mixed.setVisible(
            self.memo_check.isChecked() and self._mixed_count("memo") > 1
        )
        tags_overwrite = self.tags_mode.currentData() == "set"
        self.tags_mixed.setVisible(
            self.tags_check.isChecked()
            and tags_overwrite
            and self._mixed_count("tags") > 1
        )

    def _mixed_fields(self) -> list[str]:
        fields: list[str] = []
        checks = (
            ("Payee", "payee", self.payee_check),
            ("Category", "category", self.category_check),
            ("Payment", "payment", self.payment_check),
            ("Number", "number", self.number_check),
            ("Memo", "memo", self.memo_check),
        )
        for label, key, check in checks:
            count = self._mixed_count(key)
            if check.isChecked() and count > 1:
                fields.append(f"{label} ({count} different values)")
        if (
            self.tags_check.isChecked()
            and self.tags_mode.currentData() == "set"
        ):
            count = self._mixed_count("tags")
            if count > 1:
                fields.append(f"Tags ({count} different values)")
        return fields

    def _confirm_overwrite(self, fields: list[str]) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("Overwrite different values?")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(
            "The selected transactions have different values for:"
        )
        box.setInformativeText(
            "\n".join(f"• {field}" for field in fields)
            + "\n\nApplying this change will overwrite all of them with the "
            "same value."
        )
        overwrite = box.addButton(
            "Overwrite", QMessageBox.ButtonRole.AcceptRole
        )
        cancel = box.addButton(
            "Cancel", QMessageBox.ButtonRole.RejectRole
        )
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is overwrite

    def accept(self) -> None:  # noqa: N802
        mixed = self._mixed_fields()
        if mixed and not self._confirm_overwrite(mixed):
            return
        super().accept()

    # ----------------------------------------------------------------- result
    def changes(self) -> dict[str, object]:
        """Only the fields the user explicitly ticked."""
        changes: dict[str, object] = {}
        if self.payee_check.isChecked():
            changes["payee"] = self.payee_combo.currentText().strip()
        if self.category_check.isChecked():
            changes["category_id"] = self.category_combo.currentData()
        if self.payment_check.isChecked():
            text = self.payment_combo.currentText().strip()
            changes["payment"] = "" if text == "(none)" else text
        if self.number_check.isChecked():
            changes["number"] = self.number_edit.text().strip()
        if self.tags_check.isChecked():
            changes["tags"] = self.tags_combo.currentText().strip()
            changes["tags_mode"] = self.tags_mode.currentData()
        if self.memo_check.isChecked():
            changes["memo"] = self.memo_edit.text().strip()
        return changes


class PreferencesDialog(QDialog):
    def __init__(self, store: DataStore, parent: QWidget | None = None):
        super().__init__(parent)
        self.store = store
        self.was_reset = False
        self.changed_theme = False
        self.changed_date_format = False
        self.changed_strip_order = False
        self.changed_account_columns = False
        self.changed_ledger_window = False
        self.changed_sound = False
        self.backed_up_path: Path | None = None
        self.setWindowTitle("Preferences")
        self.setModal(True)
        self.setMinimumWidth(520)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("preferencesScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.content = QWidget()
        self.content.setObjectName("preferencesContent")
        self.content.setStyleSheet(
            f"#preferencesContent {{ background:{C.PANEL}; }}"
        )
        self.scroll.setWidget(self.content)
        outer.addWidget(self.scroll, 1)

        root = QVBoxLayout(self.content)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(8)

        heading = QLabel("Preferences")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        intro = QLabel(f"{APP_NAME} is local-first. Everything lives in one SQLite file on this machine.")
        intro.setWordWrap(True)
        intro.setFont(font(13, 400))
        intro.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(intro)
        root.addWidget(self._divider())

        theme_row = QHBoxLayout()
        theme_row.setSpacing(10)
        theme_label = QLabel("Theme")
        theme_label.setFont(font(13, 400))
        theme_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        theme_row.addWidget(theme_label)
        self.theme_combo = QComboBox()
        self.theme_combo.setFont(font(13, 400))
        for option in theme_options():
            self.theme_combo.addItem(option.label, option.slug)
        current_theme = theme_choice()
        index = self.theme_combo.findData(current_theme)
        self.theme_combo.setCurrentIndex(index if index >= 0 else 0)
        theme_row.addWidget(self.theme_combo, 1)
        root.addLayout(theme_row)

        theme_help = QLabel(
            "One Dark is the default. Theme changes apply immediately."
        )
        theme_help.setWordWrap(True)
        theme_help.setFont(font(12, 400))
        theme_help.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(theme_help)

        saved_row = QHBoxLayout()
        saved_row.setSpacing(10)
        saved_label = QLabel("Saved themes")
        saved_label.setFont(font(13, 400))
        saved_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        saved_row.addWidget(saved_label)
        self.saved_theme_combo = QComboBox()
        self.saved_theme_combo.setFont(font(13, 400))
        saved_row.addWidget(self.saved_theme_combo, 1)
        root.addLayout(saved_row)

        saved_buttons = QHBoxLayout()
        saved_buttons.setSpacing(8)
        saved_buttons.addStretch(1)
        self.save_theme_button = QPushButton("Save current…")
        self.save_theme_button.setAutoDefault(False)
        self.save_theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_theme_button.clicked.connect(self._save_current_theme)
        saved_buttons.addWidget(self.save_theme_button)
        self.apply_saved_theme_button = QPushButton("Apply")
        self.apply_saved_theme_button.setAutoDefault(False)
        self.apply_saved_theme_button.setCursor(
            Qt.CursorShape.PointingHandCursor
        )
        self.apply_saved_theme_button.clicked.connect(self._apply_saved_theme)
        saved_buttons.addWidget(self.apply_saved_theme_button)
        self.delete_saved_theme_button = QPushButton("Delete")
        self.delete_saved_theme_button.setAutoDefault(False)
        self.delete_saved_theme_button.setCursor(
            Qt.CursorShape.PointingHandCursor
        )
        self.delete_saved_theme_button.clicked.connect(
            self._delete_saved_theme
        )
        saved_buttons.addWidget(self.delete_saved_theme_button)
        root.addLayout(saved_buttons)
        self._refresh_saved_themes()
        root.addWidget(self._divider())

        date_row = QHBoxLayout()
        date_row.setSpacing(10)
        date_label = QLabel("Date format")
        date_label.setFont(font(13, 400))
        date_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        date_row.addWidget(date_label)
        self.date_format_combo = QComboBox()
        self.date_format_combo.setFont(font(13, 400))
        for item in DATE_FORMATS:
            self.date_format_combo.addItem(item.label, item.key)
        date_index = self.date_format_combo.findData(date_format_choice())
        self.date_format_combo.setCurrentIndex(date_index if date_index >= 0 else 0)
        date_row.addWidget(self.date_format_combo, 1)
        root.addLayout(date_row)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        status_label = QLabel("Ledger status")
        status_label.setFont(font(13, 400))
        status_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        status_row.addWidget(status_label)
        self.ledger_status_combo = QComboBox()
        self.ledger_status_combo.setFont(font(13, 400))
        for key, label in (
            ("any", "Any status"),
            ("unreconciled", "Unreconciled"),
            ("cleared", "Cleared"),
            ("reconciled", "Reconciled"),
            ("remind", "Remind"),
            ("flagged", "Flagged"),
            ("voided", "Voided"),
            ("no_tags", "No tags"),
        ):
            self.ledger_status_combo.addItem(label, key)
        status_index = self.ledger_status_combo.findData(ledger_status_choice())
        self.ledger_status_combo.setCurrentIndex(status_index if status_index >= 0 else 0)
        status_row.addWidget(self.ledger_status_combo, 1)
        root.addLayout(status_row)

        display_help = QLabel(
            "Dates use this format across the dashboard. The ledger opens with "
            "the selected status filter; Any status shows everything."
        )
        display_help.setWordWrap(True)
        display_help.setFont(font(12, 400))
        display_help.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(display_help)
        root.addWidget(self._divider())

        sound_toggle_row = QHBoxLayout()
        sound_toggle_row.setSpacing(10)
        sound_toggle_label = QLabel("Edit sound")
        sound_toggle_label.setFont(font(13, 400))
        sound_toggle_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        sound_toggle_row.addWidget(sound_toggle_label)
        self.sound_enabled_check = QCheckBox(
            "Play a sound when transactions are edited"
        )
        self.sound_enabled_check.setFont(font(13, 400))
        self.sound_enabled_check.setChecked(edit_sound_enabled())
        sound_toggle_row.addWidget(self.sound_enabled_check, 1)
        self.sound_test_button = QPushButton("Test")
        self.sound_test_button.setAutoDefault(False)
        self.sound_test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sound_test_button.clicked.connect(self._test_sound)
        sound_toggle_row.addWidget(self.sound_test_button)
        root.addLayout(sound_toggle_row)

        sound_row = QHBoxLayout()
        sound_row.setSpacing(8)
        self.sound_choice_combo = QComboBox()
        self.sound_choice_combo.setFont(font(13, 400))
        for key, label in (
            ("chime", "Chime — two-note rise"),
            ("click", "Click — short tap"),
            ("bell", "Bell — bright ding"),
            ("soft", "Soft — gentle tone"),
            ("custom", "Custom sound file…"),
        ):
            self.sound_choice_combo.addItem(label, key)
        choice_index = self.sound_choice_combo.findData(edit_sound_choice())
        self.sound_choice_combo.setCurrentIndex(
            choice_index if choice_index >= 0 else 0
        )
        self.sound_choice_combo.currentIndexChanged.connect(
            lambda _index: self._sync_sound_controls()
        )
        sound_row.addWidget(self.sound_choice_combo, 1)
        volume_label = QLabel("Volume")
        volume_label.setFont(font(12, 400))
        volume_label.setStyleSheet(f"color:{C.MUTED};")
        sound_row.addWidget(volume_label)
        self.sound_volume_spin = QSpinBox()
        self.sound_volume_spin.setRange(0, 100)
        self.sound_volume_spin.setSuffix("%")
        self.sound_volume_spin.setValue(edit_sound_volume())
        self.sound_volume_spin.setFixedWidth(82)
        sound_row.addWidget(self.sound_volume_spin)
        root.addLayout(sound_row)

        sound_file_row = QHBoxLayout()
        sound_file_row.setSpacing(8)
        self.sound_file_label = QLabel("Custom file")
        self.sound_file_label.setFont(font(12, 400))
        self.sound_file_label.setStyleSheet(f"color:{C.MUTED};")
        sound_file_row.addWidget(self.sound_file_label)
        self.sound_path_edit = QLineEdit(edit_sound_file())
        self.sound_path_edit.setReadOnly(True)
        self.sound_path_edit.setFont(font(12, 400))
        self.sound_path_edit.setPlaceholderText(
            "Choose a WAV, MP3, OGG or FLAC file"
        )
        sound_file_row.addWidget(self.sound_path_edit, 1)
        self.sound_choose_button = QPushButton("Choose…")
        self.sound_choose_button.setAutoDefault(False)
        self.sound_choose_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sound_choose_button.clicked.connect(self._choose_sound_file)
        sound_file_row.addWidget(self.sound_choose_button)
        self.sound_clear_button = QPushButton("Clear")
        self.sound_clear_button.setAutoDefault(False)
        self.sound_clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sound_clear_button.clicked.connect(self.sound_path_edit.clear)
        sound_file_row.addWidget(self.sound_clear_button)
        root.addLayout(sound_file_row)
        self._sync_sound_controls()

        sound_help = QLabel(
            "Built-in tones are generated locally; a custom sound file is "
            "played with Qt Multimedia. Volume ranges from 0% to 100%, and "
            "Test previews the current choice before saving."
        )
        sound_help.setWordWrap(True)
        sound_help.setFont(font(12, 400))
        sound_help.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(sound_help)
        root.addWidget(self._divider())

        strip_row = QHBoxLayout()
        strip_row.setSpacing(8)
        strip_label = QLabel("Tabs")
        strip_label.setFont(font(13, 400))
        strip_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        strip_row.addWidget(strip_label)
        self._strip_order = strip_tab_order()
        self.strip_combos: list[QComboBox] = []
        for position in range(3):
            combo = QComboBox()
            combo.setFont(font(13, 400))
            for name in STRIP_TABS:
                combo.addItem(name, name)
            combo.setCurrentText(self._strip_order[position])
            combo.currentIndexChanged.connect(
                lambda _index, index=position: self._strip_order_changed(index)
            )
            strip_row.addWidget(combo, 1)
            self.strip_combos.append(combo)
        root.addLayout(strip_row)

        strip_help = QLabel(
            "Order of the Scheduled / Future / Remind tabs. The first tab "
            "is shown by default."
        )
        strip_help.setWordWrap(True)
        strip_help.setFont(font(12, 400))
        strip_help.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(strip_help)
        root.addWidget(self._divider())

        columns_row = QHBoxLayout()
        columns_row.setSpacing(10)
        columns_label = QLabel("Columns")
        columns_label.setFont(font(13, 400))
        columns_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        columns_row.addWidget(columns_label)
        self.column_checks: dict[str, QCheckBox] = {}
        chosen_columns = account_columns_choice()
        for key, label in ACCOUNT_COLUMNS:
            check = QCheckBox(label)
            check.setFont(font(12, 400))
            check.setChecked(key in chosen_columns)
            if key == "reconciled":
                check.setEnabled(False)
                check.setToolTip("Reconciled is always shown")
            columns_row.addWidget(check)
            self.column_checks[key] = check
        columns_row.addStretch(1)
        root.addLayout(columns_row)

        columns_help = QLabel(
            "Choose the balance columns shown next to account names. "
            "Reconciled always stays visible."
        )
        columns_help.setWordWrap(True)
        columns_help.setFont(font(12, 400))
        columns_help.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(columns_help)
        root.addWidget(self._divider())

        ledger_row = QHBoxLayout()
        ledger_row.setSpacing(10)
        ledger_label = QLabel("Ledger windows")
        ledger_label.setFont(font(13, 400))
        ledger_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        ledger_row.addWidget(ledger_label)
        self.ledger_window_combo = QComboBox()
        self.ledger_window_combo.setFont(font(13, 400))
        self.ledger_window_combo.addItem(
            "Tiled (regular window)", "tile"
        )
        self.ledger_window_combo.addItem(
            "Floating (above dashboard)", "float"
        )
        ledger_index = self.ledger_window_combo.findData(
            ledger_window_mode()
        )
        self.ledger_window_combo.setCurrentIndex(
            ledger_index if ledger_index >= 0 else 0
        )
        ledger_row.addWidget(self.ledger_window_combo, 1)
        root.addLayout(ledger_row)

        ledger_help = QLabel(
            "Tiled ledgers behave like normal application windows and can be "
            "tiled by Hyprland. Floating ledgers stay above the dashboard. "
            "Applies to ledgers opened from now on."
        )
        ledger_help.setWordWrap(True)
        ledger_help.setFont(font(12, 400))
        ledger_help.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(ledger_help)
        root.addWidget(self._divider())

        chooser_row = QHBoxLayout()
        chooser_row.setSpacing(10)
        chooser_label = QLabel("File chooser")
        chooser_label.setFont(font(13, 400))
        chooser_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        chooser_row.addWidget(chooser_label)
        self.file_chooser_combo = QComboBox()
        self.file_chooser_combo.setFont(font(13, 400))
        self.file_chooser_combo.addItem(
            "LetoBank chooser (superfile style)", "letobank"
        )
        self.file_chooser_combo.addItem(
            "Qt file dialog (reliable)", "qt"
        )
        self.file_chooser_combo.addItem(
            "System portal (Folio on Omarchy)", "portal"
        )
        chooser_index = self.file_chooser_combo.findData(
            file_chooser_choice()
        )
        self.file_chooser_combo.setCurrentIndex(
            chooser_index if chooser_index >= 0 else 0
        )
        chooser_row.addWidget(self.file_chooser_combo, 1)
        root.addLayout(chooser_row)

        chooser_help = QLabel(
            "The LetoBank chooser is built in and works like a terminal file "
            "manager on every desktop. The Qt dialog and the system portal "
            "(Folio on Omarchy) remain available."
        )
        chooser_help.setWordWrap(True)
        chooser_help.setFont(font(12, 400))
        chooser_help.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(chooser_help)
        root.addWidget(self._divider())

        backup_row = QHBoxLayout()
        backup_row.setSpacing(8)
        backup_label = QLabel("Config backup")
        backup_label.setFont(font(13, 400))
        backup_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        backup_row.addWidget(backup_label)
        self.config_backup_path_label = QLineEdit()
        self.config_backup_path_label.setReadOnly(True)
        self.config_backup_path_label.setFont(font(12, 400))
        self.config_backup_path_label.setPlaceholderText(
            "Not set — choose a folder"
        )
        backup_row.addWidget(self.config_backup_path_label, 1)
        self.config_backup_button = QPushButton("Choose…")
        self.config_backup_button.setAutoDefault(False)
        self.config_backup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.config_backup_button.clicked.connect(
            self._choose_config_backup_folder
        )
        backup_row.addWidget(self.config_backup_button)
        self.config_backup_now_button = QPushButton("Back up now")
        self.config_backup_now_button.setAutoDefault(False)
        self.config_backup_now_button.setCursor(
            Qt.CursorShape.PointingHandCursor
        )
        self.config_backup_now_button.clicked.connect(
            lambda: self._backup_config_now(notify=True)
        )
        backup_row.addWidget(self.config_backup_now_button)
        root.addLayout(backup_row)

        config_backup_help = QLabel(
            "A daily copy of config.json is saved here. LetoBank asks for a "
            "folder on close until this is set."
        )
        config_backup_help.setWordWrap(True)
        config_backup_help.setFont(font(12, 400))
        config_backup_help.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(config_backup_help)
        self._refresh_config_backup_label()
        root.addWidget(self._divider())

        path_label = QLabel(str(store.path))
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path_label.setFont(font(12, 400))
        path_label.setStyleSheet(
            f"color:{C.TEXT_SOFT}; background:{C.INPUT_BG}; border:1px solid {C.INPUT_BORDER};"
            f"border-radius:{radius(4)}; padding:8px;"
        )
        root.addWidget(path_label)

        stats = QLabel(store.summary_line())
        stats.setFont(font(13, 400))
        stats.setStyleSheet(f"color:{C.TEXT_SOFT};")
        root.addWidget(stats)

        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(8)
        open_button = QPushButton("Open data folder")
        open_button.setAutoDefault(False)
        open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        open_button.clicked.connect(self._open_folder)
        buttons_row.addWidget(open_button)
        backup_button = QPushButton("Back up setup…")
        backup_button.setAutoDefault(False)
        backup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        backup_button.setToolTip(
            "Save the database, settings and activity log as a zip"
        )
        backup_button.clicked.connect(self._backup_setup)
        buttons_row.addWidget(backup_button)
        reset_button = QPushButton("Reset demo data")
        reset_button.setAutoDefault(False)
        reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_button.clicked.connect(self._reset)
        buttons_row.addWidget(reset_button)
        buttons_row.addStretch(1)
        close_button = QPushButton("Close")
        close_button.setAutoDefault(False)
        close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        close_button.clicked.connect(self.accept)
        buttons_row.addWidget(close_button)
        root.addLayout(buttons_row)

        footer = QLabel(
            "Resetting replaces all accounts, transactions and schedules with the demo dataset."
        )
        footer.setWordWrap(True)
        footer.setFont(font(12, 400))
        footer.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(footer)

        self._fit_to_screen()

    def _divider(self) -> QFrame:
        """Thin theme-aware separator between preference sections."""
        line = QFrame(self)
        line.setObjectName("preferencesSeparator")
        line.setFixedHeight(1)
        return line

    def _fit_to_screen(self) -> None:
        """Use as much vertical screen space as the dialog can safely take."""
        parent = self.parentWidget()
        screen = parent.screen() if parent is not None else self.screen()
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        margin = 64
        height = max(
            self.minimumSizeHint().height(),
            available.height() - margin,
        )
        height = min(height, available.height())
        width = max(self.width(), self.sizeHint().width())
        width = min(width, max(560, available.width() - margin))
        self.resize(width, height)

    def _refresh_saved_themes(self, select: str | None = None) -> None:
        themes = custom_themes()
        self.saved_theme_combo.blockSignals(True)
        self.saved_theme_combo.clear()
        for name in themes:
            self.saved_theme_combo.addItem(name, name)
        if select:
            index = self.saved_theme_combo.findData(select)
            if index >= 0:
                self.saved_theme_combo.setCurrentIndex(index)
        has_themes = bool(themes)
        if not has_themes:
            self.saved_theme_combo.addItem("No saved themes", None)
        self.saved_theme_combo.setEnabled(has_themes)
        self.apply_saved_theme_button.setEnabled(has_themes)
        self.delete_saved_theme_button.setEnabled(has_themes)
        self.saved_theme_combo.blockSignals(False)

    def _save_current_theme(self) -> None:
        name, accepted = QInputDialog.getText(
            self, "Save current theme", "Theme name:"
        )
        name = name.strip()
        if not accepted or not name:
            return
        if name in custom_themes():
            answer = QMessageBox.question(
                self,
                "Replace theme",
                f"A theme named “{name}” already exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        snapshot = theme_snapshot()
        base = self.theme_combo.currentData()
        if base:
            snapshot["base"] = base
        remember_custom_theme(name, snapshot)
        self._refresh_saved_themes(select=name)

    def _apply_saved_theme(self) -> None:
        name = self.saved_theme_combo.currentData()
        if not name:
            return
        snapshot = custom_themes().get(name)
        if not snapshot:
            return
        apply_theme_snapshot(snapshot)
        base = snapshot.get("base")
        if isinstance(base, str):
            index = self.theme_combo.findData(base)
            if index >= 0:
                self.theme_combo.setCurrentIndex(index)
        self.changed_theme = True
        self.accept()

    def _delete_saved_theme(self) -> None:
        name = self.saved_theme_combo.currentData()
        if not name:
            return
        answer = QMessageBox.question(
            self,
            "Delete theme",
            f"Delete “{name}”?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            delete_custom_theme(name)
            self._refresh_saved_themes()

    def _strip_order_changed(self, position: int) -> None:
        combo = self.strip_combos[position]
        chosen = combo.currentText()
        previous = self._strip_order[position]
        if chosen == previous:
            return
        self._strip_order[position] = chosen
        for other, other_combo in enumerate(self.strip_combos):
            if other == position:
                continue
            if other_combo.currentText() == chosen:
                other_combo.blockSignals(True)
                other_combo.setCurrentText(previous)
                other_combo.blockSignals(False)
                self._strip_order[other] = previous
                break

    def _sync_sound_controls(self) -> None:
        custom = self.sound_choice_combo.currentData() == "custom"
        for widget in (
            self.sound_file_label,
            self.sound_path_edit,
            self.sound_choose_button,
            self.sound_clear_button,
        ):
            widget.setEnabled(custom)

    def _choose_sound_file(self) -> None:
        current = self.sound_path_edit.text().strip()
        start = (
            Path(current).expanduser().parent
            if current
            else Path.home()
        )
        if not start.is_dir():
            start = Path.home()
        chosen = choose_file(
            self,
            "Choose transaction edit sound",
            start,
            "Audio files (*.wav *.mp3 *.ogg *.flac *.m4a *.aac *.opus);;"
            "All files (*)",
            key="settings.edit_sound",
        )
        if chosen is not None:
            self.sound_path_edit.setText(str(chosen))

    def _test_sound(self) -> None:
        play_sound(
            choice=self.sound_choice_combo.currentData(),
            volume=self.sound_volume_spin.value(),
            custom_path=self.sound_path_edit.text().strip(),
            force=True,
        )

    def accept(self) -> None:
        choice = self.theme_combo.currentData()
        if choice and choice != theme_choice():
            remember_theme(choice)
            self.changed_theme = True
        date_key = self.date_format_combo.currentData()
        if date_key and date_key != date_format_choice():
            remember_date_format(date_key)
            self.changed_date_format = True
        status = self.ledger_status_combo.currentData()
        if status and status != ledger_status_choice():
            remember_ledger_status(status)
        order = [combo.currentText() for combo in self.strip_combos]
        if order != strip_tab_order():
            remember_strip_tab_order(order)
            self.changed_strip_order = True
        columns = [
            key
            for key, check in self.column_checks.items()
            if check.isChecked()
        ]
        if columns != account_columns_choice():
            remember_account_columns(columns)
            self.changed_account_columns = True
        ledger_mode = self.ledger_window_combo.currentData()
        if ledger_mode and ledger_mode != ledger_window_mode():
            remember_ledger_window_mode(ledger_mode)
            self.changed_ledger_window = True
        chooser = self.file_chooser_combo.currentData()
        if chooser and chooser != file_chooser_choice():
            remember_file_chooser(chooser)
        sound_state = (
            self.sound_enabled_check.isChecked(),
            self.sound_choice_combo.currentData() or "chime",
            self.sound_volume_spin.value(),
            self.sound_path_edit.text().strip(),
        )
        if sound_state != (
            edit_sound_enabled(),
            edit_sound_choice(),
            edit_sound_volume(),
            edit_sound_file(),
        ):
            remember_edit_sound_enabled(sound_state[0])
            remember_edit_sound_choice(sound_state[1])
            remember_edit_sound_volume(sound_state[2])
            remember_edit_sound_file(sound_state[3])
            self.changed_sound = True
        super().accept()

    def _refresh_config_backup_label(self) -> None:
        folder = config_backup_dir()
        if folder is None:
            self.config_backup_path_label.clear()
            self.config_backup_path_label.setToolTip(
                "No config backup folder configured"
            )
        else:
            self.config_backup_path_label.setText(str(folder))
            self.config_backup_path_label.setToolTip(str(folder))

    def _choose_config_backup_folder(self) -> None:
        start = config_backup_dir() or Path.home()
        folder = choose_directory(
            self,
            "Choose config backup folder",
            start,
            key="settings.config_backup",
        )
        if folder is None:
            return
        try:
            remember_config_backup_dir(folder)
        except OSError as exc:
            QMessageBox.critical(
                self,
                "Config backup folder",
                f"LetoBank could not save the folder setting:\n{exc}",
            )
            return
        self._refresh_config_backup_label()
        self._backup_config_now(notify=True)

    def _backup_config_now(self, notify: bool = False) -> None:
        folder = config_backup_dir()
        if folder is None:
            if notify:
                QMessageBox.information(
                    self,
                    "Config backup",
                    "Choose a config backup folder first.",
                )
            return
        try:
            target = backup_config(folder, force=True)
        except Exception as exc:
            QMessageBox.critical(
                self, "Config backup failed", str(exc)
            )
            return
        if notify:
            if target is None:
                QMessageBox.information(
                    self,
                    "Config backup",
                    "There is no config.json to back up yet.",
                )
            else:
                QMessageBox.information(
                    self,
                    "Config backup",
                    f"Saved config.json to:\n{target}",
                )

    def _backup_setup(self) -> None:
        default = (
            Path.home() / f"letobank-setup-{date.today().isoformat()}.zip"
        )
        path = save_file(
            self,
            "Back up LetoBank setup",
            default,
            "Zip archives (*.zip)",
            default_suffix=".zip",
            key="backup.setup",
        )
        if path is None:
            return
        try:
            self.backed_up_path = backup_setup(self.store, path)
        except Exception as exc:  # pragma: no cover - surfaced to the user
            QMessageBox.critical(self, "Backup failed", str(exc))
            return
        QMessageBox.information(
            self,
            "Backup saved",
            "Saved the database, settings and activity log to:\n"
            f"{self.backed_up_path}",
        )

    def _open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.path.parent)))

    def _reset(self) -> None:
        answer = QMessageBox.question(
            self,
            "Reset demo data?",
            "This deletes every account, transaction and scheduled item and restores the demo dataset.\n\n"
            "This cannot be undone.",
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Reset,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Reset:
            self.store.reset_demo_data()
            self.was_reset = True
            self.accept()


WEIGHT_OPTIONS: list[tuple[str, int]] = [
    ("Thin · 100", 100),
    ("ExtraLight · 200", 200),
    ("Light · 300", 300),
    ("Regular · 400", 400),
    ("Medium · 500", 500),
    ("SemiBold · 600", 600),
    ("Bold · 700", 700),
    ("ExtraBold · 800", 800),
    ("Black · 900", 900),
]


FONT_ROLE_ROWS: tuple[tuple[str, str, str], ...] = (
    (
        "body",
        "Body text",
        "Account rows, values, table cells, menus and most labels",
    ),
    (
        "heading",
        "Headings",
        "Column headers, chart titles, group names, dialog headings and buttons",
    ),
    (
        "emphasis",
        "Emphasis",
        "Grand totals, primary buttons, the active transaction type tab and key figures",
    ),
)


FRAME_PANEL_LABELS: tuple[tuple[str, str], ...] = (
    ("accounts", "Accounts"),
    ("spending", "Top spending"),
    ("revenue", "Spending & revenue"),
    ("scheduled", "Scheduled / future / remind"),
    ("budgets", "Budgets"),
)


def _swatch_icon(color: str) -> QIcon:
    pixmap = QPixmap(18, 18)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(QColor(color))
    painter.setPen(QPen(QColor(C.BORDER), 1))
    painter.drawRoundedRect(QRectF(1, 1, 16, 16), 3, 3)
    painter.end()
    return QIcon(pixmap)


class ColorChoiceButton(QPushButton):
    """A button showing a colour swatch that opens the colour picker."""

    colorChanged = Signal(str)

    def __init__(self, color: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._color = color
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(18, 18))
        self._refresh()
        self.clicked.connect(self._choose)

    def color(self) -> str:
        return self._color

    def set_color(self, color: str) -> None:
        self._color = color
        self._refresh()

    def _refresh(self) -> None:
        self.setIcon(_swatch_icon(self._color))
        self.setText(self._color.upper())

    def _choose(self) -> None:
        chosen = QColorDialog.getColor(
            QColor(self._color), self, "Panel frame color"
        )
        if chosen.isValid():
            self.set_color(chosen.name())
            self.colorChanged.emit(self._color)


class VisualsDialog(QDialog):
    """Choose the interface typeface, weights and panel frame colors."""

    def __init__(
        self,
        parent: QWidget | None = None,
        store: DataStore | None = None,
    ):
        super().__init__(parent)
        self.changed = False
        self.store = store
        self.setWindowTitle("Visuals")
        self.setModal(True)
        self.setMinimumSize(560, 480)
        self.resize(660, 840)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        heading = QLabel("Visuals")
        heading.setFont(font(18, 600))
        layout.addWidget(heading)

        intro = QLabel(
            "Choose a typeface, the weight used by each role, the color of "
            "every panel frame and the color of each category. Changes apply "
            "immediately."
        )
        intro.setWordWrap(True)
        intro.setFont(font(13, 400))
        intro.setStyleSheet(f"color:{C.MUTED};")
        layout.addWidget(intro)

        family_row = QHBoxLayout()
        family_row.setSpacing(10)
        family_label = QLabel("Font family")
        family_label.setFont(font(13, 400))
        family_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        family_label.setFixedWidth(110)
        family_row.addWidget(family_label)
        self.family_combo = SearchCombo("Search installed fonts…")
        self.family_combo.setFont(font(13, 400))
        self.family_combo.set_choices(
            [
                (name, name)
                for name in sorted(QFontDatabase.families(), key=str.casefold)
            ],
            preserve_text=False,
            select_first=False,
        )
        current_family = font_family_choice() or font_family()
        family_index = self.family_combo.findText(current_family)
        if family_index >= 0:
            self.family_combo.setCurrentIndex(family_index)
        else:
            self.family_combo.setEditText(current_family)
        family_row.addWidget(self.family_combo, 1)
        layout.addLayout(family_row)

        scale_heading = QLabel("TYPE SCALE")
        scale_heading.setFont(font(11, 600))
        scale_heading.setStyleSheet(f"color:{C.TITLE}; letter-spacing:1px;")
        layout.addWidget(scale_heading)

        saved_weights = font_weights_choice()
        self.weight_combos: dict[str, QComboBox] = {}
        for role, label, description in FONT_ROLE_ROWS:
            row = QHBoxLayout()
            row.setSpacing(10)
            name = QLabel(label)
            name.setFont(font(13, 400))
            name.setStyleSheet(f"color:{C.TEXT_SOFT};")
            name.setFixedWidth(110)
            row.addWidget(name)

            combo = QComboBox()
            combo.setFont(font(13, 400))
            for option_label, value in WEIGHT_OPTIONS:
                combo.addItem(option_label, value)
            current = saved_weights.get(role) or role_weight(role)
            index = combo.findData(current)
            if index >= 0:
                combo.setCurrentIndex(index)
            row.addWidget(combo, 1)
            layout.addLayout(row)

            hint = QLabel(description)
            hint.setWordWrap(True)
            hint.setFont(font(11, 400))
            hint.setStyleSheet(f"color:{C.MUTED_DARK};")
            hint.setContentsMargins(120, 0, 0, 4)
            layout.addWidget(hint)

            self.weight_combos[role] = combo

        frames_heading = QLabel("PANEL FRAMES")
        frames_heading.setFont(font(11, 600))
        frames_heading.setStyleSheet(f"color:{C.TITLE}; letter-spacing:1px;")
        layout.addWidget(frames_heading)

        saved_frames = frame_color_settings()
        self._initial_frame_colors = self._normalized_frame_colors(saved_frames)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
        mode_label = QLabel("Color mode")
        mode_label.setFont(font(13, 400))
        mode_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        mode_label.setFixedWidth(110)
        mode_row.addWidget(mode_label)
        self.frame_mode_combo = QComboBox()
        self.frame_mode_combo.setFont(font(13, 400))
        self.frame_mode_combo.addItem("Use theme colors", "theme")
        self.frame_mode_combo.addItem("One color for all", "single")
        self.frame_mode_combo.addItem("Custom per panel", "custom")
        mode_index = self.frame_mode_combo.findData(saved_frames["mode"])
        if mode_index >= 0:
            self.frame_mode_combo.setCurrentIndex(mode_index)
        mode_row.addWidget(self.frame_mode_combo, 1)
        layout.addLayout(mode_row)

        self.frame_stack = QStackedWidget()
        self.frame_stack.addWidget(self._theme_frames_page())
        self.frame_stack.addWidget(self._single_frame_page(saved_frames))
        self.frame_stack.addWidget(self._custom_frames_page(saved_frames))
        self.frame_stack.setCurrentIndex(max(0, mode_index))
        layout.addWidget(self.frame_stack)
        self.frame_mode_combo.currentIndexChanged.connect(
            self.frame_stack.setCurrentIndex
        )

        categories_heading = QLabel("CATEGORY COLORS")
        categories_heading.setFont(font(11, 600))
        categories_heading.setStyleSheet(
            f"color:{C.TITLE}; letter-spacing:1px;"
        )
        layout.addWidget(categories_heading)

        self._saved_category_colors = category_color_overrides()
        usage = store.category_usage() if store is not None else []
        self._category_usage = usage
        self._category_defaults = {
            name: base_category_color(name, stored)
            for name, stored, _amount, _uses in usage
        }
        self._category_colors = {
            name: self._saved_category_colors.get(name, default)
            for name, default in self._category_defaults.items()
        }

        sort_row = QHBoxLayout()
        sort_row.setSpacing(10)
        sort_label = QLabel("Sort by")
        sort_label.setFont(font(13, 400))
        sort_label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        sort_label.setFixedWidth(110)
        sort_row.addWidget(sort_label)
        self.category_sort_combo = QComboBox()
        self.category_sort_combo.setFont(font(13, 400))
        self.category_sort_combo.addItem("Amount (high → low)", "amount")
        self.category_sort_combo.addItem("Uses (high → low)", "uses")
        self.category_sort_combo.addItem("Name (A → Z)", "name")
        self.category_sort_combo.currentIndexChanged.connect(
            self._rebuild_category_table
        )
        sort_row.addWidget(self.category_sort_combo, 1)
        layout.addLayout(sort_row)

        self.category_table = QTableWidget()
        self.category_table.setColumnCount(4)
        self.category_table.setHorizontalHeaderLabels(
            ["Color", "Category", "Amount", "Uses"]
        )
        self.category_table.verticalHeader().setVisible(False)
        self.category_table.verticalHeader().setDefaultSectionSize(30)
        self.category_table.setShowGrid(False)
        self.category_table.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
        )
        self.category_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.category_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.category_table.setMinimumHeight(230)
        header = self.category_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.category_table.setColumnWidth(0, 128)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.category_table)
        self._rebuild_category_table()

        preview_label = QLabel("Preview")
        preview_label.setFont(font(11, 600))
        preview_label.setStyleSheet(f"color:{C.MUTED_DARK};")
        layout.addWidget(preview_label)

        preview_box = QFrame()
        preview_box.setStyleSheet(
            f"background:{C.INPUT_BG}; border:1px solid {C.INPUT_BORDER};"
            f"border-radius:{radius(4)};"
        )
        preview_layout = QVBoxLayout(preview_box)
        preview_layout.setContentsMargins(12, 10, 12, 10)
        preview_layout.setSpacing(6)
        self.preview_body = QLabel(
            "Account row · MercadoRM · $ 1,234.56 · Table cell"
        )
        self.preview_heading = QLabel(
            "Column header · Chart title · Dialog heading"
        )
        self.preview_emphasis = QLabel(
            "GRAND TOTAL · $ 20,289.30 · Primary button"
        )
        for preview in (
            self.preview_body,
            self.preview_heading,
            self.preview_emphasis,
        ):
            preview.setWordWrap(True)
            preview.setStyleSheet(f"color:{C.TEXT};")
            preview_layout.addWidget(preview)
        layout.addWidget(preview_box)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        apply_button = QPushButton("Apply")
        apply_button.setAutoDefault(False)
        apply_button.setDefault(True)
        apply_button.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_button.clicked.connect(self.accept)
        buttons.addWidget(apply_button)
        root.addLayout(buttons)

        self.family_combo.currentTextChanged.connect(self._update_preview)
        for combo in self.weight_combos.values():
            combo.currentIndexChanged.connect(self._update_preview)
        self._update_preview()

    def _theme_frames_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(5)
        for key, label in FRAME_PANEL_LABELS:
            row = QHBoxLayout()
            row.setSpacing(10)
            name = QLabel(label)
            name.setFont(font(12, 400))
            name.setStyleSheet(f"color:{C.MUTED};")
            name.setFixedWidth(215)
            row.addWidget(name)
            swatch = QLabel()
            swatch.setPixmap(_swatch_icon(DEFAULT_FRAME_COLORS[key]).pixmap(16, 16))
            row.addWidget(swatch)
            value = QLabel(DEFAULT_FRAME_COLORS[key].upper())
            value.setFont(font(11, 400))
            value.setStyleSheet(f"color:{C.MUTED_DARK};")
            row.addWidget(value)
            row.addStretch(1)
            page_layout.addLayout(row)
        return page

    def _single_frame_page(self, saved: dict) -> QWidget:
        page = QWidget()
        page_layout = QHBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(10)
        label = QLabel("Color")
        label.setFont(font(13, 400))
        label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        label.setFixedWidth(110)
        page_layout.addWidget(label)
        self.single_frame_color = ColorChoiceButton(
            saved["single"] or DEFAULT_FRAME_COLORS["spending"]
        )
        self.single_frame_color.setFont(font(12, 400))
        page_layout.addWidget(self.single_frame_color)
        page_layout.addStretch(1)
        return page

    def _custom_frames_page(self, saved: dict) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(5)
        self.frame_color_buttons: dict[str, ColorChoiceButton] = {}
        for key, label in FRAME_PANEL_LABELS:
            row = QHBoxLayout()
            row.setSpacing(10)
            name = QLabel(label)
            name.setFont(font(12, 400))
            name.setStyleSheet(f"color:{C.TEXT_SOFT};")
            name.setFixedWidth(215)
            row.addWidget(name)
            color = saved["panels"].get(key, DEFAULT_FRAME_COLORS[key])
            button = ColorChoiceButton(color)
            button.setFont(font(12, 400))
            row.addWidget(button)
            row.addStretch(1)
            page_layout.addLayout(row)
            self.frame_color_buttons[key] = button
        return page

    def _rebuild_category_table(self, *_args) -> None:
        rows = list(self._category_usage)
        mode = self.category_sort_combo.currentData()
        if mode == "uses":
            rows.sort(key=lambda row: (-row[3], -row[2], row[0].casefold()))
        elif mode == "name":
            rows.sort(key=lambda row: row[0].casefold())
        else:
            rows.sort(key=lambda row: (-row[2], -row[3], row[0].casefold()))

        self.category_table.setRowCount(0)
        self.category_table.setRowCount(len(rows))
        self.category_color_buttons: dict[str, ColorChoiceButton] = {}
        for index, (name, stored, amount, uses) in enumerate(rows):
            color = self._category_colors.get(
                name, base_category_color(name, stored)
            )
            button = ColorChoiceButton(color)
            button.setFont(font(11, 400))
            button.setFixedWidth(114)
            button.colorChanged.connect(
                lambda chosen, key=name: self._category_colors.__setitem__(
                    key, chosen
                )
            )
            self.category_table.setCellWidget(index, 0, button)
            self.category_color_buttons[name] = button

            for column, text, align in (
                (1, name, Qt.AlignmentFlag.AlignLeft),
                (2, money(amount), Qt.AlignmentFlag.AlignRight),
                (3, str(uses), Qt.AlignmentFlag.AlignRight),
            ):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                item.setTextAlignment(align | Qt.AlignmentFlag.AlignVCenter)
                item.setFont(font(12, 400))
                self.category_table.setItem(index, column, item)

    @staticmethod
    def _normalized_frame_colors(settings: dict) -> dict:
        panels = {key: DEFAULT_FRAME_COLORS[key] for key in FRAME_PANEL_KEYS}
        panels.update(settings.get("panels") or {})
        single = settings.get("single") or DEFAULT_FRAME_COLORS["spending"]
        mode = settings.get("mode") if settings.get("mode") in (
            "theme",
            "single",
            "custom",
        ) else "theme"
        return {"mode": mode, "single": single, "panels": panels}

    def _update_preview(self, *_args) -> None:
        family = self.family_combo.currentText().strip() or font_family()
        for role, preview in (
            ("body", self.preview_body),
            ("heading", self.preview_heading),
            ("emphasis", self.preview_emphasis),
        ):
            weight = int(self.weight_combos[role].currentData() or 400)
            chosen = QFont(family)
            chosen.setPixelSize(15 if role == "body" else 16)
            chosen.setWeight(QFont.Weight(weight))
            preview.setFont(chosen)

    def accept(self) -> None:
        family = self.family_combo.currentText().strip()
        weights = {
            role: int(combo.currentData() or 0)
            for role, combo in self.weight_combos.items()
        }
        panels = {
            key: button.color()
            for key, button in self.frame_color_buttons.items()
        }
        frames = self._normalized_frame_colors(
            {
                "mode": self.frame_mode_combo.currentData(),
                "single": self.single_frame_color.color(),
                "panels": panels,
            }
        )
        overrides = dict(self._saved_category_colors)
        for name, button in self.category_color_buttons.items():
            self._category_colors[name] = button.color()
        for name, default in self._category_defaults.items():
            chosen = self._category_colors.get(name, default)
            if chosen == default:
                overrides.pop(name, None)
            else:
                overrides[name] = chosen
        if (
            family != font_family_choice()
            or weights != font_weights_choice()
            or frames != self._initial_frame_colors
            or overrides != self._saved_category_colors
        ):
            remember_font_family(family)
            remember_font_weights(weights)
            remember_frame_colors(
                {
                    "mode": frames["mode"],
                    "single": self.single_frame_color.color(),
                    "panels": panels,
                }
            )
            remember_category_colors(overrides)
            self.changed = True
        super().accept()


class CategoryDialog(QDialog):
    """Create or edit a category, optionally as someone's subcategory."""

    def __init__(
        self,
        store: DataStore,
        category: Category | None = None,
        parent_id: int | None = None,
        parent: QWidget | None = None,
        kind: str = "expense",
    ):
        super().__init__(parent)
        self.store = store
        self.category = category
        self.setWindowTitle("Edit Category" if category else "New Category")
        self.setModal(True)
        self.setMinimumWidth(430)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)

        heading = QLabel("Edit category" if category else "Add a category")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        intro = QLabel(
            "Subcategories share their parent's type and roll up into its "
            "charts, reports and budgets."
        )
        intro.setWordWrap(True)
        intro.setFont(font(13, 400))
        intro.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(intro)

        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(16)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Category name")
        if category is not None:
            self.name_edit.setText(category.name)
        self.name_edit.setFocus()
        form.addRow("Name", self.name_edit)

        self.kind_combo = QComboBox()
        self.kind_combo.addItem("Expense", "expense")
        self.kind_combo.addItem("Income", "income")
        if category is not None and category.kind == "income":
            self.kind_combo.setCurrentIndex(1)
        elif category is None and kind == "income":
            self.kind_combo.setCurrentIndex(1)
        form.addRow("Type", self.kind_combo)

        self.parent_combo = QComboBox()
        self._rebuild_parents()
        form.addRow("Parent", self.parent_combo)
        root.addLayout(form)

        if parent_id is not None:
            index = self.parent_combo.findData(parent_id)
            if index >= 0:
                self.parent_combo.setCurrentIndex(index)
        elif category is not None and category.parent_id is not None:
            index = self.parent_combo.findData(category.parent_id)
            if index >= 0:
                self.parent_combo.setCurrentIndex(index)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        save = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        for button in (cancel, save):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setAutoDefault(False)
        save.setProperty("role", "primary")
        save.setAutoDefault(True)
        save.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

        self.kind_combo.currentIndexChanged.connect(self._rebuild_parents)

    def _rebuild_parents(self) -> None:
        kind = self.kind_combo.currentData()
        current = self.parent_combo.currentData()
        self.parent_combo.blockSignals(True)
        self.parent_combo.clear()
        self.parent_combo.addItem("None — top level", None)
        for category in ordered_categories(self.store.categories()):
            if category.kind != kind or category.parent_id is not None:
                continue
            if self.category is not None and category.id == self.category.id:
                continue
            self.parent_combo.addItem(category.name, category.id)
        index = self.parent_combo.findData(current)
        self.parent_combo.setCurrentIndex(index if index >= 0 else 0)
        self.parent_combo.blockSignals(False)

    def values(self) -> tuple[str, str, int | None]:
        """(name, kind, parent id) as entered."""
        return (
            self.name_edit.text().strip(),
            self.kind_combo.currentData(),
            self.parent_combo.currentData(),
        )


class _SortItem(QTableWidgetItem):
    """Table item that sorts by an explicit key instead of its display text."""

    def __init__(self, text: str, sort_key):
        super().__init__(text)
        self._sort_key = sort_key

    def __lt__(self, other) -> bool:
        if isinstance(other, _SortItem):
            return self._sort_key < other._sort_key
        return super().__lt__(other)


class CategoryTransactionsDialog(QDialog):
    """All transactions filed under one category, newest first."""

    def __init__(
        self,
        store: DataStore,
        category: Category | None,
        parent: QWidget | None = None,
        *,
        start: date | None = None,
        end: date | None = None,
        account_id: int | None = None,
        initial_search: str = "",
    ):
        super().__init__(parent)
        self.store = store
        self.category = category
        self.changed = False
        self._rows = []
        self._sort_column = 0
        self._sort_order = Qt.SortOrder.DescendingOrder
        self.start = start
        self.end = end
        self.account_id = account_id
        self.initial_search = initial_search
        self._has_children = category is not None and (
            category.parent_id is None
            and any(
                child.parent_id == category.id
                for child in store.categories()
            )
        )
        title_name = category.full_name if category is not None else "Uncategorized"
        self.setWindowTitle(f"Transactions — {title_name}")
        self.setModal(True)
        self.setMinimumSize(860, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        heading = QLabel("Transactions")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        context: list[str] = []
        if start is not None and end is not None:
            context.append(
                f"{friendly_date(start.isoformat())} – "
                f"{friendly_date(end.isoformat())}"
            )
        if account_id is not None:
            account = store.account(account_id)
            if account is not None:
                context.append(account.name)
        suffix = f" · {' · '.join(context)}" if context else ""
        if category is None:
            lead = "Posted uncategorized transactions"
        else:
            lead = f"Posted transactions in “{category.full_name}”"
        subtitle = QLabel(f"{lead}{suffix}. Click a column header to sort.")
        subtitle.setWordWrap(True)
        subtitle.setFont(font(13, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        controls = QHBoxLayout()
        controls.setSpacing(12)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search payee, memo, account or tags…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(300)
        controls.addWidget(self.search_edit)
        controls.addStretch(1)
        self.voided_check = QCheckBox("Include voided")
        self.voided_check.setChecked(False)
        self.voided_check.setToolTip("Also show voided transactions.")
        controls.addWidget(self.voided_check)
        self.sub_check = QCheckBox("Include subcategories")
        self.sub_check.setChecked(True)
        self.sub_check.setVisible(self._has_children)
        self.sub_check.setToolTip(
            "Also show transactions filed under this category's subcategories."
        )
        controls.addWidget(self.sub_check)
        root.addLayout(controls)

        self.summary = QLabel("")
        self.summary.setFont(font(13, 500))
        self.summary.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(self.summary)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Date", "Account", "Payee", "Category", "Status", "Amount"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.itemDoubleClicked.connect(
            lambda _item: self._edit_selected()
        )
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.table.customContextMenuRequested.connect(
            self._show_context_menu
        )
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.table)
            shortcut.setContext(
                Qt.ShortcutContext.WidgetWithChildrenShortcut
            )
            shortcut.activated.connect(self._edit_selected)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(0, Qt.SortOrder.DescendingOrder)
        header.sectionClicked.connect(self._header_clicked)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(0, 105)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 140)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(3, 190)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(4, 100)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(5, 120)
        root.addWidget(self.table, 1)

        self.edit_button = QPushButton("Edit")
        self.edit_button.setAutoDefault(False)
        self.edit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_button.setEnabled(False)
        self.edit_button.setToolTip(
            "Edit the selected transaction (Enter or double-click)"
        )
        self.edit_button.clicked.connect(self._edit_selected)

        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.accept)
        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_row.addWidget(self.edit_button)
        close_row.addWidget(close)
        root.addLayout(close_row)

        self.search_edit.textChanged.connect(self._refresh)
        self.voided_check.toggled.connect(self._refresh)
        self.sub_check.toggled.connect(self._reload)
        if initial_search:
            self.search_edit.setText(initial_search)
        self._reload()

    # ------------------------------------------------------------------- data
    def _reload(self) -> None:
        if self.category is None:
            rows = self.store.uncategorized_transactions()
        else:
            include = self._has_children and self.sub_check.isChecked()
            rows = self.store.category_transactions(
                self.category.id, include_subcategories=include
            )
        if self.start is not None:
            rows = [row for row in rows if row.date >= self.start.isoformat()]
        if self.end is not None:
            rows = [row for row in rows if row.date <= self.end.isoformat()]
        if self.account_id is not None:
            rows = [
                row for row in rows if row.account_id == self.account_id
            ]
        self._rows = rows
        self._refresh()

    def _refresh(self) -> None:
        text = fold_search(self.search_edit.text().strip())
        rows = self._rows
        if not self.voided_check.isChecked():
            rows = [row for row in rows if not row.voided]
        if text:
            rows = [
                row
                for row in rows
                if text
                in fold_search(
                    " ".join(
                        (
                            row.payee,
                            row.account_name,
                            row.category_name,
                            row.memo,
                            row.tags,
                        )
                    )
                )
            ]
        self._populate(rows)

    def _populate(self, rows: list[TransactionRow]) -> None:
        selected_id = None
        selected = self.table.selectedItems()
        if selected:
            value = selected[0].data(Qt.ItemDataRole.UserRole)
            if value is not None:
                selected_id = int(value)

        status_rank = {"Open": 0, "Cleared": 1, "Reconciled": 2, "Void": 3}
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            date_item = _SortItem(
                friendly_date(row.date), (row.date, row.id)
            )
            date_item.setForeground(QColor(C.TEXT))
            self.table.setItem(index, 0, date_item)

            account_item = _SortItem(
                row.account_name,
                (row.account_name.casefold(), row.date, row.id),
            )
            account_item.setForeground(QColor(C.TEXT))
            self.table.setItem(index, 1, account_item)

            payee = row.payee or ""
            payee_item = _SortItem(
                payee, (payee.casefold(), row.date, row.id)
            )
            payee_item.setForeground(QColor(C.TEXT))
            self.table.setItem(index, 2, payee_item)

            category_item = _SortItem(
                row.category_name,
                (row.category_name.casefold(), row.date, row.id),
            )
            category_item.setForeground(QColor(C.TEXT))
            pixmap = QPixmap(10, 10)
            fallback = C.MUTED if row.transfer_id else C.RED_BAR
            pixmap.fill(QColor(row.category_color or fallback))
            category_item.setIcon(QIcon(pixmap))
            self.table.setItem(index, 3, category_item)

            status_text = self._status(row)
            status_item = _SortItem(
                status_text,
                (
                    status_rank.get(status_text, 9),
                    status_text,
                    row.date,
                    row.id,
                ),
            )
            status_item.setForeground(
                QColor(C.MUTED if row.voided else C.TEXT)
            )
            self.table.setItem(index, 4, status_item)

            amount = _SortItem(
                money(row.amount), (row.amount, row.date, row.id)
            )
            amount.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            if row.voided:
                strike = font(13, 400)
                strike.setStrikeOut(True)
                amount.setFont(strike)
                amount.setForeground(QColor(C.MUTED))
            else:
                amount.setForeground(
                    QColor(C.ORANGE if row.amount < 0 else C.GREEN)
                )
            self.table.setItem(index, 5, amount)
            for column in range(self.table.columnCount()):
                item = self.table.item(index, column)
                if item is not None:
                    item.setData(Qt.ItemDataRole.UserRole, row.id)

        self._apply_sort(selected_id)

        total = sum(row.amount for row in rows if not row.voided)
        voided = sum(1 for row in rows if row.voided)
        count = len(rows)
        parts = [
            f"{count} transaction{'s' if count != 1 else ''}",
            f"net {money(total)}",
        ]
        if voided:
            parts.append(f"{voided} voided excluded")
        self.summary.setText("  ·  ".join(parts))

    def _header_clicked(self, column: int) -> None:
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
                if column in (0, 5)
                else Qt.SortOrder.AscendingOrder
            )
        self._apply_sort()

    def _apply_sort(self, selected_id: int | None = None) -> None:
        if selected_id is None:
            selected = self.table.selectedItems()
            if selected:
                value = selected[0].data(Qt.ItemDataRole.UserRole)
                if value is not None:
                    selected_id = int(value)
        header = self.table.horizontalHeader()
        header.setSortIndicator(self._sort_column, self._sort_order)
        self.table.sortItems(self._sort_column, self._sort_order)
        if selected_id is not None:
            for index in range(self.table.rowCount()):
                item = self.table.item(index, 0)
                if (
                    item is not None
                    and item.data(Qt.ItemDataRole.UserRole) == selected_id
                ):
                    self.table.selectRow(index)
                    break

    def _selection_changed(self) -> None:
        self.edit_button.setEnabled(self._selected_transaction_id() is not None)

    def _selected_transaction_id(self) -> int | None:
        selected = self.table.selectedItems()
        if not selected:
            return None
        value = selected[0].data(Qt.ItemDataRole.UserRole)
        return int(value) if value is not None else None

    def _show_context_menu(self, pos) -> None:
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        self.table.selectRow(index.row())
        menu = QMenu(self)
        edit_action = menu.addAction("Edit Transaction…")
        edit_action.triggered.connect(self._edit_selected)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _edit_selected(self) -> None:
        transaction_id = self._selected_transaction_id()
        if transaction_id is None:
            return
        source = self.store.transaction(transaction_id)
        if source is None:
            return
        draft = TransactionDraft(
            date=source.date,
            account_id=source.account_id,
            payee=source.payee,
            category_id=source.category_id,
            amount=source.amount,
            memo=source.memo,
            cleared=source.cleared,
            reconciled=source.reconciled,
            remind=source.remind,
            flagged=source.flagged,
            voided=source.voided,
            payment=source.payment,
            number=source.number,
            tags=source.tags,
            splits=list(source.splits),
        )
        dialog = TransactionDialog(
            self.store,
            self.store.accounts(),
            self.store.categories(),
            draft=draft,
            title="Edit Transaction",
            parent=self,
        )
        if dialog.exec() != TransactionDialog.DialogCode.Accepted:
            return
        new_draft = dialog.draft()
        if new_draft is None:
            return
        if new_draft.transfer_account_id is not None:
            self.store.delete_transaction(source.id)
            self.store.add_transfer(
                new_draft, new_draft.transfer_account_id
            )
        else:
            self.store.update_transaction(source.id, new_draft)
        self.changed = True
        self._reload()

    @staticmethod
    def _status(row: TransactionRow) -> str:
        if row.voided:
            return "Void"
        if row.reconciled:
            return "Reconciled"
        if row.cleared:
            return "Cleared"
        return "Open"


class _CategoryTree(QTreeWidget):
    """Category tree that hands internal drag-and-drop drops to the dialog."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.move_handler = None

    def dropEvent(self, event):  # noqa: N802
        if self.move_handler is not None:
            self.move_handler(self, event)
            event.ignore()
            return
        super().dropEvent(event)


class CategoriesDialog(QDialog):
    """Manage categories, their subcategories and transaction counts."""

    def __init__(self, store: DataStore, parent: QWidget | None = None):
        super().__init__(parent)
        self.store = store
        self.changed = False
        self._expanded_ids: set[int] | None = None
        self._previous_query = ""
        self.setWindowTitle("Categories")
        self.setModal(True)
        self.setMinimumSize(640, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        heading_row = QHBoxLayout()
        heading_row.setSpacing(8)
        heading = QLabel("Categories")
        heading.setFont(font(18, 600))
        heading_row.addWidget(heading)
        heading_row.addStretch(1)

        self.expand_button = QPushButton("Expand all")
        self.collapse_button = QPushButton("Collapse all")
        for button in (self.expand_button, self.collapse_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFont(font(12, 400))
            button.setFlat(True)
            button.setStyleSheet(f"color:{C.MUTED};")
        self.expand_button.clicked.connect(self._expand_all)
        self.collapse_button.clicked.connect(self._collapse_all)
        heading_row.addWidget(self.expand_button)
        heading_row.addWidget(self.collapse_button)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Alphabetical", "alpha")
        self.sort_combo.addItem("Manual (drag to reorder)", "manual")
        self.sort_combo.addItem("Most transactions", "count_desc")
        self.sort_combo.addItem("Fewest transactions", "count_asc")
        self.sort_combo.setFont(font(12, 400))
        self.sort_combo.setFixedWidth(190)
        self.sort_combo.setToolTip("Sort categories and their subcategories")
        self.sort_combo.currentIndexChanged.connect(self._sort_changed)
        heading_row.addWidget(self.sort_combo)
        root.addLayout(heading_row)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFont(font(13, 400))
        self.search_edit.setFixedHeight(28)
        self.search_edit.textChanged.connect(self._search_changed)
        find_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        find_shortcut.activated.connect(self._focus_search)
        search_container = QWidget()
        search_layout = QHBoxLayout(search_container)
        search_layout.setContentsMargins(0, 0, 0, 6)
        search_layout.setSpacing(0)
        search_layout.addWidget(self.search_edit)
        search_container.setFixedWidth(210)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setCornerWidget(search_container, Qt.Corner.TopRightCorner)
        self.expense_listing = self._make_listing()
        self.income_listing = self._make_listing()
        self.tabs.addTab(self.expense_listing, "Expense")
        self.tabs.addTab(self.income_listing, "Income")
        self.tabs.currentChanged.connect(self._update_buttons)
        root.addWidget(self.tabs, 1)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self.new_button = QPushButton("New…")
        self.edit_button = QPushButton("Edit…")
        self.transactions_button = QPushButton("Transactions…")
        self.transactions_button.setToolTip(
            "Show the transactions filed under the selected category"
        )
        self.color_button = QPushButton("Color…")
        self.color_button.setToolTip(
            "Change the selected category's tag color"
        )
        self.delete_button = QPushButton("Delete")
        self.delete_button.setToolTip(
            "Delete the selected categories (Del)"
        )
        close = QPushButton("Close")
        for button in (
            self.new_button,
            self.edit_button,
            self.transactions_button,
            self.color_button,
            self.delete_button,
            close,
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFont(font(13, 400))
        self.new_button.setProperty("role", "primary")
        self.new_button.clicked.connect(self.new_category)
        self.edit_button.clicked.connect(self.edit_category)
        self.transactions_button.clicked.connect(self.show_transactions)
        self.color_button.clicked.connect(self.change_color)
        self.delete_button.clicked.connect(self.delete_category)
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        button_row.addWidget(self.new_button)
        button_row.addWidget(self.edit_button)
        button_row.addWidget(self.transactions_button)
        button_row.addWidget(self.color_button)
        button_row.addWidget(self.delete_button)
        button_row.addStretch(1)
        button_row.addWidget(close)
        root.addLayout(button_row)

        self._reload_list()

    # ------------------------------------------------------------------ rows
    def _make_listing(self) -> QTreeWidget:
        listing = _CategoryTree()
        listing.move_handler = self._handle_category_drop
        listing.setColumnCount(2)
        listing.setHeaderLabels(["Category", "Transactions"])
        listing.headerItem().setTextAlignment(
            1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        listing.setFont(font(13, 400))
        listing.setIconSize(QSize(12, 12))
        listing.setIndentation(16)
        listing.setUniformRowHeights(True)
        listing.setRootIsDecorated(True)
        listing.setAllColumnsShowFocus(True)
        listing.setExpandsOnDoubleClick(False)
        listing.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        listing.setDefaultDropAction(Qt.DropAction.MoveAction)
        listing.setDragEnabled(True)
        listing.setAcceptDrops(True)
        listing.setDropIndicatorShown(True)
        listing.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        listing.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        listing.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        listing.itemDoubleClicked.connect(
            lambda _item, _column: self.edit_category()
        )
        listing.itemSelectionChanged.connect(self._update_buttons)
        listing.installEventFilter(self)
        header = listing.header()
        header.setHighlightSections(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 118)
        header.setFixedHeight(31)
        return listing

    @property
    def listing(self) -> QTreeWidget:
        """The tree shown in the active tab (Expense by default)."""
        return self.tabs.currentWidget()

    def _current_kind(self) -> str:
        return "income" if self.tabs.currentWidget() is self.income_listing else "expense"

    def _focus_search(self) -> None:
        self.search_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search_edit.selectAll()

    def _search_changed(self, _text: str) -> None:
        selected = self._selected_category()
        self._reload_list(select_id=selected.id if selected is not None else None)

    def _sort_changed(self, _index: int) -> None:
        selected = self._selected_category()
        self._reload_list(select_id=selected.id if selected is not None else None)

    def _has_children(self, category_id: int) -> bool:
        return any(
            category.parent_id == category_id
            for category in self.store.categories()
        )

    def _handle_category_drop(self, tree: QTreeWidget, event) -> None:
        items = tree.selectedItems()
        if len(items) != 1:
            return
        dragged_id = items[0].data(0, Qt.ItemDataRole.UserRole)
        if dragged_id is None:
            return
        target_item = tree.itemAt(event.position().toPoint())
        target_id = (
            target_item.data(0, Qt.ItemDataRole.UserRole)
            if target_item is not None
            else None
        )
        position = tree.dropIndicatorPosition()
        if (
            target_id is None
            or position == QAbstractItemView.DropIndicatorPosition.OnViewport
        ):
            mode = "end"
        elif position == QAbstractItemView.DropIndicatorPosition.OnItem:
            mode = "on"
        elif position == QAbstractItemView.DropIndicatorPosition.AboveItem:
            mode = "above"
        else:
            mode = "below"
        self._move_category(
            int(dragged_id),
            int(target_id) if target_id is not None else None,
            mode,
        )

    def _move_category(
        self, dragged_id: int, target_id: int | None, position: str
    ) -> bool:
        categories = {
            category.id: category for category in self.store.categories()
        }
        dragged = categories.get(dragged_id)
        if dragged is None:
            return False
        if target_id is not None and target_id == dragged_id:
            return False
        target = categories.get(target_id) if target_id is not None else None

        if position == "on":
            if target is None:
                return False
            if target.parent_id is not None:
                self._warn(
                    ValueError(
                        "Subcategories cannot have their own subcategories."
                    )
                )
                return False
            new_parent = target.id
        elif position in ("above", "below"):
            if target is None:
                return False
            if target.parent_id == dragged.id:
                self._warn(
                    ValueError(
                        "A category cannot be placed next to its own subcategory."
                    )
                )
                return False
            new_parent = target.parent_id
        else:
            new_parent = None
            target = None

        if self._has_children(dragged.id) and new_parent is not None:
            self._warn(
                ValueError(
                    "Move its subcategories out first; only two levels are supported."
                )
            )
            return False

        if dragged.parent_id != new_parent:
            self.store.update_category(
                dragged.id,
                dragged.name,
                dragged.kind,
                new_parent,
                color=dragged.color,
            )

        siblings = [
            category
            for category in self.store.categories()
            if category.kind == dragged.kind
            and category.parent_id == new_parent
            and category.id != dragged.id
        ]
        sort_mode = self.sort_combo.currentData() or "alpha"
        counts = self.store.category_transaction_counts()

        def order_key(category: Category):
            if sort_mode == "manual":
                return (
                    category.sort_order,
                    category.name.casefold(),
                    category.id,
                )
            if sort_mode == "alpha":
                return (category.name.casefold(), category.id)
            direct, total = counts.get(category.id, (0, 0))
            value = total if category.parent_id is None else direct
            if sort_mode == "count_asc":
                return (value, category.name.casefold(), category.id)
            return (-value, category.name.casefold(), category.id)

        siblings.sort(key=order_key)
        ordered = [category.id for category in siblings]
        if target is not None and position in ("above", "below"):
            index = (
                ordered.index(target.id)
                if target.id in ordered
                else len(ordered)
            )
            if position == "below":
                index += 1
            ordered.insert(index, dragged.id)
        else:
            ordered.append(dragged.id)
        self.store.set_category_order(ordered)

        self.changed = True
        manual_index = self.sort_combo.findData("manual")
        if manual_index >= 0 and self.sort_combo.currentIndex() != manual_index:
            self.sort_combo.blockSignals(True)
            self.sort_combo.setCurrentIndex(manual_index)
            self.sort_combo.blockSignals(False)
        self._reload_list(select_id=dragged.id)
        return True

    def _capture_expanded(self) -> set[int]:
        ids: set[int] = set()
        for listing in (self.expense_listing, self.income_listing):
            for index in range(listing.topLevelItemCount()):
                item = listing.topLevelItem(index)
                if item.isExpanded():
                    ids.add(int(item.data(0, Qt.ItemDataRole.UserRole)))
        return ids

    def _visible_parent_ids(self) -> set[int]:
        ids: set[int] = set()
        for listing in (self.expense_listing, self.income_listing):
            for index in range(listing.topLevelItemCount()):
                item = listing.topLevelItem(index)
                if item.childCount():
                    ids.add(int(item.data(0, Qt.ItemDataRole.UserRole)))
        return ids

    def _expand_all(self) -> None:
        for listing in (self.expense_listing, self.income_listing):
            listing.expandAll()
        self._expanded_ids = self._visible_parent_ids()

    def _collapse_all(self) -> None:
        for listing in (self.expense_listing, self.income_listing):
            listing.collapseAll()
        self._expanded_ids = set()

    def _reload_list(self, select_id: int | None = None) -> None:
        query = fold_search(self.search_edit.text().strip())
        if (
            not query
            and not self._previous_query
            and self._expanded_ids is not None
        ):
            self._expanded_ids = self._capture_expanded()

        sort_mode = self.sort_combo.currentData() or "alpha"
        categories = self.store.categories()
        counts = self.store.category_transaction_counts()
        children_by_parent: dict[int, list[Category]] = {}
        for category in categories:
            if category.parent_id is not None:
                children_by_parent.setdefault(category.parent_id, []).append(
                    category
                )

        by_kind: dict[str, list[Category]] = {"expense": [], "income": []}
        matching = {"expense": 0, "income": 0}
        for category in categories:
            kind = "income" if category.kind == "income" else "expense"
            by_kind[kind].append(category)
            if not query or query in fold_search(category.full_name):
                matching[kind] += 1

        def matches(category: Category) -> bool:
            return bool(query) and query in fold_search(category.full_name)

        def sort_key(category: Category, is_parent: bool):
            direct, total = counts.get(category.id, (0, 0))
            value = total if is_parent else direct
            if sort_mode == "alpha":
                return (category.name.casefold(), category.id)
            if sort_mode == "manual":
                return (
                    category.sort_order,
                    category.name.casefold(),
                    category.id,
                )
            if sort_mode == "count_asc":
                return (value, category.name.casefold(), category.id)
            return (-value, category.name.casefold(), category.id)

        listings = {
            "expense": self.expense_listing,
            "income": self.income_listing,
        }
        for kind, listing in listings.items():
            listing.clear()
            entries: list[tuple[Category, list[Category]]] = []
            for parent in [
                category
                for category in by_kind[kind]
                if category.parent_id is None
            ]:
                children = children_by_parent.get(parent.id, [])
                if query:
                    parent_match = matches(parent)
                    visible_children = (
                        children
                        if parent_match
                        else [child for child in children if matches(child)]
                    )
                    if not parent_match and not visible_children:
                        continue
                else:
                    visible_children = children
                entries.append((parent, visible_children))

            entries.sort(key=lambda entry: sort_key(entry[0], True))
            for parent, visible_children in entries:
                direct, total = counts.get(parent.id, (0, 0))
                parent_item = self._item(parent, total, direct, True)
                listing.addTopLevelItem(parent_item)
                for child in sorted(
                    visible_children,
                    key=lambda category: sort_key(category, False),
                ):
                    child_direct = counts.get(child.id, (0, 0))[0]
                    parent_item.addChild(
                        self._item(
                            child, child_direct, child_direct, False
                        )
                    )

            if query or self._expanded_ids is None:
                listing.expandAll()
            else:
                for index in range(listing.topLevelItemCount()):
                    item = listing.topLevelItem(index)
                    item.setExpanded(
                        int(item.data(0, Qt.ItemDataRole.UserRole))
                        in self._expanded_ids
                    )

        if query:
            if (
                self.tabs.currentIndex() == 0
                and matching["expense"] == 0
                and matching["income"] > 0
            ):
                self.tabs.setCurrentIndex(1)
            elif (
                self.tabs.currentIndex() == 1
                and matching["income"] == 0
                and matching["expense"] > 0
            ):
                self.tabs.setCurrentIndex(0)

        if self._expanded_ids is None:
            self._expanded_ids = self._visible_parent_ids()
        self._previous_query = query

        if select_id is not None:
            self._select_category(select_id)
        self._update_buttons()

    @staticmethod
    def _find_item(
        listing: QTreeWidget, category_id: int
    ) -> QTreeWidgetItem | None:
        for index in range(listing.topLevelItemCount()):
            item = listing.topLevelItem(index)
            if int(item.data(0, Qt.ItemDataRole.UserRole)) == category_id:
                return item
            for child_index in range(item.childCount()):
                child = item.child(child_index)
                if int(child.data(0, Qt.ItemDataRole.UserRole)) == category_id:
                    return child
        return None

    def _select_category(self, category_id: int) -> None:
        category = self.store.category(category_id)
        if category is None:
            return
        listing = (
            self.income_listing
            if category.kind == "income"
            else self.expense_listing
        )
        self.tabs.setCurrentWidget(listing)
        item = self._find_item(listing, category_id)
        if item is None:
            return
        parent = item.parent()
        if parent is not None:
            parent.setExpanded(True)
            if self._expanded_ids is not None:
                self._expanded_ids = self._capture_expanded()
        listing.setCurrentItem(item)
        listing.scrollToItem(item)

    @staticmethod
    def _item(
        category: Category,
        count: int,
        direct: int,
        is_parent: bool,
    ) -> QTreeWidgetItem:
        item = QTreeWidgetItem()
        pixmap = QPixmap(12, 12)
        pixmap.fill(QColor(theme_category_color(category.name, category.color)))
        item.setIcon(0, QIcon(pixmap))
        item.setText(0, category.name)
        item.setText(1, str(count))
        item.setTextAlignment(
            1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        item.setData(0, Qt.ItemDataRole.UserRole, category.id)
        item.setData(1, Qt.ItemDataRole.UserRole, count)
        if is_parent:
            item.setFont(0, font(13, 600))
            item.setFont(1, font(13, 600))
        item.setForeground(
            1, QBrush(QColor(C.TEXT if count else C.MUTED_DARK))
        )
        if is_parent:
            tooltip = f"{direct} directly · {count} including subcategories"
        else:
            tooltip = f"{count} transaction{'s' if count != 1 else ''}"
        item.setToolTip(0, tooltip)
        item.setToolTip(1, tooltip)
        return item

    def _selected_category(self) -> Category | None:
        item = self.listing.currentItem()
        if item is None:
            return None
        return self.store.category(item.data(0, Qt.ItemDataRole.UserRole))

    def _selected_categories(self) -> list[Category]:
        """All selected categories in the active tab, without duplicates."""
        categories: list[Category] = []
        seen: set[int] = set()
        for item in self.listing.selectedItems():
            category_id = item.data(0, Qt.ItemDataRole.UserRole)
            if category_id is None or int(category_id) in seen:
                continue
            category = self.store.category(int(category_id))
            if category is not None:
                categories.append(category)
                seen.add(category.id)
        return categories

    def _update_buttons(self, *_args) -> None:
        selected = self._selected_categories()
        self.edit_button.setEnabled(len(selected) == 1)
        self.transactions_button.setEnabled(len(selected) == 1)
        self.color_button.setEnabled(len(selected) == 1)
        self.delete_button.setEnabled(bool(selected))

    # ------------------------------------------------------------ keyboard
    def _is_delete_key(self, event) -> bool:
        return (
            event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
        )

    @staticmethod
    def _is_edit_key(event) -> bool:
        return (
            event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers()
            in (
                Qt.KeyboardModifier.NoModifier,
                Qt.KeyboardModifier.KeypadModifier,
            )
        )

    def eventFilter(self, watched, event):  # noqa: N802
        if watched in (self.expense_listing, self.income_listing):
            if self._is_edit_key(event):
                self.tabs.setCurrentWidget(watched)
                self.edit_category()
                return True
            if self._is_delete_key(event):
                self.tabs.setCurrentWidget(watched)
                self.delete_category()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):  # noqa: N802
        if self._is_delete_key(event):
            self.delete_category()
            return
        super().keyPressEvent(event)

    def _default_parent_id(self) -> int | None:
        """Parent to offer first when adding from the current selection."""
        selected = self._selected_category()
        if selected is None:
            return None
        return selected.parent_id if selected.parent_id is not None else selected.id

    # --------------------------------------------------------------- actions
    def show_transactions(self) -> None:
        selected = self._selected_categories()
        if len(selected) != 1:
            return
        dialog = CategoryTransactionsDialog(self.store, selected[0], self)
        dialog.exec()
        if dialog.changed:
            self.changed = True
            self._reload_list(select_id=selected[0].id)

    def new_category(self) -> None:
        dialog = CategoryDialog(
            self.store,
            None,
            self._default_parent_id(),
            self,
            kind=self._current_kind(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, kind, parent_id = dialog.values()
        try:
            category_id = self.store.add_category(name, kind, parent_id)
        except ValueError as error:
            self._warn(error)
            return
        self.changed = True
        self._reload_list(select_id=category_id)

    def edit_category(self) -> None:
        category = self._selected_category()
        if category is None:
            return
        old_name = category.name
        dialog = CategoryDialog(self.store, category, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, kind, parent_id = dialog.values()
        try:
            self.store.update_category(category.id, name, kind, parent_id)
        except ValueError as error:
            self._warn(error)
            return
        if old_name != name:
            overrides = category_color_overrides()
            if old_name in overrides:
                overrides[name] = overrides.pop(old_name)
                remember_category_colors(overrides)
                set_category_color_overrides(overrides)
        self.changed = True
        self._reload_list(select_id=category.id)

    def change_color(self) -> None:
        category = self._selected_category()
        if category is None:
            return
        current = theme_category_color(category.name, category.color)
        chosen = QColorDialog.getColor(
            QColor(current), self, f"Color for {category.name}"
        )
        if not chosen.isValid():
            return
        overrides = category_color_overrides()
        base = base_category_color(category.name, category.color)
        color = chosen.name()
        if color.lower() == base.lower():
            overrides.pop(category.name, None)
        else:
            overrides[category.name] = color
        remember_category_colors(overrides)
        set_category_color_overrides(overrides)
        self.changed = True
        self._reload_list(select_id=category.id)

    def delete_category(self) -> None:
        selected = self._selected_categories()
        if not selected:
            return
        if len(selected) == 1:
            category = selected[0]
            if category.parent_id is not None:
                question = (
                    f"Delete “{category.full_name}”?\n\n"
                    f"Its transactions move to “{category.parent_name}”."
                )
            else:
                question = (
                    f"Delete “{category.name}”?\n\n"
                    "Its transactions become uncategorized and its "
                    "subcategories become top-level categories."
                )
            title = "Delete category"
        else:
            names = ", ".join(
                f"“{category.full_name}”" for category in selected[:5]
            )
            if len(selected) > 5:
                names += ", …"
            question = (
                f"Delete {len(selected)} categories?\n\n{names}\n\n"
                "Transactions in deleted subcategories move to their parent; "
                "transactions in deleted top-level categories become "
                "uncategorized. Subcategories that are not selected become "
                "top-level categories."
            )
            title = "Delete categories"
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(question)
        box.setInformativeText("This action cannot be undone.")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setStandardButtons(
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel
        )
        delete_button = box.button(QMessageBox.StandardButton.Discard)
        if delete_button is not None:
            delete_button.setText("Delete")
            delete_button.setToolTip("Delete (E)")
            delete_shortcut = QShortcut(QKeySequence("E"), box)
            delete_shortcut.activated.connect(delete_button.click)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if box.exec() != QMessageBox.StandardButton.Discard:
            return
        # Remove subcategories first so their transactions move to a selected
        # parent before that parent is removed in turn.
        ordered = sorted(
            selected,
            key=lambda category: (
                category.parent_id is None,
                category.name.casefold(),
                category.id,
            ),
        )
        for category in ordered:
            self.store.delete_category(category.id)
        overrides = category_color_overrides()
        removed_override = False
        for category in selected:
            if category.name in overrides:
                overrides.pop(category.name, None)
                removed_override = True
        if removed_override:
            remember_category_colors(overrides)
            set_category_color_overrides(overrides)
        self.changed = True
        self._reload_list()

    def _warn(self, error: Exception) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Cannot save category")
        box.setText(str(error))
        box.setIcon(QMessageBox.Icon.Warning)
        box.exec()


class ListDialog(QDialog):
    def __init__(
        self,
        title: str,
        subtitle: str,
        rows: list[tuple[str, str]],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumSize(460, 460)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)
        heading = QLabel(title)
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        sub = QLabel(subtitle)
        sub.setWordWrap(True)
        sub.setFont(font(13, 400))
        sub.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(sub)

        listing = QListWidget()
        for name, detail in rows:
            listing.addItem(f"{name}\n{detail}" if detail else name)
        listing.setFont(font(13, 400))
        listing.setSpacing(2)
        root.addWidget(listing, 1)

        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        root.addLayout(row)


def about_text() -> str:
    return (
        f"<h3 style='color:{C.TITLE};'>{APP_NAME}</h3>"
        f"<p style='color:{C.TEXT_SOFT};'>A local-first personal finance dashboard.<br>"
        "Accounts, a transaction ledger, scheduled transactions, category spending and cash flow — "
        "built with Python, PySide6 and SQLite.</p>"
        f"<p style='color:{C.MUTED_DARK};'>Version {__version__} · no cloud, no account, no telemetry.</p>"
    )


SHORTCUT_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "Global",
        [
            ("Ctrl+K", "Show this shortcut list"),
            ("?", "Search the knowledge base and documentation"),
            ("Alt", "Show or hide the menu bar"),
            ("Ctrl+N", "New transaction"),
            ("Ctrl+Shift+N", "New account"),
            ("Ctrl+I", "Open the import transactions menu"),
            ("Ctrl+E", "Export CSV"),
            ("Ctrl+O", "Open database"),
            ("Ctrl+Alt+S", "Save database as"),
            ("Ctrl+Shift+S", "Save activity history as"),
            ("Ctrl+L", "Open the selected account's ledger"),
            ("Ctrl+R", "Open the reports window"),
            ("Ctrl+B", "Open the budgets window"),
            ("F5", "Refresh the dashboard"),
            ("Ctrl+,", "Preferences"),
            ("Ctrl+Q", "Quit"),
        ],
    ),
    (
        "Accounts list",
        [
            ("↑ / ↓", "Move between accounts"),
            ("Home / End", "Jump to the first or last account"),
            ("Enter", "Open the selected account's ledger"),
        ],
    ),
    (
        "Account ledger",
        [
            ("↑ / ↓", "Move between transactions"),
            ("Home / End", "Jump to the newest or oldest transaction"),
            ("Ctrl+F", "Focus the ledger search"),
            ("Enter", "Edit the selection (bulk edit when several rows are selected)"),
            ("E", "Edit the selected transaction(s)"),
            ("Delete", "Delete the selected transaction"),
            ("Ctrl+Z", "Undo the last ledger change"),
            ("Ctrl+R", "Reconcile the selected transactions"),
            ("Ctrl+C", "Copy the selected transaction(s)"),
            ("Ctrl+Shift+V", "Paste copied transaction(s) into this account"),
            ("Ctrl+V", "Toggle void on the selected transaction(s)"),
            ("Ctrl+B", "Toggle remind on the selected transaction(s)"),
            ("Ctrl+Shift+C", "Copy the selected memo(s)"),
            ("Ctrl+Shift+A", "Copy the selected amount(s) with thousands separators"),
            ("Ctrl+Shift+S", "Copy the selected transaction ID number(s)"),
            ("Shift+Up / Shift+Down", "Move the selected transaction(s) up or down within the same day"),
            ("Ctrl+N", "New transaction"),
            ("Ctrl+D", "Inherit a new transaction from the selection"),
            (
                "1–9, 0, -",
                "Toggle ledger columns (matches the bracketed number in each "
                "column header; 0 = 10, - = 11)",
            ),
            (
                "283",
                "Search amounts/text by number prefix; sign and cents are ignored",
            ),
            (
                "Ctrl+T",
                "Choose a saved template and apply it to the selection",
            ),
            (
                "Alt+V",
                "Void the highlighted exact-amount matches and reconcile the selected rows",
            ),
            (
                "Alt+H",
                "Highlight read-only matches for the selected row: exact-amount "
                "pairs within ±35 days, or subsets in the 7 days before",
            ),
            ("Ctrl+W / Esc", "Close the ledger"),
        ],
    ),
    (
        "Rules window",
        [
            ("Ctrl+F", "Focus the rule search box"),
        ],
    ),
    (
        "Templates window",
        [
            (
                "Enter / double-click",
                "Apply the selected template from the ledger, or edit it from Manage",
            ),
            ("Ctrl+D", "Duplicate the selected template"),
            ("Ctrl+F", "Focus the template search box"),
        ],
    ),
    (
        "Transaction window",
        [
            ("Enter", "Save the transaction"),
            ("Tab", "Move to the next field"),
            ("Alt/Ctrl+E/I/T", "Expense, Income or Transfer"),
            ("Ctrl+0–5", "No status, Flagged, Cleared, Reconciled, Remind, Voided"),
            ("Ctrl+R", "Mark the transaction reconciled"),
            ("Esc", "Cancel"),
        ],
    ),
    (
        "Categories",
        [
            ("Enter", "Edit the selected category"),
            ("Delete", "Delete the selected categories"),
            ("E", "Confirm deletion in the delete warning"),
            ("Ctrl+F", "Focus the category search box"),
        ],
    ),
    (
        "Import preview",
        [
            ("Space", "Check or uncheck the selected import rows"),
            ("Ctrl/Shift-click", "Select several preview rows"),
        ],
    ),
    (
        "Reports window",
        [
            (
                "Ctrl+1 / Ctrl+2 / Ctrl+3 / Ctrl+4",
                "Table, Pie chart, Bar chart or Sankey diagram",
            ),
            ("F5", "Refresh the report"),
            ("Ctrl+W / Esc", "Close the reports window"),
        ],
    ),
    (
        "Budgets window",
        [
            ("← / →", "Previous or next budget period"),
            ("Esc", "Close the budgets window"),
        ],
    ),
]


def _shortcut_rows() -> list[tuple[str, str, str]]:
    return [
        (group, shortcut, description)
        for group, items in SHORTCUT_GROUPS
        for shortcut, description in items
    ]


def shortcuts_text() -> str:
    """Rich-text fallback listing every shortcut by context."""
    parts: list[str] = []
    for group, items in SHORTCUT_GROUPS:
        parts.append(f"<b>{group}</b><br>")
        for shortcut, description in items:
            parts.append(f"<b>{shortcut}</b> &nbsp; {description}<br>")
        parts.append("<br>")
    parts.append(
        f"<span style='color:{C.MUTED};'>Press Ctrl+K anywhere in {APP_NAME} to "
        "open this list.</span>"
    )
    return "".join(parts)


class ShortcutsDialog(QDialog):
    """Searchable list of every keyboard shortcut, opened with Ctrl+K."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard Shortcuts")
        self.setModal(True)
        self.setMinimumSize(680, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        heading = QLabel("Keyboard shortcuts")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        subtitle = QLabel(
            f"Press Ctrl+K anywhere in {APP_NAME} to open this list, or press ? "
            "to search the knowledge base. Type below to filter by context, key "
            "or action; Esc closes."
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(13, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter shortcuts…")
        self.search_edit.setClearButtonEnabled(True)
        root.addWidget(self.search_edit)

        self.table = QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["Where", "Shortcut", "Action"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setFont(font(13, 400))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

        rows = _shortcut_rows()
        self.table.setRowCount(len(rows))
        for row, (group, shortcut, description) in enumerate(rows):
            for column, text in enumerate((group, shortcut, description)):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if column == 1:
                    item.setFont(font(13, 600))
                    item.setForeground(QColor(C.TITLE))
                self.table.setItem(row, column, item)
        root.addWidget(self.table, 1)

        self.search_edit.textChanged.connect(self._filter)
        self.search_edit.setFocus()

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)

    def _filter(self, text: str) -> None:
        needle = fold_search(text.strip())
        for row in range(self.table.rowCount()):
            match = not needle or any(
                needle in fold_search(self.table.item(row, column).text())
                for column in range(self.table.columnCount())
            )
            self.table.setRowHidden(row, not match)

    def visible_rows(self) -> int:
        """Number of shortcut rows currently shown (tests and future search)."""
        return sum(
            not self.table.isRowHidden(row) for row in range(self.table.rowCount())
        )

class KnowledgeBaseDialog(QDialog):
    """Searchable documentation browser opened with the ? key."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Knowledge Base")
        self.setModal(True)
        self.setMinimumSize(820, 600)
        self.resize(980, 680)
        self.articles: list[KnowledgeArticle] = parse_articles()
        self._matches: list[KnowledgeArticle] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        heading = QLabel("Knowledge Base")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        subtitle = QLabel(
            f"Press ? anywhere in {APP_NAME} to search the docs. Type one or "
            "more words such as “revert import”; Esc closes."
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(13, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Search the documentation… e.g. revert an import"
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFont(font(14, 400))
        self.search_edit.setMinimumHeight(38)
        root.addWidget(self.search_edit)

        self.summary_label = QLabel()
        self.summary_label.setFont(font(11, 400))
        self.summary_label.setStyleSheet(f"color:{C.MUTED_DARK};")
        root.addWidget(self.summary_label)

        split = QHBoxLayout()
        split.setSpacing(10)
        self.results = QListWidget()
        self.results.setObjectName("knowledgeResults")
        self.results.setMinimumWidth(270)
        self.results.setMaximumWidth(360)
        self.results.setWordWrap(True)
        self.results.setSpacing(2)
        self.results.setFont(font(12, 400))
        split.addWidget(self.results, 0)

        self.content = QTextBrowser()
        self.content.setObjectName("knowledgeContent")
        self.content.setOpenExternalLinks(True)
        self.content.setFont(font(13, 400))
        self.content.setStyleSheet(
            f"QTextBrowser {{ background:{C.PANEL}; color:{C.TEXT};"
            f" border:1px solid {C.LIST_BORDER}; border-radius:{radius(4)};"
            " padding:10px; }"
        )
        self.content.document().setDefaultStyleSheet(
            f"body {{ color:{C.TEXT}; }}"
            f"h1, h2, h3, h4 {{ color:{C.TITLE}; }}"
            f"a {{ color:{C.ACCENT_LIGHT}; }}"
            f"code {{ color:{C.ACCENT}; }}"
        )
        split.addWidget(self.content, 1)
        root.addLayout(split, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)

        self.search_edit.textChanged.connect(self.search)
        self.search_edit.installEventFilter(self)
        self.results.currentRowChanged.connect(self._show_current)
        self.search_edit.setFocus()
        self.search("")

    def eventFilter(self, obj, event):  # noqa: N802
        if (
            obj is self.search_edit
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_PageDown)
            and self.results.count()
        ):
            self.results.setFocus(Qt.FocusReason.ShortcutFocusReason)
            if self.results.currentRow() < 0:
                self.results.setCurrentRow(0)
            return True
        return super().eventFilter(obj, event)

    def search(self, query: str | None = None) -> list[KnowledgeArticle]:
        """Filter the docs and display the best matching article."""
        if query is None:
            query = self.search_edit.text()
        matches = search_articles(query, self.articles)
        self._matches = matches
        self.results.blockSignals(True)
        self.results.clear()
        for article in matches:
            item = QListWidgetItem(article.display_title)
            snippet = article_snippet(article, query)
            item.setToolTip(
                f"{article.breadcrumb}\n{snippet}"
                if snippet
                else article.breadcrumb
            )
            item.setData(Qt.ItemDataRole.UserRole, article.order)
            self.results.addItem(item)
        self.results.blockSignals(False)

        if not query.strip():
            self.summary_label.setText(
                f"{len(matches)} documentation topics — type to search"
            )
        elif matches:
            self.summary_label.setText(
                f"{len(matches)} matching topic(s) — use ↑/↓ to browse"
            )
        else:
            self.summary_label.setText(
                "No matching topics — try fewer or different words"
            )

        if matches:
            self.results.setCurrentRow(0)
            self._show_current(0)
        else:
            self.content.setHtml(
                f"<p style='color:{C.MUTED};'>No matching documentation. "
                "Try a shorter search or different keywords.</p>"
            )
        return matches

    def _show_current(self, row: int) -> None:
        if not (0 <= row < len(self._matches)):
            return
        article = self._matches[row]
        self.content.setMarkdown(f"# {article.title}\n\n{article.body}")
        self.content.verticalScrollBar().setValue(0)
