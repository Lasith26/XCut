# -*- mode: python ; coding: utf-8 -*-
import sys
from PyInstaller.utils.hooks import collect_all

IS_WIN = sys.platform.startswith('win')

datas = [
    ('xcut_ui.html', '.'),
    ('xcut_logo.png', '.'),
    ('xcut_logo.ico', '.'),
]
binaries = []
hiddenimports = [
    'webview',
    'bottle',
    'proxy_tools',
    'soundfile',
    'librosa',
    'faster_whisper',
    'ctranslate2',
    'google.genai',
]
if IS_WIN:
    hiddenimports += [
        'webview.platforms.edgechromium',
        'webview.platforms.winforms',
        'clr_loader',
        'pythonnet',
    ]
    collect_pkgs = ('webview', 'librosa', 'soundfile', 'faster_whisper', 'ctranslate2', 'clr_loader', 'pythonnet')
else:
    hiddenimports += [
        'webview.platforms.gtk',
        'gi',
        'gi.repository.Gtk',
        'gi.repository.WebKit2',
    ]
    collect_pkgs = ('webview', 'librosa', 'soundfile', 'faster_whisper', 'ctranslate2')

for pkg in collect_pkgs:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

a = Analysis(
    ['xcut.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='XCut',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon='xcut_logo.ico' if IS_WIN else 'xcut_logo.png',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='XCut',
)
