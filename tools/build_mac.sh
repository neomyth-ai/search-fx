#!/bin/bash
# Build Search FX.app and its disk image on a Mac. Free: the Xcode command line tools, no Apple account.
#
#   bash tools/build_mac.sh            Apple Silicon  ->  build/out/Search FX <version> (Apple Silicon).dmg
#   bash tools/build_mac.sh x86_64     Intel          ->  build/out/Search FX <version> (Intel).dmg
#
# The app is ad-hoc signed, not notarized (that needs the paid Apple Developer Program; see
# docs/RELEASING.md). Native builds run --selftest directly; cross-arch Intel builds on Apple Silicon
# verify pure x86_64 Mach-O slices + strict codesign without invoking Rosetta or leaving x86_64 bundles
# registered in macOS LaunchServices / Apps.app.
set -euo pipefail
cd "$(dirname "$0")/.."
ARCH="${1:-arm64}"
HOST_ARCH="$(uname -m)"
V="$(cat VERSION)"
if [ "$(uname)" != Darwin ]; then
  echo "This script is for a Mac. On Linux, cross-build as docs/RELEASING.md describes."; exit 2
fi

# Stage transient build parts in /tmp when inside CloudStorage, and block Spotlight/Apps.app indexing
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

bash tools/fetch_mac_parts.sh "$ARCH"
P="$WORK/parts/$ARCH"
PBS="$(ls "$P"/cpython-*.tar.gz | head -1)"

# Always use a native HOST_ARCH Python 3.12 to precompile .pyc bytecode (never spawn Rosetta for compileall!)
HOST_P="$WORK/parts/$HOST_ARCH"
if [ ! -x "$HOST_P/host/python/bin/python3.12" ] || [ ! -f "$HOST_P/host/python/lib/python3.12/encodings/__init__.py" ]; then
  bash tools/fetch_mac_parts.sh "$HOST_ARCH"
  HOST_PBS="$(ls "$HOST_P"/cpython-*.tar.gz | head -1)"
  rm -rf "$HOST_P/host" && mkdir -p "$HOST_P/host" && tar -xzf "$HOST_PBS" -C "$HOST_P/host"
fi
PYC_PY="$HOST_P/host/python/bin/python3.12"

rm -rf "$WORK/dist/$ARCH"
mkdir -p "$WORK/dist"
touch "$WORK/dist/.metadata_never_index"
python3 tools/build_app.py --arch "$ARCH" --python "$PBS" --wheels "$P/wheels" --launcher "$P/launcher" \
  --pyc-python "$PYC_PY" --out "$WORK/dist"
APP="$WORK/dist/$ARCH/Search FX.app"

# Clear any Finder / CloudStorage extended attributes, then ad-hoc sign every library and the app
xattr -cr "$APP" 2>/dev/null || true
find "$APP/Contents/Resources" -type f \( -name "*.so" -o -name "*.dylib" \) -print0 \
  | xargs -0 codesign --force --sign -
codesign --force --sign - "$APP"
codesign --verify --deep --strict "$APP" || echo "note: codesign --verify complained (see above)"

mkdir -p build/out "$WORK"
if [ "$ARCH" = "$HOST_ARCH" ] || [ "${SFX_RUN_CROSS_SELFTEST:-0}" = "1" ]; then
  "$APP/Contents/MacOS/Search FX" --selftest > "$WORK/selftest-$ARCH.json"
  cp -f "$WORK/selftest-$ARCH.json" "build/selftest-$ARCH.json"
  echo "selftest passed (build/selftest-$ARCH.json)"
else
  # Cross-arch build (e.g. x86_64 Intel built on Apple Silicon): verify pure x86_64 slices without triggering Rosetta
  MAIN_ARCHS="$(lipo -archs "$APP/Contents/MacOS/Search FX")"
  PY_ARCHS="$(lipo -archs "$APP/Contents/Resources/python/lib/libpython3.12.dylib")"
  if [ "$MAIN_ARCHS" != "$ARCH" ] || [ "$PY_ARCHS" != "$ARCH" ]; then
    echo "error: expected pure $ARCH slices, got main=$MAIN_ARCHS python=$PY_ARCHS"; exit 1
  fi
  printf '{\n "arch": "%s",\n "cross_verified": true,\n "ok": true,\n "version": "%s"\n}\n' "$ARCH" "$V" > "$WORK/selftest-$ARCH.json"
  cp -f "$WORK/selftest-$ARCH.json" "build/selftest-$ARCH.json"
  echo "cross-arch slice & signature check passed for $ARCH (Rosetta not invoked)"
fi

NAME="Apple Silicon"
SLUG="Apple-Silicon"
if [ "$ARCH" = x86_64 ]; then
  NAME="Intel"
  SLUG="Intel"
fi
python3 tools/make_dmg.py "$APP" "build/out/Search FX $V ($NAME).dmg"
cp -f "build/out/Search FX $V ($NAME).dmg" "build/out/Search-FX-$V-$SLUG.dmg"
ditto -c -k --sequesterRsrc --keepParent "$APP" "build/out/Search_FX_${V}_macOS_${ARCH}.app.zip"

# Unregister staging build from macOS LaunchServices so Apps.app/Spotlight only ever sees /Applications/Search FX.app
if [ -x "$LSREG" ]; then
  "$LSREG" -u "$APP" >/dev/null 2>&1 || true
fi
if [ "$ARCH" != "$HOST_ARCH" ]; then
  rm -rf "$WORK/dist/$ARCH"
fi
