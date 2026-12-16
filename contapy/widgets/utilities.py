"""Desktop utilities companion: meters, daily readings and bill estimates."""

from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..branding import APP_NAME
from ..dates import format_date
from ..db import DataStore
from ..models import (
    UtilityBill,
    UtilityMeter,
    UtilityReading,
    ordered_categories,
)
from ..money import money
from ..theme import C, font, radius
from ..utilities import (
    UtilityInsights,
    consumption_between,
    utility_insights,
)


def _qdate(iso: str | None) -> QDate:
    if iso:
        try:
            value = date.fromisoformat(iso[:10])
            return QDate(value.year, value.month, value.day)
        except (TypeError, ValueError):
            pass
    today = date.today()
    return QDate(today.year, today.month, today.day)


def _iso(value: QDate) -> str:
    return f"{value.year():04d}-{value.month():02d}-{value.day():02d}"


def _table_item(
    text: str, *, align=None, user_data=None
) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if align is not None:
        item.setTextAlignment(align)
    if user_data is not None:
        item.setData(Qt.ItemDataRole.UserRole, user_data)
    return item


def _style_table(table: QTableWidget) -> None:
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.setShowGrid(False)
    table.setFont(font(12, 400))


class UtilityMeterDialog(QDialog):
    """Create or edit a utility meter."""

    def __init__(
        self,
        store: DataStore,
        meter: UtilityMeter | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.meter = meter
        self.setWindowTitle("Edit Meter" if meter else "New Meter")
        self.setModal(True)
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        heading = QLabel("Edit meter" if meter else "Add a utility meter")
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        form = QFormLayout()
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(14)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. House electricity")
        form.addRow("Name", self.name_edit)

        self.property_edit = QLineEdit()
        self.property_edit.setPlaceholderText("Optional property / house")
        form.addRow("Property", self.property_edit)

        self.kind_combo = QComboBox()
        self.kind_combo.addItem("Electricity", "Electricity")
        self.kind_combo.addItem("Water", "Water")
        form.addRow("Kind", self.kind_combo)

        self.account_combo = QComboBox()
        self.account_combo.addItem("(none)", None)
        for account in store.accounts():
            self.account_combo.addItem(account.name, account.id)
        form.addRow("Account", self.account_combo)

        self.category_combo = QComboBox()
        self.category_combo.addItem("(none)", None)
        for category in ordered_categories(store.categories()):
            if category.kind == "expense":
                self.category_combo.addItem(category.full_name, category.id)
        form.addRow("Bill category", self.category_combo)

        self.meter_number_edit = QLineEdit()
        self.meter_number_edit.setPlaceholderText("Optional meter / service number")
        form.addRow("Meter number", self.meter_number_edit)

        self.cycle_spin = QSpinBox()
        self.cycle_spin.setRange(1, 365)
        self.cycle_spin.setSuffix(" days")
        self.cycle_spin.setValue(30)
        form.addRow("Billing cycle", self.cycle_spin)

        self.rate_spin = QDoubleSpinBox()
        self.rate_spin.setRange(0.0, 999_999.0)
        self.rate_spin.setDecimals(4)
        self.rate_spin.setPrefix("$ ")
        self.rate_spin.setToolTip(
            "Optional cost per unit. Leave 0 to derive it from the latest linked bill."
        )
        form.addRow("Unit rate", self.rate_spin)

        self.fixed_spin = QDoubleSpinBox()
        self.fixed_spin.setRange(0.0, 999_999.0)
        self.fixed_spin.setDecimals(2)
        self.fixed_spin.setPrefix("$ ")
        form.addRow("Fixed charge", self.fixed_spin)

        self.multiplier_spin = QDoubleSpinBox()
        self.multiplier_spin.setRange(0.0001, 1_000_000.0)
        self.multiplier_spin.setDecimals(4)
        self.multiplier_spin.setValue(1.0)
        self.multiplier_spin.setToolTip(
            "Units per meter increment. Usually 1."
        )
        form.addRow("Multiplier", self.multiplier_spin)
        root.addLayout(form)

        note = QLabel(
            "Bills can be linked when a transaction uses this meter's category."
        )
        note.setWordWrap(True)
        note.setFont(font(11, 400))
        note.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(note)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        save = buttons.addButton(
            "Save meter", QDialogButtonBox.ButtonRole.AcceptRole
        )
        for button in (cancel, save):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAutoDefault(False)
        save.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self._save)
        root.addWidget(buttons)

        if meter is not None:
            self.name_edit.setText(meter.name)
            self.property_edit.setText(meter.property)
            kind_index = self.kind_combo.findData(meter.kind)
            if kind_index >= 0:
                self.kind_combo.setCurrentIndex(kind_index)
            account_index = self.account_combo.findData(meter.account_id)
            if account_index >= 0:
                self.account_combo.setCurrentIndex(account_index)
            category_index = self.category_combo.findData(meter.category_id)
            if category_index >= 0:
                self.category_combo.setCurrentIndex(category_index)
            self.meter_number_edit.setText(meter.meter_number)
            self.cycle_spin.setValue(max(1, meter.cycle_days))
            self.rate_spin.setValue(meter.unit_rate)
            self.fixed_spin.setValue(meter.fixed_charge)
            self.multiplier_spin.setValue(max(0.0001, meter.multiplier))

    def _save(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Missing name", "Give the meter a name.")
            return
        super().accept()

    def values(self) -> dict[str, object]:
        return {
            "name": self.name_edit.text().strip(),
            "kind": self.kind_combo.currentData(),
            "property": self.property_edit.text().strip(),
            "account_id": self.account_combo.currentData(),
            "category_id": self.category_combo.currentData(),
            "meter_number": self.meter_number_edit.text().strip(),
            "cycle_days": self.cycle_spin.value(),
            "unit_rate": self.rate_spin.value(),
            "fixed_charge": self.fixed_spin.value(),
            "multiplier": self.multiplier_spin.value(),
        }


class UtilityReadingDialog(QDialog):
    """Add or edit one daily meter reading."""

    def __init__(
        self,
        meter: UtilityMeter,
        reading: UtilityReading | None = None,
        suggested_value: float | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.meter = meter
        self.reading = reading
        self.setWindowTitle("Edit Reading" if reading else "Add Reading")
        self.setModal(True)
        self.setMinimumWidth(400)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        heading = QLabel(
            f"{'Edit' if reading else 'Add'} reading · {meter.name}"
        )
        heading.setFont(font(17, 600))
        root.addWidget(heading)

        form = QFormLayout()
        form.setVerticalSpacing(9)
        form.setHorizontalSpacing(14)
        self.date_edit = QDateEdit(_qdate(reading.taken_on if reading else None))
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setFixedWidth(160)
        form.addRow("Date", self.date_edit)

        self.value_spin = QDoubleSpinBox()
        self.value_spin.setRange(-999_999_999.0, 999_999_999.0)
        self.value_spin.setDecimals(3)
        self.value_spin.setSuffix(f" {meter.unit}")
        self.value_spin.setValue(
            reading.value
            if reading is not None
            else float(suggested_value if suggested_value is not None else 0.0)
        )
        self.value_spin.setMinimumWidth(200)
        form.addRow("Reading", self.value_spin)

        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("Optional note")
        form.addRow("Note", self.note_edit)
        root.addLayout(form)

        if reading is not None:
            self.note_edit.setText(reading.note)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        save = buttons.addButton(
            "Save reading", QDialogButtonBox.ButtonRole.AcceptRole
        )
        for button in (cancel, save):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAutoDefault(False)
        save.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

    def values(self) -> tuple[str, float, str]:
        return (
            _iso(self.date_edit.date()),
            self.value_spin.value(),
            self.note_edit.text().strip(),
        )


class UtilityBillLinkDialog(QDialog):
    """Choose a categorized transaction and period to link as a bill."""

    def __init__(
        self,
        meter: UtilityMeter,
        readings: list[UtilityReading],
        transactions,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.meter = meter
        self.readings = readings
        self.transactions = list(transactions)
        self.setWindowTitle("Link Utility Bill")
        self.setModal(True)
        self.setMinimumWidth(540)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        heading = QLabel(f"Link bill · {meter.name}")
        heading.setFont(font(17, 600))
        root.addWidget(heading)

        note = QLabel(
            "Only unlinked transactions in the meter's category "
            f"({meter.category_name or 'none'}) are shown."
        )
        note.setWordWrap(True)
        note.setFont(font(11, 400))
        note.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(note)

        form = QFormLayout()
        form.setVerticalSpacing(9)
        form.setHorizontalSpacing(14)
        self.transaction_combo = QComboBox()
        for transaction in self.transactions:
            label = (
                f"{format_date(transaction.date)} · "
                f"{transaction.payee or '(no payee)'} · "
                f"{money(abs(transaction.amount))}"
            )
            if transaction.memo:
                label += f" · {transaction.memo}"
            self.transaction_combo.addItem(label, transaction.id)
        form.addRow("Transaction", self.transaction_combo)

        self.start_edit = QDateEdit()
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd")
        self.start_edit.setFixedWidth(160)
        form.addRow("Period start", self.start_edit)

        self.end_edit = QDateEdit()
        self.end_edit.setCalendarPopup(True)
        self.end_edit.setDisplayFormat("yyyy-MM-dd")
        self.end_edit.setFixedWidth(160)
        form.addRow("Period end", self.end_edit)

        self.usage_label = QLabel("")
        self.usage_label.setFont(font(13, 600))
        self.usage_label.setStyleSheet(f"color:{C.ACCENT_LIGHT};")
        form.addRow("Usage from readings", self.usage_label)
        root.addLayout(form)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        link = buttons.addButton(
            "Link bill", QDialogButtonBox.ButtonRole.AcceptRole
        )
        for button in (cancel, link):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAutoDefault(False)
        link.setDefault(True)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

        self.transaction_combo.currentIndexChanged.connect(
            self._reset_period
        )
        self.start_edit.dateChanged.connect(
            lambda _value: self._update_usage()
        )
        self.end_edit.dateChanged.connect(
            lambda _value: self._update_usage()
        )
        self._reset_period()

    def _selected_transaction(self):
        transaction_id = self.transaction_combo.currentData()
        return next(
            (
                transaction
                for transaction in self.transactions
                if transaction.id == transaction_id
            ),
            None,
        )

    def _reset_period(self) -> None:
        transaction = self._selected_transaction()
        if transaction is None:
            return
        end_day = _qdate(transaction.date)
        start_day = end_day.addDays(-max(1, self.meter.cycle_days))
        self.start_edit.blockSignals(True)
        self.end_edit.blockSignals(True)
        self.start_edit.setDate(start_day)
        self.end_edit.setDate(end_day)
        self.start_edit.blockSignals(False)
        self.end_edit.blockSignals(False)
        self._update_usage()

    def _dates(self) -> tuple[date, date]:
        start = self.start_edit.date()
        end = self.end_edit.date()
        return (
            date(start.year(), start.month(), start.day()),
            date(end.year(), end.month(), end.day()),
        )

    def _update_usage(self) -> None:
        start, end = self._dates()
        if start > end:
            self.usage_label.setText("Start must be before end")
            return
        usage = consumption_between(
            self.readings, self.meter, start, end
        )
        self.usage_label.setText(
            f"{usage:.3f} {self.meter.unit}"
        )

    def accept(self) -> None:  # noqa: N802
        start, _end = self._dates()
        end_q = self.end_edit.date()
        end = date(end_q.year(), end_q.month(), end_q.day())
        if start > end:
            QMessageBox.warning(
                self,
                "Invalid period",
                "The billing period start must be before its end.",
            )
            return
        if self.transaction_combo.currentData() is None:
            return
        super().accept()

    def values(self) -> tuple[int, str, str, float]:
        transaction_id = int(self.transaction_combo.currentData())
        start, end = self._dates()
        usage = consumption_between(
            self.readings, self.meter, start, end
        )
        return transaction_id, start.isoformat(), end.isoformat(), usage


class UtilitiesWindow(QMainWindow):
    """Standalone utility-meter and daily-reading tracking window."""

    changed = Signal()

    def __init__(self, store: DataStore, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Window)
        self.store = store
        self._meters: list[UtilityMeter] = []
        self._readings: list[UtilityReading] = []
        self._bills: list[UtilityBill] = []
        self._insights: UtilityInsights | None = None
        self._selected_meter_id: int | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(f"Utilities — {APP_NAME}")
        self.setMinimumSize(1020, 640)
        self.resize(1220, 780)
        self.setStyleSheet(f"QMainWindow {{ background:{C.BG}; }}")
        self._build_ui()
        self.reload()

    # --------------------------------------------------------------------- ui
    def _build_ui(self) -> None:
        central = QWidget()
        central.setStyleSheet(f"background:{C.BG};")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setFixedHeight(84)
        header.setStyleSheet(
            f"background:{C.PANEL}; border-bottom:1px solid {C.BORDER};"
        )
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(18, 12, 20, 10)
        titles = QVBoxLayout()
        titles.setSpacing(1)
        title = QLabel("Utilities")
        title.setFont(font(22, 600))
        title.setStyleSheet(f"color:{C.TITLE};")
        subtitle = QLabel(
            "Daily meter readings, leak/excess alerts, bill estimates and "
            "linked utility bills."
        )
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header_layout.addLayout(titles)
        header_layout.addStretch(1)
        root.addWidget(header)

        toolbar = QWidget()
        toolbar.setFixedHeight(48)
        toolbar.setStyleSheet(
            f"background:{C.BG}; border-bottom:1px solid {C.BORDER};"
        )
        tb = QHBoxLayout(toolbar)
        tb.setContentsMargins(12, 7, 14, 7)
        tb.setSpacing(6)
        self.new_meter_button = self._button(
            "New Meter…", self._new_meter
        )
        self.edit_meter_button = self._button(
            "Edit Meter…", self._edit_meter
        )
        self.delete_meter_button = self._button(
            "Delete Meter", self._delete_meter
        )
        tb.addWidget(self.new_meter_button)
        tb.addWidget(self.edit_meter_button)
        tb.addWidget(self.delete_meter_button)
        tb.addStretch(1)
        self.refresh_button = self._button("Refresh", self.reload)
        tb.addWidget(self.refresh_button)
        root.addWidget(toolbar)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        self.meter_table = QTableWidget(0, 4)
        self.meter_table.setHorizontalHeaderLabels(
            ["Meter", "Property", "Latest", "Est. bill"]
        )
        _style_table(self.meter_table)
        self.meter_table.setMinimumWidth(310)
        self.meter_table.setMaximumWidth(420)
        mh = self.meter_table.horizontalHeader()
        mh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        mh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        mh.resizeSection(1, 80)
        mh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        mh.resizeSection(2, 72)
        mh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        mh.resizeSection(3, 88)
        self.meter_table.itemSelectionChanged.connect(self._meter_selected)
        splitter.addWidget(self.meter_table)

        detail = QWidget()
        detail.setStyleSheet(f"background:{C.BG};")
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(14, 12, 14, 12)
        detail_layout.setSpacing(10)

        self.meter_title = QLabel("No meters yet")
        self.meter_title.setFont(font(19, 600))
        self.meter_title.setStyleSheet(f"color:{C.TITLE};")
        detail_layout.addWidget(self.meter_title)

        self.meter_details = QLabel("")
        self.meter_details.setWordWrap(True)
        self.meter_details.setFont(font(11, 400))
        self.meter_details.setStyleSheet(f"color:{C.MUTED};")
        detail_layout.addWidget(self.meter_details)

        summary = QHBoxLayout()
        summary.setSpacing(8)
        latest_tile, self.latest_value = self._summary_tile("Latest reading")
        daily_tile, self.daily_value = self._summary_tile("Daily average")
        estimate_tile, self.estimate_value = self._summary_tile(
            "Estimated next bill"
        )
        alert_tile, self.alert_value = self._summary_tile("Alerts")
        for tile in (latest_tile, daily_tile, estimate_tile, alert_tile):
            summary.addWidget(tile)
        detail_layout.addLayout(summary)

        self.alerts_label = QLabel("")
        self.alerts_label.setWordWrap(True)
        self.alerts_label.setFont(font(12, 400))
        self.alerts_label.setStyleSheet(f"color:{C.ORANGE};")
        detail_layout.addWidget(self.alerts_label)

        self.tabs = QTabWidget()
        self.tabs.setFont(font(12, 400))
        self.tabs.addTab(self._build_readings_tab(), "Daily readings")
        self.tabs.addTab(self._build_bills_tab(), "Bills")
        detail_layout.addWidget(self.tabs, 1)
        splitter.addWidget(detail)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)
        self.setCentralWidget(central)

    def _button(self, text: str, slot) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("role", "action")
        button.setFont(font(12, 400))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        return button

    def _summary_tile(
        self, title: str
    ) -> tuple[QFrame, QLabel]:
        tile = QFrame()
        tile.setStyleSheet(
            f"QFrame {{ background:{C.PANEL}; border:1px solid {C.BORDER}; "
            f"border-radius:{radius(5)}; }}"
        )
        layout = QVBoxLayout(tile)
        layout.setContentsMargins(11, 8, 11, 8)
        layout.setSpacing(2)
        caption = QLabel(title)
        caption.setFont(font(10, 400))
        caption.setStyleSheet(
            f"color:{C.MUTED}; background:transparent; border:none;"
        )
        value = QLabel("—")
        value.setFont(font(14, 600))
        value.setStyleSheet(
            f"color:{C.TEXT}; background:transparent; border:none;"
        )
        value.setWordWrap(True)
        layout.addWidget(caption)
        layout.addWidget(value)
        return tile, value

    def _build_readings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)
        self.readings_table = QTableWidget(0, 5)
        self.readings_table.setHorizontalHeaderLabels(
            ["Date", "Reading", "Consumption", "Days", "Note"]
        )
        _style_table(self.readings_table)
        header = self.readings_table.horizontalHeader()
        for column, width in ((0, 96), (1, 120), (2, 130), (3, 58)):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.Fixed
            )
            header.resizeSection(column, width)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.readings_table, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self._button("Add reading…", self._add_reading))
        buttons.addWidget(self._button("Edit reading…", self._edit_reading))
        buttons.addWidget(
            self._button("Delete reading", self._delete_reading)
        )
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return page

    def _build_bills_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)
        self.bills_table = QTableWidget(0, 5)
        self.bills_table.setHorizontalHeaderLabels(
            ["Period", "Usage", "Bill", "Cost / unit", "Linked transaction"]
        )
        _style_table(self.bills_table)
        header = self.bills_table.horizontalHeader()
        for column, width in ((0, 190), (1, 105), (2, 95), (3, 95)):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.Fixed
            )
            header.resizeSection(column, width)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.bills_table, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self._button("Link bill…", self._link_bill))
        buttons.addWidget(self._button("Unlink bill", self._unlink_bill))
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return page

    # ------------------------------------------------------------------ data
    def reload(self, select_meter_id: int | None = None) -> None:
        wanted = select_meter_id or self._selected_meter_id
        self._meters = self.store.utility_meters()
        self.meter_table.blockSignals(True)
        try:
            self.meter_table.setRowCount(len(self._meters))
            selected_row = -1
            for row_index, meter in enumerate(self._meters):
                readings = self.store.utility_readings(meter.id)
                bills = self.store.utility_bills(meter.id)
                insights = utility_insights(meter, readings, bills)
                latest = (
                    f"{insights.latest_reading.reading.value:.2f}"
                    if insights.latest_reading is not None
                    else "—"
                )
                if insights.estimated_cost is not None:
                    estimate = money(insights.estimated_cost)
                elif insights.latest_reading is not None:
                    estimate = (
                        f"{insights.estimated_usage:.2f} {meter.unit}"
                    )
                else:
                    estimate = "—"
                name = meter.name
                if insights.alerts:
                    name = f"⚠ {name}"
                self.meter_table.setItem(
                    row_index, 0, _table_item(name, user_data=meter.id)
                )
                self.meter_table.setItem(
                    row_index, 1, _table_item(meter.property or "—")
                )
                self.meter_table.setItem(
                    row_index,
                    2,
                    _table_item(
                        latest,
                        align=Qt.AlignmentFlag.AlignRight
                        | Qt.AlignmentFlag.AlignVCenter,
                    ),
                )
                self.meter_table.setItem(
                    row_index,
                    3,
                    _table_item(
                        estimate,
                        align=Qt.AlignmentFlag.AlignRight
                        | Qt.AlignmentFlag.AlignVCenter,
                    ),
                )
                if meter.id == wanted:
                    selected_row = row_index
            if selected_row < 0 and self._meters:
                selected_row = 0
            if selected_row >= 0:
                self.meter_table.selectRow(selected_row)
                self._selected_meter_id = self._meters[selected_row].id
            else:
                self._selected_meter_id = None
        finally:
            self.meter_table.blockSignals(False)
        self._load_selected_meter()

    def _meter_selected(self) -> None:
        row = self.meter_table.currentRow()
        if 0 <= row < len(self._meters):
            self._selected_meter_id = self._meters[row].id
        else:
            self._selected_meter_id = None
        self._load_selected_meter()

    def _selected_meter(self) -> UtilityMeter | None:
        for meter in self._meters:
            if meter.id == self._selected_meter_id:
                return meter
        return None

    @staticmethod
    def _selected_id(table: QTableWidget) -> int | None:
        row = table.currentRow()
        if row < 0:
            return None
        item = table.item(row, 0)
        if item is None:
            return None
        raw = item.data(Qt.ItemDataRole.UserRole)
        return int(raw) if raw is not None else None

    def _load_selected_meter(self) -> None:
        meter = self._selected_meter()
        has_meter = meter is not None
        for button in (
            self.edit_meter_button,
            self.delete_meter_button,
        ):
            button.setEnabled(has_meter)
        if meter is None:
            self._readings = []
            self._bills = []
            self._insights = None
            self.meter_title.setText("No meters yet")
            self.meter_details.setText(
                "Use New Meter… to add an electricity or water meter."
            )
            for label in (
                self.latest_value,
                self.daily_value,
                self.estimate_value,
                self.alert_value,
            ):
                label.setText("—")
            self.alerts_label.setText("")
            self.readings_table.setRowCount(0)
            self.bills_table.setRowCount(0)
            return

        self._readings = self.store.utility_readings(meter.id)
        self._bills = self.store.utility_bills(meter.id)
        self._insights = utility_insights(
            meter, self._readings, self._bills
        )
        insights = self._insights
        self.meter_title.setText(meter.name)
        detail_parts = [
            meter.kind,
            f"unit {meter.unit}",
            f"{meter.cycle_days}-day cycle",
        ]
        if meter.property:
            detail_parts.insert(1, meter.property)
        if meter.meter_number:
            detail_parts.append(f"meter {meter.meter_number}")
        if meter.account_name:
            detail_parts.append(f"account {meter.account_name}")
        if meter.category_name:
            detail_parts.append(f"category {meter.category_name}")
        else:
            detail_parts.append("no bill category configured")
        if meter.multiplier != 1:
            detail_parts.append(f"multiplier ×{meter.multiplier:g}")
        self.meter_details.setText(" · ".join(detail_parts))

        if insights.latest_reading is not None:
            reading = insights.latest_reading.reading
            self.latest_value.setText(
                f"{reading.value:.3f} {meter.unit}"
            )
            self.latest_value.setToolTip(format_date(reading.taken_on))
        else:
            self.latest_value.setText("—")
            self.latest_value.setToolTip("")
        if insights.average_daily > 0:
            self.daily_value.setText(
                f"{insights.average_daily:.3f} {meter.unit}/day"
            )
        else:
            self.daily_value.setText("—")
        if insights.latest_reading is not None:
            estimate_text = (
                f"{insights.estimated_usage:.2f} {meter.unit}"
            )
            if insights.estimated_cost is not None:
                estimate_text = (
                    f"{money(insights.estimated_cost)} · "
                    f"{estimate_text}"
                )
            self.estimate_value.setText(estimate_text)
            if insights.estimated_end is not None:
                self.estimate_value.setToolTip(
                    f"Cycle estimate through "
                    f"{insights.estimated_end.isoformat()}"
                    + (
                        f" · rate from {insights.rate_source}"
                        if insights.rate_source
                        else ""
                    )
                )
        else:
            self.estimate_value.setText("—")
            self.estimate_value.setToolTip("")
        self.alert_value.setText(str(len(insights.alerts)))
        self.alert_value.setStyleSheet(
            f"color:{C.ORANGE if insights.alerts else C.GREEN}; "
            "background:transparent; border:none;"
        )
        if insights.alerts:
            self.alerts_label.setText(" ".join(insights.alerts))
            self.alerts_label.setStyleSheet(f"color:{C.ORANGE};")
        else:
            self.alerts_label.setText("No alerts — readings look normal.")
            self.alerts_label.setStyleSheet(f"color:{C.GREEN};")

        self._fill_readings(meter, insights)
        self._fill_bills(meter)

    def _fill_readings(
        self, meter: UtilityMeter, insights: UtilityInsights
    ) -> None:
        uses = list(reversed(insights.uses))
        self.readings_table.setRowCount(len(uses))
        for row, use in enumerate(uses):
            reading = use.reading
            consumption = "—"
            if use.consumption is not None:
                consumption = (
                    f"{use.consumption:.3f} {meter.unit}"
                )
            days = str(use.days) if use.days else "—"
            values = (
                (0, format_date(reading.taken_on), reading.id),
                (
                    1,
                    f"{reading.value:.3f} {meter.unit}",
                    None,
                ),
                (2, consumption, None),
                (3, days, None),
                (4, reading.note, None),
            )
            for column, text, data in values:
                align = None
                if column in (1, 2):
                    align = (
                        Qt.AlignmentFlag.AlignRight
                        | Qt.AlignmentFlag.AlignVCenter
                    )
                elif column == 3:
                    align = Qt.AlignmentFlag.AlignCenter
                self.readings_table.setItem(
                    row,
                    column,
                    _table_item(text, align=align, user_data=data),
                )

    def _fill_bills(self, meter: UtilityMeter) -> None:
        self.bills_table.setRowCount(len(self._bills))
        for row, bill in enumerate(self._bills):
            period = (
                f"{format_date(bill.period_start)} → "
                f"{format_date(bill.period_end)}"
                if bill.period_start and bill.period_end
                else "—"
            )
            cost_per_unit = (
                money(bill.bill_amount / bill.usage)
                if bill.usage > 0
                else "—"
            )
            transaction_text = "—"
            if bill.transaction_id is not None:
                transaction_text = (
                    f"{format_date(bill.transaction_date)} · "
                    f"{bill.transaction_payee or '(no payee)'}"
                )
                if bill.transaction_memo:
                    transaction_text += f" · {bill.transaction_memo}"
            values = (
                (0, period, bill.id),
                (1, f"{bill.usage:.3f} {meter.unit}", None),
                (2, money(bill.bill_amount), None),
                (3, cost_per_unit, None),
                (4, transaction_text, None),
            )
            for column, text, data in values:
                align = None
                if column in (1, 2, 3):
                    align = (
                        Qt.AlignmentFlag.AlignRight
                        | Qt.AlignmentFlag.AlignVCenter
                    )
                self.bills_table.setItem(
                    row,
                    column,
                    _table_item(text, align=align, user_data=data),
                )

    # ---------------------------------------------------------------- actions
    def _new_meter(self) -> None:
        dialog = UtilityMeterDialog(self.store, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            meter_id = self.store.add_utility_meter(**dialog.values())
        except ValueError as exc:
            QMessageBox.warning(self, "Could not add meter", str(exc))
            return
        self.reload(select_meter_id=meter_id)
        self.changed.emit()

    def _edit_meter(self) -> None:
        meter = self._selected_meter()
        if meter is None:
            return
        dialog = UtilityMeterDialog(self.store, meter, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.store.update_utility_meter(
                meter.id, **dialog.values()
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Could not save meter", str(exc))
            return
        self.reload(select_meter_id=meter.id)
        self.changed.emit()

    def _delete_meter(self) -> None:
        meter = self._selected_meter()
        if meter is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete meter",
            f"Delete “{meter.name}” and all its readings and linked bills? "
            "Transactions are not deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.delete_utility_meter(meter.id)
        self._selected_meter_id = None
        self.reload()
        self.changed.emit()

    def _add_reading(self) -> None:
        meter = self._selected_meter()
        if meter is None:
            return
        readings = self.store.utility_readings(meter.id)
        suggested = readings[-1].value if readings else None
        dialog = UtilityReadingDialog(
            meter, suggested_value=suggested, parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        taken_on, value, note = dialog.values()
        try:
            self.store.add_utility_reading(
                meter.id, taken_on, value, note
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Could not save reading", str(exc))
            return
        self.reload(select_meter_id=meter.id)
        self.changed.emit()

    def _edit_reading(self) -> None:
        meter = self._selected_meter()
        reading_id = self._selected_id(self.readings_table)
        if meter is None or reading_id is None:
            return
        reading = next(
            (
                item
                for item in self.store.utility_readings(meter.id)
                if item.id == reading_id
            ),
            None,
        )
        if reading is None:
            return
        dialog = UtilityReadingDialog(meter, reading, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        taken_on, value, note = dialog.values()
        try:
            self.store.update_utility_reading(
                reading_id, taken_on, value, note
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Could not save reading", str(exc))
            return
        self.reload(select_meter_id=meter.id)
        self.changed.emit()

    def _delete_reading(self) -> None:
        meter = self._selected_meter()
        reading_id = self._selected_id(self.readings_table)
        if meter is None or reading_id is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete reading",
            "Delete the selected reading?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.delete_utility_reading(reading_id)
        self.reload(select_meter_id=meter.id)
        self.changed.emit()

    def _link_bill(self) -> None:
        meter = self._selected_meter()
        if meter is None:
            return
        if meter.category_id is None:
            QMessageBox.information(
                self,
                "No utility category",
                "Edit the meter and choose a bill category first. "
                "Transactions categorized that way can then be linked.",
            )
            return
        linked_ids = {
            bill.transaction_id
            for bill in self.store.utility_bills(meter.id)
            if bill.transaction_id is not None
        }
        transactions = [
            transaction
            for transaction in self.store.utility_category_transactions(
                meter.id
            )
            if transaction.id not in linked_ids
        ]
        if not transactions:
            QMessageBox.information(
                self,
                "No unlinked transactions",
                f"No unlinked transactions were found in "
                f"“{meter.category_name}”"
                + (
                    f" for account {meter.account_name}."
                    if meter.account_name
                    else "."
                ),
            )
            return
        readings = self.store.utility_readings(meter.id)
        dialog = UtilityBillLinkDialog(
            meter, readings, transactions, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        transaction_id, start, end, usage = dialog.values()
        try:
            self.store.link_utility_bill(
                meter.id,
                transaction_id,
                start,
                end,
                usage,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Could not link bill", str(exc))
            return
        self.reload(select_meter_id=meter.id)
        self.changed.emit()

    def _unlink_bill(self) -> None:
        meter = self._selected_meter()
        bill_id = self._selected_id(self.bills_table)
        if meter is None or bill_id is None:
            return
        answer = QMessageBox.question(
            self,
            "Unlink bill",
            "Unlink this bill? The transaction itself is not changed.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.unlink_utility_bill(bill_id)
        self.reload(select_meter_id=meter.id)
        self.changed.emit()
