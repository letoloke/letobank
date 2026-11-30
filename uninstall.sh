#!/usr/bin/env bash
# Remove the per-user launcher entry, icon and letobank command.
# With --purge, also offer to delete the database, config, activity log and backups.
set -euo pipefail

PURGE=0
if [ "${1:-}" = "--purge" ]; then
    PURGE=1
fi

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
APPS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/256x256/apps"

rm -f "$APPS_DIR/letobank.desktop"
rm -f "$HOME/.local/bin/letobank"
rm -f "$HOME/.local/bin/letobank-update"
rm -f "$ICON_DIR/letobank.png"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Removed the LetoBank launcher entry, icon and command."
echo "The app folder and .venv were not touched."

if [ "$PURGE" = 1 ]; then
    printf 'Also delete the database, settings, activity log and backups? [y/N] '
    read -r reply
    case "$reply" in
        [yY]*)
            rm -rf "$DATA_HOME/contapy" "$CONFIG_HOME/contapy"
            echo "Removed $DATA_HOME/contapy and $CONFIG_HOME/contapy."
            ;;
        *)
            echo "Kept your database and settings."
            ;;
    esac
fi
