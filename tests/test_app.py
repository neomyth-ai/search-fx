"""Search FX Mac app (app mode): locations, indexes kept with the sounds, a drive edition's index reused,
offline drives, notes written to the right location, the location filter, the model install, the CLI."""
import atexit
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ENGINE = os.path.join(REPO, "engine")
MODELS = os.path.join(HERE, "fixtures", "models")
W = os.path.realpath(tempfile.mkdtemp(prefix="sfx-test_app-"))
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, extra if extra != "" else "")


def wav(p, f, dur=2.0, sr=22050):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    sf.write(p, (0.3 * np.sin(2 * np.pi * f * np.arange(int(sr * dur)) / sr)).astype(np.float32), sr, subtype="PCM_16")


RUNNING = []


@atexit.register
def _stop_all():
    for x in RUNNING:
        if x.p.poll() is None:
            x.p.terminate()


class Srv(object):
    def __init__(self, port, data, models=True, extra=None):
        self.url = "http://127.0.0.1:%d/" % port
        env = dict(os.environ, SFX_APP="1", SFX_DATA=data, SFX_PORT=str(port), SFX_CHECK_EVERY="1.5",
                   SFX_FIRST_GAP="0.5", SFX_HOST="TestMac")
        env.pop("SFX_MODELS", None)
        if models:
            env["SFX_MODELS"] = os.path.join(MODELS, "clap")
        env.update(extra or {})
        self.log = open(os.path.join(W, "server-%d.log" % port), "w")
        try:  # a server left over from an earlier, interrupted run would answer instead of this one
            urllib.request.urlopen(self.url + "api/status", timeout=1)
            sys.exit("port %d is busy: stop the old Search FX test server first" % port)
        except urllib.error.URLError:
            pass
        RUNNING.append(self)
        self.p = subprocess.Popen([sys.executable, os.path.join(ENGINE, "server.py"), "--no-browser"], env=env,
                                  stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                self.get("api/status")
                return
            except Exception:
                time.sleep(0.2)

    def get(self, path, data=None):
        req = urllib.request.Request(self.url + path, data=json.dumps(data).encode() if data is not None else None,
                                     headers={"X-SFX": "1"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read() or b"{}")

    def idle(self, want_files=None, secs=120):
        st = {}
        t0 = time.time()
        while time.time() - t0 < secs:
            st = self.get("api/status")
            busy = st["sync"]["running"] or st["sync"].get("queue") or any(l.get("queued") or l.get("syncing") for l in st["locations"])
            if not busy and (want_files is None or st["files"] == want_files):
                return st
            time.sleep(0.3)
        return st

    def loc(self, st, name):
        return next((l for l in st["locations"] if l["name"] == name), None)

    def stop(self):
        self.p.terminate()
        self.p.wait()


# ------------------------------------------------------------------ libraries
A = os.path.join(W, "Studio SFX")
for i in range(4):
    wav(os.path.join(A, "Vendor A", "Doors", "door creak %02d.wav" % i), 300 + 40 * i)
B = os.path.join(W, "Ext Drive", "Sounds")
for i in range(3):
    wav(os.path.join(B, "SFX", "Vendor B", "Impacts", "metal hit %02d.wav" % i), 900 + 60 * i)
# a drive edition library, indexed by the drive edition itself
C = os.path.join(W, "StudioDrive", "Sound Effects")
for i in range(5):
    wav(os.path.join(C, "SFX", "Sonnis", "Wind", "wind gust %02d.wav" % i), 150 + 20 * i, dur=3)
os.makedirs(os.path.join(C, "_SFX Search"))
shutil.copytree(ENGINE, os.path.join(C, "_SFX Search", "engine"), ignore=shutil.ignore_patterns("__pycache__"))
shutil.copytree(MODELS, os.path.join(C, "_SFX Search", "models"))
r = subprocess.run([sys.executable, os.path.join(C, "_SFX Search", "engine", "build_index.py"), "all"],
                   capture_output=True, text=True, env=dict(os.environ, SFX_HOST="DriveMac"))
check("drive edition built its own index", r.returncode == 0, r.stdout[-300:] if r.returncode else "")

data = os.path.join(W, "data")
s = Srv(8931, data)
st = s.get("api/status")
check("first run: app mode, no locations", st.get("app") is True and st["locations"] == [] and st["files"] == 0, st.get("locations"))

# ------------------------------------------------------------------ adding
d = s.get("api/locations", {"action": "add", "path": A})
check("add a folder: index kept with the sounds", d.get("ok") and d["added"][0]["index_how"] == "drive"
      and os.path.exists(os.path.join(A, ".searchfx", "README.txt")), d)
d = s.get("api/locations", {"action": "add", "paths": [B, C]})
check("add two at once", d.get("ok") and len(d["added"]) == 2, d)
legacy = next(x for x in d["added"] if x["path"].endswith("Sound Effects"))
check("a drive edition's index is reused as is", legacy["index_how"] == "legacy"
      and legacy["index"] == os.path.join(C, "_SFX Search", "index"), legacy)
for path, msg in ((os.path.join(A, "Vendor A"), "already searched"), (os.path.join(W, "Ext Drive"), "holds"),
                  ("/", "whole disk"), (os.path.join(W, "nope"), "isn't there")):
    d = s.get("api/locations", {"action": "add", "path": path})
    check("rejected: %s" % os.path.relpath(path, W) if path.startswith(W) else "rejected: %s" % path,
          not d.get("ok") and msg in (d.get("error") or ""), d)
st = s.idle(want_files=12)
check("all three read: 4 + 3 + 5 sounds", st["files"] == 12, [(l["name"], l["files"]) for l in st["locations"]])
log = open(os.path.join(W, "server-8931.log")).read()
check("the drive edition's sounds weren't read again", "5 to read" not in log and "0 to read" in log, log[-500:])
check("every sound listened to", st["with_audio"] == 12, st["with_audio"])

# ------------------------------------------------------------------ searching across locations
res = s.get("api/search?q=metal+hit&mode=sfx")["results"]
check("search spans locations, with real paths", res and res[0]["loc"] == "Sounds"
      and res[0]["path"] == os.path.join(B, "SFX", "Vendor B", "Impacts", res[0]["name"] + ".wav"), res[:1])
res = s.get("api/search?q=metal+hit&mode=sfx&loc=Studio+SFX")["results"]
check("location filter", res and all(r["loc"] == "Studio SFX" for r in res), [r["loc"] for r in res])
fac = s.get("api/facets?mode=sfx")
check("folder list knows each folder's location", {(f["name"], f["loc"]) for f in fac["folders"]} >=
      {("Vendor A", "Studio SFX"), ("Vendor B", "Sounds"), ("Sonnis", "Sound Effects")}, fac["folders"])
fac = s.get("api/facets?mode=sfx&loc=Sounds")
check("folder list for one location", [f["name"] for f in fac["folders"]] == ["Vendor B"], fac["folders"])
res = s.get("api/search?q=wind&mode=sfx&folder=" + urllib.request.quote("Sound Effects/SFX/Sonnis"))["results"]
check("folder filter inside a location", res and all(r["loc"] == "Sound Effects" for r in res), [r["name"] for r in res][:3])

# ------------------------------------------------------------------ notes go to the sound's own location, and tags can be removed
hit = s.get("api/search?q=metal+hit&mode=sfx&loc=Sounds")["results"][0]
d = s.get("api/tag", {"i": hit["i"], "tag": "clang"})
notes = open(os.path.join(B, ".searchfx", "hosts", "TestMac", "notes.jsonl")).read()
last = json.loads(notes.strip().splitlines()[-1])
check("a tag is written to that sound's own drive, with its path there", d.get("ok") and last["rel"].startswith("SFX/Vendor B/Impacts/")
      and last["tag"] == "clang" and not os.path.exists(os.path.join(A, ".searchfx", "hosts", "TestMac", "notes.jsonl")), notes[-200:])
by_tag = s.get("api/search?q=clang&mode=sfx")["results"]
check("a newly added tag is immediately searchable by keyword", any(r["name"] == hit["name"] for r in by_tag), [r["name"] for r in by_tag][:3])
d_tmp = s.get("api/tag", {"i": hit["i"], "tag": "typo-tag"})
d_rm = s.get("api/tag", {"i": hit["i"], "tag": "typo-tag", "remove": True})
check("removing a tag clears it immediately and keeps other tags", d_tmp.get("ok") and "typo-tag" in d_tmp.get("tags", [])
      and d_rm.get("ok") and "typo-tag" not in d_rm.get("tags", []) and "clang" in d_rm.get("tags", []), d_rm)

# ------------------------------------------------------------------ waveform peaks & starred pulls shortlist
pks = s.get("api/peaks?i=%d" % hit["i"])
check("waveform peaks endpoint returns 160 normalized bars", len(pks.get("peaks") or []) == 160
      and all(0.0 < v <= 1.0 for v in pks["peaks"]), len(pks.get("peaks") or []))
st_star1 = s.get("api/pulls", {"action": "toggle", "i": hit["i"]})
door_hit = s.get("api/search?q=door+creak&mode=sfx")["results"][0]
st_star2 = s.get("api/pulls", {"action": "toggle", "i": door_hit["i"]})
pulls_list = s.get("api/pulls")
export_dir = os.path.join(W, "Episode 04 SFX Pulls")
os.makedirs(export_dir)
exp = s.get("api/pulls", {"action": "export", "dest": export_dir, "reveal": False})
exported_files = sorted(os.listdir(export_dir))
check("starred pulls shortlist & one-click export copy files without touching originals",
      st_star1.get("starred") and st_star2.get("pulls") == 2 and len(pulls_list.get("results") or []) == 2
      and exp.get("ok") and exp.get("copied") == 2 and len(exported_files) == 2
      and os.path.isfile(hit["path"]) and os.path.isfile(door_hit["path"]), (exp, exported_files))
clr = s.get("api/pulls", {"action": "clear"})
check("clearing pulls empties the shortlist and leaves every file intact", clr.get("ok") and clr.get("pulls") == 0
      and s.get("api/status").get("pulls") == 0 and os.path.isfile(hit["path"]), clr)
wind = s.get("api/search?q=wind&mode=sfx&loc=Sound+Effects")["results"][0]
d = s.get("api/kind", {"i": wind["i"], "kind": "music"})
legacy_notes = open(os.path.join(C, "_SFX Search", "index", "hosts", "TestMac", "notes.jsonl")).read()
check("a music/sfx choice lands in the drive edition's index (shared with it)", d.get("type") == "music" and '"kind": "music"' in legacy_notes, legacy_notes[-200:])

# ------------------------------------------------------------------ rename, pause, offline, locate, remove
lid = {l["name"]: l["id"] for l in st["locations"]}
s.get("api/locations", {"action": "rename", "id": lid["Sounds"], "name": "Field Recs"})
time.sleep(1.5)
res = s.get("api/search?q=metal+hit&mode=sfx&loc=Field+Recs")["results"]
check("rename: same sounds under the new name, tag kept", res and res[0]["loc"] == "Field Recs" and "clang" in (next((r for r in res if r["name"] == hit["name"]), {}).get("tags") or []),
      [(r["loc"], r.get("tags")) for r in res][:2])
s.get("api/locations", {"action": "enable", "id": lid["Studio SFX"], "on": False})
time.sleep(1.5)
st = s.get("api/status")
check("pause: its sounds leave the search", st["files"] == 8 and not s.loc(st, "Studio SFX")["loaded"], st["files"])
s.get("api/locations", {"action": "enable", "id": lid["Studio SFX"], "on": True})
st = s.idle(want_files=12)
check("resume: back", st["files"] == 12, st["files"])
moved = os.path.join(W, "Studio SFX moved")
os.rename(A, moved)
time.sleep(4)
st = s.get("api/status")
la = s.loc(st, "Studio SFX")
check("unplugged/moved: shown as not connected, its sounds out of the search", la and not la["online"] and st["files"] == 8, (la, st["files"]))
d = s.get("api/locations", {"action": "locate", "id": lid["Studio SFX"], "path": moved})
st = s.idle(want_files=12)
res = s.get("api/search?q=door+creak&mode=sfx&loc=Studio+SFX")["results"]
check("locate: the index moved with the folder, nothing re-read", d.get("ok") and st["files"] == 12 and res
      and res[0]["path"].startswith(moved + "/") and open(os.path.join(W, "server-8931.log")).read().count("4 to read") == 1, (d.get("location", {}).get("index"), res[:1]))
d = s.get("api/locations", {"action": "remove", "id": lid["Sounds"]})
time.sleep(1.5)
st = s.get("api/status")
check("remove: gone from the search, its index left on the drive", d.get("ok") and st["files"] == 9
      and os.path.isdir(os.path.join(B, ".searchfx", "hosts")), st["files"])
d = s.get("api/locations", {"action": "add", "path": B})
st = s.idle(want_files=12)
check("add it back: searchable again without reading it again", d.get("ok") and st["files"] == 12
      and open(os.path.join(W, "server-8931.log")).read().count("3 to read") == 1, st["files"])

# ------------------------------------------------------------------ new sounds are picked up
wav(os.path.join(moved, "Vendor A", "Doors", "door slam 01.wav"), 520)
st = s.idle(want_files=13, secs=40)
check("a new file in a location is added by itself", st["files"] == 13, st["files"])

# ------------------------------------------------------------------ the command line sees every location
r = subprocess.run([sys.executable, os.path.join(ENGINE, "sfx.py"), "search", "wind", "--json", "--top", "3"],
                   capture_output=True, text=True, env=dict(os.environ, SFX_APP="1", SFX_DATA=data, SFX_MODELS=os.path.join(MODELS, "clap")))
try:
    rows = json.loads(r.stdout)
except Exception:
    rows = []
check("CLI in app mode searches the app's locations", rows and rows[0]["path"].startswith(C + "/"), (r.stderr or r.stdout)[-300:])
s.stop()

# ------------------------------------------------------------------ the listening model: copy from a drive, or download
data2 = os.path.join(W, "data2")
s2 = Srv(8932, data2, models=False)
s2.get("api/locations", {"action": "add", "path": C})
st = s2.idle(want_files=5)
check("no model yet: keyword search, and the app offers the drive's copy", st["model"] is False and st["model_from_drive"] is True, (st["model"], st.get("model_from_drive")))
s2.get("api/model", {})
t0 = time.time()
while time.time() - t0 < 60:
    st = s2.get("api/status")
    if (st.get("model_install") or {}).get("state") in ("done", "error"):
        break
    time.sleep(0.3)
check("model copied from the drive edition", st["model_install"]["state"] == "done" and st["model_install"]["source"] == "drive"
      and os.path.exists(os.path.join(data2, "models", "clap", "onnx", "audio_model.onnx")), st.get("model_install"))
st = s2.idle()
check("then the app listens with it", st["model"] is True and st["semantic"] is True, (st["model"], st["semantic"]))
s2.stop()

srvdir = os.path.join(MODELS, "clap")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=srvdir, **k)

    def log_message(self, *a):
        pass


httpd = socketserver.TCPServer(("127.0.0.1", 0), Quiet)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
data3 = os.path.join(W, "data3")
s3 = Srv(8933, data3, models=False, extra={"SFX_MODEL_URL": "http://127.0.0.1:%d" % httpd.server_address[1]})
s3.get("api/locations", {"action": "add", "path": moved})
s3.idle()
s3.get("api/model", {})
t0 = time.time()
while time.time() - t0 < 60:
    st = s3.get("api/status")
    if (st.get("model_install") or {}).get("state") in ("done", "error"):
        break
    time.sleep(0.3)
check("model downloaded when no drive has it", st["model_install"]["state"] == "done" and st["model_install"]["source"] == "internet"
      and os.path.getsize(os.path.join(data3, "models", "clap", "onnx", "text_model.onnx")) == os.path.getsize(os.path.join(srvdir, "onnx", "text_model.onnx")),
      st.get("model_install"))
st = s3.idle()
check("and listening starts", st["semantic"] is True and st["with_audio"] == st["files"] == 5, (st["semantic"], st["with_audio"], st["files"]))
s3.stop()
httpd.shutdown()

# ------------------------------------------------------------------ Option 3: "Use a model folder..." fallback
shared_wrap = os.path.join(W, "Shared From Drive", "Search FX Model")
shutil.copytree(os.path.join(MODELS, "clap"), os.path.join(shared_wrap, "clap"))
data_opt3 = os.path.join(W, "data_opt3")
s3b = Srv(8934, data_opt3, models=False)
s3b.get("api/locations", {"action": "add", "path": moved})
s3b.idle()
bad_m = s3b.get("api/model", {"folder": moved})
check("Use a model folder rejects a folder without the model", not bad_m.get("ok") and "listening model" in (bad_m.get("error") or ""), bad_m)
good_m = s3b.get("api/model", {"folder": os.path.join(W, "Shared From Drive")})
t0 = time.time()
while time.time() - t0 < 60:
    st = s3b.get("api/status")
    if (st.get("model_install") or {}).get("state") in ("done", "error"):
        break
    time.sleep(0.3)
st = s3b.idle()
check("Use a model folder finds nested clap/ and turns on listening",
      good_m.get("ok") and st["model_install"]["state"] == "done" and st["model_install"]["source"] == "folder"
      and st["semantic"] is True and st["with_audio"] == 5, st.get("model_install"))
s3b.stop()

# ------------------------------------------------------------------ only the app's own page may use the engine
s5 = Srv(8935, os.path.join(W, "data5"), extra={"SFX_CHECK_EVERY": "60", "SFX_LISTEN_CHUNK": "1"})


def raw(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


check("a post without the app's header is refused", raw(s5.url + "api/locations", b'{"action":"add","path":"/"}') == 403)
check("a request under another host name is refused (DNS rebinding)", raw(s5.url + "api/status", headers={"Host": "evil.example:8935"}) == 403)
check("the app's own requests work", raw(s5.url + "api/status") == 200)

# ------------------------------------------------------------------ a big new location: names first, listening in chunks
BIG = os.path.join(W, "Big Library")
N_BIG = 220
for i in range(N_BIG):
    wav(os.path.join(BIG, "Pack %d" % (i // 30), "hit %03d.wav" % i), 200 + 9 * i, dur=14.0, sr=16000)
s5.get("api/locations", {"action": "add", "path": BIG})
seen_partial, t0, st = False, time.time(), {}
while time.time() - t0 < 180:
    st = s5.get("api/status")
    if st["files"] == N_BIG and st["with_audio"] < N_BIG:
        seen_partial = True
    if st["files"] == N_BIG and st["with_audio"] == N_BIG and not st["sync"]["running"] and not st["sync"].get("queue"):
        break
    time.sleep(0.2)
log5 = open(os.path.join(W, "server-8935.log")).read()
check("names are searchable before listening is done", seen_partial, (st.get("files"), st.get("with_audio")))
check("listening comes in chunks and finishes", st["with_audio"] == N_BIG and log5.count("finalize:") >= 3, log5.count("finalize:"))

# ------------------------------------------------------------------ an unplugged drive drops out within seconds
gone = BIG + " (unplugged)"
os.rename(BIG, gone)
time.sleep(7)
st = s5.get("api/status")
check("unplugged: out of the search within seconds, even with a slow full check", st["files"] == 0 and not st["locations"][0]["online"], (st["files"], st["locations"][0]["online"]))
os.rename(gone, BIG)
time.sleep(7)
st = s5.get("api/status")
check("plugged back in: back within seconds", st["files"] == N_BIG, st["files"])
s5.stop()

# ------------------------------------------------------------------ unit: a folder that can't be written to
sys.path.insert(0, ENGINE)
os.environ["SFX_DATA"] = os.path.join(W, "data4")
import appdata as Ad  # noqa: E402
Ad._writable = lambda d: False
ro = os.path.join(W, "Read Only")
wav(os.path.join(ro, "x.wav"), 400)
loc = Ad.add_location(ro)
check("read-only folder: its index lives on this Mac instead", loc["index_how"] == "local" and loc["index"].startswith(os.environ["SFX_DATA"]), loc)
check("names stay unique", Ad.unique_name("Sounds", ["sounds", "Sounds 2"]) == "Sounds 3")

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
