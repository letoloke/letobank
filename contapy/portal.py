"""Native file chooser through the XDG desktop portal.

On Omarchy the portal's FileChooser is Folio, so using the portal keeps the
application consistent with the rest of the desktop instead of hard-coding a
file manager. Other desktops provide their own portal backend.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEventLoop, QObject, QTimer, QUrl, Slot
from PySide6.QtWidgets import QFileDialog, QWidget

PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
FILE_CHOOSER = "org.freedesktop.portal.FileChooser"
REQUEST = "org.freedesktop.portal.Request"


class _PortalUnavailable(Exception):
    pass


def _should_use_portal() -> bool:
    if os.name != "posix":
        return False
    if os.environ.get("LETOBANK_NO_PORTAL"):
        return False
    platform = os.environ.get("QT_QPA_PLATFORM", "")
    return "offscreen" not in platform


def _qt_open_file(
    parent: QWidget | None,
    title: str,
    start: Path,
) -> Path | None:
    path, _ = QFileDialog.getOpenFileName(
        parent,
        title,
        str(start),
        "SQLite databases (*.db *.sqlite *.sqlite3);;All files (*)",
    )
    return Path(path) if path else None


def _portal_open_file(
    parent: QWidget | None,
    title: str,
    start: Path,
) -> Path | None:
    try:
        from PySide6.QtDBus import QDBusConnection, QDBusMessage
    except ImportError as exc:
        raise _PortalUnavailable from exc

    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        raise _PortalUnavailable
    interface = bus.interface()
    if interface is not None:
        reply = interface.isServiceRegistered(PORTAL_SERVICE)
        if not reply.isValid() or not reply.value():
            raise _PortalUnavailable

    token = f"letobank{os.getpid()}{int(time.time() * 1000)}"
    message = QDBusMessage.createMethodCall(
        PORTAL_SERVICE,
        PORTAL_PATH,
        FILE_CHOOSER,
        "OpenFile",
    )
    options: dict[str, object] = {
        "handle_token": token,
        "multiple": False,
        "directory": False,
        "modal": True,
        "accept_label": "Open",
        "current_folder": QByteArray((str(start) + "\0").encode()),
    }
    message.setArguments(["", title, options])
    reply = bus.call(message)
    if reply.type() == QDBusMessage.MessageType.ErrorMessage:
        raise _PortalUnavailable
    arguments = reply.arguments()
    if not arguments:
        raise _PortalUnavailable
    handle = arguments[0].path()

    result: dict[str, object] = {}
    loop = QEventLoop()

    class Receiver(QObject):
        @Slot(int, "QVariantMap")
        def response(self, code: int, results: dict) -> None:
            result["code"] = int(code)
            result["results"] = results
            loop.quit()

    receiver = Receiver()
    connected = bus.connect(
        PORTAL_SERVICE,
        handle,
        REQUEST,
        "Response",
        receiver,
        "1response(int,QVariantMap)",
    )
    if not connected:
        bus.call(
            QDBusMessage.createMethodCall(
                PORTAL_SERVICE, handle, REQUEST, "Close"
            )
        )
        raise _PortalUnavailable

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timeout_ms = int(os.environ.get("LETOBANK_PORTAL_TIMEOUT_MS", "120000"))
    timer.start(max(250, timeout_ms))
    loop.exec()
    timer.stop()

    if result.get("code") != 0:
        if "code" not in result:
            bus.call(
                QDBusMessage.createMethodCall(
                    PORTAL_SERVICE, handle, REQUEST, "Close"
                )
            )
        return None

    results = result.get("results") or {}
    if not isinstance(results, dict):
        return None
    uris = results.get("uris") or []
    if hasattr(uris, "value") and not isinstance(uris, (str, bytes)):
        uris = uris.value()
    if isinstance(uris, str):
        uris = [uris]
    if not uris:
        return None
    uri = uris[0]
    if hasattr(uri, "toString"):
        uri = uri.toString()
    elif hasattr(uri, "value"):
        uri = uri.value()
    path = QUrl(str(uri)).toLocalFile()
    return Path(path) if path else None


def choose_file(
    parent: QWidget | None,
    title: str,
    start: str | Path,
) -> Path | None:
    """Open a file chooser, preferring the desktop's portal backend."""
    start_path = Path(start).expanduser()
    if _should_use_portal():
        try:
            return _portal_open_file(parent, title, start_path)
        except _PortalUnavailable:
            pass
    return _qt_open_file(parent, title, start_path)
