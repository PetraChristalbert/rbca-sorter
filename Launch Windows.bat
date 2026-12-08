@echo off
setlocal
cd /d "%~dp0"

echo ==========================================
echo   RB C-File Organizer - Windows Launcher
echo ==========================================

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import fitz, webview" >nul 2>nul
    if not errorlevel 1 (
        echo Launching RB C-File Organizer...
        set "PYTHONPATH=src"
        ".venv\Scripts\python.exe" -m rb_organizer.app
        exit /b 0
    )
)

where python >nul 2>nul
if not errorlevel 1 (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 (
        echo Found Python on PATH. Creating virtual environment ^(.venv^)...
        python -m venv .venv
        echo Installing dependencies ^(pymupdf, pywebview, Windows WinRT OCR^)...
        ".venv\Scripts\python.exe" -m pip install --upgrade pip
        ".venv\Scripts\python.exe" -m pip install --prefer-binary -e .
        goto :launch
    )
)

echo Python 3.11+ not found. Downloading standalone Python 3.12 automatically...
set "UV_EXE="
where uv >nul 2>nul && set "UV_EXE=uv"
if not defined UV_EXE if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV_EXE=%USERPROFILE%\.local\bin\uv.exe"

if not defined UV_EXE (
    echo Downloading uv Python manager...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV_EXE=%USERPROFILE%\.local\bin\uv.exe"
)

if not defined UV_EXE (
    echo.
    echo ERROR: Could not auto-download Python.
    echo Please install Python 3.12 from https://www.python.org/downloads/windows/ ^(check "Add python.exe to PATH"^) and re-run.
    pause
    exit /b 1
)

echo Installing Python 3.12 and dependencies into .venv...
"%UV_EXE%" python install 3.12
"%UV_EXE%" venv .venv --python 3.12 --clear
"%UV_EXE%" pip install --python ".venv\Scripts\python.exe" --only-binary pymupdf -e .

:launch
if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Setup failed.
    pause
    exit /b 1
)
echo Launching RB C-File Organizer...
set "PYTHONPATH=src"
".venv\Scripts\python.exe" -m rb_organizer.app
