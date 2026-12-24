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
                   SFX_FIRST_GAP="0.5", SFX_HOST="TestMac", SFX_NO_AUTO_CHECK="1")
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
                if "error" not in self.get("api/status"):
                    return
            except Exception:
                pass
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

# ------------------------------------------------------------------ v1.2: permissions, setup tour, periodic model updates & in-app OTA
import plistlib
import zipfile

upd_srv_dir = os.path.join(W, "upd_server")
shutil.copytree(os.path.join(MODELS, "clap"), upd_srv_dir)


def _model_req_sizes(d):
    return {
        f: os.path.getsize(os.path.join(d, f))
        for f in ("tokenizer.json", "onnx/text_model.onnx", "onnx/audio_model.onnx")
    }


with open(os.path.join(upd_srv_dir, "model_manifest.json"), "w", encoding="utf-8") as f:
    json.dump({"revision": "rev-001", "sizes": _model_req_sizes(upd_srv_dir)}, f)

# Build a real valid .app bundle + .app.zip for OTA update test
fake_installed_app = os.path.join(W, "Installed", "Search FX.app")
os.makedirs(os.path.join(fake_installed_app, "Contents", "MacOS"), exist_ok=True)
with open(os.path.join(fake_installed_app, "Contents", "Info.plist"), "wb") as f:
    plistlib.dump({"CFBundleName": "Search FX", "CFBundleExecutable": "Search FX", "CFBundleShortVersionString": "1.2.0"}, f)
exe_old = os.path.join(fake_installed_app, "Contents", "MacOS", "Search FX")
with open(exe_old, "w", encoding="utf-8") as f:
    f.write("#!/bin/sh\necho 1.2.0\n")
os.chmod(exe_old, 0o755)

ota_pkg_root = os.path.join(W, "ota_pkg")
ota_new_app = os.path.join(ota_pkg_root, "Search FX.app")
os.makedirs(os.path.join(ota_new_app, "Contents", "MacOS"), exist_ok=True)
with open(os.path.join(ota_new_app, "Contents", "Info.plist"), "wb") as f:
    plistlib.dump({"CFBundleName": "Search FX", "CFBundleExecutable": "Search FX", "CFBundleShortVersionString": "9.9.0"}, f)
exe_new = os.path.join(ota_new_app, "Contents", "MacOS", "Search FX")
with open(exe_new, "w", encoding="utf-8") as f:
    f.write("#!/bin/sh\necho 9.9.0\n")
os.chmod(exe_new, 0o755)

zip_name = "Search_FX_9.9.0_universal.app.zip"
zip_path = os.path.join(upd_srv_dir, zip_name)
if os.path.exists("/usr/bin/ditto"):
    subprocess.run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", ota_new_app, zip_path], check=True)
else:
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for dp, _, fns in os.walk(ota_new_app):
            for fn in fns:
                ap = os.path.join(dp, fn)
                info = zipfile.ZipInfo(os.path.relpath(ap, ota_pkg_root))
                info.external_attr = (os.stat(ap).st_mode & 0xFFFF) << 16
                with open(ap, "rb") as fh:
                    zf.writestr(info, fh.read())


class QuietUpd(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=upd_srv_dir, **k)

    def log_message(self, *a):
        pass


upd_httpd = socketserver.TCPServer(("127.0.0.1", 0), QuietUpd)
threading.Thread(target=upd_httpd.serve_forever, daemon=True).start()
upd_base = "http://127.0.0.1:%d" % upd_httpd.server_address[1]

with open(os.path.join(upd_srv_dir, "latest_release.json"), "w", encoding="utf-8") as f:
    json.dump({
        "tag_name": "v9.9.0",
        "html_url": "https://github.com/neomyth-ai/search-fx/releases/tag/v9.9.0",
        "body": "## What's New\n- Faster listening and 1-click updates",
        "assets": [{
            "name": zip_name,
            "size": os.path.getsize(zip_path),
            "browser_download_url": "%s/%s" % (upd_base, zip_name),
        }],
    }, f)

data6 = os.path.join(W, "data6")
s6 = Srv(8936, data6, models=False, extra={
    "SFX_MODEL_URL": upd_base,
    "SFX_OTA_URL": "%s/latest_release.json" % upd_base,
    "SFX_VERSION": "1.2.0",
    "SFX_BUNDLE_APP": fake_installed_app,
    "SFX_OTA_DRY_RUN": "1",
})

ui_html = urllib.request.urlopen(s6.url, timeout=10).read().decode("utf-8", "replace")
check("UI serves guided tour modal, OTA banner, and visibility-aware zero-drain polling",
      all(tok in ui_html for tok in ("id=\"tourModal\"", "id=\"otaBanner\"", "id=\"checkUpdBtn\"", "visibilitychange")),
      len(ui_html))

perms0 = s6.get("api/permissions")
check("permissions endpoint reports live storage & onboarding state",
      "volumes_ok" in perms0 and "storage_ok" in perms0 and perms0.get("onboarding_done") is False, perms0)
ob_set = s6.get("api/permissions", {"action": "onboarding_done", "done": True})
check("completing guided setup persists onboarding_done in status",
      ob_set.get("ok") and ob_set.get("onboarding_done") is True and s6.get("api/status").get("onboarding_done") is True,
      ob_set)

# Install model from local server, verify rev-001 is up to date, then bump to rev-002 and test atomic model upgrade
s6.get("api/locations", {"action": "add", "path": moved})
s6.idle()
s6.get("api/model", {"download": True})
t0 = time.time()
while time.time() - t0 < 60:
    st6 = s6.get("api/status")
    if (st6.get("model_install") or {}).get("state") in ("done", "error"):
        break
    time.sleep(0.25)
s6.idle()
mchk1 = s6.get("api/model", {"action": "check_update", "force": True})
check("model update check reports up_to_date when local revision matches upstream",
      mchk1.get("ok") and mchk1.get("model_update", {}).get("available") is False
      and mchk1.get("model_update", {}).get("state") == "up_to_date", mchk1)

# Simulate pre-existing install without model_meta.json and verify smart adoption without re-download
meta_file = os.path.join(data6, "models", "clap", "model_meta.json")
if os.path.exists(meta_file):
    os.remove(meta_file)
mchk_adopt = s6.get("api/model", {"action": "check_update", "force": True})
check("existing byte-identical model is adopted without redundant download",
      mchk_adopt.get("model_update", {}).get("available") is False and os.path.isfile(meta_file), mchk_adopt)

# Publish rev-002 upstream and verify check_update + atomic update swap
with open(os.path.join(upd_srv_dir, "model_manifest.json"), "w", encoding="utf-8") as f:
    json.dump({"revision": "rev-002", "sizes": _model_req_sizes(upd_srv_dir)}, f)
mchk2 = s6.get("api/model", {"action": "check_update", "force": True})
check("model update check detects new upstream model revision",
      mchk2.get("ok") and mchk2.get("model_update", {}).get("available") is True
      and mchk2.get("model_update", {}).get("latest_rev") == "rev-002", mchk2)

mupd_start = s6.get("api/model", {"action": "update"})
t0 = time.time()
while time.time() - t0 < 60:
    st6 = s6.get("api/status")
    if (st6.get("model_install") or {}).get("state") in ("done", "error"):
        break
    time.sleep(0.25)
new_meta = json.load(open(meta_file, encoding="utf-8"))
res_after_upd = s6.get("api/search?q=door+creak&mode=sfx").get("results") or []
check("atomic listening model update swaps weights, updates revision, and keeps search live",
      mupd_start.get("ok") and st6["model_install"]["state"] == "done" and new_meta.get("revision") == "rev-002"
      and s6.get("api/status").get("model_update", {}).get("available") is False and len(res_after_upd) >= 1,
      (st6.get("model_install"), new_meta))

# Test 1-click In-App OTA check + download + unpack + verification + rollback-safe swap script
ota_chk = s6.get("api/ota", {"action": "check", "force": True})
check("in-app OTA check detects newer GitHub release v9.9.0",
      ota_chk.get("ok") and ota_chk.get("ota", {}).get("available") is True
      and ota_chk.get("ota", {}).get("latest") == "9.9.0"
      and ota_chk.get("ota", {}).get("can_self_update") is True, ota_chk)

ota_go = s6.get("api/ota", {"action": "install"})
t0 = time.time()
ota_st = {}
while time.time() - t0 < 60:
    ota_st = s6.get("api/ota")
    if ota_st.get("state") in ("ready_dry_run", "error"):
        break
    time.sleep(0.25)
staged_app = ota_st.get("staged_app") or ""
swap_script = ota_st.get("script_path") or ""
check("in-app OTA downloads zip, unpacks & verifies Search FX.app, and prepares rollback-safe swap script",
      ota_go.get("ok") and ota_st.get("state") == "ready_dry_run"
      and os.path.isfile(os.path.join(staged_app, "Contents", "Info.plist"))
      and os.access(os.path.join(staged_app, "Contents", "MacOS", "Search FX"), os.X_OK)
      and os.path.isfile(swap_script) and "ota-backup" in open(swap_script, encoding="utf-8").read(),
      ota_st)
s6.stop()
upd_httpd.shutdown()

# ------------------------------------------------------------------ unit: idle ONNX RAM release & read-only folder
sys.path.insert(0, ENGINE)
import sfxlib as L_unit  # noqa: E402
clap_u = L_unit.Clap(os.path.join(MODELS, "clap"))
v1 = clap_u.embed_text(["wooden door creak"])
had_sess = clap_u._text is not None
clap_u.release_idle(max_idle=0.0)
freed_sess = clap_u._text is None
v1_cached = clap_u.embed_text(["wooden door creak"])
cached_no_reload = clap_u._text is None and np.allclose(v1, v1_cached)
v2 = clap_u.embed_text(["heavy metal clang"])
reloaded_ok = clap_u._text is not None and v2.shape == (1, 512)
check("idle CLAP text session unloads cleanly to free RAM, serves LRU cache, and reloads on new queries",
      had_sess and freed_sess and cached_no_reload and reloaded_ok,
      (had_sess, freed_sess, cached_no_reload, reloaded_ok))

# ------------------------------------------------------------------ unit: a folder that can't be written to
sys.path.insert(0, ENGINE)
os.environ["SFX_DATA"] = os.path.join(W, "data4")
import appdata as Ad  # noqa: E402
Ad._writable = lambda d: False
ro = os.path.join(W, "Read Only")
wav(os.path.join(ro, "x.wav"), 400)
loc = Ad.add_location(ro)
check("read-only folder: its index lives on this Mac instead", loc["index_how"] == "local" and loc["index"].startswith(os.environ["SFX_DATA"]), loc)
raw_disk_settings = json.load(open(os.path.join(data, "settings.json"), encoding="utf-8"))
raw_local_settings = json.load(open(os.path.join(os.environ["SFX_DATA"], "settings.json"), encoding="utf-8"))
check("settings.json stores relative index paths (.searchfx, _SFX Search/index, indexes/<id>) rather than hard-coded absolute index paths",
      any(x.get("index") == ".searchfx" for x in raw_disk_settings.get("locations", []))
      and any(x.get("index") == "_SFX Search/index" for x in raw_disk_settings.get("locations", []))
      and all(not os.path.isabs(x.get("index", "")) for x in raw_local_settings.get("locations", [])),
      ([x.get("index") for x in raw_disk_settings.get("locations", [])], [x.get("index") for x in raw_local_settings.get("locations", [])]))
check("names stay unique", Ad.unique_name("Sounds", ["sounds", "Sounds 2"]) == "Sounds 3")

# ------------------------------------------------------------------ v1.3.3: self-healing index failover & shard rescue after drive ghost entries
Ad._writable = lambda d: True
GHOST_LIB = os.path.join(W, "Ghost Drive SFX")
for k in range(4):
    wav(os.path.join(GHOST_LIB, "Core Pack", "blast %02d.wav" % k), 180 + 45 * k, dur=1.5)
data7 = os.path.join(W, "data7")
s7 = Srv(8937, data7)
s7.get("api/locations", {"action": "add", "path": GHOST_LIB})
st7_init = s7.idle()
s7.stop()

# Corrupt hosts/TestMac, hosts/TestMac/work/scan.jsonl, and reports/library-check.html with ENOENT ghost entries
# while leaving hosts/TestMac/work/audio-TestMac-*.npz intact!
g_idx = os.path.join(GHOST_LIB, ".searchfx")
g_host = os.path.join(g_idx, "hosts", "TestMac")
for fn in ("files.jsonl", "audio.npy", "audio_keys.json", "state.json", "meta.json", "removed.json"):
    p = os.path.join(g_host, fn)
    if os.path.lexists(p):
        os.remove(p)
    os.symlink("/nonexistent-apfs-ghost-inode/" + fn, p)
for fn in ("scan.jsonl", "damaged.jsonl", "scan_state.json"):
    p = os.path.join(g_host, "work", fn)
    if os.path.lexists(p):
        os.remove(p)
    os.symlink("/nonexistent-apfs-ghost-inode/" + fn, p)
g_rep = os.path.join(g_idx, "reports")
os.makedirs(g_rep, exist_ok=True)
if os.path.lexists(os.path.join(g_rep, "library-check.html")):
    os.remove(os.path.join(g_rep, "library-check.html"))
os.symlink("/nonexistent-apfs-ghost-inode/library-check.html", os.path.join(g_rep, "library-check.html"))

# Add 2 new sounds and remove 1 old sound (4 + 2 - 1 = 5 sounds)
os.remove(os.path.join(GHOST_LIB, "Core Pack", "blast 00.wav"))
wav(os.path.join(GHOST_LIB, "New Arcade", "laser 01.wav"), 510, dur=1.5)
wav(os.path.join(GHOST_LIB, "New Arcade", "laser 02.wav"), 620, dur=1.5)

s7b = Srv(8938, data7, extra={"SFX_CHECK_EVERY": "60"})
s7b.get("api/check")
s7b.get("api/sync", {"pending": True})
st7_healed = s7b.idle()
s7b.get("api/check")
st7_final = s7b.get("api/status")
log7b = open(os.path.join(W, "server-8938.log"), encoding="utf-8").read()
s7b.stop()

check("self-healing index steps past ghost entries to hosts/TestMac_2 & reports_2, rescues prior audio shards, and clears pending changes",
      st7_init.get("with_audio") == 4
      and st7_final.get("files") == 5 and st7_final.get("with_audio") == 5
      and st7_final["locations"][0]["changes"]["pending"] is False
      and st7_final["locations"][0]["changes"]["new"] == 0
      and st7_final["locations"][0]["changes"]["removed"] == 0
      and os.path.isdir(os.path.join(g_idx, "hosts", "TestMac_2"))
      and st7_final.get("report") is True
      and "audio: 2 unique sounds to analyse (4 already done)" in log7b,
      {"files": st7_final.get("files"), "with_audio": st7_final.get("with_audio"),
       "changes": st7_final["locations"][0].get("changes"), "report": st7_final.get("report")})

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
