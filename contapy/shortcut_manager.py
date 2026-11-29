"""Application-wide Ctrl+K shortcut list, including inside modal dialogs."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication

from .widgets.dialogs import ShortcutsDialog


class ShortcutManager(QObject):
    """Open the shortcut list from any window or dialog with Ctrl+K."""

    def __init__(self, app: QApplication):
        super().__init__(app)
        self.app = app
        self._dialog: ShortcutsDialog | None = None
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

    def _clear(self, dialog: ShortcutsDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None


def install_shortcut_manager(app: QApplication) -> ShortcutManager:
    """Install the Ctrl+K handler once and keep it alive on the app."""
    manager = getattr(app, "_letobank_shortcut_manager", None)
    if manager is None:
        manager = ShortcutManager(app)
        app._letobank_shortcut_manager = manager
    return manager
