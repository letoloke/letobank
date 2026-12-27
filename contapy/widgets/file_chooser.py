"""LetoBank's own file chooser, styled after superfile.

The chooser is a self-contained Qt dialog: no desktop portal, no system file
manager. It follows the active LetoBank theme but keeps the terminal look of
superfile: a sidebar, a browser panel, a preview, metadata and a keyboard-first
footer.
"""

from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPointF,
    QRectF,
    QSize,
    QStorageInfo,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QImageReader,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..config import (
    add_chooser_bookmark,
    chooser_bookmarks,
    chooser_sort,
    last_chooser_location,
    remember_chooser_location,
    remember_chooser_sort,
    remove_chooser_bookmark,
)
from ..omarchy import mix
from ..search_text import fold_search
from ..theme import C, radius, terminal_theme

ENTRY_ROLE = int(Qt.ItemDataRole.UserRole) + 1
PATH_ROLE = int(Qt.ItemDataRole.UserRole) + 2
ICON_ROLE = int(Qt.ItemDataRole.UserRole) + 3
HEADER_ROLE = int(Qt.ItemDataRole.UserRole) + 4
CHECKED_ROLE = int(Qt.ItemDataRole.UserRole) + 5

TEXT_SUFFIXES = {
    ".txt",
    ".md",
    ".markdown",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".ini",
    ".cfg",
    ".conf",
    ".log",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".html",
    ".htm",
    ".xml",
    ".sql",
    ".sh",
    ".bash",
    ".zsh",
    ".css",
    ".scss",
    ".rs",
    ".go",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".java",
    ".kt",
    ".lua",
    ".rb",
    ".php",
    ".tex",
    ".csv",
    ".tsv",
}
IMAGE_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".bmp",
    ".webp",
    ".svg",
    ".ico",
    ".tif",
    ".tiff",
}
ARCHIVE_SUFFIXES = {".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar", ".zst"}
AUDIO_SUFFIXES = {".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".opus"}
VIDEO_SUFFIXES = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"}
DATABASE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}


def _mono_font(size: int = 12, weight: int = 500) -> QFont:
    """A fixed-width font that keeps the terminal look of superfile."""
    available = set(QFontDatabase.families())
    for family in (
        "JetBrains Mono",
        "JetBrainsMono Nerd Font",
        "JetBrainsMono NF",
        "CaskaydiaCove Nerd Font Mono",
        "Noto Sans Mono",
        "Liberation Mono",
        "DejaVu Sans Mono",
    ):
        if family in available:
            chosen = QFont(family)
            break
    else:
        chosen = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    chosen.setPixelSize(size)
    chosen.setWeight(
        {
            400: QFont.Weight.Normal,
            500: QFont.Weight.Medium,
            600: QFont.Weight.DemiBold,
            700: QFont.Weight.Bold,
        }.get(weight, QFont.Weight.Medium)
    )
    return chosen


def _format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024.0
        if value < 1024.0 or unit == "TB":
            return f"{value:.1f} {unit}"
    return f"{size} B"


def _format_modified(timestamp: float) -> str:
    if not timestamp:
        return "—"
    try:
        moment = datetime.fromtimestamp(timestamp)
    except (OverflowError, OSError, ValueError):
        return "—"
    now = datetime.now()
    if moment.year == now.year:
        return moment.strftime("%b %d %H:%M")
    return moment.strftime("%Y-%m-%d")


def _natural_key(text: str):
    return tuple(
        int(part) if part.isdigit() else part.casefold()
        for part in re.split(r"(\d+)", text)
    )


def _kind_for(path: Path, is_dir: bool) -> str:
    if is_dir:
        return "folder"
    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix == ".pdf":
        return "pdf"
    if suffix in {".csv", ".tsv"}:
        return "spreadsheet"
    if suffix in DATABASE_SUFFIXES:
        return "database"
    if suffix in ARCHIVE_SUFFIXES:
        return "archive"
    if suffix in AUDIO_SUFFIXES:
        return "audio"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    if suffix in TEXT_SUFFIXES:
        return "text"
    return "file"


def _kind_label(entry: "FileEntry") -> str:
    labels = {
        "folder": "Folder",
        "image": "Image",
        "pdf": "PDF document",
        "spreadsheet": "Spreadsheet",
        "database": "SQLite database",
        "archive": "Archive",
        "audio": "Audio",
        "video": "Video",
        "text": "Text file",
        "file": "File",
    }
    return labels.get(entry.kind, "File")


@dataclass(frozen=True)
class FileEntry:
    path: Path
    name: str
    is_dir: bool
    size: int
    modified: float
    created: float
    hidden: bool
    kind: str
    suffix: str


def _entry_from_path(path: Path) -> FileEntry:
    name = path.name or str(path)
    is_dir = False
    size = 0
    modified = 0.0
    created = 0.0
    try:
        stat_result = path.stat()
        is_dir = path.is_dir()
        size = 0 if is_dir else int(stat_result.st_size)
        modified = float(stat_result.st_mtime)
        birth = getattr(stat_result, "st_birthtime", 0)
        created = float(birth or stat_result.st_ctime)
    except OSError:
        is_dir = path.is_dir()
    return FileEntry(
        path=path,
        name=name,
        is_dir=is_dir,
        size=size,
        modified=modified,
        created=created,
        hidden=name.startswith("."),
        kind=_kind_for(path, is_dir),
        suffix=path.suffix.lower(),
    )


def _parse_filters(filters: str) -> list[tuple[str, list[str]]]:
    parsed: list[tuple[str, list[str]]] = []
    for chunk in (filters or "").split(";;"):
        chunk = chunk.strip()
        if not chunk:
            continue
        match = re.match(r"^(.*?)\s*\((.*)\)\s*$", chunk)
        if match:
            label = match.group(1).strip() or "Files"
            patterns = [
                part.strip() for part in match.group(2).split() if part.strip()
            ]
        else:
            label = chunk
            patterns = ["*"]
        parsed.append((label, patterns or ["*"]))
    if not parsed:
        parsed = [("All files", ["*"])]
    if not any("*" in patterns for _, patterns in parsed):
        parsed.append(("All files", ["*"]))
    return parsed


def _matches_filter(entry: FileEntry, patterns: list[str]) -> bool:
    if entry.is_dir or "*" in patterns:
        return True
    name = entry.name.casefold()
    return any(fnmatch.fnmatch(name, pattern.casefold()) for pattern in patterns)


def _draw_folder_icon(
    painter: QPainter, rect: QRectF, color: QColor
) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(
        QRectF(rect.left(), rect.top() + 3, rect.width(), rect.height() - 3),
        2,
        2,
    )
    painter.drawRoundedRect(
        QRectF(rect.left(), rect.top(), rect.width() * 0.48, 6),
        2,
        2,
    )
    painter.setBrush(QColor(255, 255, 255, 35))
    painter.drawRect(
        QRectF(rect.left() + 2, rect.top() + 5, rect.width() - 4, 2)
    )


def _draw_document_icon(
    painter: QPainter, rect: QRectF, color: QColor, kind: str
) -> None:
    fold = min(5.0, rect.width() * 0.28)
    body = QRectF(rect.left() + 1, rect.top(), rect.width() - 2, rect.height())
    painter.setPen(QPen(color.darker(140), 1))
    painter.setBrush(color)
    painter.drawRoundedRect(body, 2, 2)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, 70))
    if kind in {"text", "spreadsheet"}:
        left = body.left() + 3
        right = body.right() - 3
        for index in range(3):
            y = body.top() + 5 + index * 3.2
            painter.drawRect(QRectF(left, y, right - left, 1))
        if kind == "spreadsheet":
            painter.drawRect(
                QRectF(body.center().x(), body.top() + 3, 1, 10)
            )
    elif kind == "image":
        painter.drawEllipse(
            QRectF(body.left() + 3, body.top() + 4, 3.5, 3.5)
        )
        painter.drawPolygon(
            [
                QPointF(body.left() + 2, body.bottom() - 3),
                QPointF(body.center().x() - 1, body.top() + 7),
                QPointF(body.right() - 2, body.bottom() - 3),
            ]
        )
    elif kind in {"audio", "video"}:
        painter.drawPolygon(
            [
                QPointF(body.center().x() - 2, body.top() + 4),
                QPointF(body.center().x() + 4, body.center().y()),
                QPointF(body.center().x() - 2, body.bottom() - 4),
            ]
        )
    elif kind == "database":
        painter.setBrush(QColor(255, 255, 255, 95))
        painter.drawEllipse(
            QRectF(body.left() + 2, body.top() + 1, body.width() - 4, 4)
        )
        painter.drawRect(
            QRectF(body.left() + 2, body.top() + 5, body.width() - 4, 1)
        )
    elif kind == "archive":
        painter.drawRect(
            QRectF(body.center().x() - 1, body.top() + 2, 2, 10)
        )
        painter.drawRect(
            QRectF(body.center().x() - 3, body.top() + 5, 6, 2)
        )
    else:
        painter.drawRect(
            QRectF(body.left() + 3, body.top() + 5, body.width() - 6, 1)
        )
    painter.setBrush(color.darker(150))
    painter.drawPolygon(
        [
            QPointF(body.right() - fold, body.top()),
            QPointF(body.right(), body.top() + fold),
            QPointF(body.right() - fold, body.top() + fold),
        ]
    )


def _draw_entry_icon(
    painter: QPainter, rect: QRectF, entry: FileEntry, selected: bool
) -> None:
    colors = {
        "folder": C.GREEN,
        "image": C.ACCENT,
        "pdf": C.RED_BAR,
        "spreadsheet": C.ORANGE,
        "database": C.INFO,
        "archive": C.ORANGE,
        "audio": C.TITLE,
        "video": C.ACCENT,
        "text": C.TEXT_SOFT,
        "file": C.MUTED,
    }
    color = QColor(colors.get(entry.kind, C.MUTED))
    if selected:
        color = color.lighter(118)
    if entry.kind == "folder":
        _draw_folder_icon(painter, rect, color)
    else:
        _draw_document_icon(painter, rect, color, entry.kind)


def _search_pixmap(size: int = 14) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(QColor(C.MUTED), 1.4))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(1.5, 1.5, size - 6, size - 6))
    painter.drawLine(
        QPointF(size - 5, size - 5), QPointF(size - 2, size - 2)
    )
    painter.end()
    return pixmap


class FileListModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries: list[FileEntry] = []
        self.checked: set[Path] = set()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.entries)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else 1

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.entries)):
            return None
        entry = self.entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.name
        if role == Qt.ItemDataRole.ToolTipRole:
            return str(entry.path)
        if role == ENTRY_ROLE:
            return entry
        if role == CHECKED_ROLE:
            return entry.path in self.checked
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return (
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemNeverHasChildren
        )

    def set_entries(self, entries: list[FileEntry]) -> None:
        self.beginResetModel()
        self.entries = list(entries)
        self.endResetModel()

    def entry_at(self, row: int) -> FileEntry | None:
        if 0 <= row < len(self.entries):
            return self.entries[row]
        return None

    def set_checked(self, paths: set[Path]) -> None:
        self.checked = set(paths)
        if self.entries:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self.entries) - 1, 0),
                [CHECKED_ROLE],
            )

    def toggle_checked(self, row: int) -> bool:
        entry = self.entry_at(row)
        if entry is None or entry.is_dir:
            return False
        if entry.path in self.checked:
            self.checked.discard(entry.path)
        else:
            self.checked.add(entry.path)
        index = self.index(row, 0)
        self.dataChanged.emit(index, index, [CHECKED_ROLE])
        return True

    def checked_entries(self) -> list[FileEntry]:
        return [entry for entry in self.entries if entry.path in self.checked]


class FileRowDelegate(QStyledItemDelegate):
    def __init__(self, parent=None, multiple: bool = False):
        super().__init__(parent)
        self.multiple = multiple
        self.sort_key = "modified"
        self.name_font = _mono_font(12, 500)
        self.meta_font = _mono_font(10, 400)

    def set_sort_key(self, sort_key: str) -> None:
        self.sort_key = sort_key

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        entry = index.data(ENTRY_ROLE)
        if entry is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        rect = QRectF(option.rect)
        if selected:
            painter.fillRect(rect, QColor(C.SELECTION))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW_HOVER))

        left = rect.left() + 8
        if self.multiple:
            box = QRectF(left, rect.center().y() - 5, 10, 10)
            if not entry.is_dir:
                painter.setPen(QPen(QColor(C.MUTED), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(box, 2, 2)
                if index.data(CHECKED_ROLE):
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(C.ACCENT))
                    painter.drawRoundedRect(box, 2, 2)
                    painter.setPen(QPen(QColor(C.ON_ACCENT), 1.5))
                    painter.drawLine(
                        box.left() + 2,
                        box.center().y(),
                        box.center().x(),
                        box.bottom() - 2,
                    )
                    painter.drawLine(
                        box.center().x(),
                        box.bottom() - 2,
                        box.right() - 2,
                        box.top() + 2,
                    )
            left = box.right() + 8

        icon_rect = QRectF(left, rect.center().y() - 8, 16, 16)
        _draw_entry_icon(painter, icon_rect, entry, selected)
        name_left = icon_rect.right() + 8

        width = rect.width()
        show_modified = width >= 460
        show_size = width >= 340
        modified_width = 92 if show_modified else 0
        size_width = 72 if show_size else 0
        right_padding = 10
        right_start = (
            rect.right()
            - right_padding
            - modified_width
            - size_width
            - (8 if show_size and show_modified else 0)
        )
        name_width = max(30.0, right_start - name_left - 6)

        painter.setFont(self.name_font)
        if selected:
            name_color = QColor(C.SELECTION_TEXT)
        elif entry.is_dir:
            name_color = QColor(C.GREEN)
        else:
            name_color = QColor(C.TEXT)
        display_name = painter.fontMetrics().elidedText(
            entry.name,
            Qt.TextElideMode.ElideMiddle,
            int(name_width),
        )
        painter.setPen(QPen(name_color))
        painter.drawText(
            QRectF(name_left, rect.top(), name_width, rect.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            display_name,
        )

        painter.setFont(self.meta_font)
        meta_color = QColor(C.SELECTION_TEXT if selected else C.MUTED)
        if show_size:
            size_rect = QRectF(
                right_start,
                rect.top(),
                size_width,
                rect.height(),
            )
            painter.setPen(QPen(meta_color))
            painter.drawText(
                size_rect,
                int(
                    Qt.AlignmentFlag.AlignRight
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                "—" if entry.is_dir else _format_size(entry.size),
            )
        if show_modified:
            if self.sort_key == "created":
                meta_text = _format_modified(entry.created)
            elif self.sort_key == "type":
                meta_text = _kind_label(entry)
            else:
                meta_text = _format_modified(entry.modified)
            meta_text = painter.fontMetrics().elidedText(
                meta_text,
                Qt.TextElideMode.ElideRight,
                int(modified_width),
            )
            modified_rect = QRectF(
                right_start + size_width + (8 if show_size else 0),
                rect.top(),
                modified_width,
                rect.height(),
            )
            painter.setPen(
                QPen(
                    QColor(C.SELECTION_TEXT if selected else C.MUTED_DARK)
                )
            )
            painter.drawText(
                modified_rect,
                int(
                    Qt.AlignmentFlag.AlignRight
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                meta_text,
            )
        if terminal_theme():
            painter.setPen(QPen(QColor(C.BORDER_SOFT)))
            painter.drawLine(
                rect.left() + 6,
                rect.bottom(),
                rect.right() - 6,
                rect.bottom(),
            )
        painter.restore()

    def sizeHint(  # noqa: N802
        self, option: QStyleOptionViewItem, index: QModelIndex
    ) -> QSize:
        return QSize(0, 30)


class FileTableView(QTableView):
    enter_pressed = Signal()
    space_pressed = Signal()
    parent_pressed = Signal()
    search_requested = Signal()
    path_requested = Signal()
    cancel_requested = Signal()
    refresh_requested = Signal()
    select_all_requested = Signal()
    toggle_hidden_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(30)
        self.verticalHeader().setMinimumSectionSize(30)
        self.setStyleSheet(
            f"QTableView {{ background:{C.PANEL}; border:none;"
            f" outline:0; selection-background-color:transparent; }}"
        )

    def keyboardSearch(self, search: str) -> None:  # noqa: N802
        """Letters are commands in this chooser, not incremental search."""
        return

    def move_current(self, delta: int) -> None:
        model = self.model()
        if model is None or model.rowCount() == 0:
            return
        index = self.currentIndex()
        if not index.isValid():
            row = 0
        else:
            row = max(0, min(model.rowCount() - 1, index.row() + delta))
        self.setCurrentIndex(model.index(row, 0))
        self.scrollTo(model.index(row, 0))

    def move_to(self, row: int) -> None:
        model = self.model()
        if model is None or model.rowCount() == 0:
            return
        row = max(0, min(model.rowCount() - 1, row))
        self.setCurrentIndex(model.index(row, 0))
        self.scrollTo(model.index(row, 0))

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        text = event.text()
        modifiers = event.modifiers()
        control = bool(
            modifiers & Qt.KeyboardModifier.ControlModifier
        )
        plain = not (
            modifiers
            & (
                Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.AltModifier
                | Qt.KeyboardModifier.MetaModifier
            )
        )
        if key == Qt.Key.Key_A and control:
            self.select_all_requested.emit()
        elif key == Qt.Key.Key_H and control:
            self.toggle_hidden_requested.emit()
        elif key == Qt.Key.Key_Down or (plain and text == "j"):
            self.move_current(1)
        elif key == Qt.Key.Key_Up or (plain and text == "k"):
            self.move_current(-1)
        elif key == Qt.Key.Key_Home or (plain and text == "g"):
            self.move_to(0)
        elif key == Qt.Key.Key_End or (plain and text == "G"):
            model = self.model()
            if model is not None:
                self.move_to(model.rowCount() - 1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.enter_pressed.emit()
        elif key == Qt.Key.Key_Space:
            self.space_pressed.emit()
        elif key in (Qt.Key.Key_Backspace, Qt.Key.Key_Left) or (
            plain and text == "h"
        ):
            self.parent_pressed.emit()
        elif key == Qt.Key.Key_Right or (plain and text == "l"):
            self.enter_pressed.emit()
        elif key == Qt.Key.Key_Slash:
            self.search_requested.emit()
        elif key == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
        elif key == Qt.Key.Key_F5:
            self.refresh_requested.emit()
        elif key == Qt.Key.Key_PageDown:
            self.move_current(12)
        elif key == Qt.Key.Key_PageUp:
            self.move_current(-12)
        else:
            event.ignore()
            return
        event.accept()


class SidebarDelegate(QStyledItemDelegate):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.item_font = _mono_font(12, 500)
        self.header_font = _mono_font(9, 700)

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(option.rect)
        is_header = bool(index.data(HEADER_ROLE))
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if is_header:
            painter.setFont(self.header_font)
            painter.setPen(QPen(QColor(C.MUTED_DARK)))
            painter.drawText(
                rect.adjusted(10, 0, -6, 0),
                int(
                    Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                str(index.data(Qt.ItemDataRole.DisplayRole)).upper(),
            )
            painter.setPen(QPen(QColor(C.BORDER_SOFT)))
            painter.drawLine(
                rect.left() + 8,
                rect.bottom() - 1,
                rect.right() - 8,
                rect.bottom() - 1,
            )
            painter.restore()
            return
        if selected:
            painter.fillRect(rect, QColor(C.SELECTION))
        icon = index.data(ICON_ROLE) or "folder"
        icon_rect = QRectF(rect.left() + 10, rect.center().y() - 7, 14, 14)
        color = QColor(C.SELECTION_TEXT if selected else C.MUTED)
        if icon == "home":
            painter.setPen(QPen(color, 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(
                icon_rect.left() + 1,
                icon_rect.center().y(),
                icon_rect.center().x(),
                icon_rect.top() + 1,
            )
            painter.drawLine(
                icon_rect.center().x(),
                icon_rect.top() + 1,
                icon_rect.right() - 1,
                icon_rect.center().y(),
            )
            painter.drawRect(
                QRectF(
                    icon_rect.left() + 3,
                    icon_rect.center().y(),
                    icon_rect.width() - 6,
                    icon_rect.height() / 2 - 1,
                )
            )
        elif icon == "disk":
            painter.setPen(QPen(color, 1.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(icon_rect, 2, 2)
            painter.drawLine(
                icon_rect.left() + 3,
                icon_rect.center().y(),
                icon_rect.right() - 3,
                icon_rect.center().y(),
            )
        elif icon == "star":
            painter.setPen(QPen(color, 1.2))
            painter.drawPolygon(
                [
                    QPointF(icon_rect.center().x(), icon_rect.top() + 1),
                    QPointF(icon_rect.center().x() + 3, icon_rect.center().y() - 1),
                    QPointF(icon_rect.right() - 1, icon_rect.center().y()),
                    QPointF(icon_rect.center().x() + 3, icon_rect.bottom() - 3),
                    QPointF(icon_rect.center().x(), icon_rect.bottom() - 1),
                    QPointF(icon_rect.center().x() - 3, icon_rect.bottom() - 3),
                    QPointF(icon_rect.left() + 1, icon_rect.center().y()),
                    QPointF(icon_rect.center().x() - 3, icon_rect.center().y() - 1),
                ]
            )
        else:
            _draw_folder_icon(
                painter,
                icon_rect,
                QColor(C.GREEN if not selected else C.SELECTION_TEXT),
            )
        painter.setFont(self.item_font)
        painter.setPen(
            QPen(QColor(C.SELECTION_TEXT if selected else C.TEXT_SOFT))
        )
        painter.drawText(
            rect.adjusted(32, 0, -6, 0),
            int(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            ),
            painter.fontMetrics().elidedText(
                str(index.data(Qt.ItemDataRole.DisplayRole)),
                Qt.TextElideMode.ElideRight,
                int(rect.width() - 40),
            ),
        )
        painter.restore()

    def sizeHint(  # noqa: N802
        self, option: QStyleOptionViewItem, index: QModelIndex
    ) -> QSize:
        return QSize(0, 24 if index.data(HEADER_ROLE) else 28)


class SidebarList(QListWidget):
    navigate_requested = Signal(Path)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setItemDelegate(SidebarDelegate(self))
        self.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet(
            f"QListWidget {{ background:{C.PANEL}; border:none; outline:0; }}"
        )
        self.currentItemChanged.connect(self._current_changed)

    def add_header(self, label: str) -> None:
        item = QListWidgetItem(label)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setData(HEADER_ROLE, True)
        item.setSizeHint(QSize(0, 24))
        self.addItem(item)

    def add_path(self, label: str, path: Path, icon: str = "folder") -> None:
        item = QListWidgetItem(label)
        item.setData(PATH_ROLE, str(path))
        item.setData(ICON_ROLE, icon)
        item.setToolTip(str(path))
        item.setSizeHint(QSize(0, 28))
        self.addItem(item)

    def has_path(self, path: Path) -> bool:
        """Whether the sidebar already contains this folder."""
        try:
            target = str(path.resolve())
        except OSError:
            target = str(path)
        for row in range(self.count()):
            item = self.item(row)
            if item is None or item.data(HEADER_ROLE):
                continue
            raw = item.data(PATH_ROLE)
            if not raw:
                continue
            try:
                item_path = str(Path(raw).resolve())
            except OSError:
                item_path = str(raw)
            if item_path == target:
                return True
        return False

    def _current_changed(
        self, current: QListWidgetItem | None, previous: QListWidgetItem | None
    ) -> None:
        if current is None or current.data(HEADER_ROLE):
            return
        raw = current.data(PATH_ROLE)
        if raw:
            self.navigate_requested.emit(Path(raw))

    def select_path(self, path: Path) -> None:
        try:
            target = str(path.resolve())
        except OSError:
            target = str(path)
        self.blockSignals(True)
        try:
            best_row = -1
            best_length = -1
            for row in range(self.count()):
                item = self.item(row)
                if item is None or item.data(HEADER_ROLE):
                    continue
                raw = item.data(PATH_ROLE)
                if not raw:
                    continue
                try:
                    item_path = str(Path(raw).resolve())
                except OSError:
                    item_path = str(Path(raw))
                prefix = item_path.rstrip("/") + "/"
                if item_path == "/":
                    matches = target == "/"
                else:
                    matches = target == item_path or target.startswith(prefix)
                if matches and len(item_path) > best_length:
                    best_row = row
                    best_length = len(item_path)
            if best_row < 0:
                self.clearSelection()
                self.setCurrentRow(-1)
            else:
                self.setCurrentRow(best_row)
        finally:
            self.blockSignals(False)


class TuiPanel(QFrame):
    """A superfile-style panel with a coloured border and a small title."""

    def __init__(
        self,
        title: str,
        accent: str,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("TuiPanel")
        self.accent = accent
        self.active = False
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.header = QWidget(self)
        self.header.setObjectName("TuiPanelHeader")
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(8, 4, 8, 4)
        header_layout.setSpacing(8)
        self.title_label = QLabel(title.upper(), self.header)
        self.title_label.setObjectName("TuiPanelTitle")
        self.title_label.setFont(_mono_font(9, 700))
        header_layout.addWidget(self.title_label)
        header_layout.addStretch(1)
        self.right_label = QLabel("", self.header)
        self.right_label.setObjectName("TuiPanelRight")
        self.right_label.setFont(_mono_font(9, 500))
        header_layout.addWidget(self.right_label)
        outer.addWidget(self.header)
        self.body = QWidget(self)
        self.body.setObjectName("TuiPanelBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(8, 8, 8, 8)
        self.body_layout.setSpacing(6)
        outer.addWidget(self.body, 1)
        self._apply_style()

    def _apply_style(self) -> None:
        border = (
            self.accent
            if self.active
            else mix(C.PANEL, self.accent, 0.42)
        )
        self.setStyleSheet(
            f"""
            QFrame#TuiPanel {{
                background: {C.PANEL};
                border: 1px solid {border};
                border-radius: {radius(4)};
            }}
            QWidget#TuiPanelHeader {{
                background: {C.PANEL_RAISED};
                border-bottom: 1px solid {C.BORDER};
                border-top-left-radius: {radius(4)};
                border-top-right-radius: {radius(4)};
            }}
            QLabel#TuiPanelTitle {{
                color: {self.accent};
                background: transparent;
                letter-spacing: 1px;
            }}
            QLabel#TuiPanelRight {{
                color: {C.MUTED_DARK};
                background: transparent;
            }}
            QWidget#TuiPanelBody {{
                background: {C.PANEL};
                border: none;
            }}
            """
        )

    def set_active(self, active: bool) -> None:
        if self.active == active:
            return
        self.active = active
        self._apply_style()

    def set_right(self, text: str) -> None:
        self.right_label.setText(text)


class PathBar(QWidget):
    navigate_requested = Signal(str)
    refresh_requested = Signal()
    toggle_hidden_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.back_button = QToolButton(self)
        self.back_button.setText("←")
        self.back_button.setToolTip("Parent folder (Backspace)")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.setFont(_mono_font(13, 600))
        self.back_button.setStyleSheet(
            f"QToolButton {{ color:{C.ACCENT}; background:transparent;"
            f" border:none; padding:2px 4px; }}"
            f"QToolButton:hover {{ color:{C.ACCENT_LIGHT}; }}"
        )
        layout.addWidget(self.back_button)
        self.home_button = QToolButton(self)
        self.home_button.setText("⌂")
        self.home_button.setToolTip("Home folder")
        self.home_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_button.setFont(_mono_font(13, 600))
        self.home_button.setStyleSheet(
            f"QToolButton {{ color:{C.TITLE}; background:transparent;"
            f" border:none; padding:2px 4px; }}"
            f"QToolButton:hover {{ color:{C.ACCENT_LIGHT}; }}"
        )
        layout.addWidget(self.home_button)
        self.path_edit = QLineEdit(self)
        self.path_edit.setFont(_mono_font(12, 500))
        self.path_edit.setStyleSheet(
            f"QLineEdit {{ background:{C.PANEL}; color:{C.ACCENT};"
            f" border:1px solid {C.INPUT_BORDER}; border-radius:{radius(3)};"
            f" padding:4px 7px; selection-background-color:{C.SELECTION};"
            f" selection-color:{C.SELECTION_TEXT}; }}"
            f"QLineEdit:focus {{ border-color:{C.FOCUS_BORDER}; }}"
        )
        self.path_edit.setPlaceholderText("Path…  (Ctrl+L)")
        layout.addWidget(self.path_edit, 1)
        self.hidden_button = QToolButton(self)
        self.hidden_button.setText("◌")
        self.hidden_button.setToolTip("Show hidden files (Ctrl+H)")
        self.hidden_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hidden_button.setFont(_mono_font(12, 500))
        self.hidden_button.setStyleSheet(
            f"QToolButton {{ color:{C.MUTED}; background:transparent;"
            f" border:none; padding:2px 4px; }}"
            f"QToolButton:hover {{ color:{C.ACCENT}; }}"
        )
        layout.addWidget(self.hidden_button)
        self.refresh_button = QToolButton(self)
        self.refresh_button.setText("↻")
        self.refresh_button.setToolTip("Refresh (F5)")
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.setFont(_mono_font(12, 500))
        self.refresh_button.setStyleSheet(
            f"QToolButton {{ color:{C.MUTED}; background:transparent;"
            f" border:none; padding:2px 4px; }}"
            f"QToolButton:hover {{ color:{C.ACCENT}; }}"
        )
        layout.addWidget(self.refresh_button)
        self.path_edit.returnPressed.connect(
            lambda: self.navigate_requested.emit(self.path_edit.text())
        )
        self.back_button.clicked.connect(
            lambda: self.navigate_requested.emit("..")
        )
        self.refresh_button.clicked.connect(self.refresh_requested)
        self.hidden_button.clicked.connect(self.toggle_hidden_requested)

    def set_path(self, path: Path) -> None:
        self.path_edit.blockSignals(True)
        self.path_edit.setText(str(path))
        self.path_edit.blockSignals(False)
        self.path_edit.setCursorPosition(len(self.path_edit.text()))


class PreviewImage(QWidget):
    """Paint an image centred and scaled to fit, without distortion."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmap = QPixmap()

    def set_image(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.update()

    def clear_image(self) -> None:
        self._pixmap = QPixmap()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._pixmap.isNull():
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(C.PANEL))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        target = self._pixmap.size().scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatio
        )
        rect = QRectF(0, 0, target.width(), target.height())
        rect.moveCenter(QRectF(self.rect()).center())
        painter.drawPixmap(
            rect, self._pixmap, QRectF(self._pixmap.rect())
        )
        painter.end()


class PreviewPane(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._entry: FileEntry | None = None
        self._current_dir = Path.home()
        self.stack = QStackedWidget(self)
        self.stack.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stack)
        self.empty = QWidget(self)
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setContentsMargins(8, 8, 8, 8)
        empty_layout.setSpacing(8)
        self.empty_title = QLabel("No file selected", self.empty)
        self.empty_title.setFont(_mono_font(12, 600))
        self.empty_title.setStyleSheet(f"color:{C.MUTED};")
        empty_layout.addWidget(self.empty_title)
        self.empty_hint = QLabel(
            "Use ↑/↓ or j/k to move, Enter to open a folder.", self.empty
        )
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setFont(_mono_font(10, 400))
        self.empty_hint.setStyleSheet(f"color:{C.MUTED_DARK};")
        empty_layout.addWidget(self.empty_hint)
        empty_layout.addStretch(1)
        self.image_label = PreviewImage(self)
        self.image_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.image_label.setStyleSheet(f"background:{C.PANEL};")
        self.text_view = QPlainTextEdit(self)
        self.text_view.setReadOnly(True)
        self.text_view.setFont(_mono_font(10, 400))
        self.text_view.setStyleSheet(
            f"QPlainTextEdit {{ background:{C.PANEL}; color:{C.TEXT_SOFT};"
            f" border:none; padding:2px; }}"
        )
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.image_label)
        self.stack.addWidget(self.text_view)
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(80)
        self._render_timer.timeout.connect(self._render)

    def show_entry(self, entry: FileEntry | None, current_dir: Path) -> None:
        previous = self._entry
        self._entry = entry
        self._current_dir = current_dir
        if (
            entry is None
            or entry.is_dir
            or previous is None
            or previous.is_dir
        ):
            self._render_timer.stop()
            self._render()
        else:
            self._render_timer.start()

    def _render(self) -> None:
        entry = self._entry
        if entry is None or entry.is_dir:
            self.stack.setCurrentWidget(self.empty)
            if entry is None:
                self.empty_title.setText("No file selected")
                self.empty_hint.setText(
                    "Use ↑/↓ or j/k to move, Enter to open a folder."
                )
            else:
                self.empty_title.setText(entry.name)
                self.empty_hint.setText(
                    "Folder selected. Enter or → browses it; "
                    "Choose folder selects the current folder."
                )
            return
        if entry.kind == "image" and entry.size <= 32 * 1024 * 1024:
            if self._show_image(entry):
                return
        if entry.kind == "pdf" and entry.size <= 64 * 1024 * 1024:
            text = self._pdf_text(entry)
            if text:
                self._set_text(text)
                return
        if entry.kind in {"text", "spreadsheet"} and entry.size <= 2 * 1024 * 1024:
            try:
                text = entry.path.read_text(
                    encoding="utf-8", errors="replace"
                )
            except OSError:
                text = ""
            if text:
                self._set_text(text)
                return
        self.stack.setCurrentWidget(self.empty)
        self.empty_title.setText(f"{entry.name}")
        self.empty_hint.setText(
            f"{_kind_label(entry)} — no inline preview for this file."
        )

    def _set_text(self, text: str) -> None:
        limited = "\n".join(text.splitlines()[:400])
        if len(limited) > 60000:
            limited = limited[:60000] + "\n…"
        self.text_view.setPlainText(limited)
        self.stack.setCurrentWidget(self.text_view)
        self.text_view.verticalScrollBar().setValue(0)

    def _show_image(self, entry: FileEntry) -> bool:
        reader = QImageReader(str(entry.path))
        reader.setAutoTransform(True)
        size = reader.size()
        if not size.isValid():
            return False
        available = QSize(1600, 1200)
        if (
            size.width() > available.width()
            or size.height() > available.height()
        ):
            reader.setScaledSize(
                size.scaled(
                    available, Qt.AspectRatioMode.KeepAspectRatio
                )
            )
        image = reader.read()
        if image.isNull():
            return False
        self.image_label.set_image(QPixmap.fromImage(image))
        self.stack.setCurrentWidget(self.image_label)
        return True

    def _pdf_text(self, entry: FileEntry) -> str:
        try:
            with entry.path.open("rb") as handle:
                if handle.read(5) != b"%PDF-":
                    return ""
        except OSError:
            return ""
        try:
            from pypdf import PdfReader
        except ImportError:
            return ""
        try:
            reader = PdfReader(str(entry.path))
            if not reader.pages:
                return ""
            text = reader.pages[0].extract_text() or ""
        except Exception:
            return ""
        return text.strip()

class MetadataPane(QWidget):
    FIELDS = ("Name", "Type", "Size", "Created", "Modified", "Path")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.values: dict[str, QLabel] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        for field in self.FIELDS:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            label = QLabel(field, self)
            label.setFont(_mono_font(9, 700))
            label.setStyleSheet(f"color:{C.MUTED_DARK};")
            label.setFixedWidth(62)
            value = QLabel("—", self)
            value.setFont(_mono_font(10, 400))
            value.setStyleSheet(f"color:{C.TEXT_SOFT};")
            value.setWordWrap(True)
            value.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            row.addWidget(label, 0)
            row.addWidget(value, 1)
            layout.addLayout(row)
            self.values[field] = value
        layout.addStretch(1)

    def show_entry(
        self, entry: FileEntry | None, current_dir: Path
    ) -> None:
        target = entry if entry is not None else None
        if target is None:
            self.values["Name"].setText(current_dir.name or str(current_dir))
            self.values["Type"].setText("Folder")
            self.values["Size"].setText("—")
            self.values["Created"].setText("—")
            self.values["Modified"].setText("—")
            self.values["Path"].setText(str(current_dir))
            return
        self.values["Name"].setText(target.name)
        self.values["Type"].setText(_kind_label(target))
        self.values["Size"].setText(
            "—" if target.is_dir else _format_size(target.size)
        )
        self.values["Created"].setText(_format_modified(target.created))
        self.values["Modified"].setText(_format_modified(target.modified))
        self.values["Path"].setText(str(target.path))


class FileChooserDialog(QDialog):
    """A modal file chooser with a superfile-inspired layout."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        title: str = "Choose a file",
        start: str | Path = Path.home(),
        filters: str = "All files (*)",
        multiple: bool = False,
        save: bool = False,
        directory: bool = False,
        suggested_name: str = "",
        default_suffix: str = "",
        key: str = "",
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumSize(820, 520)
        self.setSizeGripEnabled(True)
        self._title = title
        self._directory = directory
        self._multiple = multiple and not directory
        self._save = save and not directory
        self._default_suffix = default_suffix
        self._suggested_name = suggested_name
        self._key = key.strip()
        self._show_hidden = False
        self._sort_key = "name"
        self._sort_desc = False
        if self._key:
            remembered_sort = chooser_sort(self._key)
            if remembered_sort is not None:
                self._sort_key, self._sort_desc = remembered_sort
        self._entries: list[FileEntry] = []
        self._visible: list[FileEntry] = []
        self._bookmark_rows: list[int] = []
        self._checked: set[Path] = set()
        self._name_edited = False
        self.result_paths: list[Path] = []
        self._filters = _parse_filters(filters)

        start_path = Path(start).expanduser()
        remembered = (
            last_chooser_location(self._key) if self._key else None
        )
        if remembered is not None:
            start_path = remembered
        initial_file: Path | None = None
        if self._save:
            suggested = Path(suggested_name).expanduser()
            if suggested.is_absolute():
                initial_file = suggested
                self.current_dir = suggested.parent
            else:
                self.current_dir = (
                    start_path if start_path.is_dir() else start_path.parent
                )
                if suggested_name:
                    initial_file = self.current_dir / suggested_name
        else:
            if start_path.is_file():
                initial_file = start_path
                self.current_dir = start_path.parent
            else:
                self.current_dir = start_path if start_path.is_dir() else Path.home()
        if not self.current_dir.is_dir():
            self.current_dir = Path.home()

        if initial_file is not None:
            try:
                initial_file = initial_file.resolve()
            except OSError:
                pass
        self.setStyleSheet(f"QDialog {{ background:{C.BG}; }}")
        self._build_ui(initial_file)
        self._install_shortcuts()
        self.resize(1180, 740)
        self._fit_to_screen()
        self.navigate(self.current_dir, select_path=initial_file)
        self._select_first_bookmark()
        if self._save and initial_file is not None:
            self.filename_edit.setText(initial_file.name)
        self._update_footer()

    # ------------------------------------------------------------------ UI
    def _build_ui(self, initial_file: Path | None) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 10)
        root.setSpacing(8)

        main = QHBoxLayout()
        main.setSpacing(8)

        self.sidebar_panel = TuiPanel("LetoBank", C.ORANGE, self)
        self.sidebar = SidebarList(self.sidebar_panel.body)
        self.sidebar_panel.body_layout.addWidget(self.sidebar)
        self.sidebar_panel.setMinimumWidth(190)
        self.sidebar_panel.setMaximumWidth(240)
        main.addWidget(self.sidebar_panel, 0)
        self._populate_sidebar()

        self.browser_panel = TuiPanel("Browser", C.ACCENT, self)
        self.browser_panel.set_active(True)
        self.path_bar = PathBar(self.browser_panel.body)
        self.browser_panel.body_layout.addWidget(self.path_bar)
        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        search_label = QLabel(self.browser_panel.body)
        search_label.setPixmap(_search_pixmap(14))
        search_label.setFixedSize(16, 16)
        search_row.addWidget(search_label)
        self.search_edit = QLineEdit(self.browser_panel.body)
        self.search_edit.setFont(_mono_font(11, 400))
        self.search_edit.setPlaceholderText("Type something…  (/)")
        self.search_edit.setStyleSheet(
            f"QLineEdit {{ background:{C.INPUT_BG}; color:{C.TEXT};"
            f" border:1px solid {C.INPUT_BORDER}; border-radius:{radius(3)};"
            f" padding:4px 7px; selection-background-color:{C.SELECTION};"
            f" selection-color:{C.SELECTION_TEXT}; }}"
            f"QLineEdit:focus {{ border-color:{C.FOCUS_BORDER}; }}"
        )
        search_row.addWidget(self.search_edit, 1)
        self.filter_combo = QComboBox(self.browser_panel.body)
        self.filter_combo.setFont(_mono_font(10, 500))
        for label, patterns in self._filters:
            self.filter_combo.addItem(label, patterns)
        self.filter_combo.setMinimumWidth(130)
        self.filter_combo.setVisible(not self._directory)
        search_row.addWidget(self.filter_combo)
        self.sort_combo = QComboBox(self.browser_panel.body)
        self.sort_combo.setFont(_mono_font(10, 500))
        self.sort_combo.addItem("Name", "name")
        self.sort_combo.addItem("Size", "size")
        self.sort_combo.addItem("Modified", "modified")
        self.sort_combo.addItem("Created", "created")
        self.sort_combo.addItem("Type", "type")
        sort_index = self.sort_combo.findData(self._sort_key)
        if sort_index >= 0:
            self.sort_combo.setCurrentIndex(sort_index)
        self.sort_combo.setMinimumWidth(96)
        search_row.addWidget(self.sort_combo)
        self.sort_order_button = QToolButton(self.browser_panel.body)
        self.sort_order_button.setText("↓" if self._sort_desc else "↑")
        self.sort_order_button.setToolTip("Toggle sort order")
        self.sort_order_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sort_order_button.setFont(_mono_font(11, 600))
        self.sort_order_button.setStyleSheet(
            f"QToolButton {{ color:{C.ACCENT}; background:transparent;"
            f" border:none; padding:2px 4px; }}"
            f"QToolButton:hover {{ color:{C.ACCENT_LIGHT}; }}"
        )
        search_row.addWidget(self.sort_order_button)
        self.browser_panel.body_layout.addLayout(search_row)

        self.model = FileListModel(self)
        self.table = FileTableView(self.browser_panel.body)
        self.table.setModel(self.model)
        self.row_delegate = FileRowDelegate(self.table, self._multiple)
        self.row_delegate.set_sort_key(self._sort_key)
        self.table.setItemDelegate(self.row_delegate)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setStretchLastSection(True)
        self.browser_panel.body_layout.addWidget(self.table, 1)

        self.browser_footer = QHBoxLayout()
        self.browser_footer.setSpacing(8)
        self.browser_footer_label = QLabel("", self.browser_panel.body)
        self.browser_footer_label.setFont(_mono_font(9, 500))
        self.browser_footer_label.setStyleSheet(f"color:{C.MUTED_DARK};")
        self.browser_footer.addWidget(self.browser_footer_label)
        self.browser_footer.addStretch(1)
        self.position_label = QLabel("", self.browser_panel.body)
        self.position_label.setFont(_mono_font(9, 500))
        self.position_label.setStyleSheet(f"color:{C.MUTED_DARK};")
        self.browser_footer.addWidget(self.position_label)
        self.browser_panel.body_layout.addLayout(self.browser_footer)
        main.addWidget(self.browser_panel, 1)

        right = QVBoxLayout()
        right.setSpacing(8)
        self.preview_panel = TuiPanel("Preview", C.GREEN, self)
        self.preview = PreviewPane(self.preview_panel.body)
        self.preview_panel.body_layout.addWidget(self.preview)
        right.addWidget(self.preview_panel, 1)
        self.metadata_panel = TuiPanel("Metadata", C.INFO, self)
        self.metadata = MetadataPane(self.metadata_panel.body)
        self.metadata_panel.body_layout.addWidget(self.metadata)
        self.metadata_panel.setFixedHeight(210)
        right.addWidget(self.metadata_panel, 0)
        right_wrap = QWidget(self)
        right_wrap.setLayout(right)
        right_wrap.setMinimumWidth(280)
        right_wrap.setMaximumWidth(380)
        main.addWidget(right_wrap, 0)

        root.addLayout(main, 1)

        if self._save:
            name_row = QHBoxLayout()
            name_row.setSpacing(8)
            name_label = QLabel("File name", self)
            name_label.setFont(_mono_font(10, 600))
            name_label.setStyleSheet(f"color:{C.MUTED};")
            name_row.addWidget(name_label)
            self.filename_edit = QLineEdit(self)
            self.filename_edit.setFont(_mono_font(11, 500))
            self.filename_edit.setStyleSheet(
                f"QLineEdit {{ background:{C.INPUT_BG}; color:{C.TEXT};"
                f" border:1px solid {C.INPUT_BORDER};"
                f" border-radius:{radius(3)}; padding:5px 7px;"
                f" selection-background-color:{C.SELECTION};"
                f" selection-color:{C.SELECTION_TEXT}; }}"
                f"QLineEdit:focus {{ border-color:{C.FOCUS_BORDER}; }}"
            )
            if self._suggested_name:
                self.filename_edit.setText(Path(self._suggested_name).name)
            name_row.addWidget(self.filename_edit, 1)
            root.addLayout(name_row)
        else:
            self.filename_edit = None

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.status_label = QLabel("", self)
        self.status_label.setFont(_mono_font(10, 400))
        self.status_label.setStyleSheet(f"color:{C.MUTED};")
        self.status_label.setWordWrap(True)
        action_row.addWidget(self.status_label, 1)
        self.new_folder_button = QPushButton("New folder", self)
        self.new_folder_button.setFont(_mono_font(10, 500))
        self.new_folder_button.setCursor(
            Qt.CursorShape.PointingHandCursor
        )
        self.new_folder_button.setAutoDefault(False)
        self.new_folder_button.setToolTip(
            "Create a folder (Ctrl+Shift+N)"
        )
        self.new_folder_button.clicked.connect(self._create_folder)
        action_row.addWidget(self.new_folder_button)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.setFont(_mono_font(10, 500))
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self._cancel)
        action_row.addWidget(self.cancel_button)
        self.accept_button = QPushButton(
            "Choose folder"
            if self._directory
            else ("Save" if self._save else "Open"),
            self,
        )
        self.accept_button.setFont(_mono_font(10, 600))
        self.accept_button.setProperty("role", "primary")
        self.accept_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.accept_button.setDefault(False)
        self.accept_button.setAutoDefault(False)
        self.accept_button.clicked.connect(self.accept)
        action_row.addWidget(self.accept_button)
        root.addLayout(action_row)

        if self._directory:
            hint_text = (
                "↑↓/jk move   ⏎/→ open folder   ←/h parent   "
                "/ search   Ctrl+L path   Ctrl+H hidden   "
                "Ctrl+B bookmark   Alt+S sidebar   Ctrl+Shift+N new folder   "
                "F5 refresh   esc cancel"
            )
        else:
            hint_text = (
                "↑↓/jk move   ⏎/→ open   ←/h parent   space select   "
                "Ctrl+A all   / search   Ctrl+L path   Ctrl+H hidden   "
                "Ctrl+B bookmark   Alt+S sidebar   Ctrl+Shift+N new folder   "
                "F5 refresh   esc cancel"
            )
        hints = QLabel(hint_text, self)
        hints.setFont(_mono_font(9, 400))
        hints.setStyleSheet(f"color:{C.MUTED_DARK};")
        hints.setWordWrap(True)
        root.addWidget(hints)

        self.path_bar.home_button.clicked.connect(
            lambda: self.navigate(Path.home())
        )
        self.path_bar.navigate_requested.connect(self._navigate_from_text)
        self.path_bar.refresh_requested.connect(self.refresh)
        self.path_bar.toggle_hidden_requested.connect(self._toggle_hidden)
        self.search_edit.textChanged.connect(
            lambda _text: self._rebuild_visible()
        )
        self.search_edit.returnPressed.connect(self.table.setFocus)
        self.filter_combo.currentIndexChanged.connect(
            lambda _index: self._rebuild_visible()
        )
        self.sort_combo.currentIndexChanged.connect(
            lambda _index: self._sort_changed()
        )
        self.sort_order_button.clicked.connect(self._toggle_sort_order)
        self.sidebar.navigate_requested.connect(self.navigate)
        self.sidebar.itemActivated.connect(lambda _item: self.table.setFocus())
        self.table.enter_pressed.connect(self._activate_current)
        self.table.space_pressed.connect(self._toggle_current)
        self.table.parent_pressed.connect(self.go_up)
        self.table.search_requested.connect(self._focus_search)
        self.table.path_requested.connect(self._focus_path)
        self.table.cancel_requested.connect(self._cancel)
        self.table.refresh_requested.connect(self.refresh)
        self.table.select_all_requested.connect(self._check_all)
        self.table.toggle_hidden_requested.connect(self._toggle_hidden)
        self.table.doubleClicked.connect(self._double_clicked)
        self.table.selectionModel().currentRowChanged.connect(
            self._current_changed
        )
        if self.filename_edit is not None:
            self.filename_edit.returnPressed.connect(self.accept)
            self.filename_edit.textEdited.connect(self._name_changed)
            self.filename_edit.textChanged.connect(
                lambda _text: self._update_footer()
            )

    def _install_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self._focus_path)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Ctrl+H"), self, activated=self._toggle_hidden)
        QShortcut(
            QKeySequence("Ctrl+B"),
            self,
            activated=self._toggle_bookmark,
        )
        QShortcut(
            QKeySequence("Alt+S"),
            self,
            activated=self._focus_sidebar,
        )
        QShortcut(
            QKeySequence("Ctrl+Shift+N"),
            self,
            activated=self._create_folder,
        )
        QShortcut(QKeySequence("F5"), self, activated=self.refresh)
        QShortcut(QKeySequence("Escape"), self, activated=self._cancel)

    def _fit_to_screen(self) -> None:
        screen = self.parentWidget().screen() if self.parentWidget() else self.screen()
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        width = min(self.width(), max(820, available.width() - 64))
        height = min(self.height(), max(520, available.height() - 64))
        self.resize(width, height)

    @staticmethod
    def _is_useful_volume(root: str) -> bool:
        if root in {"", "/"}:
            return True
        if root.startswith(("/run/media/", "/media/", "/mnt/")):
            return True
        if root == "/run":
            return False
        if root.startswith(
            (
                "/run/",
                "/var/",
                "/tmp",
                "/sys",
                "/proc",
                "/dev",
                "/snap",
                "/home",
            )
        ):
            return False
        return True

    def _populate_sidebar(self) -> None:
        self.sidebar.clear()
        self._bookmark_rows = []
        bookmarks = chooser_bookmarks()
        if bookmarks:
            self.sidebar.add_header("Bookmarks")
            for path in bookmarks:
                self._bookmark_rows.append(self.sidebar.count())
                self.sidebar.add_path(path.name or str(path), path, "star")
        self.sidebar.add_header("Quick Access")
        home = Path.home()
        shortcuts = [
            ("Home", home, "home"),
            ("Desktop", home / "Desktop", "folder"),
            ("Downloads", home / "Downloads", "folder"),
            ("Documents", home / "Documents", "folder"),
            ("Pictures", home / "Pictures", "folder"),
            ("Videos", home / "Videos", "folder"),
            ("Music", home / "Music", "folder"),
            ("Templates", home / "Templates", "folder"),
        ]
        for label, path, icon in shortcuts:
            if path.is_dir():
                self.sidebar.add_path(label, path, icon)
        self.sidebar.add_header("Disks")
        seen: set[str] = set()
        for storage in QStorageInfo.mountedVolumes():
            if not storage.isValid() or not storage.isReady():
                continue
            root = storage.rootPath()
            if not root or root in seen:
                continue
            if not self._is_useful_volume(root):
                continue
            seen.add(root)
            label = storage.displayName() or root
            if root == "/":
                label = "Root"
            self.sidebar.add_path(label, Path(root), "disk")

    # ------------------------------------------------------------- data
    def navigate(
        self, path: str | Path, select_path: Path | None = None
    ) -> None:
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = self.current_dir / target
        try:
            target = target.resolve()
        except OSError:
            pass
        if not target.is_dir():
            self._set_status(f"Not a folder: {target}", C.RED_BAR)
            return
        self.current_dir = target
        self._checked.clear()
        self.model.set_checked(self._checked)
        self.path_bar.set_path(target)
        self.sidebar.select_path(target)
        self._load_entries()
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self._rebuild_visible(select_path=select_path)
        self._set_status("")
        if not self.sidebar.hasFocus():
            self.table.setFocus()

    def _load_entries(self) -> None:
        entries: list[FileEntry] = []
        try:
            children = list(self.current_dir.iterdir())
        except OSError as exc:
            self._set_status(str(exc), C.RED_BAR)
            self._entries = []
            return
        for child in children[:20000]:
            entries.append(_entry_from_path(child))
        self._entries = entries

    def refresh(self) -> None:
        self._load_entries()
        self._rebuild_visible()

    def _rebuild_visible(self, select_path: Path | None = None) -> None:
        query = fold_search(self.search_edit.text().strip())
        patterns = self.filter_combo.currentData() or ["*"]
        visible = [
            entry
            for entry in self._entries
            if (self._show_hidden or not entry.hidden)
            and _matches_filter(entry, patterns)
            and (not query or query in fold_search(entry.name))
        ]
        if self._directory:
            visible = [entry for entry in visible if entry.is_dir]
        directories = [entry for entry in visible if entry.is_dir]
        files = [entry for entry in visible if not entry.is_dir]
        directories.sort(
            key=lambda entry: _natural_key(entry.name),
            reverse=self._sort_desc,
        )
        if self._sort_key == "size":
            files.sort(key=lambda entry: entry.size, reverse=self._sort_desc)
        elif self._sort_key == "modified":
            files.sort(
                key=lambda entry: entry.modified, reverse=self._sort_desc
            )
        elif self._sort_key == "created":
            files.sort(
                key=lambda entry: entry.created, reverse=self._sort_desc
            )
        elif self._sort_key == "type":
            files.sort(
                key=lambda entry: (entry.kind, _natural_key(entry.name)),
                reverse=self._sort_desc,
            )
        else:
            files.sort(
                key=lambda entry: _natural_key(entry.name),
                reverse=self._sort_desc,
            )
        self._visible = directories + files
        previous = self._current_entry_path()
        self.model.set_entries(self._visible)
        self.model.set_checked(self._checked)
        if self._visible:
            row = 0
            wanted = select_path or previous
            if wanted is not None:
                for index, entry in enumerate(self._visible):
                    if entry.path == wanted:
                        row = index
                        break
            self.table.setCurrentIndex(self.model.index(row, 0))
            self.table.scrollTo(self.model.index(row, 0))
        else:
            self.table.clearSelection()
        self.path_bar.set_path(self.current_dir)
        self.sidebar.select_path(self.current_dir)
        self._update_footer()
        self._update_preview()

    def _current_entry_path(self) -> Path | None:
        entry = self._current_entry()
        return entry.path if entry is not None else None

    def _current_entry(self) -> FileEntry | None:
        index = self.table.currentIndex()
        if not index.isValid():
            return None
        row = index.row()
        if 0 <= row < len(self._visible):
            return self._visible[row]
        return None

    # ---------------------------------------------------------- actions
    def go_up(self) -> None:
        parent = self.current_dir.parent
        if parent != self.current_dir:
            self.navigate(parent)

    def _navigate_from_text(self, text: str) -> None:
        raw = text.strip()
        if not raw:
            return
        if raw == "..":
            self.go_up()
            return
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.current_dir / path
        if path.is_file():
            self.navigate(path.parent, select_path=path)
        else:
            self.navigate(path)

    def _double_clicked(self, index: QModelIndex) -> None:
        entry = index.data(ENTRY_ROLE)
        if entry is None:
            return
        if entry.is_dir:
            self.navigate(entry.path)
        else:
            self._activate_entry(entry)

    def _activate_current(self) -> None:
        entry = self._current_entry()
        if self._directory:
            if entry is not None and entry.is_dir:
                self.navigate(entry.path)
            else:
                self.accept()
            return
        if entry is None:
            return
        if entry.is_dir:
            self.navigate(entry.path)
        else:
            self._activate_entry(entry)

    def _activate_entry(self, entry: FileEntry) -> None:
        if self._directory:
            if entry.is_dir:
                self.navigate(entry.path)
            else:
                self.accept()
            return
        if self._save:
            if self.filename_edit is not None:
                self.filename_edit.setText(entry.name)
                self._name_edited = False
            self.accept()
        elif self._multiple and self._checked:
            self.accept()
        else:
            self.result_paths = [entry.path]
            super().accept()

    def _toggle_current(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        if entry.is_dir:
            self.navigate(entry.path)
            return
        if not self._multiple:
            self.table.move_current(1)
            return
        row = self.table.currentIndex().row()
        self.model.toggle_checked(row)
        self._checked = set(self.model.checked)
        self.table.move_current(1)
        self._update_footer()

    def _check_all(self) -> None:
        if not self._multiple:
            return
        self._checked = {
            entry.path for entry in self._visible if not entry.is_dir
        }
        self.model.set_checked(self._checked)
        self._update_footer()

    def _current_changed(
        self, current: QModelIndex, previous: QModelIndex
    ) -> None:
        entry = self._current_entry()
        if (
            self._save
            and entry is not None
            and not entry.is_dir
            and self.filename_edit is not None
            and not self._name_edited
        ):
            self.filename_edit.setText(entry.name)
        self._update_footer()
        self._update_preview()

    def _name_changed(self, text: str) -> None:
        self._name_edited = True

    def _focus_search(self) -> None:
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def _focus_path(self) -> None:
        self.path_bar.path_edit.setFocus()
        self.path_bar.path_edit.selectAll()

    def _select_first_bookmark(self) -> bool:
        if not self._bookmark_rows:
            return False
        row = self._bookmark_rows[0]
        item = self.sidebar.item(row)
        if item is None:
            return False
        self.sidebar.blockSignals(True)
        try:
            self.sidebar.setCurrentRow(row)
            self.sidebar.scrollToItem(item)
        finally:
            self.sidebar.blockSignals(False)
        return True

    def _focus_sidebar(self) -> None:
        current = self.sidebar.currentItem()
        if current is None or current.data(HEADER_ROLE):
            self.sidebar.select_path(self.current_dir)
        self.sidebar.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _create_folder(self) -> None:
        name, accepted = QInputDialog.getText(
            self, "New folder", "Folder name:"
        )
        if not accepted:
            return
        name = name.strip()
        if not name:
            return
        if (
            name in {".", ".."}
            or Path(name).name != name
            or any(ord(character) < 32 for character in name)
        ):
            QMessageBox.warning(
                self,
                "New folder",
                "Enter one folder name without slashes or control characters.",
            )
            return
        if os.name == "nt":
            invalid = set('<>:"/\\|?*')
            if any(character in invalid for character in name) or name.endswith(
                (" ", ".")
            ):
                QMessageBox.warning(
                    self,
                    "New folder",
                    "That folder name is not valid on Windows.",
                )
                return
        target = self.current_dir / name
        if target.exists():
            QMessageBox.warning(
                self,
                "New folder",
                f"“{name}” already exists in this folder.",
            )
            return
        try:
            target.mkdir()
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Could not create folder",
                f"{target}\n\n{exc}",
            )
            return
        if self._directory:
            self.navigate(target)
            self._set_status(f"Created folder {name}", C.GREEN)
            return
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        if name.startswith(".") and not self._show_hidden:
            self._show_hidden = True
            self.path_bar.hidden_button.setText("●")
        self._load_entries()
        self._rebuild_visible(select_path=target)
        self._set_status(f"Created folder {name}", C.GREEN)

    def _toggle_hidden(self) -> None:
        self._show_hidden = not self._show_hidden
        self.path_bar.hidden_button.setText("●" if self._show_hidden else "◌")
        self._rebuild_visible()

    def _toggle_bookmark(self) -> None:
        """Pin or unpin the current folder in the sidebar."""
        path = self.current_dir
        if remove_chooser_bookmark(path):
            self._populate_sidebar()
            self.sidebar.select_path(path)
            self._set_status(f"Removed bookmark: {path}", C.MUTED)
            return
        if self.sidebar.has_path(path):
            self._set_status(f"Already in sidebar: {path}", C.MUTED)
            return
        if add_chooser_bookmark(path):
            self._populate_sidebar()
            self.sidebar.select_path(path)
            self._set_status(f"Bookmark added: {path}", C.GREEN)
            return
        self._set_status(f"Could not bookmark: {path}", C.RED_BAR)

    def _sort_changed(self) -> None:
        self._sort_key = self.sort_combo.currentData() or "name"
        self._remember_sort()
        self.row_delegate.set_sort_key(self._sort_key)
        self._rebuild_visible()

    def _toggle_sort_order(self) -> None:
        self._sort_desc = not self._sort_desc
        self.sort_order_button.setText("↓" if self._sort_desc else "↑")
        self._remember_sort()
        self._rebuild_visible()

    def _remember_sort(self) -> None:
        if not self._key:
            return
        try:
            remember_chooser_sort(
                self._key, self._sort_key, self._sort_desc
            )
        except OSError:
            pass

    def _update_footer(self) -> None:
        total = len(self._visible)
        selected = len(
            [
                entry
                for entry in self._visible
                if entry.path in self._checked and not entry.is_dir
            ]
        )
        if self._directory:
            self.browser_footer_label.setText(f"{total} folders")
        elif self._multiple:
            self.browser_footer_label.setText(
                f"{total} items"
                + (f" · {selected} selected" if selected else "")
            )
        else:
            self.browser_footer_label.setText(f"{total} items")
        index = self.table.currentIndex()
        current = index.row() + 1 if index.isValid() and total else 0
        self.position_label.setText(f"{current}/{total}")
        if self._directory:
            self.accept_button.setText("Choose folder")
            self.accept_button.setEnabled(True)
        elif self._save:
            self.accept_button.setText("Save")
            if self.filename_edit is not None:
                self.accept_button.setEnabled(
                    bool(self.filename_edit.text().strip())
                )
        else:
            if self._multiple:
                self.accept_button.setText(
                    f"Open {selected} files" if selected else "Open"
                )
            else:
                self.accept_button.setText("Open")
            entry = self._current_entry()
            self.accept_button.setEnabled(
                bool(selected)
                or (entry is not None and not entry.is_dir)
            )

    def _update_preview(self) -> None:
        entry = self._current_entry()
        self.preview.show_entry(entry, self.current_dir)
        self.metadata.show_entry(entry, self.current_dir)

    def _set_status(self, text: str, color: str | None = None) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(
            f"color:{color or C.MUTED};"
        )

    def _remember_target(self, path: Path) -> None:
        if not self._key:
            return
        try:
            remember_chooser_location(self._key, path)
        except OSError:
            pass

    # ------------------------------------------------------------ accept
    def accept(self) -> None:  # noqa: N802
        if self.result_paths:
            return
        if self._directory:
            self.result_paths = [self.current_dir]
            self._remember_target(self.current_dir)
            super().accept()
            return
        if self._save:
            self._accept_save()
            return
        checked = [
            entry.path
            for entry in self._visible
            if entry.path in self._checked and not entry.is_dir
        ]
        if self._multiple and checked:
            self.result_paths = checked
            self._remember_target(checked[0])
            super().accept()
            return
        entry = self._current_entry()
        if entry is None:
            self._set_status("Select a file first.", C.ORANGE)
            return
        if entry.is_dir:
            self.navigate(entry.path)
            return
        self.result_paths = [entry.path]
        self._remember_target(entry.path)
        super().accept()

    def _accept_save(self) -> None:
        if self.filename_edit is None:
            return
        name = self.filename_edit.text().strip()
        if not name:
            self._set_status("Enter a file name.", C.ORANGE)
            self.filename_edit.setFocus()
            return
        target = Path(name).expanduser()
        if not target.is_absolute():
            target = self.current_dir / target
        if self._default_suffix and not target.suffix:
            target = target.with_name(target.name + self._default_suffix)
        if target.is_dir():
            self._set_status("That is a folder, not a file.", C.ORANGE)
            return
        if target.exists():
            answer = QMessageBox.question(
                self,
                "Replace file",
                f"“{target.name}” already exists in this folder. Replace it?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.result_paths = [target]
        self._remember_target(target)
        super().accept()

    def _cancel(self) -> None:
        if self.search_edit.text():
            self.search_edit.clear()
            return
        if self.path_bar.path_edit.hasFocus():
            if (
                self.path_bar.path_edit.text().strip()
                != str(self.current_dir)
            ):
                self.path_bar.set_path(self.current_dir)
                self.table.setFocus()
                return
        self.result_paths = []
        self.reject()

    # ------------------------------------------------------------ events
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        screen = (
            self.parentWidget().screen()
            if self.parentWidget() is not None
            else None
        )
        if screen is None:
            screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            geometry = self.frameGeometry()
            geometry.moveCenter(screen.availableGeometry().center())
            self.move(geometry.topLeft())
        if self._bookmark_rows and self._select_first_bookmark():
            self.sidebar.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            self.table.setFocus()


def choose_paths(
    parent: QWidget | None,
    title: str,
    start: str | Path,
    *,
    filters: str = "All files (*)",
    multiple: bool = False,
    save: bool = False,
    directory: bool = False,
    suggested_name: str = "",
    default_suffix: str = "",
    key: str = "",
) -> list[Path]:
    """Run the LetoBank file chooser and return the selected paths."""
    dialog = FileChooserDialog(
        parent,
        title=title,
        start=start,
        filters=filters,
        multiple=multiple,
        save=save,
        directory=directory,
        suggested_name=suggested_name,
        default_suffix=default_suffix,
        key=key,
    )
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.result_paths
    return []
