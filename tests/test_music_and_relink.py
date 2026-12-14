"""Search FX: MUSIC + SFX folders, fast relink after reorganising, music/sfx/both classification,
mode-aware search and folder list, show-in fixes, layer order."""
import os as _os, sys as _sys, tempfile as _tempfile
_HERE = _os.path.dirname(_os.path.abspath(__file__))
REPO = _os.path.dirname(_HERE)                                   # the "Search FX" folder
SRC_ENGINE = _os.path.join(REPO, "engine")
MODELS = _os.path.join(_HERE, "fixtures", "models")
CONFIG = _os.path.join(REPO, "drive", "config.json")
_WORK = _os.path.realpath(_tempfile.mkdtemp(prefix="sfx-%s-" % _os.path.basename(__file__)[:-3]))

import subprocess, time, json, urllib.request, urllib.error, urllib.parse, os, sys, shutil, struct, re
import numpy as np, soundfile as sf

BASE = _WORK; ROOT = BASE + "/StudioDrive/NeoMyth Studios/Sound Effects"; APP = ROOT + "/_SFX Search"; ENG = APP + "/engine"
PORT = 8793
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


def mp3(p, f, dur):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    sr = 22050
    sf.write(p, (0.3 * np.sin(2 * np.pi * f * np.arange(int(sr * dur)) / sr)).astype(np.float32), sr)


def api(path, body=None):
    path = urllib.parse.quote(path, safe="/?=&")
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), method="POST" if body is not None else "GET",
                                 data=(json.dumps(body).encode() if body is not None else None))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        d = json.loads(e.read() or b"{}"); d["_code"] = e.code
        return d


def run(*args, env=None):
    e = dict(os.environ, **(env or {})); e.pop("SFX_LIBRARY", None) if not (env or {}).get("SFX_LIBRARY") else None
    return subprocess.run([sys.executable] + list(args), cwd=ENG, capture_output=True, text=True, env=e)


# ------------------------------------------------ the library before tidying into SFX and MUSIC: vendors at the top
for k in range(30):
    wav(ROOT + "/Sonnis/GDC 2024 - Game Audio Bundle/Pole Position - Aircraft/heli pass %02d.wav" % k, 180 + 13 * k)
for k in range(3):
    mp3(ROOT + "/New/uploader-door-creak-%d-%d.mp3" % (k, 100000 + k), 600 + 40 * k, 2)
mp3(ROOT + "/New/user-spiderman-meme-song-%d.mp3" % 123456, 440, 12)
for k in range(4):
    mp3(ROOT + "/100_free_royalty_background_music_tracks/Track %02d.mp3" % k, 220 + 30 * k, 25)
for k in range(3):
    mp3(ROOT + "/matrix-soundtrack-collection/CD1/%02d. Song.mp3" % k, 330 + 30 * k, 25)
os.makedirs(APP); shutil.copytree(SRC_ENGINE, ENG, ignore=shutil.ignore_patterns("__pycache__"))
shutil.copytree(MODELS, APP + "/models")
r = run("build_index.py", "all")
check("old layout: base index built", r.returncode == 0, r.stdout[-300:] if r.returncode else "")
base = [json.loads(l) for l in open(APP + "/index/base/files.jsonl")]
check("old layout: 41 sounds indexed", len(base) == 41, len(base))

# ------------------------------------------------ tidy up: MUSIC and SFX folders, like the screenshot
os.makedirs(ROOT + "/MUSIC"); os.makedirs(ROOT + "/SFX")
for d in ("100_free_royalty_background_music_tracks", "matrix-soundtrack-collection"):
    os.rename(ROOT + "/" + d, ROOT + "/MUSIC/" + d)
for d in ("Sonnis", "New"):
    os.rename(ROOT + "/" + d, ROOT + "/SFX/" + d)
lib = json.loads(run("-c", "import sfxlib as L, json; print(json.dumps(L.resolve_library()))").stdout.strip().splitlines()[-1])
check("library stays 'Sound Effects' (MUSIC sits next to SFX)", lib["root"] == ROOT, lib)

t0 = time.time()
r = run("build_index.py", "sync", env={"SFX_HOST": "EditMac1"})
secs = time.time() - t0
m = re.search(r"scan: (\d+) audio files, \d+ docs, (\d+) moved or renamed, (\d+) to read", r.stdout + r.stderr)
check("relink after the tidy-up reuses everything, reads nothing", m and m.group(2) == "41" and m.group(3) == "0", (m.groups() if m else (r.stdout + r.stderr)[-400:]))
fin = [json.loads(l[l.index("{"):]) for l in (r.stdout + r.stderr).splitlines() if '"stage": "finalize"' in l]
check("relink result: 41 moved, nothing added, removed or re-listened", fin and fin[-1].get("moved") == 41 and fin[-1].get("added") == 0 and fin[-1].get("removed") == 0,
      fin[-1] if fin else (r.stdout + r.stderr)[-300:])
print("     (relink took %.1fs)" % secs)

out = run("-c", """import sfxlib as L, json
ix = L.Index()
by = {r['rel']: r for r in ix.recs}
print(json.dumps({'n': len(ix.recs), 'with_audio': int(ix.has_audio.sum()),
  'types': {rel: [r['type'], r['type_how']] for rel, r in by.items()},
  'bundle': by['SFX/Sonnis/GDC 2024 - Game Audio Bundle/Pole Position - Aircraft/heli pass 00.wav'].get('bundle'),
  'collection': by['SFX/Sonnis/GDC 2024 - Game Audio Bundle/Pole Position - Aircraft/heli pass 00.wav'].get('collection'),
  'kinds': ix.stats()['kinds']}))""").stdout.strip().splitlines()[-1]
d = json.loads(out)
check("all 41 still have their listening data", d["n"] == 41 and d["with_audio"] == 41, (d["n"], d["with_audio"]))
check("metadata looks through the SFX folder (bundle = GDC 2024, collection = Sonnis)", d["bundle"] == "GDC 2024 - Game Audio Bundle" and d["collection"] == "Sonnis", (d["bundle"], d["collection"]))
types = d["types"]
check("everything in MUSIC is music", all(v == ["music", "folder"] for k, v in types.items() if k.startswith("MUSIC/")), {k: v for k, v in types.items() if k.startswith("MUSIC/")})
check("a meme song inside SFX shows in both", types["SFX/New/user-spiderman-meme-song-123456.mp3"] == ["both", "name"], types["SFX/New/user-spiderman-meme-song-123456.mp3"])
check("ordinary effects stay sound effects", all(v[0] == "sfx" for k, v in types.items() if "/Pole Position" in k or "door-creak" in k))
check("counts per mode: 34 SFX, 8 music", d["kinds"] == {"sfx": 34, "music": 8}, d["kinds"])

# ------------------------------------------------ by ear: steer the prompts so we know what the model 'hears'
long_path = ROOT + "/Loose/ambient piece.wav"; wav(long_path, 300, dur=95, sr=8000)
long_sfx = ROOT + "/SFX/Sonnis/Drones/drone 01.wav"; wav(long_sfx, 120, dur=95, sr=8000)
short_sfx = ROOT + "/SFX/Sonnis/Drones/drone hit.wav"; wav(short_sfx, 125, dur=5, sr=8000)
r = run("build_index.py", "sync", env={"SFX_HOST": "EditMac1"})
out = run("-c", """import sfxlib as L, json, numpy as np
ix = L.Index()
idx = {r['rel']: i for i, r in enumerate(ix.recs)}
hot = [idx['Loose/ambient piece.wav'], idx['SFX/Sonnis/Drones/drone 01.wav'], idx['SFX/Sonnis/Drones/drone hit.wav']]
A = ix.A
mus = A[hot].mean(0); mus /= np.linalg.norm(mus)
others = np.delete(A, hot, axis=0).mean(0); others -= mus * (others @ mus); others /= np.linalg.norm(others)
P = L._prompt_vectors(ix.clap)
P['music'] = np.stack([mus]); P['sfx'] = np.stack([others])
ix.classify()
g = lambda rel: [ix.recs[idx[rel]]['type'], ix.recs[idx[rel]]['type_how']]
print(json.dumps({'loose': g('Loose/ambient piece.wav'), 'drone': g('SFX/Sonnis/Drones/drone 01.wav'), 'hit': g('SFX/Sonnis/Drones/drone hit.wav'),
                  'mus': ix.recs[idx['Loose/ambient piece.wav']].get('mus')}))""").stdout.strip().splitlines()[-1]
d = json.loads(out)
check("long musical file outside SFX folders: music only, by ear", d["loose"][:2] == ["music", "ear"], d["loose"])
check("long musical drone inside SFX: both (stays findable in SFX)", d["drone"][:2] == ["both", "ear"], d["drone"])
check("short musical hit inside SFX: stays a sound effect", d["hit"][:2] == ["sfx", "auto"], d["hit"])
check("music gets 'sounds like' words", bool(d["mus"]), d["mus"])

# ------------------------------------------------ the app: modes, folder list, show-in fixes
env = dict(os.environ, SFX_PORT=str(PORT), SFX_CHECK_EVERY="2", SFX_FIRST_GAP="2", SFX_HOST="EditMac1"); env.pop("SFX_LIBRARY", None)
srv = subprocess.Popen([sys.executable, "server.py", "--no-browser"], cwd=ENG, env=env, stdout=open("/tmp/t11srv.log", "w"), stderr=subprocess.STDOUT)
try:
    for _ in range(100):
        try:
            s = api("/api/status"); break
        except Exception:
            time.sleep(0.3)
    check("status counts both modes", s.get("kinds") and s["kinds"]["sfx"] + s["kinds"]["music"] >= s["files"], (s.get("kinds"), s["files"]))
    mus = api("/api/search?q=track&mode=music")["results"]
    check("music mode returns only music", mus and all(h["type"] in ("music", "both") for h in mus), [(h["name"], h["type"]) for h in mus][:5])
    sfx = api("/api/search?q=track&mode=sfx")["results"]
    check("sfx mode never returns music-only tracks", all(h["type"] != "music" for h in sfx), [(h["name"], h["type"]) for h in sfx][:5])
    meme = api("/api/search?q=spiderman&mode=music")["results"]
    check("the meme song from the SFX folder is in music mode", any("spiderman" in h["name"] for h in meme), [h["name"] for h in meme][:3])
    meme = api("/api/search?q=spiderman&mode=sfx")["results"]
    check("... and still in sfx mode", any("spiderman" in h["name"] for h in meme), [h["name"] for h in meme][:3])
    fs = api("/api/facets?mode=sfx")["folders"]; fm = api("/api/facets?mode=music")["folders"]
    check("sfx folder list starts at the vendors (SFX folder looked through)", [f["name"] for f in fs] == ["Loose", "New", "Sonnis"] and fs[1]["path"] == "SFX/New", [(f["name"], f["path"]) for f in fs])
    check("music folder list: the music collections plus music found in SFX", {f["name"] for f in fm} >= {"100_free_royalty_background_music_tracks", "matrix-soundtrack-collection", "New"}, [(f["name"], f["n"]) for f in fm])
    door = [h for h in api("/api/search?q=door creak&mode=sfx")["results"] if "door-creak" in h["path"]][0]
    d = api("/api/kind", {"i": door["i"], "kind": "music"})
    check("Show in Music moves a sound effect to music", d.get("ok") and d["type"] == "music" and d["type_how"] == "set", d)
    in_music = any(h["i"] == door["i"] for h in api("/api/search?q=door creak&mode=music")["results"])
    in_sfx = any(h["i"] == door["i"] for h in api("/api/search?q=door creak&mode=sfx")["results"])
    check("... it now shows in music, not in sfx", in_music and not in_sfx, (in_music, in_sfx))
    notes = [json.loads(l) for l in open(APP + "/index/hosts/EditMac1/notes.jsonl")]
    check("the fix is saved for the team (notes)", notes and notes[-1]["kind"] == "music" and notes[-1]["fp"], notes[-1:])
    rel = notes[-1]["rel"]
    out = run("-c", "import sfxlib as L\nix = L.Index()\nprint([r['type'] + '/' + r['type_how'] for r in ix.recs if r['rel'] == %r][0])" % rel).stdout.strip().splitlines()[-1]
    check("the fix survives a reload (fresh index)", out == "music/set", out)
    d = api("/api/kind", {"i": door["i"], "kind": "auto"})
    check("Automatic puts it back", d.get("ok") and d["type"] == "sfx", d)
    res = api("/api/search?q=track&mode=music")["results"]
    check("no vocals guess on results (dropped: unreliable)", res and all("vox" not in h for h in res))
finally:
    srv.terminate(); srv.wait()

# ------------------------------------------------ order of layers: a tag doesn't jump ahead of a newer update
r = run("-c", """import sfxlib as L, os, json, time
idx = L.index_dir(); h = os.path.join(idx, 'hosts')
os.makedirs(os.path.join(h, 'OtherMac'), exist_ok=True)
L.write_jsonl(os.path.join(h, 'OtherMac', 'files.jsonl'), [])
L.write_json(os.path.join(h, 'OtherMac', 'state.json'), {'updated_at': time.time(), 'synced_at': time.time(), 'host': 'OtherMac'})
time.sleep(0.05)
st = L.read_json(os.path.join(h, 'EditMac1', 'state.json')); st['updated_at'] = time.time() + 5; L.write_json(os.path.join(h, 'EditMac1', 'state.json'), st)
print(json.dumps([os.path.basename(d) for d in L.layer_dirs()]))""")
order = json.loads(r.stdout.strip().splitlines()[-1])
check("a newer full update stays last even after another Mac tags something", order[-1] == "OtherMac", order)

r = run("sfx.py", "search", "track", "--mode", "music", "--json")
try:
    rows = json.loads(r.stdout)
except Exception:
    rows = []
check("CLI: --mode music", rows and all(x["type"] in ("music", "both") for x in rows), r.stderr[-200:])
print("ALL PASS" if ok else "SOME FAILED")
