import os as _os, sys as _sys, tempfile as _tempfile
_HERE = _os.path.dirname(_os.path.abspath(__file__))
REPO = _os.path.dirname(_HERE)                                   # the "Search FX" folder
SRC_ENGINE = _os.path.join(REPO, "engine")
MODELS = _os.path.join(_HERE, "fixtures", "models")
CONFIG = _os.path.join(REPO, "drive", "config.json")
_WORK = _tempfile.mkdtemp(prefix="sfx-%s-" % _os.path.basename(__file__)[:-3])
import subprocess, time, json, urllib.request, os, sys, shutil, struct, numpy as np, soundfile as sf
BASE = _WORK; ROOT = BASE + "/Sound Effects"; APP = ROOT + "/_SFX Search"; ENG = APP + "/engine"; PORT = 8794
shutil.rmtree(BASE, ignore_errors=True); os.makedirs(ROOT + "/Sonnis/Pack A")
def wav(p, f, dur=1.5, sr=48000):
    x = (np.sin(2*np.pi*f*np.arange(int(sr*dur))/sr)*12000).astype('<i2').tobytes()
    fmt = struct.pack('<HHIIHH', 1, 1, sr, sr*2, 2, 16); ch = b'fmt ' + struct.pack('<I', 16) + fmt + b'data' + struct.pack('<I', len(x)) + x
    open(p, 'wb').write(b'RIFF' + struct.pack('<I', 4 + len(ch)) + b'WAVE' + ch)
for k in range(30): wav(ROOT + "/Sonnis/Pack A/metal hit %02d.wav" % k, 200 + 30*k)
os.makedirs(APP); shutil.copytree(SRC_ENGINE, ENG); shutil.copy(CONFIG, APP)
shutil.copytree(MODELS, APP + "/models")
for f in ("calibration.json",):
    try: os.remove(APP + "/models/clap/" + f)
    except OSError: pass
subprocess.run([sys.executable, "build_index.py", "all"], cwd=ENG, capture_output=True)
def api(path, body=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), data=(json.dumps(body).encode() if body is not None else None), method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=10) as r: return json.loads(r.read())
def wait_sync(after, limit=40):
    t0 = time.time()
    while time.time() - t0 < limit:
        sy = api("/api/status")["sync"]
        if sy["started"] and sy["started"] > after and sy["finished"] and not sy["running"]: return sy
        time.sleep(0.4)
    return None
env = dict(os.environ, SFX_PORT=str(PORT), SFX_CHECK_EVERY="2", SFX_FIRST_GAP="2")
srv = subprocess.Popen([sys.executable, "server.py", "--no-browser"], cwd=ENG, env=env, stdout=open("/tmp/t6srv.log", "w"), stderr=subprocess.STDOUT)
ok = True
def check(name, cond, extra=""):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name, extra)
try:
    for _ in range(60):
        try: s = api("/api/status"); break
        except Exception: time.sleep(0.3)
    check("starts with 30 sounds", s["files"] == 30, s["files"])
    # 1. new vendor folder of MP3s
    t = time.time(); os.makedirs(ROOT + "/New")
    for i, f in enumerate((300, 500, 900)):
        sf.write(ROOT + "/New/uploader_x-thing-%d-%d.mp3" % (i, 100000 + i), (0.3*np.sin(2*np.pi*f*np.arange(44100)/44100)).astype(np.float32), 44100)
    sy = wait_sync(t); r = (sy or {}).get("result") or {}
    check("new folder picked up automatically", sy and r.get("added") == 3 and r.get("listened") == 3, r)
    fol = api("/api/facets")["folders"]; check("folder list shows New", any(f["name"] == "New" and f["n"] == 3 for f in fol), [(f["name"], f["n"]) for f in fol])
    # 2. rename the folder: relink by fingerprint, nothing re-listened
    t = time.time(); os.rename(ROOT + "/New", ROOT + "/Vendor X")
    sy = wait_sync(t); r = (sy or {}).get("result") or {}
    check("rename relinks without re-listening", sy and r.get("moved") == 3 and r.get("added") == 0 and r.get("removed") == 0 and r.get("listened") == 0, r)
    fol = api("/api/facets")["folders"]; check("folder list follows the rename", [f["name"] for f in fol] == ["Sonnis", "Vendor X"], [f["name"] for f in fol])
    s = api("/api/status"); check("still 33 sounds, all with listening data", s["files"] == 33 and s["with_audio"] == 33, (s["files"], s["with_audio"]))
    # 3. drive half gone: big removal is held for confirmation, never automatic
    t = time.time(); os.rename(ROOT + "/Sonnis", BASE + "/Sonnis_away"); time.sleep(7)
    s = api("/api/status"); ch = s.get("changes") or {}
    check("mass disappearance is not synced automatically", not (s["sync"]["started"] or 0) > t and s["files"] == 33 and ch.get("needs_ok"), (s["files"], ch.get("removed"), ch.get("needs_ok")))
    os.rename(BASE + "/Sonnis_away", ROOT + "/Sonnis"); time.sleep(6)
    s = api("/api/status"); ch = s.get("changes") or {}
    check("back to normal when the folder returns", not ch.get("pending") and s["files"] == 33, (ch.get("pending"), s["files"]))
    # 4. manual check button path: nothing to do
    d = api("/api/check", {}); check("check button: up to date", not d["status"]["changes"]["pending"])
    # 5. delete a file on purpose
    t = time.time(); os.remove(ROOT + "/Vendor X/" + sorted(os.listdir(ROOT + "/Vendor X"))[0])
    sy = wait_sync(t); r = (sy or {}).get("result") or {}
    check("deleted file drops out", sy and r.get("removed") == 1 and r.get("listened") == 0 and api("/api/status")["files"] == 32, r)
finally:
    srv.terminate()
# 6. files moving mid-scan: transient, not damaged
sys.path.insert(0, ENG); os.chdir(ENG)
import importlib; import build_index as B; import sfxlib as L
os.makedirs(ROOT + "/Moving", exist_ok=True)
for k in range(20): wav(ROOT + "/Moving/clip %02d.wav" % k, 300)
real = L.probe_audio
def flaky(p):
    if "/Moving/" in p: raise FileNotFoundError(p)
    return real(p)
L.probe_audio = flaky
t = B.Target("update"); res = B.stage_scan(t, 0)
dm = [d for d in L.read_jsonl(t.p("damaged.jsonl")) if "/Moving/" in d["rel"]]
check("files vanishing mid-scan stop the run, nothing marked damaged", res == "moving" and not dm, (res, len(dm)))
L.probe_audio = real
print("ALL PASS" if ok else "SOME FAILED")
