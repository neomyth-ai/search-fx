#!/usr/bin/env python3
"""Build Search FX.app: the engine, a standalone Python and the Mac packages in one bundle.

Runs on a Mac or on Linux (a cross-build: nothing here needs macOS). Inputs:

    --python    python-build-standalone 'install_only' tarball for the target Mac
                (cpython-3.12.*-aarch64-apple-darwin-install_only_stripped.tar.gz, or x86_64-apple-darwin)
    --wheels    folder of wheels for that Mac (tools/fetch_mac_parts.sh fills it) and sdists of pure packages
    --launcher  the compiled app/launcher/launcher.c for that Mac
    --pyc-python  a Python 3.12 that runs here, to precompile everything (on a Mac: the bundle's own works)

    python3 tools/build_app.py --arch arm64 --python ... --wheels ... --launcher ... --pyc-python ... --out dist

Bundle layout:
    Search FX.app/Contents/
      Info.plist, PkgInfo
      MacOS/Search FX            the launcher: loads Resources/python into this process, runs app/main.py
      Resources/python/          CPython 3.12 (stdlib trimmed) + site-packages (numpy, onnxruntime, pywebview...)
      Resources/app/main.py      the app
      Resources/engine/          the Search FX engine and its web UI
      Resources/SearchFX.icns, Resources/VERSION
Everything is compiled to .pyc (unchecked-hash) at build time: the app never writes inside itself, so its
signature stays intact.
"""
import argparse
import glob
import os
import plistlib
import shutil
import subprocess
import sys
import tarfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # the "Search FX" folder of the repo
APP_NAME = "Search FX"
TEST_APP_NAME = "Search FX Test"
BUNDLE_ID = "ai.neomyth.searchfx"
TEST_BUNDLE_ID = "ai.neomyth.searchfx.test"
MIN_MACOS = "13.0"   # onnxruntime 1.23 needs macOS 13

# trimmed from the standalone Python: things a GUI app never uses (Tk, IDLE, tests, build files)
PRUNE = ["bin", "include", "share", "lib/pkgconfig", "lib/itcl*", "lib/tcl*", "lib/tk*", "lib/libtcl*",
         "lib/libtk*", "lib/thread*", "lib/libpython3.12.a", "lib/libpython3.so",
         "lib/python3.12/config-3.12-*", "lib/python3.12/test", "lib/python3.12/idlelib",
         "lib/python3.12/tkinter", "lib/python3.12/turtledemo", "lib/python3.12/turtle.py",
         "lib/python3.12/ensurepip", "lib/python3.12/lib2to3", "lib/python3.12/pydoc_data",
         "lib/python3.12/__phello__", "lib/python3.12/lib-dynload/_tkinter*", "lib/python3.12/site-packages/*"]
ENGINE_SKIP = {"__pycache__", "mac_env.sh"}


def log(*a):
    print("[build]", *a, flush=True)


def prune(py):
    for pat in PRUNE:
        for p in glob.glob(os.path.join(py, pat)):
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.remove(p)


def install_wheel(whl, site):
    """A wheel is a zip: its files go into site-packages, and so does <name>.data/purelib|platlib."""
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
                    continue                     # scripts, headers, data: not needed in the app
            dest = os.path.join(site, *name.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            mode = (info.external_attr >> 16) & 0o777
            os.chmod(dest, mode if mode else 0o644)


def install_sdist(sdist, site):
    """Pure-Python packages published only as source (proxy_tools): copy their package folder."""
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
    """Test suites and developer tools that ship inside the packages: never imported by the app."""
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


def thin_macho_slices(app_dir, target_arch):
    """Strip unused architecture slices (e.g. x86_64 slices inside universal2 PyObjC .so files on arm64 builds)
    so the Apple Silicon app contains 100% pure arm64 code (0 Intel code anywhere in the bundle) and vice versa."""
    if target_arch not in ("arm64", "x86_64"):
        return
    lipo = shutil.which("lipo")
    if not lipo:
        return
    thinned = 0
    for root, _, files in os.walk(app_dir):
        for fn in files:
            p = os.path.join(root, fn)
            if os.path.islink(p):
                continue
            try:
                with open(p, "rb") as f:
                    magic = f.read(4)
            except OSError:
                continue
            # Fat / Universal Mach-O magic (big-endian or little-endian)
            if magic in (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
                r = subprocess.run([lipo, "-archs", p], capture_output=True, text=True)
                archs = r.stdout.strip().split()
                if target_arch in archs and len(archs) > 1:
                    tmp = p + ".thin"
                    rt = subprocess.run([lipo, "-thin", target_arch, p, "-output", tmp], capture_output=True, text=True)
                    if rt.returncode == 0 and os.path.isfile(tmp):
                        st_mode = os.stat(p).st_mode
                        os.replace(tmp, p)
                        os.chmod(p, st_mode)
                        thinned += 1
                    elif os.path.exists(tmp):
                        os.remove(tmp)
    if thinned:
        log("thinned %d universal binaries to pure %s" % (thinned, target_arch))


def info_plist(version, build, arch="arm64", channel="prod"):
    is_test = (channel == "test")
    disp_name = TEST_APP_NAME if is_test else APP_NAME
    bid = TEST_BUNDLE_ID if is_test else BUNDLE_ID
    icon_name = "SearchFXTest" if is_test else "SearchFX"
    usage = "%s reads the sound library folders you add, to make them searchable. It never changes them." % disp_name
    pl = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": disp_name,
        "CFBundleExecutable": APP_NAME,
        "CFBundleIconFile": icon_name,
        "CFBundleIdentifier": bid,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": disp_name,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": build,
        "LSApplicationCategoryType": "public.app-category.music",
        "LSMinimumSystemVersion": MIN_MACOS,
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,
        "NSHumanReadableCopyright": "© 2026 NeoMyth.AI",
        "NSDesktopFolderUsageDescription": usage,
        "NSDocumentsFolderUsageDescription": usage,
        "NSDownloadsFolderUsageDescription": usage,
        "NSRemovableVolumesUsageDescription": usage,
        "NSNetworkVolumesUsageDescription": usage,
        "NSMicrophoneUsageDescription": "%s uses your microphone only when you click Record VO in SearchFX Studio to record a scratch voice-over onto the timeline." % disp_name,
        "NSAppleEventsUsageDescription": "%s connects with Premiere Pro, DaVinci Resolve, and Finder so you can send spotted sound effects and timelines in one click." % disp_name,
        # the window shows the app's own engine on http://127.0.0.1 (this Mac only)
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }
    if arch == "arm64":
        pl["LSArchitecturePriority"] = ["arm64"]
        pl["LSRequiresNativeExecution"] = True
    elif arch == "x86_64":
        pl["LSArchitecturePriority"] = ["x86_64"]
    return pl


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--arch", required=True, help="arm64, x86_64 (or linux, for the test twin)")
    ap.add_argument("--python", required=True)
    ap.add_argument("--wheels", required=True)
    ap.add_argument("--launcher", required=True)
    ap.add_argument("--pyc-python", required=True)
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--channel", choices=("prod", "test"), default="prod", help="prod (Search FX.app) or test (Search FX Test.app)")
    ap.add_argument("--model", help="optional: a CLAP model folder to build in (750 MB; normally downloaded)")
    a = ap.parse_args()

    is_test = (a.channel == "test")
    bundle_title = TEST_APP_NAME if is_test else APP_NAME
    version = open(os.path.join(ROOT, "VERSION")).read().strip()
    build = os.environ.get("SFX_BUILD") or version
    out_dir = os.path.join(a.out, a.arch)
    app = os.path.join(out_dir, bundle_title + ".app")
    if os.path.exists(app):
        shutil.rmtree(app)
    contents = os.path.join(app, "Contents")
    res = os.path.join(contents, "Resources")
    os.makedirs(os.path.join(contents, "MacOS"))
    os.makedirs(res)

    log("Python:", os.path.basename(a.python))
    with tarfile.open(a.python) as t:
        t.extractall(res, filter="tar")          # gives Resources/python
    py = os.path.join(res, "python")
    prune(py)
    site = os.path.join(py, "lib", "python3.12", "site-packages")
    os.makedirs(site, exist_ok=True)
    wheels = sorted(glob.glob(os.path.join(a.wheels, "*.whl")))
    sdists = sorted(glob.glob(os.path.join(a.wheels, "*.tar.gz")))
    log("packages: %d wheels, %d source-only" % (len(wheels), len(sdists)))
    for w in wheels:
        install_wheel(w, site)
    for s in sdists:
        install_sdist(s, site)
    trim_packages(site)

    log("app + engine")
    os.makedirs(os.path.join(res, "app"))
    shutil.copy(os.path.join(ROOT, "app", "main.py"), os.path.join(res, "app", "main.py"))
    copy_tree(os.path.join(ROOT, "engine"), os.path.join(res, "engine"))
    shutil.copy(os.path.join(ROOT, "VERSION"), os.path.join(res, "VERSION"))
    with open(os.path.join(res, "CHANNEL"), "w", encoding="utf-8") as cf:
        cf.write(a.channel + "\n")
    icon_file = "SearchFXTest.icns" if (is_test and os.path.isfile(os.path.join(ROOT, "app", "SearchFXTest.icns"))) else "SearchFX.icns"
    dest_icon = "SearchFXTest.icns" if is_test else "SearchFX.icns"
    shutil.copy(os.path.join(ROOT, "app", icon_file), os.path.join(res, dest_icon))
    for f in ("LICENSE", "LICENSE.txt", "STUDIO-LICENSE.txt", "THIRD-PARTY-NOTICES.txt"):
        p = os.path.join(ROOT, f)
        if os.path.exists(p):
            shutil.copy(p, os.path.join(res, f))
    if a.model:
        log("building in the listening model from", a.model)
        shutil.copytree(a.model, os.path.join(res, "models", "clap"),
                        ignore=lambda d, n: [x for x in n if x.endswith((".part", ".DS_Store"))])

    exe = os.path.join(contents, "MacOS", APP_NAME)
    shutil.copy(a.launcher, exe)
    os.chmod(exe, 0o755)
    thin_macho_slices(app, a.arch)
    with open(os.path.join(contents, "Info.plist"), "wb") as f:
        plistlib.dump(info_plist(version, build, arch=a.arch, channel=a.channel), f)
    with open(os.path.join(contents, "PkgInfo"), "w") as f:
        f.write("APPL????")

    log("precompiling")
    pyc_env = os.environ.copy()
    for _k in ("PYTHONDONTWRITEBYTECODE", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONEXECUTABLE", "__PYVENV_LAUNCHER__"):
        pyc_env.pop(_k, None)
    pyc_env["PYTHONNOUSERSITE"] = "1"
    pyc_home = os.path.dirname(os.path.dirname(os.path.abspath(a.pyc_python)))
    if os.path.isdir(os.path.join(pyc_home, "lib", "python3.12", "encodings")):
        pyc_env["PYTHONHOME"] = pyc_home
    r = subprocess.run([a.pyc_python, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                        os.path.join(py, "lib", "python3.12"), os.path.join(res, "app"), os.path.join(res, "engine")],
                       env=pyc_env, capture_output=True, text=True)
    if r.returncode not in (0, 1) or not os.path.isdir(os.path.join(res, "engine", "__pycache__")):
        sys.exit("compileall failed: %s" % r.stderr[-2000:])

    # plain, readable permissions; executables stay executable
    for d, dirs, files in os.walk(app):
        for n in dirs:
            os.chmod(os.path.join(d, n), 0o755)
        for n in files:
            p = os.path.join(d, n)
            if os.path.islink(p):
                continue
            m = os.stat(p).st_mode
            os.chmod(p, 0o755 if (m & 0o111) else 0o644)
    size = sum(os.path.getsize(os.path.join(d, n)) for d, _, fs in os.walk(app) for n in fs
               if not os.path.islink(os.path.join(d, n)))
    log("built %s (%.0f MB, version %s)" % (app, size / 1e6, version))
    print(app)


if __name__ == "__main__":
    main()
