"""Shared centered toast with a corner-collapse exit animation."""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QTimer,
    Qt,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QWidget

from ..theme import C, font, radius


class Toast(QLabel):
    """A single child-widget toast shared by the main and ledger windows."""

    SHOW_MS = 150
    HOLD_MS = 2000
    HIDE_MS = 275
    MARGIN = 16
    BOTTOM_OFFSET = 66

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFont(font(13, 400))
        self.setStyleSheet(
            f"QLabel#toast {{ background:{C.TOOLTIP_BG}; color:{C.TOOLTIP_TEXT};"
            f" border:1px solid {C.TOOLTIP_BORDER};"
            f"border-radius:{radius(6)}; padding:8px 16px; }}"
        )
        self.hide()
        self._effect: QGraphicsOpacityEffect | None = None
        self._show_anim: QParallelAnimationGroup | None = None
        self._hide_anim: QParallelAnimationGroup | None = None
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self._collapse)
        parent.installEventFilter(self)

    def show_message(self, text: str) -> None:
        if not text:
            return
        self._stop_animations()
        self.setText(text)
        self._adjust_size()
        self.setGeometry(self._centered_rect())
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(0.0)
        self.setGraphicsEffect(effect)
        self._effect = effect
        self.show()
        self.raise_()

        show_group = QParallelAnimationGroup(self)
        opacity = QPropertyAnimation(effect, b"opacity", show_group)
        opacity.setDuration(self.SHOW_MS)
        opacity.setStartValue(0.0)
        opacity.setEndValue(1.0)
        opacity.setEasingCurve(QEasingCurve.Type.OutCubic)
        show_group.addAnimation(opacity)
        position = QPropertyAnimation(self, b"pos", show_group)
        position.setDuration(self.SHOW_MS)
        position.setStartValue(
            self._centered_rect().topLeft() + QPoint(0, 6)
        )
        position.setEndValue(self._centered_rect().topLeft())
        position.setEasingCurve(QEasingCurve.Type.OutCubic)
        show_group.addAnimation(position)
        show_group.finished.connect(self._start_hold)
        self._show_anim = show_group
        show_group.start()

    def _adjust_size(self) -> None:
        parent = self.parentWidget()
        self.setWordWrap(False)
        self.setMinimumWidth(0)
        self.setMaximumWidth(16777215)
        self.adjustSize()
        if parent is None:
            return
        available = max(160, parent.width() - 2 * self.MARGIN)
        if self.width() > available:
            self.setWordWrap(True)
            self.setFixedWidth(available)
            self.adjustSize()
            self.setMinimumWidth(0)
            self.setMaximumWidth(16777215)

    def _start_hold(self) -> None:
        if self.sender() is self._show_anim and self.isVisible():
            self._hold_timer.start(self.HOLD_MS)

    def _stop_animations(self) -> None:
        self._hold_timer.stop()
        for group in (self._show_anim, self._hide_anim):
            if group is not None:
                group.stop()
                group.deleteLater()
        self._show_anim = None
        self._hide_anim = None
        if self._effect is not None:
            self.setGraphicsEffect(None)
            self._effect = None

    def _centered_rect(self) -> QRect:
        parent = self.parentWidget()
        if parent is None:
            return self.geometry()
        x = max(self.MARGIN, (parent.width() - self.width()) // 2)
        y = max(
            self.MARGIN,
            parent.height() - self.height() - self.BOTTOM_OFFSET,
        )
        return QRect(x, y, self.width(), self.height())

    def _corner_rect(self) -> QRect:
        parent = self.parentWidget()
        if parent is None:
            return self.geometry()
        width = max(48, int(self.width() * 0.45))
        height = max(18, int(self.height() * 0.55))
        x = max(self.MARGIN, parent.width() - width - self.MARGIN)
        y = max(self.MARGIN, parent.height() - height - self.MARGIN)
        return QRect(x, y, width, height)

    def _collapse(self) -> None:
        if self._effect is None:
            self.hide()
            return
        group = QParallelAnimationGroup(self)
        opacity = QPropertyAnimation(self._effect, b"opacity", group)
        opacity.setDuration(self.HIDE_MS)
        opacity.setStartValue(self._effect.opacity())
        opacity.setEndValue(0.0)
        opacity.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.addAnimation(opacity)
        geometry = QPropertyAnimation(self, b"geometry", group)
        geometry.setDuration(self.HIDE_MS)
        geometry.setStartValue(self.geometry())
        geometry.setEndValue(self._corner_rect())
        geometry.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.addAnimation(geometry)
        self._hide_anim = group
        group.finished.connect(self._finished)
        group.start()

    def _finished(self) -> None:
        sender = self.sender()
        if sender is not self._hide_anim:
            return
        self.hide()
        self.setGraphicsEffect(None)
        self._effect = None
        if self._hide_anim is not None:
            self._hide_anim.deleteLater()
            self._hide_anim = None
        if self._show_anim is not None:
            self._show_anim.deleteLater()
            self._show_anim = None

    def eventFilter(self, obj, event):  # noqa: N802
        if (
            obj is self.parentWidget()
            and event.type() == QEvent.Type.Resize
            and self.isVisible()
            and self._hide_anim is None
        ):
            self.setGeometry(self._centered_rect())
        return super().eventFilter(obj, event)
