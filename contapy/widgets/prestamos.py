"""Personal loan screens."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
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
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..config import (
    loan_alert_days,
    loan_overdue_alerts,
    remember_loan_alert_days,
    remember_loan_overdue_alerts,
)
from ..dates import format_date
from ..db import DataStore
from ..loan_contract import LoanContract, read_contract_pdf
from ..models import Loan, LoanInstallment, LoanPayment
from ..money import money
from ..portal import choose_file
from ..prestamos import (
    add_months,
    build_schedule,
    estimated_cost,
    late_fee,
    monthly_payment,
    opening_commission,
)
from ..theme import C, font

DISCLAIMER = "Estimated calculation; the contract prevails."
OFFICIAL_DISCLAIMER = "Official contract table; the contract prevails."


def _qdate(value: str | date) -> QDate:
    if isinstance(value, date):
        return QDate(value.year, value.month, value.day)
    parsed = QDate.fromString(value, Qt.DateFormat.ISODate)
    return parsed if parsed.isValid() else QDate.currentDate()


def _iso(edit: QDateEdit) -> str:
    return edit.date().toString(Qt.DateFormat.ISODate)


def _money_spin(value: float = 0.0) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setPrefix("$ ")
    spin.setRange(0.0, 999_999_999.0)
    spin.setDecimals(2)
    spin.setGroupSeparatorShown(True)
    spin.setValue(value)
    return spin


def _percent_spin(value: float = 0.0, maximum: float = 100.0) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(0.0, maximum)
    spin.setDecimals(2)
    spin.setSuffix(" %")
    spin.setValue(value)
    return spin


def _money_item(value: float) -> QTableWidgetItem:
    item = QTableWidgetItem(money(value))
    item.setTextAlignment(
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    )
    return item


def _section(label: str) -> QLabel:
    widget = QLabel(label)
    widget.setFont(font(13, 600))
    widget.setStyleSheet(f"color:{C.TITLE};")
    return widget


class LoanContractDialog(QDialog):
    """Create and edit a loan contract."""

    def __init__(
        self,
        store: DataStore,
        account_id: int | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.account_id = account_id
        self.account = store.account(account_id) if account_id is not None else None
        self.loan = store.loan(account_id) if account_id is not None else None
        self.changed = False
        self.saved_account_id: int | None = None
        if self.loan is not None:
            title = "Edit loan"
        elif self.account is not None:
            title = "Set up loan"
        else:
            title = "New loan"
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumSize(680, 760)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(10)

        heading = QLabel(title)
        heading.setFont(font(18, 600))
        root.addWidget(heading)

        subtitle = QLabel(
            "Enter the contract details. The app estimates the schedule; you can "
            "correct each payment and interest when recording it. " + DISCLAIMER
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        form = QFormLayout(body)
        form.setContentsMargins(0, 4, 8, 4)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(14)

        form.addRow(_section("Identification"))
        self.institution_edit = QLineEdit()
        self.institution_edit.setPlaceholderText("Bank or institution")
        form.addRow("Institution", self.institution_edit)

        self.first_payment = QDateEdit()
        self.first_payment.setCalendarPopup(True)
        self.first_payment.setDisplayFormat("yyyy-MM-dd")
        self.first_payment.setDate(_qdate(add_months(date.today(), 1)))
        form.addRow("First payment", self.first_payment)

        form.addRow(_section("Amounts and term"))
        self.principal_spin = _money_spin()
        form.addRow("Loan amount", self.principal_spin)
        self.total_spin = _money_spin()
        form.addRow("Total to pay", self.total_spin)
        self.term_spin = QSpinBox()
        self.term_spin.setRange(1, 600)
        self.term_spin.setSuffix(" payments")
        form.addRow("Term", self.term_spin)

        payment_row = QWidget()
        payment_layout = QHBoxLayout(payment_row)
        payment_layout.setContentsMargins(0, 0, 0, 0)
        payment_layout.setSpacing(8)
        self.payment_spin = _money_spin()
        payment_layout.addWidget(self.payment_spin, 1)
        self.suggest_button = QPushButton("Total ÷ term")
        self.suggest_button.setAutoDefault(False)
        self.suggest_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.suggest_button.clicked.connect(self._suggest_payment)
        payment_layout.addWidget(self.suggest_button)
        form.addRow("Monthly payment", payment_row)

        form.addRow(_section("Rates"))
        self.rate_spin = _percent_spin(0.0, 500.0)
        form.addRow("Annual rate", self.rate_spin)
        self.rate_type_combo = QComboBox()
        self.rate_type_combo.addItem("Fixed", "fixed")
        self.rate_type_combo.addItem("Variable", "variable")
        form.addRow("Rate type", self.rate_type_combo)
        self.rate_vat_check = QCheckBox("Rate includes VAT")
        form.addRow("", self.rate_vat_check)
        self.cat_edit = QLineEdit()
        self.cat_edit.setPlaceholderText("Optional, e.g. 25.59")
        form.addRow("CAT (%)", self.cat_edit)
        self.late_rate_spin = _percent_spin(0.0, 500.0)
        form.addRow("Late annual rate", self.late_rate_spin)
        self.grace_spin = QSpinBox()
        self.grace_spin.setRange(0, 365)
        self.grace_spin.setSuffix(" days")
        form.addRow("Grace days", self.grace_spin)
        self.vat_spin = _percent_spin(16.0, 100.0)
        form.addRow("VAT", self.vat_spin)

        form.addRow(_section("Opening commission"))
        self.commission_spin = _percent_spin(0.0, 100.0)
        form.addRow("Opening commission", self.commission_spin)
        self.commission_base_combo = QComboBox()
        self.commission_base_combo.addItem("Loan amount", "principal")
        self.commission_base_combo.addItem("Total to pay", "total")
        form.addRow("Commission base", self.commission_base_combo)
        self.commission_vat_check = QCheckBox("Commission includes VAT")
        self.commission_vat_check.setChecked(True)
        form.addRow("", self.commission_vat_check)
        self.commission_timing_combo = QComboBox()
        self.commission_timing_combo.addItem("Deducted from amount", "deducted")
        self.commission_timing_combo.addItem("Paid separately", "separate")
        self.commission_timing_combo.addItem("Financed", "financed")
        form.addRow("Commission timing", self.commission_timing_combo)

        form.addRow(_section("Early payment"))
        self.prepay_partial_spin = _percent_spin(0.0, 100.0)
        form.addRow("Partial-payment commission", self.prepay_partial_spin)
        self.prepay_total_spin = _percent_spin(0.0, 100.0)
        form.addRow("Full-payment commission", self.prepay_total_spin)

        form.addRow(_section("Payment"))
        self.account_combo = QComboBox()
        for account in store.accounts():
            if account.kind == "Loan":
                continue
            if self.account_id is not None and account.id == self.account_id:
                continue
            self.account_combo.addItem(account.name, account.id)
        form.addRow("Payment account", self.account_combo)
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("Contract notes")
        form.addRow("Notes", self.notes_edit)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setFont(font(12, 500))
        root.addWidget(self.summary)

        self.buttons = QDialogButtonBox()
        cancel = self.buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        save = self.buttons.addButton(
            "Save loan", QDialogButtonBox.ButtonRole.AcceptRole
        )
        save.setProperty("role", "primary")
        save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_button = save
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self.accept)
        root.addWidget(self.buttons)

        for widget in (
            self.principal_spin,
            self.total_spin,
            self.payment_spin,
            self.rate_spin,
            self.late_rate_spin,
            self.vat_spin,
            self.commission_spin,
            self.prepay_partial_spin,
            self.prepay_total_spin,
        ):
            widget.valueChanged.connect(self._update_summary)
        self.term_spin.valueChanged.connect(self._update_summary)
        self.rate_vat_check.toggled.connect(self._update_summary)
        self.commission_base_combo.currentIndexChanged.connect(self._update_summary)
        self.commission_vat_check.toggled.connect(self._update_summary)

        if self.loan is not None:
            self._load(self.loan)
        elif self.account is not None:
            self.institution_edit.setText(self.account.name)
            balance = self.store.balances().get(self.account.id)
            owed = max(0.0, -balance.today) if balance is not None else 0.0
            self.principal_spin.setValue(owed)
            self.total_spin.setValue(owed)
            self.term_spin.setValue(1)
            self.payment_spin.setValue(owed)
        else:
            self.term_spin.setValue(6)
            self._suggest_payment()
        self._update_summary()

    def _load(self, loan: Loan) -> None:
        self.institution_edit.setText(loan.institution)
        self.first_payment.setDate(_qdate(loan.first_payment_date))
        self.principal_spin.setValue(loan.principal)
        self.total_spin.setValue(loan.total_to_pay)
        self.term_spin.setValue(loan.term_months)
        self.payment_spin.setValue(loan.payment)
        self.rate_spin.setValue(loan.annual_rate)
        index = self.rate_type_combo.findData(loan.rate_type)
        if index >= 0:
            self.rate_type_combo.setCurrentIndex(index)
        self.rate_vat_check.setChecked(loan.rate_includes_vat)
        self.cat_edit.setText(
            "" if loan.cat is None else f"{loan.cat:.2f}"
        )
        self.late_rate_spin.setValue(loan.late_rate)
        self.grace_spin.setValue(loan.grace_days)
        self.vat_spin.setValue(loan.vat_rate * 100.0)
        self.commission_spin.setValue(loan.opening_commission_pct)
        index = self.commission_base_combo.findData(loan.commission_base)
        if index >= 0:
            self.commission_base_combo.setCurrentIndex(index)
        self.commission_vat_check.setChecked(loan.commission_includes_vat)
        index = self.commission_timing_combo.findData(loan.commission_timing)
        if index >= 0:
            self.commission_timing_combo.setCurrentIndex(index)
        self.prepay_partial_spin.setValue(loan.prepay_partial_pct)
        self.prepay_total_spin.setValue(loan.prepay_total_pct)
        index = self.account_combo.findData(loan.payment_account_id)
        if index >= 0:
            self.account_combo.setCurrentIndex(index)
        self.notes_edit.setText(loan.notes)
        if loan.paid_count:
            self.principal_spin.setEnabled(False)
            self.principal_spin.setToolTip(
                "The original principal cannot be changed after payments are recorded."
            )
            self.term_spin.setEnabled(False)
            self.term_spin.setToolTip(
                "The term cannot be changed after payments are recorded."
            )
            self.first_payment.setEnabled(False)
            self.first_payment.setToolTip(
                "The first payment is already part of the history."
            )

    def _suggest_payment(self) -> None:
        self.payment_spin.setValue(
            monthly_payment(self.total_spin.value(), self.term_spin.value())
        )

    def _cat_value(self) -> float | None:
        text = self.cat_edit.text().strip().replace(",", ".")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None

    def _values(self) -> dict:
        return {
            "institution": self.institution_edit.text().strip(),
            "principal": self.principal_spin.value(),
            "total_to_pay": self.total_spin.value(),
            "term_months": self.term_spin.value(),
            "first_payment_date": _iso(self.first_payment),
            "payment_account_id": self.account_combo.currentData(),
            "annual_rate": self.rate_spin.value(),
            "rate_type": self.rate_type_combo.currentData(),
            "rate_includes_vat": self.rate_vat_check.isChecked(),
            "cat": self._cat_value(),
            "late_rate": self.late_rate_spin.value(),
            "grace_days": self.grace_spin.value(),
            "opening_commission_pct": self.commission_spin.value(),
            "commission_base": self.commission_base_combo.currentData(),
            "commission_includes_vat": self.commission_vat_check.isChecked(),
            "commission_timing": self.commission_timing_combo.currentData(),
            "prepay_partial_pct": self.prepay_partial_spin.value(),
            "prepay_total_pct": self.prepay_total_spin.value(),
            "vat_rate": self.vat_spin.value() / 100.0,
            "payment": self.payment_spin.value(),
            "notes": self.notes_edit.text().strip(),
        }

    def _update_summary(self, *_args) -> None:
        values = self._values()
        principal = values["principal"]
        total = values["total_to_pay"]
        if principal <= 0 or total <= 0:
            self.summary.setText(
                "Enter the loan amount and total to pay. " + DISCLAIMER
            )
            self.summary.setStyleSheet(f"color:{C.ORANGE};")
            self.save_button.setEnabled(False)
            return
        payment = values["payment"] or monthly_payment(
            total, values["term_months"]
        )
        commission = opening_commission(
            principal,
            total,
            values["opening_commission_pct"],
            values["commission_includes_vat"],
            values["vat_rate"],
            values["commission_base"],
        )
        try:
            rows = build_schedule(
                principal,
                values["annual_rate"],
                values["rate_includes_vat"],
                values["vat_rate"],
                total,
                values["term_months"],
                payment,
                date.fromisoformat(values["first_payment_date"]),
            )
        except ValueError as exc:
            self.summary.setText(str(exc))
            self.summary.setStyleSheet(f"color:{C.ORANGE};")
            self.save_button.setEnabled(False)
            return
        estimate = estimated_cost(rows, commission.total)
        contract_cost = round(total - principal, 2)
        difference = round(estimate - contract_cost, 2)
        noun = "payment" if len(rows) == 1 else "payments"
        self.summary.setText(
            f"Payment {money(payment)} · {len(rows)} {noun} · "
            f"commission {money(commission.total)} · "
            f"contract cost {money(contract_cost)} · "
            f"estimated cost {money(estimate)} "
            f"(difference {money(difference)}).\n{DISCLAIMER}"
        )
        self.summary.setStyleSheet(f"color:{C.MUTED};")
        self.save_button.setEnabled(
            bool(values["institution"]) and values["payment_account_id"] is not None
        )

    def accept(self) -> None:
        values = self._values()
        if not values["institution"]:
            QMessageBox.warning(
                self, "Loan", "Enter the bank or institution name."
            )
            return
        if values["principal"] <= 0 or values["total_to_pay"] <= 0:
            QMessageBox.warning(
                self, "Loan", "Enter the loan amount and total to pay."
            )
            return
        if values["payment_account_id"] is None:
            QMessageBox.warning(
                self, "Loan", "Choose the account that will pay."
            )
            return
        if values["payment"] <= 0:
            values["payment"] = monthly_payment(
                values["total_to_pay"], values["term_months"]
            )
        try:
            if self.loan is None:
                account_id = self.store.add_loan(
                    **values, account_id=self.account_id
                )
            else:
                account_id = self.loan.account_id
                self.store.update_loan(account_id, **values)
        except Exception as exc:
            QMessageBox.warning(self, "Loan", str(exc))
            return
        self.saved_account_id = account_id
        self.changed = True
        super().accept()


class LoanPaymentDialog(QDialog):
    """Record one installment with actual amounts and editable late fee."""

    def __init__(
        self,
        store: DataStore,
        account_id: int,
        installment_id: int,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.account_id = account_id
        self.installment_id = installment_id
        self.loan = store.loan(account_id)
        self.installment = store.loan_installment(account_id, installment_id)
        if self.loan is None or self.installment is None:
            raise ValueError("The installment does not exist.")
        self.payment: LoanPayment | None = None
        self.setWindowTitle("Register payment")
        self.setModal(True)
        self.setMinimumWidth(520)

        due = date.fromisoformat(self.installment.due_date)
        days_late = max(0, (date.today() - due).days)
        _li, _lv, estimated_late = late_fee(
            self.installment.payment,
            self.loan.late_rate,
            days_late,
            self.loan.grace_days,
            self.loan.vat_rate,
            self.loan.rate_includes_vat,
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(10)
        heading = QLabel(f"Installment {self.installment.number}")
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        subtitle = QLabel(
            f"Due {format_date(self.installment.due_date)} · "
            f"scheduled {money(self.installment.payment)}. "
            "You can correct the actual payment, interest and VAT. "
            + DISCLAIMER
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        form = QFormLayout()
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(14)
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setDate(QDate.currentDate())
        form.addRow("Actual date", self.date_edit)
        self.account_combo = QComboBox()
        for account in store.accounts():
            if account.kind == "Loan":
                continue
            if account.id == account_id:
                continue
            self.account_combo.addItem(account.name, account.id)
        index = self.account_combo.findData(self.loan.payment_account_id)
        if index >= 0:
            self.account_combo.setCurrentIndex(index)
        form.addRow("Payment account", self.account_combo)
        self.amount_spin = _money_spin(
            round(self.installment.payment + estimated_late, 2)
        )
        form.addRow("Amount paid", self.amount_spin)
        self.interest_spin = _money_spin(self.installment.interest)
        form.addRow("Actual interest", self.interest_spin)
        self.vat_spin = _money_spin(self.installment.vat)
        form.addRow("Actual VAT", self.vat_spin)
        self.late_spin = _money_spin(estimated_late)
        form.addRow("Late fee", self.late_spin)
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("Payment notes")
        form.addRow("Notes", self.notes_edit)
        root.addLayout(form)

        self.calculation = QLabel()
        self.calculation.setWordWrap(True)
        self.calculation.setFont(font(12, 500))
        root.addWidget(self.calculation)

        self.buttons = QDialogButtonBox()
        cancel = self.buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        save = self.buttons.addButton(
            "Register payment", QDialogButtonBox.ButtonRole.AcceptRole
        )
        save.setProperty("role", "primary")
        save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self.accept)
        root.addWidget(self.buttons)

        for widget in (
            self.amount_spin,
            self.interest_spin,
            self.vat_spin,
            self.late_spin,
        ):
            widget.valueChanged.connect(self._update_calculation)
        self._update_calculation()

    def _update_calculation(self, *_args) -> None:
        principal = round(
            self.amount_spin.value()
            - self.interest_spin.value()
            - self.vat_spin.value()
            - self.late_spin.value(),
            2,
        )
        balance = round(self.loan.balance - principal, 2)
        self.calculation.setText(
            f"Principal applied {money(principal)} · "
            f"balance after payment {money(max(0.0, balance))}"
            + (
                "\nThe payment does not cover interest, VAT and late fee; "
                "principal will increase."
                if principal < 0
                else ""
            )
        )
        self.calculation.setStyleSheet(
            f"color:{C.ORANGE if principal < 0 else C.MUTED};"
        )

    def accept(self) -> None:
        if self.account_combo.currentData() is None:
            QMessageBox.warning(
                self, "Payment", "Choose the account that pays."
            )
            return
        try:
            self.payment = self.store.post_loan_payment(
                self.account_id,
                self.installment_id,
                self.amount_spin.value(),
                self.interest_spin.value(),
                self.vat_spin.value(),
                self.late_spin.value(),
                payment_date=self.date_edit.date().toPython(),
                payment_account_id=int(self.account_combo.currentData()),
                notes=self.notes_edit.text().strip(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Payment", str(exc))
            return
        super().accept()


class LoanEarlyPaymentDialog(QDialog):
    """Principal payment with a prepayment commission."""

    def __init__(
        self,
        store: DataStore,
        account_id: int,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.account_id = account_id
        self.loan = store.loan(account_id)
        if self.loan is None:
            raise ValueError("The loan does not exist.")
        self.payment: LoanPayment | None = None
        self.setWindowTitle("Early payment")
        self.setModal(True)
        self.setMinimumWidth(480)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(10)
        heading = QLabel("Early principal payment")
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        subtitle = QLabel(
            f"Outstanding balance {money(self.loan.balance)}. The payment recalculates "
            "the remaining installments; the commission depends on whether it "
            "pays off the loan. " + DISCLAIMER
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        form = QFormLayout()
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(14)
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setDate(QDate.currentDate())
        form.addRow("Actual date", self.date_edit)
        self.account_combo = QComboBox()
        for account in store.accounts():
            if account.kind == "Loan" or account.id == account_id:
                continue
            self.account_combo.addItem(account.name, account.id)
        index = self.account_combo.findData(self.loan.payment_account_id)
        if index >= 0:
            self.account_combo.setCurrentIndex(index)
        form.addRow("Payment account", self.account_combo)
        self.amount_spin = _money_spin()
        self.amount_spin.setMaximum(self.loan.balance)
        form.addRow("Principal payment", self.amount_spin)
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("Payment notes")
        form.addRow("Notes", self.notes_edit)
        root.addLayout(form)

        self.calculation = QLabel()
        self.calculation.setWordWrap(True)
        self.calculation.setFont(font(12, 500))
        root.addWidget(self.calculation)

        self.buttons = QDialogButtonBox()
        cancel = self.buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        save = self.buttons.addButton(
            "Register payment", QDialogButtonBox.ButtonRole.AcceptRole
        )
        save.setProperty("role", "primary")
        save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self.accept)
        root.addWidget(self.buttons)
        self.amount_spin.valueChanged.connect(self._update_calculation)
        self._update_calculation()

    def _update_calculation(self, *_args) -> None:
        amount = self.amount_spin.value()
        total = amount >= self.loan.balance - 0.01
        pct = (
            self.loan.prepay_total_pct
            if total
            else self.loan.prepay_partial_pct
        )
        commission = round(amount * pct / 100.0, 2)
        vat = round(commission * self.loan.vat_rate, 2)
        cash = round(amount + commission + vat, 2)
        self.calculation.setText(
            f"Commission {money(commission)} + VAT {money(vat)} · "
            f"cash to pay {money(cash)} · "
            f"balance after {money(max(0.0, self.loan.balance - amount))}"
            + ("\nThis payment pays off the loan." if total else "")
        )
        self.calculation.setStyleSheet(f"color:{C.MUTED};")

    def accept(self) -> None:
        if self.account_combo.currentData() is None:
            QMessageBox.warning(
                self, "Early payment", "Choose the payment account."
            )
            return
        try:
            self.payment = self.store.post_loan_early_payment(
                self.account_id,
                self.amount_spin.value(),
                payment_date=self.date_edit.date().toPython(),
                payment_account_id=int(self.account_combo.currentData()),
                notes=self.notes_edit.text().strip(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Early payment", str(exc))
            return
        super().accept()


class LoanDetailDialog(QDialog):
    """Contract detail, amortization schedule and payment history."""

    def __init__(
        self,
        store: DataStore,
        account_id: int,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.account_id = account_id
        self.loan = store.loan(account_id)
        if self.loan is None:
            raise ValueError("The loan does not exist.")
        self.changed = False
        self.posted = False
        self.setWindowTitle(f"Loan — {self.loan.institution}")
        self.setModal(True)
        self.setMinimumSize(900, 650)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(9)
        heading = QLabel(self.loan.institution)
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        self.subtitle = QLabel()
        self.subtitle.setWordWrap(True)
        self.subtitle.setFont(font(12, 400))
        self.subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(self.subtitle)

        self.tabs = QTabWidget()
        self.schedule = QTableWidget(0, 8)
        self.schedule.setHorizontalHeaderLabels(
            [
                "#",
                "Due",
                "Payment",
                "Interest",
                "VAT",
                "Principal",
                "Balance",
                "Status",
            ]
        )
        self.schedule.verticalHeader().setVisible(False)
        self.schedule.setShowGrid(False)
        self.schedule.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.schedule.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.schedule.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.schedule.setAlternatingRowColors(True)
        self.schedule.verticalHeader().setDefaultSectionSize(27)
        header = self.schedule.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(0, 44)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 105)
        for column in (2, 3, 4, 5, 6):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(7, 160)
        self.tabs.addTab(self.schedule, "Amortization")

        self.payments_table = QTableWidget(0, 8)
        self.payments_table.setHorizontalHeaderLabels(
            [
                "Date",
                "Amount",
                "Principal",
                "Interest",
                "VAT",
                "Late fee",
                "Commission",
                "Notes",
            ]
        )
        self.payments_table.verticalHeader().setVisible(False)
        self.payments_table.setShowGrid(False)
        self.payments_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.payments_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.payments_table.setAlternatingRowColors(True)
        self.payments_table.verticalHeader().setDefaultSectionSize(27)
        pheader = self.payments_table.horizontalHeader()
        pheader.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        pheader.resizeSection(0, 105)
        for column in (1, 2, 3, 4, 5, 6):
            pheader.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        pheader.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.tabs.addTab(self.payments_table, "Payments")
        root.addWidget(self.tabs, 1)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setFont(font(12, 500))
        root.addWidget(self.summary)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.pay_button = QPushButton("Register payment")
        self.pay_button.setAutoDefault(False)
        self.pay_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pay_button.clicked.connect(self._pay)
        buttons.addWidget(self.pay_button)
        self.early_button = QPushButton("Early payment…")
        self.early_button.setAutoDefault(False)
        self.early_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.early_button.clicked.connect(self._early)
        buttons.addWidget(self.early_button)
        self.commission_button = QPushButton("Post opening commission")
        self.commission_button.setAutoDefault(False)
        self.commission_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.commission_button.clicked.connect(self._post_commission)
        buttons.addWidget(self.commission_button)
        self.edit_button = QPushButton("Edit contract…")
        self.edit_button.setAutoDefault(False)
        self.edit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_button.clicked.connect(self._edit)
        buttons.addWidget(self.edit_button)
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)

        self._reload()

    def _reload(self) -> None:
        self.loan = self.store.loan(self.account_id)
        if self.loan is None:
            self.reject()
            return
        commission = opening_commission(
            self.loan.principal,
            self.loan.total_to_pay,
            self.loan.opening_commission_pct,
            self.loan.commission_includes_vat,
            self.loan.vat_rate,
            self.loan.commission_base,
        )
        contract_cost = round(self.loan.total_to_pay - self.loan.principal, 2)
        installments = self.store.loan_installments(self.account_id)
        estimate = round(
            sum(item.interest + item.vat for item in installments)
            + commission.total,
            2,
        )
        self.subtitle.setText(
            f"Principal {money(self.loan.principal)} · contract total "
            f"{money(self.loan.total_to_pay)} · payment {money(self.loan.payment)} · "
            f"rate {self.loan.annual_rate:.2f}% · CAT "
            f"{'—' if self.loan.cat is None else f'{self.loan.cat:.2f}%'} · "
            f"balance {money(self.loan.balance)}"
        )
        mode = (
            "Official contract table"
            if self.loan.contract_mode == "official"
            else "Estimated schedule"
        )
        disclaimer = (
            OFFICIAL_DISCLAIMER
            if self.loan.contract_mode == "official"
            else DISCLAIMER
        )
        cost_label = (
            "cost"
            if self.loan.contract_mode == "official"
            else "estimated cost"
        )
        self.summary.setText(
            f"{mode} · opening commission {money(commission.total)} "
            f"({self._commission_state()}) · contract cost "
            f"{money(contract_cost)} · {cost_label} {money(estimate)} · "
            f"{self.loan.remaining_count} installment(s) remaining. "
            + disclaimer
        )
        self.summary.setStyleSheet(f"color:{C.MUTED};")

        today = date.today()
        self.schedule.setRowCount(0)
        for item in installments:
            row = self.schedule.rowCount()
            self.schedule.insertRow(row)
            number = QTableWidgetItem(str(item.number))
            number.setData(Qt.ItemDataRole.UserRole, item.id)
            self.schedule.setItem(row, 0, number)
            self.schedule.setItem(
                row, 1, QTableWidgetItem(format_date(item.due_date))
            )
            self.schedule.setItem(row, 2, _money_item(item.payment))
            self.schedule.setItem(row, 3, _money_item(item.interest))
            self.schedule.setItem(row, 4, _money_item(item.vat))
            self.schedule.setItem(row, 5, _money_item(item.principal))
            self.schedule.setItem(row, 6, _money_item(item.balance))
            if item.paid:
                status = f"Paid {format_date(item.paid_date)}"
            else:
                due = date.fromisoformat(item.due_date)
                if due < today:
                    status = "Overdue"
                elif due == today:
                    status = "Due today"
                else:
                    status = "Pending"
            status_item = QTableWidgetItem(status)
            if status == "Overdue":
                status_item.setForeground(QColor(C.ORANGE))
            elif item.paid:
                status_item.setForeground(QColor(C.GREEN))
            self.schedule.setItem(row, 7, status_item)

        self.payments_table.setRowCount(0)
        for item in self.store.loan_payments(self.account_id):
            row = self.payments_table.rowCount()
            self.payments_table.insertRow(row)
            self.payments_table.setItem(
                row, 0, QTableWidgetItem(format_date(item.date))
            )
            self.payments_table.setItem(row, 1, _money_item(item.amount))
            self.payments_table.setItem(row, 2, _money_item(item.principal))
            self.payments_table.setItem(row, 3, _money_item(item.interest))
            self.payments_table.setItem(row, 4, _money_item(item.vat))
            self.payments_table.setItem(row, 5, _money_item(item.late_fee))
            self.payments_table.setItem(row, 6, _money_item(item.commission))
            self.payments_table.setItem(row, 7, QTableWidgetItem(item.notes))

        official = self.loan.contract_mode == "official"
        self.pay_button.setEnabled(
            self.loan.balance > 0 and self.loan.remaining_count > 0
        )
        self.early_button.setEnabled(self.loan.balance > 0 and not official)
        self.early_button.setToolTip(
            "This loan uses an official contract table."
            if official
            else ""
        )
        self.edit_button.setEnabled(not official)
        self.edit_button.setToolTip(
            "This loan uses an official contract table."
            if official
            else ""
        )
        state = self._commission_state()
        self.commission_button.setEnabled(state == "pending")
        self.commission_button.setText(
            "Post opening commission"
            if state == "pending"
            else f"Commission {state}"
        )

    def _commission_state(self) -> str:
        if self.loan is None:
            return "pending"
        if self.loan.commission_timing == "financed":
            return "financed"
        if self.loan.commission_posted:
            return "posted"
        return "pending"

    def _post_commission(self) -> None:
        if self.loan is None or self._commission_state() != "pending":
            return
        commission = opening_commission(
            self.loan.principal,
            self.loan.total_to_pay,
            self.loan.opening_commission_pct,
            self.loan.commission_includes_vat,
            self.loan.vat_rate,
            self.loan.commission_base,
        )
        if commission.total <= 0.005:
            return
        answer = QMessageBox.question(
            self,
            "Opening commission",
            f"Post the opening commission of {money(commission.total)} "
            f"as an expense in {self.loan.payment_account_name}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.post_loan_commission(self.account_id)
        except Exception as exc:
            QMessageBox.warning(self, "Opening commission", str(exc))
            return
        self.posted = True
        self.changed = True
        self._reload()

    def _selected_installment(self) -> LoanInstallment | None:
        selected = self.schedule.selectionModel()
        if selected is not None and selected.selectedRows():
            row = selected.selectedRows()[0].row()
            item = self.schedule.item(row, 0)
            if item is not None:
                value = item.data(Qt.ItemDataRole.UserRole)
                if value is not None:
                    candidate = self.store.loan_installment(
                        self.account_id, int(value)
                    )
                    if candidate is not None and not candidate.paid:
                        return candidate
        for item in self.store.loan_installments(self.account_id):
            if not item.paid:
                return item
        return None

    def _pay(self) -> None:
        installment = self._selected_installment()
        if installment is None or installment.paid:
            QMessageBox.information(
                self, "Payment", "There is no pending installment."
            )
            return
        dialog = LoanPaymentDialog(
            self.store, self.account_id, installment.id, self
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.posted = True
            self.changed = True
            self._reload()

    def _early(self) -> None:
        dialog = LoanEarlyPaymentDialog(self.store, self.account_id, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.posted = True
            self.changed = True
            self._reload()

    def _edit(self) -> None:
        dialog = LoanContractDialog(self.store, self.account_id, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.changed = True
            self._reload()


class LoanAlertsDialog(QDialog):
    """Configure alert days and overdue alerts."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.changed = False
        self.setWindowTitle("Loan alerts")
        self.setModal(True)
        self.setMinimumWidth(420)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(10)
        heading = QLabel("Loan alerts")
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        text = QLabel(
            "Days before the due date when you want an alert. "
            "Separate them with commas; 0 is the due date."
        )
        text.setWordWrap(True)
        text.setFont(font(12, 400))
        text.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(text)
        self.days_edit = QLineEdit(
            ", ".join(str(day) for day in loan_alert_days())
        )
        self.days_edit.setPlaceholderText("7, 3, 0")
        root.addWidget(self.days_edit)
        self.overdue_check = QCheckBox("Show overdue installment alerts")
        self.overdue_check.setChecked(loan_overdue_alerts())
        root.addWidget(self.overdue_check)
        buttons = QDialogButtonBox()
        cancel = buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        cancel.setAutoDefault(False)
        save = buttons.addButton(
            "Save", QDialogButtonBox.ButtonRole.AcceptRole
        )
        save.setProperty("role", "primary")
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

    def accept(self) -> None:
        days: list[int] = []
        for part in self.days_edit.text().replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                day = int(part)
            except ValueError:
                QMessageBox.warning(
                    self, "Alerts", f"Invalid day: {part}"
                )
                return
            if not 0 <= day <= 365:
                QMessageBox.warning(
                    self, "Alerts", "Days must be between 0 and 365."
                )
                return
            if day not in days:
                days.append(day)
        if not days:
            QMessageBox.warning(
                self, "Alerts", "Add at least one alert day."
            )
            return
        remember_loan_alert_days(days)
        remember_loan_overdue_alerts(self.overdue_check.isChecked())
        self.changed = True
        super().accept()


class LoanContractImportDialog(QDialog):
    """Confirm and create a loan from an official contract table."""

    def __init__(
        self,
        store: DataStore,
        contract: LoanContract,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.contract = contract
        self.created_account_id: int | None = None
        self.setWindowTitle("Import contract table")
        self.setModal(True)
        self.setMinimumSize(760, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(9)
        heading = QLabel("Import official contract table")
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        subtitle = QLabel(
            "This loan will use the exact amortization table from the "
            "contract. Payments, interest and VAT will not be recalculated."
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        form = QFormLayout()
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(14)
        self.name_edit = QLineEdit()
        default_name = "Mercado Pago"
        if contract.loan_number:
            default_name += f" {contract.loan_number[-4:]}"
        self.name_edit.setText(default_name)
        form.addRow("Account name", self.name_edit)
        self.account_combo = QComboBox()
        for account in store.accounts():
            if account.kind == "Loan":
                continue
            self.account_combo.addItem(account.name, account.id)
        form.addRow("Payment account", self.account_combo)
        root.addLayout(form)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setFont(font(12, 500))
        self.summary.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(self.summary)

        self.table = QTableWidget(len(contract.installments), 6)
        self.table.setHorizontalHeaderLabels(
            ["#", "Due", "Capital", "Interest", "VAT", "Payment"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(27)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(0, 46)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 110)
        for column in (2, 3, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        for row, installment in enumerate(contract.installments):
            self.table.setItem(
                row, 0, QTableWidgetItem(str(installment.number))
            )
            self.table.setItem(
                row,
                1,
                QTableWidgetItem(format_date(installment.due_date.isoformat())),
            )
            self.table.setItem(row, 2, _money_item(installment.capital))
            self.table.setItem(row, 3, _money_item(installment.interest))
            self.table.setItem(row, 4, _money_item(installment.vat))
            self.table.setItem(row, 5, _money_item(installment.payment))
        root.addWidget(self.table, 1)

        self.summary.setText(
            f"Principal {money(contract.principal)} · financed capital "
            f"{money(contract.financed_principal)} · total "
            f"{money(contract.total_to_pay)} · {contract.term_months} fixed "
            f"payment(s) of {money(contract.payment)} · rate "
            f"{contract.annual_rate:.2f}% · CAT "
            f"{'—' if contract.cat is None else f'{contract.cat:.2f}%'} · "
            f"VAT {contract.vat_rate * 100:.2f}% · opening commission "
            f"{money(contract.commission_total)} financed."
        )

        buttons = QDialogButtonBox()
        cancel = buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        create = buttons.addButton(
            "Create loan", QDialogButtonBox.ButtonRole.AcceptRole
        )
        create.setProperty("role", "primary")
        create.setCursor(Qt.CursorShape.PointingHandCursor)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

    def accept(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Import contract", "Enter an account name.")
            return
        if self.account_combo.currentData() is None:
            QMessageBox.warning(
                self, "Import contract", "Choose the payment account."
            )
            return
        try:
            self.created_account_id = self.store.add_loan_from_table(
                self.contract,
                name,
                int(self.account_combo.currentData()),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Import contract", str(exc))
            return
        super().accept()


class LoansDialog(QDialog):
    """Loan list, alerts and main actions."""

    def __init__(
        self,
        store: DataStore,
        parent: QWidget | None = None,
        initial_account_id: int | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.changed = False
        self.posted = False
        self.setWindowTitle("Loans")
        self.setModal(True)
        self.setMinimumSize(900, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(9)
        heading = QLabel("Loans")
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        subtitle = QLabel(
            "Contracts, amortization schedules, transfer payments and "
            "due-date alerts. Estimated calculations; imported contract "
            "tables are used as-is."
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        alerts_title = QHBoxLayout()
        alerts_title.addWidget(_section("Alerts"))
        alerts_title.addStretch(1)
        self.alerts_button = QPushButton("Configure alerts…")
        self.alerts_button.setAutoDefault(False)
        self.alerts_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.alerts_button.clicked.connect(self._configure_alerts)
        alerts_title.addWidget(self.alerts_button)
        root.addLayout(alerts_title)
        self.alerts = QListWidget()
        self.alerts.setFixedHeight(92)
        self.alerts.setFont(font(12, 400))
        self.alerts.itemDoubleClicked.connect(self._open_alert)
        root.addWidget(self.alerts)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Institution", "Balance", "Payment", "Next payment", "Remaining", "Status"]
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
        self.table.verticalHeader().setDefaultSectionSize(28)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3, 4, 5):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda _item: self._open())
        root.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.new_button = QPushButton("New loan…")
        self.new_button.setAutoDefault(False)
        self.new_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_button.clicked.connect(self._new)
        buttons.addWidget(self.new_button)
        self.import_button = QPushButton("Import contract PDF…")
        self.import_button.setAutoDefault(False)
        self.import_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_button.clicked.connect(self._import_contract)
        buttons.addWidget(self.import_button)
        self.open_button = QPushButton("Open…")
        self.open_button.setAutoDefault(False)
        self.open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_button.clicked.connect(self._open)
        buttons.addWidget(self.open_button)
        self.pay_button = QPushButton("Register payment")
        self.pay_button.setAutoDefault(False)
        self.pay_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pay_button.clicked.connect(self._pay)
        buttons.addWidget(self.pay_button)
        self.early_button = QPushButton("Early payment…")
        self.early_button.setAutoDefault(False)
        self.early_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.early_button.clicked.connect(self._early)
        buttons.addWidget(self.early_button)
        self.edit_button = QPushButton("Edit…")
        self.edit_button.setAutoDefault(False)
        self.edit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_button.clicked.connect(self._edit)
        buttons.addWidget(self.edit_button)
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)

        self._reload()
        if initial_account_id is not None:
            self._select(initial_account_id)

    def _reload(self) -> None:
        loans = {loan.account_id: loan for loan in self.store.loans()}
        balances = self.store.balances()
        self.table.setRowCount(0)
        today = date.today()
        for account in self.store.accounts():
            if account.kind != "Loan":
                continue
            loan = loans.get(account.id)
            row = self.table.rowCount()
            self.table.insertRow(row)
            name = QTableWidgetItem(
                loan.institution if loan is not None else account.name
            )
            name.setData(Qt.ItemDataRole.UserRole, account.id)
            self.table.setItem(row, 0, name)
            balance = (
                loan.balance
                if loan is not None
                else (
                    max(0.0, -balances[account.id].today)
                    if account.id in balances
                    else 0.0
                )
            )
            self.table.setItem(row, 1, _money_item(balance))
            if loan is None:
                self.table.setItem(row, 2, QTableWidgetItem("—"))
                self.table.setItem(row, 3, QTableWidgetItem("—"))
                self.table.setItem(row, 4, QTableWidgetItem("—"))
                status = "No contract"
            else:
                self.table.setItem(row, 2, _money_item(loan.payment))
                self.table.setItem(
                    row,
                    3,
                    QTableWidgetItem(
                        format_date(loan.next_due) if loan.next_due else "—"
                    ),
                )
                self.table.setItem(
                    row, 4, QTableWidgetItem(str(loan.remaining_count))
                )
                if loan.balance <= 0.005:
                    status = "Paid off"
                elif loan.next_due and date.fromisoformat(loan.next_due) < today:
                    status = "Overdue"
                else:
                    status = "Active"
            status_item = QTableWidgetItem(status)
            if status == "Overdue":
                status_item.setForeground(QColor(C.ORANGE))
            elif status == "Paid off":
                status_item.setForeground(QColor(C.GREEN))
            elif status == "No contract":
                status_item.setForeground(QColor(C.MUTED))
            self.table.setItem(row, 5, status_item)

        self.alerts.clear()
        alerts = self.store.loan_alerts(
            loan_alert_days(), include_overdue=loan_overdue_alerts()
        )
        if not alerts:
            item = QListWidgetItem("No loan alerts.")
            item.setForeground(
                QColor(C.MUTED)
            )
            self.alerts.addItem(item)
        else:
            for alert in alerts:
                text = (
                    f"{alert.account_name} · installment {alert.installment_number} "
                    f"· {format_date(alert.due_date)} · {alert.message}"
                )
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, alert.account_id)
                item.setForeground(
                    QColor(
                        C.ORANGE if alert.kind == "overdue" else C.WARNING
                    )
                )
                self.alerts.addItem(item)
        self._update_buttons()

    def _select(self, account_id: int) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == account_id:
                self.table.selectRow(row)
                return

    def _selected_account_id(self) -> int | None:
        selection = self.table.selectionModel()
        if selection is None or not selection.selectedRows():
            return None
        item = self.table.item(selection.selectedRows()[0].row(), 0)
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        return int(value) if value is not None else None

    def _selected_loan(self) -> Loan | None:
        account_id = self._selected_account_id()
        if account_id is None:
            return None
        return self.store.loan(account_id)

    def _update_buttons(self) -> None:
        account_id = self._selected_account_id()
        loan = self._selected_loan()
        has_account = account_id is not None
        self.open_button.setEnabled(has_account)
        self.open_button.setText("Open…" if loan is not None else "Set up…")
        official = loan is not None and loan.contract_mode == "official"
        self.edit_button.setEnabled(has_account and not official)
        self.edit_button.setText("Edit…" if loan is not None else "Set up…")
        self.edit_button.setToolTip(
            "This loan uses an official contract table."
            if official
            else ""
        )
        self.pay_button.setEnabled(
            loan is not None and loan.balance > 0 and loan.remaining_count > 0
        )
        self.early_button.setEnabled(
            loan is not None and loan.balance > 0
        )

    def _open_alert(self, item: QListWidgetItem) -> None:
        account_id = item.data(Qt.ItemDataRole.UserRole)
        if account_id is None:
            return
        self._select(int(account_id))
        self._open()

    def _configure_alerts(self) -> None:
        dialog = LoanAlertsDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.changed = True
            self._reload()

    def _import_contract(self) -> None:
        path = choose_file(
            self,
            "Import Mercado Pago loan contract",
            Path.home(),
            "PDF files (*.pdf);;All files (*)",
            key="import.loan_contract",
        )
        if path is None:
            return
        try:
            contract = read_contract_pdf(path)
        except Exception as exc:
            QMessageBox.warning(self, "Import contract", str(exc))
            return
        dialog = LoanContractImportDialog(self.store, contract, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.changed = True
            self._reload()
            if dialog.created_account_id is not None:
                self._select(dialog.created_account_id)

    def _new(self) -> None:
        dialog = LoanContractDialog(self.store, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.changed = True
            self._reload()
            if dialog.saved_account_id is not None:
                self._select(dialog.saved_account_id)

    def _open(self) -> None:
        account_id = self._selected_account_id()
        if account_id is None:
            return
        if self._selected_loan() is None:
            self._edit()
            return
        dialog = LoanDetailDialog(self.store, account_id, self)
        dialog.exec()
        if dialog.changed:
            self.changed = True
            self.posted = self.posted or dialog.posted
            self._reload()
            self._select(account_id)

    def _edit(self) -> None:
        account_id = self._selected_account_id()
        if account_id is None:
            return
        dialog = LoanContractDialog(self.store, account_id, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.changed = True
            self._reload()
            self._select(account_id)

    def _pay(self) -> None:
        account_id = self._selected_account_id()
        if account_id is None:
            return
        pending = [
            item
            for item in self.store.loan_installments(account_id)
            if not item.paid
        ]
        if not pending:
            QMessageBox.information(
                self, "Payment", "There are no pending installments."
            )
            return
        dialog = LoanPaymentDialog(
            self.store, account_id, pending[0].id, self
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.posted = True
            self.changed = True
            self._reload()
            self._select(account_id)

    def _early(self) -> None:
        account_id = self._selected_account_id()
        if account_id is None:
            return
        dialog = LoanEarlyPaymentDialog(self.store, account_id, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.posted = True
            self.changed = True
            self._reload()
            self._select(account_id)
