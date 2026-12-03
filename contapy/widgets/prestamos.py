"""Pantallas del módulo de créditos personales."""

from __future__ import annotations

from datetime import date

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
from ..models import Loan, LoanInstallment, LoanPayment
from ..money import money
from ..prestamos import (
    add_months,
    build_schedule,
    estimated_cost,
    late_fee,
    monthly_payment,
    opening_commission,
)
from ..theme import C, font

DISCLAIMER = "Cálculo estimado; el contrato prevalece."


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
    """Alta y edición del contrato de un crédito."""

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
            title = "Editar crédito"
        elif self.account is not None:
            title = "Configurar crédito"
        else:
            title = "Nuevo crédito"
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
            "Captura los datos del contrato. La app estima la tabla; puedes "
            "corregir cada pago e interés al registrarlo. " + DISCLAIMER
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

        form.addRow(_section("Identificación"))
        self.institution_edit = QLineEdit()
        self.institution_edit.setPlaceholderText("Banco o institución")
        form.addRow("Institución", self.institution_edit)

        self.first_payment = QDateEdit()
        self.first_payment.setCalendarPopup(True)
        self.first_payment.setDisplayFormat("yyyy-MM-dd")
        self.first_payment.setDate(_qdate(add_months(date.today(), 1)))
        form.addRow("Primer pago", self.first_payment)

        form.addRow(_section("Importes y plazo"))
        self.principal_spin = _money_spin()
        form.addRow("Monto del crédito", self.principal_spin)
        self.total_spin = _money_spin()
        form.addRow("Monto total a pagar", self.total_spin)
        self.term_spin = QSpinBox()
        self.term_spin.setRange(1, 600)
        self.term_spin.setSuffix(" mensualidades")
        form.addRow("Plazo", self.term_spin)

        payment_row = QWidget()
        payment_layout = QHBoxLayout(payment_row)
        payment_layout.setContentsMargins(0, 0, 0, 0)
        payment_layout.setSpacing(8)
        self.payment_spin = _money_spin()
        payment_layout.addWidget(self.payment_spin, 1)
        self.suggest_button = QPushButton("Total ÷ plazo")
        self.suggest_button.setAutoDefault(False)
        self.suggest_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.suggest_button.clicked.connect(self._suggest_payment)
        payment_layout.addWidget(self.suggest_button)
        form.addRow("Pago mensual", payment_row)

        form.addRow(_section("Tasas"))
        self.rate_spin = _percent_spin(0.0, 500.0)
        form.addRow("Tasa anual ordinaria", self.rate_spin)
        self.rate_type_combo = QComboBox()
        self.rate_type_combo.addItem("Fija", "fixed")
        self.rate_type_combo.addItem("Variable", "variable")
        form.addRow("Tipo de tasa", self.rate_type_combo)
        self.rate_vat_check = QCheckBox("La tasa ya incluye IVA")
        form.addRow("", self.rate_vat_check)
        self.cat_edit = QLineEdit()
        self.cat_edit.setPlaceholderText("Opcional, ej. 25.59")
        form.addRow("CAT (%)", self.cat_edit)
        self.late_rate_spin = _percent_spin(0.0, 500.0)
        form.addRow("Tasa moratoria anual", self.late_rate_spin)
        self.grace_spin = QSpinBox()
        self.grace_spin.setRange(0, 365)
        self.grace_spin.setSuffix(" días")
        form.addRow("Días de gracia", self.grace_spin)
        self.vat_spin = _percent_spin(16.0, 100.0)
        form.addRow("IVA", self.vat_spin)

        form.addRow(_section("Comisión de apertura"))
        self.commission_spin = _percent_spin(0.0, 100.0)
        form.addRow("Comisión de apertura", self.commission_spin)
        self.commission_base_combo = QComboBox()
        self.commission_base_combo.addItem("Monto del crédito", "principal")
        self.commission_base_combo.addItem("Monto total a pagar", "total")
        form.addRow("Base de la comisión", self.commission_base_combo)
        self.commission_vat_check = QCheckBox("La comisión lleva IVA")
        self.commission_vat_check.setChecked(True)
        form.addRow("", self.commission_vat_check)
        self.commission_timing_combo = QComboBox()
        self.commission_timing_combo.addItem("Descontada del monto", "deducted")
        self.commission_timing_combo.addItem("Pagada aparte", "separate")
        self.commission_timing_combo.addItem("Financiada", "financed")
        form.addRow("Momento de cobro", self.commission_timing_combo)

        form.addRow(_section("Pago anticipado"))
        self.prepay_partial_spin = _percent_spin(0.0, 100.0)
        form.addRow("Comisión pago parcial", self.prepay_partial_spin)
        self.prepay_total_spin = _percent_spin(0.0, 100.0)
        form.addRow("Comisión pago total", self.prepay_total_spin)

        form.addRow(_section("Cobro"))
        self.account_combo = QComboBox()
        for account in store.accounts():
            if account.kind == "Loan":
                continue
            if self.account_id is not None and account.id == self.account_id:
                continue
            self.account_combo.addItem(account.name, account.id)
        form.addRow("Cuenta de pago", self.account_combo)
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("Notas del contrato")
        form.addRow("Notas", self.notes_edit)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setFont(font(12, 500))
        root.addWidget(self.summary)

        self.buttons = QDialogButtonBox()
        cancel = self.buttons.addButton(
            "Cancelar", QDialogButtonBox.ButtonRole.RejectRole
        )
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        save = self.buttons.addButton(
            "Guardar crédito", QDialogButtonBox.ButtonRole.AcceptRole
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
                "El capital original no se cambia después de registrar pagos."
            )
            self.term_spin.setEnabled(False)
            self.term_spin.setToolTip(
                "El plazo no se cambia después de registrar pagos."
            )
            self.first_payment.setEnabled(False)
            self.first_payment.setToolTip(
                "El primer pago ya forma parte del historial."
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
                "Captura el monto del crédito y el total a pagar. " + DISCLAIMER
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
        noun = "mensualidad" if len(rows) == 1 else "mensualidades"
        self.summary.setText(
            f"Pago {money(payment)} · {len(rows)} {noun} · "
            f"comisión {money(commission.total)} · "
            f"costo contrato {money(contract_cost)} · "
            f"costo estimado {money(estimate)} "
            f"(diferencia {money(difference)}).\n{DISCLAIMER}"
        )
        self.summary.setStyleSheet(f"color:{C.MUTED};")
        self.save_button.setEnabled(
            bool(values["institution"]) and values["payment_account_id"] is not None
        )

    def accept(self) -> None:
        values = self._values()
        if not values["institution"]:
            QMessageBox.warning(
                self, "Crédito", "Captura el nombre del banco o institución."
            )
            return
        if values["principal"] <= 0 or values["total_to_pay"] <= 0:
            QMessageBox.warning(
                self, "Crédito", "Captura el monto y el total a pagar."
            )
            return
        if values["payment_account_id"] is None:
            QMessageBox.warning(
                self, "Crédito", "Elige la cuenta desde la que se pagará."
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
            QMessageBox.warning(self, "Crédito", str(exc))
            return
        self.saved_account_id = account_id
        self.changed = True
        super().accept()


class LoanPaymentDialog(QDialog):
    """Registra una mensualidad con importes reales y moratorio editable."""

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
            raise ValueError("La mensualidad no existe.")
        self.payment: LoanPayment | None = None
        self.setWindowTitle("Registrar pago")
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
        heading = QLabel(f"Mensualidad {self.installment.number}")
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        subtitle = QLabel(
            f"Vence {format_date(self.installment.due_date)} · "
            f"programado {money(self.installment.payment)}. "
            "Puedes corregir el pago, el interés y el IVA reales. "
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
        form.addRow("Fecha real", self.date_edit)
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
        form.addRow("Cuenta de pago", self.account_combo)
        self.amount_spin = _money_spin(
            round(self.installment.payment + estimated_late, 2)
        )
        form.addRow("Monto pagado", self.amount_spin)
        self.interest_spin = _money_spin(self.installment.interest)
        form.addRow("Interés real", self.interest_spin)
        self.vat_spin = _money_spin(self.installment.vat)
        form.addRow("IVA real", self.vat_spin)
        self.late_spin = _money_spin(estimated_late)
        form.addRow("Moratorio", self.late_spin)
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("Notas del pago")
        form.addRow("Notas", self.notes_edit)
        root.addLayout(form)

        self.calculation = QLabel()
        self.calculation.setWordWrap(True)
        self.calculation.setFont(font(12, 500))
        root.addWidget(self.calculation)

        self.buttons = QDialogButtonBox()
        cancel = self.buttons.addButton(
            "Cancelar", QDialogButtonBox.ButtonRole.RejectRole
        )
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        save = self.buttons.addButton(
            "Registrar pago", QDialogButtonBox.ButtonRole.AcceptRole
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
            f"Capital aplicado {money(principal)} · "
            f"saldo después del pago {money(max(0.0, balance))}"
            + (
                "\nEl pago no cubre intereses, IVA y moratorio; el capital "
                "aumentará."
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
                self, "Pago", "Elige la cuenta desde la que se paga."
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
            QMessageBox.warning(self, "Pago", str(exc))
            return
        super().accept()


class LoanEarlyPaymentDialog(QDialog):
    """Abono a capital con comisión de prepago."""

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
            raise ValueError("El crédito no existe.")
        self.payment: LoanPayment | None = None
        self.setWindowTitle("Pago anticipado")
        self.setModal(True)
        self.setMinimumWidth(480)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(10)
        heading = QLabel("Pago anticipado a capital")
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        subtitle = QLabel(
            f"Saldo pendiente {money(self.loan.balance)}. El abono recalcula "
            "las mensualidades restantes; la comisión depende de si liquida "
            "el crédito. " + DISCLAIMER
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
        form.addRow("Fecha real", self.date_edit)
        self.account_combo = QComboBox()
        for account in store.accounts():
            if account.kind == "Loan" or account.id == account_id:
                continue
            self.account_combo.addItem(account.name, account.id)
        index = self.account_combo.findData(self.loan.payment_account_id)
        if index >= 0:
            self.account_combo.setCurrentIndex(index)
        form.addRow("Cuenta de pago", self.account_combo)
        self.amount_spin = _money_spin()
        self.amount_spin.setMaximum(self.loan.balance)
        form.addRow("Abono a capital", self.amount_spin)
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("Notas del abono")
        form.addRow("Notas", self.notes_edit)
        root.addLayout(form)

        self.calculation = QLabel()
        self.calculation.setWordWrap(True)
        self.calculation.setFont(font(12, 500))
        root.addWidget(self.calculation)

        self.buttons = QDialogButtonBox()
        cancel = self.buttons.addButton(
            "Cancelar", QDialogButtonBox.ButtonRole.RejectRole
        )
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        save = self.buttons.addButton(
            "Registrar abono", QDialogButtonBox.ButtonRole.AcceptRole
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
            f"Comisión {money(commission)} + IVA {money(vat)} · "
            f"efectivo a pagar {money(cash)} · "
            f"saldo después {money(max(0.0, self.loan.balance - amount))}"
            + ("\nEste abono liquida el crédito." if total else "")
        )
        self.calculation.setStyleSheet(f"color:{C.MUTED};")

    def accept(self) -> None:
        if self.account_combo.currentData() is None:
            QMessageBox.warning(
                self, "Pago anticipado", "Elige la cuenta de pago."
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
            QMessageBox.warning(self, "Pago anticipado", str(exc))
            return
        super().accept()


class LoanDetailDialog(QDialog):
    """Detalle del contrato, tabla de amortización e historial de pagos."""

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
            raise ValueError("El crédito no existe.")
        self.changed = False
        self.posted = False
        self.setWindowTitle(f"Crédito — {self.loan.institution}")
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
                "Vence",
                "Pago",
                "Interés",
                "IVA",
                "Capital",
                "Saldo",
                "Estado",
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
        self.tabs.addTab(self.schedule, "Amortización")

        self.payments_table = QTableWidget(0, 8)
        self.payments_table.setHorizontalHeaderLabels(
            [
                "Fecha",
                "Monto",
                "Capital",
                "Interés",
                "IVA",
                "Moratorio",
                "Comisión",
                "Notas",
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
        self.tabs.addTab(self.payments_table, "Pagos")
        root.addWidget(self.tabs, 1)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setFont(font(12, 500))
        root.addWidget(self.summary)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.pay_button = QPushButton("Registrar pago")
        self.pay_button.setAutoDefault(False)
        self.pay_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pay_button.clicked.connect(self._pay)
        buttons.addWidget(self.pay_button)
        self.early_button = QPushButton("Pago anticipado…")
        self.early_button.setAutoDefault(False)
        self.early_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.early_button.clicked.connect(self._early)
        buttons.addWidget(self.early_button)
        self.commission_button = QPushButton("Registrar comisión apertura")
        self.commission_button.setAutoDefault(False)
        self.commission_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.commission_button.clicked.connect(self._post_commission)
        buttons.addWidget(self.commission_button)
        self.edit_button = QPushButton("Editar contrato…")
        self.edit_button.setAutoDefault(False)
        self.edit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_button.clicked.connect(self._edit)
        buttons.addWidget(self.edit_button)
        buttons.addStretch(1)
        close = QPushButton("Cerrar")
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
            f"Capital {money(self.loan.principal)} · total contrato "
            f"{money(self.loan.total_to_pay)} · pago {money(self.loan.payment)} · "
            f"tasa {self.loan.annual_rate:.2f}% · CAT "
            f"{'—' if self.loan.cat is None else f'{self.loan.cat:.2f}%'} · "
            f"saldo {money(self.loan.balance)}"
        )
        self.summary.setText(
            f"Comisión apertura {money(commission.total)} "
            f"({self._commission_state()}) · "
            f"costo contrato {money(contract_cost)} · "
            f"costo estimado {money(estimate)} · "
            f"{self.loan.remaining_count} mensualidad(es) pendientes. "
            + DISCLAIMER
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
                status = f"Pagada {format_date(item.paid_date)}"
            else:
                due = date.fromisoformat(item.due_date)
                if due < today:
                    status = "Vencida"
                elif due == today:
                    status = "Vence hoy"
                else:
                    status = "Pendiente"
            status_item = QTableWidgetItem(status)
            if status == "Vencida":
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

        self.pay_button.setEnabled(self.loan.balance > 0 and self.loan.remaining_count > 0)
        self.early_button.setEnabled(self.loan.balance > 0)
        state = self._commission_state()
        self.commission_button.setEnabled(state == "pendiente")
        self.commission_button.setText(
            "Registrar comisión apertura"
            if state == "pendiente"
            else f"Comisión {state}"
        )

    def _commission_state(self) -> str:
        if self.loan is None:
            return "pendiente"
        if self.loan.commission_timing == "financed":
            return "financiada"
        if self.loan.commission_posted:
            return "registrada"
        return "pendiente"

    def _post_commission(self) -> None:
        if self.loan is None or self._commission_state() != "pendiente":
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
            "Comisión de apertura",
            f"¿Registrar la comisión de apertura de {money(commission.total)} "
            f"como gasto en {self.loan.payment_account_name}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.post_loan_commission(self.account_id)
        except Exception as exc:
            QMessageBox.warning(self, "Comisión de apertura", str(exc))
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
                self, "Pago", "No hay una mensualidad pendiente."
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
    """Configura los días de aviso y los avisos de atraso."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.changed = False
        self.setWindowTitle("Avisos de créditos")
        self.setModal(True)
        self.setMinimumWidth(420)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(10)
        heading = QLabel("Avisos de créditos")
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        text = QLabel(
            "Días antes del vencimiento en los que quieres ver un aviso. "
            "Sepáralos con comas; 0 es el día del vencimiento."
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
        self.overdue_check = QCheckBox("Mostrar avisos de mensualidades vencidas")
        self.overdue_check.setChecked(loan_overdue_alerts())
        root.addWidget(self.overdue_check)
        buttons = QDialogButtonBox()
        cancel = buttons.addButton(
            "Cancelar", QDialogButtonBox.ButtonRole.RejectRole
        )
        cancel.setAutoDefault(False)
        save = buttons.addButton(
            "Guardar", QDialogButtonBox.ButtonRole.AcceptRole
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
                    self, "Avisos", f"Día no válido: {part}"
                )
                return
            if not 0 <= day <= 365:
                QMessageBox.warning(
                    self, "Avisos", "Los días deben estar entre 0 y 365."
                )
                return
            if day not in days:
                days.append(day)
        if not days:
            QMessageBox.warning(
                self, "Avisos", "Agrega al menos un día de aviso."
            )
            return
        remember_loan_alert_days(days)
        remember_loan_overdue_alerts(self.overdue_check.isChecked())
        self.changed = True
        super().accept()


class LoansDialog(QDialog):
    """Lista de créditos, avisos y acciones principales."""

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
        self.setWindowTitle("Créditos")
        self.setModal(True)
        self.setMinimumSize(900, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(9)
        heading = QLabel("Créditos")
        heading.setFont(font(18, 600))
        root.addWidget(heading)
        subtitle = QLabel(
            "Contratos, tabla de amortización, pagos por transferencia y "
            "avisos de vencimiento. " + DISCLAIMER
        )
        subtitle.setWordWrap(True)
        subtitle.setFont(font(12, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        root.addWidget(subtitle)

        alerts_title = QHBoxLayout()
        alerts_title.addWidget(_section("Avisos"))
        alerts_title.addStretch(1)
        self.alerts_button = QPushButton("Configurar avisos…")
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
            ["Institución", "Saldo", "Pago", "Próximo pago", "Pendientes", "Estado"]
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
        self.new_button = QPushButton("Nuevo crédito…")
        self.new_button.setAutoDefault(False)
        self.new_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_button.clicked.connect(self._new)
        buttons.addWidget(self.new_button)
        self.open_button = QPushButton("Abrir…")
        self.open_button.setAutoDefault(False)
        self.open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_button.clicked.connect(self._open)
        buttons.addWidget(self.open_button)
        self.pay_button = QPushButton("Registrar pago")
        self.pay_button.setAutoDefault(False)
        self.pay_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pay_button.clicked.connect(self._pay)
        buttons.addWidget(self.pay_button)
        self.early_button = QPushButton("Pago anticipado…")
        self.early_button.setAutoDefault(False)
        self.early_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.early_button.clicked.connect(self._early)
        buttons.addWidget(self.early_button)
        self.edit_button = QPushButton("Editar…")
        self.edit_button.setAutoDefault(False)
        self.edit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_button.clicked.connect(self._edit)
        buttons.addWidget(self.edit_button)
        buttons.addStretch(1)
        close = QPushButton("Cerrar")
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
                status = "Sin contrato"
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
                    status = "Liquidado"
                elif loan.next_due and date.fromisoformat(loan.next_due) < today:
                    status = "Vencido"
                else:
                    status = "Activo"
            status_item = QTableWidgetItem(status)
            if status == "Vencido":
                status_item.setForeground(QColor(C.ORANGE))
            elif status == "Liquidado":
                status_item.setForeground(QColor(C.GREEN))
            elif status == "Sin contrato":
                status_item.setForeground(QColor(C.MUTED))
            self.table.setItem(row, 5, status_item)

        self.alerts.clear()
        alerts = self.store.loan_alerts(
            loan_alert_days(), include_overdue=loan_overdue_alerts()
        )
        if not alerts:
            item = QListWidgetItem("Sin avisos de créditos.")
            item.setForeground(
                QColor(C.MUTED)
            )
            self.alerts.addItem(item)
        else:
            for alert in alerts:
                text = (
                    f"{alert.account_name} · mensualidad {alert.installment_number} "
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
        self.open_button.setText("Abrir…" if loan is not None else "Configurar…")
        self.edit_button.setEnabled(has_account)
        self.edit_button.setText("Editar…" if loan is not None else "Configurar…")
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
                self, "Pago", "No hay mensualidades pendientes."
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
