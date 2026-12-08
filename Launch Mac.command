#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "=========================================="
echo "  RB C-File Organizer — macOS Launcher"
echo "=========================================="

# Find Python 3.11+ across PATH, Homebrew, python.org Frameworks, and pyenv
PYTHON_BIN=""
CANDIDATES=(
  python3.13
  python3.12
  python3.11
  python3
  /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3
  /Library/Frameworks/Python.framework/Versions/3.11/bin/python3
  /opt/homebrew/bin/python3.13
  /opt/homebrew/bin/python3.12
  /opt/homebrew/bin/python3.11
  /opt/homebrew/bin/python3
  /usr/local/bin/python3.13
  /usr/local/bin/python3.12
  /usr/local/bin/python3.11
  /usr/local/bin/python3
  "$HOME/.pyenv/shims/python3"
)

for candidate in "${CANDIDATES[@]}"; do
  if command -v "$candidate" >/dev/null 2>&1 || [ -x "$candidate" ]; then
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PYTHON_BIN="$candidate"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo ""
  echo "ERROR: Python 3.11 or newer was not found."
  echo "If you downloaded the python-3.x.x-macos11.pkg file, double-click it to finish installing Python first."
  echo "Otherwise download it from: https://www.python.org/downloads/macos/ (or 'brew install python@3.12')."
  echo ""
  read -r -p "Press Enter to close..."
  exit 1
fi

echo "Using Python: $PYTHON_BIN ($("$PYTHON_BIN" --version))"

if [ ! -d ".venv" ]; then
  echo "First-time setup: creating virtual environment (.venv)..."
  "$PYTHON_BIN" -m venv .venv
  echo "Installing dependencies (pymupdf, pywebview, Apple Vision PyObjC)..."
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -e .
fi

echo "Launching RB C-File Organizer..."
PYTHONPATH=src .venv/bin/python -m rb_organizer.app
