#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

python3 -m pip install --upgrade pip
python3 -m pip install -e ".[dev]"

pyinstaller --noconfirm --clean packaging/rb_organizer.spec

APP_PATH="dist/RB C-File Organizer.app"
if [ -d "$APP_PATH" ]; then
  codesign --deep --force -s - "$APP_PATH"
  echo "Built and ad-hoc signed: $APP_PATH"
else
  echo "ERROR: Expected $APP_PATH was not created." >&2
  exit 1
fi
