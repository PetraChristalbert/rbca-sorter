#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "=========================================="
echo "  RB C-File Organizer — macOS Launcher"
echo "=========================================="

# If already set up and dependencies are installed, launch immediately!
if [ -x ".venv/bin/python" ] && .venv/bin/python -c "import fitz, webview" 2>/dev/null; then
  echo "Launching RB C-File Organizer..."
  PYTHONPATH=src .venv/bin/python -m rb_organizer.app
  exit 0
fi

# 1. Look for an existing Python 3.11+ on this Mac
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

if [ -n "$PYTHON_BIN" ]; then
  echo "Found Python: $PYTHON_BIN ($("$PYTHON_BIN" --version))"
  echo "First-time setup: creating virtual environment (.venv)..."
  "$PYTHON_BIN" -m venv .venv
  echo "Installing dependencies (pymupdf, pywebview, Apple Vision PyObjC)..."
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install --prefer-binary -e .
else
  # 2. No Python 3.11+ found -> auto-install standalone Python 3.12 via uv (no admin required)
  echo "Python 3.11+ not found. Downloading standalone Python 3.12 automatically..."
  UV_BIN=""
  for u in uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" /opt/homebrew/bin/uv /usr/local/bin/uv; do
    if command -v "$u" >/dev/null 2>&1 || [ -x "$u" ]; then
      UV_BIN="$u"
      break
    fi
  done

  if [ -z "$UV_BIN" ]; then
    echo "Downloading uv Python manager..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    UV_BIN="$(command -v uv || echo "$HOME/.local/bin/uv")"
  fi

  if [ ! -x "$UV_BIN" ] && ! command -v "$UV_BIN" >/dev/null 2>&1; then
    echo ""
    echo "ERROR: Could not auto-download Python (no internet or curl failed)."
    echo "Please install Python 3.12 manually from https://www.python.org/downloads/macos/ and re-run."
    read -r -p "Press Enter to close..."
    exit 1
  fi

  echo "Installing Python 3.12 and dependencies into .venv..."
  "$UV_BIN" python install 3.12
  "$UV_BIN" venv .venv --python 3.12 --clear
  "$UV_BIN" pip install --python .venv/bin/python --only-binary pymupdf -e .
fi

echo "Launching RB C-File Organizer..."
PYTHONPATH=src .venv/bin/python -m rb_organizer.app
