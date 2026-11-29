#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_PYTHON="$SCRIPT_DIR/.venv/bin/python"
VENV_PYINSTALLER="$SCRIPT_DIR/.venv/bin/pyinstaller"
APP_VERSION="2.1.0"

if [ ! -x "$VENV_PYTHON" ]; then
    echo "Hata: .venv bulunamadı ($VENV_PYTHON)" >&2
    exit 1
fi

if ! "$VENV_PYTHON" -m PyInstaller --version >/dev/null 2>&1; then
    echo "PyInstaller .venv içine kuruluyor..."
    "$VENV_PYTHON" -m pip install pyinstaller
fi

GIT_REMOTE_URL="$(git config --get remote.origin.url 2>/dev/null || true)"
"$VENV_PYTHON" - "$GIT_REMOTE_URL" "$APP_VERSION" "$SCRIPT_DIR/version.json" <<'PYEOF'
import json
import re
import sys

remote_url = (sys.argv[1] or "").strip()
version = sys.argv[2]
out_path = sys.argv[3]

repo = ""
if remote_url:
    cleaned = re.sub(r"\.git$", "", remote_url.rstrip("/"))
    m = re.search(r"github\.com[:/]([^/]+/[^/]+)$", cleaned)
    if m:
        repo = m.group(1)

with open(out_path, "w", encoding="utf-8") as f:
    json.dump({"version": version, "repo": repo}, f, ensure_ascii=False, indent=2)
print(f"version.json oluşturuldu: version={version}, repo={repo}")
PYEOF

export PYINSTALLER_CONFIG_DIR="${PYINSTALLER_CONFIG_DIR:-$SCRIPT_DIR/build/.pyinstaller_cache}"
mkdir -p "$PYINSTALLER_CONFIG_DIR"

"$VENV_PYINSTALLER" --noconfirm --clean --windowed --name "Noctis" --add-data "ui:ui" --add-data "version.json:." app.py

if [ -d "$SCRIPT_DIR/dist/Noctis.app" ]; then
    echo "Derleme başarılı: $SCRIPT_DIR/dist/Noctis.app"
else
    echo "Hata: dist/Noctis.app oluşturulamadı." >&2
    exit 1
fi
