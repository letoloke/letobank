"""File chooser dispatch: LetoBank's own chooser, Qt, or the desktop portal.

The default is LetoBank's superfile-inspired chooser. The Qt dialog and the XDG
desktop portal remain available from Preferences.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEventLoop, QObject, QTimer, QUrl, Slot
from PySide6.QtWidgets import QFileDialog, QWidget

from .config import (
    file_chooser_choice,
    last_chooser_location,
    remember_chooser_location,
)

PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
FILE_CHOOSER = "org.freedesktop.portal.FileChooser"
REQUEST = "org.freedesktop.portal.Request"


class _PortalUnavailable(Exception):
    pass


def _should_use_letobank() -> bool:
    return file_chooser_choice() == "letobank"


def _should_use_portal() -> bool:
    if os.name != "posix":
        return False
    if file_chooser_choice() != "portal":
        return False
    if os.environ.get("LETOBANK_NO_PORTAL"):
        return False
    platform = os.environ.get("QT_QPA_PLATFORM", "")
    return "offscreen" not in platform


def _with_remembered_location(key: str, start: Path) -> Path:
    """Prefer the last folder used by this chooser."""
    if not key:
        return start
    remembered = last_chooser_location(key)
    return remembered if remembered is not None else start


def _remember_choice(key: str, path: Path) -> None:
    if not key:
        return
    try:
        remember_chooser_location(key, path)
    except OSError:
        pass


def _letobank_choose(
    parent: QWidget | None,
    title: str,
    start: Path,
    *,
    multiple: bool = False,
    save: bool = False,
    directory: bool = False,
    filters: str = "All files (*)",
    suggested_name: str = "",
    default_suffix: str = "",
    key: str = "",
) -> list[Path]:
    from .widgets.file_chooser import choose_paths

    return choose_paths(
        parent,
        title,
        start,
        filters=filters,
        multiple=multiple,
        save=save,
        directory=directory,
        suggested_name=suggested_name,
        default_suffix=default_suffix,
        key=key,
    )


def _portal_choose(
    parent: QWidget | None,
    title: str,
    start: Path,
    *,
    multiple: bool = False,
    save: bool = False,
    suggested_name: str = "",
    directory: bool = False,
) -> list[Path]:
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
        "SaveFile" if save else "OpenFile",
    )
    options: dict[str, object] = {
        "handle_token": token,
        "multiple": multiple,
        "directory": directory,
        "modal": True,
        "accept_label": "Save" if save else "Open",
        "current_folder": QByteArray((str(start) + "\0").encode()),
    }
    if save and suggested_name:
        options["current_name"] = suggested_name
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

    code = result.get("code")
    if code is None:
        bus.call(
            QDBusMessage.createMethodCall(
                PORTAL_SERVICE, handle, REQUEST, "Close"
            )
        )
        raise _PortalUnavailable
    if code != 0:
        if code == 1:
            return []
        raise _PortalUnavailable

    results = result.get("results") or {}
    if not isinstance(results, dict):
        return []
    uris = results.get("uris") or []
    if hasattr(uris, "value") and not isinstance(uris, (str, bytes)):
        uris = uris.value()
    if isinstance(uris, str):
        uris = [uris]
    paths: list[Path] = []
    for uri in uris:
        if hasattr(uri, "toString"):
            uri = uri.toString()
        elif hasattr(uri, "value"):
            uri = uri.value()
        local = QUrl(str(uri)).toLocalFile()
        if local:
            paths.append(Path(local))
    return paths


def choose_file(
    parent: QWidget | None,
    title: str,
    start: str | Path,
    filters: str = "All files (*)",
    *,
    key: str = "",
) -> Path | None:
    """Open one file with the configured chooser."""
    start_path = Path(start).expanduser()
    if _should_use_letobank():
        paths = _letobank_choose(
            parent, title, start_path, filters=filters, key=key
        )
        return paths[0] if paths else None
    start_path = _with_remembered_location(key, start_path)
    if _should_use_portal():
        try:
            paths = _portal_choose(parent, title, start_path)
            if paths:
                _remember_choice(key, paths[0])
            return paths[0] if paths else None
        except _PortalUnavailable:
            pass
    path, _ = QFileDialog.getOpenFileName(
        parent, title, str(start_path), filters
    )
    if path:
        _remember_choice(key, Path(path))
        return Path(path)
    return None


def choose_files(
    parent: QWidget | None,
    title: str,
    start: str | Path,
    filters: str = "All files (*)",
    *,
    key: str = "",
) -> list[Path]:
    """Open one or more files with the configured chooser."""
    start_path = Path(start).expanduser()
    if _should_use_letobank():
        return _letobank_choose(
            parent,
            title,
            start_path,
            filters=filters,
            multiple=True,
            key=key,
        )
    start_path = _with_remembered_location(key, start_path)
    if _should_use_portal():
        try:
            paths = _portal_choose(
                parent, title, start_path, multiple=True
            )
            if paths:
                _remember_choice(key, paths[0])
            return paths
        except _PortalUnavailable:
            pass
    paths, _ = QFileDialog.getOpenFileNames(
        parent, title, str(start_path), filters
    )
    result = [Path(path) for path in paths]
    if result:
        _remember_choice(key, result[0])
    return result


def choose_directory(
    parent: QWidget | None,
    title: str,
    start: str | Path,
    *,
    key: str = "",
) -> Path | None:
    """Choose one folder with the configured chooser."""
    start_path = Path(start).expanduser()
    if _should_use_letobank():
        paths = _letobank_choose(
            parent,
            title,
            start_path,
            directory=True,
            key=key,
        )
        return paths[0] if paths else None
    start_path = _with_remembered_location(key, start_path)
    if _should_use_portal():
        try:
            paths = _portal_choose(
                parent, title, start_path, directory=True
            )
            if paths:
                _remember_choice(key, paths[0])
            return paths[0] if paths else None
        except _PortalUnavailable:
            pass
    path = QFileDialog.getExistingDirectory(
        parent, title, str(start_path)
    )
    if path:
        _remember_choice(key, Path(path))
        return Path(path)
    return None


def save_file(
    parent: QWidget | None,
    title: str,
    suggested: str | Path,
    filters: str = "All files (*)",
    default_suffix: str = "",
    *,
    key: str = "",
) -> Path | None:
    """Choose a save path with the configured chooser."""
    suggested_path = Path(suggested).expanduser()
    if suggested_path.is_absolute():
        start = suggested_path.parent
    elif suggested_path.parent == Path("."):
        start = Path.home()
    else:
        start = suggested_path.parent
    if not start.is_dir():
        start = Path.home()
    if _should_use_letobank():
        paths = _letobank_choose(
            parent,
            title,
            suggested_path if suggested_path.is_absolute() else start,
            filters=filters,
            save=True,
            suggested_name=suggested_path.name,
            default_suffix=default_suffix,
            key=key,
        )
        if not paths:
            return None
        target = paths[0]
        if default_suffix and not target.suffix:
            target = target.with_name(target.name + default_suffix)
        return target
    start = _with_remembered_location(key, start)
    if _should_use_portal():
        try:
            paths = _portal_choose(
                parent,
                title,
                start,
                save=True,
                suggested_name=suggested_path.name,
            )
        except _PortalUnavailable:
            paths = []
        else:
            if not paths:
                return None
            target = paths[0]
            if default_suffix and not target.suffix:
                target = target.with_name(target.name + default_suffix)
            _remember_choice(key, target)
            return target
    initial = (
        str(suggested_path)
        if suggested_path.is_absolute()
        else str(start / suggested_path.name)
    )
    path, _ = QFileDialog.getSaveFileName(parent, title, initial, filters)
    if not path:
        return None
    target = Path(path)
    if default_suffix and not target.suffix:
        target = target.with_name(target.name + default_suffix)
    _remember_choice(key, target)
    return target
