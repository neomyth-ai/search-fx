#!/bin/bash
# Fetch what a Windows 10/11 x64 build needs into $SFX_BUILD_WORK/parts/win_amd64:
#   1. Standalone CPython 3.12.16 (x86_64-pc-windows-msvc)
#   2. Exact win_amd64 wheels (requirements-win.txt + proxy_tools sdist)
#   3. SearchFX.ico + Win32 resource object (searchfx.res) + native GUI launcher (Search FX.exe)
#
# Free ($0): cross-compiles cleanly from macOS or Linux using ziglang (auto-installed into $WORK/zig-venv).
set -euo pipefail
cd "$(dirname "$0")/.."

PBS_TAG="20261124"
PY_VER="3.12.16"
TRIPLE="x86_64-pc-windows-msvc"
PLAT="win_amd64"

WORK="${SFX_BUILD_WORK:-build}"
P="$WORK/parts/$PLAT"
mkdir -p "$P/wheels"

# 1. Standalone Windows x64 CPython 3.12.16
PBS="cpython-$PY_VER+$PBS_TAG-$TRIPLE-install_only_stripped.tar.gz"
if [ ! -s "$P/$PBS" ]; then
  echo "downloading $PBS"
  curl -fL --retry 3 -o "$P/$PBS.part" \
    "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG/${PBS//+/%2B}"
  mv "$P/$PBS.part" "$P/$PBS"
fi

# 2. Exact Windows x64 wheels + pure-Python proxy_tools sdist
echo "downloading packages for $PLAT"
python3 -m pip download --quiet --disable-pip-version-check --no-deps --only-binary=:all: \
  --platform "$PLAT" --python-version 3.12 --implementation cp --abi cp312 --abi abi3 --abi none \
  -d "$P/wheels" -r requirements-win.txt
python3 -m pip download --quiet --disable-pip-version-check --no-deps --no-binary=:all: \
  -d "$P/wheels" proxy_tools==0.1.0

# 3. Ensure multi-size Windows icon exists
if [ ! -s "app/SearchFX.ico" ] || [ "app/SearchFX-1024.png" -nt "app/SearchFX.ico" ]; then
  python3 tools/make_ico.py
fi

# 4. Cross-compile Win32 resources (.rc -> .res) and zero-console GUI launcher (Search FX.exe) via ziglang
ZIG_PY=""
if python3 -c "import ziglang" >/dev/null 2>&1; then
  ZIG_PY="python3"
else
  ZIG_VENV="$WORK/zig-venv"
  if [ ! -x "$ZIG_VENV/bin/python3" ]; then
    echo "setting up isolated ziglang cross-compiler in $ZIG_VENV"
    python3 -m venv "$ZIG_VENV"
    "$ZIG_VENV/bin/pip" install --quiet --disable-pip-version-check ziglang
  fi
  ZIG_PY="$ZIG_VENV/bin/python3"
fi

if [ ! -s "$P/Search FX.exe" ] \
   || [ app/launcher/launcher_win.c -nt "$P/Search FX.exe" ] \
   || [ app/launcher/searchfx.rc -nt "$P/Search FX.exe" ] \
   || [ app/launcher/searchfx.manifest -nt "$P/Search FX.exe" ] \
   || [ app/SearchFX.ico -nt "$P/Search FX.exe" ]; then
  echo "compiling native Windows x64 GUI launcher (Search FX.exe)"
  "$ZIG_PY" -m ziglang rc /fo "$P/searchfx.res" app/launcher/searchfx.rc
  "$ZIG_PY" -m ziglang cc -O2 -target x86_64-windows-gnu -municode -Wl,--subsystem,windows \
    -Wall -Wextra app/launcher/launcher_win.c "$P/searchfx.res" -o "$P/Search FX.exe"
fi
echo "Windows x64 parts ready in $P"
