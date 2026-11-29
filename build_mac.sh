#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_PYTHON="$SCRIPT_DIR/.venv/bin/python"
VENV_PYINSTALLER="$SCRIPT_DIR/.venv/bin/pyinstaller"

if [ ! -x "$VENV_PYTHON" ]; then
    echo "Hata: .venv bulunamadı ($VENV_PYTHON)" >&2
    exit 1
fi

if ! "$VENV_PYTHON" -m PyInstaller --version >/dev/null 2>&1; then
    echo "PyInstaller .venv içine kuruluyor..."
    "$VENV_PYTHON" -m pip install pyinstaller
fi

export PYINSTALLER_CONFIG_DIR="${PYINSTALLER_CONFIG_DIR:-$SCRIPT_DIR/build/.pyinstaller_cache}"
mkdir -p "$PYINSTALLER_CONFIG_DIR"

"$VENV_PYINSTALLER" --noconfirm --clean --windowed --name "Temuflix" --add-data "ui:ui" app.py

if [ -d "$SCRIPT_DIR/dist/Temuflix.app" ]; then
    echo "Derleme başarılı: $SCRIPT_DIR/dist/Temuflix.app"
else
    echo "Hata: dist/Temuflix.app oluşturulamadı." >&2
    exit 1
fi
