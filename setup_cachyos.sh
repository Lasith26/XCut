#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=== 1. Installing CachyOS / Arch Linux system packages ==="
sudo pacman -S --needed --noconfirm \
  python \
  python-pip \
  ffmpeg \
  gtk3 \
  webkit2gtk-4.1 \
  python-gobject \
  xdg-utils

echo "=== 2. Creating Python venv (with system PyGObject access) ==="
python -m venv --system-site-packages venv
"$DIR/venv/bin/python" -m pip install --upgrade pip
"$DIR/venv/bin/pip" install -r requirements.txt

chmod +x "$DIR/run_xcut_linux.sh" "$DIR/build_linux.sh" 2>/dev/null || true

echo "=== 3. Installing Desktop Entry for CachyOS Launcher ==="
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APP_DIR"
cat > "$APP_DIR/xcut.desktop" <<EOF
[Desktop Entry]
Name=XCut
Comment=4K Video Editor by TationX
Exec=$DIR/run_xcut_linux.sh %F
Icon=$DIR/xcut_logo.png
Terminal=false
Type=Application
Categories=AudioVideo;Video;AudioVideoEditing;
StartupWMClass=XCut
EOF
chmod +x "$APP_DIR/xcut.desktop"
update-desktop-database "$APP_DIR" 2>/dev/null || true

echo ""
echo "Setup complete! Launch XCut from your CachyOS application menu or run:"
echo "  ./run_xcut_linux.sh"
