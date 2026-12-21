"""Prevent accidental value changes from wheel scrolling over input controls.

Combo boxes, spin boxes and date/time edits normally change their value when
the mouse wheel passes over them while closed.  In scrollable forms that can
silently change account, category or payment values.  This application-wide
event filter swallows those wheel events on the control and forwards the same
scroll to the nearest enclosing scroll area instead.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDateEdit,
    QDateTimeEdit,
    QLineEdit,
    QWidget,
)

GUARDED_TYPES = (QComboBox, QAbstractSpinBox)


class WheelGuard(QObject):
    """Ignore closed-control wheel changes and keep scrolling the form."""

    def __init__(self, app: QApplication):
        super().__init__(app)
        self.app = app
        self._forwarding = False
        app.installEventFilter(self)
        for widget in app.allWidgets():
            self._enforce_focus(widget)

    @staticmethod
    def _is_guarded(widget: QObject) -> bool:
        return isinstance(widget, GUARDED_TYPES)

    @staticmethod
    def _enforce_focus(widget: object) -> None:
        if not isinstance(widget, QWidget):
            return
        if (
            isinstance(widget, GUARDED_TYPES)
            and widget.focusPolicy() == Qt.FocusPolicy.WheelFocus
        ):
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @classmethod
    def _guard_target(cls, obj) -> QWidget | None:
        if isinstance(obj, GUARDED_TYPES):
            return obj
        # Editable combos, spin boxes and date edits use an internal line edit
        # that can receive the wheel event before its parent control.
        if isinstance(obj, QLineEdit):
            parent = obj.parentWidget()
            if isinstance(parent, GUARDED_TYPES):
                return parent
        return None

    @staticmethod
    def _enclosing_scroll_area(widget: QWidget) -> QAbstractScrollArea | None:
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, QAbstractScrollArea):
                return parent
            parent = parent.parentWidget()
        return None

    @staticmethod
    def _popup_is_open(widget: QWidget) -> bool:
        if isinstance(widget, QComboBox):
            try:
                view = widget.view()
                return bool(view is not None and view.isVisible())
            except RuntimeError:
                return False
        if isinstance(widget, (QDateEdit, QDateTimeEdit)):
            try:
                calendar = widget.calendarWidget()
                return bool(calendar is not None and calendar.isVisible())
            except (AttributeError, RuntimeError):
                return False
        return False

    def _forward_wheel(self, receiver: QWidget, event: QWheelEvent) -> bool:
        global_pos = event.globalPosition()
        local = QPointF(
            receiver.mapFromGlobal(global_pos.toPoint())
        )
        angle = event.angleDelta()
        pixel = event.pixelDelta()
        if angle.isNull() and not pixel.isNull():
            # QAbstractScrollArea consumes angleDelta; keep touchpad-only
            # pixel deltas scrollable by supplying an equivalent angle.
            angle = QPoint(pixel)
        clone = QWheelEvent(
            local,
            global_pos,
            pixel,
            angle,
            event.buttons(),
            event.modifiers(),
            event.phase(),
            event.inverted(),
            event.source(),
        )
        self._forwarding = True
        try:
            QApplication.sendEvent(receiver, clone)
        finally:
            self._forwarding = False
        return True

    def eventFilter(self, obj, event):  # noqa: N802
        event_type = event.type()
        if event_type in (
            QEvent.Type.ChildAdded,
            QEvent.Type.ChildPolished,
            QEvent.Type.Polish,
            QEvent.Type.Show,
        ):
            if event_type in (
                QEvent.Type.ChildAdded,
                QEvent.Type.ChildPolished,
            ):
                try:
                    child = event.child()
                except (AttributeError, RuntimeError):
                    child = None
                self._enforce_focus(child)
            else:
                self._enforce_focus(obj)
            return False
        if event_type != QEvent.Type.Wheel or self._forwarding:
            return False
        target = self._guard_target(obj)
        if target is None:
            return False
        self._enforce_focus(target)
        if self._popup_is_open(target):
            # The open popup list handles its own wheel scrolling.
            return False
        area = self._enclosing_scroll_area(target)
        if area is not None:
            self._forward_wheel(area.viewport(), event)
        event.ignore()
        return True


def install_wheel_guard(app: QApplication) -> WheelGuard:
    """Install the app-wide wheel guard once and keep it alive on the app."""
    guard = getattr(app, "_letobank_wheel_guard", None)
    if guard is None:
        guard = WheelGuard(app)
        app._letobank_wheel_guard = guard
    return guard
