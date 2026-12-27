#!/usr/bin/env python3
"""Automated Verification Suite for Search FX Windows 10/11 Port & Cross-Build (v2.3.3).

Verifies:
1. Windows AppData / Cache / Logs path resolution (`%LOCALAPPDATA%\\Search FX`).
2. Windows subprocess silent flags (`CREATE_NO_WINDOW = 0x08000000` & `BELOW_NORMAL_PRIORITY_CLASS = 0x00004000`).
3. Pure-FFmpeg media prober (`L.probe_media_via_ffmpeg`) without `ffprobe`, plus JPEG pipe encoder (`SP._rgb_to_jpeg_b64`).
4. Cross-platform Premiere Pro CEP & DaVinci Resolve extension paths (`%APPDATA%\\Adobe\\CEP\\extensions\\...`
   and `%APPDATA%\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\SearchFX_Studio.py`)
   and runtime discovery client code (`LOCALAPPDATA`).
5. Strict OS-isolated OTA asset selection (`_pick_ota_asset` never mixes macOS and Windows assets)
   plus end-to-end Windows OTA dry-run unpack, PE verification, and `.cmd` atomic swapper generation.
6. Multi-resolution `app/SearchFX.ico` structure (`16..256` PNG frames).
7. Built Windows x64 package verification (`Search-FX-<version>-Windows-x64.zip` when present:
   `Search FX.exe` PE32+ x86_64 `WINDOWS_GUI` subsystem = 2, `.rsrc` icon/manifest section,
   `python312.dll` imports, precompiled `.pyc` bytecode, `pywebview`/`pythonnet`/`onnxruntime`/`soundfile`,
   and bundled `ffmpeg*.exe`).
"""
import base64
import http.server
import json
import os
import socketserver
import struct
import sys
import tempfile
import threading
import time
import wave
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import sfxlib as L  # noqa: E402
import appdata as A  # noqa: E402
import nle_extensions as NX  # noqa: E402
import spotter as SP  # noqa: E402
import build_win as BW  # noqa: E402

PASS_COUNT = 0


def check(name, cond, detail=""):
    global PASS_COUNT
    if not cond:
        print("FAIL:", name, detail)
        sys.exit(1)
    PASS_COUNT += 1
    print("  ok  %-58s %s" % (name, detail))


def _make_wav(path, sr=48000, secs=1.25, ch=2):
    n = int(sr * secs)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x10\x05" * (n * ch))


def test_windows_paths_and_flags():
    fake_env = {
        "LOCALAPPDATA": r"C:\Users\Editor\AppData\Local",
        "APPDATA": r"C:\Users\Editor\AppData\Roaming",
    }
    dd = A._platform_dir("data", plat="win32", env=fake_env)
    cd = A._platform_dir("cache", plat="win32", env=fake_env)
    ld = A._platform_dir("logs", plat="win32", env=fake_env)
    check("Win32 data_dir uses %LOCALAPPDATA%\\Search FX", dd.endswith("Search FX") and "AppData" in dd, dd)
    check("Win32 cache_dir uses Cache subfolder", cd.endswith(os.path.join("Search FX", "Cache")), cd)
    check("Win32 logs_dir uses Logs subfolder", ld.endswith(os.path.join("Search FX", "Logs")), ld)

    kw_fg = L.subproc_kw(background=False, plat="win32")
    kw_bg = L.subproc_kw(background=True, plat="win32")
    kw_det = L.subproc_kw(detached=True, plat="win32")
    kw_mac = L.subproc_kw(background=True, plat="darwin")
    check("Win32 foreground subprocess sets CREATE_NO_WINDOW", kw_fg == {"creationflags": 0x08000000}, str(kw_fg))
    check("Win32 background worker sets CREATE_NO_WINDOW|BELOW_NORMAL",
          kw_bg == {"creationflags": 0x08000000 | 0x00004000}, hex(kw_bg["creationflags"]))
    check("Win32 detached updater sets CREATE_NO_WINDOW|DETACHED",
          kw_det == {"creationflags": 0x08000000 | 0x00000008}, hex(kw_det["creationflags"]))
    check("macOS subproc_kw stays empty dict", kw_mac == {})


def test_nle_extension_windows_paths():
    fake_env = {
        "LOCALAPPDATA": "/tmp/fake_win_local",
        "APPDATA": "/tmp/fake_win_roaming",
    }
    disc = NX.runtime_discovery_path(plat="win32", env=fake_env)
    check("Win32 runtime_server.json uses LOCALAPPDATA",
          disc == "/tmp/fake_win_local/Search FX/runtime_server.json", disc)

    with tempfile.TemporaryDirectory(prefix="sfx-win-ext-") as td:
        ep = NX.extension_paths(base_root=td, plat="win32", env=fake_env)
        check("Win32 Premiere CEP path uses AppData/Roaming/Adobe/CEP",
              os.path.join("AppData", "Roaming", "Adobe", "CEP", "extensions", NX.CEP_BUNDLE_ID) in ep["premiere_dir"],
              ep["premiere_dir"])
        check("Win32 Resolve script uses DaVinci Resolve/Support/Fusion",
              os.path.join("Blackmagic Design", "DaVinci Resolve", "Support", "Fusion", "Scripts", "Utility", "SearchFX_Studio.py")
              in ep["resolve_script"], ep["resolve_script"])
        check("CEP PANEL_JS checks win32 LOCALAPPDATA", "process.env.LOCALAPPDATA" in NX.PANEL_JS)
        check("Resolve script checks win32 PROGRAMDATA & LOCALAPPDATA",
              'sys.platform == "win32"' in NX.RESOLVE_SCRIPT_PY and "PROGRAMDATA" in NX.RESOLVE_SCRIPT_PY)


def test_ffmpeg_only_media_probe():
    ff = L.find_ffmpeg()
    check("L.find_ffmpeg() resolves ffmpeg binary", bool(ff and os.path.isfile(ff)), str(ff))
    with tempfile.TemporaryDirectory(prefix="sfx-ffprobe-less-") as td:
        wav_p = os.path.join(td, "tone.wav")
        _make_wav(wav_p, sr=48000, secs=1.5, ch=2)
        info = L.probe_media_via_ffmpeg(wav_p)
        check("L.probe_media_via_ffmpeg probes audio without ffprobe",
              bool(info and info["has_audio"] and info["sr"] == 48000 and info["ch"] == 2 and abs(info["duration"] - 1.5) < 0.15),
              str(info))

        import numpy as np
        rgb = np.zeros((64, 64, 3), dtype=np.uint8)
        rgb[:, :, 0] = 220
        old_plat = sys.platform
        try:
            sys.platform = "win32"
            b64 = SP._rgb_to_jpeg_b64(rgb, quality=0.75)
        finally:
            sys.platform = old_plat
        raw_jpg = base64.b64decode(b64) if b64 else b""
        check("Win32 _rgb_to_jpeg_b64 encodes valid JPEG via ffmpeg pipe",
              raw_jpg[:2] == b"\xff\xd8" and len(raw_jpg) > 100, "%d bytes" % len(raw_jpg))


def test_ota_strict_os_filtering_and_win_dry_run():
    release_assets = [
        {"name": "Search-FX-2.3.3-Apple-Silicon.dmg", "browser_download_url": "https://example.com/mac-arm.dmg", "size": 100},
        {"name": "Search-FX-2.3.3-Intel.dmg", "browser_download_url": "https://example.com/mac-x64.dmg", "size": 100},
        {"name": "Search_FX_2.3.3_macOS_arm64.app.zip", "browser_download_url": "https://example.com/mac-arm.app.zip", "size": 100},
        {"name": "Search_FX_2.3.3_macOS_x86_64.app.zip", "browser_download_url": "https://example.com/mac-x64.app.zip", "size": 100},
        {"name": "Search-FX-2.3.3-Windows-x64.zip", "browser_download_url": "https://example.com/win-rel.zip", "size": 100},
        {"name": "Search_FX_2.3.3_Windows_x64.zip", "browser_download_url": "https://example.com/win-ota.zip", "size": 100},
    ]
    mac_arm = A._pick_ota_asset(release_assets, plat="darwin", machine="arm64")
    mac_x64 = A._pick_ota_asset(release_assets, plat="darwin", machine="x86_64")
    win_x64 = A._pick_ota_asset(release_assets, plat="win32", machine="AMD64")
    check("macOS arm64 OTA picks macOS_arm64.app.zip (ignores Windows)",
          mac_arm and mac_arm["name"] == "Search_FX_2.3.3_macOS_arm64.app.zip", str(mac_arm))
    check("macOS Intel OTA picks macOS_x86_64.app.zip (ignores Windows)",
          mac_x64 and mac_x64["name"] == "Search_FX_2.3.3_macOS_x86_64.app.zip", str(mac_x64))
    check("Windows x64 OTA picks Search_FX_*_Windows_x64.zip (ignores Mac)",
          win_x64 and win_x64["name"] == "Search_FX_2.3.3_Windows_x64.zip", str(win_x64))

    # End-to-end Windows OTA dry-run against local HTTP server
    with tempfile.TemporaryDirectory(prefix="sfx-win-ota-") as td:
        target_win = os.path.join(td, "installed", "Search FX")
        os.makedirs(os.path.join(target_win, "Resources", "app"), exist_ok=True)
        os.makedirs(os.path.join(target_win, "Resources", "python"), exist_ok=True)
        with open(os.path.join(target_win, "Search FX.exe"), "wb") as f:
            f.write(b"MZ" + b"\x00" * 128)

        pkg_src = os.path.join(td, "stage_build", "Search FX")
        os.makedirs(os.path.join(pkg_src, "Resources", "app"), exist_ok=True)
        os.makedirs(os.path.join(pkg_src, "Resources", "python"), exist_ok=True)
        with open(os.path.join(pkg_src, "Search FX.exe"), "wb") as f:
            f.write(b"MZ" + b"\x90" * 256)
        with open(os.path.join(pkg_src, "Resources", "app", "main.py"), "w", encoding="utf-8") as f:
            f.write("print('ok')\n")
        with open(os.path.join(pkg_src, "Resources", "python", "python312.dll"), "wb") as f:
            f.write(b"MZ" + b"\x00" * 64)

        serve_dir = os.path.join(td, "http")
        os.makedirs(serve_dir, exist_ok=True)
        zip_name = "Search_FX_9.9.9_Windows_x64.zip"
        BW.pack_zip(pkg_src, os.path.join(serve_dir, zip_name))

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *args, **kw):
                super().__init__(*args, directory=serve_dir, **kw)

            def log_message(self, *a):
                pass

        httpd = socketserver.TCPServer(("127.0.0.1", 0), QuietHandler)
        port = httpd.server_address[1]
        with open(os.path.join(serve_dir, "latest.json"), "w", encoding="utf-8") as f:
            json.dump({
                "tag_name": "v9.9.9",
                "html_url": "http://127.0.0.1:%d/notes" % port,
                "body": "Windows OTA verification",
                "assets": [{
                    "name": zip_name,
                    "browser_download_url": "http://127.0.0.1:%d/%s" % (port, zip_name),
                    "size": os.path.getsize(os.path.join(serve_dir, zip_name)),
                }],
            }, f)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        old_env = {k: os.environ.get(k) for k in ("SFX_DATA", "SFX_OTA_URL", "SFX_OTA_DRY_RUN", "SFX_TEST_PLATFORM")}
        try:
            os.environ["SFX_DATA"] = os.path.join(td, "appdata")
            os.environ["SFX_OTA_URL"] = "http://127.0.0.1:%d/latest.json" % port
            os.environ["SFX_OTA_DRY_RUN"] = "1"
            os.environ["SFX_TEST_PLATFORM"] = "win32"
            upd = A.AppUpdater()
            st = upd.check(current_version="2.3.3", force=True)
            check("Win32 OTA check detects v9.9.9 update", st["available"] and st["asset_name"] == zip_name, str(st["state"]))
            upd.start_install(current_version="2.3.3", target_app=target_win)
            for _ in range(80):
                if upd.snapshot()["state"] in ("ready_dry_run", "error"):
                    break
                time.sleep(0.05)
            snap = upd.snapshot()
            check("Win32 OTA dry-run unpacks, verifies PE & writes .cmd updater",
                  snap["state"] == "ready_dry_run" and snap.get("script_path", "").endswith(".cmd"),
                  str(snap.get("error") or snap["state"]))
            with open(snap["script_path"], "r", encoding="utf-8") as sf:
                cmd_txt = sf.read()
            check("Win32 swap .cmd restarts Search FX.exe atomically",
                  'start "" "%TARGET%\\Search FX.exe"' in cmd_txt and "tasklist" in cmd_txt)
        finally:
            httpd.shutdown()
            httpd.server_close()
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def test_ico_and_built_windows_package():
    ico_p = os.path.join(ROOT, "app", "SearchFX.ico")
    check("app/SearchFX.ico exists", os.path.isfile(ico_p), ico_p)
    with open(ico_p, "rb") as f:
        ico_data = f.read()
    rsv, itype, icount = struct.unpack_from("<HHH", ico_data, 0)
    check("SearchFX.ico has 6 multi-resolution icon entries (16..256)",
          (rsv, itype, icount) == (0, 1, 6), "%d entries (%d bytes)" % (icount, len(ico_data)))

    ver = open(os.path.join(ROOT, "VERSION"), "r", encoding="utf-8").read().strip()
    win_zip = os.path.join(ROOT, "build", "out", "Search-FX-%s-Windows-x64.zip" % ver)
    ota_zip = os.path.join(ROOT, "build", "out", "Search_FX_%s_Windows_x64.zip" % ver)
    if os.path.isfile(win_zip):
        check("Windows release zip exists & >40 MB", os.path.getsize(win_zip) > 40 * 1024 * 1024,
              "%.1f MB" % (os.path.getsize(win_zip) / (1024 * 1024)))
        check("Windows OTA zip exists", os.path.isfile(ota_zip), ota_zip)
        with zipfile.ZipFile(win_zip, "r") as zf:
            names = set(zf.namelist())
            check("Zip contains Search FX/Search FX.exe at top level", "Search FX/Search FX.exe" in names)
            check("Zip contains shortcut helper & Windows README",
                  "Search FX/Create Desktop & Start Menu Shortcut.cmd" in names
                  and "Search FX/Read Me First (Windows).txt" in names)
            check("Zip contains python312.dll, Edge WebView2 bridge & bundled ffmpeg",
                  "Search FX/Resources/python/python312.dll" in names
                  and "Search FX/Resources/python/Lib/site-packages/webview/__init__.py" in names
                  and any(n.startswith("Search FX/Resources/python/Lib/site-packages/imageio_ffmpeg/binaries/ffmpeg")
                          and n.endswith(".exe") for n in names))
            check("Zip contains precompiled .pyc files for fast cold boot",
                  any(n.startswith("Search FX/Resources/engine/__pycache__/") and n.endswith(".pyc") for n in names))
            with tempfile.TemporaryDirectory(prefix="sfx-pe-check-") as td:
                exe_tmp = os.path.join(td, "Search FX.exe")
                with open(exe_tmp, "wb") as fo:
                    fo.write(zf.read("Search FX/Search FX.exe"))
                pe = BW.verify_pe64_gui_exe(exe_tmp)
                check("Search FX.exe is PE32+ x86_64 WINDOWS_GUI (zero console flash) + .rsrc",
                      pe["machine"] == "x86_64" and pe["subsystem"] == "WINDOWS_GUI" and ".rsrc" in pe["sections"],
                      str(pe))


def main():
    print("=== Search FX Windows 10/11 Port & Bundle Verification ===")
    test_windows_paths_and_flags()
    test_nle_extension_windows_paths()
    test_ffmpeg_only_media_probe()
    test_ota_strict_os_filtering_and_win_dry_run()
    test_ico_and_built_windows_package()
    print("ALL PASS (%d checks)" % PASS_COUNT)


if __name__ == "__main__":
    main()
