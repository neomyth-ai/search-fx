#!/bin/bash
# Downloads the listening model once (LAION CLAP, ~800 MB, Apache-2.0) and
# analyses every sound on this drive. Safe to stop and run again: it resumes.
cd "$(dirname "$0")" || exit 1
APP="$(pwd)"
source "$APP/engine/mac_env.sh" || exit 1
M="$APP/models/clap"
BASE="https://huggingface.co/Xenova/larger_clap_general/resolve/main"
mkdir -p "$M/onnx"
for f in tokenizer.json onnx/text_model.onnx onnx/audio_model.onnx preprocessor_config.json config.json tokenizer_config.json special_tokens_map.json; do
  if [ -s "$M/$f" ]; then continue; fi
  echo "Downloading $f"
  if curl -fL --retry 3 -C - -o "$M/$f.part" "$BASE/$f"; then
    mv "$M/$f.part" "$M/$f"
  else
    case "$f" in
      tokenizer.json|onnx/*) echo "Download failed for $f. Check the internet connection and run this again."; exit 1 ;;
    esac
  fi
done
echo
echo "Listening to the library. Leave this window open; the Mac stays awake until it's done."
caffeinate -i "$VENV/bin/python" "$APP/engine/build_index.py" sync --threads 0 \
  && { echo; echo "Done. Double-click Search FX to search by sound."; } \
  || echo "Stopped before finishing. Run Set up listening again to pick up where it left off."
