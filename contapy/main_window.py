"""Main window: chrome, layout, actions and data refresh."""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, QUrl
from PySide6.QtGui import (
    QAction,
    QCursor,
    QDesktopServices,
    QKeyEvent,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .airbnb import transform as transform_airbnb
from .banamex import transform as transform_banamex
from .backup import backup_config
from .booking import transform as transform_booking
from .config import (
    account_columns_choice,
    category_color_overrides,
    chart_style_choice,
    config_backup_dir,
    date_format_choice,
    font_family_choice,
    font_weights_choice,
    frame_color_settings,
    ledger_window_mode,
    loan_alert_days,
    loan_overdue_alerts,
    remember_chart_style,
    remember_config_backup_dir,
    remember_database,
    resolved_frame_colors,
    sync_port,
    sync_token,
    theme_choice,
)
from .omarchy import set_category_color_overrides
from .dates import set_date_format
from .csv_io import combine_csv_documents
from .db import DataStore
from .paths import is_temporary_database
from .portal import choose_directory, choose_file, choose_files, save_file
from .lansync import lan_ip
from .mercadopago import (
    is_csv_export as is_mercadopago_csv_export,
    transform as transform_mercadopago,
    transform_csv as transform_mercadopago_csv,
    transform_html as transform_mercadopago_html,
)
from .nubank import transform as transform_nubank
from .models import ScheduledItem
from .activity import ActivityLog, activity_log_path, transaction_detail
from .money import money
from .theme import C, apply_theme, font, select_theme, set_font_override
from .widgets.accounts import AccountsPanel
from .branding import APP_NAME
from .widgets.budgets import BudgetWindow, BudgetsPanel
from .widgets.charts import ChartCard, DonutChart, SpendingRevenueChart
from .widgets.import_dialog import CsvImportDialog
from .widgets.prestamos import LoanContractDialog, LoansDialog
from .widgets.ledger import LedgerWindow
from .widgets.payees import PayeesDialog
from .widgets.phone import ConnectPhoneDialog
from .widgets.reports import ReportsWindow
from .widgets.rules import RulesDialog, TemplatesDialog
from .widgets.dialogs import (
    AccountDialog,
    CategoriesDialog,
    CategoryTransactionsDialog,
    KnowledgeBaseDialog,
    PreferencesDialog,
    ShortcutsDialog,
    TransactionDialog,
    VisualsDialog,
    about_text,
)
from .widgets.scheduled import ScheduledPanel
from .widgets.toast import Toast
from .widgets.toolbar import AppToolbar
from .widgets.utilities import UtilitiesWindow


class MainWindow(QMainWindow):
    # Below this main-window width, Spending & Revenue is hidden so the
    # remaining chart stays readable instead of being squeezed.
    CHART_BAR_MIN_WIDTH = 1280

    def __init__(self, store: DataStore, parent: QWidget | None = None):
        super().__init__(parent)
        self.store = store
        self.activity = ActivityLog(activity_log_path(store.path))
        self.activity.record("Application opened", store.path.name)
        self._flush_activity()
        self.ledgers: dict[int, LedgerWindow] = {}
        self._recent_import_ids: set[int] = set()
        self.reports_window: ReportsWindow | None = None
        self.budget_window: BudgetWindow | None = None
        self.utilities_window: UtilitiesWindow | None = None
        self._initial_focus_done = False
        self._charts_default_applied = False
        self._closing = False
        self._keep_store = False
        self._update_window_title()
        self.setMinimumSize(1400, 760)
        self.resize(1500, 870)
        self.setContentsMargins(9, 9, 9, 9)
        self.setStyleSheet(f"QMainWindow {{ background: {C.WINDOW_FRAME}; }}")

        self._build_menus()
        self._build_ui()
        self._wire()
        self.refresh_all()

        # Deferred so the splitter has its new width after a resize.
        self._charts_timer = QTimer(self)
        self._charts_timer.setSingleShot(True)
        self._charts_timer.timeout.connect(self._sync_chart_visibility)

        self._backup_timer = QTimer(self)
        self._backup_timer.setInterval(60 * 60 * 1000)
        self._backup_timer.timeout.connect(self._periodic_backup)
        self._backup_timer.start()
        self._daily_backup()
        self._daily_config_backup()

        self._activity_timer = QTimer(self)
        self._activity_timer.setInterval(5 * 60 * 1000)
        self._activity_timer.timeout.connect(self._flush_activity)
        self._activity_timer.start()

        self._loan_alert_timer = QTimer(self)
        self._loan_alert_timer.setSingleShot(True)
        self._loan_alert_timer.timeout.connect(self._notify_loan_alerts)
        self._loan_alert_timer.start(1200)

    # ------------------------------------------------------------------ chrome
    def _build_menus(self) -> None:
        bar = self.menuBar()
        bar.setNativeMenuBar(False)
        bar.setFont(font(14, 400))

        self.act_new = self._action("New Transaction…", self.new_transaction, "Ctrl+N")
        self.act_new_scheduled = self._action(
            "New Scheduled Transaction…", self.new_scheduled_transaction
        )
        self.act_new_account = self._action("New Account…", self.new_account, "Ctrl+Shift+N")
        self.act_import = self._action(
            "Import Transactions…", self.show_import_menu, "Ctrl+I"
        )
        self.act_import_csv = self._action("Import CSV…", self.import_csv)
        self.act_import_airbnb = self._action("From Airbnb…", self.import_airbnb)
        self.act_import_booking = self._action("From Booking…", self.import_booking)
        self.act_import_banamex = self._action("From Banamex…", self.import_banamex)
        self.act_import_nubank = self._action("From Nubank…", self.import_nubank)
        self.act_import_mercadopago = self._action(
            "From Mercado Pago…", self.import_mercadopago
        )
        self.act_revert_import = self._action(
            "Revert Last Import…", self.revert_last_import
        )
        self.import_menu = QMenu("Import Transactions", self)
        self.import_menu.addAction(self.act_import_csv)
        self.import_menu.addAction(self.act_import_airbnb)
        self.import_menu.addAction(self.act_import_booking)
        self.import_menu.addAction(self.act_import_banamex)
        self.import_menu.addAction(self.act_import_nubank)
        self.import_menu.addAction(self.act_import_mercadopago)
        self.import_menu.addSeparator()
        self.import_menu.addAction(self.act_revert_import)
        self.act_export = self._action("Export CSV…", self.export_csv, "Ctrl+E")
        self.act_open_database = self._action(
            "Open Database…", self.open_database, "Ctrl+O"
        )
        self.act_save_database = self._action(
            "Save Database As…", self.save_database_as, "Ctrl+Alt+S"
        )
        self.act_view_activity = self._action(
            "View Activity History", self.view_activity_history
        )
        self.act_save_activity = self._action(
            "Save Activity History As…",
            self.save_activity_history_as,
            "Ctrl+Shift+S",
        )
        self.act_quit = self._action("Quit", self.close, "Ctrl+Q")

        file_menu = bar.addMenu("File")
        file_menu.addAction(self.act_open_database)
        file_menu.addAction(self.act_save_database)
        file_menu.addSeparator()
        file_menu.addAction(self.act_view_activity)
        file_menu.addAction(self.act_save_activity)
        file_menu.addSeparator()
        file_menu.addAction(self.act_new)
        file_menu.addAction(self.act_new_account)
        file_menu.addSeparator()
        file_menu.addMenu(self.import_menu)
        file_menu.addAction(self.act_export)
        file_menu.addSeparator()
        file_menu.addAction(self.act_quit)

        self.act_preferences = self._action("Preferences…", self.open_preferences, "Ctrl+,")
        edit_menu = bar.addMenu("Edit")
        edit_menu.addAction(self.act_preferences)

        self.act_toggle_accounts = QAction("Accounts Panel", self)
        self.act_toggle_accounts.setCheckable(True)
        self.act_toggle_accounts.setChecked(True)
        self.act_toggle_scheduled = QAction("Scheduled Transactions", self)
        self.act_toggle_scheduled.setCheckable(True)
        self.act_toggle_scheduled.setChecked(True)
        self.act_toggle_budgets = QAction("Budgets Panel", self)
        self.act_toggle_budgets.setCheckable(True)
        self.act_toggle_budgets.setChecked(True)
        self.act_refresh = self._action("Refresh Dashboard", self.refresh_all, "F5")
        view_menu = bar.addMenu("View")
        view_menu.addAction(self.act_toggle_accounts)
        view_menu.addAction(self.act_toggle_scheduled)
        view_menu.addAction(self.act_toggle_budgets)
        view_menu.addAction(
            self._action(
                "Scheduled Columns…",
                lambda: self.scheduled_panel.show_column_menu(),
            )
        )
        view_menu.addSeparator()
        view_menu.addAction(self.act_refresh)

        self.act_edit_account = self._action("Edit Account…", self.edit_selected_account)
        self.act_delete_account = self._action("Delete Account…", self.delete_selected_account)
        self.act_categories = self._action("Categories…", self.show_categories)
        self.act_payees = self._action("Payees…", self.show_payees)
        self.act_templates = self._action("Templates…", self.show_templates)
        self.act_rules = self._action("Rules…", self.show_rules)
        self.act_loans = self._action("Loans…", self.show_loans)
        manage_menu = bar.addMenu("Manage")
        manage_menu.addAction(self.act_new_account)
        manage_menu.addAction(self.act_edit_account)
        manage_menu.addAction(self.act_delete_account)
        manage_menu.addSeparator()
        manage_menu.addAction(self.act_categories)
        manage_menu.addAction(self.act_payees)
        manage_menu.addAction(self.act_templates)
        manage_menu.addAction(self.act_rules)
        manage_menu.addAction(self.act_loans)

        self.act_open_ledger = self._action(
            "Open Account Ledger", self.open_selected_ledger, "Ctrl+L"
        )
        self.act_post = self._action("Post Selected Schedule", self.post_selected_schedule)
        transactions_menu = bar.addMenu("Transactions")
        transactions_menu.addAction(self.act_new)
        transactions_menu.addAction(self.act_new_scheduled)
        transactions_menu.addSeparator()
        transactions_menu.addAction(self.act_open_ledger)
        transactions_menu.addAction(self.act_post)

        self.act_focus_spending = self._action("Spending by Category", self.focus_spending)
        self.act_focus_cashflow = self._action("Spending & Revenue", self.focus_cashflow)
        self.act_reports = self._action("Reports Window…", self.open_reports, "Ctrl+R")
        self.act_budgets = self._action("Budgets…", self.open_budgets, "Ctrl+B")
        self.act_utilities = self._action("Utilities…", self.open_utilities)
        reports_menu = bar.addMenu("Reports")
        reports_menu.addAction(self.act_reports)
        reports_menu.addAction(self.act_budgets)
        reports_menu.addSeparator()
        reports_menu.addAction(self.act_focus_spending)
        reports_menu.addAction(self.act_focus_cashflow)
        reports_menu.addSeparator()
        reports_menu.addAction(self.act_refresh)

        tools_menu = bar.addMenu("Tools")
        tools_menu.addAction(self.act_utilities)
        tools_menu.addAction(self.act_preferences)
        tools_menu.addAction(
            self._action(
                "Connect LetoBank GO (QR)…", self.show_connect_phone
            )
        )
        tools_menu.addAction(
            self._action(
                "Connect LetoMeter (QR)…", self.show_connect_letometer
            )
        )
        tools_menu.addAction(self._action("Open Data Folder", self.open_data_folder))
        tools_menu.addSeparator()
        tools_menu.addAction(self.act_import)
        tools_menu.addAction(self.act_export)

        help_menu = bar.addMenu("Help")
        self.act_knowledge = self._action(
            "Knowledge Base (?)", self.show_knowledge
        )
        help_menu.addAction(self.act_knowledge)
        self.act_shortcuts = self._action(
            "Keyboard Shortcuts", self.show_shortcuts, "Ctrl+K"
        )
        self.act_shortcuts.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        help_menu.addAction(self.act_shortcuts)
        help_menu.addAction(self._action(f"About {APP_NAME}", self.show_about))

        # The menu bar stays hidden for the terminal look; Alt (or the
        # toolbar button) brings it back.
        bar.setVisible(False)

    def toggle_menu_bar(self) -> None:
        bar = self.menuBar()
        show = not bar.isVisible()
        bar.setVisible(show)
        if show:
            bar.setFocus(Qt.FocusReason.ShortcutFocusReason)
        toolbar = getattr(self, "toolbar", None)
        if toolbar is not None:
            toolbar.menu_button.setChecked(show)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if (
            event.key() == Qt.Key.Key_Alt
            and not event.isAutoRepeat()
            and event.modifiers()
            in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.AltModifier)
        ):
            self.toggle_menu_bar()
            event.accept()
            return
        if (
            not event.isAutoRepeat()
            and (
                (
                    event.key() == Qt.Key.Key_Question
                    and event.modifiers()
                    in (
                        Qt.KeyboardModifier.NoModifier,
                        Qt.KeyboardModifier.ShiftModifier,
                    )
                )
                or (
                    event.key() == Qt.Key.Key_Slash
                    and event.modifiers()
                    == Qt.KeyboardModifier.ShiftModifier
                )
            )
        ):
            self.show_knowledge()
            event.accept()
            return
        super().keyPressEvent(event)

    def _action(self, text: str, slot, shortcut: str | None = None) -> QAction:
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(lambda _checked=False: slot())
        self.addAction(action)
        return action

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("central")
        central.setStyleSheet(f"#central {{ background: {C.BG}; }}")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.toolbar = AppToolbar()
        root.addWidget(self.toolbar)

        self.donut = DonutChart()
        self.donut_card = ChartCard(
            "Top 10 Spending",
            money(0),
            "Total chart",
            ["Last 30 Days", "This Month", "Last Month", "Last 3 Months", "This Year"],
            "Last 30 Days",
            self.donut,
            modes=["Expenses", "Income"],
            current_mode="Expenses",
            styles=["Donut", "Pie", "Bars"],
            current_style=chart_style_choice().capitalize(),
        )
        self.donut_card.styleChanged.connect(
            lambda style: remember_chart_style(style.lower())
        )
        self.bars = SpendingRevenueChart()
        self.bar_card = ChartCard(
            "Spending & Revenue",
            "",
            "Time chart",
            ["Last 12 Months", "Last 6 Months", "This Year"],
            "Last 12 Months",
            self.bars,
        )

        self.accounts_panel = AccountsPanel(columns=account_columns_choice())
        self.accounts_panel.setMinimumHeight(412)
        self.scheduled_panel = ScheduledPanel()
        self.budgets_panel = BudgetsPanel(self.store)

        # One outline color per dashboard region, from the Visuals settings.
        frame_colors = resolved_frame_colors()
        self.accounts_panel.set_frame_color(frame_colors["accounts"])
        self.donut_card.set_frame_color(frame_colors["spending"])
        self.bar_card.set_frame_color(frame_colors["revenue"])
        self.scheduled_panel.set_frame_color(frame_colors["scheduled"])
        self.budgets_panel.set_frame_color(frame_colors["budgets"])

        self.charts_split = QSplitter(Qt.Orientation.Horizontal)
        self.charts_split.setHandleWidth(5)
        self.charts_split.setChildrenCollapsible(False)
        self.charts_split.setStyleSheet(f"QSplitter {{ background: {C.BG}; }} QSplitter::handle {{ background: {C.BG}; }}")
        self.charts_split.addWidget(self.donut_card)
        self.charts_split.addWidget(self.bar_card)
        # Top Spending defaults to the width its footer needs; the remaining
        # width goes to Spending & Revenue.
        self.charts_split.setStretchFactor(0, 0)
        self.charts_split.setStretchFactor(1, 1)

        self.hsplit = QSplitter(Qt.Orientation.Horizontal)
        self.hsplit.setHandleWidth(5)
        self.hsplit.setChildrenCollapsible(False)
        self.hsplit.setStyleSheet(f"QSplitter {{ background: {C.BG}; }} QSplitter::handle {{ background: {C.BG}; }}")
        self.hsplit.addWidget(self.accounts_panel)
        self.hsplit.addWidget(self.charts_split)
        self.hsplit.setStretchFactor(0, 0)
        self.hsplit.setStretchFactor(1, 1)

        self.bottom_split = QSplitter(Qt.Orientation.Horizontal)
        self.bottom_split.setHandleWidth(5)
        self.bottom_split.setChildrenCollapsible(False)
        self.bottom_split.setStyleSheet(f"QSplitter {{ background: {C.BG}; }} QSplitter::handle {{ background: {C.BG}; }}")
        self.bottom_split.addWidget(self.scheduled_panel)
        self.bottom_split.addWidget(self.budgets_panel)
        self.bottom_split.setStretchFactor(0, 3)
        self.bottom_split.setStretchFactor(1, 2)

        self.vsplit = QSplitter(Qt.Orientation.Vertical)
        self.vsplit.setHandleWidth(5)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.setStyleSheet(f"QSplitter {{ background: {C.BG}; }} QSplitter::handle {{ background: {C.BG}; }}")
        self.vsplit.addWidget(self.hsplit)
        self.vsplit.addWidget(self.bottom_split)
        self.vsplit.setStretchFactor(0, 54)
        self.vsplit.setStretchFactor(1, 46)

        root.addWidget(self.vsplit, 1)
        self.setCentralWidget(central)

        self.hsplit.setSizes([615, 1225])
        self.charts_split.setSizes([610, 610])
        self.vsplit.setSizes([412, 349])
        self.bottom_split.setSizes([1080, 720])

        self.toast = Toast(self)

    def _wire(self) -> None:
        self.toolbar.newTransaction.connect(self.new_transaction)
        self.toolbar.newAccount.connect(self.new_account)
        self.toolbar.importRequested.connect(self.import_csv)
        self.toolbar.airbnbImportRequested.connect(self.import_airbnb)
        self.toolbar.bookingImportRequested.connect(self.import_booking)
        self.toolbar.banamexImportRequested.connect(self.import_banamex)
        self.toolbar.nubankImportRequested.connect(self.import_nubank)
        self.toolbar.mercadoPagoImportRequested.connect(
            self.import_mercadopago
        )
        self.toolbar.exportRequested.connect(self.export_csv)
        self.toolbar.manageAccounts.connect(self.focus_accounts)
        self.toolbar.payeesRequested.connect(self.show_payees)
        self.toolbar.categoriesRequested.connect(self.show_categories)
        self.toolbar.preferencesRequested.connect(self.open_preferences)
        self.toolbar.aboutRequested.connect(self.show_about)
        self.toolbar.helpRequested.connect(self.show_shortcuts)
        self.toolbar.refreshRequested.connect(self.refresh_all)
        self.toolbar.spendingFocus.connect(self.focus_spending)
        self.toolbar.cashflowFocus.connect(self.focus_cashflow)
        self.toolbar.reportsRequested.connect(self.open_reports)
        self.toolbar.budgetsRequested.connect(self.open_budgets)
        self.toolbar.visualsRequested.connect(self.open_visuals)
        self.toolbar.menuToggleRequested.connect(self.toggle_menu_bar)

        self.accounts_panel.accountSelected.connect(lambda _id: self._update_actions())
        self.accounts_panel.openRequested.connect(self.open_ledger)
        self.accounts_panel.addRequested.connect(self.new_account)
        self.accounts_panel.importRequested.connect(self.import_csv)
        self.accounts_panel.settingsRequested.connect(self.open_preferences)
        self.accounts_panel.editRequested.connect(self.edit_account)
        self.accounts_panel.deleteRequested.connect(self.delete_account)
        self.accounts_panel.reorderRequested.connect(self._reorder_account)
        self.accounts_panel.addTransactionRequested.connect(self._new_transaction_for_account)

        self.scheduled_panel.postRequested.connect(self.post_scheduled)
        self.scheduled_panel.skipRequested.connect(self.skip_scheduled)
        self.scheduled_panel.editPostRequested.connect(self.edit_and_post)
        self.scheduled_panel.openLedgerRequested.connect(self.open_ledger)
        self.scheduled_panel.settingsRequested.connect(self.open_preferences)
        self.scheduled_panel.selectionChanged.connect(lambda _id: self._update_actions())
        self.budgets_panel.changed.connect(self.refresh_all)
        self.budgets_panel.changed.connect(
            lambda: self._record_activity("Updated budgets")
        )

        self.donut_card.footer.periodChanged.connect(self._refresh_donut)
        self.donut_card.footer.modeChanged.connect(self._refresh_donut)
        self.donut_card.footer.refreshRequested.connect(self.refresh_all)
        self.donut.sliceActivated.connect(self._open_donut_slice)
        self.bar_card.footer.periodChanged.connect(self._refresh_bars)
        self.bar_card.footer.refreshRequested.connect(self.refresh_all)
        self.bars.monthActivated.connect(self._open_bar_month)

        self.act_toggle_accounts.toggled.connect(self.accounts_panel.setVisible)
        self.act_toggle_scheduled.toggled.connect(self.scheduled_panel.setVisible)
        self.act_toggle_budgets.toggled.connect(self.budgets_panel.setVisible)

    # ------------------------------------------------------------------- data
    def refresh_all(self) -> None:
        accounts = self.store.accounts()
        balances = self.store.balances()
        self.accounts_panel.set_data(accounts, balances)
        self._refresh_donut()
        self._refresh_bars()
        future_rows, remind_rows = self.store.strip_transactions()
        future_items = [self._strip_item(row, "future") for row in future_rows]
        remind_items = [self._strip_item(row, "remind") for row in remind_rows]
        self.scheduled_panel.set_data(
            self.store.scheduled_items(), accounts, future_items, remind_items
        )
        self.budgets_panel.reload()
        for ledger in list(self.ledgers.values()):
            try:
                ledger.reload()
            except RuntimeError:
                continue
        if self.reports_window is not None:
            try:
                self.reports_window.reload()
            except RuntimeError:
                self.reports_window = None
        if self.budget_window is not None:
            try:
                self.budget_window.reload()
            except RuntimeError:
                self.budget_window = None
        if self.utilities_window is not None:
            try:
                self.utilities_window.reload()
            except RuntimeError:
                self.utilities_window = None
        self._update_actions()

    @staticmethod
    def _strip_item(row, status: str) -> ScheduledItem:
        return ScheduledItem(
            id=row.id,
            account_id=row.account_id,
            account_name=row.account_name,
            next_date=row.date,
            payee=row.payee,
            category_id=row.category_id,
            category_name=row.category_name,
            category_color=row.category_color,
            amount=row.amount,
            memo=row.memo,
            status=status,
            kind=row.category_kind,
            source="ledger",
        )

    def open_selected_ledger(self) -> None:
        if self.accounts_panel.selected_id is not None:
            self.open_ledger(self.accounts_panel.selected_id)

    def open_reports(self) -> None:
        if self.reports_window is not None and self.reports_window.isVisible():
            self.reports_window.show()
            self.reports_window.raise_()
            self.reports_window.activateWindow()
            return
        self._record_activity("Opened reports window")
        window = ReportsWindow(self.store, self)
        self.reports_window = window
        window.destroyed.connect(lambda _obj=None: setattr(self, "reports_window", None))
        window.changed.connect(self.refresh_all)
        self.donut.categoryHovered.connect(window.hover_category)
        self.donut.categoryHoverCleared.connect(window.clear_category_hover)
        window.categoryHovered.connect(self.donut.set_external_hover)
        window.categoryHoverCleared.connect(self.donut.clear_external_hover)
        window.show()
        window.raise_()
        window.activateWindow()

    def open_budgets(self) -> None:
        if self.budget_window is not None and self.budget_window.isVisible():
            self.budget_window.show()
            self.budget_window.raise_()
            self.budget_window.activateWindow()
            return
        self._record_activity("Opened budgets window")
        window = BudgetWindow(self.store, self)
        self.budget_window = window
        window.destroyed.connect(lambda _obj=None: setattr(self, "budget_window", None))
        window.changed.connect(self.refresh_all)
        window.changed.connect(lambda: self._record_activity("Updated budgets"))
        window.show()
        window.raise_()
        window.activateWindow()

    def open_utilities(self) -> None:
        if self.utilities_window is not None and self.utilities_window.isVisible():
            self.utilities_window.show()
            self.utilities_window.raise_()
            self.utilities_window.activateWindow()
            return
        self._record_activity("Opened utilities window")
        window = UtilitiesWindow(self.store, self)
        self.utilities_window = window
        window.destroyed.connect(
            lambda _obj=None: setattr(self, "utilities_window", None)
        )
        window.changed.connect(self.refresh_all)
        window.changed.connect(
            lambda: self._record_activity("Updated utilities")
        )
        window.show()
        window.raise_()
        window.activateWindow()

    def open_ledger(self, account_id: int) -> None:
        existing = self.ledgers.get(account_id)
        if existing is not None and existing.isVisible():
            existing.show()
            existing.raise_()
            existing.activateWindow()
            existing.focus_table()
            return
        if self.store.account(account_id) is None:
            return
        account = self.store.account(account_id)
        self._record_activity(
            "Opened account ledger", account.name if account is not None else ""
        )
        ledger = LedgerWindow(
            self.store,
            account_id,
            self if ledger_window_mode() == "float" else None,
        )
        self.ledgers[account_id] = ledger
        ledger.changed.connect(self.refresh_all)
        ledger.activity.connect(self._record_activity)
        ledger.revealRequested.connect(self._reveal_transaction)
        ledger.recentImport.connect(self._set_recent_import_ids)
        ledger.set_recent_import_ids(self._recent_import_ids)
        ledger.destroyed.connect(
            lambda _obj=None, aid=account_id: self._ledger_closed(aid)
        )
        ledger.show()
        ledger.raise_()
        ledger.activateWindow()

    def _set_recent_import_ids(self, transaction_ids) -> None:
        self._recent_import_ids.clear()
        self._recent_import_ids.update(
            int(transaction_id) for transaction_id in transaction_ids
        )
        self._refresh_recent_import_marks()

    def handle_go_import(self, transaction_ids) -> None:
        ids = [int(transaction_id) for transaction_id in transaction_ids]
        if not ids:
            return
        self.store.session_go_ids.update(ids)
        self._record_activity(
            "Imported from LetoBank GO", f"{len(ids)} transaction(s)"
        )
        self.refresh_all()

    def handle_meter_readings(self, reading_ids) -> None:
        ids = [int(reading_id) for reading_id in reading_ids]
        if not ids:
            return
        self._record_activity(
            "Imported from LetoMeter", f"{len(ids)} reading(s)"
        )
        self.refresh_all()
        try:
            from .sound import play_transaction_sound

            play_transaction_sound()
        except Exception:
            pass

    def _refresh_recent_import_marks(self) -> None:
        for ledger in list(self.ledgers.values()):
            try:
                ledger.set_recent_import_ids(self._recent_import_ids)
            except RuntimeError:
                continue

    def _reveal_transaction(self, account_id: int, transaction_id: int) -> None:
        """Follow an edited transaction into another account ledger."""
        self.open_ledger(account_id)
        ledger = self.ledgers.get(account_id)
        if ledger is None:
            return
        ledger._select_ids([transaction_id])
        ledger._focus_table(select_first=False)

    def _donut_range(self, period: str) -> tuple[date, date]:
        today = date.today()
        if period == "This Month":
            return today.replace(day=1), today
        if period == "Last Month":
            first = today.replace(day=1)
            end = first - timedelta(days=1)
            return end.replace(day=1), end
        if period == "Last 3 Months":
            year, month = today.year, today.month - 2
            while month <= 0:
                month += 12
                year -= 1
            return date(year, month, 1), today
        if period == "This Year":
            return date(today.year, 1, 1), today
        return today - timedelta(days=29), today

    def _refresh_donut(self, _period: str | None = None) -> None:
        period = self.donut_card.period()
        income = self.donut_card.mode() == "Income"
        kind = "income" if income else "expense"
        start, end = self._donut_range(period)
        slices, total = self.store.category_slices(start, end, kind)
        self.donut.set_data(slices, total)
        self.donut.empty_text = (
            "No income in this period" if income else "No spending in this period"
        )
        self.donut_card.set_title(
            "Top 10 Income" if income else "Top 10 Spending"
        )
        self.donut_card.set_subtitle(money(total) if income else money(-total))

    def _refresh_bars(self, _period: str | None = None) -> None:
        period = self.bar_card.period()
        months = {"Last 12 Months": 12, "Last 6 Months": 6, "This Year": date.today().month}.get(
            period, 12
        )
        self.bars.set_data(self.store.monthly_cashflow(months))

    def _open_donut_slice(self, index: int) -> None:
        if not (0 <= index < len(self.donut.slices)):
            return
        name = self.donut.slices[index].name
        if name == "Other":
            self.show_toast("“Other” combines several categories")
            return
        kind = "income" if self.donut_card.mode() == "Income" else "expense"
        categories = self.store.categories()
        category = next(
            (
                item
                for item in categories
                if item.parent_id is None
                and item.kind == kind
                and item.name.casefold() == name.casefold()
            ),
            None,
        )
        if category is None:
            category = next(
                (
                    item
                    for item in categories
                    if item.full_name.casefold() == name.casefold()
                ),
                None,
            )
        if category is None:
            self.show_toast(f"Category not found: {name}")
            return
        start, end = self._donut_range(self.donut_card.period())
        dialog = CategoryTransactionsDialog(
            self.store, category, self, start=start, end=end
        )
        dialog.exec()
        if dialog.changed:
            self._record_activity("Edited transaction")
            self.refresh_all()

    def _open_bar_month(self, index: int) -> None:
        if not (0 <= index < len(self.bars.flows)):
            return
        flow = self.bars.flows[index]
        first = date(flow.year, flow.month, 1)
        if flow.month == 12:
            last = date(flow.year, 12, 31)
        else:
            last = date(flow.year, flow.month + 1, 1) - timedelta(days=1)
        self.open_reports()
        window = self.reports_window
        if window is not None:
            window.focus_period(first, last, mode="time")

    # ---------------------------------------------------------------- actions
    def new_transaction(self) -> None:
        self._open_transaction()

    def new_scheduled_transaction(self) -> None:
        self._open_transaction(scheduled=True)

    def _new_transaction_for_account(self, account_id: int) -> None:
        self._open_transaction(account_id=account_id)

    def _open_transaction(
        self,
        account_id: int | None = None,
        scheduled: bool = False,
    ) -> None:
        accounts = self.store.accounts()
        if not accounts:
            QMessageBox.information(
                self, "No accounts yet", "Create an account before adding a transaction."
            )
            return
        dialog = TransactionDialog(
            self.store,
            accounts,
            self.store.categories(),
            scheduled=scheduled,
            parent=self,
        )
        if account_id is not None:
            index = dialog.account_combo.findData(account_id)
            if index >= 0:
                dialog.account_combo.setCurrentIndex(index)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        draft = dialog.draft()
        if draft is None:
            return
        if scheduled:
            self.store.add_scheduled(draft)
            self._record_activity(
                "Scheduled transaction",
                f"{transaction_detail(draft.payee, draft.amount, draft.memo)} · {draft.date}",
            )
            self.show_toast(f"Scheduled {draft.payee} for {draft.date}")
            self.refresh_all()
            self.scheduled_panel.show_tab("Scheduled")
        else:
            if draft.transfer_account_id is not None:
                self.store.add_transfer(draft, draft.transfer_account_id)
                destination = self.store.account(draft.transfer_account_id)
                detail = transaction_detail(draft.payee, draft.amount, draft.memo)
                if destination is not None:
                    detail += f" → {destination.name}"
                self._record_activity("New transfer", detail)
                self.show_toast("Added transfer")
            else:
                self.store.add_transaction(draft)
                self._record_activity(
                    "New transaction",
                    transaction_detail(draft.payee, draft.amount, draft.memo),
                )
                self.show_toast(f"Added {draft.payee} · {money(draft.amount)}")
            self.refresh_all()
            when = date.fromisoformat(draft.date)
            if draft.remind:
                self.scheduled_panel.show_tab("Remind")
            elif when > date.today():
                self.scheduled_panel.show_tab("Future")
            else:
                self.scheduled_panel.show_tab("Scheduled")

    def new_account(self) -> None:
        dialog = AccountDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, kind, opening, duplicate_window, duplicate_days = (
            dialog.values()
        )
        account_id = self.store.add_account(
            name,
            kind,
            opening,
            duplicate_window,
            duplicate_days,
        )
        self._record_activity(
            "New account", f"{name} · {kind} · opening {money(opening)}"
        )
        self.refresh_all()
        self.show_toast(f"Added account {name}")
        if kind == "Loan":
            contract = LoanContractDialog(self.store, account_id, self)
            if contract.exec() == QDialog.DialogCode.Accepted:
                self._record_activity("Set up loan", name)
                self.refresh_all()
                self.show_toast(f"Loan {name} set up")

    def show_loans(self) -> None:
        dialog = LoansDialog(self.store, self)
        dialog.exec()
        if dialog.changed:
            self.refresh_all()
        if dialog.posted:
            self._record_activity("Posted loan payment")
            self.show_toast("Loan payment posted")
        elif dialog.changed:
            self._record_activity("Updated loans")

    def _notify_loan_alerts(self) -> None:
        if not self.isVisible():
            return
        alerts = self.store.loan_alerts(
            loan_alert_days(), include_overdue=loan_overdue_alerts()
        )
        if alerts:
            self.show_toast(
                f"{len(alerts)} loan alert(s) · Manage → Loans…"
            )

    def edit_selected_account(self) -> None:
        if self.accounts_panel.selected_id is not None:
            self.edit_account(self.accounts_panel.selected_id)

    def edit_account(self, account_id: int) -> None:
        account = self.store.account(account_id)
        if account is None:
            return
        dialog = AccountDialog(account, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, kind, opening, duplicate_window, duplicate_days = (
            dialog.values()
        )
        self.store.update_account(
            account_id,
            name,
            kind,
            opening,
            duplicate_window,
            duplicate_days,
        )
        self._record_activity("Edited account", name)
        self.refresh_all()
        self.show_toast(f"Saved {name}")

    def delete_selected_account(self) -> None:
        if self.accounts_panel.selected_id is not None:
            self.delete_account(self.accounts_panel.selected_id)

    def delete_account(self, account_id: int) -> None:
        account = self.store.account(account_id)
        if account is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete account?",
            f"Delete “{account.name}” and all of its transactions and schedules?\n\n"
            "This cannot be undone.",
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.delete_account(account_id)
        self._record_activity("Deleted account", account.name)
        self.refresh_all()
        self.show_toast(f"Deleted {account.name}")

    def _reorder_account(self, account_id: int, direction: int) -> None:
        account = self.store.account(account_id)
        self.store.move_account(account_id, direction)
        if account is not None:
            self._record_activity(
                "Moved account",
                f"{account.name} {'up' if direction < 0 else 'down'}",
            )
        self.refresh_all()

    def post_selected_schedule(self) -> None:
        if (
            self.scheduled_panel.selected_id is not None
            and self.scheduled_panel.selected_source == "scheduled"
        ):
            self.post_scheduled(self.scheduled_panel.selected_id)

    def post_scheduled(self, item_id: int) -> None:
        item = self.store.scheduled_item(item_id)
        if item is None:
            return
        self.store.post_scheduled(item_id)
        self._record_activity(
            "Posted scheduled transaction",
            transaction_detail(item.payee, item.amount, item.memo),
        )
        self.refresh_all()
        self.show_toast(f"Posted {item.payee} · {money(item.amount)}")

    def skip_scheduled(self, item_id: int) -> None:
        item = self.store.scheduled_item(item_id)
        if item is None:
            return
        answer = QMessageBox.question(
            self,
            "Skip this transaction?",
            f"Remove “{item.payee}” from the schedule without posting it?",
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.skip_scheduled(item_id)
        self._record_activity(
            "Skipped scheduled transaction",
            transaction_detail(item.payee, item.amount, item.memo),
        )
        self.refresh_all()
        self.show_toast(f"Skipped {item.payee}")

    def edit_and_post(self, item_id: int) -> None:
        item = self.store.scheduled_item(item_id)
        if item is None:
            return
        accounts = self.store.accounts()
        draft = TransactionDialogDraft.from_item(item)
        dialog = TransactionDialog(
            self.store,
            accounts,
            self.store.categories(),
            draft=draft,
            scheduled=False,
            title="Edit & Post",
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_draft = dialog.draft()
        if new_draft is None:
            return
        self.store.add_transaction(new_draft)
        self.store.skip_scheduled(item_id)
        self._record_activity(
            "Edited and posted scheduled transaction",
            transaction_detail(
                new_draft.payee, new_draft.amount, new_draft.memo
            ),
        )
        self.refresh_all()
        self.show_toast(f"Posted {new_draft.payee} · {money(new_draft.amount)}")

    def focus_accounts(self) -> None:
        if not self.accounts_panel.isVisible():
            self.act_toggle_accounts.setChecked(True)
            self.accounts_panel.setVisible(True)
        self.accounts_panel.focus_list()
        self.accounts_panel.flash()

    def _ledger_closed(self, account_id: int) -> None:
        if self._closing or account_id not in self.ledgers:
            return
        self.ledgers.pop(account_id, None)
        if not self.isVisible() or not self.accounts_panel.isVisible():
            return
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self.accounts_panel.focus_list)

    def focus_spending(self) -> None:
        self.donut_card.flash()
        self.donut_card.footer.combo.setFocus()

    def focus_cashflow(self) -> None:
        self.bar_card.flash()
        self.bar_card.footer.combo.setFocus()

    # ------------------------------------------------------------------ tools
    def open_preferences(self) -> None:
        dialog = PreferencesDialog(self.store, self)
        dialog.exec()
        if dialog.was_reset:
            self._record_activity("Restored demo data")
            self.refresh_all()
            self.show_toast("Demo data restored")
        if dialog.backed_up_path is not None:
            self._record_activity("Backed up setup", str(dialog.backed_up_path))
            self.show_toast(f"Backup saved: {dialog.backed_up_path.name}")
        if dialog.changed_date_format:
            self._record_activity("Changed date format", date_format_choice())
            set_date_format(date_format_choice())
            self.refresh_all()
            if self.reports_window is not None:
                self.reports_window.reload()
        if dialog.changed_theme:
            self._record_activity("Changed theme", theme_choice())
        if dialog.changed_strip_order:
            self._record_activity("Reordered transaction tabs")
        if dialog.changed_account_columns:
            self._record_activity("Changed account columns")
        if dialog.changed_ledger_window:
            self._record_activity(
                "Changed ledger window mode", ledger_window_mode()
            )
        if dialog.changed_sound:
            self._record_activity("Changed transaction edit sound")
        if (
            dialog.changed_theme
            or dialog.changed_strip_order
            or dialog.changed_account_columns
        ):
            self._rebuild_for_theme()

    def open_visuals(self) -> None:
        dialog = VisualsDialog(self, self.store)
        dialog.exec()
        if not dialog.changed:
            return
        family = font_family_choice() or "theme default"
        weights = font_weights_choice()
        detail = " / ".join(
            str(weights.get(role, default))
            for role, default in (
                ("body", 300),
                ("heading", 500),
                ("emphasis", 700),
            )
        )
        self._record_activity(
            "Changed visuals",
            f"{family} · {detail} · frames: {frame_color_settings()['mode']}",
        )
        set_font_override(font_family_choice() or None, weights)
        set_category_color_overrides(category_color_overrides())
        self._rebuild_for_theme()

    def _rebuild_for_theme(self) -> None:
        """Apply the saved theme and font by rebuilding with fresh styles."""
        from PySide6.QtWidgets import QApplication

        select_theme(theme_choice())
        app = QApplication.instance()
        if app is not None:
            apply_theme(app)
        geometry = self.geometry()
        maximized = self.isMaximized()
        self._keep_store = True
        replacement = MainWindow(self.store)
        replacement.setGeometry(geometry)
        app = QApplication.instance()
        if app is not None:
            app._contapy_main_window = replacement  # type: ignore[attr-defined]
        replacement.show()
        if maximized:
            replacement.showMaximized()
        replacement.raise_()
        replacement.activateWindow()
        self.close()

    def show_categories(self) -> None:
        dialog = CategoriesDialog(self.store, self)
        dialog.exec()
        if dialog.changed:
            self._record_activity("Updated categories")
            self.refresh_all()

    def show_templates(self) -> None:
        dialog = TemplatesDialog(self.store, self)
        dialog.exec()
        if dialog.changed:
            self._record_activity("Updated templates")

    def show_rules(self) -> None:
        dialog = RulesDialog(self.store, self)
        dialog.exec()
        if dialog.changed:
            self._record_activity("Updated assignment rules")
            self.refresh_all()

    def show_payees(self) -> None:
        dialog = PayeesDialog(self.store, self)
        dialog.exec()
        if dialog.changed:
            self._record_activity("Updated payees")
            self.refresh_all()

    def _show_connect_companion(
        self, companion: str, scheme: str
    ) -> None:
        server = getattr(self, "sync_server", None)
        if server is not None:
            url = server.url
            running = server.running
        else:
            url = f"http://{lan_ip()}:{sync_port()}"
            running = False
        ConnectPhoneDialog(
            url,
            sync_token(),
            running=running,
            companion=companion,
            scheme=scheme,
            parent=self,
        ).exec()

    def show_connect_phone(self) -> None:
        self._show_connect_companion("LetoBank GO", "letobankgo")

    def show_connect_letometer(self) -> None:
        self._show_connect_companion("LetoMeter", "letometer")

    def open_data_folder(self) -> None:
        self._record_activity("Opened data folder")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.path.parent)))

    # --------------------------------------------------------------- activity
    def _record_activity(self, action: str, detail: str = "") -> None:
        self.activity.record(action, detail)

    def _flush_activity(self, notify: bool = False) -> None:
        try:
            self.activity.flush()
        except OSError as exc:
            print(
                f"{APP_NAME}: activity history could not be written: {exc}",
                file=sys.stderr,
            )
            if notify:
                QMessageBox.warning(
                    self,
                    "Could not save activity history",
                    f"{APP_NAME} could not write:\n{self.activity.path}\n\n{exc}",
                )

    def view_activity_history(self) -> None:
        self._record_activity("Viewed activity history")
        self._flush_activity(notify=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.activity.path)))

    def save_activity_history_as(self) -> None:
        self._flush_activity(notify=True)
        path = save_file(
            self,
            "Save activity history",
            self.activity.path,
            "Markdown files (*.md);;All files (*)",
            default_suffix=".md",
            key="activity.save",
        )
        if path is None:
            return
        try:
            target = self.activity.save_as(path)
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Could not save activity history",
                f"{APP_NAME} could not save:\n{path}\n\n{exc}",
            )
            return
        self._record_activity("Saved activity history", target.name)
        self._flush_activity(notify=True)
        self.show_toast(f"Saved activity history to {target.name}")

    # --------------------------------------------------------------- databases
    def open_database(self) -> None:
        path = choose_file(
            self,
            "Open database",
            self.store.path.parent,
            "SQLite databases (*.db *.sqlite *.sqlite3);;All files (*)",
            key="database.open",
        )
        if path is not None:
            self.load_database(path)

    def save_database_as(self) -> None:
        path = save_file(
            self,
            "Save database as",
            self.store.path,
            "SQLite databases (*.db *.sqlite *.sqlite3);;All files (*)",
            default_suffix=".db",
            key="database.save",
        )
        if path is None:
            return
        target = path.expanduser()
        if not target.suffix:
            target = target.with_name(target.name + ".db")
        if target.resolve() == self.store.path.resolve():
            self.show_toast("That database is already open")
            return
        try:
            self.store.backup_to(target)
        except Exception as exc:  # pragma: no cover - surfaced to the user
            QMessageBox.warning(
                self,
                "Could not save database",
                f"{APP_NAME} could not save:\n{target}\n\n{exc}",
            )
            return
        # Continue on the copy so future edits land in the new location. The
        # original file is left untouched as a safety copy.
        if self.load_database(target):
            self._record_activity("Saved database as", target.name)

    def load_database(self, path: str | Path) -> bool:
        """Switch to the database at ``path`` and remember it for next launch."""
        target = Path(path).expanduser()
        if target.resolve() == self.store.path.resolve():
            self.show_toast("That database is already open")
            return False
        try:
            store = DataStore(target)
        except Exception as exc:  # pragma: no cover - surfaced to the user
            QMessageBox.warning(
                self,
                "Could not open database",
                f"{APP_NAME} could not open:\n{target}\n\n{exc}",
            )
            return False

        # Close ledgers and reports tied to the old store before swapping.
        self._closing = True
        try:
            if self.reports_window is not None:
                try:
                    self.reports_window.close()
                except RuntimeError:
                    pass
                self.reports_window = None
            if self.budget_window is not None:
                try:
                    self.budget_window.close()
                except RuntimeError:
                    pass
                self.budget_window = None
            for ledger in list(self.ledgers.values()):
                try:
                    ledger.close()
                except RuntimeError:
                    pass
            self.ledgers.clear()
        finally:
            self._closing = False
        old_store = self.store
        self._record_activity("Closed database", old_store.path.name)
        self._flush_activity()
        self.store = store
        self._recent_import_ids.clear()
        self.budgets_panel.store = store
        self.budgets_panel.month = store.current_budget_period()
        old_store.close()
        self.activity = ActivityLog(activity_log_path(store.path))
        self.activity.record("Opened database", target.name)
        self._flush_activity()

        try:
            if not is_temporary_database(target):
                remember_database(target)
            else:
                self.show_toast(
                    "Temporary database: this path will not be remembered"
                )
        except OSError:
            # The switch still works even if the config folder is read-only.
            pass
        self._update_window_title()
        self.refresh_all()
        self.show_toast(f"Opened {target.name}")
        self._daily_backup()
        self._daily_config_backup()
        return True

    def _update_window_title(self) -> None:
        self.setWindowTitle(f"{APP_NAME} — {self.store.path.name}")

    def _periodic_backup(self) -> None:
        self._daily_backup(notify=True)
        self._daily_config_backup(notify=True)

    def _daily_backup(self, notify: bool = False) -> None:
        try:
            created = self.store.ensure_daily_backup()
        except Exception as exc:  # pragma: no cover - filesystem problems
            print(f"{APP_NAME}: daily backup failed: {exc}", file=sys.stderr)
            if notify:
                self.show_toast("Daily backup failed")
            return
        if created is not None and notify:
            self.show_toast(f"Daily backup: {created.name}")

    def _daily_config_backup(self, notify: bool = False) -> None:
        folder = config_backup_dir()
        if folder is None:
            return
        try:
            created = backup_config(folder)
        except Exception as exc:  # pragma: no cover - filesystem problems
            print(
                f"{APP_NAME}: config backup failed: {exc}",
                file=sys.stderr,
            )
            if notify:
                self.show_toast("Config backup failed")
            return
        if created is not None and notify:
            self.show_toast(f"Config backup: {created.name}")

    def _config_backup_needed(self) -> bool:
        if os.environ.get("LETOBANK_NO_BACKUP_PROMPT"):
            return False
        if "offscreen" in os.environ.get("QT_QPA_PLATFORM", ""):
            return False
        folder = config_backup_dir()
        if folder is None:
            return True
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return True
        return not folder.is_dir()

    def _confirm_config_backup(self) -> bool:
        if not self._config_backup_needed():
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Config backup folder not set")
        box.setText("LetoBank is not backing up config.json yet.")
        box.setInformativeText(
            "A daily copy of config.json keeps your theme, preferences and "
            "sync token safe. Choose a folder now, or close LetoBank "
            "without a config backup. This reminder appears every time you "
            "close LetoBank until a folder is set."
        )
        choose = box.addButton(
            "Choose folder…", QMessageBox.ButtonRole.AcceptRole
        )
        close = box.addButton(
            "Close without backup", QMessageBox.ButtonRole.DestructiveRole
        )
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(choose)
        box.exec()
        if box.clickedButton() is choose:
            start = config_backup_dir() or Path.home()
            folder = choose_directory(
                self,
                "Choose config backup folder",
                start,
                key="settings.config_backup",
            )
            if folder is None:
                return False
            try:
                remember_config_backup_dir(folder)
            except OSError as exc:
                QMessageBox.critical(
                    self,
                    "Config backup folder",
                    f"LetoBank could not save the folder setting:\n{exc}",
                )
                return False
            self._daily_config_backup(notify=True)
            return True
        return box.clickedButton() is close

    def show_import_menu(self) -> None:
        self.import_menu.popup(QCursor.pos())

    def import_csv(self) -> None:
        paths = choose_files(
            self,
            "Import transactions — select one or more CSV files",
            Path.home(),
            "CSV files (*.csv);;All files (*)",
            key="import.csv",
        )
        if not paths:
            return
        self._import_csv_documents(paths)

    def _documents_label(self, documents: list[Path], provider: str) -> str:
        if len(documents) == 1:
            return documents[0].name
        if len(documents) <= 3:
            return " + ".join(document.name for document in documents)
        return f"{len(documents)} {provider} documents"

    def _import_csv_documents(self, documents: list[Path]) -> None:
        if not documents:
            return
        if len(documents) == 1:
            self._import_csv_path(
                documents[0],
                source_name=documents[0].name,
                source="CSV",
                documents=documents,
            )
            return
        with tempfile.TemporaryDirectory(prefix="contapy-import-") as folder:
            target = Path(folder) / "combined.csv"
            try:
                combine_csv_documents(documents, target)
            except Exception as exc:
                QMessageBox.warning(self, "Import failed", str(exc))
                return
            self._import_csv_path(
                target,
                note=f"{len(documents)} CSV documents",
                source_name=self._documents_label(documents, "CSV"),
                documents=documents,
                source="CSV",
            )

    def _import_transformed_documents(
        self,
        converted: list[Path],
        *,
        folder: Path,
        note: str,
        source_name: str,
        source: str,
        documents: list[Path],
        credit_card_statement: bool = False,
    ) -> None:
        if len(converted) == 1:
            self._import_csv_path(
                converted[0],
                note=note,
                source_name=source_name,
                source=source,
                documents=documents,
                credit_card_statement=credit_card_statement,
            )
            return
        target = folder / "combined.csv"
        try:
            combine_csv_documents(converted, target)
        except Exception as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        self._import_csv_path(
            target,
            note=note,
            source_name=source_name,
            source=source,
            documents=documents,
            credit_card_statement=credit_card_statement,
        )

    def import_airbnb(self) -> None:
        documents = choose_files(
            self,
            "Import from Airbnb — select one or more exports",
            Path.home(),
            "Airbnb exports (*.csv);;All files (*)",
            key="import.airbnb",
        )
        if not documents:
            return
        with tempfile.TemporaryDirectory(prefix="contapy-airbnb-") as folder:
            root = Path(folder)
            converted: list[Path] = []
            written = 0
            excluded = 0
            for index, source in enumerate(documents):
                target = root / f"{index}_{source.stem}_airbnb.csv"
                try:
                    count, dropped = transform_airbnb(source, target)
                except Exception as exc:  # pragma: no cover - shown to user
                    QMessageBox.warning(
                        self,
                        "Airbnb import failed",
                        f"{source.name}\n\n{exc}",
                    )
                    return
                written += count
                excluded += dropped
                converted.append(target)
            note = f"{written} transaction row(s)"
            if excluded:
                note += f" · {excluded} payout(s) excluded"
            self._import_transformed_documents(
                converted,
                folder=root,
                note=note,
                source_name=self._documents_label(documents, "Airbnb"),
                source="Airbnb",
                documents=documents,
            )

    def import_booking(self) -> None:
        booking_source = choose_file(
            self,
            "Import from Booking — payouts",
            Path.home(),
            "Booking exports (*.csv);;All files (*)",
            key="import.booking.payouts",
        )
        if booking_source is None:
            return
        sabee_source = choose_file(
            self,
            "Import from Booking — Sabee reservations",
            Path.home(),
            "Sabee exports (*.csv);;All files (*)",
            key="import.booking.sabee",
        )
        if sabee_source is None:
            return
        with tempfile.TemporaryDirectory(prefix="contapy-booking-") as folder:
            target = Path(folder) / f"{booking_source.stem}_booking.csv"
            try:
                written, rooms_missing = transform_booking(
                    booking_source, sabee_source, target
                )
            except Exception as exc:  # pragma: no cover - surfaced to the user
                QMessageBox.warning(self, "Booking import failed", str(exc))
                return
            parts = [f"{written} amount row(s)"]
            if rooms_missing:
                parts.append(f"{rooms_missing} reservation(s) without a room")
            self._import_csv_path(
                target,
                note=" · ".join(parts),
                source_name=f"{booking_source.name} + {sabee_source.name}",
                source="Booking",
            )

    def import_banamex(self) -> None:
        documents = choose_files(
            self,
            "Import from Banamex — select one or more statements",
            Path.home(),
            "Banamex statements (*.html *.htm);;All files (*)",
            key="import.banamex",
        )
        if not documents:
            return
        with tempfile.TemporaryDirectory(prefix="contapy-banamex-") as folder:
            root = Path(folder)
            converted: list[Path] = []
            skipped = 0
            years: set[int] = set()
            for index, source in enumerate(documents):
                target = root / f"{index}_{source.stem}_banamex.csv"
                try:
                    _written, dropped, year = transform_banamex(source, target)
                except Exception as exc:  # pragma: no cover - shown to user
                    QMessageBox.warning(
                        self,
                        "Banamex import failed",
                        f"{source.name}\n\n{exc}",
                    )
                    return
                skipped += dropped
                years.add(year)
                converted.append(target)
            if years:
                noun = "statements" if len(years) > 1 else "statement"
                parts = [
                    f"{', '.join(str(year) for year in sorted(years))} {noun}"
                ]
            else:
                parts = [f"{len(documents)} statement(s)"]
            if skipped:
                parts.append(f"{skipped} unreadable row(s) ignored")
            self._import_transformed_documents(
                converted,
                folder=root,
                note=" · ".join(parts),
                source_name=self._documents_label(documents, "Banamex"),
                source="Banamex",
                documents=documents,
            )

    def import_nubank(self) -> None:
        documents = choose_files(
            self,
            "Import from Nubank — select one or more credit-card statements",
            Path.home(),
            "Nubank statements (*.pdf);;All files (*)",
            key="import.nubank",
        )
        if not documents:
            return
        with tempfile.TemporaryDirectory(prefix="contapy-nubank-") as folder:
            root = Path(folder)
            converted: list[Path] = []
            periods: list[str] = []
            cards: set[str] = set()
            mismatched: list[str] = []
            row_count = 0
            for index, source in enumerate(documents):
                target = root / f"{index}_{source.stem}_nubank.csv"
                try:
                    statement = transform_nubank(source, target)
                except Exception as exc:  # pragma: no cover - shown to user
                    QMessageBox.warning(
                        self,
                        "Nubank import failed",
                        f"{source.name}\n\n{exc}",
                    )
                    return
                converted.append(target)
                row_count += len(statement.transactions)
                if statement.period:
                    periods.append(statement.period)
                if statement.card_last4:
                    cards.add(statement.card_last4)
                if statement.totals_match is False:
                    mismatched.append(
                        f"{source.name}: transactions total "
                        f"{statement.net:.2f}, statement total "
                        f"{statement.expected_net:.2f}"
                    )
            if mismatched:
                QMessageBox.warning(
                    self,
                    "Nubank totals differ",
                    "The parsed transactions do not match the statement "
                    "totals. Review the preview before importing.\n\n"
                    + "\n".join(mismatched),
                )
            parts = [f"{row_count} credit-card transaction row(s)"]
            if periods:
                parts.append(" · ".join(dict.fromkeys(periods)))
            if cards:
                parts.append(
                    "card " + ", ".join("•" + card for card in sorted(cards))
                )
            if mismatched:
                parts.append("totals differ")
            self._import_transformed_documents(
                converted,
                folder=root,
                note=" · ".join(parts),
                source_name=self._documents_label(documents, "Nubank"),
                source="Nubank",
                documents=documents,
                credit_card_statement=True,
            )

    def import_mercadopago(self) -> None:
        documents = choose_files(
            self,
            "Import from Mercado Pago — select one or more files",
            Path.home(),
            "Mercado Pago files (*.pdf *.csv *.html *.htm);;"
            "PDF statements (*.pdf);;CSV exports (*.csv);;"
            "Actividad HTML (*.html *.htm);;All files (*)",
            key="import.mercadopago",
        )
        if not documents:
            return
        with tempfile.TemporaryDirectory(prefix="contapy-mercadopago-") as folder:
            root = Path(folder)
            converted: list[Path] = []
            skipped_files: list[str] = []
            pdf_count = 0
            csv_count = 0
            html_count = 0
            standard_count = 0
            skipped = 0
            years: set[int] = set()
            csv_written = 0
            csv_total = Decimal("0")
            csv_settled = Decimal("0")
            html_written = 0

            for index, source in enumerate(documents):
                target = root / f"{index}_{source.stem}_mercadopago.csv"
                try:
                    if source.suffix.lower() == ".csv":
                        csv_count += 1
                        if not is_mercadopago_csv_export(source):
                            # Already in the standard import format, for
                            # example the standalone transform output.
                            standard_count += 1
                            converted.append(source)
                            continue
                        written, dropped, total, settled = (
                            transform_mercadopago_csv(source, target)
                        )
                        csv_written += written
                        skipped += dropped
                        csv_total += total
                        csv_settled += settled
                        converted.append(target)
                    elif source.suffix.lower() in (".html", ".htm"):
                        written, dropped, year = transform_mercadopago_html(
                            source, target
                        )
                        html_count += 1
                        html_written += written
                        skipped += dropped
                        years.add(year)
                        converted.append(target)
                    else:
                        _written, dropped, year = transform_mercadopago(
                            source, target
                        )
                        pdf_count += 1
                        skipped += dropped
                        years.add(year)
                        converted.append(target)
                except ValueError as exc:
                    if (
                        source.suffix.lower() == ".pdf"
                        and "No transactions were found" in str(exc)
                    ):
                        skipped_files.append(source.name)
                        continue
                    QMessageBox.warning(
                        self,
                        "Mercado Pago import failed",
                        f"{source.name}\n\n{exc}",
                    )
                    return
                except Exception as exc:  # pragma: no cover - shown to user
                    QMessageBox.warning(
                        self,
                        "Mercado Pago import failed",
                        f"{source.name}\n\n{exc}",
                    )
                    return

            if not converted:
                QMessageBox.warning(
                    self,
                    "Mercado Pago import",
                    "No Mercado Pago transactions were found in:\n\n"
                    + "\n".join(skipped_files or [doc.name for doc in documents]),
                )
                return
            if skipped_files:
                QMessageBox.information(
                    self,
                    "Mercado Pago import",
                    "Skipped files that do not contain Mercado Pago "
                    "transactions:\n\n" + "\n".join(skipped_files),
                )

            if len(documents) == 1:
                if pdf_count:
                    parts = [f"{next(iter(years))} statement"]
                elif html_count:
                    parts = [
                        f"Mercado Pago HTML · {html_written} row(s)"
                    ]
                    if years:
                        parts.append(f"year {next(iter(years))}")
                elif standard_count:
                    parts = ["Mercado Pago CSV"]
                else:
                    parts = [f"Mercado Pago CSV · {csv_written} row(s)"]
                    parts.append(f"net {csv_total:.2f}")
                    if csv_total != csv_settled:
                        parts.append(f"settlement {csv_settled:.2f} differs")
            else:
                parts = []
                if pdf_count:
                    noun = "statements" if pdf_count > 1 else "statement"
                    parts.append(f"{pdf_count} PDF {noun}")
                if html_count:
                    noun = "documents" if html_count > 1 else "document"
                    parts.append(f"{html_count} HTML {noun}")
                if csv_count:
                    noun = "documents" if csv_count > 1 else "document"
                    parts.append(f"{csv_count} CSV {noun}")
                if years:
                    parts.append(
                        "years " + ", ".join(str(year) for year in sorted(years))
                    )
                if csv_count and csv_total != csv_settled:
                    parts.append(
                        f"net {csv_total:.2f} · settlement {csv_settled:.2f}"
                    )
            if skipped:
                if pdf_count and not csv_count and not html_count:
                    parts.append(f"{skipped} unreadable row(s) ignored")
                elif csv_count and not pdf_count and not html_count:
                    parts.append(f"{skipped} invalid row(s) ignored")
                else:
                    parts.append(f"{skipped} row(s) ignored")
            if skipped_files:
                parts.append(f"{len(skipped_files)} file(s) skipped")

            self._import_transformed_documents(
                converted,
                folder=root,
                note=" · ".join(parts),
                source_name=self._documents_label(documents, "Mercado Pago"),
                source="Mercado Pago",
                documents=documents,
                # HTML Actividad amounts already carry the spending/income
                # signs LetoBank stores; PDF/CSV statements use statement
                # signs that credit-card accounts need inverted.
                credit_card_statement=(html_count == 0),
            )

    def _import_csv_path(
        self,
        path: Path,
        note: str = "",
        source_name: str | None = None,
        source: str = "",
        documents: list[Path] | None = None,
        credit_card_statement: bool = False,
    ) -> None:
        options: dict[str, object] = {}
        if source_name is not None:
            options["display_name"] = source_name
        if documents is not None:
            options["source_paths"] = documents
        if credit_card_statement:
            options["credit_card_statement"] = True
        if source:
            options["source"] = source
        try:
            dialog = CsvImportDialog(
                self.store,
                self.store.accounts(),
                path,
                self.accounts_panel.selected_id,
                self,
                **options,
            )
        except Exception as exc:  # pragma: no cover - surfaced to the user
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        display_name = source_name or path.name
        try:
            backup_path = self.store.backup_before_import(display_name)
        except Exception as exc:  # pragma: no cover - surfaced to the user
            QMessageBox.critical(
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
                invert_credit_card=getattr(
                    dialog, "invert_credit_card", lambda: False
                )(),
                source=source,
            )
        except Exception as exc:  # pragma: no cover - surfaced to the user
            QMessageBox.warning(
                self,
                "Import failed",
                f"{exc}\n\nA full backup from before the import is here:\n"
                f"{backup_path}",
            )
            return

        new_ids = self.store.transaction_ids_after(max_before)
        if new_ids:
            self.store.record_last_import(
                display_name,
                new_ids,
                backup_path=backup_path,
                added=added,
                skipped=skipped,
                duplicates=duplicates,
            )
        else:
            self.store.clear_last_import()

        self.refresh_all()
        self._set_recent_import_ids(new_ids)
        detail = f"{added} imported"
        if duplicates:
            detail += f", {duplicates} duplicate(s) skipped"
        if skipped:
            detail += f", {skipped} unreadable"
        if note:
            detail += f", {note}"
        self._record_activity(
            "Imported transactions",
            f"{detail} · {display_name} · backup: {backup_path.name}",
        )
        self.show_toast(f"Import: {detail}")
        if skipped or duplicates:
            QMessageBox.information(
                self,
                "Import finished",
                f"Imported {added} transactions."
                + (f"\nSkipped {duplicates} duplicate(s)." if duplicates else "")
                + (
                    f"\nSkipped {skipped} row(s) that could not be parsed."
                    if skipped
                    else ""
                )
                + f"\n\nPre-import backup:\n{backup_path}",
            )

    def revert_last_import(self) -> None:
        record = self.store.last_import()
        if record is None:
            QMessageBox.information(
                self, "Revert import", "There is no import to revert."
            )
            return
        ids = record.get("ids", [])
        display_name = Path(str(record.get("path", ""))).name
        if not display_name:
            display_name = "the last import"
        backup = str(record.get("backup", ""))
        message = (
            f"Revert the import of “{display_name}”?\n\n"
            f"This deletes {len(ids)} transaction(s) created by that import, "
            "including any edits made to them since."
        )
        if backup:
            message += f"\n\nPre-import backup:\n{backup}"
        message += (
            "\n\nA fresh full backup will be written before anything is "
            "deleted."
        )
        answer = QMessageBox.question(
            self,
            "Revert last import",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            revert_backup = self.store.backup_before_import("before-revert")
        except Exception as exc:  # pragma: no cover - surfaced to the user
            QMessageBox.warning(
                self,
                "Revert cancelled",
                "The revert was not started because the safety backup could "
                f"not be written.\n\n{exc}",
            )
            return
        try:
            removed = self.store.revert_last_import()
        except Exception as exc:  # pragma: no cover - surfaced to the user
            QMessageBox.warning(self, "Revert failed", str(exc))
            return
        self._record_activity(
            "Reverted import",
            f"{removed} transaction(s) · {display_name} · "
            f"backup: {revert_backup.name}",
        )
        self.refresh_all()
        self._set_recent_import_ids([])
        self.show_toast(
            f"Reverted import: {removed} transaction(s) removed · "
            "safety backup saved"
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
        self._record_activity(
            "Exported transactions", f"{count} · {Path(path).name}"
        )
        self.show_toast(f"Exported {count} transactions")

    def show_knowledge(self) -> None:
        KnowledgeBaseDialog(self).exec()

    def show_shortcuts(self) -> None:
        ShortcutsDialog(self).exec()

    def show_about(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(f"About {APP_NAME}")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(about_text())
        box.exec()

    # ------------------------------------------------------------------ state
    def _update_actions(self) -> None:
        has_account = self.accounts_panel.selected_id is not None
        has_schedule = (
            self.scheduled_panel.selected_id is not None
            and self.scheduled_panel.selected_source == "scheduled"
        )
        for action in (self.act_edit_account, self.act_delete_account):
            action.setEnabled(has_account)
        self.act_open_ledger.setEnabled(has_account)
        self.act_post.setEnabled(has_schedule)
        self.act_revert_import.setEnabled(self.store.last_import() is not None)

    def show_toast(self, text: str) -> None:
        self.toast.show_message(text)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if not self._initial_focus_done:
            self._initial_focus_done = True
            QTimer.singleShot(0, self.accounts_panel.focus_list)
        if not self._charts_default_applied:
            self._charts_default_applied = True
            QTimer.singleShot(0, self._apply_default_chart_widths)

    def _apply_default_chart_widths(self) -> None:
        """Give Top Spending its minimum usable width, the rest to revenue."""
        total = self.charts_split.width()
        if total <= 0 or self.bar_card.isHidden():
            return
        donut = min(self.donut_card.preferred_width(), total)
        remaining = max(1, total - donut - self.charts_split.handleWidth())
        self.charts_split.setSizes([donut, remaining])

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_charts_timer"):
            self._charts_timer.start(0)

    def _sync_chart_visibility(self) -> None:
        """Hide Spending & Revenue when the charts row gets too narrow."""
        split = getattr(self, "charts_split", None)
        card = getattr(self, "bar_card", None)
        if split is None or card is None:
            return
        should_show = self.width() >= self.CHART_BAR_MIN_WIDTH
        if should_show and card.isHidden():
            card.show()
            self._apply_default_chart_widths()
        elif not should_show and not card.isHidden():
            card.hide()

    def closeEvent(self, event):  # noqa: N802
        if not self._confirm_config_backup():
            event.ignore()
            return
        self._closing = True
        self._record_activity("Application closed")
        self._flush_activity()
        self._daily_backup()
        self._daily_config_backup()
        if self.reports_window is not None:
            try:
                self.reports_window.close()
            except RuntimeError:
                pass
            self.reports_window = None
        if self.budget_window is not None:
            try:
                self.budget_window.close()
            except RuntimeError:
                pass
            self.budget_window = None
        for ledger in list(self.ledgers.values()):
            try:
                ledger.close()
            except RuntimeError:
                pass
        self.ledgers.clear()
        if not self._keep_store:
            self.store.close()
        super().closeEvent(event)


class TransactionDialogDraft:
    """Adapter that turns a scheduled row into a dialog draft."""

    @staticmethod
    def from_item(item: ScheduledItem):
        from .models import TransactionDraft

        return TransactionDraft(
            date=item.next_date,
            account_id=item.account_id,
            payee=item.payee,
            category_id=item.category_id,
            amount=item.amount,
            memo=item.memo,
            cleared=True,
            scheduled=False,
        )
