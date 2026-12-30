#!/bin/bash
# Build, verify, and push iterative engineering updates directly into:
#   /Applications/Search FX Test.app
#
# Why this exists:
# 1. Production '/Applications/Search FX.app' stays untouched until a tested build is approved for release.
# 2. 'Search FX Test.app' shares the ~3.1 GB downloaded AI models vault in
#    '~/Library/Application Support/Search FX/models/' (CLAP, CLIP, SFXGen, Clean & Split, Qwen3 Conductor)
#    and non-destructively syncs sound locations & existing Studio projects — ZERO model redownloads ever,
#    and no throwaway browser sessions.
#
# Usage:
#   bash tools/push_test_app.sh           # build, selftest, and install /Applications/Search FX Test.app
#   bash tools/push_test_app.sh --open    # also launch / relaunch Search FX Test.app after installing
set -euo pipefail
cd "$(dirname "$0")/.."

OPEN_AFTER=0
for arg in "$@"; do
  case "$arg" in
    --open) OPEN_AFTER=1 ;;
  esac
done

if [ "$(uname)" != Darwin ]; then
  echo "error: tools/push_test_app.sh is for macOS."; exit 2
fi

HOST_ARCH="$(uname -m)"
V="$(cat VERSION)"
DEST_APP="/Applications/Search FX Test.app"

if [ -z "${SFX_BUILD_WORK:-}" ]; then
  case "$(pwd)" in
    *"/Library/CloudStorage/"*) export SFX_BUILD_WORK="${TMPDIR:-/tmp}/searchfx-build" ;;
    *) export SFX_BUILD_WORK="build" ;;
  esac
fi
WORK="$SFX_BUILD_WORK"
mkdir -p "$WORK"
touch "$WORK/.metadata_never_index"

LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"

# Ensure dark Obsidian SearchFXTest.icns exists
if [ ! -f "app/SearchFXTest.icns" ]; then
  for py_cand in /usr/local/bin/python3 /opt/homebrew/bin/python3 python3; do
    if command -v "$py_cand" >/dev/null 2>&1 && "$py_cand" -c "import PIL" >/dev/null 2>&1; then
      "$py_cand" tools/make_icon.py
      break
    fi
  done
fi

bash tools/fetch_mac_parts.sh "$HOST_ARCH"
P="$WORK/parts/$HOST_ARCH"
PBS="$(ls "$P"/cpython-*.tar.gz | head -1)"

if [ ! -x "$P/host/python/bin/python3.12" ] || [ ! -f "$P/host/python/lib/python3.12/encodings/__init__.py" ]; then
  rm -rf "$P/host" && mkdir -p "$P/host" && tar -xzf "$PBS" -C "$P/host"
fi
PYC_PY="$P/host/python/bin/python3.12"

STAGE_OUT="$WORK/dist-test"
rm -rf "$STAGE_OUT/$HOST_ARCH"
mkdir -p "$STAGE_OUT"
touch "$STAGE_OUT/.metadata_never_index"

python3 tools/build_app.py \
  --arch "$HOST_ARCH" \
  --channel test \
  --python "$PBS" \
  --wheels "$P/wheels" \
  --launcher "$P/launcher" \
  --pyc-python "$PYC_PY" \
  --out "$STAGE_OUT"

APP="$STAGE_OUT/$HOST_ARCH/Search FX Test.app"

xattr -cr "$APP" 2>/dev/null || true
find "$APP/Contents/Resources" -type f \( -name "*.so" -o -name "*.dylib" \) -print0 \
  | xargs -0 codesign --force --sign -
codesign --force --sign - "$APP"
codesign --verify --deep --strict "$APP"

"$APP/Contents/MacOS/Search FX" --selftest > "$WORK/selftest-test-$HOST_ARCH.json"
echo "[test-app] staged --selftest passed ($WORK/selftest-test-$HOST_ARCH.json)"

# Stop ONLY Search FX Test.app if running — never touch Production /Applications/Search FX.app!
WAS_RUNNING=0
if pgrep -f "/Applications/Search FX Test.app/Contents/MacOS/Search FX" >/dev/null 2>&1; then
  WAS_RUNNING=1
  echo "[test-app] stopping running Search FX Test.app..."
  osascript -e 'tell application id "ai.neomyth.searchfx.test" to quit' >/dev/null 2>&1 || true
  sleep 0.8
  pkill -f "/Applications/Search FX Test.app/Contents/MacOS/Search FX" >/dev/null 2>&1 || true
  sleep 0.4
fi

rm -rf "$DEST_APP"
ditto "$APP" "$DEST_APP"
xattr -cr "$DEST_APP" 2>/dev/null || true
codesign --verify --deep --strict "$DEST_APP"

if [ -x "$LSREG" ]; then
  "$LSREG" -u "$APP" >/dev/null 2>&1 || true
  "$LSREG" -f "$DEST_APP" >/dev/null 2>&1 || true
fi

if [ "$WAS_RUNNING" = "1" ] || [ "$OPEN_AFTER" = "1" ]; then
  open "$DEST_APP"
  echo "[test-app] launched $DEST_APP"
fi

echo "[test-app] installed $DEST_APP (v$V · channel=test · shared AI models vault)"
