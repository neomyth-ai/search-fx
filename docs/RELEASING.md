# Building and releasing Search FX

## On a Mac (normal route)
1. Install the free Xcode command line tools: `xcode-select --install`.
2. Run the tests (see CLAUDE.md). Every suite must end with `ALL PASS`.
3. Bump `VERSION` if this build goes to anyone.
4. `bash tools/build_mac.sh`. For an Intel build: `bash tools/build_mac.sh x86_64`.

The script does the following:
- `fetch_mac_parts.sh` downloads python-build-standalone 3.12, the exact wheels in `requirements-mac.txt`
  and proxy_tools' source package, then compiles `app/launcher/launcher.c`.
- `build_app.py` assembles `build/dist/<arch>/Search FX.app`: a trimmed Python, the packages, the engine
  and app, Info.plist (minimum macOS 13), the icon and `THIRD-PARTY-NOTICES.txt`. Every .py is
  precompiled, because the app never writes inside itself.
- It ad-hoc signs every .so and .dylib, then the app.
- It runs the app's `--selftest`, which loads every library, adds a folder, updates it and searches it.
  A failure stops the build.
- `make_dmg.py` packs the app, an Applications shortcut and `Read me first.txt` with `hdiutil`.

## On Linux (how 1.0.0 was built)
Nothing in the bundle needs macOS to assemble, so a cross-build works:

```
PYTHONPATH=<ziglang> bash tools/fetch_mac_parts.sh arm64         # zig compiles the launcher
python3 tools/build_app.py --arch arm64 --python build/parts/arm64/cpython-*.tar.gz \
  --wheels build/parts/arm64/wheels --launcher build/parts/arm64/launcher \
  --pyc-python <a Linux python3.12> --out build/dist
rcodesign sign "build/dist/arm64/Search FX.app"                    # apple-codesign 0.29, ad-hoc
python3 tools/make_dmg.py "build/dist/arm64/Search FX.app" "build/out/Search FX 1.0.0 (Apple Silicon).dmg" \
  --hfsplus <libdmg-hfsplus>/build/hfs/hfsplus --dmgtool <libdmg-hfsplus>/build/dmg/dmg
```

- **DMG tools.** On Linux the DMG needs `mkfs.hfsplus` (hfsprogs) and mozilla's libdmg-hfsplus, which
  keeps permissions and symlinks.
- **Twin check.** `build_app.py --arch linux`, using a Linux standalone Python, wheels and launcher, builds
  a Linux twin of the bundle. Its `--selftest` checks the same layout and engine on Linux.
- **Signing check.** `rcodesign verify` prints false CMS errors for ad-hoc signatures (a known bug).
  Check instead that every Mach-O file has a code-signature load command.

## Signing and installing
Builds are **ad-hoc signed** (free) and **not notarized**.

- **On a normal Mac:** drag Search FX to Applications and open it. If macOS says "Not Opened", go to
  System Settings > Privacy & Security and click **Open Anyway** (it shows for about an hour after the
  blocked open). This happens once per Mac.
- **On a Mac with an install helper:** some Macs run third-party DMG helpers (such as **Vorssaint**) that
  intercept opening DMGs and copying apps, refusing unsigned apps with "Could not install… This Mac could not
  verify the app, so nothing was installed". macOS never blocked anything, so Privacy & Security has nothing to
  approve. What works: in the mounted DMG select Search FX, press Cmd+C, open Applications
  (Cmd+Shift+A), press Cmd+V. The helper may pop up again, but the copy goes through.
- **Terminal fallback** (any Mac), with the DMG mounted:
  `ditto "/Volumes/Search FX/Search FX.app" "/Applications/Search FX.app" && xattr -cr "/Applications/Search FX.app" && open "/Applications/Search FX.app"`

## Windows 10 / 11 (x86_64 cross-build from macOS or Linux)
Search FX for Windows 10/11 cross-builds cleanly from a Mac or Linux machine with zero paid tools or Windows VM needed:

```bash
bash tools/build_win.sh
```

The script does the following:
- `fetch_win_parts.sh` downloads `python-build-standalone` 3.12 (`x86_64-pc-windows-msvc`), the exact `win_amd64` wheels in `requirements-win.txt` (including `pywebview`, `pythonnet`/`clr_loader`, `onnxruntime`, `soundfile`, `certifi`, and `imageio_ffmpeg` with bundled static `ffmpeg.exe`), generates multi-size `app/SearchFX.ico` (`tools/make_ico.py`), compiles Win32 icon/HiDPI-manifest/version resources (`app/launcher/searchfx.rc`) with `zig rc`, and compiles the native Win32 GUI launcher `Search FX.exe` (`app/launcher/launcher_win.c`, `-Wl,--subsystem,windows` for zero console flashes).
- `build_win.py` assembles `Search FX/`, precompiles CPython 3.12 `.pyc` bytecode, verifies PE32+ `x86_64` `WINDOWS_GUI` headers + `.rsrc` section + all required packages, and writes both `build/out/Search-FX-<version>-Windows-x64.zip` and the OTA archive `build/out/Search_FX_<version>_Windows_x64.zip`.

## Checklist before sharing a build
- All test suites pass, and the selftest JSON says `"ok": true`.
- The build installs on a Mac that has never seen it. It adds a folder, searches it and plays a sound.
- The DMG's read-me matches what macOS actually shows during install.
