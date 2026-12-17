#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

if [ ! -x "$DIR/venv/bin/python" ]; then
  echo "Creating venv first via setup_cachyos.sh..."
  bash "$DIR/setup_cachyos.sh"
fi

echo "=== 1. Checking PyInstaller ==="
"$DIR/venv/bin/python" -m PyInstaller --version >/dev/null 2>&1 || \
  "$DIR/venv/bin/pip" install pyinstaller

echo "=== 2. Building standalone Linux binary (dist/XCut) ==="
"$DIR/venv/bin/python" -m PyInstaller --noconfirm xcut.spec

echo "=== 3. Adding Linux launcher & desktop installer to dist/XCut ==="
cp "$DIR/xcut_logo.png" "$DIR/dist/XCut/xcut_logo.png"
cat > "$DIR/dist/XCut/run.sh" <<'EOF'
#!/usr/bin/env bash
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ] && [ -e /proc/driver/nvidia/version ]; then
  export WEBKIT_DISABLE_DMABUF_RENDERER="${WEBKIT_DISABLE_DMABUF_RENDERER:-1}"
fi
export PYWEBVIEW_GUI="${PYWEBVIEW_GUI:-gtk}"
exec "$DIR/XCut" "$@"
EOF
chmod +x "$DIR/dist/XCut/run.sh"

cat > "$DIR/dist/XCut/install_desktop.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APP_DIR"
cat > "$APP_DIR/xcut.desktop" <<DESK
[Desktop Entry]
Name=XCut
Comment=4K Video Editor by TationX
Exec=$DIR/run.sh %F
Icon=$DIR/xcut_logo.png
Terminal=false
Type=Application
Categories=AudioVideo;Video;AudioVideoEditing;
StartupWMClass=XCut
DESK
chmod +x "$APP_DIR/xcut.desktop"
update-desktop-database "$APP_DIR" 2>/dev/null || true
echo "Installed XCut launcher into $APP_DIR/xcut.desktop"
EOF
chmod +x "$DIR/dist/XCut/install_desktop.sh"

echo "=== 4. Packaging installer_out/XCut-Linux-x86_64.tar.gz ==="
mkdir -p "$DIR/installer_out"
tar -C "$DIR/dist" -czf "$DIR/installer_out/XCut-Linux-x86_64.tar.gz" XCut

echo ""
echo "SUCCESS! Linux package created at:"
echo "  $DIR/installer_out/XCut-Linux-x86_64.tar.gz"
echo "Upload this archive to GitHub Releases alongside XCut-Setup.exe."
