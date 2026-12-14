#!/bin/bash
# Build Search FX.app and its disk image on a Mac. Free: the Xcode command line tools, no Apple account.
#
#   bash tools/build_mac.sh            Apple Silicon  ->  build/out/Search FX <version> (Apple Silicon).dmg
#   bash tools/build_mac.sh x86_64     Intel          ->  build/out/Search FX <version> (Intel).dmg
#
# The app is ad-hoc signed, not notarized (that needs the paid Apple Developer Program; see
# docs/RELEASING.md). Before packing, the built app runs its own selftest; a failure stops the build.
set -euo pipefail
cd "$(dirname "$0")/.."
ARCH="${1:-arm64}"
V="$(cat VERSION)"
if [ "$(uname)" != Darwin ]; then
  echo "This script is for a Mac. On Linux, cross-build as docs/RELEASING.md describes."; exit 2
fi

bash tools/fetch_mac_parts.sh "$ARCH"
P="build/parts/$ARCH"
PBS="$(ls "$P"/cpython-*.tar.gz | head -1)"

# a Python 3.12 that runs here, to precompile the bundle: the same standalone Python, unpacked
H="$P/host"
if [ ! -x "$H/python/bin/python3.12" ]; then
  mkdir -p "$H" && tar -xzf "$PBS" -C "$H"
fi

rm -rf "build/dist/$ARCH"
python3 tools/build_app.py --arch "$ARCH" --python "$PBS" --wheels "$P/wheels" --launcher "$P/launcher" \
  --pyc-python "$H/python/bin/python3.12" --out build/dist
APP="build/dist/$ARCH/Search FX.app"

# ad-hoc signature: every library first, then the app (Apple Silicon runs no unsigned code)
find "$APP/Contents/Resources" -type f \( -name "*.so" -o -name "*.dylib" \) -print0 \
  | xargs -0 codesign --force --sign -
codesign --force --sign - "$APP"
codesign --verify --deep --strict "$APP" || echo "note: codesign --verify complained (see above)"

# the app checks itself: its libraries load, it adds a folder, updates it and answers a search
"$APP/Contents/MacOS/Search FX" --selftest > "build/selftest-$ARCH.json"
echo "selftest passed (build/selftest-$ARCH.json)"

NAME="Apple Silicon"
[ "$ARCH" = x86_64 ] && NAME="Intel"
mkdir -p build/out
python3 tools/make_dmg.py "$APP" "build/out/Search FX $V ($NAME).dmg"
