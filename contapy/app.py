"""Application entry point."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QDialog

from . import __version__
from .branding import APP_DESCRIPTION, APP_NAME
from .config import (
    category_color_overrides,
    date_format_choice,
    font_family_choice,
    font_weights_choice,
    last_database,
    remember_database,
    sync_enabled,
    sync_port,
    sync_token,
    theme_choice,
)
from .dates import set_date_format
from .db import DataStore, default_db_path
from .lansync import SyncServer
from .main_window import MainWindow
from .omarchy import set_category_color_overrides
from .paths import is_temporary_database
from .resources import asset_dir
from .theme import (
    C,
    DONUT_COLORS,
    apply_theme,
    select_theme,
    set_font_override,
)
from .shortcut_manager import install_shortcut_manager
from .single_instance import SingleInstance
from .widgets.startup import StartupDatabaseDialog
from .wheel_guard import install_wheel_guard
from .window_watermark import install_window_watermarks

_LOGO_PATH = asset_dir() / "letobank-logo.png"


class SyncNotifier(QObject):
    """Moves sync-server callbacks onto the Qt main thread."""

    ingested = Signal(list)
    readings_ingested = Signal(list)



def build_app_icon(size: int = 128) -> QIcon:
    """Return the LetoBank mark at the sizes Qt asks for."""
    logo = QPixmap(str(_LOGO_PATH))
    if not logo.isNull():
        icon = QIcon()
        for edge in (16, 24, 32, 48, 64, 128, 256, 512):
            icon.addPixmap(
                logo.scaled(
                    edge,
                    edge,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        return icon

    # Fallback: draw the original donut if the logo asset is missing.
    scale = size / 128.0
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(C.PANEL))
    radius_px = 26 * scale
    inset = 2 * scale
    p.drawRoundedRect(
        QRectF(inset, inset, size - inset * 2, size - inset * 2),
        radius_px,
        radius_px,
    )
    colors = DONUT_COLORS or [C.ACCENT, C.GREEN, C.ORANGE, C.INFO]
    rect = QRectF(18 * scale, 18 * scale, size - 36 * scale, size - 36 * scale)
    angle = 90.0
    span = 360.0 / len(colors)
    for color in colors:
        p.setBrush(QColor(color))
        p.drawPie(rect, int(round(angle * 16)), int(round(-span * 16)))
        angle -= span
    p.setBrush(QColor(C.PANEL))
    p.drawEllipse(
        QPointF(size / 2, size / 2), size * 0.185, size * 0.185
    )
    p.end()
    return QIcon(pixmap)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} — {APP_DESCRIPTION}")
    parser.add_argument("--db", help="Path to the SQLite database")
    parser.add_argument("--screenshot", help="Render the window to a PNG and exit")
    parser.add_argument("--size", default="1850x835", help="Window size for --screenshot")
    return parser.parse_args(argv)


def startup_database(cli_path: str | None = None) -> Path:
    """Pick the database for this launch.

    Precedence: ``--db``, then ``CONTAPY_DB``/``BUDGET_DB``, then the database
    remembered from the File menu, then the default location.
    """
    if cli_path:
        return Path(cli_path).expanduser()
    if os.environ.get("CONTAPY_DB") or os.environ.get("BUDGET_DB"):
        return default_db_path()
    remembered = last_database()
    if remembered is not None and remembered.is_file():
        return remembered
    return default_db_path()


def _dispose_windows(app: QApplication) -> None:
    """Delete leftover widgets while the QApplication is still alive.

    PySide6 6.12 on Python 3.14 can segfault in ``QObject::~QObject`` during
    interpreter shutdown: it destroys the QApplication first and then walks
    every wrapped object, including widgets whose C++ side is already gone.
    Deleting the top-level widgets here avoids that teardown path. Everything
    the app needs to persist has already been written by ``closeEvent``.

    Deletion goes through ``deleteLater`` on purpose: forcing the C++ object
    away with ``shiboken6.delete`` can itself segfault on a window with many
    Python-held child widgets.
    """
    from PySide6.QtCore import QCoreApplication, QEvent

    # A theme rebuild keeps its replacement window reachable from the app.
    try:
        del app._contapy_main_window  # type: ignore[attr-defined]
    except AttributeError:
        pass
    for widget in list(app.topLevelWidgets()):
        try:
            # The main window already ran closeEvent; don't run it twice.
            if widget.isVisible():
                widget.close()
            widget.deleteLater()
        except RuntimeError:
            continue
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _activate_existing(window: MainWindow, database: object) -> None:
    """Bring the running window forward, switching databases when asked."""
    modal = QApplication.activeModalWidget()
    if modal is None and isinstance(database, str):
        try:
            target = Path(database).expanduser()
            if target.resolve() != window.store.path.resolve():
                window.load_database(target)
        except (OSError, RuntimeError):
            pass
    target_widget = modal if modal is not None else window
    if target_widget.isMinimized():
        target_widget.showNormal()
    target_widget.show()
    target_widget.raise_()
    target_widget.activateWindow()
    handle = target_widget.windowHandle()
    if handle is not None:
        handle.requestActivate()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(list(sys.argv[1:] if argv is None else argv))

    if args.screenshot:
        # Always render offscreen so the capture is deterministic and does not
        # depend on the compositor's window rules.
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["QT_SCALE_FACTOR"] = "1"

    # The portal fixes a connection's app ID on its first call. Set the
    # desktop file name before QApplication so Qt can register as LetoBank
    # instead of failing with "Connection already associated with an app ID".
    QGuiApplication.setDesktopFileName("letobank")
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setApplicationVersion(__version__)

    database = startup_database(args.db)
    explicit_database = args.db is not None or bool(
        os.environ.get("CONTAPY_DB") or os.environ.get("BUDGET_DB")
    )

    set_date_format(date_format_choice())
    select_theme(theme_choice())
    set_font_override(font_family_choice(), font_weights_choice())
    set_category_color_overrides(category_color_overrides())
    apply_theme(app)
    app.setWindowIcon(build_app_icon())

    guard: SingleInstance | None = None
    if not args.screenshot:
        guard = SingleInstance(parent=app)
        if not guard.acquire(database if explicit_database else None):
            # Another copy is running; it has been asked to come forward.
            return 0

    if not args.screenshot and not explicit_database:
        dialog = StartupDatabaseDialog(
            last_database(),
            default_db_path(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            if guard is not None:
                guard.close()
            return 0
        database = dialog.database_path()
        if not is_temporary_database(database):
            try:
                remember_database(database)
            except OSError:
                pass

    install_window_watermarks(app)
    install_shortcut_manager(app)
    install_wheel_guard(app)

    store = DataStore(database)
    window = MainWindow(store)
    window.setWindowIcon(build_app_icon())
    if guard is not None:
        guard.activation_requested.connect(
            lambda path: _activate_existing(window, path)
        )

    if not args.screenshot and sync_enabled():
        notifier = SyncNotifier()
        notifier.ingested.connect(window.handle_go_import)
        notifier.readings_ingested.connect(window.handle_meter_readings)
        server = SyncServer(
            store.path,
            sync_token(),
            port=sync_port(),
            on_ingest=notifier.ingested.emit,
            on_readings_ingest=notifier.readings_ingested.emit,
        )
        window.sync_server = server
        if server.start() is None:
            print(
                f"LAN sync: port {sync_port()} is already in use; "
                "sync is off for this run.",
                file=sys.stderr,
            )
        else:
            print(f"LAN sync: {server.url}  token: {sync_token()}")
            app.aboutToQuit.connect(server.stop)

    if args.screenshot:
        try:
            width, height = (int(part) for part in args.size.lower().split("x"))
        except ValueError:
            width, height = 1850, 835
        window.resize(width, height)
        window.show()
        for _ in range(4):
            app.processEvents()
        output = Path(args.screenshot).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)

        def capture() -> None:
            pixmap = window.grab()
            pixmap.save(str(output), "PNG")
            print(f"wrote {output} ({pixmap.width()}x{pixmap.height()})")
            window.close()
            app.quit()

        QTimer.singleShot(450, capture)
        code = app.exec()
        _dispose_windows(app)
        return code

    window.show()
    code = app.exec()
    _dispose_windows(app)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
