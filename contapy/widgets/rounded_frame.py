"""A rounded outline painted on top of a panel's children."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..theme import C, font, terminal_theme

RADIUS = 8
TERMINAL_RADIUS = 4
WIDTH = 2
# Content inside titled panels starts below this top band so the title drawn
# on the outline never collides with headers or controls.
TITLE_INSET = 22
# The gap in the top border starts 10 px from the left edge; the title text is
# inset another 8 px from both sides of the gap.
TITLE_LEFT_MARGIN = 10
TITLE_PADDING = 8
TITLE_FONT_SIZE = 13


class RoundedFrame(QWidget):
    """Paint a rounded border above the panel so child corners cannot cut it.

    A regular ``paintEvent`` on the panel runs before its children paint, so
    opaque child widgets would square off the inner corners of a rounded
    border. This thin overlay is raised above the children and only paints
    the outline.
    """

    def __init__(
        self,
        parent: QWidget,
        radius: int | None = None,
        width: int = WIDTH,
        color: str | None = None,
        title: str = "",
    ):
        super().__init__(parent)
        self.radius = (
            (TERMINAL_RADIUS if terminal_theme() else RADIUS)
            if radius is None
            else radius
        )
        self.width = width
        self.color = QColor(color or C.MUTED_DARK)
        self.title = str(title or "").strip()
        self._title_font = font(TITLE_FONT_SIZE, 600)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.raise_()

    def set_color(self, color: str) -> None:
        self.color = QColor(color)
        self.update()

    def set_title(self, title: str) -> None:
        self.title = str(title or "").strip()
        self.update()

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.parent() and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.parent().rect())
            self.raise_()
        return False

    def _top_gap(self, left: float, right: float, radius: float) -> tuple[float, float]:
        """Return the start/end x of the border gap left for the title."""
        text_width = QFontMetrics(self._title_font).horizontalAdvance(self.title)
        gap_start = TITLE_LEFT_MARGIN
        gap_end = gap_start + TITLE_PADDING * 2 + text_width
        min_start = left + radius
        max_end = right - radius
        if max_end - min_start < text_width + TITLE_PADDING * 2:
            # Very narrow panel: keep the title readable and let the top line
            # shrink around it.
            gap_start = max(left + 1, min(gap_start, max_end))
            gap_end = min(right - 1, gap_start + text_width + TITLE_PADDING * 2)
        else:
            gap_start = max(min_start, gap_start)
            gap_end = min(max_end, max(gap_end, gap_start + text_width))
        return gap_start, gap_end

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self.color, self.width))
        inset = self.width / 2
        rect = QRectF(self.rect()).adjusted(
            inset, inset, -inset, -inset
        )
        radius = min(
            float(self.radius),
            max(0.0, rect.width() / 2),
            max(0.0, rect.height() / 2),
        )
        if not self.title:
            p.drawRoundedRect(rect, radius, radius)
            p.end()
            return

        left, right = rect.left(), rect.right()
        top, bottom = rect.top(), rect.bottom()
        gap_start, gap_end = self._top_gap(left, right, radius)
        path = QPainterPath()
        path.moveTo(gap_start, top)
        path.lineTo(left + radius, top)
        path.quadTo(left, top, left, top + radius)
        path.lineTo(left, bottom - radius)
        path.quadTo(left, bottom, left + radius, bottom)
        path.lineTo(right - radius, bottom)
        path.quadTo(right, bottom, right, bottom - radius)
        path.lineTo(right, top + radius)
        path.quadTo(right, top, right - radius, top)
        path.lineTo(gap_end, top)
        p.drawPath(path)

        # Paint the title centered in the top band, on top of the gap. The
        # gap is real transparency, so the panel background shows through.
        text_x = gap_start + TITLE_PADDING
        text_width = QFontMetrics(self._title_font).horizontalAdvance(self.title)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setFont(self._title_font)
        p.setPen(self.color)
        p.drawText(
            QRectF(text_x, 0, max(1.0, text_width + 2), TITLE_INSET),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.title,
        )
        p.end()
