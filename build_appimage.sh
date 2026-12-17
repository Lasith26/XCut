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
export XCUT_APPDIR="$HERE"
export PYWEBVIEW_GUI="${PYWEBVIEW_GUI:-gtk}"
export WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1
export WEBKIT_DISABLE_DMABUF_RENDERER="${WEBKIT_DISABLE_DMABUF_RENDERER:-1}"
if [ -d "$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1" ]; then
  export WEBKIT_EXEC_PATH="$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1"
  export WEBKIT_INJECTED_BUNDLE_PATH="$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/injected-bundle"
elif [ -d "$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.0" ]; then
  export WEBKIT_EXEC_PATH="$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.0"
  export WEBKIT_INJECTED_BUNDLE_PATH="$HERE/usr/lib/x86_64-linux-gnu/webkit2gtk-4.0/injected-bundle"
fi
if [ -f "$HERE/usr/lib/libxcut_webkit_shim.so" ]; then
  export LD_PRELOAD="$HERE/usr/lib/libxcut_webkit_shim.so${LD_PRELOAD:+:$LD_PRELOAD}"
fi
exec "$HERE/usr/lib/xcut/XCut" "$@"
EOF
chmod +x "$APPDIR/usr/bin/xcut"

echo "=== 4b. Compiling WebKit path-remap shim ==="
cat > "$TOOLS_DIR/xcut_webkit_shim.c" <<'CEOF'
#define _GNU_SOURCE
#include <dlfcn.h>
#include <limits.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int (*real_execve)(const char *, char *const[], char *const[]) = NULL;
static int (*real_execv)(const char *, char *const[]) = NULL;
static int (*real_execvp)(const char *, char *const[]) = NULL;
static int (*real_execvpe)(const char *, char *const[], char *const[]) = NULL;
static int (*real_posix_spawn)(pid_t *, const char *, const posix_spawn_file_actions_t *, const posix_spawnattr_t *, char *const[], char *const[]) = NULL;
static int (*real_posix_spawnp)(pid_t *, const char *, const posix_spawn_file_actions_t *, const posix_spawnattr_t *, char *const[], char *const[]) = NULL;
static void *(*real_dlopen)(const char *, int) = NULL;
static int (*real_access)(const char *, int) = NULL;
static int (*real_faccessat)(int, const char *, int, int) = NULL;

__attribute__((constructor))
static void xcut_shim_init(void) {
    real_execve = dlsym(RTLD_NEXT, "execve");
    real_execv = dlsym(RTLD_NEXT, "execv");
    real_execvp = dlsym(RTLD_NEXT, "execvp");
    real_execvpe = dlsym(RTLD_NEXT, "execvpe");
    real_posix_spawn = dlsym(RTLD_NEXT, "posix_spawn");
    real_posix_spawnp = dlsym(RTLD_NEXT, "posix_spawnp");
    real_dlopen = dlsym(RTLD_NEXT, "dlopen");
    real_access = dlsym(RTLD_NEXT, "access");
    real_faccessat = dlsym(RTLD_NEXT, "faccessat");
}

static const char *rewrite_webkit_path(const char *path, char *buf, size_t bufsz) {
    if (!path) return NULL;
    const char *appdir = getenv("XCUT_APPDIR");
    if (!appdir || !appdir[0]) return path;
    static const char *prefixes[] = {
        "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1",
        "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.0",
        "/usr/libexec/webkit2gtk-4.1",
        "/usr/libexec/webkit2gtk-4.0",
        "/usr/lib/webkit2gtk-4.1",
        "/usr/lib/webkit2gtk-4.0",
        NULL
    };
    static const char *targets[] = {
        "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1",
        "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.0",
        "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1",
        "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.0",
        "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1",
        "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.0",
        NULL
    };
    for (int i = 0; prefixes[i]; i++) {
        size_t plen = strlen(prefixes[i]);
        if (strncmp(path, prefixes[i], plen) == 0 && (path[plen] == '\0' || path[plen] == '/')) {
            snprintf(buf, bufsz, "%s%s%s", appdir, targets[i], path + plen);
            return buf;
        }
    }
    return path;
}

int execve(const char *pathname, char *const argv[], char *const envp[]) {
    if (!real_execve) xcut_shim_init();
    char buf[PATH_MAX];
    return real_execve(rewrite_webkit_path(pathname, buf, sizeof(buf)), argv, envp);
}

int execv(const char *pathname, char *const argv[]) {
    if (!real_execv) xcut_shim_init();
    char buf[PATH_MAX];
    return real_execv(rewrite_webkit_path(pathname, buf, sizeof(buf)), argv);
}

int execvp(const char *file, char *const argv[]) {
    if (!real_execvp) xcut_shim_init();
    char buf[PATH_MAX];
    return real_execvp(rewrite_webkit_path(file, buf, sizeof(buf)), argv);
}

int execvpe(const char *file, char *const argv[], char *const envp[]) {
    if (!real_execvpe) xcut_shim_init();
    char buf[PATH_MAX];
    return real_execvpe(rewrite_webkit_path(file, buf, sizeof(buf)), argv, envp);
}

int posix_spawn(pid_t *pid, const char *path, const posix_spawn_file_actions_t *fa, const posix_spawnattr_t *attr, char *const argv[], char *const envp[]) {
    if (!real_posix_spawn) xcut_shim_init();
    char buf[PATH_MAX];
    return real_posix_spawn(pid, rewrite_webkit_path(path, buf, sizeof(buf)), fa, attr, argv, envp);
}

int posix_spawnp(pid_t *pid, const char *file, const posix_spawn_file_actions_t *fa, const posix_spawnattr_t *attr, char *const argv[], char *const envp[]) {
    if (!real_posix_spawnp) xcut_shim_init();
    char buf[PATH_MAX];
    return real_posix_spawnp(pid, rewrite_webkit_path(file, buf, sizeof(buf)), fa, attr, argv, envp);
}

void *dlopen(const char *filename, int flags) {
    if (!real_dlopen) xcut_shim_init();
    char buf[PATH_MAX];
    return real_dlopen(rewrite_webkit_path(filename, buf, sizeof(buf)), flags);
}

int access(const char *pathname, int mode) {
    if (!real_access) xcut_shim_init();
    char buf[PATH_MAX];
    return real_access(rewrite_webkit_path(pathname, buf, sizeof(buf)), mode);
}

int faccessat(int dirfd, const char *pathname, int mode, int flags) {
    if (!real_faccessat) xcut_shim_init();
    char buf[PATH_MAX];
    return real_faccessat(dirfd, rewrite_webkit_path(pathname, buf, sizeof(buf)), mode, flags);
}
CEOF
gcc -shared -fPIC -O2 "$TOOLS_DIR/xcut_webkit_shim.c" -o "$APPDIR/usr/lib/libxcut_webkit_shim.so" -ldl

echo "=== 5. Downloading linuxdeploy + GTK plugin + appimagetool ==="
LD_BIN="$TOOLS_DIR/linuxdeploy-x86_64.AppImage"
GTK_PLUG="$TOOLS_DIR/linuxdeploy-plugin-gtk.sh"
AIT_BIN="$TOOLS_DIR/appimagetool-x86_64.AppImage"
[ -x "$LD_BIN" ] || { curl -fsSL "https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/linuxdeploy-x86_64.AppImage" -o "$LD_BIN"; chmod +x "$LD_BIN"; }
[ -x "$GTK_PLUG" ] || { curl -fsSL "https://raw.githubusercontent.com/linuxdeploy/linuxdeploy-plugin-gtk/master/linuxdeploy-plugin-gtk.sh" -o "$GTK_PLUG"; chmod +x "$GTK_PLUG"; }
[ -x "$AIT_BIN" ] || { curl -fsSL "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage" -o "$AIT_BIN"; chmod +x "$AIT_BIN"; }

echo "=== 6. Bundling GTK3, WebKit2GTK, WebKit helpers & GI typelibs ==="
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

for wdir in /usr/lib/x86_64-linux-gnu/webkit2gtk-4.1 /usr/lib/x86_64-linux-gnu/webkit2gtk-4.0; do
  if [ -d "$wdir" ]; then
    mkdir -p "$APPDIR/usr/lib/x86_64-linux-gnu"
    cp -a "$wdir" "$APPDIR/usr/lib/x86_64-linux-gnu/"
    WNAME="$(basename "$wdir")"
    for helper in WebKitNetworkProcess WebKitWebProcess WebKitGPUProcess; do
      if [ -x "$APPDIR/usr/lib/x86_64-linux-gnu/$WNAME/$helper" ]; then
        EXTRA_LIBS+=(--deploy-deps-only "$APPDIR/usr/lib/x86_64-linux-gnu/$WNAME/$helper")
      fi
    done
    break
  fi
done

"$LD_BIN" --appimage-extract-and-run \
  --appdir "$APPDIR" \
  -d "$APPDIR/usr/share/applications/xcut.desktop" \
  -i "$APPDIR/usr/share/icons/hicolor/256x256/apps/xcut.png" \
  "${EXTRA_LIBS[@]}" \
  --plugin gtk

echo "=== 6b. Copying XCut bundle, FFmpeg & GStreamer runtime after linuxdeploy ==="
cp -a "$DIR/dist/XCut/." "$APPDIR/usr/lib/xcut/"
cp "$DIR/xcut_logo.png" "$APPDIR/usr/lib/xcut/xcut_logo.png"
cp "$TOOLS_DIR/ffmpeg" "$TOOLS_DIR/ffprobe" "$APPDIR/usr/bin/"
chmod +x "$APPDIR/usr/bin/ffmpeg" "$APPDIR/usr/bin/ffprobe"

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
