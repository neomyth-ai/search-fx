#!/bin/bash
# Search FX by NeoMyth.AI: double-click to open. Close this window to quit.
cd "$(dirname "$0")" || exit 1
APP="$(pwd)"
source "$APP/engine/mac_env.sh" || exit 1
exec "$VENV/bin/python" "$APP/engine/server.py"
