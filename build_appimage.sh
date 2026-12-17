#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

APPDIR="$DIR/build/XCut.AppDir"
TOOLS_DIR="$DIR/build/appimage_tools"
OUT_APPIMAGE="$DIR/installer_out/XCut-x86_64.AppImage"

echo "=== 1. Ensuring PyInstaller Linux bundle exists ==="
if [ ! -x "$DIR/dist/XCut/XCut" ]; then
  if [ ! -x "$DIR/venv/bin/python" ]; then
    python3 -m venv --system-site-packages "$DIR/venv"
    "$DIR/venv/bin/python" -m pip install --upgrade pip
    "$DIR/venv/bin/pip" install -r "$DIR/requirements.txt" pyinstaller
  fi
  "$DIR/venv/bin/python" -m PyInstaller --noconfirm "$DIR/xcut.spec"
fi

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/lib/xcut" \
         "$APPDIR/usr/share/applications" \
         "$APPDIR/usr/share/icons/hicolor/256x256/apps" \
         "$TOOLS_DIR" "$DIR/installer_out"

echo "=== 2. Downloading static FFmpeg & FFprobe ==="
if [ ! -x "$TOOLS_DIR/ffmpeg" ] || [ ! -x "$TOOLS_DIR/ffprobe" ]; then
  FF_URL="https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz"
  curl -fsSL "$FF_URL" -o "$TOOLS_DIR/ffmpeg.tar.xz"
  tar -xf "$TOOLS_DIR/ffmpeg.tar.xz" -C "$TOOLS_DIR"
  FF_BIN_DIR="$(find "$TOOLS_DIR" -maxdepth 2 -type d -name bin | head -n1)"
  cp "$FF_BIN_DIR/ffmpeg" "$FF_BIN_DIR/ffprobe" "$TOOLS_DIR/"
  rm -rf "$TOOLS_DIR/ffmpeg.tar.xz" "$TOOLS_DIR"/ffmpeg-master-*
fi

echo "=== 4. Writing desktop metadata & icon ==="
cat > "$APPDIR/usr/share/applications/xcut.desktop" <<'EOF'
[Desktop Entry]
Name=XCut
Comment=4K Video Editor by TationX
Exec=xcut %F
Icon=xcut
Terminal=false
Type=Application
Categories=AudioVideo;Video;AudioVideoEditing;
StartupWMClass=XCut
EOF
cp "$APPDIR/usr/share/applications/xcut.desktop" "$APPDIR/xcut.desktop"
cp "$DIR/xcut_logo.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/xcut.png"
cp "$DIR/xcut_logo.png" "$APPDIR/xcut.png"

cat > "$APPDIR/usr/bin/xcut" <<'EOF'
#!/usr/bin/env bash
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export PATH="$HERE/usr/bin:$PATH"
export PYWEBVIEW_GUI="${PYWEBVIEW_GUI:-gtk}"
export WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1
if [ -d "$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1" ]; then
  export WEBKIT_EXEC_PATH="$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1"
elif [ -d "$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.0" ]; then
  export WEBKIT_EXEC_PATH="$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.0"
fi
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ] && [ -e /proc/driver/nvidia/version ]; then
  export WEBKIT_DISABLE_DMABUF_RENDERER="${WEBKIT_DISABLE_DMABUF_RENDERER:-1}"
fi
exec "$HERE/usr/lib/xcut/XCut" "$@"
EOF
chmod +x "$APPDIR/usr/bin/xcut"

echo "=== 5. Downloading linuxdeploy + GTK plugin + appimagetool ==="
LD_BIN="$TOOLS_DIR/linuxdeploy-x86_64.AppImage"
GTK_PLUG="$TOOLS_DIR/linuxdeploy-plugin-gtk.sh"
AIT_BIN="$TOOLS_DIR/appimagetool-x86_64.AppImage"
[ -x "$LD_BIN" ] || { curl -fsSL "https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/linuxdeploy-x86_64.AppImage" -o "$LD_BIN"; chmod +x "$LD_BIN"; }
[ -x "$GTK_PLUG" ] || { curl -fsSL "https://raw.githubusercontent.com/linuxdeploy/linuxdeploy-plugin-gtk/master/linuxdeploy-plugin-gtk.sh" -o "$GTK_PLUG"; chmod +x "$GTK_PLUG"; }
[ -x "$AIT_BIN" ] || { curl -fsSL "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage" -o "$AIT_BIN"; chmod +x "$AIT_BIN"; }

echo "=== 6. Bundling GTK3, WebKit2GTK & GI typelibs ==="
export DEPLOY_GTK_VERSION=3
export NO_STRIP=1
export PATH="$TOOLS_DIR:$PATH"

WEBKIT_LIB="$(ldconfig -p | awk '/libwebkit2gtk-4\.1\.so\.0/{print $NF; exit}')"
[ -n "$WEBKIT_LIB" ] || WEBKIT_LIB="$(ldconfig -p | awk '/libwebkit2gtk-4\.0\.so\.0/{print $NF; exit}')"
JSC_LIB="$(ldconfig -p | awk '/libjavascriptcoregtk-4\.1\.so\.0/{print $NF; exit}')"
[ -n "$JSC_LIB" ] || JSC_LIB="$(ldconfig -p | awk '/libjavascriptcoregtk-4\.0\.so\.0/{print $NF; exit}')"

EXTRA_LIBS=()
[ -n "$WEBKIT_LIB" ] && EXTRA_LIBS+=(--library "$WEBKIT_LIB")
[ -n "$JSC_LIB" ] && EXTRA_LIBS+=(--library "$JSC_LIB")

GTK_LIB="$(ldconfig -p | awk '/libgtk-3\.so\.0/{print $NF; exit}')"
[ -n "$GTK_LIB" ] && EXTRA_LIBS+=(--library "$GTK_LIB")

"$LD_BIN" --appimage-extract-and-run \
  --appdir "$APPDIR" \
  -d "$APPDIR/usr/share/applications/xcut.desktop" \
  -i "$APPDIR/usr/share/icons/hicolor/256x256/apps/xcut.png" \
  "${EXTRA_LIBS[@]}" \
  --plugin gtk

echo "=== 6b. Copying XCut bundle, FFmpeg & WebKit/GStreamer runtime after linuxdeploy ==="
cp -a "$DIR/dist/XCut/." "$APPDIR/usr/lib/xcut/"
cp "$DIR/xcut_logo.png" "$APPDIR/usr/lib/xcut/xcut_logo.png"
cp "$TOOLS_DIR/ffmpeg" "$TOOLS_DIR/ffprobe" "$APPDIR/usr/bin/"
chmod +x "$APPDIR/usr/bin/ffmpeg" "$APPDIR/usr/bin/ffprobe"

for wdir in /usr/lib/x86_64-linux-gnu/webkit2gtk-4.1 /usr/lib/x86_64-linux-gnu/webkit2gtk-4.0; do
  if [ -d "$wdir" ]; then
    mkdir -p "$APPDIR/usr/lib/x86_64-linux-gnu"
    cp -a "$wdir" "$APPDIR/usr/lib/x86_64-linux-gnu/"
    break
  fi
done

if [ -d /usr/lib/x86_64-linux-gnu/gstreamer-1.0 ]; then
  mkdir -p "$APPDIR/usr/lib/x86_64-linux-gnu"
  cp -a /usr/lib/x86_64-linux-gnu/gstreamer-1.0 "$APPDIR/usr/lib/x86_64-linux-gnu/"
fi

# Keep linuxdeploy's apprun-hooks while delegating to our wrapper script
cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "$0")")"
export APPDIR="$HERE"
if [ -d "$HERE/apprun-hooks" ]; then
  for hook in "$HERE"/apprun-hooks/*.sh; do
    [ -r "$hook" ] && . "$hook"
  done
fi
export LD_LIBRARY_PATH="$HERE/usr/lib:$HERE/usr/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH:-}"
export GI_TYPELIB_PATH="$HERE/usr/lib/girepository-1.0:$HERE/usr/lib/x86_64-linux-gnu/girepository-1.0:${GI_TYPELIB_PATH:-}"
if [ -d "$HERE/usr/lib/x86_64-linux-gnu/gstreamer-1.0" ]; then
  export GST_PLUGIN_SYSTEM_PATH_1_0="$HERE/usr/lib/x86_64-linux-gnu/gstreamer-1.0:${GST_PLUGIN_SYSTEM_PATH_1_0:-/usr/lib/x86_64-linux-gnu/gstreamer-1.0}"
fi
exec "$HERE/usr/bin/xcut" "$@"
EOF
chmod +x "$APPDIR/AppRun"

echo "=== 7. Creating XCut-x86_64.AppImage ==="
ARCH=x86_64 "$AIT_BIN" --appimage-extract-and-run "$APPDIR" "$OUT_APPIMAGE"
chmod +x "$OUT_APPIMAGE"

echo ""
echo "SUCCESS! Self-contained AppImage created at: $OUT_APPIMAGE"
