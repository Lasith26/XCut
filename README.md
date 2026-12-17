<p align="center">
  <img src="xcut_logo.png" width="96" alt="XCut by TationX">
</p>

<h1 align="center">XCut — by TationX</h1>
<p align="center">Desktop 4K Video Editor for Shorts &amp; Gaming Edits (FFmpeg + NVENC + PyWebView)</p>

## Features
- **Full Drag & Drop Editing**: Drag videos, audio, text presets, auto-counters, color filters, visual FX, and transitions directly onto timeline lanes or the preview canvas — or drop files straight from Windows Explorer.
- **Auto-Color Health / Survival Counters**: Set keyframes (e.g. `100` at start, `40` on impact, `0` on crash) and XCut automatically interpolates every step (`42, 41, 40...`) with live Green → Yellow → Orange → Red color mapping and optional progress bar.
- **1-Hour+ Multi-Scale Timeline**: Logarithmic zoom (`0.08` to `240` px/s), `Fit` button, `Ctrl+Wheel` zoom, smart snapping, blade split, and magnetic auto-gap mode.
- **Rich Effects & Titles**: 12 text styles, 10 text animations, 18 color filters, 16 visual FX, and 20 FFmpeg `xfade` transitions — previewed live and rendered in 4K H.264 / H.265 (with NVIDIA NVENC GPU acceleration).
- **Save & Open Projects**: Save and reopen `.xcut` / `.cutflow` project files.
- **AI Studio (Optional)**: Gemini Shorts peak finder, ElevenLabs AI voiceover, and `faster-whisper` word-timed auto-captions. (API keys are stored locally in `config.json`, ignored by git.)

## Windows Setup
1. Install Python 3.11+ and run:
   ```bat
   setup_windows.bat
   ```
2. Launch XCut:
   ```bat
   run_xcut.bat
   ```

## Build Standalone Windows Installer (`XCut-Setup.exe`)
Run `build_installer.bat` (installs PyInstaller + compiles Inno Setup installer with a Desktop shortcut):
```bat
build_installer.bat
```
Output installer: `installer_out\XCut-Setup.exe` (upload this file to **GitHub Releases**).

## License
MIT License — see [LICENSE](LICENSE).

## Keyboard Shortcuts
- `Space`: Play / Pause
- `ArrowLeft` / `ArrowRight`: Step playhead `-1s` / `+1s`
- `F11`: Toggle Fullscreen
- `Ctrl+S` / `Ctrl+O`: Save / Open Project
- `A` / `B`: Select Tool / Blade Split Tool
- `S` or `Ctrl+B`: Split clip at playhead
- `Q` / `W`: Trim left / right to playhead
- `N` / `M`: Toggle Snap / Add Marker
- `Ctrl+Z` / `Ctrl+Y`: Undo / Redo
