#!/bin/bash
# Cross-build Search FX for Windows 10/11 (x86_64) from macOS or Linux ($0 free tools).
#
#   bash tools/build_win.sh
#     -> build/out/Search-FX-<version>-Windows-x64.zip   (user download)
#     -> build/out/Search_FX_<version>_Windows_x64.zip   (Windows in-app OTA bundle)
set -euo pipefail
cd "$(dirname "$0")/.."
V="$(cat VERSION)"

if [ -z "${SFX_BUILD_WORK:-}" ]; then
  case "$(pwd)" in
    *"/Library/CloudStorage/"*) export SFX_BUILD_WORK="${TMPDIR:-/tmp}/searchfx-build" ;;
    *) export SFX_BUILD_WORK="build" ;;
  esac
fi
WORK="$SFX_BUILD_WORK"

bash tools/fetch_win_parts.sh
P="$WORK/parts/win_amd64"
PBS="$(ls "$P"/cpython-*.tar.gz | head -1)"

# Locate (or unpack) a host CPython 3.12 interpreter so Windows .pyc bytecode is always precompiled for instant startup
HOST_ARCH="$(uname -m)"
if [ "$(uname)" = Darwin ] && { [ ! -x "$WORK/parts/$HOST_ARCH/host/python/bin/python3.12" ] || [ ! -f "$WORK/parts/$HOST_ARCH/host/python/lib/python3.12/encodings/__init__.py" ]; }; then
  bash tools/fetch_mac_parts.sh "$HOST_ARCH"
  HOST_PBS="$(ls "$WORK/parts/$HOST_ARCH"/cpython-*.tar.gz | head -1)"
  rm -rf "$WORK/parts/$HOST_ARCH/host" && mkdir -p "$WORK/parts/$HOST_ARCH/host" && tar -xzf "$HOST_PBS" -C "$WORK/parts/$HOST_ARCH/host"
fi
PYC_PY=""
if [ -x "$WORK/parts/arm64/host/python/bin/python3.12" ]; then
  PYC_PY="$WORK/parts/arm64/host/python/bin/python3.12"
elif [ -x "$WORK/parts/x86_64/host/python/bin/python3.12" ]; then
  PYC_PY="$WORK/parts/x86_64/host/python/bin/python3.12"
elif command -v python3.12 >/dev/null 2>&1; then
  PYC_PY="$(command -v python3.12)"
fi

rm -rf "$WORK/dist/win_amd64"
mkdir -p build/out
python3 tools/build_win.py \
  --python "$PBS" \
  --wheels "$P/wheels" \
  --launcher "$P/Search FX.exe" \
  ${PYC_PY:+--pyc-python "$PYC_PY"} \
  --out "$WORK/dist" \
  --zip-out "build/out/Search-FX-${V}-Windows-x64.zip" \
  --ota-zip-out "build/out/Search_FX_${V}_Windows_x64.zip"
