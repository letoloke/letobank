"""Persistent app settings that live outside any one database.

ContaPy remembers the last database opened from the File menu so the next
launch reopens it.  The database itself cannot hold that pointer (it is the
thing being opened), so it lives in a small JSON file under the XDG config
directory:

    ~/.config/contapy/config.json

Set ``XDG_CONFIG_HOME`` to relocate it.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from pathlib import Path

from .dates import DATE_FORMATS, DEFAULT_DATE_FORMAT
from .omarchy import DEFAULT_THEME
from .paths import config_dir

DEFAULT_LEDGER_STATUS = "any"
LEDGER_STATUSES = (
    "any",
    "unreconciled",
    "cleared",
    "reconciled",
    "remind",
    "flagged",
    "voided",
    "no_tags",
)


def config_path(environ: dict[str, str] | None = None) -> Path:
    return config_dir(environ) / "config.json"


def _read(environ: dict[str, str] | None = None) -> dict:
    try:
        data = json.loads(config_path(environ).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def last_database(environ: dict[str, str] | None = None) -> Path | None:
    """Return the remembered database path, if one was saved."""
    value = _read(environ).get("database")
    if not isinstance(value, str) or not value.strip():
        return None
    return Path(value).expanduser()


def remember_database(path: str | Path, environ: dict[str, str] | None = None) -> None:
    """Persist ``path`` as the database to reopen on the next launch."""
    target = Path(path).expanduser().resolve()
    data = _read(environ)
    data["database"] = str(target)
    _write(data, environ)


def theme_choice(environ: dict[str, str] | None = None) -> str:
    """The saved theme slug, defaulting to One Dark."""
    value = _read(environ).get("theme")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return DEFAULT_THEME


def remember_theme(choice: str, environ: dict[str, str] | None = None) -> None:
    """Persist the selected theme for the next launch."""
    data = _read(environ)
    data["theme"] = choice.strip()
    _write(data, environ)


def font_family_choice(environ: dict[str, str] | None = None) -> str:
    """The saved UI font family, or an empty string for the theme default."""
    value = _read(environ).get("font_family")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def remember_font_family(
    family: str, environ: dict[str, str] | None = None
) -> None:
    """Persist the selected UI font family."""
    data = _read(environ)
    if family.strip():
        data["font_family"] = family.strip()
    else:
        data.pop("font_family", None)
    _write(data, environ)


FONT_WEIGHT_ROLES = ("body", "heading", "emphasis")


def font_weights_choice(
    environ: dict[str, str] | None = None,
) -> dict[str, int]:
    """Per-role UI font weights. Missing roles fall back to the theme."""
    data = _read(environ)
    weights: dict[str, int] = {}
    stored = data.get("font_weights")
    if isinstance(stored, dict):
        for role in FONT_WEIGHT_ROLES:
            try:
                value = int(stored.get(role, 0))
            except (TypeError, ValueError):
                continue
            if 100 <= value <= 900:
                weights[role] = value
    # Older configs stored one weight for every role.
    try:
        legacy = int(data.get("font_weight"))
    except (TypeError, ValueError):
        legacy = 0
    if 100 <= legacy <= 900:
        for role in FONT_WEIGHT_ROLES:
            weights.setdefault(role, legacy)
    return weights


def font_weight_choice(
    environ: dict[str, str] | None = None, role: str = "body"
) -> int:
    """The saved weight for one role, or 0 for the theme default."""
    return font_weights_choice(environ).get(role, 0)


def remember_font_weights(
    weights: dict[str, int], environ: dict[str, str] | None = None
) -> None:
    """Persist the per-role UI font weights."""
    data = _read(environ)
    stored: dict[str, int] = {}
    for role in FONT_WEIGHT_ROLES:
        try:
            value = int(weights.get(role, 0))
        except (TypeError, ValueError):
            continue
        if 100 <= value <= 900:
            stored[role] = value
    if stored:
        data["font_weights"] = stored
    else:
        data.pop("font_weights", None)
    data.pop("font_weight", None)
    _write(data, environ)


def remember_font_weight(
    weight: int,
    environ: dict[str, str] | None = None,
    role: str = "body",
) -> None:
    """Persist the weight for one role (0 clears it)."""
    weights = font_weights_choice(environ)
    value = int(weight or 0)
    if 100 <= value <= 900:
        weights[role] = value
    else:
        weights.pop(role, None)
    remember_font_weights(weights, environ)


def date_format_choice(environ: dict[str, str] | None = None) -> str:
    """The saved date display format, defaulting to ``yyyy/mmm/dd``."""
    value = _read(environ).get("date_format")
    keys = {item.key for item in DATE_FORMATS}
    if isinstance(value, str) and value in keys:
        return value
    return DEFAULT_DATE_FORMAT


def remember_date_format(key: str, environ: dict[str, str] | None = None) -> None:
    data = _read(environ)
    data["date_format"] = key.strip()
    _write(data, environ)


FILE_CHOOSER_MODES = ("letobank", "qt", "portal")
DEFAULT_FILE_CHOOSER = "letobank"


def file_chooser_choice(
    environ: dict[str, str] | None = None,
) -> str:
    """Which file dialog to use: LetoBank's chooser, Qt or the portal."""
    value = _read(environ).get("file_chooser")
    if isinstance(value, str) and value in FILE_CHOOSER_MODES:
        return value
    return DEFAULT_FILE_CHOOSER


def remember_file_chooser(
    choice: str, environ: dict[str, str] | None = None
) -> None:
    data = _read(environ)
    data["file_chooser"] = (
        choice if choice in FILE_CHOOSER_MODES else DEFAULT_FILE_CHOOSER
    )
    _write(data, environ)


def chooser_locations(
    environ: dict[str, str] | None = None,
) -> dict[str, str]:
    """The last folder used by each named file chooser."""
    value = _read(environ).get("chooser_locations")
    if not isinstance(value, dict):
        return {}
    return {
        str(key): str(path)
        for key, path in value.items()
        if isinstance(key, str)
        and isinstance(path, str)
        and key
        and path
    }


def chooser_bookmarks(
    environ: dict[str, str] | None = None,
) -> list[Path]:
    """Folders pinned to the file chooser sidebar, ignoring missing ones."""
    value = _read(environ).get("chooser_bookmarks")
    if not isinstance(value, list):
        return []
    bookmarks: list[Path] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, str) or not raw.strip():
            continue
        path = Path(raw).expanduser()
        try:
            if not path.is_dir():
                continue
            key = str(path.resolve())
        except OSError:
            continue
        if key in seen:
            continue
        seen.add(key)
        bookmarks.append(path)
    return bookmarks


def add_chooser_bookmark(
    path: str | Path,
    environ: dict[str, str] | None = None,
) -> bool:
    """Add a folder to the file chooser sidebar. False if it is already there."""
    target = Path(path).expanduser()
    try:
        target = target.resolve()
        if not target.is_dir():
            return False
    except OSError:
        return False
    bookmarks = chooser_bookmarks(environ)
    if any(str(bookmark.resolve()) == str(target) for bookmark in bookmarks):
        return False
    bookmarks.append(target)
    data = _read(environ)
    data["chooser_bookmarks"] = [str(bookmark) for bookmark in bookmarks]
    _write(data, environ)
    return True


def remove_chooser_bookmark(
    path: str | Path,
    environ: dict[str, str] | None = None,
) -> bool:
    """Remove a folder from the file chooser sidebar."""
    target = Path(path).expanduser()
    try:
        target = target.resolve()
    except OSError:
        target = Path(path).expanduser()
    bookmarks = chooser_bookmarks(environ)
    kept = [
        bookmark
        for bookmark in bookmarks
        if str(bookmark.resolve()) != str(target)
    ]
    if len(kept) == len(bookmarks):
        return False
    data = _read(environ)
    data["chooser_bookmarks"] = [str(bookmark) for bookmark in kept]
    _write(data, environ)
    return True


def config_backup_dir(
    environ: dict[str, str] | None = None,
) -> Path | None:
    """The folder chosen for automatic config.json backups."""
    value = _read(environ).get("config_backup_dir")
    if isinstance(value, str) and value.strip():
        return Path(value).expanduser()
    return None


def remember_config_backup_dir(
    path: str | Path | None,
    environ: dict[str, str] | None = None,
) -> None:
    """Set or clear the folder used for automatic config.json backups."""
    data = _read(environ)
    if path is None or not str(path).strip():
        data.pop("config_backup_dir", None)
    else:
        data["config_backup_dir"] = str(Path(path).expanduser())
    _write(data, environ)


SORT_MODES = ("name", "size", "modified", "created", "type")
DEFAULT_SORT_MODE = "name"
DEFAULT_SORT_DESCENDING = False


def chooser_sort(
    key: str, environ: dict[str, str] | None = None
) -> tuple[str, bool] | None:
    """The remembered sort mode and direction for one chooser."""
    if not key:
        return None
    value = _read(environ).get("chooser_sorts")
    if not isinstance(value, dict):
        return None
    entry = value.get(key)
    if not isinstance(entry, dict):
        return None
    mode = entry.get("key")
    descending = entry.get("descending")
    if mode not in SORT_MODES:
        return None
    if not isinstance(descending, bool):
        descending = DEFAULT_SORT_DESCENDING
    return mode, descending


def remember_chooser_sort(
    key: str,
    mode: str,
    descending: bool,
    environ: dict[str, str] | None = None,
) -> None:
    """Remember the sort mode and direction for one chooser."""
    key = key.strip()
    if not key or mode not in SORT_MODES:
        return
    data = _read(environ)
    sorts = data.get("chooser_sorts")
    if not isinstance(sorts, dict):
        sorts = {}
    cleaned: dict[str, dict[str, object]] = {}
    for old_key, old_value in sorts.items():
        if not isinstance(old_key, str) or not isinstance(old_value, dict):
            continue
        old_mode = old_value.get("key")
        old_descending = old_value.get("descending")
        if old_mode in SORT_MODES and isinstance(old_descending, bool):
            cleaned[old_key] = {
                "key": old_mode,
                "descending": old_descending,
            }
    cleaned[key] = {"key": mode, "descending": bool(descending)}
    data["chooser_sorts"] = cleaned
    _write(data, environ)


def last_chooser_location(
    key: str, environ: dict[str, str] | None = None
) -> Path | None:
    """The remembered folder for ``key``, or ``None`` if it is gone."""
    if not key:
        return None
    raw = chooser_locations(environ).get(key)
    if not raw:
        return None
    path = Path(raw).expanduser()
    try:
        if path.is_dir():
            return path
    except OSError:
        pass
    return None


def remember_chooser_location(
    key: str,
    path: str | Path,
    environ: dict[str, str] | None = None,
) -> None:
    """Remember the folder for one chooser, pruning folders that vanished."""
    key = key.strip()
    if not key:
        return
    target = Path(path).expanduser()
    try:
        if target.is_dir():
            chosen = target
        else:
            chosen = target.parent
        if not chosen.is_dir():
            return
    except OSError:
        return
    data = _read(environ)
    locations = data.get("chooser_locations")
    if not isinstance(locations, dict):
        locations = {}
    cleaned: dict[str, str] = {}
    for old_key, old_value in locations.items():
        if not isinstance(old_key, str) or not isinstance(old_value, str):
            continue
        old_path = Path(old_value).expanduser()
        try:
            if old_path.is_dir():
                cleaned[old_key] = old_value
        except OSError:
            continue
    cleaned[key] = str(chosen)
    data["chooser_locations"] = cleaned
    _write(data, environ)


def ledger_status_choice(environ: dict[str, str] | None = None) -> str:
    """The status filter applied when an account ledger opens."""
    value = _read(environ).get("ledger_status")
    if isinstance(value, str) and value in LEDGER_STATUSES:
        return value
    return DEFAULT_LEDGER_STATUS


def remember_ledger_status(status: str, environ: dict[str, str] | None = None) -> None:
    data = _read(environ)
    data["ledger_status"] = status.strip()
    _write(data, environ)


DEFAULT_LOAN_ALERT_DAYS = (7, 3, 0)


def loan_alert_days(environ: dict[str, str] | None = None) -> list[int]:
    """Días de anticipación para los avisos de mensualidades."""
    stored = _read(environ).get("loan_alert_days")
    if isinstance(stored, list):
        days: list[int] = []
        for value in stored:
            try:
                day = int(value)
            except (TypeError, ValueError):
                continue
            if 0 <= day <= 365 and day not in days:
                days.append(day)
        if days:
            return sorted(days, reverse=True)
    return list(DEFAULT_LOAN_ALERT_DAYS)


def remember_loan_alert_days(
    days: list[int] | tuple[int, ...],
    environ: dict[str, str] | None = None,
) -> None:
    cleaned = sorted(
        {
            int(day)
            for day in days
            if 0 <= int(day) <= 365
        },
        reverse=True,
    )
    data = _read(environ)
    data["loan_alert_days"] = cleaned or list(DEFAULT_LOAN_ALERT_DAYS)
    _write(data, environ)


def loan_overdue_alerts(environ: dict[str, str] | None = None) -> bool:
    """Si se muestran avisos de mensualidades vencidas."""
    value = _read(environ).get("loan_overdue_alerts", True)
    return value if isinstance(value, bool) else True


def remember_loan_overdue_alerts(
    enabled: bool, environ: dict[str, str] | None = None
) -> None:
    data = _read(environ)
    data["loan_overdue_alerts"] = bool(enabled)
    _write(data, environ)


DEFAULT_SYNC_PORT = 8787


def sync_enabled(environ: dict[str, str] | None = None) -> bool:
    """Whether the LAN sync endpoint should start with the app."""
    value = _read(environ).get("sync_enabled")
    if isinstance(value, bool):
        return value
    return True


def remember_sync_enabled(enabled: bool, environ: dict[str, str] | None = None) -> None:
    data = _read(environ)
    data["sync_enabled"] = bool(enabled)
    _write(data, environ)


def sync_port(environ: dict[str, str] | None = None) -> int:
    """The port the phone companion connects to, defaulting to 8787."""
    value = _read(environ).get("sync_port")
    try:
        port = int(value)
    except (TypeError, ValueError):
        return DEFAULT_SYNC_PORT
    return port if 1 <= port <= 65535 else DEFAULT_SYNC_PORT


def remember_sync_port(port: int, environ: dict[str, str] | None = None) -> None:
    data = _read(environ)
    data["sync_port"] = int(port)
    _write(data, environ)


def sync_token(environ: dict[str, str] | None = None) -> str:
    """Return the shared LAN token, generating and saving one on first use."""
    data = _read(environ)
    value = data.get("sync_token")
    if isinstance(value, str) and len(value.strip()) >= 16:
        return value.strip()
    token = secrets.token_urlsafe(24)
    data["sync_token"] = token
    _write(data, environ)
    return token


def remember_sync_token(token: str, environ: dict[str, str] | None = None) -> None:
    data = _read(environ)
    data["sync_token"] = token.strip()
    _write(data, environ)


# ------------------------------------------------------------- edit sound
EDIT_SOUND_PRESETS = ("chime", "click", "bell", "soft")
DEFAULT_EDIT_SOUND = "chime"
DEFAULT_EDIT_SOUND_VOLUME = 70


def edit_sound_enabled(environ: dict[str, str] | None = None) -> bool:
    """Whether a sound plays after a transaction is edited."""
    value = _read(environ).get("edit_sound_enabled")
    return value if isinstance(value, bool) else True


def remember_edit_sound_enabled(
    enabled: bool, environ: dict[str, str] | None = None
) -> None:
    data = _read(environ)
    data["edit_sound_enabled"] = bool(enabled)
    _write(data, environ)


def edit_sound_choice(environ: dict[str, str] | None = None) -> str:
    """The saved edit sound preset, or ``custom`` for a user file."""
    value = _read(environ).get("edit_sound")
    if isinstance(value, str) and (
        value in EDIT_SOUND_PRESETS or value == "custom"
    ):
        return value
    return DEFAULT_EDIT_SOUND


def remember_edit_sound_choice(
    choice: str, environ: dict[str, str] | None = None
) -> None:
    data = _read(environ)
    key = choice.strip() if isinstance(choice, str) else ""
    if key not in EDIT_SOUND_PRESETS and key != "custom":
        key = DEFAULT_EDIT_SOUND
    data["edit_sound"] = key
    _write(data, environ)


def edit_sound_file(environ: dict[str, str] | None = None) -> str:
    """The saved custom sound file path, or an empty string."""
    value = _read(environ).get("edit_sound_file")
    return value.strip() if isinstance(value, str) else ""


def remember_edit_sound_file(
    path: str, environ: dict[str, str] | None = None
) -> None:
    data = _read(environ)
    cleaned = str(path).strip()
    if cleaned:
        data["edit_sound_file"] = cleaned
    else:
        data.pop("edit_sound_file", None)
    _write(data, environ)


def edit_sound_volume(environ: dict[str, str] | None = None) -> int:
    """The saved edit sound volume (0–100, default 70)."""
    value = _read(environ).get("edit_sound_volume")
    try:
        volume = int(value)
    except (TypeError, ValueError):
        return DEFAULT_EDIT_SOUND_VOLUME
    return max(0, min(100, volume))


def remember_edit_sound_volume(
    volume: int, environ: dict[str, str] | None = None
) -> None:
    data = _read(environ)
    try:
        value = int(volume)
    except (TypeError, ValueError):
        value = DEFAULT_EDIT_SOUND_VOLUME
    data["edit_sound_volume"] = max(0, min(100, value))
    _write(data, environ)


# ---------------------------------------------------------------- frame colors
FRAME_PANEL_KEYS = ("accounts", "spending", "revenue", "scheduled", "budgets")
FRAME_MODES = ("theme", "single", "custom")

# Built-in per-panel outline colors ("theme" mode).
DEFAULT_FRAME_COLORS: dict[str, str] = {
    "accounts": "#ba72cf",
    "spending": "#d2666e",
    "revenue": "#d2666e",
    "scheduled": "#579bd2",
    "budgets": "#58c98a",
}

_HEX_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{6})$")


def _valid_color(value) -> str:
    if isinstance(value, str):
        text = value.strip()
        if _HEX_COLOR.fullmatch(text):
            return text.lower()
    return ""


def frame_color_settings(
    environ: dict[str, str] | None = None,
) -> dict[str, object]:
    """The saved panel-frame color preference."""
    raw = _read(environ).get("frame_colors")
    mode = "theme"
    single = ""
    panels: dict[str, str] = {}
    if isinstance(raw, dict):
        candidate = raw.get("mode")
        if candidate in FRAME_MODES:
            mode = candidate
        single = _valid_color(raw.get("single"))
        stored = raw.get("panels")
        if isinstance(stored, dict):
            for key in FRAME_PANEL_KEYS:
                color = _valid_color(stored.get(key))
                if color:
                    panels[key] = color
    return {"mode": mode, "single": single, "panels": panels}


def remember_frame_colors(
    settings: dict[str, object], environ: dict[str, str] | None = None
) -> None:
    """Persist the panel-frame color preference."""
    mode = settings.get("mode")
    if mode not in FRAME_MODES:
        mode = "theme"
    stored_panels: dict[str, str] = {}
    raw_panels = settings.get("panels")
    if isinstance(raw_panels, dict):
        for key in FRAME_PANEL_KEYS:
            color = _valid_color(raw_panels.get(key))
            if color:
                stored_panels[key] = color
    data = _read(environ)
    data["frame_colors"] = {
        "mode": mode,
        "single": _valid_color(settings.get("single")),
        "panels": stored_panels,
    }
    _write(data, environ)


def resolved_frame_colors(
    environ: dict[str, str] | None = None,
) -> dict[str, str]:
    """The effective outline color for every dashboard panel."""
    settings = frame_color_settings(environ)
    if settings["mode"] == "single" and settings["single"]:
        return {key: settings["single"] for key in FRAME_PANEL_KEYS}
    if settings["mode"] == "custom":
        merged = dict(DEFAULT_FRAME_COLORS)
        merged.update(settings["panels"])
        return merged
    return dict(DEFAULT_FRAME_COLORS)


# ---------------------------------------------------------------- chart style
CHART_STYLES = ("donut", "pie", "bars")


def chart_style_choice(environ: dict[str, str] | None = None) -> str:
    """The saved Top Spending chart style."""
    value = _read(environ).get("chart_style")
    if isinstance(value, str) and value.strip().lower() in CHART_STYLES:
        return value.strip().lower()
    return "donut"


def remember_chart_style(
    style: str, environ: dict[str, str] | None = None
) -> None:
    value = style.strip().lower()
    if value not in CHART_STYLES:
        value = "donut"
    data = _read(environ)
    data["chart_style"] = value
    _write(data, environ)


# ------------------------------------------------------------ category colors
def category_color_overrides(
    environ: dict[str, str] | None = None,
) -> dict[str, str]:
    """User-chosen colors for named categories."""
    raw = _read(environ).get("category_colors")
    colors: dict[str, str] = {}
    if isinstance(raw, dict):
        for name, value in raw.items():
            if isinstance(name, str) and name.strip():
                color = _valid_color(value)
                if color:
                    colors[name.strip()] = color
    return colors


def remember_category_colors(
    colors: dict[str, str], environ: dict[str, str] | None = None
) -> None:
    """Persist user-chosen category colors (empty clears the overrides)."""
    stored: dict[str, str] = {}
    for name, value in (colors or {}).items():
        if isinstance(name, str) and name.strip():
            color = _valid_color(value)
            if color:
                stored[name.strip()] = color
    data = _read(environ)
    if stored:
        data["category_colors"] = stored
    else:
        data.pop("category_colors", None)
    _write(data, environ)


# ------------------------------------------------------- transaction strip
STRIP_TABS = ("Scheduled", "Future", "Remind")
DEFAULT_STRIP_ORDER = ("Remind", "Scheduled", "Future")


def strip_tab_order(
    environ: dict[str, str] | None = None,
) -> list[str]:
    """The saved order of the Scheduled / Future / Remind tabs."""
    raw = _read(environ).get("strip_tab_order")
    order: list[str] = []
    if isinstance(raw, list):
        for name in raw:
            if name in STRIP_TABS and name not in order:
                order.append(name)
    for name in DEFAULT_STRIP_ORDER:
        if name not in order:
            order.append(name)
    return order


def remember_strip_tab_order(
    order: list[str], environ: dict[str, str] | None = None
) -> None:
    """Persist the tab order; missing names fall back to the default order."""
    cleaned: list[str] = []
    for name in order:
        if name in STRIP_TABS and name not in cleaned:
            cleaned.append(name)
    for name in DEFAULT_STRIP_ORDER:
        if name not in cleaned:
            cleaned.append(name)
    data = _read(environ)
    data["strip_tab_order"] = cleaned
    _write(data, environ)


# ---------------------------------------------------- scheduled columns
SCHEDULED_COLUMNS = (
    ("late", "Late"),
    ("still", "Still"),
    ("flag", "Flag"),
    ("date", "Next date"),
    ("number", "Pay./Num."),
    ("payee", "Payee"),
    ("category", "Category"),
    ("status", "St."),
    ("expense", "Expense"),
    ("income", "Income"),
    ("memo", "Memo"),
    ("account", "Account"),
)
SCHEDULED_COLUMN_KEYS = tuple(key for key, _label in SCHEDULED_COLUMNS)
DEFAULT_SCHEDULED_COLUMNS = (
    "date",
    "payee",
    "category",
    "status",
    "expense",
    "income",
    "memo",
    "account",
)


def scheduled_columns_choice(
    environ: dict[str, str] | None = None,
) -> list[str]:
    """Visible columns in the Scheduled panel.

    The empty HomeBank-style status columns start hidden; they remain
    available from the column menu.
    """
    raw = _read(environ).get("scheduled_columns")
    if not isinstance(raw, list):
        return list(DEFAULT_SCHEDULED_COLUMNS)
    chosen = [key for key in SCHEDULED_COLUMN_KEYS if key in raw]
    return chosen or list(DEFAULT_SCHEDULED_COLUMNS)


def remember_scheduled_columns(
    columns: list[str], environ: dict[str, str] | None = None
) -> None:
    """Persist the visible Scheduled-panel columns."""
    chosen = [key for key in SCHEDULED_COLUMN_KEYS if key in columns]
    if not chosen:
        chosen = list(DEFAULT_SCHEDULED_COLUMNS)
    data = _read(environ)
    data["scheduled_columns"] = chosen
    _write(data, environ)


# ------------------------------------------------------- account columns
ACCOUNT_COLUMNS = (
    ("reconciled", "Reconciled"),
    ("cleared", "Cleared"),
    ("today", "Today"),
    ("future", "Future"),
)
ACCOUNT_COLUMN_KEYS = tuple(key for key, _label in ACCOUNT_COLUMNS)


def account_columns_choice(
    environ: dict[str, str] | None = None,
) -> list[str]:
    """Visible balance columns; Reconciled is always included."""
    raw = _read(environ).get("account_columns")
    if not isinstance(raw, list):
        return list(ACCOUNT_COLUMN_KEYS)
    chosen = [key for key in ACCOUNT_COLUMN_KEYS if key in raw]
    if "reconciled" not in chosen:
        chosen.insert(0, "reconciled")
    return [key for key in ACCOUNT_COLUMN_KEYS if key in chosen]


def remember_account_columns(
    columns: list[str], environ: dict[str, str] | None = None
) -> None:
    """Persist the visible balance columns (Reconciled cannot be removed)."""
    chosen = [key for key in ACCOUNT_COLUMN_KEYS if key in columns]
    if "reconciled" not in chosen:
        chosen.insert(0, "reconciled")
    data = _read(environ)
    data["account_columns"] = [
        key for key in ACCOUNT_COLUMN_KEYS if key in chosen
    ]
    _write(data, environ)


# ------------------------------------------------------------- custom themes
def theme_snapshot(environ: dict[str, str] | None = None) -> dict:
    """A serialisable snapshot of the current visual settings."""
    return {
        "base": theme_choice(environ),
        "font_family": font_family_choice(environ),
        "font_weights": font_weights_choice(environ),
        "frame_colors": frame_color_settings(environ),
        "category_colors": category_color_overrides(environ),
        "chart_style": chart_style_choice(environ),
    }


def custom_themes(
    environ: dict[str, str] | None = None,
) -> dict[str, dict]:
    """All saved theme snapshots, by name."""
    raw = _read(environ).get("custom_themes")
    if not isinstance(raw, dict):
        return {}
    themes: dict[str, dict] = {}
    for name, snapshot in raw.items():
        if isinstance(name, str) and name.strip() and isinstance(snapshot, dict):
            themes[name.strip()] = snapshot
    return themes


def remember_custom_theme(
    name: str,
    snapshot: dict,
    environ: dict[str, str] | None = None,
) -> None:
    """Save or replace a named theme snapshot."""
    clean = name.strip()
    if not clean:
        return
    data = _read(environ)
    themes = data.get("custom_themes")
    if not isinstance(themes, dict):
        themes = {}
    themes[clean] = dict(snapshot)
    data["custom_themes"] = themes
    _write(data, environ)


def delete_custom_theme(
    name: str, environ: dict[str, str] | None = None
) -> None:
    data = _read(environ)
    themes = data.get("custom_themes")
    if not isinstance(themes, dict):
        return
    themes.pop(name.strip(), None)
    if themes:
        data["custom_themes"] = themes
    else:
        data.pop("custom_themes", None)
    _write(data, environ)


def apply_theme_snapshot(
    snapshot: dict, environ: dict[str, str] | None = None
) -> None:
    """Write a saved snapshot back into the normal settings."""
    if not isinstance(snapshot, dict):
        return
    base = snapshot.get("base")
    remember_theme(
        base if isinstance(base, str) and base else DEFAULT_THEME, environ
    )
    family = snapshot.get("font_family")
    remember_font_family(family if isinstance(family, str) else "", environ)
    weights = snapshot.get("font_weights")
    remember_font_weights(weights if isinstance(weights, dict) else {}, environ)
    frames = snapshot.get("frame_colors")
    remember_frame_colors(frames if isinstance(frames, dict) else {}, environ)
    colors = snapshot.get("category_colors")
    remember_category_colors(
        colors if isinstance(colors, dict) else {}, environ
    )
    style = snapshot.get("chart_style")
    remember_chart_style(style if isinstance(style, str) else "donut", environ)


# ---------------------------------------------------------- window behaviour
LEDGER_WINDOW_MODES = ("tile", "float")


def ledger_window_mode(
    environ: dict[str, str] | None = None,
) -> str:
    """Whether ledger windows are tiled (regular) or floating (transient)."""
    value = _read(environ).get("ledger_window_mode")
    return value if value in LEDGER_WINDOW_MODES else "tile"


def remember_ledger_window_mode(
    mode: str, environ: dict[str, str] | None = None
) -> None:
    value = mode if mode in LEDGER_WINDOW_MODES else "tile"
    data = _read(environ)
    data["ledger_window_mode"] = value
    _write(data, environ)


def _write(data: dict, environ: dict[str, str] | None = None) -> None:
    config = config_path(environ)
    config.parent.mkdir(parents=True, exist_ok=True)
    temporary = config.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(config)
