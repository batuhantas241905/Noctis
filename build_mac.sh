#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_PYTHON="$SCRIPT_DIR/.venv/bin/python"
VENV_PYINSTALLER="$SCRIPT_DIR/.venv/bin/pyinstaller"
APP_VERSION="2.1.5"
LOGO_PNG="$SCRIPT_DIR/ui/logo.png"
ICNS_PATH="$SCRIPT_DIR/Noctis.icns"

if [ ! -x "$VENV_PYTHON" ]; then
    echo "Hata: .venv bulunamadı ($VENV_PYTHON)" >&2
    exit 1
fi

if ! "$VENV_PYTHON" -m PyInstaller --version >/dev/null 2>&1; then
    echo "PyInstaller .venv içine kuruluyor..."
    "$VENV_PYTHON" -m pip install pyinstaller
fi

if ! "$VENV_PYTHON" -c "import numpy" >/dev/null 2>&1; then
    echo "numpy .venv içine kuruluyor..."
    "$VENV_PYTHON" -m pip install numpy
fi

# Eski Temuflix ve MedyaMerkezi derleme kalıntılarını temizle
rm -rf "$SCRIPT_DIR"/dist/Temuflix* "$SCRIPT_DIR/Temuflix.spec" "$SCRIPT_DIR/MedyaMerkezi.spec"

# ui/logo.png üzerinden tüm macOS ikon boyutlarını içeren Noctis.icns oluştur
if [ ! -f "$LOGO_PNG" ]; then
    echo "Hata: $LOGO_PNG bulunamadı." >&2
    exit 1
fi

ICONSET_DIR="$SCRIPT_DIR/build/Noctis.iconset"
rm -rf "$ICONSET_DIR"
mkdir -p "$ICONSET_DIR"

sips -z 16 16     "$LOGO_PNG" --out "$ICONSET_DIR/icon_16x16.png" >/dev/null
sips -z 32 32     "$LOGO_PNG" --out "$ICONSET_DIR/icon_16x16@2x.png" >/dev/null
sips -z 32 32     "$LOGO_PNG" --out "$ICONSET_DIR/icon_32x32.png" >/dev/null
sips -z 64 64     "$LOGO_PNG" --out "$ICONSET_DIR/icon_32x32@2x.png" >/dev/null
sips -z 128 128   "$LOGO_PNG" --out "$ICONSET_DIR/icon_128x128.png" >/dev/null
sips -z 256 256   "$LOGO_PNG" --out "$ICONSET_DIR/icon_128x128@2x.png" >/dev/null
sips -z 256 256   "$LOGO_PNG" --out "$ICONSET_DIR/icon_256x256.png" >/dev/null
sips -z 512 512   "$LOGO_PNG" --out "$ICONSET_DIR/icon_256x256@2x.png" >/dev/null
sips -z 512 512   "$LOGO_PNG" --out "$ICONSET_DIR/icon_512x512.png" >/dev/null
sips -z 1024 1024 "$LOGO_PNG" --out "$ICONSET_DIR/icon_512x512@2x.png" >/dev/null

if iconutil -c icns "$ICONSET_DIR" -o "$ICNS_PATH" 2>/dev/null; then
    echo "Uygulama ikonu oluşturuldu: $ICNS_PATH"
elif [ -s "$ICNS_PATH" ]; then
    echo "Mevcut uygulama ikonu kullanılıyor: $ICNS_PATH"
else
    echo "Hata: Noctis.icns oluşturulamadı." >&2
    exit 1
fi
rm -rf "$ICONSET_DIR"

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

"$VENV_PYINSTALLER" --noconfirm --clean --windowed --name "Noctis" --icon="Noctis.icns" --add-data "ui:ui" --add-data "version.json:." app.py

if [ -d "$SCRIPT_DIR/dist/Noctis.app" ]; then
    echo "Derleme başarılı: $SCRIPT_DIR/dist/Noctis.app"
else
    echo "Hata: dist/Noctis.app oluşturulamadı." >&2
    exit 1
fi
