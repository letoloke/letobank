#!/usr/bin/env bash
# Remove the per-user launcher entry, icon and letobank command.
# The app folder, virtual environment, database and config are left untouched.
set -euo pipefail

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/256x256/apps"

rm -f "$APPS_DIR/letobank.desktop"
rm -f "$HOME/.local/bin/letobank"
rm -f "$ICON_DIR/letobank.png"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Removed the LetoBank launcher entry, icon and command."
echo "The app folder, .venv, database and config were not touched."
