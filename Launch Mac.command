#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "=========================================="
echo "  RB C-File Organizer — macOS Launcher"
echo "=========================================="

# Find Python 3.11+
PYTHON_BIN=""
for candidate in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PYTHON_BIN="$candidate"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo ""
  echo "ERROR: Python 3.11 or newer is required."
  echo "Install it from https://www.python.org/downloads/macos/ (or 'brew install python@3.12'), then double-click this file again."
  echo ""
  read -r -p "Press Enter to close..."
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "First-time setup: creating virtual environment (.venv)..."
  "$PYTHON_BIN" -m venv .venv
  echo "Installing dependencies (pymupdf, pywebview, Apple Vision PyObjC)..."
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -e .
fi

echo "Launching RB C-File Organizer..."
PYTHONPATH=src .venv/bin/python -m rb_organizer.app
