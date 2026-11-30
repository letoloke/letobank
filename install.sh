#!/usr/bin/env bash
# Install LetoBank for the current user: venv, launcher entry, icon and command.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/256x256/apps"
ICON_PATH="$ICON_DIR/letobank.png"
DESKTOP_PATH="$APPS_DIR/letobank.desktop"
PYTHON="$APP_DIR/.venv/bin/python"

echo "LetoBank installer"
echo "  app:  $APP_DIR"
echo "  data: $DATA_HOME"
echo "  bin:  $BIN_DIR"

if [ ! -x "$PYTHON" ]; then
    echo "Creating the virtual environment…"
    python3 -m venv "$APP_DIR/.venv"
fi

echo "Installing Python dependencies…"
"$PYTHON" -m pip install -r "$APP_DIR/requirements.txt"

chmod +x "$APP_DIR/run.sh"
mkdir -p "$BIN_DIR" "$APPS_DIR" "$ICON_DIR"

cat > "$BIN_DIR/letobank" <<EOF
#!/usr/bin/env bash
exec "$APP_DIR/run.sh" "\$@"
EOF
chmod +x "$BIN_DIR/letobank"

cat > "$BIN_DIR/letobank-update" <<EOF
#!/usr/bin/env bash
exec "$APP_DIR/update.sh" "\$@"
EOF
chmod +x "$BIN_DIR/letobank-update"

echo "Rendering the application icon…"
(
    cd "$APP_DIR"
    "$PYTHON" - "$ICON_PATH" <<'PY'
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "1"

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from contapy.app import build_app_icon
from contapy.theme import apply_theme, select_theme

app = QApplication([])
select_theme("letobank-cli")
apply_theme(app)
pixmap = build_app_icon(256).pixmap(256, 256)
if pixmap.width() != 256 or pixmap.height() != 256:
    pixmap = pixmap.scaled(
        256,
        256,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
pixmap.save(sys.argv[1], "PNG")
PY
)

cat > "$DESKTOP_PATH" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=LetoBank
GenericName=Personal Finance
Comment=Local-first personal finance dashboard
Exec="$BIN_DIR/letobank"
TryExec=$BIN_DIR/letobank
Icon=$ICON_PATH
Terminal=false
Categories=Office;Finance;
Keywords=finance;budget;accounts;ledger;bank;
StartupNotify=true
StartupWMClass=letobank
EOF

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
fi

echo
echo "Installed."
echo "  launcher entry: $DESKTOP_PATH"
echo "  command:        $BIN_DIR/letobank"
echo "  update:         $BIN_DIR/letobank-update"
echo "  icon:           $ICON_PATH"
echo
echo "Search for “LetoBank” in your application launcher."
