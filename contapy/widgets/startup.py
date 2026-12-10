"""Startup dialog that shows which database LetoBank will open."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..paths import is_temporary_database
from ..resources import asset_dir
from ..theme import C, font


class StartupDatabaseDialog(QDialog):
    """Ask which database to open before the main window is created."""

    def __init__(
        self,
        last_database: Path | None,
        default_database: Path,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._initial_last = last_database is not None
        self._initial_path = Path(last_database or default_database)
        self._path = self._initial_path

        self.setWindowTitle("LetoBank — Database")
        self.setModal(True)
        self.setMinimumSize(680, 360)
        self.resize(740, 390)
        self.setStyleSheet(f"QDialog {{ background:{C.BG}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 20)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(16)
        logo = QLabel()
        pixmap = QPixmap(str(asset_dir() / "letobank-logo.png"))
        if not pixmap.isNull():
            logo.setPixmap(
                pixmap.scaled(
                    72,
                    72,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        logo.setFixedSize(72, 72)
        header.addWidget(logo)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("LetoBank")
        title.setFont(font(24, 600))
        title.setStyleSheet(f"color:{C.TITLE};")
        titles.addWidget(title)
        subtitle = QLabel("Choose the database to open.")
        subtitle.setFont(font(13, 400))
        subtitle.setStyleSheet(f"color:{C.MUTED};")
        titles.addWidget(subtitle)
        header.addLayout(titles, 1)
        root.addLayout(header)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet(f"color:{C.BORDER};")
        root.addWidget(line)

        location = QLabel("Database location")
        location.setFont(font(12, 600))
        location.setStyleSheet(f"color:{C.TEXT_SOFT};")
        root.addWidget(location)

        self.path_label = QLabel()
        self.path_label.setWordWrap(True)
        self.path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.path_label.setFont(font(12, 400))
        self.path_label.setStyleSheet(
            f"QLabel {{ background:{C.PANEL}; color:{C.TEXT};"
            f" border:1px solid {C.INPUT_BORDER}; border-radius:4px;"
            f" padding:8px 10px; }}"
        )
        root.addWidget(self.path_label)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setFont(font(12, 400))
        root.addWidget(self.status_label)
        root.addStretch(1)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.change_button = QPushButton("Change…")
        self.change_button.setProperty("role", "action")
        self.change_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.change_button.setAutoDefault(False)
        self.change_button.clicked.connect(self._choose_database)
        buttons.addWidget(self.change_button)

        buttons.addStretch(1)
        self.start_button = QPushButton("Start")
        self.start_button.setProperty("role", "primary")
        self.start_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_button.setDefault(True)
        self.start_button.clicked.connect(self.accept)
        buttons.addWidget(self.start_button)
        root.addLayout(buttons)

        self._set_path(self._path)
        if not self.start_button.isEnabled():
            self.change_button.setFocus()
        else:
            self.start_button.setFocus()

    def database_path(self) -> Path:
        return self._path

    def _set_path(self, path: Path) -> None:
        self._path = Path(path)
        self.path_label.setText(str(self._path))
        self.path_label.setToolTip(str(self._path))

        exists = self._path.is_file()
        temporary = is_temporary_database(self._path)
        if temporary:
            self.status_label.setText(
                "This is a temporary folder. Databases here can be deleted "
                "when the computer restarts. Choose a permanent location."
            )
            self.status_label.setStyleSheet(f"color:{C.ORANGE};")
            self.start_button.setEnabled(False)
        elif not exists:
            if self._initial_last and self._path == self._initial_path:
                self.status_label.setText(
                    "This database was not found. Choose another database."
                )
                self.status_label.setStyleSheet(f"color:{C.ORANGE};")
                self.start_button.setEnabled(False)
            else:
                self.status_label.setText(
                    "This database does not exist yet. Start will create it."
                )
                self.status_label.setStyleSheet(f"color:{C.MUTED};")
                self.start_button.setEnabled(True)
        else:
            self.status_label.setText("Ready.")
            self.status_label.setStyleSheet(f"color:{C.GREEN};")
            self.start_button.setEnabled(True)

    def _choose_database(self) -> None:
        start = self._path.parent
        if not start.is_dir():
            start = Path.home()
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose LetoBank database",
            str(start),
            "SQLite databases (*.db *.sqlite *.sqlite3);;All files (*)",
        )
        if path:
            self._set_path(Path(path))
            self.start_button.setFocus()

    def accept(self) -> None:  # noqa: N802
        if not self.start_button.isEnabled():
            return
        super().accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            geometry = self.frameGeometry()
            geometry.moveCenter(screen.availableGeometry().center())
            self.move(geometry.topLeft())
