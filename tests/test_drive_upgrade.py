import os as _os, sys as _sys, tempfile as _tempfile
_HERE = _os.path.dirname(_os.path.abspath(__file__))
REPO = _os.path.dirname(_HERE)                                   # the "Search FX" folder
SRC_ENGINE = _os.path.join(REPO, "engine")
MODELS = _os.path.join(_HERE, "fixtures", "models")
CONFIG = _os.path.join(REPO, "drive", "config.json")
_WORK = _tempfile.mkdtemp(prefix="sfx-%s-" % _os.path.basename(__file__)[:-3])
import subprocess, time, json, urllib.request, os, sys, shutil, struct, numpy as np, soundfile as sf
BASE = _WORK; ROOT = BASE + "/Sound Effects"; APP = ROOT + "/_SFX Search"; ENG = APP + "/engine"; PORT = 8796
shutil.rmtree(BASE, ignore_errors=True); os.makedirs(ROOT + "/Sonnis/Pack A")
def wav(p, f, dur=1.0, sr=48000):
    x = (np.sin(2*np.pi*f*np.arange(int(sr*dur))/sr)*12000).astype('<i2').tobytes()
    fmt = struct.pack('<HHIIHH', 1, 1, sr, sr*2, 2, 16); ch = b'fmt ' + struct.pack('<I', 16) + fmt + b'data' + struct.pack('<I', len(x)) + x
    open(p, 'wb').write(b'RIFF' + struct.pack('<I', 4 + len(ch)) + b'WAVE' + ch)
for k in range(30): wav(ROOT + "/Sonnis/Pack A/metal hit %02d.wav" % k, 200 + 30*k)
os.makedirs(APP); shutil.copytree(SRC_ENGINE, ENG); shutil.copy(CONFIG, APP)
subprocess.run([sys.executable, "build_index.py", "all"], cwd=ENG, capture_output=True)
ok = True
def check(name, cond, extra=""):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name, extra)
def api(path, body=None, timeout=5):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), data=(json.dumps(body).encode() if body is not None else None), method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r: return json.loads(r.read())
def wait_up(limit=20):
    t0 = time.time()
    while time.time() - t0 < limit:
        try: return api("/api/status")
        except Exception: time.sleep(0.3)
env = dict(os.environ, SFX_PORT=str(PORT), SFX_CHECK_EVERY="2", SFX_FIRST_GAP="2")
# --- 1. an OLD server (last night's code, no code_version) is still running, from before New was indexed
shutil.copy(_os.path.join(_HERE, "fixtures", "old_server_rev6.py"), BASE + "/old_server.py")
old_eng = BASE + "/old_engine"; shutil.copytree(ENG, old_eng); shutil.copy(_os.path.join(_HERE, "fixtures", "old_server_rev6.py"), old_eng + "/server.py")
# old server must live inside the library's _SFX Search to read it: run it from a sibling engine dir by path
os.makedirs(APP + "/engine_old"); [shutil.copy(old_eng + "/" + f, APP + "/engine_old/" + f) for f in ("server.py", "sfxlib.py", "build_index.py", "tags.txt")]; shutil.copytree(old_eng + "/ui", APP + "/engine_old/ui")
old = subprocess.Popen([sys.executable, APP + "/engine_old/server.py", "--no-browser"], env=env, stdout=open("/tmp/t8old.log", "w"), stderr=subprocess.STDOUT)
s = wait_up(); check("old copy running, shows 30 sounds", s and s["files"] == 30 and "code_version" not in s, s and s.get("files"))
# files get added and indexed by someone else while it runs
os.makedirs(ROOT + "/New")
for i in range(21): sf.write(ROOT + "/New/uploader-sound-%d-%d.mp3" % (i, 100000 + i), (0.2*np.sin(2*np.pi*(300+20*i)*np.arange(22050)/22050)).astype(np.float32), 22050)
r = subprocess.run([sys.executable, "build_index.py", "sync"], cwd=ENG, env=dict(env, SFX_HOST="setup"), capture_output=True, text=True)
time.sleep(1); s = api("/api/status"); check("old copy still shows the stale count (your situation)", s["files"] == 30, s["files"])
# --- double-click SFX Search (new code): should replace the old copy
new = subprocess.Popen([sys.executable, ENG + "/server.py", "--no-browser"], env=env, stdout=open("/tmp/t8new.log", "w"), stderr=subprocess.STDOUT)
time.sleep(2); old_rc = old.poll()
s = wait_up()
check("new launch replaced the old copy", old_rc is not None and s and s.get("code_version"), (old_rc, s and s.get("code_version")))
time.sleep(1); s = api("/api/status"); check("shows the fresh index: 51 sounds", s["files"] == 51, s["files"])
# --- 2. a second launch of the same version just opens the browser
second = subprocess.run([sys.executable, ENG + "/server.py", "--no-browser"], env=env, capture_output=True, text=True, timeout=30)
check("second launch of same version leaves it running", "already running" in second.stdout and new.poll() is None, second.stdout.strip())
# --- 3. another Mac writes to the index while the app is open: reload without restarting
api("/api/auto", {"on": False})
os.makedirs(ROOT + "/Other"); [wav(ROOT + "/Other/door slam %02d.wav" % k, 700 + 10*k) for k in range(5)]
subprocess.run([sys.executable, "build_index.py", "sync"], cwd=ENG, env=dict(env, SFX_HOST="EditMac-2"), capture_output=True)
time.sleep(5); s = api("/api/status"); check("picks up another Mac's update by itself", s["files"] == 56, s["files"])
api("/api/auto", {"on": True})
# --- 4. code updated on the drive: app offers a restart, restart brings new code
cv = s["code_version"]
with open(ENG + "/sfxlib.py", "a") as f: f.write("\n# update\n")
time.sleep(4); s = api("/api/status"); check("notices a newer version on the drive", s["update_ready"], s["update_ready"])
pid_before = new.pid; api("/api/restart", {}); time.sleep(2); s = wait_up()
check("restart runs the new code (same window)", s and s["code_version"] != cv and not s["update_ready"] and new.poll() is None, (cv, s and s["code_version"]))
new.terminate()
print("ALL PASS" if ok else "SOME FAILED")
print("--- new server log:"); print(open("/tmp/t8new.log").read()[-700:])
