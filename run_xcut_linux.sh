#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Prevent blank WebKitGTK window on NVIDIA + Wayland (CachyOS default on Plasma/Hyprland/GNOME)
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ] && [ -e /proc/driver/nvidia/version ]; then
  export WEBKIT_DISABLE_DMABUF_RENDERER="${WEBKIT_DISABLE_DMABUF_RENDERER:-1}"
fi

# Prefer GTK + WebKit2GTK backend on Arch/CachyOS
export PYWEBVIEW_GUI="${PYWEBVIEW_GUI:-gtk}"

if [ -x "$DIR/venv/bin/python" ]; then
  exec "$DIR/venv/bin/python" "$DIR/xcut.py" "$@"
elif [ -x "$DIR/XCut" ]; then
  exec "$DIR/XCut" "$@"
else
  exec python3 "$DIR/xcut.py" "$@"
fi
