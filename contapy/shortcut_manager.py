"""Application-wide Ctrl+K shortcuts and ? knowledge base search."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

from .widgets.dialogs import KnowledgeBaseDialog, ShortcutsDialog

_TEXT_INPUTS = (
    QLineEdit,
    QTextEdit,
    QPlainTextEdit,
    QAbstractSpinBox,
)


def is_help_key_event(event) -> bool:
    """Whether a key event is the global ?/Shift+/ knowledge-base shortcut."""
    if event.type() != QEvent.Type.KeyPress:
        return False
    if getattr(event, "isAutoRepeat", lambda: False)():
        return False
    key = event.key()
    modifiers = event.modifiers()
    if key == Qt.Key.Key_Question and modifiers in (
        Qt.KeyboardModifier.NoModifier,
        Qt.KeyboardModifier.ShiftModifier,
    ):
        return True
    return (
        key == Qt.Key.Key_Slash
        and modifiers == Qt.KeyboardModifier.ShiftModifier
    )


def is_text_input(widget: object) -> bool:
    """Whether the focused widget should receive ? as typed text instead."""
    current = widget if isinstance(widget, QWidget) else None
    while current is not None:
        if isinstance(current, _TEXT_INPUTS):
            return True
        if isinstance(current, QComboBox) and current.isEditable():
            return True
        current = current.parentWidget()
    return False


class ShortcutManager(QObject):
    """Open the shortcut list with Ctrl+K or docs search with ? anywhere."""

    def __init__(self, app: QApplication):
        super().__init__(app)
        self.app = app
        self._dialog: ShortcutsDialog | None = None
        self._knowledge_dialog: KnowledgeBaseDialog | None = None
        app.installEventFilter(self)

    def eventFilter(self, obj, event):  # noqa: N802
        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_K
            and event.modifiers() == Qt.KeyboardModifier.ControlModifier
        ):
            self.show_shortcuts()
            event.accept()
            return True
        if is_help_key_event(event):
            target = obj if isinstance(obj, QWidget) else None
            if is_text_input(target):
                return False
            self.show_knowledge()
            event.accept()
            return True
        return super().eventFilter(obj, event)

    def show_shortcuts(self) -> None:
        active = self.app.activeModalWidget()
        if isinstance(active, ShortcutsDialog):
            active.raise_()
            active.activateWindow()
            return
        if self._dialog is not None and self._dialog.isVisible():
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        parent = active if active is not None else self.app.activeWindow()
        dialog = ShortcutsDialog(parent)
        self._dialog = dialog
        dialog.finished.connect(
            lambda _result, current=dialog: self._clear(current)
        )
        dialog.open()

    def show_knowledge(self) -> None:
        active = self.app.activeModalWidget()
        if isinstance(active, KnowledgeBaseDialog):
            active.raise_()
            active.activateWindow()
            active.search_edit.setFocus()
            active.search_edit.selectAll()
            return
        if (
            self._knowledge_dialog is not None
            and self._knowledge_dialog.isVisible()
        ):
            self._knowledge_dialog.raise_()
            self._knowledge_dialog.activateWindow()
            self._knowledge_dialog.search_edit.setFocus()
            self._knowledge_dialog.search_edit.selectAll()
            return
        parent = active if active is not None else self.app.activeWindow()
        dialog = KnowledgeBaseDialog(parent)
        self._knowledge_dialog = dialog
        dialog.finished.connect(
            lambda _result, current=dialog: self._clear_knowledge(current)
        )
        dialog.open()

    def _clear(self, dialog: ShortcutsDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None

    def _clear_knowledge(self, dialog: KnowledgeBaseDialog) -> None:
        if self._knowledge_dialog is dialog:
            self._knowledge_dialog = None


def install_shortcut_manager(app: QApplication) -> ShortcutManager:
    """Install the global shortcut handler once and keep it alive on the app."""
    manager = getattr(app, "_letobank_shortcut_manager", None)
    if manager is None:
        manager = ShortcutManager(app)
        app._letobank_shortcut_manager = manager
    return manager
