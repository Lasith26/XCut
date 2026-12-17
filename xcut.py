import base64
import copy
import json
import math
import mimetypes
import os
import re
import shutil
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import librosa
import numpy as np
import requests
import webview

try:
    from webview.dom import DOMEventHandler
except Exception:
    DOMEventHandler = None

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".wmv"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".opus", ".wma"}

APP_VERSION = "1.0.3"
GITHUB_REPO = "Lasith26/XCut"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
DEFAULT_DISCORD_CLIENT_ID = "1583093009644265494"


def _parse_version(ver: str) -> tuple:
    parts = [int(x) for x in re.findall(r"\d+", str(ver or "0"))]
    return tuple(parts) if parts else (0,)

IS_FROZEN = getattr(sys, "frozen", False)
EXE_DIR = Path(sys.executable).parent if IS_FROZEN else Path(__file__).parent
BASE_DIR = Path(getattr(sys, "_MEIPASS", EXE_DIR)) if IS_FROZEN else Path(__file__).parent
if IS_FROZEN:
    if os.name == "nt":
        APP_DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "XCut"
    else:
        APP_DATA_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "XCut"
else:
    APP_DATA_DIR = BASE_DIR
APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = APP_DATA_DIR / "config.json"
AUTOSAVE_PATH = APP_DATA_DIR / "autosave.xcut"
UI_HTML_PATH = BASE_DIR / "xcut_ui.html"
LOGO_PATH = BASE_DIR / "xcut_logo.png"
ICON_PATH = BASE_DIR / "xcut_logo.ico"
TEMP_DIR = Path(tempfile.mkdtemp(prefix="xcut_"))

# Ensure bundled ffmpeg/ffprobe next to XCut.exe are always found on PATH
os.environ["PATH"] = f"{EXE_DIR}{os.pathsep}{BASE_DIR}{os.pathsep}" + os.environ.get("PATH", "")

MEDIA_LOCK = threading.Lock()
MEDIA_FILES = {}
PROBE_CACHE = {}
PROBE_LOCK = threading.Lock()

mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/quicktime", ".mov")
mimetypes.add_type("video/webm", ".webm")
mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("audio/wav", ".wav")
mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/flac", ".flac")

TRANSITIONS = {
    "none": None, "fade": "fade", "fadeblack": "fadeblack", "fadewhite": "fadewhite",
    "dissolve": "dissolve", "wipeleft": "wipeleft", "wiperight": "wiperight",
    "wipeup": "wipeup", "wipedown": "wipedown",
    "slideleft": "slideleft", "slideright": "slideright",
    "slideup": "slideup", "slidedown": "slidedown",
    "circleopen": "circleopen", "circleclose": "circleclose",
    "pixelize": "pixelize", "zoomin": "zoomin",
    "radial": "radial", "smoothleft": "smoothleft", "smoothright": "smoothright",
}


_LOW_PRIO = (0x00004000 if os.name == "nt" else 0)  # BELOW_NORMAL_PRIORITY_CLASS on Windows


def run_cmd(cmd, cwd=None, low_prio=False):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    if low_prio and os.name == "nt":
        flags |= _LOW_PRIO
    preexec = (lambda: os.nice(10)) if (low_prio and os.name != "nt" and hasattr(os, "nice")) else None
    return subprocess.run(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
        creationflags=flags, preexec_fn=preexec,
    )


def get_encoders():
    out = run_cmd(["ffmpeg", "-hide_banner", "-encoders"]).stdout
    return ("h264_nvenc" in out), ("hevc_nvenc" in out)


def get_hw_decode() -> str:
    out = (run_cmd(["ffmpeg", "-hide_banner", "-hwaccels"]).stdout or "").lower().splitlines()
    accels = {line.strip() for line in out if line.strip() and "hardware" not in line}
    prefs = ("cuda", "d3d11va", "d3d12va", "qsv") if os.name == "nt" else ("cuda", "vaapi", "qsv", "vulkan")
    for pref in prefs:
        if pref in accels:
            return pref
    return ""


def probe_media(path: str) -> dict:
    norm = os.path.normpath(path)
    try:
        st = os.stat(norm)
        ck = (norm, st.st_mtime_ns, st.st_size)
        with PROBE_LOCK:
            if ck in PROBE_CACHE:
                return dict(PROBE_CACHE[ck])
    except OSError:
        ck = None

    res = run_cmd([
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", norm,
    ])
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {res.stderr[:250]}")
    data = json.loads(res.stdout)
    duration = float(data.get("format", {}).get("duration", 0.0) or 0.0)
    streams = data.get("streams", [])
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    meta = {
        "duration": max(0.2, duration),
        "hasAudio": has_audio,
        "width": int(v_stream.get("width", 1920)) if v_stream else 0,
        "height": int(v_stream.get("height", 1080)) if v_stream else 0,
    }
    if ck is not None:
        with PROBE_LOCK:
            PROBE_CACHE[ck] = dict(meta)
    return meta


def extract_waveform(path: str, bins: int = 2400) -> list:
    try:
        bins = max(120, min(6000, int(bins or 2400)))
        flags = subprocess.CREATE_NO_WINDOW | _LOW_PRIO if os.name == "nt" else 0
        preexec = (lambda: os.nice(10)) if (os.name != "nt" and hasattr(os, "nice")) else None
        res = subprocess.run(
            ["ffmpeg", "-v", "error", "-threads", "2", "-t", "1800", "-i", path, "-vn", "-ac", "1", "-ar", "6000", "-f", "s16le", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=flags, preexec_fn=preexec,
        )
        raw = res.stdout
        if len(raw) < 4:
            return [0.15] * bins
        pcm = np.abs(np.frombuffer(raw, dtype=np.int16).astype(np.float32))
        if pcm.size < bins:
            return [0.2] * bins
        trim_len = (pcm.size // bins) * bins
        if trim_len >= bins:
            peaks = pcm[:trim_len].reshape(bins, -1).max(axis=1)
        else:
            peaks = np.array([float(np.max(c)) for c in np.array_split(pcm, bins)], dtype=np.float32)
        hi = float(np.percentile(peaks, 99.4)) if peaks.size else 1.0
        peak = max(hi, float(np.max(peaks)) * 0.85) if peaks.size else 1.0
        if peak < 1e-3:
            return [0.03] * bins
        env = np.power(np.clip(peaks / peak, 0.0, 1.0), 0.72)
        return [round(float(x), 3) for x in np.clip(env, 0.03, 1.0)]
    except Exception:
        return [0.2] * min(bins, 120)


def extract_thumbnail(path: str, out_jpg: Path, duration: float, hw_decode: str = "") -> bool:
    ss = min(1.0, max(0.0, duration * 0.15))
    cmd = ["ffmpeg", "-y"]
    if hw_decode:
        cmd += ["-hwaccel", "auto"]
    cmd += ["-ss", f"{ss:.2f}", "-noaccurate_seek", "-i", path, "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "6", str(out_jpg)]
    res = run_cmd(cmd, low_prio=True)
    if (res.returncode != 0 or not out_jpg.exists()) and hw_decode:
        res = run_cmd(["ffmpeg", "-y", "-ss", f"{ss:.2f}", "-i", path, "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "6", str(out_jpg)], low_prio=True)
    return res.returncode == 0 and out_jpg.exists()


def extract_filmstrip(path: str, out_jpg: Path, duration: float, count: int = 24, hw_decode: str = "") -> bool:
    dur = max(0.4, float(duration or 1.0))
    count = max(8, min(32, int(count)))
    fps_val = (count + 0.6) / dur
    vf = f"fps={fps_val:.5f},scale=96:54:force_original_aspect_ratio=increase,crop=96:54,tile={count}x1"
    cmds = []
    if dur >= 8.0:
        cmds.append(["ffmpeg", "-y", "-skip_frame", "nokey", "-threads", "2", "-i", path, "-frames:v", "1", "-vf", vf, "-q:v", "6", str(out_jpg)])
    c2 = ["ffmpeg", "-y", "-threads", "2"]
    if hw_decode:
        c2 += ["-hwaccel", "auto"]
    c2 += ["-i", path, "-frames:v", "1", "-vf", vf, "-q:v", "6", str(out_jpg)]
    cmds.append(c2)
    cmds.append(["ffmpeg", "-y", "-threads", "2", "-i", path, "-frames:v", "1", "-vf", vf, "-q:v", "6", str(out_jpg)])
    for cmd in cmds:
        res = run_cmd(cmd, low_prio=True)
        if res.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 200:
            return True
    return False


class DiscordRPC:
    """Lightweight cross-platform Discord Rich Presence client (Windows named pipe + Linux/Unix socket)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pipe = None
        self._sock = None
        self._enabled = False
        self._client_id = ""
        self._connected = False
        self._state_str = "off"
        self._detail_str = ""
        self._start_ts = int(time.time())
        self._last_activity = None

    def _close_pipe(self):
        if self._pipe is not None:
            try:
                self._pipe.close()
            except Exception:
                pass
            self._pipe = None
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        self._connected = False

    def _read_exact(self, n: int) -> bytes:
        if self._sock is not None:
            buf = bytearray()
            while len(buf) < n:
                chunk = self._sock.recv(n - len(buf))
                if not chunk:
                    raise EOFError("Discord IPC closed")
                buf.extend(chunk)
            return bytes(buf)
        data = self._pipe.read(n)
        if not data or len(data) < n:
            raise EOFError("Discord IPC closed")
        return data

    def _send(self, opcode: int, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        frame = struct.pack("<II", opcode, len(data)) + data
        if self._sock is not None:
            self._sock.sendall(frame)
        else:
            self._pipe.write(frame)
            self._pipe.flush()

    def _recv(self):
        hdr = self._read_exact(8)
        op, length = struct.unpack("<II", hdr)
        body = self._read_exact(length) if length > 0 else b""
        return op, json.loads(body.decode("utf-8", errors="replace")) if body else {}

    def _unix_socket_candidates(self):
        dirs = []
        for env_k in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP"):
            val = os.environ.get(env_k)
            if val:
                dirs.append(Path(val))
        dirs.append(Path("/tmp"))
        if os.environ.get("XDG_RUNTIME_DIR"):
            rt = Path(os.environ["XDG_RUNTIME_DIR"])
            dirs.extend([rt / "app" / "com.discordapp.Discord", rt / "snap.discord"])
        seen = set()
        for d in dirs:
            for i in range(10):
                cand = str(d / f"discord-ipc-{i}")
                if cand not in seen:
                    seen.add(cand)
                    yield cand

    def _connect(self) -> bool:
        cid = self._client_id.strip()
        if not cid:
            self._state_str = "needs_id"
            self._detail_str = "Set Discord App ID"
            return False

        if os.name == "nt":
            for i in range(10):
                pipe_path = rf"\\.\pipe\discord-ipc-{i}"
                try:
                    f = open(pipe_path, "r+b", buffering=0)
                    self._pipe = f
                    self._send(0, {"v": 1, "client_id": cid})
                    self._recv()
                    self._connected = True
                    self._state_str = "connected"
                    self._detail_str = "Connected to Discord"
                    return True
                except Exception:
                    self._close_pipe()
        elif hasattr(socket, "AF_UNIX"):
            for sock_path in self._unix_socket_candidates():
                if not os.path.exists(sock_path):
                    continue
                try:
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(3.0)
                    s.connect(sock_path)
                    self._sock = s
                    self._send(0, {"v": 1, "client_id": cid})
                    self._recv()
                    self._connected = True
                    self._state_str = "connected"
                    self._detail_str = "Connected to Discord"
                    return True
                except Exception:
                    self._close_pipe()
        else:
            self._state_str = "unsupported"
            return False

        self._state_str = "waiting"
        self._detail_str = "Open Discord desktop app"
        return False

    def configure(self, enabled: bool, client_id: str) -> dict:
        with self._lock:
            new_cid = (client_id or "").strip()
            changed = (bool(enabled) != self._enabled) or (new_cid != self._client_id)
            self._enabled = bool(enabled)
            self._client_id = new_cid
            if not self._enabled:
                self._close_pipe()
                self._state_str = "off"
                self._detail_str = "Disabled"
            elif changed:
                self._close_pipe()
                self._start_ts = int(time.time())
                self._connect()
                if self._connected and self._last_activity:
                    self._push_locked(self._last_activity)
        return self.status()

    def _push_locked(self, act: dict):
        if not self._enabled:
            return
        if not self._connected and not self._connect():
            return
        try:
            activity = {
                "details": str(act.get("details") or "Editing in XCut")[:128],
                "state": str(act.get("state") or "Idle")[:128],
                "timestamps": {"start": self._start_ts},
                "assets": {
                    "large_image": "xcut_logo",
                    "large_text": "XCut 4K Video Editor",
                },
            }
            self._send(1, {
                "cmd": "SET_ACTIVITY",
                "args": {"pid": os.getpid(), "activity": activity},
                "nonce": uuid.uuid4().hex,
            })
            self._recv()
            self._state_str = "connected"
        except Exception as ex:
            self._close_pipe()
            self._state_str = "waiting"
            self._detail_str = str(ex)[:60]

    def update(self, act: dict) -> dict:
        with self._lock:
            self._last_activity = dict(act or {})
            self._push_locked(self._last_activity)
        return self.status()

    def status(self) -> dict:
        with self._lock:
            return {
                "enabled": self._enabled,
                "clientId": self._client_id,
                "state": self._state_str,
                "detail": self._detail_str,
            }

    def shutdown(self):
        with self._lock:
            self._close_pipe()


def build_atempo_chain(speed: float) -> str:
    speed = max(0.25, min(4.0, float(speed)))
    filters = []
    while speed < 0.5:
        filters.append("atempo=0.5")
        speed /= 0.5
    while speed > 2.0:
        filters.append("atempo=2.0")
        speed /= 2.0
    filters.append(f"atempo={speed:.4f}")
    return ",".join(filters)


def hex_to_ass(hx: str, alpha: str = "00") -> str:
    hx = (hx or "#FFFFFF").lstrip("#")
    if len(hx) != 6:
        return f"&H{alpha}FFFFFF"
    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    return f"&H{alpha}{b:02X}{g:02X}{r:02X}"


def hex_to_ass_bgr(hx: str) -> str:
    hx = (hx or "#FFFFFF").lstrip("#")
    if len(hx) != 6:
        return "&HFFFFFF"
    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    return f"&H{b:02X}{g:02X}{r:02X}"


def sec_to_ass_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h, m, s = int(sec // 3600), int((sec % 3600) // 60), int(sec % 60)
    cs = min(99, int(round((sec - math.floor(sec)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def sec_to_srt_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h, m, s = int(sec // 3600), int((sec % 3600) // 60), int(sec % 60)
    ms = min(999, int(round((sec - math.floor(sec)) * 1000)))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def build_ffmpeg_clip_fx(c: dict, W: int, H: int) -> list:
    fl = []
    preset = c.get("filter", "normal")
    if preset == "teal_orange":
        fl += ["colorbalance=rs=.10:gs=.02:bs=-.10:rh=.12:gh=.03:bh=-.08:rm=-.04:gm=.01:bm=.06", "eq=contrast=1.12:saturation=1.18"]
    elif preset == "cyberpunk":
        fl += ["eq=contrast=1.22:saturation=1.55", "hue=h=-18", "colorbalance=rs=.08:bs=.16:rh=.12:bh=.15"]
    elif preset == "noir":
        fl += ["hue=s=0", "eq=contrast=1.35:brightness=-0.04"]
    elif preset == "vhs":
        fl += ["eq=contrast=0.92:saturation=0.78:brightness=0.04", "colorbalance=rs=.08:gs=.02:bs=.08", "noise=alls=14:allf=t+u"]
    elif preset == "vivid":
        fl.append("eq=contrast=1.15:saturation=1.38:gamma=1.05")
    elif preset == "warm":
        fl += ["colorbalance=rs=.14:gs=.05:bs=-.12", "eq=contrast=1.08:saturation=1.20"]
    elif preset == "cold":
        fl += ["colorbalance=rs=-.12:gs=.02:bs=.15", "eq=contrast=1.12:saturation=0.90"]
    elif preset == "dark":
        fl.append("eq=brightness=-0.08:contrast=1.28:saturation=0.82:gamma=0.88")
    elif preset == "cinematic":
        fl += ["colorbalance=rs=-.05:gs=.02:bs=.07:rh=.08:gh=.03:bh=-.06", "eq=contrast=1.18:saturation=0.94:gamma=0.96"]
    elif preset == "tokyo_night":
        fl += ["colorbalance=rs=.04:gs=-.04:bs=.18:rh=.10:bh=.16", "eq=contrast=1.20:saturation=1.35:brightness=-0.03"]
    elif preset == "golden_hour":
        fl += ["colorbalance=rs=.18:gs=.08:bs=-.14:rh=.14:gh=.06:bh=-.10", "eq=contrast=1.06:saturation=1.28:brightness=0.04"]
    elif preset == "matrix":
        fl += ["colorbalance=rs=-.16:gs=.20:bs=-.14:rm=-.10:gm=.14:bm=-.10", "eq=contrast=1.24:saturation=0.85"]
    elif preset == "vaporwave":
        fl += ["hue=h=25", "colorbalance=rs=.15:gs=-.05:bs=.18", "eq=contrast=1.08:saturation=1.45:brightness=0.03"]
    elif preset == "bleach_bypass":
        fl += ["eq=contrast=1.42:saturation=0.42:brightness=-0.02"]
    elif preset == "crimson":
        fl += ["colorbalance=rs=.24:gs=-.10:bs=-.10:rh=.16:gh=-.08:bh=-.08", "eq=contrast=1.22:saturation=1.15"]
    elif preset == "pastel":
        fl += ["eq=contrast=0.86:saturation=0.88:brightness=0.08:gamma=1.12"]
    elif preset == "sepia_film":
        fl.append("colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131")

    b, ct, sa, gm, hu = float(c.get("brightness", 0)), float(c.get("contrast", 1)), float(c.get("saturation", 1)), float(c.get("gamma", 1)), float(c.get("hue", 0))
    if abs(b) > 0.005 or abs(ct - 1) > 0.005 or abs(sa - 1) > 0.005 or abs(gm - 1) > 0.005:
        fl.append(f"eq=brightness={b:.3f}:contrast={ct:.3f}:saturation={sa:.3f}:gamma={gm:.3f}")
    if abs(hu) > 0.5:
        fl.append(f"hue=h={hu:.1f}")

    fx = c.get("fx", {})
    if fx.get("sharpen"):
        fl.append("unsharp=5:5:1.1:5:5:0.0")
    if fx.get("blur"):
        fl.append("gblur=sigma=4")
    if fx.get("glitch"):
        fl.append("format=gbrp,rgbashift=rh=-10:bh=10:rv=2:bv=-2,format=yuv420p")
    if fx.get("grain"):
        fl.append("noise=alls=18:allf=t+u")
    if fx.get("vignette"):
        fl.append("vignette=angle=PI/4")
    if fx.get("shake"):
        cw, ch = (int(W * 0.94) // 2) * 2, (int(H * 0.94) // 2) * 2
        fl.append(f"crop={cw}:{ch}:x='(iw-ow)/2+sin(t*45)*(iw*0.015)':y='(ih-oh)/2+cos(t*53)*(ih*0.015)',scale={W}:{H}")
    if fx.get("zoomPulse"):
        fl.append(f"scale=w='trunc(iw*(1+min(0.16,t*0.03))/2)*2':h='trunc(ih*(1+min(0.16,t*0.03))/2)*2':eval=frame,crop={W}:{H}:(iw-{W})/2:(ih-{H})/2")
    if fx.get("pixelate"):
        pw, ph = max(32, (W // 12 // 2) * 2), max(32, (H // 12 // 2) * 2)
        fl.append(f"scale={pw}:{ph}:flags=neighbor,scale={W}:{H}:flags=neighbor")
    if fx.get("crt"):
        fl.append("drawgrid=width=0:height=4:thickness=1:color=black@0.35")
    if fx.get("nightVision"):
        fl += ["hue=s=0", "colorbalance=rs=-.35:gs=.45:bs=-.35", "eq=contrast=1.25:brightness=0.04", "noise=alls=12:allf=t+u", "vignette=angle=PI/4"]
    if fx.get("negative"):
        fl.append("negate")
    if fx.get("edgeGlow"):
        fl.append("edgedetect=low=0.08:high=0.22")
    if fx.get("dreamGlow"):
        fl += ["gblur=sigma=1.2", "eq=brightness=0.05:contrast=0.95:saturation=1.22"]
    if fx.get("strobe"):
        fl.append("eq=brightness='if(lt(mod(t,0.35),0.06),0.32,0)'")
    if fx.get("letterbox"):
        bh = max(2, int(H * 0.10))
        fl += [f"drawbox=x=0:y=0:w=iw:h={bh}:color=black:t=fill", f"drawbox=x=0:y=ih-{bh}:w=iw:h={bh}:color=black:t=fill"]
    if fx.get("flashIn"):
        fl.append("fade=t=in:st=0:d=0.25:color=white")
    return fl


def _eval_counter_value(item: dict, sec: float) -> float:
    kfs = sorted(item.get("keyframes") or [], key=lambda k: float(k.get("t", 0)))
    if not kfs:
        return float(item.get("maxVal", 100))
    rel = float(sec) - float(item.get("start", 0))
    if rel <= float(kfs[0].get("t", 0)):
        return float(kfs[0].get("v", 100))
    if rel >= float(kfs[-1].get("t", 0)):
        return float(kfs[-1].get("v", 0))
    easing = item.get("easing", "linear")
    for idx in range(len(kfs) - 1):
        t0, v0 = float(kfs[idx].get("t", 0)), float(kfs[idx].get("v", 0))
        t1, v1 = float(kfs[idx + 1].get("t", 0)), float(kfs[idx + 1].get("v", 0))
        if t0 <= rel <= t1:
            span = max(1e-4, t1 - t0)
            p = (rel - t0) / span
            if easing == "easeOut":
                p = 1.0 - pow(1.0 - p, 2.2)
            elif easing == "smooth":
                p = p * p * (3.0 - 2.0 * p)
            return v0 + (v1 - v0) * p
    return float(kfs[-1].get("v", 0))


def _eval_counter_hex(item: dict, val: float) -> str:
    mode = item.get("colorMode", "health")
    if mode == "fixed":
        return str(item.get("fixedColor") or item.get("color") or "#FFFFFF")
    mn = float(item.get("minVal", 0))
    mx = float(item.get("maxVal", 100))
    span = mx - mn
    p = 0.0 if abs(span) < 1e-5 else max(0.0, min(1.0, (val - mn) / span))
    if mode == "reverse":
        p = 1.0 - p
    # Stops: 0.0 Red (#FF2222) -> 0.40 Orange (#FF8800) -> 0.65 Yellow (#FFE600) -> 1.0 Green (#22EE55)
    stops = [
        (0.0, (255, 34, 34)),
        (0.40, (255, 136, 0)),
        (0.65, (255, 230, 0)),
        (1.0, (34, 238, 85)),
    ]
    for i in range(len(stops) - 1):
        p0, c0 = stops[i]
        p1, c1 = stops[i + 1]
        if p0 <= p <= p1:
            f = (p - p0) / max(1e-5, p1 - p0)
            r = int(round(c0[0] + (c1[0] - c0[0]) * f))
            g = int(round(c0[1] + (c1[1] - c0[1]) * f))
            b = int(round(c0[2] + (c1[2] - c0[2]) * f))
            return f"#{r:02X}{g:02X}{b:02X}"
    return "#22EE55"


def generate_ass_and_srt(out_ass: Path, out_srt: Path, W: int, H: int, texts: list):
    is_vert = H > W
    base_size = int(H * (0.048 if is_vert else 0.062))
    styles = [
        "Style: BarDraw,Arial,12,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1"
    ]
    events, srt_lines = [], []
    srt_idx = 1
    for i, t in enumerate(sorted(texts, key=lambda x: float(x.get("start", 0)))):
        st = max(0.0, float(t.get("start", 0)))
        en = max(st + 0.1, float(t.get("end", st + 3)))
        font = str(t.get("font", "Anton") or "Anton")
        fsize = max(14, int(base_size * float(t.get("scale", 1.0))))
        px = int(W * max(0.05, min(0.95, float(t.get("x", 50)) / 100.0)))
        py = int(H * max(0.05, min(0.95, float(t.get("y", 50)) / 100.0)))

        if t.get("kind") == "counter":
            border_style = 3 if t.get("box", False) else 1
            out_col = "&HAA000000" if border_style == 3 else "&H00000000"
            out_w = max(6, int(fsize * 0.16)) if border_style == 3 else max(4, int(fsize * 0.10))
            sname = f"C{i}"
            styles.append(f"Style: {sname},{font},{fsize},&H0022EE55,&H0022EE55,{out_col},&H80000000,-1,0,0,0,100,100,1,0,{border_style},{out_w},2,5,20,20,20,1")

            dec = max(0, min(2, int(t.get("decimals", 0) or 0)))
            prefix = str(t.get("prefix", "") or "")
            suffix = str(t.get("suffix", "%") if t.get("suffix") is not None else "%")
            show_bar = bool(t.get("showBar", False))
            mn = float(t.get("minVal", 0))
            mx = float(t.get("maxVal", 100))
            span = max(1e-5, abs(mx - mn))

            bar_w = max(120, int(fsize * 3.8))
            bar_h = max(8, int(fsize * 0.22))
            bx = int(px - bar_w // 2)
            by = int(py + fsize * 0.65)
            if show_bar:
                events.append(
                    f"Dialogue: 1,{sec_to_ass_time(st)},{sec_to_ass_time(en)},BarDraw,,0,0,0,,{{\\an7\\pos({bx},{by})\\1c&H181818&\\1a&H40&\\p1}}m 0 0 l {bar_w} 0 l {bar_w} {bar_h} l 0 {bar_h}{{\\p0}}"
                )

            dt = 1.0 / 30.0
            cur = st
            segs = []
            while cur < en - 1e-4:
                nxt = min(en, cur + dt)
                sample_t = en if nxt >= en - 1e-4 else cur
                val = _eval_counter_value(t, sample_t)
                formatted_num = f"{round(val):d}" if dec == 0 else f"{val:.{dec}f}"
                label = f"{prefix}{formatted_num}{suffix}"
                hex_c = _eval_counter_hex(t, val)
                pct = max(0.0, min(1.0, (val - min(mn, mx)) / span))
                if t.get("colorMode") == "reverse":
                    pct = max(0.0, min(1.0, (val - mn) / span))
                fill_px = max(2, int(round(bar_w * pct)))
                key = (label, hex_c, fill_px if show_bar else 0)
                if segs and segs[-1][2] == key:
                    segs[-1][1] = nxt
                else:
                    segs.append([cur, nxt, key])
                cur = nxt

            for s0, s1, (label, hex_c, fill_px) in segs:
                col_tag = hex_to_ass_bgr(hex_c)
                events.append(
                    f"Dialogue: 2,{sec_to_ass_time(s0)},{sec_to_ass_time(s1)},{sname},,0,0,0,,{{\\an5\\pos({px},{py})\\1c{col_tag}&}}{ass_escape(label)}"
                )
                if show_bar and fill_px > 0:
                    events.append(
                        f"Dialogue: 2,{sec_to_ass_time(s0)},{sec_to_ass_time(s1)},BarDraw,,0,0,0,,{{\\an7\\pos({bx},{by})\\1c{col_tag}&\\p1}}m 0 0 l {fill_px} 0 l {fill_px} {bar_h} l 0 {bar_h}{{\\p0}}"
                    )

            v_start = round(_eval_counter_value(t, st), dec)
            v_end = round(_eval_counter_value(t, en), dec)
            srt_lines.append(f"{srt_idx}\n{sec_to_srt_time(st)} --> {sec_to_srt_time(en)}\n{prefix}{v_start}{suffix} -> {prefix}{v_end}{suffix}\n")
            srt_idx += 1
            continue

        txt = str(t.get("text", "")).strip()
        if not txt:
            continue
        col_ass = hex_to_ass(t.get("color", "#FFFFFF"))
        style_mode = t.get("styleMode", "box" if t.get("box", False) else "outline")
        border_style = 3 if (t.get("box", False) or style_mode in ("box", "pill", "banner")) else 1
        out_col = "&H99000000" if border_style == 3 else (hex_to_ass(t.get("color", "#FFFFFF"), "77") if style_mode == "neon" else "&H00000000")
        out_w = max(5, int(fsize * 0.14)) if border_style == 3 else (max(4, int(fsize * 0.13)) if style_mode == "neon" else max(3, int(fsize * 0.09)))
        shad = max(5, int(fsize * 0.10)) if style_mode == "shadow3d" else 2
        sname = f"T{i}"
        styles.append(f"Style: {sname},{font},{fsize},{col_ass},{col_ass},{out_col},&H80000000,-1,0,0,0,100,100,1,0,{border_style},{out_w},{shad},5,20,20,20,1")

        anim = t.get("anim", "pop")
        if anim == "typewriter":
            chars = list(txt)
            reveal_dur = min(1.2, max(0.3, (en - st) * 0.55))
            step_t = reveal_dur / max(1, len(chars))
            for ci in range(1, len(chars) + 1):
                cs = st + (ci - 1) * step_t
                ce = (st + ci * step_t) if ci < len(chars) else en
                part = "".join(chars[:ci])
                events.append(f"Dialogue: 2,{sec_to_ass_time(cs)},{sec_to_ass_time(ce)},{sname},,0,0,0,,{{\\an5\\pos({px},{py})}}{ass_escape(part)}")
        elif anim == "shake":
            atag = r"\t(0,60,\frz4)\t(60,120,\frz-4)\t(120,180,\frz3)\t(180,240,\frz-2)\t(240,320,\frz0)"
            events.append(f"Dialogue: 2,{sec_to_ass_time(st)},{sec_to_ass_time(en)},{sname},,0,0,0,,{{\\an5\\pos({px},{py}){atag}}}{ass_escape(txt)}")
        else:
            if anim == "pop":
                pos_tag = rf"\pos({px},{py})\fscx76\fscy76\t(0,130,\fscx108\fscy108)\t(130,240,\fscx100\fscy100)"
            elif anim == "fade":
                pos_tag = rf"\pos({px},{py})\fad(260,260)"
            elif anim == "slideUp":
                pos_tag = rf"\move({px},{min(H - 10, py + int(H * 0.08))},{px},{py},0,260)\fad(180,0)"
            elif anim == "slideDown":
                pos_tag = rf"\move({px},{max(10, py - int(H * 0.08))},{px},{py},0,260)\fad(180,0)"
            elif anim == "slideLeft":
                pos_tag = rf"\move({min(W - 10, px + int(W * 0.12))},{py},{px},{py},0,260)\fad(180,0)"
            elif anim == "zoomBounce":
                pos_tag = rf"\pos({px},{py})\fscx165\fscy165\t(0,170,\fscx96\fscy96)\t(170,270,\fscx100\fscy100)"
            elif anim == "pulse":
                pos_tag = rf"\pos({px},{py})\t(0,300,\fscx107\fscy107)\t(300,600,\fscx100\fscy100)\t(600,900,\fscx107\fscy107)\t(900,1200,\fscx100\fscy100)"
            else:
                pos_tag = rf"\pos({px},{py})"
            events.append(f"Dialogue: 2,{sec_to_ass_time(st)},{sec_to_ass_time(en)},{sname},,0,0,0,,{{\\an5{pos_tag}}}{ass_escape(txt)}")

        srt_lines.append(f"{srt_idx}\n{sec_to_srt_time(st)} --> {sec_to_srt_time(en)}\n{txt}\n")
        srt_idx += 1

    header = (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        + "\n".join(styles)
        + "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    out_srt.write_text("\n".join(srt_lines), encoding="utf-8")


# ------------------- Local Byte-Range Media Server ------------------------- #
class ThreadedHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class MediaHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        path_only = self.path.split("?", 1)[0]
        if path_only in ("/logo.png", "/favicon.ico"):
            target = ICON_PATH if (path_only == "/favicon.ico" and ICON_PATH.exists()) else LOGO_PATH
            if not target.exists():
                self.send_error(404)
                return
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/x-icon" if target.suffix == ".ico" else "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=3600")
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass
            return

        if path_only in ("/", "/index.html"):
            if not UI_HTML_PATH.exists():
                self.send_error(404, "xcut_ui.html not found next to xcut.py")
                return
            data = UI_HTML_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass
            return

        if path_only.startswith("/thumb/") or path_only.startswith("/filmstrip/"):
            is_strip = path_only.startswith("/filmstrip/")
            mid = path_only[len("/filmstrip/" if is_strip else "/thumb/"):]
            key = "stripPath" if is_strip else "thumbPath"
            with MEDIA_LOCK:
                info = MEDIA_FILES.get(mid)
            if not info or not info.get(key) or not os.path.exists(info[key]):
                self.send_error(404)
                return
            data = Path(info[key]).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=3600")
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass
            return

        if path_only.startswith("/media/"):
            mid = path_only[len("/media/"):]
            with MEDIA_LOCK:
                info = MEDIA_FILES.get(mid)
            if not info or not os.path.exists(info["path"]):
                self.send_error(404)
                return
            self._serve_range_file(info["path"])
            return

        self.send_error(404)

    def _serve_range_file(self, fpath: str):
        size = os.path.getsize(fpath)
        ctype = mimetypes.guess_type(fpath)[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end, status = 0, size - 1, 200
        if rng and rng.startswith("bytes="):
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(size - 1, int(m.group(2)))
                elif m.group(1):
                    end = min(size - 1, start + 8 * 1024 * 1024 - 1)
                if start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(fpath, "rb") as f:
                f.seek(start)
                rem = length
                while rem > 0:
                    chunk = f.read(min(256 * 1024, rem))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    rem -= len(chunk)
        except OSError:
            pass


# ------------------------ Python <-> JS Bridge API ------------------------- #
class BridgeAPI:
    def __init__(self, port: int):
        self._port = port
        self._window = None
        self._nvenc, self._hevc_nvenc = get_encoders()
        self._hw_decode = get_hw_decode()
        self._export_lock = threading.Lock()
        self._export_proc = None
        self._export_state = {
            "active": False, "progress": 0, "currentSec": 0.0, "speed": "--",
            "message": "Idle", "done": False, "error": "", "outPath": "",
        }
        self._upd_lock = threading.Lock()
        self._upd_state = {
            "active": False, "progress": 0, "message": "Idle",
            "done": False, "error": "", "filePath": "",
        }
        self._rpc = DiscordRPC()
        self._bg_pool = ThreadPoolExecutor(max_workers=2)
        cfg = self._load_config()
        if cfg.get("discord_rpc_enabled") and cfg.get("discord_client_id"):
            threading.Thread(
                target=self._rpc.configure,
                args=(True, cfg.get("discord_client_id", "")),
                daemon=True,
            ).start()

    def _set_window(self, win):
        self._window = win

    def _load_config(self) -> dict:
        defaults = {
            "gemini_key": "", "gemini_model": "gemini-4-hydrogen",
            "eleven_key": "", "eleven_voice_id": "pNInz6obpgDQGcFmaJgB",
            "eleven_model": "eleven_multilingual_v2",
            "discord_rpc_enabled": True,
            "discord_client_id": DEFAULT_DISCORD_CLIENT_ID,
            "autosave_enabled": True,
        }
        if CONFIG_PATH.exists():
            try:
                defaults.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
            except Exception:
                pass
        if not (defaults.get("discord_client_id") or "").strip():
            defaults["discord_client_id"] = DEFAULT_DISCORD_CLIENT_ID
        return defaults

    def _schedule_waveform(self, mid: str, path: str, duration: float = 60.0):
        bins = min(6000, max(480, int(round(max(1.0, duration) * 24))))

        def _run():
            wave = extract_waveform(path, bins)
            wave_b64 = base64.b64encode(bytes(max(0, min(255, int(round(x * 255)))) for x in wave)).decode("ascii")
            with MEDIA_LOCK:
                info = MEDIA_FILES.get(mid)
                if not info:
                    return
                info["wave"] = wave
                info["waveB64"] = wave_b64
            if self._window:
                try:
                    self._window.evaluate_js(f"window.__onMediaWaveform && window.__onMediaWaveform({json.dumps(mid)}, {json.dumps(wave_b64)})")
                except Exception:
                    pass
        self._bg_pool.submit(_run)

    def _schedule_filmstrip(self, mid: str, path: str, duration: float):
        count = 28 if duration >= 30.0 else 16

        def _run():
            sp = TEMP_DIR / f"{mid}_strip.jpg"
            if not extract_filmstrip(path, sp, duration, count, self._hw_decode):
                return
            strip_url = f"http://127.0.0.1:{self._port}/filmstrip/{mid}"
            with MEDIA_LOCK:
                info = MEDIA_FILES.get(mid)
                if not info:
                    return
                info["stripPath"] = str(sp)
                info["stripUrl"] = strip_url
                info["stripCount"] = count
            if self._window:
                try:
                    self._window.evaluate_js(
                        f"window.__onMediaFilmstrip && window.__onMediaFilmstrip({json.dumps(mid)}, {json.dumps(strip_url)}, {count})"
                    )
                except Exception:
                    pass
        self._bg_pool.submit(_run)

    def _register_media(self, path: str, kind: str, forced_id: str = None, async_wave: bool = True) -> dict:
        meta = probe_media(path)
        mid = forced_id or uuid.uuid4().hex[:12]
        thumb_path = None
        if kind == "video":
            tp = TEMP_DIR / f"{mid}.jpg"
            if extract_thumbnail(path, tp, meta["duration"], self._hw_decode):
                thumb_path = str(tp)
        has_wave = (kind == "audio" or meta["hasAudio"])
        if has_wave and not async_wave:
            bins = min(6000, max(480, int(round(max(1.0, meta["duration"]) * 24))))
            wave = extract_waveform(path, bins)
            wave_b64 = base64.b64encode(bytes(max(0, min(255, int(round(x * 255)))) for x in wave)).decode("ascii")
        elif has_wave:
            wave = [0.18] * 64
            wave_b64 = ""
        else:
            wave = [0.04] * 64
            wave_b64 = ""

        info = {
            "id": mid, "kind": kind, "name": Path(path).name, "path": path,
            "duration": round(meta["duration"], 3), "width": meta["width"], "height": meta["height"],
            "hasAudio": meta["hasAudio"], "thumbPath": thumb_path, "stripPath": None,
            "url": f"http://127.0.0.1:{self._port}/media/{mid}",
            "thumbUrl": f"http://127.0.0.1:{self._port}/thumb/{mid}" if thumb_path else "",
            "stripUrl": "",
            "stripCount": 0,
            "wave": wave,
            "waveB64": wave_b64,
        }
        with MEDIA_LOCK:
            MEDIA_FILES[mid] = info
        if has_wave and async_wave:
            self._schedule_waveform(mid, path, meta["duration"])
        if kind == "video" and async_wave:
            self._schedule_filmstrip(mid, path, meta["duration"])
        return {k: v for k, v in info.items() if k not in ("thumbPath", "stripPath") and not (async_wave and k == "wave" and wave_b64)}

    def _register_many(self, entries: list) -> tuple:
        """Register [(path, kind, forced_id), ...] in parallel for fast multi-file import."""
        if not entries:
            return [], []
        if len(entries) == 1:
            p, k, fid = entries[0]
            try:
                return [self._register_media(p, k, forced_id=fid, async_wave=True)], []
            except Exception as e:
                return [], [f"{Path(p).name}: {e}"]

        items, errors = [], []
        with ThreadPoolExecutor(max_workers=min(4, len(entries))) as pool:
            futs = [(p, pool.submit(self._register_media, p, k, fid, True)) for (p, k, fid) in entries]
            for p, fut in futs:
                try:
                    items.append(fut.result())
                except Exception as e:
                    errors.append(f"{Path(p).name}: {e}")
        return items, errors

    def _open_dialog(self, filetypes, multiple=True):
        mode = webview.FileDialog.OPEN if hasattr(webview, "FileDialog") else webview.OPEN_DIALOG
        res = self._window.create_file_dialog(mode, allow_multiple=multiple, file_types=filetypes)
        if not res:
            return []
        return list(res) if isinstance(res, (list, tuple)) else [res]

    def _save_dialog(self, filename: str, file_types=("MP4 Video (*.mp4)",)):
        mode = webview.FileDialog.SAVE if hasattr(webview, "FileDialog") else webview.SAVE_DIALOG
        res = self._window.create_file_dialog(mode, save_filename=filename, file_types=file_types)
        if not res:
            return ""
        return res[0] if isinstance(res, (list, tuple)) else str(res)

    def init_state(self) -> dict:
        return {
            "version": APP_VERSION,
            "releasesUrl": RELEASES_URL,
            "nvenc": self._nvenc,
            "hevcNvenc": self._hevc_nvenc,
            "hwDecode": self._hw_decode,
            "config": self._load_config(),
            "port": self._port,
            "discord": self._rpc.status(),
        }

    def save_config(self, cfg: dict) -> dict:
        merged = self._load_config()
        merged.update(cfg or {})
        CONFIG_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        return {"ok": True}

    def get_discord_status(self) -> dict:
        return self._rpc.status()

    def configure_discord_rpc(self, enabled: bool, client_id: str = "") -> dict:
        cfg = self._load_config()
        cfg["discord_rpc_enabled"] = bool(enabled)
        cfg["discord_client_id"] = (client_id or "").strip() or DEFAULT_DISCORD_CLIENT_ID
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        return self._rpc.configure(bool(enabled), cfg["discord_client_id"])

    def update_discord_presence(self, payload: dict) -> dict:
        return self._rpc.update(payload or {})

    def check_for_updates(self) -> dict:
        try:
            resp = requests.get(
                LATEST_RELEASE_API,
                headers={"Accept": "application/vnd.github+json", "User-Agent": f"XCut/{APP_VERSION}"},
                timeout=6,
            )
            if resp.status_code == 404:
                return {
                    "ok": True,
                    "currentVersion": APP_VERSION,
                    "latestVersion": APP_VERSION,
                    "hasUpdate": False,
                    "noReleases": True,
                    "releaseName": "",
                    "notes": "No GitHub releases published yet.",
                    "htmlUrl": RELEASES_URL,
                    "downloadUrl": "",
                    "assetName": "",
                }
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "currentVersion": APP_VERSION,
                    "hasUpdate": False,
                    "htmlUrl": RELEASES_URL,
                    "error": f"GitHub returned HTTP {resp.status_code}",
                }
            data = resp.json()
            tag = (data.get("tag_name") or "").strip()
            latest_ver = tag.lstrip("vV") or APP_VERSION
            has_update = _parse_version(latest_ver) > _parse_version(APP_VERSION)
            assets = data.get("assets") or []
            setup_asset = None
            if os.name == "nt":
                for a in assets:
                    nm = (a.get("name") or "").lower()
                    if nm.endswith(".exe") and ("setup" in nm or "xcut" in nm):
                        setup_asset = a
                        break
                if not setup_asset and assets:
                    setup_asset = next((a for a in assets if (a.get("name") or "").lower().endswith(".exe")), None)
            else:
                is_arch = os.path.exists("/etc/arch-release")
                exts = (".pkg.tar.zst", ".appimage", ".tar.gz") if is_arch else (".appimage", ".tar.gz", ".pkg.tar.zst")
                for ext in exts:
                    setup_asset = next(
                        (a for a in assets if (a.get("name") or "").lower().endswith(ext)),
                        None,
                    )
                    if setup_asset:
                        break
            return {
                "ok": True,
                "currentVersion": APP_VERSION,
                "latestVersion": latest_ver,
                "tagName": tag,
                "hasUpdate": has_update,
                "noReleases": False,
                "releaseName": data.get("name") or tag or f"v{latest_ver}",
                "publishedAt": (data.get("published_at") or "")[:10],
                "notes": (data.get("body") or "").strip(),
                "htmlUrl": data.get("html_url") or RELEASES_URL,
                "downloadUrl": setup_asset.get("browser_download_url", "") if setup_asset else "",
                "assetName": setup_asset.get("name", "") if setup_asset else "",
                "assetSize": setup_asset.get("size", 0) if setup_asset else 0,
            }
        except Exception as e:
            return {
                "ok": False,
                "currentVersion": APP_VERSION,
                "hasUpdate": False,
                "htmlUrl": RELEASES_URL,
                "error": str(e),
            }

    def open_releases_page(self, url: str = "") -> dict:
        target = (url or "").strip() or RELEASES_URL
        if not target.startswith("https://github.com/"):
            target = RELEASES_URL
        try:
            webbrowser.open(target)
            return {"ok": True, "url": target}
        except Exception as e:
            return {"error": str(e)}

    def download_and_install_update(self, download_url: str, asset_name: str = "XCut-Setup.exe") -> dict:
        url = (download_url or "").strip()
        allowed = (
            "https://github.com/",
            "https://objects.githubusercontent.com/",
            "https://release-assets.githubusercontent.com/",
        )
        if not url.startswith(allowed):
            return {"error": "Invalid update download URL."}
        with self._upd_lock:
            if self._upd_state["active"]:
                return {"error": "Update download already in progress."}
            safe_name = Path(asset_name or "XCut-Setup.exe").name or "XCut-Setup.exe"
            self._upd_state = {
                "active": True, "progress": 0, "message": f"Downloading {safe_name}...",
                "done": False, "error": "", "filePath": "",
            }
        threading.Thread(
            target=self._update_download_worker, args=(url, safe_name), daemon=True
        ).start()
        return {"ok": True}

    def get_update_download_status(self) -> dict:
        with self._upd_lock:
            return dict(self._upd_state)

    def _update_download_worker(self, url: str, safe_name: str):
        is_linux = os.name != "nt"
        dl_dir = (Path.home() / "Downloads") if (is_linux and (Path.home() / "Downloads").is_dir()) else Path(tempfile.gettempdir())
        dest = dl_dir / safe_name
        try:
            with requests.get(
                url, stream=True, timeout=20,
                headers={"User-Agent": f"XCut/{APP_VERSION}"},
            ) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length") or 0)
                downloaded = 0
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        f.write(chunk)
                        downloaded += len(chunk)
                        pct = int(min(99, (downloaded / total) * 100)) if total > 0 else 0
                        with self._upd_lock:
                            self._upd_state["progress"] = pct
                            self._upd_state["message"] = f"Downloading... {downloaded // (1024 * 1024)} MB" + (
                                f" / {total // (1024 * 1024)} MB" if total else ""
                            )
            if os.name == "nt":
                with self._upd_lock:
                    self._upd_state.update({
                        "active": False, "progress": 100,
                        "message": "Launching installer...",
                        "done": True, "filePath": str(dest),
                    })
                subprocess.Popen([str(dest)], close_fds=True)
                if self._window:
                    threading.Timer(0.8, self._close_window_safe).start()
            elif safe_name.lower().endswith(".appimage"):
                os.chmod(dest, 0o755)
                with self._upd_lock:
                    self._upd_state.update({
                        "active": False, "progress": 100,
                        "message": "Launching updated AppImage...",
                        "done": True, "filePath": str(dest),
                    })
                subprocess.Popen([str(dest)], start_new_session=True, close_fds=True)
                if self._window:
                    threading.Timer(0.8, self._close_window_safe).start()
            else:
                with self._upd_lock:
                    self._upd_state.update({
                        "active": False, "progress": 100,
                        "message": f"Saved to {dest}",
                        "done": True, "filePath": str(dest),
                    })
                subprocess.Popen(["xdg-open", str(dest.parent)], start_new_session=True, close_fds=True)
        except Exception as e:
            with self._upd_lock:
                self._upd_state.update({
                    "active": False, "error": str(e), "message": f"Download failed: {e}",
                })

    def _close_window_safe(self):
        try:
            if self._window:
                self._window.destroy()
        except Exception:
            pass

    def toggle_fullscreen(self) -> dict:
        try:
            if self._window:
                self._window.toggle_fullscreen()
            return {"ok": True}
        except Exception as e:
            return {"error": str(e)}

    def delete_media(self, media_ids: list) -> dict:
        removed = []
        with MEDIA_LOCK:
            for mid in media_ids or []:
                info = MEDIA_FILES.pop(mid, None)
                if info:
                    removed.append(mid)
                    for pkey in ("thumbPath", "stripPath"):
                        tp = info.get(pkey)
                        if tp and os.path.exists(tp):
                            try:
                                os.remove(tp)
                            except OSError:
                                pass
        return {"removed": removed}

    def refresh_media_visuals(self, media_ids: list = None) -> dict:
        out = {}
        wanted = set(media_ids) if media_ids else None
        with MEDIA_LOCK:
            for mid, info in MEDIA_FILES.items():
                if wanted is not None and mid not in wanted:
                    continue
                out[mid] = {
                    "stripUrl": info.get("stripUrl", ""),
                    "stripCount": info.get("stripCount", 0),
                    "waveB64": info.get("waveB64", ""),
                }
        return out

    def save_project(self, project: dict, current_path: str = "", save_as: bool = False) -> dict:
        try:
            target = (current_path or "").strip()
            if not target or save_as:
                safe_name = re.sub(r"[^A-Za-z0-9_\-]", "_", str((project or {}).get("name") or "xcut_project")) + ".xcut"
                target = self._save_dialog(safe_name, ("XCut Project (*.xcut)", "CutFlow Project (*.cutflow)", "JSON Project (*.json)"))
                if not target:
                    return {"cancelled": True}
                if not target.lower().endswith((".xcut", ".cutflow", ".json")):
                    target += ".xcut"
            Path(target).write_text(json.dumps(project, indent=2), encoding="utf-8")
            return {"ok": True, "path": target, "name": Path(target).name}
        except Exception as e:
            return {"error": str(e)}

    def autosave_project(self, project: dict, project_path: str = "") -> dict:
        try:
            payload = dict(project or {})
            payload["_autosavedAt"] = time.time()
            tmp = AUTOSAVE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, AUTOSAVE_PATH)
            pp = (project_path or "").strip()
            if pp and os.path.isfile(pp):
                p_tmp = Path(pp).with_suffix(".xcut.tmp")
                p_tmp.write_text(json.dumps(project, indent=2), encoding="utf-8")
                os.replace(p_tmp, pp)
            return {"ok": True, "savedAt": time.strftime("%H:%M:%S")}
        except Exception as e:
            return {"error": str(e)}

    def check_autosave(self) -> dict:
        try:
            if not AUTOSAVE_PATH.exists():
                return {"exists": False}
            data = json.loads(AUTOSAVE_PATH.read_text(encoding="utf-8"))
            has_content = bool(data.get("clips") or data.get("texts") or data.get("audios") or data.get("bgms") or data.get("voices") or data.get("media"))
            if not has_content:
                return {"exists": False}
            ts = float(data.get("_autosavedAt") or AUTOSAVE_PATH.stat().st_mtime)
            return {
                "exists": True,
                "name": data.get("name", "Untitled"),
                "savedTime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)),
                "clipCount": len(data.get("clips") or []),
            }
        except Exception:
            return {"exists": False}

    def restore_autosave(self) -> dict:
        if not AUTOSAVE_PATH.exists():
            return {"error": "No autosave found."}
        return self._load_project_from_path(str(AUTOSAVE_PATH))

    def clear_autosave(self) -> dict:
        try:
            if AUTOSAVE_PATH.exists():
                AUTOSAVE_PATH.unlink()
            return {"ok": True}
        except Exception as e:
            return {"error": str(e)}

    def _load_project_from_path(self, proj_path: str) -> dict:
        try:
            data = json.loads(Path(proj_path).read_text(encoding="utf-8"))
            entries = []
            missing = []
            for m in data.get("media", []):
                fpath = m.get("path", "")
                if not fpath or not os.path.exists(fpath):
                    missing.append(m.get("name") or fpath or m.get("id", "unknown"))
                    continue
                entries.append((fpath, m.get("kind", "video"), m.get("id")))
            media_items, errs = self._register_many(entries)
            missing.extend(errs)
            return {"ok": True, "path": proj_path, "fileName": Path(proj_path).name, "project": data, "media": media_items, "missing": missing}
        except Exception as e:
            return {"error": str(e)}

    def open_project(self) -> dict:
        try:
            paths = self._open_dialog(("XCut Project (*.xcut;*.cutflow;*.json)", "All Files (*.*)"), multiple=False)
            if not paths:
                return {"cancelled": True}
            return self._load_project_from_path(paths[0])
        except Exception as e:
            return {"error": str(e)}

    def pick_videos(self) -> dict:
        paths = self._open_dialog(("Video Files (*.mp4;*.mov;*.mkv;*.webm;*.avi)", "All Files (*.*)"), multiple=True)
        return self._import_paths_with_kind(paths, "video")

    def pick_audio(self) -> dict:
        paths = self._open_dialog(("Audio Files (*.mp3;*.wav;*.m4a;*.flac)", "All Files (*.*)"), multiple=True)
        return self._import_paths_with_kind(paths, "audio")

    def _import_paths_with_kind(self, paths: list, kind: str) -> dict:
        entries = [(p, kind, None) for p in (paths or []) if p and os.path.isfile(p)]
        items, errors = self._register_many(entries)
        return {"items": items, "errors": errors}

    def import_dropped_files(self, paths: list, client_x=None, client_y=None) -> dict:
        entries, errors = [], []
        for raw_p in paths or []:
            if not raw_p:
                continue
            p = str(raw_p).strip().strip('"')
            if p.lower().startswith("file:///"):
                p = urllib.parse.unquote(p[8:].replace("/", os.sep))
            p = os.path.normpath(p)
            if os.path.isdir(p):
                errors.append(f"{Path(p).name}: Folders cannot be dropped (drop video or audio files)")
                continue
            if not os.path.isfile(p):
                errors.append(f"{Path(p).name or p}: File not found")
                continue
            ext = Path(p).suffix.lower()
            if ext in (".xcut", ".cutflow"):
                errors.append(f"{Path(p).name}: Use Open in the top bar to load project files")
                continue
            if ext in VIDEO_EXTS:
                entries.append((p, "video", None))
            elif ext in AUDIO_EXTS:
                entries.append((p, "audio", None))
            else:
                try:
                    meta = probe_media(p)
                    if meta.get("width", 0) > 0:
                        entries.append((p, "video", None))
                    elif meta.get("hasAudio"):
                        entries.append((p, "audio", None))
                    else:
                        errors.append(f"{Path(p).name}: Unsupported media file")
                except Exception as e:
                    errors.append(f"{Path(p).name}: {e}")
        items, reg_errors = self._register_many(entries)
        return {"items": items, "errors": errors + reg_errors, "clientX": client_x, "clientY": client_y}

    def detect_beats(self, media_id: str) -> dict:
        with MEDIA_LOCK:
            info = MEDIA_FILES.get(media_id)
        if not info:
            return {"error": "Audio file not found."}
        try:
            y, sr = librosa.load(info["path"], sr=22050, mono=True)
            tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
            bpm = float(np.atleast_1d(tempo)[0])
            beats = [round(float(t), 3) for t in librosa.frames_to_time(beat_frames, sr=sr).tolist()]
            return {"bpm": round(bpm, 1), "beats": beats}
        except Exception as e:
            return {"error": str(e)}

    def generate_voice(self, text: str, voice_id: str, model_id: str, api_key: str) -> dict:
        if not api_key or not voice_id or not text.strip():
            return {"error": "Enter ElevenLabs API key, Voice ID, and script."}
        try:
            r = requests.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id.strip()}",
                headers={"xi-api-key": api_key.strip(), "Content-Type": "application/json", "Accept": "audio/mpeg"},
                json={"text": text.strip(), "model_id": model_id or "eleven_multilingual_v2", "voice_settings": {"stability": 0.45, "similarity_boost": 0.78}},
                timeout=60,
            )
            if r.status_code != 200:
                return {"error": f"ElevenLabs HTTP {r.status_code}: {r.text[:180]}"}
            APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
            out_mp3 = APP_DATA_DIR / f"voice_{int(time.time())}.mp3"
            out_mp3.write_bytes(r.content)
            return {"item": self._register_media(str(out_mp3), "audio")}
        except Exception as e:
            return {"error": str(e)}

    def generate_captions(self, media_id: str, src_start: float, src_end: float, tl_start: float, speed: float, model_size: str) -> dict:
        with MEDIA_LOCK:
            info = MEDIA_FILES.get(media_id)
        if not info:
            return {"error": "Source media not found."}
        wdir = Path(tempfile.mkdtemp(prefix="xcut_cap_"))
        try:
            wav = wdir / "audio.wav"
            cmd = ["ffmpeg", "-y"]
            if src_start > 0:
                cmd += ["-ss", f"{src_start:.3f}"]
            if src_end > src_start + 0.1:
                cmd += ["-to", f"{src_end:.3f}"]
            cmd += ["-i", info["path"], "-vn", "-ac", "1", "-ar", "16000", str(wav)]
            if run_cmd(cmd).returncode != 0 or not wav.exists():
                return {"error": "Audio extraction failed."}
            from faster_whisper import WhisperModel
            try:
                model = WhisperModel(model_size or "small", device="cuda", compute_type="float16")
                engine = "CUDA GPU"
            except Exception:
                model = WhisperModel(model_size or "small", device="cpu", compute_type="int8")
                engine = "CPU int8"
            segments, _ = model.transcribe(str(wav), word_timestamps=True)
            words = [{"w": w.word.strip(), "st": float(w.start), "en": float(w.end)} for s in segments if s.words for w in s.words]
            if not words:
                return {"error": "No speech detected."}
            sp = max(0.25, float(speed or 1.0))
            caps = []
            for i in range(0, len(words), 3):
                grp = words[i:i + 3]
                caps.append({
                    "text": " ".join(x["w"] for x in grp).upper(),
                    "start": round(float(tl_start) + grp[0]["st"] / sp, 2),
                    "end": round(float(tl_start) + max(grp[-1]["en"], grp[0]["st"] + 0.35) / sp, 2),
                })
            return {"captions": caps, "engine": engine}
        except Exception as e:
            return {"error": str(e)}
        finally:
            shutil.rmtree(wdir, ignore_errors=True)

    def scan_ai_shorts(self, media_id: str, topic: str, api_key: str, model_id: str) -> dict:
        with MEDIA_LOCK:
            info = MEDIA_FILES.get(media_id)
        if not info:
            return {"error": "Select a video first."}
        wdir = Path(tempfile.mkdtemp(prefix="xcut_scan_"))
        try:
            wav = wdir / "scan.wav"
            if run_cmd(["ffmpeg", "-y", "-i", info["path"], "-vn", "-ac", "1", "-ar", "16000", str(wav)]).returncode != 0 or not wav.exists():
                return {"error": "Video has no audio track."}
            y, sr = librosa.load(str(wav), sr=16000, mono=True)
            rms = librosa.feature.rms(y=y, frame_length=sr, hop_length=sr)[0]
            dur = info["duration"]
            peaks = []
            for sec in np.argsort(rms)[::-1]:
                sec = float(sec)
                if 3.0 <= sec <= max(5.0, dur - 5.0) and all(abs(sec - p) >= 28.0 for p in peaks):
                    peaks.append(sec)
                if len(peaks) >= 5:
                    break
            peaks.sort()
            frames = []
            for idx, p in enumerate(peaks):
                jpg = wdir / f"p_{idx}.jpg"
                run_cmd(["ffmpeg", "-y", "-ss", str(p), "-i", info["path"], "-vframes", "1", "-vf", "scale=480:-2", str(jpg)])
                if jpg.exists():
                    frames.append((p, jpg.read_bytes()))
            drafts = []
            if api_key and frames:
                from google import genai
                from google.genai import types
                client = genai.Client(api_key=api_key.strip())
                parts = [
                    f"Topic: {topic}\nPeak timestamps (s): {[round(p, 1) for p, _ in frames]}.\n"
                    'Return ONLY JSON array: [{"start":num,"end":num,"hook":"2 short lines\\nsep","script":"15-20 word voiceover","title":"Shorts title + 2 hashtags"}]'
                ]
                for _, b in frames:
                    parts.append(types.Part.from_bytes(data=b, mime_type="image/jpeg"))
                resp = client.models.generate_content(model=model_id or "gemini-4-hydrogen", contents=parts)
                m = re.search(r"\[.*\]", resp.text or "", re.S)
                if m:
                    drafts = json.loads(m.group(0))
            if not drafts:
                for idx, p in enumerate(peaks):
                    drafts.append({
                        "start": round(max(0.0, p - 8.0), 1), "end": round(min(dur, p + 14.0), 1),
                        "hook": f"WAIT FOR THIS\nMOMENT #{idx+1}!",
                        "script": "Watch what happens right here at full speed!",
                        "title": f"Insane Crash #{idx+1} #beamng #shorts",
                    })
            return {"drafts": drafts}
        except Exception as e:
            return {"error": str(e)}
        finally:
            shutil.rmtree(wdir, ignore_errors=True)

    def open_folder(self, path: str) -> dict:
        try:
            if path and os.path.exists(path):
                if os.name == "nt":
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
                else:
                    folder = path if os.path.isdir(path) else (os.path.dirname(path) or ".")
                    subprocess.Popen(["xdg-open", folder], start_new_session=True, close_fds=True)
            return {"ok": True}
        except Exception as e:
            return {"error": str(e)}

    def get_export_status(self) -> dict:
        with self._export_lock:
            return dict(self._export_state)

    def cancel_export(self) -> dict:
        with self._export_lock:
            p = self._export_proc
            self._export_proc = None
            if p is not None and p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
            self._export_state.update({"active": False, "message": "Cancelled", "error": "Cancelled by user"})
        return {"ok": True}

    def export_project(self, project: dict) -> dict:
        with self._export_lock:
            if self._export_state.get("active"):
                return {"error": "Export already running."}
        if not project.get("clips"):
            return {"error": "Timeline has no video clips."}
        default_name = re.sub(r"[^A-Za-z0-9_\-]", "_", str(project.get("name") or "xcut_export")) + ".mp4"
        out_path = self._save_dialog(default_name)
        if not out_path:
            return {"cancelled": True}
        with self._export_lock:
            self._export_state = {
                "active": True, "progress": 1, "currentSec": 0.0, "speed": "--",
                "message": "Preparing FFmpeg render...", "done": False, "error": "", "outPath": out_path,
            }
        threading.Thread(target=self._render_worker, args=(copy.deepcopy(project), out_path), daemon=True).start()
        return {"started": True, "outPath": out_path}

    def _render_worker(self, proj: dict, out_path: str):
        wdir = Path(tempfile.mkdtemp(prefix="xcut_render_"))
        try:
            ratio = proj.get("ratio", "9:16")
            is_vert = ratio == "9:16"
            res_map = {"4k": (3840, 2160), "2k": (2560, 1440), "1080p": (1920, 1080), "720p": (1280, 720)}
            rw, rh = res_map.get(proj.get("resolution", "4k"), (3840, 2160))
            W, H = (rh, rw) if is_vert else (rw, rh)
            fps = int(proj.get("fps", 60) or 60)
            codec = proj.get("codec", "h264")
            bitrate_mbps = max(2, min(150, int(proj.get("bitrateMbps", 35) or 35)))
            audio_br = str(proj.get("audioBitrate", "192k") or "192k")

            framing = proj.get("framing", "blur_stack")
            fade_in = float(proj.get("fadeIn", 0) or 0)
            fade_out = float(proj.get("fadeOut", 0) or 0)
            duck_on = bool(proj.get("ducking", True))

            tracks = proj.get("tracks") or {}
            v_track_ids = [t.get("id") for t in (tracks.get("video") or []) if t.get("id")] or ["v1"]
            t_track_order = {t.get("id"): idx for idx, t in enumerate(tracks.get("text") or []) if t.get("id")}
            a_track_roles = {t.get("id"): t.get("role", "bgm") for t in (tracks.get("audio") or []) if t.get("id")}

            all_clips = list(proj.get("clips", []))
            base_tid = v_track_ids[0]
            base_clips = sorted(
                [c for c in all_clips if (c.get("trackId") or base_tid) == base_tid],
                key=lambda x: float(x.get("tlStart", 0)),
            )
            overlay_clips = []
            for layer_tid in v_track_ids[1:]:
                layer_list = sorted(
                    [c for c in all_clips if c.get("trackId") == layer_tid],
                    key=lambda x: float(x.get("tlStart", 0)),
                )
                overlay_clips.extend(layer_list)

            texts = sorted(
                list(proj.get("texts", [])),
                key=lambda t: (t_track_order.get(t.get("trackId"), 0), float(t.get("start", 0))),
            )

            linked_video_ids = set()
            if proj.get("audios") is not None:
                bgms, voices = [], []
                for a in proj.get("audios", []):
                    if a.get("linkedClipId"):
                        linked_video_ids.add(a["linkedClipId"])
                        bgms.append(a)
                    else:
                        role = a_track_roles.get(a.get("trackId"), a.get("role", "bgm"))
                        (voices if role == "voice" else bgms).append(a)
            else:
                bgms = proj.get("bgms", [])
                voices = proj.get("voices", [])

            ass_path = wdir / "overlays.ass"
            srt_path = Path(out_path).with_suffix(".srt")
            has_text = any(str(t.get("text", "")).strip() or t.get("kind") == "counter" for t in texts)
            if has_text:
                generate_ass_and_srt(ass_path, srt_path, W, H, texts)

            cmd = ["ffmpeg", "-y", "-nostats", "-progress", "pipe:1"]
            input_idx = 0
            base_inputs, ov_inputs, bgm_inputs, vo_inputs = [], [], [], []
            for c in base_clips:
                with MEDIA_LOCK:
                    info = MEDIA_FILES.get(c["mediaId"])
                if not info:
                    raise RuntimeError(f"Missing media {c['mediaId']}")
                if self._hw_decode:
                    cmd += ["-hwaccel", "auto"]
                cmd += ["-i", info["path"]]
                base_inputs.append((input_idx, c, info))
                input_idx += 1
            for c in overlay_clips:
                with MEDIA_LOCK:
                    info = MEDIA_FILES.get(c["mediaId"])
                if not info:
                    raise RuntimeError(f"Missing media {c['mediaId']}")
                if self._hw_decode:
                    cmd += ["-hwaccel", "auto"]
                cmd += ["-i", info["path"]]
                ov_inputs.append((input_idx, c, info))
                input_idx += 1
            for a in bgms:
                with MEDIA_LOCK:
                    info = MEDIA_FILES.get(a["mediaId"])
                if info:
                    cmd += ["-i", info["path"]]
                    bgm_inputs.append((input_idx, a, info))
                    input_idx += 1
            for v in voices:
                with MEDIA_LOCK:
                    info = MEDIA_FILES.get(v["mediaId"])
                if info:
                    cmd += ["-i", info["path"]]
                    vo_inputs.append((input_idx, v, info))
                    input_idx += 1

            fc = []
            prepared = []
            for i, (inp_i, c, info) in enumerate(base_inputs):
                st = max(0.0, float(c.get("start", 0)))
                en = min(float(info["duration"]), float(c.get("end", info["duration"])))
                sp = max(0.25, min(4.0, float(c.get("speed", 1.0))))
                vol = max(0.0, min(2.0, float(c.get("volume", 1.0))))
                out_dur = max(0.2, (en - st) / sp)
                tl_st = max(0.0, float(c.get("tlStart", 0)))

                fc.append(f"[{inp_i}:v]trim=start={st:.3f}:end={en:.3f},setpts=(PTS-STARTPTS)/{sp:.4f},fps={fps},setsar=1[vb{i}]")
                if is_vert and framing == "blur_stack":
                    fc.append(
                        f"[vb{i}]split=2[bg{i}][fg{i}];"
                        f"[bg{i}]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=8:4,eq=brightness=-0.08,scale={W}:{H}[bgb{i}];"
                        f"[fg{i}]scale={W}:-2:force_original_aspect_ratio=decrease[fgb{i}];"
                        f"[bgb{i}][fgb{i}]overlay=(W-w)/2:(H-h)/2,setsar=1[vs{i}]"
                    )
                elif is_vert and framing == "action_split":
                    hh = H // 2
                    fc.append(
                        f"[vb{i}]split=2[top{i}][bot{i}];"
                        f"[top{i}]scale={int(W*1.6)}:-2,crop={W}:{hh}[topc{i}];"
                        f"[bot{i}]scale={W}:{hh}:force_original_aspect_ratio=increase,crop={W}:{hh}[botc{i}];"
                        f"[topc{i}][botc{i}]vstack=inputs=2,setsar=1[vs{i}]"
                    )
                elif is_vert:
                    fc.append(f"[vb{i}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[vs{i}]")
                else:
                    fc.append(f"[vb{i}]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1[vs{i}]")

                # Mirror & Rotate
                v_lbl = f"[vs{i}]"
                tf = []
                if c.get("flipH"):
                    tf.append("hflip")
                rot = int(c.get("rotate", 0) or 0) % 360
                if rot == 90:
                    tf.append(f"transpose=1,scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black")
                elif rot == 180:
                    tf.append("hflip,vflip")
                elif rot == 270:
                    tf.append(f"transpose=2,scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black")
                if tf:
                    fc.append(f"{v_lbl}{','.join(tf)}[vr{i}]")
                    v_lbl = f"[vr{i}]"

                # Clip Scale & Position (supports zoom-in >100%, zoom-out <100%, and X/Y pan)
                sc = max(0.2, min(3.0, float(c.get("scale", 1.0) or 1.0)))
                px = float(c.get("posX", 0.0) or 0.0)
                py = float(c.get("posY", 0.0) or 0.0)
                if abs(sc - 1.0) > 0.005 or abs(px) > 0.2 or abs(py) > 0.2:
                    sw = max(2, (int(round(W * sc)) // 2) * 2)
                    sh = max(2, (int(round(H * sc)) // 2) * 2)
                    ox = int(round((W - sw) / 2.0 + (px / 100.0) * W))
                    oy = int(round((H - sh) / 2.0 + (py / 100.0) * H))
                    fc.append(
                        f"color=c=black:s={W}x{H}:r={fps}:d={out_dur + 0.5:.3f},format=yuv420p[cb{i}];"
                        f"{v_lbl}scale={sw}:{sh}[cs{i}];"
                        f"[cb{i}][cs{i}]overlay=x={ox}:y={oy}:shortest=1[vt{i}]"
                    )
                    v_lbl = f"[vt{i}]"

                fx_chain = build_ffmpeg_clip_fx(c, W, H)
                fx_str = ("," + ",".join(fx_chain)) if fx_chain else ""
                fc.append(f"{v_lbl}format=yuv420p{fx_str},fps={fps},setsar=1,format=yuv420p,settb=AVTB[v{i}]")

                if info["hasAudio"] and vol > 0.005 and c.get("id") not in linked_video_ids:
                    fc.append(f"[{inp_i}:a]atrim=start={st:.3f}:end={en:.3f},asetpts=PTS-STARTPTS,{build_atempo_chain(sp)},volume={vol:.2f},aresample=48000,aformat=channel_layouts=stereo[a{i}]")
                else:
                    fc.append(f"anullsrc=r=48000:cl=stereo:d={out_dur:.3f}[a{i}]")

                prepared.append({"idx": i, "tlStart": tl_st, "dur": out_dur, "clip": c})

            # Assemble Base Video Layer with Free Gaps & Per-Gap Transitions
            v_curr, a_curr, total_dur = None, None, 0.0
            step_n = 0

            def concat_two(va, aa, vb, ab, tag):
                fc.append(f"{va}{aa}{vb}{ab}concat=n=2:v=1:a=1[cvr{tag}][car{tag}]")
                fc.append(f"[cvr{tag}]fps={fps},setsar=1,format=yuv420p,settb=AVTB[cv{tag}]")
                fc.append(f"[car{tag}]aresample=48000,aformat=channel_layouts=stereo[ca{tag}]")
                return f"[cv{tag}]", f"[ca{tag}]"

            for idx_p, item in enumerate(prepared):
                i = item["idx"]
                gap = item["tlStart"] - total_dur
                if gap > 0.06:
                    step_n += 1
                    fc.append(f"color=c=black:s={W}x{H}:r={fps}:d={gap:.3f},fps={fps},setsar=1,format=yuv420p,settb=AVTB[gv{step_n}]")
                    fc.append(f"anullsrc=r=48000:cl=stereo:d={gap:.3f}[ga{step_n}]")
                    if v_curr is None:
                        v_curr, a_curr = f"[gv{step_n}]", f"[ga{step_n}]"
                    else:
                        v_curr, a_curr = concat_two(v_curr, a_curr, f"[gv{step_n}]", f"[ga{step_n}]", f"g{step_n}")
                    total_dur += gap

                if v_curr is None:
                    v_curr, a_curr = f"[v{i}]", f"[a{i}]"
                    total_dur += item["dur"]
                else:
                    prev_c = prepared[idx_p - 1]["clip"] if idx_p > 0 else {}
                    t_key = TRANSITIONS.get(prev_c.get("transOut", "none")) if gap <= 0.08 else None
                    t_dur = float(prev_c.get("transOutDur", 0.45) or 0.45)
                    step_n += 1
                    if not t_key:
                        v_curr, a_curr = concat_two(v_curr, a_curr, f"[v{i}]", f"[a{i}]", f"c{step_n}")
                        total_dur += item["dur"]
                    else:
                        td = max(0.08, min(t_dur, total_dur * 0.4, item["dur"] * 0.4))
                        offset = max(0.0, total_dur - td)
                        fc.append(f"{v_curr}[v{i}]xfade=transition={t_key}:duration={td:.3f}:offset={offset:.3f},fps={fps},setsar=1,format=yuv420p,settb=AVTB[xv{step_n}]")
                        fc.append(f"{a_curr}[a{i}]acrossfade=d={td:.3f}:c1=tri:c2=tri,aresample=48000,aformat=channel_layouts=stereo[xa{step_n}]")
                        v_curr, a_curr = f"[xv{step_n}]", f"[xa{step_n}]"
                        total_dur = total_dur + item["dur"] - td

            # Ensure base timeline covers upper video layers / audio / text if base has fewer/no clips
            max_ov_end = 0.0
            for _, oc, oinfo in ov_inputs:
                ost = max(0.0, float(oc.get("start", 0)))
                oen = min(float(oinfo["duration"]), float(oc.get("end", oinfo["duration"])))
                osp = max(0.25, min(4.0, float(oc.get("speed", 1.0))))
                max_ov_end = max(max_ov_end, max(0.0, float(oc.get("tlStart", 0))) + max(0.2, (oen - ost) / osp))
            if v_curr is None:
                total_dur = max(0.5, max_ov_end)
                fc.append(f"color=c=black:s={W}x{H}:r={fps}:d={total_dur:.3f},fps={fps},setsar=1,format=yuv420p,settb=AVTB[vbase_e]")
                fc.append(f"anullsrc=r=48000:cl=stereo:d={total_dur:.3f}[abase_e]")
                v_curr, a_curr = "[vbase_e]", "[abase_e]"
            elif max_ov_end > total_dur + 0.06:
                tail = max_ov_end - total_dur
                fc.append(f"color=c=black:s={W}x{H}:r={fps}:d={tail:.3f},fps={fps},setsar=1,format=yuv420p,settb=AVTB[vtail]")
                fc.append(f"anullsrc=r=48000:cl=stereo:d={tail:.3f}[atail]")
                v_curr, a_curr = concat_two(v_curr, a_curr, "[vtail]", "[atail]", "tail")
                total_dur += tail

            # Composite Upper Video Layers (V2, V3, ...) with PiP scale/pos/opacity
            ov_audio_parts = []
            for k, (inp_i, c, info) in enumerate(ov_inputs):
                st = max(0.0, float(c.get("start", 0)))
                en = min(float(info["duration"]), float(c.get("end", info["duration"])))
                sp = max(0.25, min(4.0, float(c.get("speed", 1.0))))
                vol = max(0.0, min(2.0, float(c.get("volume", 1.0))))
                out_dur = max(0.2, (en - st) / sp)
                tl_st = max(0.0, float(c.get("tlStart", 0)))
                tl_end = tl_st + out_dur

                sc = max(0.1, min(3.0, float(c.get("scale", 1.0) or 1.0)))
                px = float(c.get("posX", 0.0) or 0.0)
                py = float(c.get("posY", 0.0) or 0.0)
                opacity = max(0.05, min(1.0, float(c.get("opacity", 1.0) if c.get("opacity") is not None else 1.0)))
                sw = max(2, (int(round(W * sc)) // 2) * 2)
                sh = max(2, (int(round(H * sc)) // 2) * 2)
                ox = int(round((W - sw) / 2.0 + (px / 100.0) * W))
                oy = int(round((H - sh) / 2.0 + (py / 100.0) * H))

                ov_chain = [f"trim=start={st:.3f}:end={en:.3f}", f"setpts=(PTS-STARTPTS)/{sp:.4f}", f"fps={fps}", "setsar=1"]
                ov_chain.append(f"scale={sw}:{sh}:force_original_aspect_ratio=decrease")
                if c.get("flipH"):
                    ov_chain.append("hflip")
                rot = int(c.get("rotate", 0) or 0) % 360
                if rot == 90:
                    ov_chain.append("transpose=1")
                elif rot == 180:
                    ov_chain.append("hflip,vflip")
                elif rot == 270:
                    ov_chain.append("transpose=2")
                ov_chain.extend(build_ffmpeg_clip_fx(c, sw, sh))
                if opacity < 0.99:
                    ov_chain.append(f"format=yuva420p,colorchannelmixer=aa={opacity:.2f}")
                else:
                    ov_chain.append("format=yuv420p")
                ov_chain.append(f"setpts=PTS+{tl_st:.3f}/TB,settb=AVTB")
                fc.append(f"[{inp_i}:v]{','.join(ov_chain)}[ov{k}]")
                fc.append(f"{v_curr}[ov{k}]overlay=x={ox}:y={oy}:enable='between(t,{tl_st:.3f},{tl_end:.3f})':eof_action=pass,fps={fps},setsar=1,format=yuv420p,settb=AVTB[ovm{k}]")
                v_curr = f"[ovm{k}]"

                if info["hasAudio"] and vol > 0.005 and c.get("id") not in linked_video_ids:
                    delay_ms = int(round(tl_st * 1000))
                    fc.append(f"[{inp_i}:a]atrim=start={st:.3f}:end={en:.3f},asetpts=PTS-STARTPTS,{build_atempo_chain(sp)},volume={vol:.2f},aresample=48000,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms},apad=whole_dur={total_dur:.3f},atrim=0:{total_dur:.3f}[ova{k}]")
                    ov_audio_parts.append(f"[ova{k}]")

            # Global Fades
            fi, fo = min(fade_in, total_dur * 0.45), min(fade_out, total_dur * 0.45)
            vf, af = [], []
            if fi > 0.05:
                vf.append(f"fade=t=in:st=0:d={fi:.2f}:color=black")
                af.append(f"afade=t=in:st=0:d={fi:.2f}")
            if fo > 0.05:
                st_fo = max(0.0, total_dur - fo)
                vf.append(f"fade=t=out:st={st_fo:.3f}:d={fo:.2f}:color=black")
                af.append(f"afade=t=out:st={st_fo:.3f}:d={fo:.2f}")
            if vf:
                fc.append(f"{v_curr}{','.join(vf)}[vfad]")
                v_curr = "[vfad]"

            if has_text:
                fc.append(f"{v_curr}ass=overlays.ass[vout]")
                v_curr = "[vout]"

            # Audio Mixing (Base + Overlay Clip Audio + BGM + Voiceover Auto-Ducking)
            bed_parts = [a_curr] + ov_audio_parts
            for j, (inp_i, a, info) in enumerate(bgm_inputs):
                ast, aen = max(0.0, float(a.get("srcStart", 0))), min(float(info["duration"]), float(a.get("srcEnd", info["duration"])))
                sp = max(0.25, min(4.0, float(a.get("speed", 1.0))))
                delay_ms = int(round(max(0.0, float(a.get("tlStart", 0))) * 1000))
                vol = max(0.0, min(2.0, float(a.get("volume", 0.35))))
                fc.append(f"[{inp_i}:a]atrim=start={ast:.3f}:end={aen:.3f},asetpts=PTS-STARTPTS,{build_atempo_chain(sp)},volume={vol:.2f},aresample=48000,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms},apad=whole_dur={total_dur:.3f},atrim=0:{total_dur:.3f}[bgm{j}]")
                bed_parts.append(f"[bgm{j}]")

            if len(bed_parts) == 1:
                fc.append(f"{bed_parts[0]}atrim=0:{total_dur:.3f}[abed]")
            else:
                fc.append(f"{''.join(bed_parts)}amix=inputs={len(bed_parts)}:duration=first:dropout_transition=0:normalize=0[abed]")

            if vo_inputs:
                vo_parts = []
                for k, (inp_i, v, info) in enumerate(vo_inputs):
                    vst, ven = max(0.0, float(v.get("srcStart", 0))), min(float(info["duration"]), float(v.get("srcEnd", info["duration"])))
                    delay_ms = int(round(max(0.0, float(v.get("tlStart", 0))) * 1000))
                    vol = max(0.0, min(2.0, float(v.get("volume", 1.15))))
                    fc.append(f"[{inp_i}:a]atrim=start={vst:.3f}:end={ven:.3f},asetpts=PTS-STARTPTS,volume={vol:.2f},aresample=48000,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms},apad=whole_dur={total_dur:.3f},atrim=0:{total_dur:.3f}[vo{k}]")
                    vo_parts.append(f"[vo{k}]")
                fc.append(f"{vo_parts[0]}anull[avo_all]" if len(vo_parts) == 1 else f"{''.join(vo_parts)}amix=inputs={len(vo_parts)}:duration=first:dropout_transition=0:normalize=0[avo_all]")
                if duck_on:
                    fc += [
                        "[avo_all]asplit=2[avo_sc][avo_mx]",
                        "[abed][avo_sc]sidechaincompress=threshold=0.03:ratio=6:attack=25:release=320[abed_d]",
                        "[abed_d][avo_mx]amix=inputs=2:duration=first:normalize=0[amix_f]",
                    ]
                else:
                    fc.append("[abed][avo_all]amix=inputs=2:duration=first:normalize=0[amix_f]")
                a_pre = "[amix_f]"
            else:
                a_pre = "[abed]"

            if af:
                fc.append(f"{a_pre}{','.join(af)}[aout]")
                a_final = "[aout]"
            else:
                a_final = a_pre

            cmd += ["-filter_complex", ";".join(fc), "-map", v_curr, "-map", a_final]
            maxrate = int(round(bitrate_mbps * 1.3))
            bufsize = int(round(bitrate_mbps * 2.0))

            if codec == "hevc":
                if self._hevc_nvenc:
                    cmd += ["-c:v", "hevc_nvenc", "-preset", "p5", "-rc", "vbr", "-b:v", f"{bitrate_mbps}M", "-maxrate", f"{maxrate}M", "-bufsize", f"{bufsize}M", "-tag:v", "hvc1"]
                else:
                    cmd += ["-c:v", "libx265", "-preset", "medium", "-b:v", f"{bitrate_mbps}M", "-tag:v", "hvc1"]
            else:
                if self._nvenc:
                    cmd += ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-b:v", f"{bitrate_mbps}M", "-maxrate", f"{maxrate}M", "-bufsize", f"{bufsize}M"]
                else:
                    cmd += ["-c:v", "libx264", "-preset", "medium", "-b:v", f"{bitrate_mbps}M", "-maxrate", f"{maxrate}M", "-bufsize", f"{bufsize}M"]

            cmd += ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", audio_br, "-movflags", "+faststart", out_path]

            with self._export_lock:
                self._export_state["message"] = f"Rendering {W}x{H} @ {fps}fps ({bitrate_mbps} Mbps)..."

            proc = subprocess.Popen(
                cmd, cwd=str(wdir), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            with self._export_lock:
                self._export_proc = proc

            err_lines = []
            def _read_err():
                for line in proc.stderr:
                    err_lines.append(line)
                    if len(err_lines) > 60:
                        err_lines.pop(0)
            t_err = threading.Thread(target=_read_err, daemon=True)
            t_err.start()

            total_us = max(1.0, total_dur * 1_000_000.0)
            for line in proc.stdout:
                line = line.strip()
                if line.startswith("out_time_us="):
                    try:
                        us = float(line.split("=", 1)[1])
                        pct = max(1, min(99, int((us / total_us) * 100)))
                        with self._export_lock:
                            self._export_state["progress"] = pct
                            self._export_state["currentSec"] = round(us / 1_000_000.0, 2)
                            self._export_state["message"] = f"Rendering {W}x{H} {fps}fps ({bitrate_mbps} Mbps) — {pct}%"
                    except Exception:
                        pass
                elif line.startswith("speed="):
                    with self._export_lock:
                        self._export_state["speed"] = line.split("=", 1)[1].strip()

            rc = proc.wait()
            t_err.join(timeout=1.0)
            with self._export_lock:
                if self._export_proc is None:
                    return
                self._export_proc = None
                if rc != 0:
                    self._export_state = {
                        "active": False, "progress": 0, "currentSec": 0.0, "speed": "--", "done": False,
                        "outPath": out_path, "message": "Export failed", "error": "".join(err_lines)[-800:],
                    }
                else:
                    self._export_state = {
                        "active": False, "progress": 100, "currentSec": total_dur, "speed": "Done", "done": True,
                        "outPath": out_path, "message": f"Saved: {Path(out_path).name}", "error": "",
                    }
        except Exception as e:
            with self._export_lock:
                self._export_proc = None
                self._export_state = {"active": False, "progress": 0, "currentSec": 0.0, "speed": "--", "done": False, "outPath": out_path, "message": "Export failed", "error": str(e)}
        finally:
            shutil.rmtree(wdir, ignore_errors=True)


def _apply_windows_taskbar_icon(win):
    if os.name != "nt" or not ICON_PATH.exists():
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.SendMessageW.restype = wintypes.LPARAM
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

        hwnd = int(win.native.Handle.ToInt64()) if hasattr(win, "native") and win.native is not None else 0
        if not hwnd:
            return
        ico = str(ICON_PATH.resolve())
        h_big = user32.LoadImageW(None, ico, 1, 256, 256, 0x0010)
        h_sm = user32.LoadImageW(None, ico, 1, 32, 32, 0x0010)
        if h_big:
            user32.SendMessageW(hwnd, 0x0080, 1, h_big)
        if h_sm:
            user32.SendMessageW(hwnd, 0x0080, 0, h_sm)
    except Exception:
        pass


def main():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TationX.XCut.Editor.1")
        except Exception:
            pass

    server = ThreadedHTTPServer(("127.0.0.1", 0), MediaHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    api = BridgeAPI(port)
    win = webview.create_window(
        "XCut — by TationX",
        url=f"http://127.0.0.1:{port}/",
        js_api=api,
        width=1360,
        height=840,
        min_size=(1080, 680),
        maximized=True,
        background_color="#0F0F11",
    )
    api._set_window(win)
    win.events.shown += lambda: _apply_windows_taskbar_icon(win)

    if DOMEventHandler is not None:
        dnd_bound = {"done": False}

        def _bind_dnd():
            if dnd_bound["done"]:
                return
            try:
                def _on_drop(e):
                    try:
                        ev = e or {}
                        dt = ev.get("dataTransfer") or {}
                        files = dt.get("files") or []
                        paths = [
                            f.get("pywebviewFullPath")
                            for f in files
                            if isinstance(f, dict) and f.get("pywebviewFullPath")
                        ]
                        if not paths:
                            if files:
                                err_res = {"items": [], "errors": ["Could not read dropped file path from file manager. Try + Import."]}
                                win.evaluate_js(f"window.__onExternalDrop && window.__onExternalDrop({json.dumps(err_res)})")
                            return
                        res = api.import_dropped_files(paths, ev.get("clientX"), ev.get("clientY"))
                        win.evaluate_js(f"window.__onExternalDrop && window.__onExternalDrop({json.dumps(res)})")
                    except Exception as ex:
                        err_res = {"items": [], "errors": [f"Drop import failed: {ex}"]}
                        try:
                            win.evaluate_js(f"window.__onExternalDrop && window.__onExternalDrop({json.dumps(err_res)})")
                        except Exception:
                            pass

                win.dom.document.events.drop += DOMEventHandler(_on_drop, prevent_default=True, stop_propagation=False)
                dnd_bound["done"] = True
            except Exception as ex:
                print(f"[XCut] Drag & Drop bind error: {ex}", file=sys.stderr)

        win.events.loaded += _bind_dnd

    try:
        win_icon = ICON_PATH if os.name == "nt" else LOGO_PATH
        webview.start(debug=False, icon=str(win_icon) if win_icon.exists() else None)
    finally:
        api._rpc.shutdown()
        server.shutdown()
        shutil.rmtree(TEMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    main()
