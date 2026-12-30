#!/usr/bin/env python3
"""Build Search FX for Windows 10/11 (x86_64): self-contained portable folder + release & OTA ZIPs.

Cross-builds cleanly on macOS, Linux, or Windows ($0 free tools, zero code-signing subscription needed):

    Search FX/
      Search FX.exe                              <- Native 64-bit Win32 GUI launcher (0 console flashes, HiDPI V2)
      Create Desktop & Start Menu Shortcut.cmd   <- Optional 1-click Start Menu & Desktop shortcut maker (no admin)
      Read Me First (Windows).txt                <- Plain-English filmmaker setup & SmartScreen note
      Resources/
        python/                                  <- Trimmed CPython 3.12 + win_amd64 site-packages + bundled ffmpeg.exe
        app/main.py                              <- Edge WebView2 desktop shell & worker dispatcher
        engine/                                  <- Search FX + SearchFX Studio + 5 themes + 8-module FX DSP + MCP
        SearchFX.ico, VERSION, LICENSE.txt, STUDIO-LICENSE.txt, THIRD-PARTY-NOTICES.txt
"""
import argparse
import glob
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "Search FX"

PRUNE_WIN = [
    "python.exe", "pythonw.exe", "Scripts", "include", "libs", "share",
    "tcl", "DLLs/tcl*.dll", "DLLs/tk*.dll", "DLLs/_tkinter.pyd", "DLLs/zlib1.dll",
    "Lib/test", "Lib/idlelib", "Lib/tkinter", "Lib/turtledemo", "Lib/turtle.py",
    "Lib/ensurepip", "Lib/lib2to3", "Lib/pydoc_data", "Lib/__phello__",
    "Lib/site-packages/*",
]
ENGINE_SKIP = {"__pycache__", "mac_env.sh"}

README_WINDOWS = """Search FX & SearchFX Studio for Windows 10 / 11 (64-bit)
=========================================================

QUICK START (NO ADMIN RIGHTS NEEDED)
1. Unzip the entire "Search FX" folder anywhere you keep your apps
   (for example Desktop, Documents, or C:\\Users\\<You>\\Apps\\Search FX).
   Keep "Search FX.exe" next to its "Resources" folder.
2. Double-click "Search FX.exe" to launch.
   (Optional: double-click "Create Desktop & Start Menu Shortcut.cmd" once
   to pin Search FX to your Windows Start Menu and Desktop.)
3. Add the folders or external SSD drives (D:, E:, etc.) where your sound
   effects and music live. Search FX only reads your files — it never moves,
   renames, or modifies your audio library.

IF WINDOWS SHOWS "WINDOWS PROTECTED YOUR PC" THE FIRST TIME
Search FX is free and open-source without a paid commercial code-signing
certificate, so Windows Defender SmartScreen may show a blue notice on first open:
  1. Click "More info"
  2. Click "Run anyway"
You only need to do that once.

BUILT FOR EDITORS & LAPTOP BATTERY LIFE
- Uses Windows 10/11's built-in Microsoft Edge WebView2 (~80 MB RAM, 0% idle CPU).
- Background audio indexing and video spotting run in Windows EcoQoS Efficiency Mode
  (E-cores, zero black console flashes) and pause automatically on laptop battery power.
- Includes bundled FFmpeg, Premiere Pro CEP panel & DaVinci Resolve 1-click timeline
  plugins (click "Setup & Tour" inside the app to install plugins in one click).

Made by NeoMyth.ai — https://github.com/neomyth-ai/search-fx
"""

SHORTCUT_CMD = "\r\n".join([
    "@echo off",
    "setlocal",
    'set "APP_DIR=%~dp0"',
    'if "%APP_DIR:~-1%"=="\\" set "APP_DIR=%APP_DIR:~0,-1%"',
    'set "EXE_PATH=%APP_DIR%\\Search FX.exe"',
    'if not exist "%EXE_PATH%" (',
    '  echo Could not find "Search FX.exe" next to this script.',
    "  pause",
    "  exit /b 1",
    ")",
    "echo Creating Start Menu and Desktop shortcuts for Search FX...",
    'powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^',
    '  "$ws = New-Object -ComObject WScript.Shell; ^',
    '   $exe = $env:EXE_PATH; $dir = $env:APP_DIR; ^',
    '   foreach ($dst in @([Environment]::GetFolderPath(\'Desktop\'), (Join-Path ([Environment]::GetFolderPath(\'StartMenu\')) \'Programs\'))) { ^',
    '     if (Test-Path $dst) { ^',
    '       $lnk = $ws.CreateShortcut((Join-Path $dst \'Search FX.lnk\')); ^',
    '       $lnk.TargetPath = $exe; $lnk.WorkingDirectory = $dir; $lnk.IconLocation = $exe + \',0\'; ^',
    '       $lnk.Description = \'Search FX & SearchFX Studio by NeoMyth.ai\'; $lnk.Save(); ^',
    '     } ^',
    '   }"',
    "echo Done! Search FX is now in your Start Menu and on your Desktop.",
    "timeout /t 3 >NUL",
    "exit /b 0",
    "",
])


def log(*a):
    print("[build-win]", *a, flush=True)


def prune_win(py_dir):
    for pat in PRUNE_WIN:
        for p in glob.glob(os.path.join(py_dir, pat)):
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            elif os.path.exists(p) or os.path.islink(p):
                os.remove(p)


def install_wheel(whl, site):
    with zipfile.ZipFile(whl) as z:
        for info in z.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            parts = name.split("/")
            if parts[0].endswith(".data"):
                if len(parts) > 2 and parts[1] in ("purelib", "platlib"):
                    name = "/".join(parts[2:])
                else:
                    continue
            dest = os.path.join(site, *name.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)


def install_sdist(sdist, site):
    with tarfile.open(sdist) as t:
        top = t.getnames()[0].split("/")[0]
        tmp = os.path.join(os.path.dirname(site), "_sdist")
        t.extractall(tmp, filter="data")
    src = os.path.join(tmp, top)
    for name in os.listdir(src):
        p = os.path.join(src, name)
        if os.path.isdir(p) and os.path.exists(os.path.join(p, "__init__.py")) and name not in ("tests", "test"):
            shutil.copytree(p, os.path.join(site, name), dirs_exist_ok=True)
        elif name.endswith(".py") and name not in ("setup.py", "conftest.py"):
            shutil.copy(p, site)
    shutil.rmtree(tmp)


def trim_packages(site):
    for d, dirs, _ in os.walk(site, topdown=True):
        for n in list(dirs):
            if n in ("tests", "test", "__pycache__"):
                shutil.rmtree(os.path.join(d, n))
                dirs.remove(n)
    for rel in ("onnxruntime/tools", "onnxruntime/transformers", "onnxruntime/quantization", "numpy/f2py/tests"):
        p = os.path.join(site, *rel.split("/"))
        if os.path.isdir(p):
            shutil.rmtree(p)


def copy_tree(src, dst, skip=ENGINE_SKIP):
    shutil.copytree(src, dst, ignore=lambda d, names: [n for n in names if n in skip or n.endswith(".pyc")])


def verify_pe64_gui_exe(exe_path):
    """Verify Search FX.exe is a valid 64-bit x86_64 Windows GUI executable (IMAGE_SUBSYSTEM_WINDOWS_GUI = 2)
    with embedded resources (.rsrc section for icon, HiDPI manifest & VERSIONINFO)."""
    with open(exe_path, "rb") as f:
        data = f.read()
    if data[:2] != b"MZ":
        raise RuntimeError("Invalid DOS MZ header on %s" % exe_path)
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_off:pe_off + 4] != b"PE\x00\x00":
        raise RuntimeError("Invalid PE signature on %s" % exe_path)
    machine, num_sections = struct.unpack_from("<HH", data, pe_off + 4)
    if machine != 0x8664:
        raise RuntimeError("Expected x86_64 PE machine (0x8664), got 0x%x" % machine)
    opt_off = pe_off + 24
    opt_magic = struct.unpack_from("<H", data, opt_off)[0]
    if opt_magic != 0x20B:
        raise RuntimeError("Expected PE32+ magic (0x20b), got 0x%x" % opt_magic)
    subsystem = struct.unpack_from("<H", data, opt_off + 68)[0]
    if subsystem != 2:
        raise RuntimeError("Expected IMAGE_SUBSYSTEM_WINDOWS_GUI (2) for zero console flash, got %d" % subsystem)
    size_of_opt = struct.unpack_from("<H", data, pe_off + 20)[0]
    sec_off = opt_off + size_of_opt
    sec_names = []
    for i in range(num_sections):
        raw_name = data[sec_off + i * 40:sec_off + i * 40 + 8].rstrip(b"\x00").decode("ascii", "replace")
        sec_names.append(raw_name)
    if ".rsrc" not in sec_names:
        raise RuntimeError("Missing .rsrc Win32 resource section (icon/manifest) in %s: %s" % (exe_path, sec_names))
    return {"machine": "x86_64", "subsystem": "WINDOWS_GUI", "sections": sec_names, "bytes": len(data)}


def verify_win_bundle(app_dir):
    exe_p = os.path.join(app_dir, "Search FX.exe")
    pe = verify_pe64_gui_exe(exe_p)
    res = os.path.join(app_dir, "Resources")
    py = os.path.join(res, "python")
    site = os.path.join(py, "Lib", "site-packages")
    must_exist = [
        os.path.join(res, "VERSION"),
        os.path.join(res, "SearchFX.ico"),
        os.path.join(res, "app", "main.py"),
        os.path.join(res, "engine", "server.py"),
        os.path.join(res, "engine", "sfxlib.py"),
        os.path.join(res, "engine", "appdata.py"),
        os.path.join(res, "engine", "studio.py"),
        os.path.join(res, "engine", "spotter.py"),
        os.path.join(res, "engine", "sfx_forge.py"),
        os.path.join(res, "engine", "fx_dsp.py"),
        os.path.join(res, "engine", "agent_api.py"),
        os.path.join(res, "engine", "mcp_server.py"),
        os.path.join(res, "engine", "ui", "index.html"),
        os.path.join(py, "python312.dll"),
        os.path.join(py, "Lib", "os.py"),
        os.path.join(site, "numpy", "__init__.py"),
        os.path.join(site, "onnxruntime", "__init__.py"),
        os.path.join(site, "tokenizers", "__init__.py"),
        os.path.join(site, "soundfile.py"),
        os.path.join(site, "webview", "__init__.py"),
        os.path.join(site, "pythonnet", "__init__.py"),
        os.path.join(site, "clr_loader", "__init__.py"),
        os.path.join(site, "proxy_tools", "__init__.py"),
        os.path.join(site, "certifi", "cacert.pem"),
        os.path.join(site, "imageio_ffmpeg", "__init__.py"),
    ]
    missing = [p for p in must_exist if not os.path.isfile(p)]
    if missing:
        raise RuntimeError("Windows bundle missing required files:\n  " + "\n  ".join(missing))
    ff_bins = glob.glob(os.path.join(site, "imageio_ffmpeg", "binaries", "ffmpeg*.exe"))
    if not ff_bins:
        raise RuntimeError("Bundled Windows ffmpeg*.exe missing inside imageio_ffmpeg/binaries/")
    log("verified PE32+ GUI exe (%d KB, sections=%s) + bundled %s" % (
        pe["bytes"] // 1024, ",".join(pe["sections"]), os.path.basename(ff_bins[0])
    ))


def pack_zip(src_folder, out_zip):
    """Create a clean, deterministic cross-platform .zip with top-level 'Search FX/' folder."""
    os.makedirs(os.path.dirname(os.path.abspath(out_zip)), exist_ok=True)
    tmp_zip = out_zip + ".part"
    if os.path.exists(tmp_zip):
        os.remove(tmp_zip)
    parent = os.path.dirname(os.path.abspath(src_folder))
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for dirpath, dirnames, filenames in os.walk(src_folder):
            dirnames.sort()
            filenames.sort()
            for fn in filenames:
                if fn == ".DS_Store" or fn.startswith("._"):
                    continue
                full = os.path.join(dirpath, fn)
                if os.path.islink(full):
                    continue
                arcname = os.path.relpath(full, parent).replace(os.sep, "/")
                zf.write(full, arcname)
    os.replace(tmp_zip, out_zip)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--python", required=True, help="python-build-standalone Windows x64 tarball")
    ap.add_argument("--wheels", required=True, help="folder of win_amd64 wheels and pure sdists")
    ap.add_argument("--launcher", required=True, help="compiled Search FX.exe")
    ap.add_argument("--pyc-python", default="", help="optional host Python 3.12 to precompile .pyc files")
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--zip-out", default="", help="optional release .zip output path")
    ap.add_argument("--ota-zip-out", default="", help="optional OTA .zip output path")
    a = ap.parse_args()

    version = open(os.path.join(ROOT, "VERSION"), "r", encoding="utf-8").read().strip()
    out_arch = os.path.join(a.out, "win_amd64")
    app_dir = os.path.join(out_arch, APP_NAME)
    if os.path.exists(app_dir):
        shutil.rmtree(app_dir)
    res = os.path.join(app_dir, "Resources")
    os.makedirs(res, exist_ok=True)

    log("extracting Windows CPython 3.12:", os.path.basename(a.python))
    with tarfile.open(a.python) as t:
        t.extractall(res, filter="tar")
    py = os.path.join(res, "python")
    prune_win(py)

    site = os.path.join(py, "Lib", "site-packages")
    os.makedirs(site, exist_ok=True)
    wheels = sorted(glob.glob(os.path.join(a.wheels, "*.whl")))
    sdists = sorted(glob.glob(os.path.join(a.wheels, "*.tar.gz")))
    log("installing packages: %d win_amd64 wheels, %d source-only" % (len(wheels), len(sdists)))
    for w in wheels:
        install_wheel(w, site)
    for s in sdists:
        install_sdist(s, site)
    trim_packages(site)

    log("copying app + engine + Windows launcher")
    os.makedirs(os.path.join(res, "app"), exist_ok=True)
    shutil.copy(os.path.join(ROOT, "app", "main.py"), os.path.join(res, "app", "main.py"))
    copy_tree(os.path.join(ROOT, "engine"), os.path.join(res, "engine"))
    shutil.copy(os.path.join(ROOT, "VERSION"), os.path.join(res, "VERSION"))
    ico_src = os.path.join(ROOT, "app", "SearchFX.ico")
    if os.path.isfile(ico_src):
        shutil.copy(ico_src, os.path.join(res, "SearchFX.ico"))
    for f in ("LICENSE", "LICENSE.txt", "STUDIO-LICENSE.txt", "THIRD-PARTY-NOTICES.txt"):
        p = os.path.join(ROOT, f)
        if os.path.exists(p):
            shutil.copy(p, os.path.join(res, f))

    shutil.copy(a.launcher, os.path.join(app_dir, "Search FX.exe"))
    with open(os.path.join(app_dir, "Read Me First (Windows).txt"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write(README_WINDOWS)
    with open(os.path.join(app_dir, "Create Desktop & Start Menu Shortcut.cmd"), "w", encoding="utf-8", newline="") as f:
        f.write(SHORTCUT_CMD)

    if a.pyc_python and os.path.isfile(a.pyc_python):
        log("precompiling CPython 3.12 .pyc bytecode for instant cold boot")
        pyc_env = os.environ.copy()
        for _k in ("PYTHONDONTWRITEBYTECODE", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONEXECUTABLE", "__PYVENV_LAUNCHER__"):
            pyc_env.pop(_k, None)
        pyc_env["PYTHONNOUSERSITE"] = "1"
        pyc_home = os.path.dirname(os.path.dirname(os.path.abspath(a.pyc_python)))
        if os.path.isdir(os.path.join(pyc_home, "lib", "python3.12", "encodings")):
            pyc_env["PYTHONHOME"] = pyc_home
        r = subprocess.run(
            [a.pyc_python, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
             os.path.join(py, "Lib"), os.path.join(res, "app"), os.path.join(res, "engine")],
            env=pyc_env, capture_output=True, text=True,
        )
        if r.returncode not in (0, 1) or not os.path.isdir(os.path.join(res, "engine", "__pycache__")):
            sys.exit("compileall failed: %s" % r.stderr[-2000:])

    verify_win_bundle(app_dir)
    size = sum(os.path.getsize(os.path.join(d, n)) for d, _, fs in os.walk(app_dir) for n in fs)
    log("built %s (%.1f MB unpacked, version %s)" % (app_dir, size / (1024 * 1024), version))

    if a.zip_out:
        log("packing Windows release archive:", a.zip_out)
        pack_zip(app_dir, a.zip_out)
        log("wrote %s (%.1f MB)" % (a.zip_out, os.path.getsize(a.zip_out) / (1024 * 1024)))
        if a.ota_zip_out and os.path.abspath(a.ota_zip_out) != os.path.abspath(a.zip_out):
            os.makedirs(os.path.dirname(os.path.abspath(a.ota_zip_out)), exist_ok=True)
            shutil.copy2(a.zip_out, a.ota_zip_out)
            log("wrote OTA archive %s" % a.ota_zip_out)
    elif a.ota_zip_out:
        pack_zip(app_dir, a.ota_zip_out)
        log("wrote OTA archive %s (%.1f MB)" % (a.ota_zip_out, os.path.getsize(a.ota_zip_out) / (1024 * 1024)))

    print(app_dir)


if __name__ == "__main__":
    main()
