#!/bin/bash
# Fetch what a Mac build needs into build/parts/<arch>: a standalone Python, the packages, the launcher.
#
#   bash tools/fetch_mac_parts.sh [arm64|x86_64]
#
# On a Mac it needs the Xcode command line tools (xcode-select --install). On Linux it cross-builds the
# launcher with zig (pip install ziglang). Everything comes from GitHub and PyPI, free. Safe to re-run:
# what's already there is kept.
set -euo pipefail
cd "$(dirname "$0")/.."
ARCH="${1:-arm64}"
PBS_TAG="20261124"
PY_VER="3.12.16"
case "$ARCH" in
  arm64)  TRIPLE=aarch64-apple-darwin; PLAT=macosx_13_0_arm64;  ZIG=aarch64-macos.13.0 ;;
  x86_64) TRIPLE=x86_64-apple-darwin;  PLAT=macosx_13_0_x86_64; ZIG=x86_64-macos.13.0 ;;
  *) echo "usage: fetch_mac_parts.sh [arm64|x86_64]"; exit 2 ;;
esac
WORK="${SFX_BUILD_WORK:-build}"
P="$WORK/parts/$ARCH"
mkdir -p "$P/wheels"

# 1. Python: python-build-standalone, the stripped install-only build
PBS="cpython-$PY_VER+$PBS_TAG-$TRIPLE-install_only_stripped.tar.gz"
if [ ! -s "$P/$PBS" ]; then
  echo "downloading $PBS"
  curl -fL --retry 3 -o "$P/$PBS.part" \
    "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG/${PBS//+/%2B}"
  mv "$P/$PBS.part" "$P/$PBS"
fi

# 2. Packages, as wheels for that Mac: exact versions, no dependency resolution (the list is complete)
echo "downloading packages for $PLAT"
python3 -m pip download --quiet --disable-pip-version-check --no-deps --only-binary=:all: \
  --platform "$PLAT" --python-version 3.12 --implementation cp --abi cp312 --abi abi3 --abi none \
  -d "$P/wheels" -r requirements-mac.txt
python3 -m pip download --quiet --disable-pip-version-check --no-deps --no-binary=:all: \
  -d "$P/wheels" proxy_tools==0.1.0

# 3. The launcher: the app's own executable (app/launcher/launcher.c)
if [ ! -s "$P/launcher" ] || [ app/launcher/launcher.c -nt "$P/launcher" ]; then
  echo "compiling the launcher"
  if [ "$(uname)" = Darwin ]; then
    clang -O2 -arch "$ARCH" -mmacosx-version-min=13.0 -o "$P/launcher" app/launcher/launcher.c
  else
    python3 -m ziglang cc -O2 -target "$ZIG" -o "$P/launcher" app/launcher/launcher.c
  fi
fi
echo "parts ready in $P"
