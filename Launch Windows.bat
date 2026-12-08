@echo off
setlocal
cd /d "%~dp0"

echo ==========================================
echo   RB C-File Organizer - Windows Launcher
echo ==========================================

where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo ERROR: Python 3.11 or newer is required.
    echo Install it from https://www.python.org/downloads/windows/ ^(check "Add python.exe to PATH"^), then double-click this file again.
    echo.
    pause
    exit /b 1
)

python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 (
    echo.
    echo ERROR: Python 3.11 or newer is required.
    python --version
    echo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo First-time setup: creating virtual environment (.venv)...
    python -m venv .venv
    echo Installing dependencies (pymupdf, pywebview, Windows WinRT OCR)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -e .
)

echo Launching RB C-File Organizer...
set "PYTHONPATH=src"
".venv\Scripts\python.exe" -m rb_organizer.app
