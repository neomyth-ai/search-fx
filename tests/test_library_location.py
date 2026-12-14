"""Search FX: the library can live anywhere. Direct parent layout vs sibling folder layout
(Sound Effects/_SFX Search next to Sound Effects/SFX Library), saved choices, missing drives, display paths."""
import os as _os, sys as _sys, tempfile as _tempfile
_HERE = _os.path.dirname(_os.path.abspath(__file__))
REPO = _os.path.dirname(_HERE)                                   # the "Search FX" folder
SRC_ENGINE = _os.path.join(REPO, "engine")
MODELS = _os.path.join(_HERE, "fixtures", "models")
CONFIG = _os.path.join(REPO, "drive", "config.json")
_WORK = _os.path.realpath(_tempfile.mkdtemp(prefix="sfx-%s-" % _os.path.basename(__file__)[:-3]))

import subprocess, time, json, urllib.request, urllib.error, os, sys, shutil, struct
import numpy as np, soundfile as sf

BASE = _WORK
VAL = BASE + "/StudioDrive/NeoMyth Studios/Sound Effects"; VAPP = VAL + "/_SFX Search"
ASH = BASE + "/BackupDrive - 4TB/NeoMyth Studios/Sound Effects"; AAPP = ASH + "/_SFX Search"; ALIB = ASH + "/SFX Library"
PORT = 8797
shutil.rmtree(BASE, ignore_errors=True)
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, extra if extra != "" else "")


def wav(p, f, dur=1.5, sr=48000):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    x = (np.sin(2 * np.pi * f * np.arange(int(sr * dur)) / sr) * 12000).astype('<i2').tobytes()
    fmt = struct.pack('<HHIIHH', 1, 1, sr, sr * 2, 2, 16)
    ch = b'fmt ' + struct.pack('<I', 16) + fmt + b'data' + struct.pack('<I', len(x)) + x
    open(p, 'wb').write(b'RIFF' + struct.pack('<I', 4 + len(ch)) + b'WAVE' + ch)


def make_app(app, with_index_from=None):
    os.makedirs(app, exist_ok=True)
    shutil.copytree(SRC_ENGINE, app + "/engine", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(MODELS, app + "/models")
    if with_index_from:
        shutil.copytree(with_index_from + "/index", app + "/index")


def py(app, code, env=None):
    r = subprocess.run([sys.executable, "-c", "import sfxlib as L\n" + code], cwd=app + "/engine",
                       capture_output=True, text=True, env=dict(os.environ, **(env or {})))
    return (r.stdout + r.stderr).strip()


def resolve(app, env=None):
    return json.loads(py(app, "import json; print(json.dumps(L.resolve_library()))", env).splitlines()[-1])


def api(path, body=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), method="POST" if body is not None else "GET",
                                 data=(json.dumps(body).encode() if body is not None else None))
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        d = json.loads(e.read() or b"{}"); d["_code"] = e.code
        return d


def start(app):
    env = dict(os.environ, SFX_PORT=str(PORT), SFX_CHECK_EVERY="2", SFX_FIRST_GAP="2")
    env.pop("SFX_LIBRARY", None)
    p = subprocess.Popen([sys.executable, "server.py", "--no-browser"], cwd=app + "/engine", env=env,
                         stdout=open("/tmp/t10srv.log", "a"), stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            api("/api/status"); return p
        except Exception:
            time.sleep(0.3)
    return p


def wait_idle(limit=60):
    t0 = time.time()
    while time.time() - t0 < limit:
        s = api("/api/status")
        ch = s.get("changes") or {}
        if not s["sync"]["running"] and ch and not ch.get("pending"):
            return s
        time.sleep(0.5)
    return api("/api/status")


# ---------------------------------------------------------------- the original library (direct parent layout)
for k in range(30):  # big enough that a wholesale mismatch trips the unplugged-drive guard (>20 files and >20%)
    wav(VAL + "/Sonnis/GDC 2024 - Game Audio Bundle/Pole Position - Aircraft/heli pass %02d.wav" % k, 180 + 13 * k)
for k in range(3):
    wav(VAL + "/New/Vendor - Doors/door creak %02d.wav" % k, 600 + 40 * k)
make_app(VAPP)
r = subprocess.run([sys.executable, "build_index.py", "all"], cwd=VAPP + "/engine", capture_output=True, text=True)
check("Direct layout: base index built", r.returncode == 0, r.stdout[-200:] if r.returncode else "")
lib = resolve(VAPP)
check("Direct layout: library is the folder that holds _SFX Search", lib["root"] == VAL and lib["how"] == "auto", lib)

# ---------------------------------------------------------------- the sibling copy: _SFX Search beside SFX Library
shutil.copytree(VAL + "/Sonnis", ALIB + "/Sonnis")
shutil.copytree(VAL + "/New", ALIB + "/New")
for k in range(2):
    wav(ALIB + "/Extra Vendor - Whooshes/whoosh %02d.wav" % k, 900 + 50 * k)
make_app(AAPP, with_index_from=VAPP)
lib = resolve(AAPP)
check("Sibling copy: finds SFX Library by matching the index", lib["root"] == ALIB and lib["how"] == "auto", lib)
lib = resolve(AAPP, env={"SFX_LIBRARY": VAL})
check("SFX_LIBRARY overrides everything", lib["root"] == VAL and lib["how"] == "env", lib)

srv = start(AAPP)
try:
    s = api("/api/status")
    check("app shows SFX Library as the library", s["library_root"] == ALIB and s["library"]["how"] == "auto", (s["library_root"], s["library"]))
    check("every indexed path resolves (no relink needed)", s["paths_ok"] == 1.0, s["paths_ok"])
    s = wait_idle()
    check("the 2 sounds only on this drive are added and listened to", s["files"] == 35 and s["with_audio"] == 35, (s["files"], s["with_audio"]))
    top = [f["name"] for f in api("/api/facets")["folders"]]
    check("folder filter shows the vendors, not 'SFX Library'", top == ["Extra Vendor - Whooshes", "New", "Sonnis"], top)
    res = api("/api/search?q=whoosh")["results"]
    check("search returns real paths inside SFX Library", res and res[0]["path"].startswith(ALIB + "/Extra Vendor"), res[0]["path"] if res else None)

    # choose the parent on purpose: nothing matches, so it waits for a confirmation instead of re-indexing
    d = api("/api/library", {"path": ASH})
    saved = json.load(open(AAPP + "/library.json"))
    check("Change folder saves the choice relative to _SFX Search", d.get("ok") and saved["path"] == "..", saved)
    time.sleep(6)
    s = api("/api/status"); ch = s.get("changes") or {}
    check("a folder that doesn't match is held for a confirmation", s["library_root"] == ASH and s["paths_ok"] < 0.5 and ch.get("needs_ok") and s["files"] == 35,
          (s["library_root"], s["paths_ok"], ch.get("needs_ok"), s["files"]))

    d = api("/api/library", {"path": ALIB})
    saved = json.load(open(AAPP + "/library.json"))
    s = wait_idle()
    check("picking SFX Library saves '../SFX Library' and everything lines up", saved["path"] == "../SFX Library" and s["paths_ok"] == 1.0 and s["library"]["how"] == "saved" and s["files"] == 35,
          (saved, s["paths_ok"], s["library"]))

    if sys.platform == "darwin":
        check("folder picker is available on a Mac", api("/api/status")["library"]["can_choose"] is True)
    else:
        d = api("/api/library", {"choose": True})
        check("folder picker reports it can't open off a Mac (the page then asks for a path)", d.get("ok") is False and d.get("can_choose") is False, d)
    d = api("/api/library", {"path": AAPP + "/engine"})
    check("refuses the app's own folder", d.get("_code") == 400, d)
    d = api("/api/library", {"path": BASE + "/does not exist"})
    check("refuses a folder that isn't there", d.get("_code") == 400 and "isn't there" in d.get("error", ""), d)

    d = api("/api/library", {"auto": True})
    s = api("/api/status")
    check("Find automatically goes back to recognising SFX Library", s["library"]["how"] == "auto" and s["library_root"] == ALIB, s["library"])
finally:
    srv.terminate(); srv.wait()

# ---------------------------------------------------------------- the chosen folder's drive isn't connected
json.dump({"path": "../SFX Library on another drive"}, open(AAPP + "/library.json", "w"))
srv = start(AAPP)
try:
    s = api("/api/status"); time.sleep(5); s = api("/api/status"); ch = s.get("changes") or {}
    check("missing chosen folder: says so, keeps the index, indexes nothing else",
          s["library"]["missing"] and s["files"] == 35 and not ch.get("ok") and not s["sync"]["started"], (s["library"], s["files"], ch))
    shutil.copytree(ALIB, ASH + "/SFX Library on another drive")
    time.sleep(7)
    s = wait_idle()
    check("when the folder appears, the app switches to it by itself", not s["library"]["missing"] and s["library_root"].endswith("on another drive") and s["paths_ok"] == 1.0,
          (s["library"], s["paths_ok"]))
finally:
    srv.terminate(); srv.wait()
json.dump({"path": "../SFX Library"}, open(AAPP + "/library.json", "w"))

# ---------------------------------------------------------------- fresh install beside SFX Library (no index yet)
FR = BASE + "/Fresh/Sound Effects"; FAPP = FR + "/_SFX Search"
shutil.copytree(ALIB, FR + "/SFX Library")
make_app(FAPP)
lib = resolve(FAPP)
check("fresh install with no index starts from the folder that holds it (safe: nothing is missed)", lib["root"] == FR, lib)
out = py(FAPP, "import json; print(json.dumps(L.save_library('../SFX Library')))")
check("save_library takes a path relative to _SFX Search", json.load(open(FAPP + "/library.json"))["path"] == "../SFX Library", out[-200:])
r = subprocess.run([sys.executable, "build_index.py", "sync"], cwd=FAPP + "/engine", capture_output=True, text=True)
rels = [json.loads(l)["rel"] for l in open([os.path.join(dp, f) for dp, _, fs in os.walk(FAPP + "/index") for f in fs if f == "files.jsonl"][0])]
check("after choosing SFX Library, the index is relative to it", r.returncode == 0 and rels and all(not x.startswith("SFX Library/") for x in rels) and len(rels) == 35,
      (r.returncode, rels[:2], len(rels)))

# ---------------------------------------------------------------- paths printed from a non-Mac sandbox
MAC_APP = "/Volumes/BackupDrive - 4TB/NeoMyth Studios/Sound Effects/_SFX Search"
json.dump({"app_dir": MAC_APP, "library_root": MAC_APP.rsplit("/", 1)[0] + "/SFX Library", "host": "EditMac-2"}, open(AAPP + "/index/where.json", "w"))
r = subprocess.run([sys.executable, "sfx.py", "search", "whoosh", "--json", "--top", "2"], cwd=AAPP + "/engine", capture_output=True, text=True)
try:
    paths = [h["path"] for h in json.loads(r.stdout)]
except Exception:
    paths = [r.stdout[-300:], r.stderr[-300:]]
want_finder_root = ALIB if sys.platform == "darwin" else "/Volumes/BackupDrive - 4TB/NeoMyth Studios/Sound Effects/SFX Library"
check("CLI prints Finder paths for this Mac (or the recorded Mac off macOS)", paths and all(p.startswith(want_finder_root + "/") for p in paths), paths[:1])
dr = py(AAPP, "import sys; sys.platform = 'linux'; print(L.display_root())")
check("display root maps through _SFX Search off macOS", dr == "/Volumes/BackupDrive - 4TB/NeoMyth Studios/Sound Effects/SFX Library", dr)
alias_link = BASE + "/alias-to-ash"
os.symlink(ASH, alias_link)
py(AAPP, "L.save_library(%r)" % (alias_link + "/SFX Library"))
check("save_library through a symlink still saves a clean relative path", json.load(open(AAPP + "/library.json"))["path"] == "../SFX Library", json.load(open(AAPP + "/library.json")))
print("ALL PASS" if ok else "SOME FAILED")
