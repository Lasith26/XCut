# Maintainer: TationX / Lasith26
pkgname=xcut
pkgver=1.0.3
pkgrel=1
pkgdesc="XCut — Desktop 4K Video Editor for Shorts & Gaming Edits (by TationX)"
arch=('any')
url="https://github.com/Lasith26/XCut"
license=('MIT')
depends=(
  'python'
  'python-pip'
  'python-gobject'
  'gtk3'
  'webkit2gtk-4.1'
  'ffmpeg'
  'xdg-utils'
  'python-numpy'
  'python-pillow'
  'python-requests'
)
optdepends=(
  'nvidia-utils: NVIDIA NVENC hardware encoding & CUDA decoding'
  'libva-mesa-driver: AMD/Intel VA-API hardware decoding'
)

package() {
  local srcdir_root="$startdir"
  install -dm755 "$pkgdir/opt/xcut"
  install -Dm644 "$srcdir_root/xcut.py" "$pkgdir/opt/xcut/xcut.py"
  install -Dm644 "$srcdir_root/xcut_ui.html" "$pkgdir/opt/xcut/xcut_ui.html"
  install -Dm644 "$srcdir_root/xcut_logo.png" "$pkgdir/opt/xcut/xcut_logo.png"
  install -Dm644 "$srcdir_root/xcut_logo.ico" "$pkgdir/opt/xcut/xcut_logo.ico"
  install -Dm644 "$srcdir_root/requirements.txt" "$pkgdir/opt/xcut/requirements.txt"
  install -Dm644 "$srcdir_root/LICENSE" "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
  install -Dm644 "$srcdir_root/xcut_logo.png" "$pkgdir/usr/share/pixmaps/xcut.png"

  install -dm755 "$pkgdir/usr/bin"
  cat > "$pkgdir/usr/bin/xcut" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
VENV_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/xcut/venv"
REQ_STAMP="$VENV_DIR/.req_sha256"
CUR_HASH="$(sha256sum /opt/xcut/requirements.txt | awk '{print $1}')"
if [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "First-time setup: initializing XCut Python environment..."
  python -m venv --system-site-packages "$VENV_DIR"
  "$VENV_DIR/bin/pip" install --upgrade pip
  "$VENV_DIR/bin/pip" install -r /opt/xcut/requirements.txt
  echo "$CUR_HASH" > "$REQ_STAMP"
elif [ ! -f "$REQ_STAMP" ] || [ "$(cat "$REQ_STAMP")" != "$CUR_HASH" ]; then
  echo "Updating XCut Python dependencies..."
  "$VENV_DIR/bin/pip" install -r /opt/xcut/requirements.txt
  echo "$CUR_HASH" > "$REQ_STAMP"
fi
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ] && [ -e /proc/driver/nvidia/version ]; then
  export WEBKIT_DISABLE_DMABUF_RENDERER="${WEBKIT_DISABLE_DMABUF_RENDERER:-1}"
fi
export PYWEBVIEW_GUI="${PYWEBVIEW_GUI:-gtk}"
exec "$VENV_DIR/bin/python" /opt/xcut/xcut.py "$@"
EOF
  chmod 755 "$pkgdir/usr/bin/xcut"

  install -dm755 "$pkgdir/usr/share/applications"
  cat > "$pkgdir/usr/share/applications/xcut.desktop" <<'EOF'
[Desktop Entry]
Name=XCut
Comment=4K Video Editor by TationX
Exec=/usr/bin/xcut %F
Icon=xcut
Terminal=false
Type=Application
Categories=AudioVideo;Video;AudioVideoEditing;
StartupWMClass=XCut
EOF
}
