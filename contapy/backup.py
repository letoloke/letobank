"""Create a portable setup backup: database, config and activity log."""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
import zipfile
from datetime import date, datetime
from pathlib import Path

from . import __version__
from .activity import activity_log_path
from .config import config_path
from .db import DataStore

README_NAME = "BACKUP-README.txt"


def _readme_text() -> str:
    return f"""LetoBank setup backup
=====================
Version: {__version__}
Generated: {datetime.now().strftime("%Y-%m-%d %H:%M")}

Contents
--------
contapy.db            SQLite database (accounts, transactions, schedules, budgets)
config.json           Theme, visuals, preferences, saved themes and sync token
activity-history.md   Action log, when present

Restore on another computer
---------------------------
1. Close LetoBank.
2. Copy config.json to:
   Linux:   ~/.config/contapy/config.json
   Windows: %APPDATA%\\contapy\\config.json
3. Copy contapy.db to:
   Linux:   ~/.local/share/contapy/contapy.db
   Windows: %LOCALAPPDATA%\\contapy\\contapy.db
   (or launch LetoBank and use File -> Open Database...)
4. Launch LetoBank. The config may still remember the old database path;
   open the restored database once to update it.

The config contains the LAN sync token; keep this archive private.
"""


def backup_config(
    destination: str | Path,
    day: date | None = None,
    *,
    force: bool = False,
    environ: dict[str, str] | None = None,
) -> Path | None:
    """Write today's config.json backup once, or replace it when forced."""
    source = config_path(environ)
    if not source.exists():
        return None
    folder = Path(destination).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    day = day or date.today()
    target = folder / f"config-{day.isoformat()}.json"
    if target.exists() and not force:
        return None
    temporary = folder / f".{target.name}.{uuid.uuid4().hex}.tmp"
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, target)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def backup_setup(
    store: DataStore,
    destination: str | Path,
    environ: dict[str, str] | None = None,
) -> Path:
    """Write a .zip with a database snapshot, config and activity history."""
    target = Path(destination).expanduser()
    if target.suffix.lower() != ".zip":
        target = target.with_suffix(".zip")
    target.parent.mkdir(parents=True, exist_ok=True)

    config = config_path(environ)
    activity = activity_log_path(store.path)

    with tempfile.TemporaryDirectory(prefix="letobank-backup-") as folder:
        snapshot = Path(folder) / "contapy.db"
        store.backup_to(snapshot)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(snapshot, "contapy.db")
            if config.exists():
                archive.write(config, "config.json")
            if activity.exists():
                archive.write(activity, "activity-history.md")
            archive.writestr(README_NAME, _readme_text())
    return target
