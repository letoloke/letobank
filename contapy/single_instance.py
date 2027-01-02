"""Keep one LetoBank process per user and forward later launches to it."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

DEFAULT_TIMEOUT_MS = 700


def default_server_name() -> str:
    """A per-user socket name, so each login gets its own instance."""
    if hasattr(os, "getuid"):
        return f"letobank-{os.getuid()}"
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    return "letobank-" + re.sub(r"[^A-Za-z0-9_.-]", "-", user)


class SingleInstance(QObject):
    """Own a local socket; later launches ask this process to come forward."""

    activation_requested = Signal(object)

    def __init__(
        self, name: str | None = None, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.name = name or default_server_name()
        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "-", self.name)
        self.lock_path = Path(tempfile.gettempdir()) / f"{safe_name}.lock"
        self._lock: QLockFile | None = None
        self._server: QLocalServer | None = None
        self._buffers: dict[QLocalSocket, bytes] = {}

    def acquire(
        self,
        database: str | Path | None = None,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> bool:
        """Return True when this process owns the instance.

        ``False`` means another copy is already running; it has been asked to
        come forward, and this process should exit.
        """
        if self._lock is not None:
            return False
        payload = json.dumps(
            {"database": str(database) if database is not None else None}
        ).encode("utf-8")
        lock = QLockFile(str(self.lock_path))
        if not lock.tryLock(0):
            # Another live process owns the instance. Ask it to come forward,
            # but always refuse to start a second copy (fail closed).
            self._send(payload, timeout_ms)
            return False
        self._lock = lock
        # We own the OS lock, so any leftover socket is stale and safe to clear.
        QLocalServer.removeServer(self.name)
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        server.newConnection.connect(self._accept)
        if server.listen(self.name):
            self._server = server
            return True
        # Could not listen despite owning the lock: release it and do not start
        # a second instance.
        self._lock = None
        lock.unlock()
        return False

    def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
            QLocalServer.removeServer(self.name)
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _send(self, payload: bytes, timeout_ms: int) -> bool:
        socket = QLocalSocket()
        socket.connectToServer(self.name)
        if not socket.waitForConnected(timeout_ms):
            return False
        socket.write(payload)
        socket.flush()
        socket.waitForBytesWritten(timeout_ms)
        socket.disconnectFromServer()
        return True

    def _accept(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            connection = self._server.nextPendingConnection()
            if connection is None:
                continue
            self._buffers[connection] = b""
            connection.readyRead.connect(
                lambda c=connection: self._read(c)
            )
            connection.disconnected.connect(
                lambda c=connection: self._finish(c)
            )
            if connection.bytesAvailable():
                self._read(connection)

    def _read(self, connection: QLocalSocket) -> None:
        try:
            self._buffers[connection] = (
                self._buffers.get(connection, b"") + bytes(connection.readAll())
            )
        except RuntimeError:
            pass

    def _finish(self, connection: QLocalSocket) -> None:
        try:
            if connection.bytesAvailable():
                self._read(connection)
        except RuntimeError:
            pass
        data = self._buffers.pop(connection, b"")
        try:
            connection.deleteLater()
        except RuntimeError:
            pass
        self.activation_requested.emit(_database_from(data))


def _database_from(data: bytes) -> str | None:
    if not data:
        return None
    try:
        message = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(message, dict):
        return None
    database = message.get("database")
    return database if isinstance(database, str) and database else None
