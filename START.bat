@echo off
title ClipForge - Twitch AI Clipper
cd /d "%~dp0"

echo ===================================================
echo   ClipForge - Twitch AI Clipper
echo ===================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.11+ not found.
    echo Download Python 3.11 from https://www.python.org/downloads/
    echo Check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [WARN] FFmpeg not found in PATH. Installing via winget...
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
    echo Restart START.bat after FFmpeg installation finishes.
    pause
    exit /b 1
)

if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo [OK] Created .env from .env.example
)

if not exist "backend\.venv\Scripts\python.exe" (
    echo [1/3] Creating Python virtual environment...
    python -m venv backend\.venv
    if errorlevel 1 (
        echo [ERROR] Failed to create Python venv.
        pause
        exit /b 1
    )
)

if not exist "backend\.venv\.deps_installed" (
    echo [2/3] Installing AI and backend dependencies...
    backend\.venv\Scripts\python.exe -m pip install --upgrade pip --quiet
    backend\.venv\Scripts\pip.exe install -r backend\requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install Python dependencies.
        pause
        exit /b 1
    )
    type nul > "backend\.venv\.deps_installed"
)

if not exist "frontend\dist\index.html" (
    where npm >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] Node.js/npm not found to build UI.
        pause
        exit /b 1
    )
    echo [3/3] Building frontend UI...
    pushd frontend
    call npm install --no-audit --no-fund
    call npm run build
    popd
)

echo.
echo [OK] Launching ClipForge Desktop App...
echo.
backend\.venv\Scripts\python.exe desktop_app.py
if errorlevel 1 pause
