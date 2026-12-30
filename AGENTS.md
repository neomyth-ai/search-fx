# Search FX — rules for coding agents

Search FX searches a sound-effects (and music) library by name, folder or sound, e.g. "heavy metal door,
distant". Both editions run on one engine (`engine/`):

- **The Mac app** (`app/`) is built into `Search FX.app` and shipped as a DMG for macOS filmmakers and sound
  editors. Each person adds the folders their sounds are in, on any drive.
  - Settings: `~/Library/Application Support/Search FX/settings.json`
  - Log: `~/Library/Logs/Search FX/Search FX.log`
  - Cache: `~/Library/Caches/Search FX`
- **The drive edition** (`drive/`) lives on a library drive in `_SFX Search/` and is started with
  `Search FX.command` (e.g. `/Volumes/SoundDrive/Sound Effects/_SFX Search`, or beside a sibling `SFX Library`
  folder). The app reads a drive edition's index as it is, without rebuilding it.

`docs/ARCHITECTURE.md` explains how the parts fit together. `docs/RELEASING.md` covers building and shipping.

## Layout
```
engine/   sfxlib.py       index, search, listening (CLAP), tags, locks
          build_index.py  the indexer: scan -> listen -> finalize, in time-boxed runs
          server.py       local HTTP server: the UI and the JSON API, update queue, watcher
          appdata.py      app mode: locations, settings, where each index lives, model install
          sfx.py          command-line search
          ui/index.html   the whole UI (one file, no build step)
app/      main.py         the app: native window (pywebview), folder picker, --selftest
          launcher/launcher.c   the app's executable: loads the bundled Python, runs main.py
tools/    build_mac.sh, fetch_mac_parts.sh, build_app.py, make_dmg.py, make_icon.py
tests/    six suites; fixtures/ has a tiny fake listening model
drive/    the drive edition's launchers, config and read-me
docs/     HANDOVER.md, ARCHITECTURE.md, RELEASING.md
```

## Tests (run them all before any build)
```
pip3 install numpy onnxruntime tokenizers soundfile
for t in tests/test_*.py; do python3 "$t" || break; done
```
Each suite prints PASS/FAIL lines and ends with `ALL PASS`. There are 137 checks: 11 + 8 + 23 + 30 + 25 for
the drive edition and 40 for app mode. The tests start local servers on ports 8930–8939.

## Testing Updates on Mac (`Search FX Test.app` — Mandatory Default)
Always push iterative feature builds and bugfixes to **`/Applications/Search FX Test.app`** instead of opening a web `--browser` session with a throwaway `SFX_DATA` (which would hide or re-download ~3.1 GB of AI models) and instead of overwriting production `/Applications/Search FX.app`:
```bash
bash tools/push_test_app.sh          # builds, verifies --selftest, and updates /Applications/Search FX Test.app
bash tools/push_test_app.sh --open   # also launches / relaunches Search FX Test.app
```
- `Search FX Test.app` (`ai.neomyth.searchfx.test`, dark Obsidian `TEST` icon) keeps its own isolated app state (`~/Library/Application Support/Search FX Test`) while **directly sharing** the downloaded AI models vault (`~/Library/Application Support/Search FX/models` — CLAP, CLIP, SFXGen, Clean & Split, and Qwen3 Conductor, `0 MB` re-download) and non-destructively syncing sound locations & existing Studio projects from Production.
- Only rebuild and replace production `/Applications/Search FX.app` (`bash tools/build_mac.sh`) when explicitly promoting an approved test build to Production / GitHub Release.

## Build (Production Release)
`bash tools/build_mac.sh` produces `build/out/Search FX <version> (Apple Silicon).dmg`. See `docs/RELEASING.md`.

## Rules that matter
- **Never touch users' sounds.** Don't move, rename or change them. An index goes beside them
  (`<folder>/.searchfx`) or, if the folder is read-only, in Application Support.
- **The index format is shared.** The drive edition and the app read the same files, so keep them
  compatible. The `test_drive_*` suites guard this.
- **Only the app's own window can use the engine.** The Host header must be 127.0.0.1 or localhost, and in
  app mode every POST needs `X-SFX: 1`. The UI's fetch wrapper adds that header. Keep both checks when you
  add endpoints.
- **Folders off by default:** whole disks, `/Volumes`, the home folder, and folders inside or containing
  another location.
- **App text is plain English** for filmmakers. No jargon in the UI.
- **Zero-bold typography (Search FX only).** Never use bold weights (`500`–`900`, `bold`, or `<strong>`/`<b>` styling) anywhere in the Search FX UI or NLE panels. Every typeface, heading, button, badge, and label runs strictly at Regular (`font-weight: 400`, `font-synthesis-weight: none`), creating hierarchy through type scale, ink contrast, spacing, and bundled `.woff2` typeface pairing rather than stroke weight.
- **Installing.** Builds are ad-hoc signed and not notarized. On a normal Mac, drag to Applications and use
  Open Anyway once if macOS blocks the first open. If a third-party DMG helper (such as **Vorssaint**) takes
  over opening DMGs and refuses unsigned apps ("Could not install… This Mac could not verify the app"), Copy
  and Paste in Finder gets around it. Never tell people to switch Gatekeeper off.
