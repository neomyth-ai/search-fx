#!/usr/bin/env python3
"""Make the Search FX disk image: the app next to a shortcut to Applications, compressed.

    python3 tools/make_dmg.py "dist/arm64/Search FX.app" "dist/Search FX 1.0.0.dmg"

On a Mac this is hdiutil (UDZO). On Linux it's mkfs.hfsplus (hfsprogs) plus the hfsplus and dmg tools from
libdmg-hfsplus (mozilla's fork, which keeps permissions and symlinks): give their paths with --hfsplus/--dmg or
have them on PATH. Either way the image holds an HFS+ volume called "Search FX".
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

VOLUME = "Search FX"
README = """Search FX
=========

INSTALL
1. Drag Search FX onto Applications.
2. Open Search FX from Applications.
3. Choose the folder your sounds are in. Add more folders, on any drive, any time.

IF IT WON'T OPEN THE FIRST TIME
Search FX isn't from the App Store, so macOS may stop the first open with "Not Opened".
Open System Settings > Privacy & Security, scroll down and click "Open Anyway". Once per Mac.

IF IT SAYS "COULD NOT INSTALL"
That box comes from an install helper app on your Mac (for example Vorssaint), not from macOS.
Copy the app by hand instead: in this window select Search FX and press Cmd+C, open your
Applications folder (Cmd+Shift+A in Finder) and press Cmd+V.

STILL STUCK? One Terminal line (Cmd+Space, type Terminal), with this window open:

ditto "/Volumes/Search FX/Search FX.app" "/Applications/Search FX.app" && xattr -cr "/Applications/Search FX.app" && open "/Applications/Search FX.app"

Everything stays on your Mac. Search FX reads your sounds and never moves or changes them.
Made by NeoMyth.AI.
"""


def run(cmd, quiet=True):
    r = subprocess.run(cmd, stdout=subprocess.PIPE if quiet else None, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        sys.exit("failed: %s\n%s" % (" ".join(cmd), (r.stderr or "")[-2000:]))
    return r.stdout


def tree_size(p):
    return sum(os.path.getsize(os.path.join(d, n)) for d, _, fs in os.walk(p) for n in fs
               if not os.path.islink(os.path.join(d, n)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app")
    ap.add_argument("dmg")
    ap.add_argument("--hfsplus", default=shutil.which("hfsplus") or "hfsplus")
    ap.add_argument("--dmgtool", default=shutil.which("dmg") or "dmg")
    a = ap.parse_args()
    app = os.path.abspath(a.app.rstrip("/"))
    out = os.path.abspath(a.dmg)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if os.path.exists(out):
        os.remove(out)
    tmp = tempfile.mkdtemp(prefix="sfx-dmg-")
    try:
        stage = os.path.join(tmp, VOLUME)
        os.makedirs(stage)
        shutil.copytree(app, os.path.join(stage, os.path.basename(app)), symlinks=True)
        os.symlink("/Applications", os.path.join(stage, "Applications"))
        with open(os.path.join(stage, "Read me first.txt"), "w") as f:
            f.write(README)
        if sys.platform == "darwin":
            run(["hdiutil", "create", "-volname", VOLUME, "-srcfolder", stage, "-ov", "-format", "ULFO", out])
        else:
            img = os.path.join(tmp, "volume.hfs")
            mb = int(tree_size(stage) * 1.12 / 1e6) + 24
            with open(img, "wb") as f:
                f.truncate(mb * 1024 * 1024)
            run(["mkfs.hfsplus", "-v", VOLUME, img])
            run([a.hfsplus, "--symlinks", "clone_link", img, "addall", stage])
            run([a.dmgtool, "build", img, out])
            # read it back: the volume lists the app, the shortcut and an executable launcher
            chk = os.path.join(tmp, "check.hfs")
            run([a.dmgtool, "extract", out, chk])
            top = run([a.hfsplus, chk, "ls", "/"])
            exe = run([a.hfsplus, chk, "ls", "/%s/Contents/MacOS" % os.path.basename(app)])
            if "Applications" not in top or os.path.basename(app) not in top or "100755" not in exe:
                sys.exit("the image doesn't read back as expected:\n%s\n%s" % (top, exe))
        print("%s (%.0f MB)" % (out, os.path.getsize(out) / 1e6))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
