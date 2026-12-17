@echo off
cd /d "%~dp0"
title Build XCut Windows Installer (TationX)

echo === 1. Checking PyInstaller in venv ===
"venv\Scripts\python.exe" -m PyInstaller --version >nul 2>nul
if %errorlevel% neq 0 (
    echo Installing PyInstaller...
    "venv\Scripts\python.exe" -m pip install pyinstaller
)

echo === 2. Building standalone XCut.exe ===
"venv\Scripts\python.exe" -m PyInstaller --noconfirm xcut.spec
if %errorlevel% neq 0 (
    echo PyInstaller build failed!
    pause
    exit /b 1
)

echo === 3. Bundling FFmpeg / FFprobe if found on PATH ===
for /f "delims=" %%F in ('where ffmpeg 2^>nul') do (
    copy /y "%%F" "dist\XCut\ffmpeg.exe" >nul
    goto :got_ffmpeg
)
:got_ffmpeg
for /f "delims=" %%F in ('where ffprobe 2^>nul') do (
    copy /y "%%F" "dist\XCut\ffprobe.exe" >nul
    goto :got_ffprobe
)
:got_ffprobe

echo === 4. Building Windows Setup Installer (XCut-Setup.exe) ===
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"

if "%ISCC%"=="" (
    echo Inno Setup 6 not found. Installing via winget...
    winget install -e --id JRSoftware.InnoSetup --accept-source-agreements --accept-package-agreements
    if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
    if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
    if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
)

if "%ISCC%"=="" (
    echo.
    echo Standalone EXE built at: dist\XCut\XCut.exe
    echo To build XCut-Setup.exe installer, install Inno Setup 6 and re-run build_installer.bat.
    pause
    exit /b 0
)

"%ISCC%" xcut_installer.iss
if %errorlevel% neq 0 (
    echo Inno Setup build failed!
    pause
    exit /b 1
)

echo.
echo SUCCESS! Installer created at: installer_out\XCut-Setup.exe
pause
