# Shared by the .command launchers: finds Python 3 and keeps a private environment
# in ~/Library/Application Support/NeoMyth SFX Search (nothing is installed system-wide).
SUPPORT="$HOME/Library/Application Support/NeoMyth SFX Search"
VENV="$SUPPORT/venv"

# Borrow the user's shell PATH (conda, Homebrew, pyenv); give up after 5 seconds.
USERPATH="$(perl -e 'alarm 5; exec @ARGV' /bin/zsh -lic 'printf "__P__%s__P__" "$PATH"' 2>/dev/null </dev/null | sed -n 's/.*__P__\(.*\)__P__.*/\1/p')"
[ -n "$USERPATH" ] && export PATH="$USERPATH:$PATH"

# Prefer a Python that onnxruntime ships wheels for (3.9 to 3.13), else any 3.8+.
PY=""
for want in '(3, 9) <= sys.version_info[:2] <= (3, 13)' 'sys.version_info >= (3, 8)'; do
for c in python3 python3.13 python3.12 python3.11 python3.10 \
         "$HOME/miniconda3/bin/python3" "$HOME/anaconda3/bin/python3" "$HOME/miniforge3/bin/python3" \
         /opt/miniconda3/bin/python3 /opt/anaconda3/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 \
         /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c "import sys; sys.exit(0 if $want else 1)" 2>/dev/null; then
    PY="$(command -v "$c")"; break 2
  fi
done
done

if [ -z "$PY" ]; then
  osascript -e 'display dialog "Search FX needs Python 3. Install it from python.org, then try again." buttons {"OK"} with icon caution' >/dev/null 2>&1
  echo "Python 3 not found."; return 1 2>/dev/null || exit 1
fi

if [ ! -x "$VENV/bin/python" ]; then
  echo "First run on this Mac: setting up (about a minute)..."
  mkdir -p "$SUPPORT"
  "$PY" -m venv "$VENV" || { echo "Could not create the Python environment."; return 1 2>/dev/null || exit 1; }
fi

if ! "$VENV/bin/python" -c "import numpy, onnxruntime, tokenizers, soundfile" >/dev/null 2>&1; then
  echo "Installing numpy, onnxruntime, tokenizers, soundfile..."
  "$VENV/bin/python" -m pip install --quiet --upgrade pip >/dev/null 2>&1
  "$VENV/bin/python" -m pip install --quiet numpy onnxruntime tokenizers soundfile \
    || echo "Couldn't install them. Search will still work on names and metadata."
fi
