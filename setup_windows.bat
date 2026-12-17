@echo off
title XCut by TationX - Windows 11 Setup
echo === 1. Checking / Installing FFmpeg via winget ===
where ffmpeg >nul 2>nul
if %errorlevel% neq 0 (
    winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
    echo Please restart your terminal after winget finishes if ffmpeg is not yet on PATH.
) else (
    echo FFmpeg already installed.
)

echo === 2. Creating Python Virtual Environment ===
python -m venv venv
call venv\Scripts\activate.bat

echo === 3. Installing AI & Video Dependencies ===
python -m pip install --upgrade pip
pip install -r requirements.txt

echo.
echo Setup complete! Run "run_xcut.bat" or "venv\Scripts\python.exe xcut.py".
pause
