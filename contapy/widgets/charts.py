"""Custom-painted donut and cash-flow charts, plus their card chrome."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..models import MonthFlow, Slice
from ..money import money, money_short
from ..portal import save_file
from ..theme import C, chart_color, font, terminal_theme
from .icons import IconButton, draw_gear
from .rounded_frame import RoundedFrame

HEADER_SPACE = 62
FOOTER_H = 42


class ChartFooter(QWidget):
    periodChanged = Signal(str)
    modeChanged = Signal(str)
    styleChanged = Signal(str)
    refreshRequested = Signal()
    saveRequested = Signal()

    def __init__(
        self,
        periods: list[str],
        current: str,
        parent: QWidget | None = None,
        modes: list[str] | None = None,
        current_mode: str | None = None,
        styles: list[str] | None = None,
        current_style: str | None = None,
    ):
        super().__init__(parent)
        self.styles = list(styles or [])
        self.current_style = current_style or (
            self.styles[0] if self.styles else ""
        )
        self.setFixedHeight(FOOTER_H)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(15, 6, 10, 6)
        layout.setSpacing(8)

        self.label = QLabel("")
        self.label.setFont(font(14, 400))
        self.label.setStyleSheet(f"color:{C.TEXT_SOFT};")
        self.style_combo: QComboBox | None = None
        if self.styles:
            self.style_combo = QComboBox(self)
            self.style_combo.addItems(self.styles)
            if self.current_style:
                self.style_combo.setCurrentText(self.current_style)
            self.style_combo.setFixedSize(96, 29)
            self.style_combo.setCursor(Qt.CursorShape.PointingHandCursor)
            self.style_combo.setFont(font(13, 400))
            self.style_combo.setToolTip("Chart style")
            self.style_combo.currentTextChanged.connect(self._choose_style)
            layout.addWidget(self.style_combo)
        else:
            layout.addWidget(self.label)
        layout.addStretch(1)

        self.mode_combo: QComboBox | None = None
        if modes:
            self.mode_combo = QComboBox(self)
            self.mode_combo.addItems(modes)
            if current_mode:
                self.mode_combo.setCurrentText(current_mode)
            self.mode_combo.setFixedSize(110, 29)
            self.mode_combo.setCursor(Qt.CursorShape.PointingHandCursor)
            self.mode_combo.setFont(font(13, 400))
            self.mode_combo.currentTextChanged.connect(self.modeChanged.emit)
            layout.addWidget(self.mode_combo)

        self.combo = QComboBox(self)
        self.combo.addItems(periods)
        self.combo.setCurrentText(current)
        self.combo.setFixedSize(150, 29)
        self.combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.combo.setFont(font(13, 400))
        self.combo.currentTextChanged.connect(self.periodChanged.emit)
        layout.addWidget(self.combo)

        self.gear = IconButton(draw_gear, 28, "Chart options", parent=self)
        self.gear.clicked.connect(self._open_menu)
        layout.addWidget(self.gear)

    def _open_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("Refresh chart", self.refreshRequested.emit)
        menu.addAction("Save chart image…", self.saveRequested.emit)
        menu.exec(self.gear.mapToGlobal(self.gear.rect().bottomLeft()))

    def _choose_style(self, style: str) -> None:
        if style == self.current_style:
            return
        self.current_style = style
        self.styleChanged.emit(style)

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C.PANEL))
        p.setPen(QPen(QColor(C.BORDER), 1))
        p.drawLine(0, 0, self.width(), 0)
        p.end()


class ChartCard(QWidget):
    """Card with a painted title block, a chart body and a footer toolbar."""

    styleChanged = Signal(str)

    def __init__(
        self,
        title: str,
        subtitle: str,
        footer_label: str,
        periods: list[str],
        current_period: str,
        content: QWidget,
        modes: list[str] | None = None,
        current_mode: str | None = None,
        styles: list[str] | None = None,
        current_style: str | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.title = title
        self.subtitle = subtitle
        self.content = content
        self._flash = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # Let the splitter shrink both chart cards on narrow windows instead
        # of keeping the right card at a fixed width and clipping it.
        self.setMinimumWidth(0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(0)
        layout.addSpacing(HEADER_SPACE)
        layout.addWidget(content, 1)
        self.footer = ChartFooter(
            periods,
            current_period,
            self,
            modes=modes,
            current_mode=current_mode,
            styles=styles,
            current_style=current_style,
        )
        self.footer.label.setText(footer_label)
        layout.addWidget(self.footer)

        self.footer.saveRequested.connect(self._save_image)
        self.footer.styleChanged.connect(self._apply_chart_style)
        if current_style:
            self._apply_chart_style(current_style)

        self.frame_color = C.MUTED_DARK
        self.frame = RoundedFrame(self)

    def _apply_chart_style(self, style: str) -> None:
        setter = getattr(self.content, "set_style", None)
        if callable(setter):
            setter(style)
        self.styleChanged.emit(style)

    def set_frame_color(self, color: str) -> None:
        self.frame_color = color
        if not self._flash:
            self.frame.set_color(color)

    def preferred_width(self) -> int:
        """The width the footer controls need; used as the default width."""
        return max(self.minimumSizeHint().width(), 1)

    def set_title(self, text: str) -> None:
        self.title = text
        self.update()

    def set_subtitle(self, text: str) -> None:
        self.subtitle = text
        self.update()

    def period(self) -> str:
        return self.footer.combo.currentText()

    def mode(self) -> str:
        combo = self.footer.mode_combo
        return combo.currentText() if combo is not None else ""

    def flash(self) -> None:
        self._flash = True
        self.frame.set_color(C.ACCENT)
        self.update()
        QTimer.singleShot(900, self._clear_flash)

    def _clear_flash(self) -> None:
        self._flash = False
        self.frame.set_color(self.frame_color)
        self.update()

    def _save_image(self) -> None:
        suggested = self.title.lower().replace(" / ", "-").replace(" ", "-").replace("&", "and")
        path = save_file(
            self,
            "Save chart image",
            f"{suggested}.png",
            "PNG image (*.png)",
            default_suffix=".png",
            key="chart.save",
        )
        if path:
            pixmap = self.content.grab()
            pixmap.save(str(path), "PNG")

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C.PANEL))
        p.drawRoundedRect(QRectF(self.rect()), self.frame.radius, self.frame.radius)
        p.setBrush(Qt.BrushStyle.NoBrush)

        p.setPen(QColor(C.TITLE))
        p.setFont(font(20, 600 if terminal_theme() else 400))
        p.drawText(
            QRectF(15, 12, self.width() - 30, 28),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.title,
        )
        if self.subtitle:
            p.setPen(QColor(C.MUTED))
            p.setFont(font(13, 400))
            p.drawText(
                QRectF(15, 39, self.width() - 30, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.subtitle,
            )
        p.end()


class DonutChart(QWidget):
    sliceActivated = Signal(int)
    categoryHovered = Signal(str)
    categoryHoverCleared = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.slices: list[Slice] = []
        self.total = 0.0
        self.empty_text = "No spending in this period"
        self.show_legend = True
        self._style = "donut"
        self._hover = -1
        self._isolated: int | None = None
        self._center = QPointF(0, 0)
        self._radius = 0.0
        self._inner = 0.0
        self._legend_rects: list[QRectF] = []
        self._bar_rects: list[QRectF] = []
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(180)

    def set_data(self, slices: list[Slice], total: float) -> None:
        self.slices = [
            Slice(
                name=item.name,
                amount=item.amount,
                color=chart_color(item.color, index),
                percent=item.percent,
            )
            for index, item in enumerate(slices)
        ]
        self.total = total
        self._hover = -1
        self._isolated = None
        self.update()

    def set_style(self, style: str) -> None:
        normalized = style.strip().lower()
        if normalized not in ("donut", "pie", "bars"):
            return
        if normalized == self._style:
            return
        self._style = normalized
        self._hover = -1
        self.update()

    def set_external_hover(self, name: str) -> None:
        """Highlight a category when another view hovers it."""
        target = name.casefold()
        for index, item in enumerate(self.slices):
            if item.name.casefold() == target:
                if index != self._hover:
                    self._hover = index
                    self.update()
                return

    def clear_external_hover(self) -> None:
        if self._hover != -1:
            self._hover = -1
            self.update()

    # ------------------------------------------------------------------ paint
    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.fillRect(self.rect(), QColor(C.PANEL))
        self._legend_rects = []
        self._bar_rects = []

        width, height = self.width(), self.height()
        if not self.slices or self.total <= 0:
            p.setPen(QColor(C.MUTED))
            p.setFont(font(14, 400))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            p.end()
            return

        row_h = 20.0 if terminal_theme() else 22.5
        columns = 2 if len(self.slices) > 5 and width >= 320 else 1
        rows = math.ceil(len(self.slices) / columns)
        chart_h = max(70.0, height - (rows * row_h + 6))

        if self._style == "bars":
            self._paint_bars(p, width, chart_h)
        else:
            self._paint_pie(p, width, chart_h)

        if self.show_legend:
            self._paint_legend(p, width, chart_h, columns, rows, row_h)
        p.end()

    def _paint_pie(self, p: QPainter, width: float, chart_h: float) -> None:
        radius = min(150.0, chart_h * 0.46, width * 0.36)
        radius = max(20.0, radius)
        cx = width * 0.5
        cy = chart_h * 0.5
        self._center = QPointF(cx, cy)
        self._radius = radius
        self._inner = radius * 0.55 if self._style == "donut" else 0.0
        outer = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
        angle = 90.0
        for index, item in enumerate(self.slices):
            span = item.percent * 360.0
            if span <= 0:
                continue
            focused = self._isolated is None or index == self._isolated
            if index == self._hover and focused:
                color = QColor(item.color).lighter(112)
                draw_radius = radius + 2
                rect = QRectF(
                    cx - draw_radius,
                    cy - draw_radius,
                    draw_radius * 2,
                    draw_radius * 2,
                )
            else:
                color = QColor(item.color)
                rect = outer
            if self._isolated is not None and index != self._isolated:
                color.setAlpha(55)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawPie(rect, int(round(angle * 16)), int(round(-span * 16)))
            angle -= span

        if self._style == "donut" and self._inner > 0:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(C.PANEL))
            p.drawEllipse(QPointF(cx, cy), self._inner, self._inner)
            self._paint_center_readout(p, cx, cy)

    def _paint_center_readout(
        self, p: QPainter, cx: float, cy: float
    ) -> None:
        index = self._isolated if self._isolated is not None else self._hover
        if index is None or not (0 <= index < len(self.slices)):
            return
        inner = self._inner
        if inner < 18:
            return
        item = self.slices[index]
        width = inner * 1.65
        name_font = font(11, 600)
        amount_font = font(13, 600)
        percent_font = font(10, 400)
        metrics = QFontMetrics(name_font)
        name = metrics.elidedText(
            item.name, Qt.TextElideMode.ElideRight, int(width)
        )
        p.setFont(name_font)
        p.setPen(QColor(C.TEXT))
        p.drawText(
            QRectF(cx - width / 2, cy - 23, width, 15),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            name,
        )
        p.setFont(amount_font)
        p.setPen(QColor(C.TITLE))
        p.drawText(
            QRectF(cx - width / 2, cy - 7, width, 18),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            money_short(item.amount),
        )
        p.setFont(percent_font)
        p.setPen(QColor(C.MUTED))
        p.drawText(
            QRectF(cx - width / 2, cy + 14, width, 12),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            f"{item.percent * 100:.1f}%",
        )

    def _paint_bars(self, p: QPainter, width: float, chart_h: float) -> None:
        count = len(self.slices)
        if count == 0:
            return
        gap = 8.0
        bar_w = min(46.0, max(6.0, (width - 40 - gap * (count - 1)) / count))
        total_w = count * bar_w + gap * (count - 1)
        start = (width - total_w) / 2
        base_y = chart_h - 10
        plot_h = max(20.0, chart_h - 30)
        max_percent = max(item.percent for item in self.slices) or 1
        for index, item in enumerate(self.slices):
            x = start + index * (bar_w + gap)
            bar_h = plot_h * item.percent / max_percent
            rect = QRectF(x, base_y - bar_h, bar_w, bar_h)
            color = QColor(item.color)
            if index == self._hover and (
                self._isolated is None or index == self._isolated
            ):
                color = color.lighter(115)
            if self._isolated is not None and index != self._isolated:
                color.setAlpha(55)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(rect, 2, 2)
            self._bar_rects.append(QRectF(x, 0, bar_w, chart_h))

    def _paint_legend(
        self,
        p: QPainter,
        width: float,
        chart_h: float,
        columns: int,
        rows: int,
        row_h: float,
    ) -> None:
        legend_font = font(12 if terminal_theme() else 14, 400)
        metrics = QFontMetrics(legend_font)
        col_w = width / columns
        top = chart_h + 2
        for index, item in enumerate(self.slices):
            column = index // rows
            row = index % rows
            x = column * col_w + 8
            y = top + row * row_h
            rect = QRectF(x, y, max(40.0, col_w - 16), row_h)
            self._legend_rects.append(rect)
            isolated = index == self._isolated
            hovered = index == self._hover
            if isolated:
                p.fillRect(rect, QColor(C.ROW_SELECTED))
            dot_color = QColor(item.color)
            if self._isolated is not None and not isolated:
                dot_color.setAlpha(90)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot_color)
            p.drawEllipse(QPointF(x + 7, y + row_h / 2), 5.5, 5.5)
            if isolated:
                text_color = QColor(C.ACCENT)
            elif hovered:
                text_color = QColor(C.TEXT)
            elif self._isolated is not None:
                text_color = QColor(C.MUTED_DARK)
            else:
                text_color = QColor(C.TEXT_SOFT)
            p.setPen(text_color)
            p.setFont(legend_font)
            text_width = int(max(20.0, col_w - 40))
            label = metrics.elidedText(
                item.name, Qt.TextElideMode.ElideRight, text_width
            )
            p.drawText(
                QRectF(x + 18, y, text_width, row_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

    # ------------------------------------------------------------- interaction
    def _slice_at(self, pos: QPointF) -> int:
        if not self.slices:
            return -1
        if self._style == "bars":
            for index, rect in enumerate(self._bar_rects):
                if rect.contains(pos):
                    return index
            return -1
        dx = pos.x() - self._center.x()
        dy = pos.y() - self._center.y()
        dist = math.hypot(dx, dy)
        if dist < self._inner - 3 or dist > self._radius + 5:
            return -1
        math_angle = math.degrees(math.atan2(-dy, dx)) % 360
        clockwise = (90 - math_angle) % 360
        cursor = 0.0
        for index, item in enumerate(self.slices):
            span = item.percent * 360
            if cursor <= clockwise < cursor + span:
                return index
            cursor += span
        return -1

    def _legend_at(self, pos: QPointF) -> int:
        for index, rect in enumerate(self._legend_rects):
            if rect.contains(pos):
                return index
        return -1

    def _hover_at(self, pos: QPointF) -> int:
        index = self._slice_at(pos)
        return index if index >= 0 else self._legend_at(pos)

    def mouseMoveEvent(self, event):  # noqa: N802
        pos = event.position()
        index = self._hover_at(pos)
        if index != self._hover:
            self._hover = index
            self.update()
            if index >= 0:
                item = self.slices[index]
                self.categoryHovered.emit(item.name)
                legend = self._legend_at(pos)
                if legend >= 0:
                    if legend == self._isolated:
                        hint = "Click to restore all categories"
                    else:
                        hint = "Click to isolate"
                    hint += " · double-click for transactions"
                else:
                    hint = "Click to view transactions"
                QToolTip.showText(
                    event.globalPosition().toPoint(),
                    f"{item.name}\n{money(item.amount)} · "
                    f"{item.percent * 100:.1f}%\n{hint}",
                    self,
                )
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.categoryHoverCleared.emit()
                QToolTip.hideText()
                self.setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            legend = self._legend_at(pos)
            if legend >= 0:
                self._toggle_isolate(legend)
            else:
                index = self._slice_at(pos)
                if index >= 0:
                    self.sliceActivated.emit(index)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._legend_at(event.position())
            if index >= 0:
                self._isolated = None
                self.update()
                self.sliceActivated.emit(index)
                return
        super().mouseDoubleClickEvent(event)

    def _toggle_isolate(self, index: int) -> None:
        self._isolated = None if self._isolated == index else index
        self.update()

    def leaveEvent(self, event):  # noqa: N802
        self._hover = -1
        self.update()
        self.categoryHoverCleared.emit()
        QToolTip.hideText()
        super().leaveEvent(event)


class SpendingRevenueChart(QWidget):
    monthActivated = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.flows: list[MonthFlow] = []
        self._hover = -1
        self._pinned = -1
        self._plot = QRectF()
        self._slot = 0.0
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(180)

    def set_data(self, flows: list[MonthFlow]) -> None:
        self.flows = flows
        self._hover = -1
        self._pinned = -1
        self.update()

    def _range(self) -> tuple[float, float, float]:
        max_income = max((f.income for f in self.flows), default=0.0)
        max_expense = max((f.expense for f in self.flows), default=0.0)
        step = 100_000.0
        top = max(300_000.0, math.ceil(max_income / step) * step)
        bottom = min(-400_000.0, -math.ceil(max_expense / step) * step)
        return top, bottom, step

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.fillRect(self.rect(), QColor(C.PANEL))

        if not self.flows:
            p.setPen(QColor(C.MUTED))
            p.setFont(font(14, 400))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No activity in this period")
            p.end()
            return

        width, height = self.width(), self.height()
        left = 108.0
        right = width - 38.0
        top_m = 12.0
        bottom_m = 30.0
        plot = QRectF(left, top_m, max(10.0, right - left), max(10.0, height - top_m - bottom_m))
        self._plot = plot
        top, bottom, step = self._range()
        span = top - bottom
        zero_y = plot.top() + (top / span) * plot.height()

        axis_font = font(13, 400)
        p.setFont(axis_font)
        metrics = QFontMetrics(axis_font)
        value = top
        while value >= bottom - 0.1:
            y = plot.top() + ((top - value) / span) * plot.height()
            if abs(value) < 0.1:
                p.setPen(QPen(QColor(C.GRID_ZERO), 1))
            else:
                p.setPen(QPen(QColor(C.GRID), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(C.MUTED))
            label = money_short(0) if abs(value) < 0.1 else money_short(value)
            p.drawText(
                QRectF(plot.left() - metrics.horizontalAdvance(label) - 18, y - 9,
                       metrics.horizontalAdvance(label) + 6, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                label,
            )
            value -= step

        n = len(self.flows)
        slot = plot.width() / n
        self._slot = slot
        bar_w = min(35.0, slot * 0.90)
        label_size = 13 if slot >= 30 else (12 if slot >= 24 else 11)
        p.setPen(QPen(QColor(C.GRID_ZERO), 1))
        p.drawLine(QPointF(plot.left(), zero_y), QPointF(plot.right(), zero_y))
        p.setPen(QPen(QColor(C.GRID), 1))
        p.drawLine(QPointF(plot.left(), plot.top()), QPointF(plot.left(), plot.bottom()))

        for index, flow in enumerate(self.flows):
            cx = plot.left() + slot * (index + 0.5)
            income_h = (flow.income / span) * plot.height()
            expense_h = (flow.expense / span) * plot.height()
            income_rect = QRectF(cx - bar_w / 2, zero_y - income_h, bar_w, income_h)
            expense_rect = QRectF(cx - bar_w / 2, zero_y, bar_w, expense_h)
            green = QColor(C.GREEN_BAR).lighter(114) if index == self._hover else QColor(C.GREEN_BAR)
            red = QColor(C.RED_BAR).lighter(114) if index == self._hover else QColor(C.RED_BAR)
            if income_h > 0.4:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(green)
                p.drawRoundedRect(income_rect, 2, 2)
            if expense_h > 0.4:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(red)
                p.drawRoundedRect(expense_rect, 2, 2)

            if slot >= 22 or index == n - 1 or (index % 2 == 0 and index != n - 2):
                p.setPen(QColor(C.MUTED))
                p.setFont(font(label_size, 400))
                p.drawText(
                    QRectF(cx - slot / 2, plot.bottom() + 10, slot, 18),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                    flow.label,
                )

        if all(flow.income <= 0 and flow.expense <= 0 for flow in self.flows):
            p.setFont(font(14, 400))
            p.setPen(QColor(C.MUTED))
            p.drawText(plot, Qt.AlignmentFlag.AlignCenter, "No activity in this period")

        active = self._hover if self._hover >= 0 else self._pinned
        if 0 <= active < len(self.flows):
            self._paint_readout(p, active, plot, slot)

        # Year tag in the upper-left corner of the plot.
        p.setFont(font(12, 400))
        p.setPen(QColor(C.MUTED_DARK))
        p.drawText(
            QRectF(plot.left() + slot * 0.95, plot.top() - 15, 60, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            str(self.flows[-1].year),
        )
        p.end()

    def _paint_readout(
        self,
        p: QPainter,
        index: int,
        plot: QRectF,
        slot: float,
    ) -> None:
        flow = self.flows[index]
        cx = plot.left() + slot * (index + 0.5)
        p.setPen(QPen(QColor(C.ACCENT), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(cx, plot.top()), QPointF(cx, plot.bottom()))

        panel_w = min(178.0, max(132.0, plot.width() - 16))
        panel_h = 84.0
        x = plot.right() - panel_w - 6
        if x < plot.left() + 6:
            x = plot.left() + 6
        y = plot.top() + 6
        pinned = self._pinned == index
        border = C.ACCENT if pinned else C.BORDER
        fill = QColor(C.INPUT_BG)
        fill.setAlpha(255)
        p.setPen(QPen(QColor(border), 1))
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(x, y, panel_w, panel_h), 4, 4)

        title_font = font(11, 600)
        line_font = font(10, 400)
        p.setFont(title_font)
        p.setPen(QColor(C.TITLE if pinned else C.TEXT))
        p.drawText(
            QRectF(x + 10, y + 7, panel_w - 20, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"{flow.label} {flow.year}",
        )
        p.setFont(line_font)
        rows = (
            ("Income", money_short(flow.income), C.GREEN),
            ("Spending", money_short(flow.expense), C.ORANGE),
            ("Net", money_short(flow.net), C.TEXT),
        )
        for offset, (label, value, color) in enumerate(rows):
            row_y = y + 28 + offset * 17
            p.setPen(QColor(C.MUTED))
            p.drawText(
                QRectF(x + 10, row_y, 66, 15),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )
            p.setPen(QColor(color))
            p.drawText(
                QRectF(x + panel_w - 82, row_y, 72, 15),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                value,
            )

    def _bar_at(self, pos: QPointF) -> int:
        if not self.flows or self._slot <= 0:
            return -1
        plot = self._plot
        if not (
            plot.left() <= pos.x() <= plot.right()
            and plot.top() - 6 <= pos.y() <= plot.bottom() + 24
        ):
            return -1
        index = int((pos.x() - plot.left()) // self._slot)
        return max(0, min(len(self.flows) - 1, index))

    def mouseMoveEvent(self, event):  # noqa: N802
        index = self._bar_at(event.position())
        if index != self._hover:
            self._hover = index
            self.update()
            if index >= 0:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._bar_at(event.position())
            if index >= 0:
                self._pinned = -1 if self._pinned == index else index
            else:
                self._pinned = -1
            self.update()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._bar_at(event.position())
            if index >= 0:
                self._pinned = -1
                self.update()
                self.monthActivated.emit(index)
                return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = -1
        self.update()
        QToolTip.hideText()
        super().leaveEvent(event)
