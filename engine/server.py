#!/usr/bin/env python3
"""Search FX by NeoMyth.AI: the local server.

Runs two ways:

- Drive edition: 'Search FX.command' in _SFX Search starts it on
  http://127.0.0.1:8765 (this Mac only) and opens the browser. It searches the
  one library folder _SFX Search belongs to, or the folder chosen with Change
  folder.
- Mac app (SFX_APP=1, started by app/main.py): searches every location the
  person added (see appdata.py), each with its own index, on a private port
  shown in the app's own window.

While it runs it watches the folders. New, changed, moved or deleted sounds
are picked up automatically once a folder has stopped changing, and the
results and folder list update when that finishes.
"""

import copy
import hashlib
import http.server
import io
import json
import os
import re
import shutil
import signal
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sfxlib as L  # noqa: E402
import spotter as SP  # noqa: E402
import studio as ST  # noqa: E402
import nle_extensions as NX  # noqa: E402
import shortcuts as SC  # noqa: E402
import agent_api as AG  # noqa: E402
import sfx_forge as FG  # noqa: E402
import audio_clean as AC  # noqa: E402
import conductor as CD  # noqa: E402

APP_MODE = os.environ.get("SFX_APP") == "1"
if APP_MODE:
    import appdata as A  # noqa: E402
    os.environ.setdefault("SFX_MODELS", A.model_dir())
    os.environ.setdefault("SFX_VISION_MODELS", A.vision_dir())
    os.environ.setdefault("SFX_GEN_MODELS", A.sfxgen_dir())
    os.environ.setdefault("SFX_CLEAN_MODELS", A.clean_split_dir())
    os.environ.setdefault("SFX_CONDUCTOR_MODELS", A.conductor_dir())

PORT = int(os.environ.get("SFX_PORT", "0" if APP_MODE else "8765"))
UI = os.path.join(HERE, "ui", "index.html")
if APP_MODE:
    CACHE = os.path.join(A.cache_dir(), "previews")
    PEAKS_CACHE = os.path.join(A.cache_dir(), "peaks")
    SUPPORT = A.data_dir()
    SETTINGS = A.settings_path()
else:
    if sys.platform == "darwin":
        _base_cache = os.path.join(os.path.expanduser("~/Library/Caches"), "NeoMyth SFX Search")
        SUPPORT = os.path.join(os.path.expanduser("~/Library/Application Support"), "NeoMyth SFX Search")
    elif sys.platform == "win32":
        _lad = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        _base_cache = os.path.join(_lad, "NeoMyth SFX Search", "Cache")
        SUPPORT = os.path.join(_lad, "NeoMyth SFX Search")
    else:
        _base_cache = os.path.join(os.path.expanduser("~/.cache"), "NeoMyth SFX Search")
        SUPPORT = os.path.join(os.path.expanduser("~/.config"), "NeoMyth SFX Search")
    CACHE = _base_cache
    PEAKS_CACHE = os.path.join(_base_cache, "peaks")
    SETTINGS = os.path.join(SUPPORT, "settings.json")
PULLS_PATH = os.path.join(SUPPORT, "pulls.json")
SPOT_SESSION_PATH = os.path.join(SUPPORT, "spot_session.json")
CHECK_EVERY = float(os.environ.get("SFX_CHECK_EVERY", "60"))
FIRST_CHECK_GAP = float(os.environ.get("SFX_FIRST_GAP", "20"))

ENGINE_FILES = ("server.py", "sfxlib.py", "spotter.py", "studio.py", "nle_extensions.py", "shortcuts.py", "sfx_forge.py", "audio_clean.py", "build_index.py", "ui/index.html", "ui/vendor/icon_packs.js")
STUDIO = ST.StudioManager(SUPPORT)
EXT_TOKEN = uuid.uuid4().hex


def code_version():
    h = hashlib.sha1()
    for f in ENGINE_FILES:
        try:
            with open(os.path.join(HERE, f), "rb") as fh:
                h.update(fh.read())
        except OSError:
            pass
    return h.hexdigest()[:12]


CODE_VERSION = code_version()
SRV = None
QUIT_HOOK = None
DIALOG_BRIDGE = None
LOCK = threading.Lock()
STATE = {
    "ix": None,
    "version": 0,
    "changes": None,          # drive edition: one dict; app: {location id: dict}
    "auto": (L.read_json(SETTINGS, {}) or {}).get("auto", True),
    "code_on_disk": CODE_VERSION,
    "sync": {"running": False, "phase": None, "done": None, "total": None, "log": [], "started": None,
             "finished": None, "code": None, "result": None, "manual": False, "loc": None, "loc_name": None},
    "queue": [],              # app: locations waiting for an update, in order
    "proc": None,             # the running update, so quitting can stop it cleanly
    "src_sig": None,          # app: which locations the loaded index covers
    "last_active": time.time(),
    "battery_paused": False,
    "spot": {
        "job": {"running": False, "phase": None, "done": 0, "total": 0, "error": None, "started": None, "finished": None},
        "proc": None,
        "session": None,
        "last_export": None,
    },
    "create_sfx": {
        "job": {"running": False, "phase": None, "done": 0, "total": 0, "error": None, "engine": None, "prompt": "", "started": None, "finished": None},
        "proc": None,
        "takes": [],
    },
    "clean_split": {
        "job": {"running": False, "phase": None, "done": 0, "total": 0, "error": None, "title": "", "preset": "", "job_id": "", "started": None, "finished": None},
        "proc": None,
        "jobs": [],
    },
}
MODEL = A.ModelInstall() if APP_MODE else None
VISION = A.VisionModelInstall() if APP_MODE else None
SFXGEN = A.SfxGenModelInstall() if APP_MODE else None
CLEAN_SPLIT = A.CleanSplitModelInstall() if APP_MODE else None
CONDUCTOR = A.ConductorModelInstall() if APP_MODE else None
OTA = A.AppUpdater() if APP_MODE else None
MODEL_UPD = A.ModelUpdater() if APP_MODE else None
_BATT_CACHE = {"at": 0.0, "val": False}
_SPOT_LOCK = threading.RLock()
_CREATE_SFX_LOCK = threading.RLock()
_CLEAN_SPLIT_LOCK = threading.RLock()


def touch_active():
    STATE["last_active"] = time.time()


def on_battery():
    """True when running on laptop battery power on macOS or Windows (cached for 30s so zero overhead)."""
    ov = os.environ.get("SFX_ON_BATTERY")
    if ov in ("0", "1"):
        return ov == "1"
    now = time.time()
    if now - _BATT_CACHE["at"] < 30.0:
        return _BATT_CACHE["val"]
    val = False
    if sys.platform == "win32":
        try:
            import ctypes

            class _SYSTEM_POWER_STATUS(ctypes.Structure):
                _fields_ = [
                    ("ACLineStatus", ctypes.c_byte),
                    ("BatteryFlag", ctypes.c_byte),
                    ("BatteryLifePercent", ctypes.c_byte),
                    ("SystemStatusFlag", ctypes.c_byte),
                    ("BatteryLifeTime", ctypes.c_uint32),
                    ("BatteryFullLifeTime", ctypes.c_uint32),
                ]

            sps = _SYSTEM_POWER_STATUS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
                # ACLineStatus == 0 means running on battery; BatteryFlag & 128 means no system battery (desktop PC)
                val = bool(sps.ACLineStatus == 0 and not (sps.BatteryFlag & 128))
        except Exception:
            val = False
    elif sys.platform == "darwin" and os.path.exists("/usr/bin/pmset"):
        try:
            out = subprocess.run(["/usr/bin/pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout or ""
            val = "Battery Power" in out
        except Exception:
            val = False
    _BATT_CACHE["at"] = now
    _BATT_CACHE["val"] = val
    return val


def _trigger_ota_quit():
    """Stop background work cleanly and exit so the detached OTA swap script can replace and relaunch Search FX.app."""
    threading.Timer(1.5, lambda: os._exit(0)).start()
    try:
        shutdown()
    except Exception:
        pass
    if QUIT_HOOK:
        try:
            QUIT_HOOK()
        except Exception:
            pass
    os._exit(0)


def ix():
    with LOCK:
        return STATE["ix"]


def _src_sig(srcs):
    return tuple((x["id"], x["key"], x["root"], x["idx"]) for x in srcs)


def load_index():
    t = time.time()
    if APP_MODE:
        srcs = A.sources()
        new = L.Index(sources=srcs)
    else:
        new = L.Index()
    with LOCK:
        STATE["ix"] = new
        STATE["version"] += 1
        if APP_MODE:
            STATE["src_sig"] = _src_sig(srcs)
    print("Index loaded: %d sounds%s (%.1fs)%s" % (
        len(new.recs), (" in %d locations" % len(new.sources)) if APP_MODE else "", time.time() - t,
        "" if new.clap else ", keyword mode (listening model not found)"), flush=True)


def save_settings():
    if APP_MODE:
        s = A.load_settings()
        s["auto"] = STATE["auto"]
        A.save_settings(s)
        return
    s = L.read_json(SETTINGS, {}) or {}
    s["auto"] = STATE["auto"]
    os.makedirs(SUPPORT, exist_ok=True)
    L.write_json(SETTINGS, s)


# ------------------------------------------------------------------ watching
def check_changes():
    index = ix()
    if index is None:
        return None
    ch = L.find_changes(index)
    ch["model"] = L.Clap.audio_available()
    held = L.lock_holder()
    ch["lock"] = held.get("host") if held else None
    prev = STATE.get("changes")
    ch["stable"] = bool(prev and prev.get("sig") == ch.get("sig"))
    ch["checked_at"] = time.time()
    STATE["changes"] = ch
    return ch


def needs_sync(ch):
    if not ch or not ch.get("ok"):
        return False
    return bool(ch["new"] or ch["changed"] or ch["removed"] or (ch["model"] and ch["unlistened"]))


def safe_for_auto(ch):
    """Never let an automatic run empty the index because a drive is half-mounted or mid-move."""
    if not ch.get("ok") or ch.get("on_disk", 0) == 0:
        return False
    big_removal = ch["removed"] > 20 and ch["removed"] > 0.2 * max(1, ch.get("indexed", 0))
    return not big_removal


def check_changes_app():
    """Every connected location, compared with its index."""
    index = ix()
    if index is None:
        return {}
    prev = STATE.get("changes") or {}
    out = {}
    model = L.Clap.audio_available()
    for src in index.sources:
        ch = L.find_changes(index, src["key"])
        ch["model"] = model
        held = L.lock_holder(src["idx"])
        ch["lock"] = held.get("host") if held else None
        p = prev.get(src["id"]) if isinstance(prev, dict) else None
        ch["stable"] = bool(p and p.get("sig") == ch.get("sig"))
        ch["checked_at"] = time.time()
        out[src["id"]] = ch
    STATE["changes"] = out
    return out


def sources_tick():
    """Cheap, every few seconds: a drive connected or disconnected, a location added or switched off."""
    if STATE["sync"]["running"] or STATE["queue"]:
        return
    if _src_sig(A.sources()) != STATE.get("src_sig"):
        print("Locations changed (added, removed, connected or disconnected). Reloading.", flush=True)
        load_index()
        STATE["changes"] = {}


def tick_app():
    """One full look at the locations: reload when an index changed on disk, then queue what needs updating."""
    busy = STATE["sync"]["running"] or STATE["queue"]
    sources_tick()
    index = ix()
    if index is not None and not busy and index.current_signature() != index.signature:
        print("An index changed on disk (another Mac, or a maintenance run). Reloading.", flush=True)
        load_index()
    if ix() is None or busy:
        return
    chs = check_changes_app()
    batt_save = on_battery() and os.environ.get("SFX_BATTERY_SAVER", "1") != "0" and CHECK_EVERY >= 10
    go = []
    paused_listen = False
    for sid, ch in chs.items():
        if not (STATE["auto"] and needs_sync(ch) and ch["stable"] and not ch["lock"] and safe_for_auto(ch)):
            continue
        has_file_changes = bool(ch.get("new") or ch.get("changed") or ch.get("removed"))
        if batt_save and not has_file_changes and ch.get("unlistened"):
            paused_listen = True
            continue
        go.append(sid)
    STATE["battery_paused"] = paused_listen
    if go:
        start_sync(manual=False, loc_ids=go)


def watcher():
    first = True
    if APP_MODE:
        booted_at = time.time()
        time.sleep(FIRST_CHECK_GAP)
        last_full = 0.0
        last_src = 0.0
        last_ota_check = 0.0
        last_model_check = 0.0
        auto_net = (CHECK_EVERY >= 10 and os.environ.get("SFX_NO_AUTO_CHECK") != "1")
        while not STATE.get("stopping"):
            now = time.time()
            try:
                batt_now = on_battery()
                index = ix()
                if index is not None and index.clap is not None:
                    index.clap.release_idle(45.0 if batt_now else 90.0)

                if auto_net and OTA and not OTA.running() and (now - last_ota_check >= A.OTA_CHECK_INTERVAL):
                    if now - booted_at >= 6.0 and not batt_now:
                        last_ota_check = now
                        threading.Thread(target=lambda: OTA.check(force=False), daemon=True).start()

                if auto_net and MODEL_UPD and (not MODEL or not MODEL.running()) and (now - last_model_check >= 3600.0):
                    if now - booted_at >= 12.0 and not batt_now and A.model_ready():
                        last_model_check = now
                        threading.Thread(target=lambda: MODEL_UPD.check(force=False), daemon=True).start()

                idle_secs = now - STATE.get("last_active", booted_at)
                busy = bool(STATE["sync"]["running"] or STATE["queue"]
                            or (MODEL and MODEL.running()) or (OTA and OTA.running()))
                deep_idle_thresh = 45.0 if batt_now else 120.0
                deep_idle = (CHECK_EVERY >= 10 and not busy and idle_secs >= deep_idle_thresh)

                if not deep_idle and (now - last_full >= CHECK_EVERY):
                    last_full = now
                    last_src = now
                    tick_app()
                elif (not deep_idle) or (now - last_src >= (60.0 if batt_now else 30.0)):
                    last_src = now
                    sources_tick()
            except Exception as e:
                print("watch error: %s" % e, flush=True)
            if CHECK_EVERY < 10:
                time.sleep(min(5.0, CHECK_EVERY))
            else:
                batt_sleep = on_battery()
                idle_now = (time.time() - STATE.get("last_active", booted_at)) >= (45.0 if batt_sleep else 120.0)
                if idle_now and not STATE["sync"]["running"] and not STATE["queue"]:
                    time.sleep(45.0 if batt_sleep else 25.0)
                else:
                    time.sleep(min(8.0 if batt_sleep else 5.0, CHECK_EVERY))
        return
    while True:
        try:
            index = ix()
            if index is not None and index.clap is not None:
                index.clap.release_idle(180.0)
            STATE["code_on_disk"] = code_version()
            lib = L.resolve_library()
            if lib["missing"] and os.path.isdir(lib["missing"]) and not STATE["sync"]["running"]:
                print("The library folder is back: %s" % lib["missing"], flush=True)
                L.resolve_library(refresh=True)
                switch_library()
            index = ix()
            if index is not None and not STATE["sync"]["running"] and L.index_signature(index.idx) != index.signature:
                print("The index changed on disk (another Mac or a maintenance run). Reloading.", flush=True)
                load_index()
            if ix() is not None and not STATE["sync"]["running"]:
                ch = check_changes()
                go = STATE["auto"] and needs_sync(ch) and ch["stable"] and not ch["lock"] and safe_for_auto(ch)
                if os.environ.get("SFX_DEBUG"):
                    print("watch: new=%s changed=%s removed=%s stable=%s lock=%s -> %s" % (
                        ch.get("new"), ch.get("changed"), ch.get("removed"), ch.get("stable"), ch.get("lock"), go), flush=True)
                if go:
                    start_sync(manual=False)
        except Exception as e:
            print("watch error: %s" % e, flush=True)
        time.sleep(FIRST_CHECK_GAP if first else CHECK_EVERY)
        first = False


def worker_cmd(script, args):
    """How to run one of the engine's scripts. The built Mac app runs itself in worker mode (no Python on the Mac
    needed); from source it's the script itself."""
    if getattr(sys, "frozen", False) or os.environ.get("SFX_BUNDLED") == "1":
        return [sys.executable, "--sfx-run", script] + list(args)
    return [sys.executable, os.path.join(HERE, script + ".py")] + list(args)


LISTEN_CHUNK = int(os.environ.get("SFX_LISTEN_CHUNK", "600"))


def _sync_cmd(*extra):
    cpu = os.cpu_count() or 4
    n_threads = 2 if on_battery() else min(4, max(2, cpu // 2))
    return worker_cmd("build_index", ["sync", "--threads", str(n_threads)] + list(extra))


def _run_build(cmd, env):
    """Run one update on Efficiency cores (macOS background QoS / Windows 11 EcoQoS), keeping awake only on AC or manual sync."""
    st = STATE["sync"]
    run_cmd = list(cmd)
    if sys.platform == "darwin" and os.path.exists("/usr/sbin/taskpolicy") and os.environ.get("SFX_NO_TASKPOLICY") != "1":
        run_cmd = ["/usr/sbin/taskpolicy", "-b"] + run_cmd
    try:
        p = subprocess.Popen(run_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                             env=env, **L.subproc_kw(background=True))
        STATE["proc"] = p
        if sys.platform == "darwin" and os.path.exists("/usr/bin/caffeinate") and (not on_battery() or st.get("manual")):
            try:
                subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(p.pid)], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            except OSError:
                pass
        for line in p.stdout:
            line = line.rstrip()
            if line.startswith("@@"):
                try:
                    d = json.loads(line[2:])
                except ValueError:
                    continue
                st["phase"] = d.get("phase")
                st["done"], st["total"] = d.get("done"), d.get("total")
                if d.get("phase") in ("done", "blocked", "moving", "missing"):
                    st["result"] = d
            elif line:
                st["log"] = (st["log"] + [line])[-30:]
                print("  [update] %s" % line, flush=True)
        st["code"] = p.wait()
    except Exception as e:
        st["log"].append("Update failed: %s" % e)
        st["code"] = -1
    finally:
        STATE["proc"] = None


def start_sync(manual, loc_ids=None):
    """Drive edition: one update of the library. App: queue the given locations (all connected ones when None)
    and work through them one at a time."""
    if APP_MODE:
        index = ix()
        if loc_ids is None:
            loc_ids = [x["id"] for x in (index.sources if index is not None else A.sources())]
        with LOCK:
            for lid in loc_ids:
                if lid not in STATE["queue"] and not (STATE["sync"]["running"] and STATE["sync"].get("loc") == lid):
                    STATE["queue"].append(lid)
            if STATE["sync"]["running"] or not STATE["queue"]:
                return bool(STATE["queue"])
            STATE["sync"].update(running=True, phase="start", done=None, total=None, log=[], started=time.time(),
                                 finished=None, code=None, result=None, manual=manual, loc=None, loc_name=None)
        threading.Thread(target=run_queue, daemon=True).start()
        return True
    with LOCK:
        if STATE["sync"]["running"]:
            return False
        STATE["sync"].update(running=True, phase="start", done=None, total=None, log=[], started=time.time(),
                             finished=None, code=None, result=None, manual=manual)
    threading.Thread(target=run_sync, daemon=True).start()
    return True


def run_queue():
    st = STATE["sync"]
    while True:
        with LOCK:
            if not STATE["queue"]:
                break
            lid = STATE["queue"].pop(0)
        src = next((x for x in A.sources() if x["id"] == lid), None)
        if src is None:  # removed, switched off or disconnected meanwhile
            continue
        src = A.ensure_writable_index(lid) or src
        st.update(running=True, phase="start", done=None, total=None, log=[], started=time.time(), finished=None,
                  code=None, result=None, loc=lid, loc_name=src["key"])
        idx = src["idx"]
        reports = _reports_dir_of({"index": idx})
        env = dict(os.environ, SFX_LIBRARY=src["root"], SFX_INDEX=idx, SFX_REPORTS=reports,
                   SFX_MODELS=os.environ.get("SFX_MODELS") or A.model_dir())
        index = ix()
        batt_auto_pause = (not st.get("manual") and on_battery()
                           and os.environ.get("SFX_BATTERY_SAVER", "1") != "0" and CHECK_EVERY >= 10)
        loc_ch = (STATE.get("changes") or {}).get(lid) or {}
        has_file_changes = bool(loc_ch.get("new") or loc_ch.get("changed") or loc_ch.get("removed"))
        scan_res = None
        if index is None or not index.rows_of.get(src["key"]) or batt_auto_pause or has_file_changes:
            # new location, new/removed files on disk, or battery-saver auto scan:
            # publish names, removals, and rescued embeddings first so the library updates in seconds!
            _run_build(_sync_cmd("--no-listen"), env)
            if isinstance(st.get("result"), dict):
                scan_res = dict(st["result"])
            try:
                load_index()
                check_changes_app()
            except Exception as e:
                st["log"].append("Reload failed: %s" % e)
            if STATE.get("stopping") or batt_auto_pause or not L.Clap.audio_available():
                if batt_auto_pause:
                    STATE["battery_paused"] = True
                    continue
                if scan_res:
                    st["result"] = dict(scan_res, loc=lid, loc_name=src["key"])
                st["last"] = dict(st.get("last") or {}, **{lid: {"result": st.get("result"), "code": st.get("code"),
                                                                 "finished": time.time()}})
                if STATE.get("stopping"):
                    break
                continue
        # listening in chunks: each publishes what it heard; other locations get their turn in between
        STATE["battery_paused"] = False
        _run_build(_sync_cmd("--budget", str(LISTEN_CHUNK)), env)
        if scan_res and isinstance(st.get("result"), dict) and st["result"].get("phase") == "done":
            merged = dict(st["result"])
            for k in ("added", "moved", "removed"):
                merged[k] = int(merged.get(k) or 0) + int(scan_res.get(k) or 0)
            if scan_res.get("where") and not merged.get("where"):
                merged["where"] = scan_res["where"]
            st["result"] = merged
        if st.get("code") == 3 and not STATE.get("stopping"):
            with LOCK:
                if lid not in STATE["queue"]:
                    STATE["queue"].append(lid)
        if st.get("result"):
            st["result"] = dict(st["result"], loc=lid, loc_name=src["key"])
        st["last"] = dict(st.get("last") or {}, **{lid: {"result": st.get("result"), "code": st.get("code"),
                                                         "finished": time.time()}})
        try:
            load_index()
        except Exception as e:
            st["log"].append("Reload failed: %s" % e)
        if STATE.get("stopping"):
            break
    st.update(running=False, finished=time.time())
    STATE["changes"] = {}
    try:
        check_changes_app()
    except Exception:
        pass


def run_sync():
    st = STATE["sync"]
    env = dict(os.environ, SFX_LIBRARY=L.library_root())  # the update reads the same folder the app shows
    _run_build(_sync_cmd(), env)
    try:
        load_index()
    except Exception as e:
        st["log"].append("Reload failed: %s" % e)
    st.update(running=False, finished=time.time())
    STATE["changes"] = None
    try:
        check_changes()
    except Exception:
        pass


# ------------------------------------------------------------------ helpers & starred pulls
_PULLS_LOCK = threading.RLock()


def _pull_key(r):
    return r.get("fp") or r.get("rel") or ""


def _load_pulls():
    with _PULLS_LOCK:
        rows = L.read_json(PULLS_PATH, [])
        return rows if isinstance(rows, list) else []


def _save_pulls(rows):
    with _PULLS_LOCK:
        os.makedirs(SUPPORT, exist_ok=True)
        L.write_json(PULLS_PATH, rows)


def _pull_keys_set():
    return {x.get("key") for x in _load_pulls() if isinstance(x, dict) and x.get("key")}


def _starred_indices(index):
    if index is None or not index.recs:
        return []
    rows = _load_pulls()
    if not rows:
        return []
    order = {x["key"]: pos for pos, x in enumerate(rows) if isinstance(x, dict) and x.get("key")}
    if not order:
        return []
    found = {}
    for i, r in enumerate(index.recs):
        k = _pull_key(r)
        if k in order and k not in found:
            found[k] = i
    return [found[k] for k in sorted(found, key=lambda k: order[k])]


def _copy_pulls_to(index, dest):
    dest = os.path.realpath(os.path.abspath(os.path.expanduser(str(dest or "").strip())))
    if not dest or not os.path.isdir(dest):
        raise ValueError("That destination folder isn't there: %s" % dest)
    idxs = _starred_indices(index)
    if not idxs:
        raise ValueError("No starred sounds to copy yet. Star a few sounds first.")
    copied, skipped = 0, 0
    for i in idxs:
        src = index.path(index.recs[i])
        if not os.path.isfile(src):
            skipped += 1
            continue
        base = os.path.basename(src)
        stem, ext = os.path.splitext(base)
        out = os.path.join(dest, base)
        if os.path.exists(out):
            if os.path.realpath(src) == os.path.realpath(out):
                skipped += 1
                continue
            n = 2
            while os.path.exists(out):
                out = os.path.join(dest, "%s (%d)%s" % (stem, n, ext))
                n += 1
        shutil.copy2(src, out)
        copied += 1
    return {"copied": copied, "skipped": skipped, "dest": dest}


def peaks_for(index, r):
    key = r.get("fp") or hashlib.sha1(r["rel"].encode("utf-8", "replace")).hexdigest()[:20]
    os.makedirs(PEAKS_CACHE, exist_ok=True)
    cached = os.path.join(PEAKS_CACHE, "%s.json" % key)
    pks = L.read_json(cached)
    if isinstance(pks, list) and len(pks) >= 32:
        return pks
    pks = L.waveform_peaks(r, index.path(r), bins=160)
    if pks:
        try:
            L.write_json(cached, pks)
        except OSError:
            pass
    return pks


def item(index, h, pull_set=None):
    r = index.recs[h["i"]]
    pr = L.public_record(r, index.path(r))
    pr["i"] = h["i"]
    if pull_set is None:
        pull_set = _pull_keys_set()
    pr["starred"] = _pull_key(r) in pull_set
    for k in ("kw", "sound", "label"):
        if k in h:
            pr[k] = h[k]
    return pr


def parse_filters(q):
    f = {}
    for k in ("dur_min", "dur_max"):
        if q.get(k) and q[k][0] != "":
            try:
                f[k] = float(q[k][0])
            except ValueError:
                pass
    for k in ("ch", "bundle", "kind", "folder", "mode", "loc"):
        if q.get(k) and q[k][0]:
            f[k] = q[k][0]
    return f


def preview_path(index, r):
    """16-bit 48 kHz stereo copy for files a browser can't play (made with macOS afconvert or bundled ffmpeg)."""
    os.makedirs(CACHE, exist_ok=True)
    out = os.path.join(CACHE, "%s.wav" % (r.get("fp") or re.sub(r"\W+", "_", r["rel"])[-80:]))
    if os.path.exists(out) and os.path.getsize(out) > 44:
        return out
    src = index.path(r)
    tmp = out + ".part.wav"
    cmds = []
    if sys.platform == "darwin":
        cmds.extend([
            ["afconvert", "-f", "WAVE", "-d", "LEI16@48000", "-c", "2", "--mix", src, tmp],
            ["afconvert", "-f", "WAVE", "-d", "LEI16@48000", src, tmp],
        ])
    ff = L.find_ffmpeg()
    if ff:
        cmds.append([ff, "-y", "-loglevel", "error", "-i", src, "-ac", "2", "-ar", "48000", "-sample_fmt", "s16", tmp])
    for c in cmds:
        try:
            if subprocess.run(c, capture_output=True, timeout=120, **L.subproc_kw()).returncode == 0 and os.path.exists(tmp):
                os.replace(tmp, out)
                return out
        except Exception:
            continue
    return None


def _can_choose_dialog():
    return sys.platform in ("darwin", "win32") or DIALOG_BRIDGE is not None


def _win_ps_dialog(ps_body):
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", ps_body],
            capture_output=True, text=True, timeout=900, **L.subproc_kw(),
        )
        if r.returncode != 0:
            return None, (r.stderr or "").strip() or "the picker didn't open"
        out = (r.stdout or "").strip()
        return (out or None), None
    except Exception as e:
        return None, str(e)


def choose_folder(start, prompt="Choose the folder that holds your sound effects"):
    """OS-native folder picker (pywebview window sheet, macOS AppleScript, or Windows STA FolderBrowserDialog)."""
    if DIALOG_BRIDGE is not None and getattr(DIALOG_BRIDGE, "window", None) is not None:
        try:
            res = DIALOG_BRIDGE.choose_folders(multiple=False)
            return (res[0] if res else None), None
        except Exception:
            pass
    if sys.platform == "win32":
        init_line = ""
        if start and os.path.isdir(start):
            init_line = "$d.SelectedPath = '%s'; " % os.path.normpath(start).replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$d.Description = '%s'; %s"
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
        ) % (prompt.replace("'", "''"), init_line)
        return _win_ps_dialog(ps)
    loc = ""
    if start and os.path.isdir(start):
        loc = ' default location (POSIX file "%s")' % start.replace("\\", "\\\\").replace('"', '\\"')
    script = 'POSIX path of (choose folder with prompt "%s"%s)' % (prompt.replace('"', "'"), loc)
    try:
        r = subprocess.run(["osascript", "-e", "activate", "-e", script], capture_output=True, text=True, timeout=900)
    except Exception as e:
        return None, str(e)
    if r.returncode != 0:
        return None, (None if "-128" in (r.stderr or "") else (r.stderr or "").strip() or "the folder picker didn't open")
    out = r.stdout.strip()
    return (out.rstrip("/") or "/"), None


def choose_video_file(prompt="Choose the video cut you want sound effects spotted for"):
    """OS-native file picker for selecting a video file."""
    if DIALOG_BRIDGE is not None and getattr(DIALOG_BRIDGE, "window", None) is not None:
        try:
            res = DIALOG_BRIDGE.choose_video()
            return (res or None), None
        except Exception:
            pass
    if sys.platform == "win32":
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.OpenFileDialog; "
            "$d.Title = '%s'; "
            "$d.Filter = 'Video Files (*.mp4;*.mov;*.m4v;*.webm;*.mkv;*.avi)|*.mp4;*.mov;*.m4v;*.webm;*.mkv;*.avi|All Files (*.*)|*.*'; "
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.FileName }"
        ) % prompt.replace("'", "''")
        return _win_ps_dialog(ps)
    script = 'POSIX path of (choose file with prompt "%s" of type {"public.movie", "mp4", "mov", "m4v", "webm"})' % prompt.replace('"', "'")
    try:
        r = subprocess.run(["osascript", "-e", "activate", "-e", script], capture_output=True, text=True, timeout=900)
    except Exception as e:
        return None, str(e)
    if r.returncode != 0:
        return None, (None if "-128" in (r.stderr or "") else (r.stderr or "").strip() or "the file picker didn't open")
    return r.stdout.strip(), None


def choose_audio_file(prompt="Choose a Voice-Over or ADR audio file (.wav, .mp3, .m4a)"):
    """OS-native file picker for selecting a VO / ADR audio file."""
    if DIALOG_BRIDGE is not None and getattr(DIALOG_BRIDGE, "window", None) is not None:
        try:
            res = DIALOG_BRIDGE.choose_audio()
            return (res or None), None
        except Exception:
            pass
    if sys.platform == "win32":
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.OpenFileDialog; "
            "$d.Title = '%s'; "
            "$d.Filter = 'Audio Files (*.wav;*.mp3;*.m4a;*.aac;*.aiff;*.flac;*.ogg)|*.wav;*.mp3;*.m4a;*.aac;*.aiff;*.flac;*.ogg|All Files (*.*)|*.*'; "
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.FileName }"
        ) % prompt.replace("'", "''")
        return _win_ps_dialog(ps)
    script = 'POSIX path of (choose file with prompt "%s" of type {"public.audio", "wav", "mp3", "m4a", "aiff", "flac"})' % prompt.replace('"', "'")
    try:
        r = subprocess.run(["osascript", "-e", "activate", "-e", script], capture_output=True, text=True, timeout=900)
    except Exception as e:
        return None, str(e)
    if r.returncode != 0:
        return None, (None if "-128" in (r.stderr or "") else (r.stderr or "").strip() or "the file picker didn't open")
    return r.stdout.strip(), None


def choose_media_file(prompt="Choose any audio or video file to clean or split into layers"):
    """OS-native file picker for selecting an external audio or video file for Clean & Split."""
    if DIALOG_BRIDGE is not None and getattr(DIALOG_BRIDGE, "window", None) is not None and hasattr(DIALOG_BRIDGE, "choose_media"):
        try:
            res = DIALOG_BRIDGE.choose_media()
            return (res or None), None
        except Exception:
            pass
    if sys.platform == "win32":
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.OpenFileDialog; "
            "$d.Title = '%s'; "
            "$d.Filter = 'Audio & Video (*.wav;*.mp3;*.m4a;*.aac;*.aiff;*.flac;*.ogg;*.mp4;*.mov;*.m4v;*.webm;*.mkv)|*.wav;*.mp3;*.m4a;*.aac;*.aiff;*.flac;*.ogg;*.mp4;*.mov;*.m4v;*.webm;*.mkv|All Files (*.*)|*.*'; "
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.FileName }"
        ) % prompt.replace("'", "''")
        return _win_ps_dialog(ps)
    script = 'POSIX path of (choose file with prompt "%s" of type {"public.audio", "public.movie", "wav", "mp3", "m4a", "aiff", "flac", "mp4", "mov"})' % prompt.replace('"', "'")
    try:
        r = subprocess.run(["osascript", "-e", "activate", "-e", script], capture_output=True, text=True, timeout=900)
    except Exception as e:
        return None, str(e)
    if r.returncode != 0:
        return None, (None if "-128" in (r.stderr or "") else (r.stderr or "").strip() or "the file picker didn't open")
    return r.stdout.strip(), None


# ------------------------------------------------------------------ Video Spotter orchestration
VIDEO_MIME = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
}
_PROXY_LOCK = threading.Lock()


def _spot_video_proxy_path(video_path):
    """Build or reuse a lightweight 720p H.264 yuv420p +faststart MP4 proxy for codecs WebKit can't play natively."""
    st = os.stat(video_path)
    sig = hashlib.sha1(("%s|%d|%d" % (video_path, st.st_size, int(st.st_mtime))).encode("utf-8", "replace")).hexdigest()[:16]
    pdir = os.path.join(A.cache_dir() if APP_MODE else CACHE, "video_proxies")
    os.makedirs(pdir, exist_ok=True)
    out = os.path.join(pdir, "proxy_%s.mp4" % sig)
    if os.path.isfile(out) and os.path.getsize(out) > 1024:
        return out
    with _PROXY_LOCK:
        if os.path.isfile(out) and os.path.getsize(out) > 1024:
            return out
        ffmpeg = SP.find_ffmpeg()
        if not ffmpeg:
            return None
        tmp = out + ".part.mp4"
        cmd = [
            ffmpeg, "-y", "-v", "error", "-i", video_path,
            "-vf", "scale=-2:'min(720,ih)'",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "160k",
            "-movflags", "+faststart", tmp,
        ]
        try:
            if subprocess.run(cmd, capture_output=True, timeout=180, **L.subproc_kw()).returncode == 0 and os.path.isfile(tmp):
                os.replace(tmp, out)
                return out
        except Exception:
            pass
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return None


def _spot_clip_wav_bytes(path, start_sec=0.0, dur_sec=15.0):
    """Read only the needed timeline window [start_sec, start_sec + dur_sec] as 48 kHz <=2ch 16-bit WAV bytes.
    Prevents multi-hundred-MB long ambience/Ambisonic WAVs from starving WebKit HTTP connections or RAM."""
    start_sec = max(0.0, float(start_sec or 0.0))
    dur_sec = max(0.4, min(60.0, float(dur_sec or 15.0)))
    try:
        import numpy as np
        import soundfile as sf
        with sf.SoundFile(path, "r") as f:
            sr = int(f.samplerate or 48000)
            total_frames = len(f)
            s_frame = min(total_frames, int(round(start_sec * sr)))
            n_frames = max(0, min(total_frames - s_frame, int(round(dur_sec * sr))))
            if n_frames <= 0:
                pcm = np.zeros((int(0.1 * 48000), 1), dtype=np.int16)
                out_sr = 48000
            else:
                f.seek(s_frame)
                data = f.read(n_frames, dtype="float32", always_2d=True)
                if data.shape[1] > 2:
                    data = data[:, :2]
                out_sr = sr
                if sr > 48000:
                    step = max(1, int(round(sr / 48000.0)))
                    data = data[::step]
                    out_sr = max(8000, sr // step)
                pcm = np.clip(data * 32767.0, -32768.0, 32767.0).astype(np.int16)
            bio = io.BytesIO()
            sf.write(bio, pcm, out_sr, format="WAV", subtype="PCM_16")
            return bio.getvalue()
    except Exception:
        pass
    ffmpeg = SP.find_ffmpeg()
    if ffmpeg:
        try:
            r = subprocess.run(
                [ffmpeg, "-v", "error", "-ss", "%.3f" % start_sec, "-t", "%.3f" % dur_sec,
                 "-i", path, "-ac", "2", "-ar", "48000", "-f", "wav", "-acodec", "pcm_s16le", "pipe:1"],
                capture_output=True, timeout=30,
                **L.subproc_kw(),
            )
            if r.returncode == 0 and len(r.stdout) > 44:
                return r.stdout
        except Exception:
            pass
    return None


def _spot_file_sig():
    try:
        st = os.stat(SPOT_SESSION_PATH)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


_SPOT_MEM_REV = 0
_SPOT_WIRE_CACHE = {"rev": -1, "sig": None, "ep_id": "", "data": None}
_VIDEO_ONLINE_CACHE = {"path": "", "at": 0.0, "online": False}


def _check_video_online_cached(vp):
    if not vp:
        return False
    now = time.time()
    if _VIDEO_ONLINE_CACHE["path"] == vp and (now - _VIDEO_ONLINE_CACHE["at"]) < 3.0:
        return _VIDEO_ONLINE_CACHE["online"]
    ok = os.path.isfile(vp)
    _VIDEO_ONLINE_CACHE["path"] = vp
    _VIDEO_ONLINE_CACHE["at"] = now
    _VIDEO_ONLINE_CACHE["online"] = ok
    return ok


def _slim_session_for_wire(sess):
    """Trim redundant library-metadata fields on candidate pools over HTTP (~7-10x smaller JSON, <2ms)
    while preserving 100% of candidate count, paths, durations, peaks, and selected take details."""
    if not isinstance(sess, dict):
        return sess
    out = {k: v for k, v in sess.items() if k != "cues"}
    slim_cues = []
    keep_keys = ("i", "name", "path", "rel", "dur", "ch", "sr", "ext", "kind",
                 "peak_offset", "peak_ready", "direct_vo", "peaks", "score",
                 "created_by", "created_badge")
    alt_keys = ("i", "name", "path", "dur", "peak_offset", "peak_ready", "direct_vo",
                "created_by", "created_badge")
    for c in (sess.get("cues") or []):
        if not isinstance(c, dict):
            continue
        cc = {k: v for k, v in c.items() if k != "candidates"}
        cands = c.get("candidates") or []
        sel = min(max(0, int(c.get("selected") or 0)), max(0, len(cands) - 1))
        sc = []
        for idx_c, cand in enumerate(cands):
            if not isinstance(cand, dict):
                continue
            keys = keep_keys if idx_c == sel else alt_keys
            sc.append({k: cand[k] for k in keys if k in cand and cand[k] is not None})
        cc["candidates"] = sc
        slim_cues.append(cc)
    out["cues"] = slim_cues
    return out


def _sync_spot_mirror(sess):
    global _SPOT_MEM_REV
    with _SPOT_LOCK:
        _SPOT_MEM_REV += 1
        STATE["spot"]["session"] = copy.deepcopy(sess) if isinstance(sess, dict) else sess
        os.makedirs(SUPPORT, exist_ok=True)
        if sess is None:
            try:
                os.remove(SPOT_SESSION_PATH)
            except OSError:
                pass
            STATE["spot"]["file_sig"] = None
        else:
            L.write_json(SPOT_SESSION_PATH, sess)
            STATE["spot"]["file_sig"] = _spot_file_sig()


def _peek_spot_session():
    """Zero-copy fast read of the active Studio/Spot session for streaming (`/spot_video`, `/spot_clip_audio`)
    and `spot_payload()` so HTTP 206 video chunks never block on 3 MB JSON reads or `copy.deepcopy`."""
    with _SPOT_LOCK:
        disk_sig = _spot_file_sig()
        if disk_sig is not None and STATE["spot"].get("file_sig") is not None and disk_sig != STATE["spot"].get("file_sig"):
            saved = L.read_json(SPOT_SESSION_PATH)
            if isinstance(saved, dict) and isinstance(saved.get("video"), dict):
                global _SPOT_MEM_REV
                _SPOT_MEM_REV += 1
                STATE["spot"]["session"] = saved
                STATE["spot"]["file_sig"] = disk_sig
                STUDIO.save_active_session(saved, push_history=False)
                return saved
        st_sess = STUDIO.load_active_session(SPOT_SESSION_PATH, readonly=True)
        if isinstance(st_sess, dict) and isinstance(st_sess.get("video"), dict):
            vp = st_sess["video"].get("path") or ""
            st_sess["video"]["online"] = _check_video_online_cached(vp)
            STATE["spot"]["session"] = st_sess
            if disk_sig is None:
                L.write_json(SPOT_SESSION_PATH, st_sess)
                disk_sig = _spot_file_sig()
            STATE["spot"]["file_sig"] = disk_sig
            return st_sess
        if STATE["spot"]["session"] is None or (disk_sig is not None and disk_sig != STATE["spot"].get("file_sig")):
            saved = L.read_json(SPOT_SESSION_PATH)
            if isinstance(saved, dict) and isinstance(saved.get("video"), dict):
                vp = saved["video"].get("path") or ""
                if not vp or _check_video_online_cached(vp):
                    STATE["spot"]["session"] = saved
                    STATE["spot"]["file_sig"] = disk_sig
                    STUDIO.save_active_session(saved, push_history=False)
        return STATE["spot"]["session"]


def _load_spot_session():
    cur = _peek_spot_session()
    return copy.deepcopy(cur) if isinstance(cur, dict) else cur


def _save_spot_session(sess, push_history=True, prev_sess=None):
    with _SPOT_LOCK:
        prior = prev_sess if prev_sess is not None else STATE["spot"].get("session")
        STUDIO.save_active_session(sess, push_history=bool(push_history and prior is not None and sess is not None), prev_sess=prior)
        _sync_spot_mirror(sess)


def spot_payload():
    sess = _peek_spot_session()
    studio_snap = STUDIO.snapshot(SPOT_SESSION_PATH, A.load_settings() if APP_MODE else {})
    ep_id = studio_snap.get("active_episode_id") or ""
    with _SPOT_LOCK:
        job = dict(STATE["spot"]["job"])
        exp = dict(STATE["spot"]["last_export"]) if STATE["spot"]["last_export"] else None
        sig = STATE["spot"].get("file_sig")
        rev = _SPOT_MEM_REV
        if isinstance(sess, dict):
            SP.enrich_session_design_style(sess)
            if (_SPOT_WIRE_CACHE["rev"] == rev and _SPOT_WIRE_CACHE["sig"] == sig
                    and _SPOT_WIRE_CACHE["ep_id"] == ep_id and _SPOT_WIRE_CACHE["data"] is not None):
                wire_sess = _SPOT_WIRE_CACHE["data"]
            else:
                wire_sess = _slim_session_for_wire(sess)
                _SPOT_WIRE_CACHE.update({"rev": rev, "sig": sig, "ep_id": ep_id, "data": wire_sess})
        else:
            wire_sess = None
    v_ready = A.vision_ready() if APP_MODE else SP.vision_model_ready()
    c_ready = A.conductor_ready() if APP_MODE else CD.conductor_ready(CD.conductor_model_dir(SUPPORT))
    pub_cfg = A.spot_settings_public() if APP_MODE else {
        "has_gemini_key": bool(os.environ.get("SFX_GEMINI_API_KEY")),
        "gemini_hint": "env" if os.environ.get("SFX_GEMINI_API_KEY") else "",
        "spot_engine": "auto",
        "conductor_mode": "auto",
    }
    return {
        "vision_ready": v_ready,
        "vision_install": dict(VISION.state) if VISION else None,
        "conductor_ready": c_ready,
        "conductor_total_mb": CD.CONDUCTOR_TOTAL_MB,
        "conductor_install": dict(CONDUCTOR.state) if CONDUCTOR else None,
        "settings": pub_cfg,
        "design_styles": SP.public_sound_design_styles(),
        "job": job,
        "session": wire_sess,
        "last_export": exp,
        "studio": studio_snap,
    }


def create_sfx_payload():
    with _CREATE_SFX_LOCK:
        job = dict(STATE["create_sfx"]["job"])
        takes = []
        for t in STATE["create_sfx"]["takes"]:
            if isinstance(t, dict) and os.path.isfile(t.get("path") or ""):
                pub_t = {k: v for k, v in t.items() if k not in ("path",)}
                pub_t["saved"] = bool(t.get("saved_path") and os.path.isfile(t["saved_path"]))
                takes.append(pub_t)
    ai_ready = A.sfxgen_ready() if APP_MODE else FG.sfxgen_ready()
    pub_cfg = A.create_sfx_settings_public() if APP_MODE else {
        "has_cloud_key": bool(os.environ.get("SFX_ELEVENLABS_API_KEY")),
        "cloud_hint": "env" if os.environ.get("SFX_ELEVENLABS_API_KEY") else "",
        "create_engine": "forge",
    }
    return {
        "local_ai_ready": ai_ready,
        "local_ai_total_mb": FG.SFXGEN_TOTAL_MB,
        "local_ai_install": dict(SFXGEN.state) if SFXGEN else None,
        "settings": pub_cfg,
        "job": job,
        "takes": takes,
    }


def _prepend_created_takes(new_takes):
    with _CREATE_SFX_LOCK:
        cur = [t for t in STATE["create_sfx"]["takes"] if isinstance(t, dict) and os.path.isfile(t.get("path") or "")]
        STATE["create_sfx"]["takes"] = list(new_takes) + cur[:24]


def _place_created_take_at_range(take, range_spec):
    """Persist a generated 48 kHz 24-bit WAV take into `Generated SFX` and place it frame-exact onto `[in_time, out_time]`."""
    sess = _load_spot_session()
    if not sess or not isinstance(sess.get("video"), dict):
        return None
    prev_sess = copy.deepcopy(sess)
    title_lbl = str(range_spec.get("label") or take.get("title") or "AI Range Sound").strip()[:54]
    saved_p = FG.persist_take_to_generated_library(take, SUPPORT, title_lbl)
    _ensure_generated_sfx_location_synced()
    vdur = max(1.0, float(sess["video"].get("duration") or 30.0))
    fps = max(1.0, float(sess["video"].get("fps") or 24.0))
    snap_f = lambda t: round(round(max(0.0, float(t)) * fps) / fps, 4)

    t_in = snap_f(min(vdur - (2.0 / fps), max(0.0, float(range_spec.get("in_time") or 0.0))))
    t_out = snap_f(min(vdur, max(t_in + (2.0 / fps), float(range_spec.get("out_time") or (t_in + float(take.get("dur") or 2.0))))))
    want_lane = str(range_spec.get("lane") or take.get("lane") or "foley").strip().lower()
    if want_lane not in SP.LANE_META:
        want_lane = "foley"
    hit_t = snap_f(min(t_out, max(t_in, float(range_spec.get("hit_time") if range_spec.get("hit_time") is not None else t_in))))
    cand_entry = FG.take_to_spot_candidate(take, saved_p)

    placed_cue = {
        "id": "cue_io_" + uuid.uuid4().hex[:8],
        "lane": want_lane,
        "start": t_in,
        "hit": hit_t,
        "end": t_out,
        "timeline_in": t_in,
        "timeline_out": t_out,
        "source_in": 0.0,
        "nudge_sec": 0.0,
        "custom_trim": True,
        "label": title_lbl,
        "query": take.get("prompt") or "",
        "shape": "evolving" if want_lane == "ambience" else "one-shot",
        "gain_db": float(SP.LANE_META.get(want_lane, {}).get("default_gain", -6.0)),
        "fade_in": 0.08 if want_lane == "ambience" else 0.02,
        "fade_out": 0.18 if want_lane == "ambience" else 0.06,
        "space": "dry",
        "pan": 0.0,
        "distance": 0.0,
        "vol_points": [],
        "selected": 0,
        "candidates": [cand_entry],
        "muted": False,
        "marked": False,
        "approved": False,
        "source": "inout_ai",
        "created_by": take.get("engine") or "local_ai",
    }
    sess.setdefault("cues", []).append(placed_cue)
    sess["cues"].sort(key=lambda x: (float(x.get("timeline_in") or x.get("start") or 0.0), x.get("lane") or ""))
    _save_spot_session(sess, push_history=True, prev_sess=prev_sess)
    return placed_cue


def start_create_sfx_job(engine, prompt, duration_s=4.0, variations=1, range_spec=None):
    p_clean = str(prompt or "").strip()
    if not p_clean:
        raise ValueError("Describe the sound effect you want to create.")
    dur_s = max(0.6, min(22.0, float(duration_s or 4.0)))
    n_vars = max(1, min(3, int(variations or 1)))
    stg = FG.staging_dir(SUPPORT)

    with _CREATE_SFX_LOCK:
        old_p = STATE["create_sfx"].get("proc")
        if old_p is not None and old_p.poll() is None:
            try:
                old_p.terminate()
            except Exception:
                pass
        STATE["create_sfx"]["job"] = {
            "running": True, "phase": "starting", "done": 0, "total": 8,
            "error": None, "engine": engine, "prompt": p_clean,
            "range_mode": bool(range_spec), "placed_cue_id": "",
            "started": time.time(), "finished": None,
        }

    if engine == "local_ai":
        def _onnx_worker():
            out_json = os.path.join(A.cache_dir() if APP_MODE else CACHE, "sfxgen-%d.json" % int(time.time() * 1000))
            os.makedirs(os.path.dirname(out_json), exist_ok=True)
            mdir = A.sfxgen_dir() if APP_MODE else FG.sfxgen_model_dir(SUPPORT)
            cmd = worker_cmd("sfx_forge", [
                "--prompt", p_clean, "--duration", str(dur_s), "--variations", str(n_vars),
                "--model-dir", mdir, "--staging-dir", stg, "--out", out_json,
            ])
            if sys.platform == "darwin" and os.path.exists("/usr/sbin/taskpolicy") and os.environ.get("SFX_NO_TASKPOLICY") != "1":
                cmd = ["/usr/sbin/taskpolicy", "-b"] + cmd
            env = dict(os.environ)
            if APP_MODE:
                env["SFX_APP"] = "1"
                env["SFX_GEN_MODELS"] = mdir
            err_lines = []
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                     env=env, **L.subproc_kw(background=True))
                with _CREATE_SFX_LOCK:
                    STATE["create_sfx"]["proc"] = p
                for line in p.stdout:
                    line = line.rstrip()
                    if line.startswith("@@"):
                        try:
                            d = json.loads(line[2:])
                        except ValueError:
                            continue
                        with _CREATE_SFX_LOCK:
                            STATE["create_sfx"]["job"].update(
                                phase=d.get("phase"), done=d.get("done") or 0, total=d.get("total") or 1
                            )
                    elif line:
                        err_lines.append(line)
                rc = p.wait()
                if rc == 0 and os.path.isfile(out_json):
                    res = L.read_json(out_json) or {}
                    try:
                        os.remove(out_json)
                    except OSError:
                        pass
                    new_takes = res.get("takes") or []
                    _prepend_created_takes(new_takes)
                    placed_cid = ""
                    if range_spec and new_takes:
                        pc = _place_created_take_at_range(new_takes[0], range_spec)
                        placed_cid = pc["id"] if pc else ""
                    with _CREATE_SFX_LOCK:
                        STATE["create_sfx"]["job"].update(
                            running=False, phase="done", error=None,
                            placed_cue_id=placed_cid, finished=time.time(),
                        )
                else:
                    msg = (err_lines[-1] if err_lines else "Local AI sound generation stopped (code %d)." % rc)
                    msg = re.sub(r"^RuntimeError:\s*|^ValueError:\s*", "", msg)
                    with _CREATE_SFX_LOCK:
                        STATE["create_sfx"]["job"].update(running=False, phase="error", error=msg, finished=time.time())
            except Exception as e:
                with _CREATE_SFX_LOCK:
                    STATE["create_sfx"]["job"].update(running=False, phase="error", error=str(e), finished=time.time())
            finally:
                with _CREATE_SFX_LOCK:
                    STATE["create_sfx"]["proc"] = None

        threading.Thread(target=_onnx_worker, daemon=True).start()
        return True

    def _cloud_worker():
        try:
            cfg = A.load_settings() if APP_MODE else {}
            api_key = str(cfg.get("elevenlabs_api_key") or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip()

            def _prog(ph, dn, tot):
                with _CREATE_SFX_LOCK:
                    STATE["create_sfx"]["job"].update(phase=ph, done=dn, total=tot)

            takes = FG.generate_cloud_byok_sfx(
                api_key=api_key, prompt=p_clean, duration_s=dur_s, variations=n_vars,
                out_dir=stg, progress=_prog,
            )
            _prepend_created_takes(takes)
            placed_cid = ""
            if range_spec and takes:
                pc = _place_created_take_at_range(takes[0], range_spec)
                placed_cid = pc["id"] if pc else ""
            with _CREATE_SFX_LOCK:
                STATE["create_sfx"]["job"].update(
                    running=False, phase="done", error=None,
                    placed_cue_id=placed_cid, finished=time.time(),
                )
        except Exception as e:
            with _CREATE_SFX_LOCK:
                STATE["create_sfx"]["job"].update(running=False, phase="error", error=str(e), finished=time.time())

    threading.Thread(target=_cloud_worker, daemon=True).start()
    return True


def _ensure_generated_sfx_location_synced():
    """Register `<data_dir>/Generated SFX` as a Search FX library location (if not already present) and trigger sync."""
    if not APP_MODE:
        return False
    gen_root = FG.generated_library_dir(SUPPORT)
    cfg_now = A.load_settings()
    norm_gen = os.path.realpath(gen_root)
    existing = next((x for x in (cfg_now.get("locations") or [])
                     if os.path.realpath(os.path.expanduser(str(x.get("path") or ""))) == norm_gen), None)
    if existing:
        start_sync(True, [existing["id"]])
        return True
    try:
        added_loc = A.add_location(gen_root, "Generated SFX")
        locations_changed([added_loc["id"]])
        return True
    except ValueError:
        start_sync(True)
        return True


def _ensure_cleaned_stems_location_synced():
    """Register `<data_dir>/Cleaned & Stems` as a Search FX library location and trigger incremental sync."""
    if not APP_MODE:
        return False
    clean_root = AC.cleaned_library_dir(SUPPORT)
    cfg_now = A.load_settings()
    norm_cl = os.path.realpath(clean_root)
    existing = next((x for x in (cfg_now.get("locations") or [])
                     if os.path.realpath(os.path.expanduser(str(x.get("path") or ""))) == norm_cl), None)
    if existing:
        start_sync(True, [existing["id"]])
        return True
    try:
        added_loc = A.add_location(clean_root, "Cleaned & Stems")
        locations_changed([added_loc["id"]])
        return True
    except ValueError:
        start_sync(True)
        return True


def _public_clean_job(jm):
    """Strip raw host file paths from a Clean & Split job payload while keeping all waveforms, dB levels & flags."""
    if not isinstance(jm, dict):
        return None
    layers_pub = {}
    for lk, lv in (jm.get("layers") or {}).items():
        if isinstance(lv, dict) and os.path.isfile(lv.get("path") or ""):
            layers_pub[lk] = {k: v for k, v in lv.items() if k != "path"}
    return {
        "id": jm.get("id"),
        "title": jm.get("title"),
        "source_kind": jm.get("source_kind") or "file",
        "source_cue_id": jm.get("source_cue_id") or "",
        "start_s": jm.get("start_s", 0.0),
        "dur": jm.get("dur", 0.0),
        "sr": jm.get("sr", 48000),
        "original_peaks": jm.get("original_peaks") or [],
        "original_rms_db": jm.get("original_rms_db", -70.0),
        "clean_mix_peaks": jm.get("clean_mix_peaks") or [],
        "clean_mix_rms_db": jm.get("clean_mix_rms_db", -70.0),
        "has_stems": bool(jm.get("has_stems")),
        "has_reverb_layer": bool(jm.get("has_reverb_layer")),
        "has_noise_layer": bool(jm.get("has_noise_layer")),
        "keep_stems": list(jm.get("keep_stems") or AC.STEM_KEYS),
        "stem_gains_db": dict(jm.get("stem_gains_db") or {}),
        "denoise": float(jm.get("denoise") or 0.0),
        "dereverb": float(jm.get("dereverb") or 0.0),
        "mix_rev": int(jm.get("mix_rev") or 1),
        "layers": layers_pub,
        "created_at": jm.get("created_at") or 0,
    }


def clean_split_payload():
    with _CLEAN_SPLIT_LOCK:
        job_st = dict(STATE["clean_split"]["job"])
        jobs_pub = []
        for jm in STATE["clean_split"]["jobs"]:
            if isinstance(jm, dict) and os.path.isfile(jm.get("clean_mix_wav") or ""):
                jobs_pub.append(_public_clean_job(jm))
    cs_ready = A.clean_split_ready() if APP_MODE else AC.clean_split_ready(AC.clean_split_model_dir(SUPPORT))
    return {
        "ready": cs_ready,
        "total_mb": AC.CLEAN_SPLIT_TOTAL_MB,
        "install": dict(CLEAN_SPLIT.state) if CLEAN_SPLIT else None,
        "presets": list(AC.CLEAN_PRESETS.values()),
        "job": job_st,
        "jobs": jobs_pub,
    }


def _prepend_clean_job(jm):
    with _CLEAN_SPLIT_LOCK:
        cur = [x for x in STATE["clean_split"]["jobs"]
               if isinstance(x, dict) and x.get("id") != jm.get("id") and os.path.isfile(x.get("clean_mix_wav") or "")]
        STATE["clean_split"]["jobs"] = [jm] + cur[:11]


def start_clean_split_job(source_path, title="", source_kind="file", source_cue_id="",
                          start_s=0.0, max_dur_s=180.0, preset_id="dialogue_only",
                          split_stems=True, keep_stems=None, denoise=0.72, dereverb=0.45):
    sp = os.path.realpath(os.path.abspath(os.path.expanduser(str(source_path or "").strip())))
    if not os.path.isfile(sp):
        raise ValueError("Source audio or video file not found.")
    stg = AC.cleaned_staging_dir(SUPPORT)
    mdir = A.clean_split_dir() if APP_MODE else AC.clean_split_model_dir(SUPPORT)
    if not AC.clean_split_ready(mdir):
        raise RuntimeError("Install the offline Clean & Split AI models (~%d MB, one-time) first." % AC.CLEAN_SPLIT_TOTAL_MB)

    kept = [k for k in (keep_stems if keep_stems is not None else AC.STEM_KEYS) if k in AC.STEM_KEYS]
    with _CLEAN_SPLIT_LOCK:
        old_p = STATE["clean_split"].get("proc")
        if old_p is not None and old_p.poll() is None:
            try:
                old_p.terminate()
            except Exception:
                pass
        STATE["clean_split"]["job"] = {
            "running": True, "phase": "starting", "done": 0, "total": 1,
            "error": None, "title": title or os.path.basename(sp),
            "preset": preset_id, "job_id": "",
            "started": time.time(), "finished": None,
        }

    def _worker():
        out_json = os.path.join(A.cache_dir() if APP_MODE else CACHE, "clean-split-%d.json" % int(time.time() * 1000))
        os.makedirs(os.path.dirname(out_json), exist_ok=True)
        cmd = worker_cmd("audio_clean", [
            "--source", sp,
            "--out-dir", stg,
            "--out-json", out_json,
            "--model-dir", mdir,
            "--start", "%.4f" % float(start_s or 0.0),
            "--max-dur", "%.4f" % float(max_dur_s or 180.0),
            "--split-stems", "1" if split_stems else "0",
            "--keep-stems", ",".join(kept),
            "--denoise", "%.3f" % float(denoise or 0.0),
            "--dereverb", "%.3f" % float(dereverb or 0.0),
            "--title", str(title or os.path.splitext(os.path.basename(sp))[0]),
        ])
        if sys.platform == "darwin" and os.path.exists("/usr/sbin/taskpolicy") and os.environ.get("SFX_NO_TASKPOLICY") != "1":
            cmd = ["/usr/sbin/taskpolicy", "-b"] + cmd
        env = dict(os.environ)
        if APP_MODE:
            env["SFX_APP"] = "1"
            env["SFX_CLEAN_MODELS"] = mdir
        err_lines = []
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                 env=env, **L.subproc_kw(background=True))
            with _CLEAN_SPLIT_LOCK:
                STATE["clean_split"]["proc"] = p
            for line in p.stdout:
                line = line.rstrip()
                if line.startswith("@@"):
                    try:
                        d = json.loads(line[2:])
                    except ValueError:
                        continue
                    with _CLEAN_SPLIT_LOCK:
                        STATE["clean_split"]["job"].update(
                            phase=d.get("phase"), done=d.get("done") or 0, total=max(1, int(d.get("total") or 1))
                        )
                elif line:
                    err_lines.append(line)
            rc = p.wait()
            if rc == 0 and os.path.isfile(out_json):
                res = L.read_json(out_json) or {}
                try:
                    os.remove(out_json)
                except OSError:
                    pass
                jm = res.get("job")
                if isinstance(jm, dict):
                    jm["source_kind"] = source_kind
                    jm["source_cue_id"] = source_cue_id
                    _prepend_clean_job(jm)
                    with _CLEAN_SPLIT_LOCK:
                        STATE["clean_split"]["job"].update(
                            running=False, phase="done", error=None,
                            job_id=jm.get("id") or "", finished=time.time(),
                        )
                else:
                    with _CLEAN_SPLIT_LOCK:
                        STATE["clean_split"]["job"].update(
                            running=False, phase="error", error="Clean & Split returned an empty job.", finished=time.time(),
                        )
            else:
                msg = (err_lines[-1] if err_lines else "Audio cleaning stopped (code %d)." % rc)
                msg = re.sub(r"^RuntimeError:\s*|^ValueError:\s*", "", msg)
                with _CLEAN_SPLIT_LOCK:
                    STATE["clean_split"]["job"].update(running=False, phase="error", error=msg, finished=time.time())
        except Exception as e:
            with _CLEAN_SPLIT_LOCK:
                STATE["clean_split"]["job"].update(running=False, phase="error", error=str(e), finished=time.time())
        finally:
            with _CLEAN_SPLIT_LOCK:
                STATE["clean_split"]["proc"] = None

    threading.Thread(target=_worker, daemon=True).start()
    return True


def _validate_spot_sound_source(index, req_source):
    """Validate requested video sound_source against connected library + Local AI + Cloud BYOK availability.
    Returns (resolved_source, err_payload_or_None)."""
    ssrc = str(req_source or "smart").strip().lower()
    if ssrc not in FG.VALID_SOUND_SOURCES:
        ssrc = "smart"
    has_lib = bool(index is not None and len(index.recs) > 0)
    ai_ready = A.sfxgen_ready() if APP_MODE else FG.sfxgen_ready(FG.sfxgen_model_dir(SUPPORT))
    cfg = A.load_settings() if APP_MODE else {}
    cloud_ready = bool(str(cfg.get("elevenlabs_api_key") or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip())

    if ssrc == "library" and not has_lib:
        return ssrc, {
            "ok": False,
            "error": "Add at least one sound library folder first, or switch Sound Source to Smart Fill / AI Create.",
        }
    if ssrc == "create_forge" and not has_lib:
        if ai_ready or cloud_ready:
            return "create_ai", None
        return ssrc, {
            "ok": False,
            "needs_local_ai": True,
            "error": "Forge All layers recordings from your library. Add a sound folder, or install Offline Local AI (~%d MB) to generate all video sounds from scratch." % FG.SFXGEN_TOTAL_MB,
        }
    if ssrc == "create_ai" and not (ai_ready or cloud_ready):
        return ssrc, {
            "ok": False,
            "needs_local_ai": True,
            "error": "Install Offline Local AI (~%d MB) or add an ElevenLabs key in Create -> Cloud Studio to generate all video sounds with AI." % FG.SFXGEN_TOTAL_MB,
        }
    if ssrc == "smart" and not has_lib and not (ai_ready or cloud_ready):
        return ssrc, {
            "ok": False,
            "needs_local_ai": True,
            "error": "No sound library folder connected yet — install Offline Local AI (~%d MB) to generate all sounds for your video automatically, or add a sound folder." % FG.SFXGEN_TOTAL_MB,
        }
    return ssrc, None


def start_spot_job(video_path, mode="auto", density="balanced", design_style="auto", sound_source="smart"):
    vp = os.path.realpath(os.path.abspath(os.path.expanduser(str(video_path or "").strip())))
    SP.probe_video(vp)  # validate immediately before spawning background worker
    req_style = str(design_style or "auto").strip().lower()
    if req_style != "auto" and req_style not in SP.SOUND_DESIGN_STYLES_BY_ID:
        req_style = "auto"
    req_src = str(sound_source or "smart").strip().lower()
    if req_src not in FG.VALID_SOUND_SOURCES:
        req_src = "smart"
    if APP_MODE:
        A.set_spot_settings(spot_sound_source=req_src)
    with _SPOT_LOCK:
        old_p = STATE["spot"].get("proc")
        if old_p is not None and old_p.poll() is None:
            try:
                old_p.terminate()
            except Exception:
                pass
        STATE["spot"]["job"] = {
            "running": True, "phase": "starting", "done": 0, "total": 1,
            "error": None, "video": os.path.basename(vp), "design_style": req_style,
            "sound_source": req_src,
            "started": time.time(), "finished": None,
        }
        STATE["spot"]["last_export"] = None

    def _worker():
        out_json = os.path.join(A.cache_dir() if APP_MODE else CACHE, "spot-result-%d.json" % int(time.time() * 1000))
        os.makedirs(os.path.dirname(out_json), exist_ok=True)
        cmd = worker_cmd("spotter", [
            "--video", vp, "--out", out_json, "--mode", mode,
            "--density", density, "--style", req_style, "--sound-source", req_src,
        ])
        if sys.platform == "darwin" and os.path.exists("/usr/sbin/taskpolicy") and os.environ.get("SFX_NO_TASKPOLICY") != "1":
            cmd = ["/usr/sbin/taskpolicy", "-b"] + cmd
        env = dict(os.environ)
        if APP_MODE:
            env["SFX_APP"] = "1"
            env["SFX_MODELS"] = os.environ.get("SFX_MODELS") or A.model_dir()
            env["SFX_VISION_MODELS"] = os.environ.get("SFX_VISION_MODELS") or A.vision_dir()
            env["SFX_GEN_MODELS"] = os.environ.get("SFX_GEN_MODELS") or A.sfxgen_dir()
            env["SFX_CONDUCTOR_MODELS"] = os.environ.get("SFX_CONDUCTOR_MODELS") or A.conductor_dir()
        err_lines = []
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                 env=env, **L.subproc_kw(background=True))
            with _SPOT_LOCK:
                STATE["spot"]["proc"] = p
            for line in p.stdout:
                line = line.rstrip()
                if line.startswith("@@"):
                    try:
                        d = json.loads(line[2:])
                    except ValueError:
                        continue
                    with _SPOT_LOCK:
                        STATE["spot"]["job"].update(phase=d.get("phase"), done=d.get("done") or 0, total=d.get("total") or 1)
                elif line:
                    err_lines.append(line)
            rc = p.wait()
            if rc == 0 and os.path.isfile(out_json):
                sess = L.read_json(out_json)
                try:
                    os.remove(out_json)
                except OSError:
                    pass
                _save_spot_session(sess)
                if isinstance(sess, dict) and int(sess.get("created_sfx_stems") or 0) > 0:
                    _ensure_generated_sfx_location_synced()
                with _SPOT_LOCK:
                    STATE["spot"]["job"].update(running=False, phase="done", error=None, finished=time.time())
            else:
                msg = (err_lines[-1] if err_lines else "Video spotting stopped (code %d)." % rc)
                msg = re.sub(r"^RuntimeError:\s*|^ValueError:\s*", "", msg)
                with _SPOT_LOCK:
                    STATE["spot"]["job"].update(running=False, phase="error", error=msg, finished=time.time())
        except Exception as e:
            with _SPOT_LOCK:
                STATE["spot"]["job"].update(running=False, phase="error", error=str(e), finished=time.time())
        finally:
            with _SPOT_LOCK:
                STATE["spot"]["proc"] = None

    threading.Thread(target=_worker, daemon=True).start()
    return True


def start_respot_job(sess, scope="other_tracks", lanes=None, in_time=None, out_time=None,
                     sound_source="smart", steering_prompt="", keep_approved=True,
                     replan_cues=True, density=None, design_style=None, mode="auto",
                     preferred_create_engine=None):
    """Run cohesive Smart Re-Spot (selective lanes/range + rejection memory + library match + AI synthesis)
    in the isolated Efficiency-core background worker with full `⌘Z` Undo history."""
    if not isinstance(sess, dict) or not isinstance(sess.get("video"), dict):
        raise ValueError("No spotted video session to re-spot.")
    prev_sess = copy.deepcopy(sess)
    req_src = str(sound_source or sess.get("sound_source") or "smart").strip().lower()
    if req_src not in FG.VALID_SOUND_SOURCES:
        req_src = "smart"
    if APP_MODE:
        A.set_spot_settings(spot_sound_source=req_src)
    vp_name = os.path.basename((sess.get("video") or {}).get("path") or (sess.get("video") or {}).get("name") or "Episode")
    req_style = str(design_style or sess.get("design_style") or "auto").strip().lower()

    with _SPOT_LOCK:
        old_p = STATE["spot"].get("proc")
        if old_p is not None and old_p.poll() is None:
            try:
                old_p.terminate()
            except Exception:
                pass
        STATE["spot"]["job"] = {
            "running": True, "phase": "starting", "done": 0, "total": 1,
            "error": None, "video": vp_name, "design_style": req_style,
            "sound_source": req_src, "is_respot": True, "scope": scope,
            "lanes": list(lanes or []),
            "started": time.time(), "finished": None,
        }
        STATE["spot"]["last_export"] = None

    def _worker():
        cdir = A.cache_dir() if APP_MODE else CACHE
        os.makedirs(cdir, exist_ok=True)
        ts_ms = int(time.time() * 1000)
        in_json = os.path.join(cdir, "respot-req-%d.json" % ts_ms)
        out_json = os.path.join(cdir, "respot-out-%d.json" % ts_ms)
        L.write_json(in_json, {
            "session": prev_sess,
            "scope": scope,
            "lanes": list(lanes) if lanes else None,
            "in_time": in_time,
            "out_time": out_time,
            "sound_source": req_src,
            "steering_prompt": str(steering_prompt or "").strip(),
            "keep_approved": bool(keep_approved),
            "replan_cues": bool(replan_cues),
            "density": density,
            "design_style": design_style,
            "mode": mode,
            "preferred_create_engine": preferred_create_engine,
        })
        cmd = worker_cmd("spotter", [
            "--respot-in", in_json, "--out", out_json, "--sound-source", req_src,
        ])
        if sys.platform == "darwin" and os.path.exists("/usr/sbin/taskpolicy") and os.environ.get("SFX_NO_TASKPOLICY") != "1":
            cmd = ["/usr/sbin/taskpolicy", "-b"] + cmd
        env = dict(os.environ)
        if APP_MODE:
            env["SFX_APP"] = "1"
            env["SFX_MODELS"] = os.environ.get("SFX_MODELS") or A.model_dir()
            env["SFX_VISION_MODELS"] = os.environ.get("SFX_VISION_MODELS") or A.vision_dir()
            env["SFX_GEN_MODELS"] = os.environ.get("SFX_GEN_MODELS") or A.sfxgen_dir()
            env["SFX_CONDUCTOR_MODELS"] = os.environ.get("SFX_CONDUCTOR_MODELS") or A.conductor_dir()
        err_lines = []
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                 env=env, **L.subproc_kw(background=True))
            with _SPOT_LOCK:
                STATE["spot"]["proc"] = p
            for line in p.stdout:
                line = line.rstrip()
                if line.startswith("@@"):
                    try:
                        d = json.loads(line[2:])
                    except ValueError:
                        continue
                    with _SPOT_LOCK:
                        STATE["spot"]["job"].update(phase=d.get("phase"), done=d.get("done") or 0, total=d.get("total") or 1)
                elif line:
                    err_lines.append(line)
            rc = p.wait()
            if rc == 0 and os.path.isfile(out_json):
                new_sess = L.read_json(out_json)
                _save_spot_session(new_sess, push_history=True, prev_sess=prev_sess)
                last_rsp = (new_sess or {}).get("last_respot") or {}
                if int(last_rsp.get("created_stems") or 0) > 0:
                    _ensure_generated_sfx_location_synced()
                with _SPOT_LOCK:
                    STATE["spot"]["job"].update(
                        running=False, phase="done", error=None,
                        last_respot=last_rsp, finished=time.time(),
                    )
            else:
                msg = (err_lines[-1] if err_lines else "Smart Re-Spot stopped (code %d)." % rc)
                msg = re.sub(r"^RuntimeError:\s*|^ValueError:\s*", "", msg)
                with _SPOT_LOCK:
                    STATE["spot"]["job"].update(running=False, phase="error", error=msg, finished=time.time())
        except Exception as e:
            with _SPOT_LOCK:
                STATE["spot"]["job"].update(running=False, phase="error", error=str(e), finished=time.time())
        finally:
            for tmp_p in (in_json, out_json):
                try:
                    if os.path.isfile(tmp_p):
                        os.remove(tmp_p)
                except OSError:
                    pass
            with _SPOT_LOCK:
                STATE["spot"]["proc"] = None

    threading.Thread(target=_worker, daemon=True).start()
    return True


def switch_library():
    """After the library folder changes: read the index against the new folder, then look for what's new there."""
    load_index()
    L.note_where()
    STATE["changes"] = None
    threading.Thread(target=check_changes, daemon=True).start()


def _changes_view(ch):
    v = {k: ch.get(k) for k in ("ok", "error", "new", "changed", "removed", "unlistened", "where",
                                 "on_disk", "stable", "lock", "model", "checked_at")}
    v["pending"] = needs_sync(ch)
    v["needs_ok"] = needs_sync(ch) and not safe_for_auto(ch)
    return v


def _reports_dir_of(loc):
    idx = loc["index"]
    base = (os.path.join(os.path.dirname(idx), "reports")
            if os.path.basename(os.path.dirname(idx)) == L.APP_DIRNAME
            else os.path.join(idx, "reports"))
    return L.healthy_reports_dir(base)


def locations_payload(index):
    """Every location the person added, connected or not, with what the app knows about it."""
    out = []
    chs = STATE.get("changes") or {}
    sy = STATE["sync"]
    has = index.has_audio if index is not None else None
    for loc in A.load_settings()["locations"]:
        rows = index.rows_of.get(loc["name"], []) if index is not None and index.multi else []
        loaded = index is not None and loc["name"] in index.by_key
        d = {"id": loc["id"], "name": loc["name"], "path": loc["path"], "enabled": loc.get("enabled", True),
             "online": A.online(loc), "loaded": loaded, "index_how": loc.get("index_how"), "files": len(rows),
             "with_audio": int(has[rows].sum()) if has is not None and rows else 0,
             "syncing": bool(sy["running"] and sy.get("loc") == loc["id"]), "queued": loc["id"] in STATE["queue"],
             "report": os.path.exists(os.path.join(_reports_dir_of(loc), "library-check.html")),
             "last": (sy.get("last") or {}).get(loc["id"])}
        if isinstance(chs, dict) and chs.get(loc["id"]):
            d["changes"] = _changes_view(chs[loc["id"]])
        out.append(d)
    return out


def status_payload(index):
    s = index.stats()
    s["pulls"] = len(_starred_indices(index))
    if APP_MODE:
        cfg = A.load_settings()
        batt = on_battery()
        s["app"] = True
        s["app_version"] = A.app_version()
        s["channel"] = A.app_channel()
        s["app_name"] = A.app_display_name()
        s["onboarding_done"] = bool(cfg.get("onboarding_done"))
        s["on_battery"] = batt
        s["battery_paused"] = bool(STATE.get("battery_paused") and batt)
        s["locations"] = locations_payload(index)
        s["code_version"] = CODE_VERSION
        s["update_ready"] = False
        s["version"] = STATE["version"]
        s["auto"] = STATE["auto"]
        s["model"] = L.Clap.audio_available()
        s["model_install"] = dict(MODEL.state) if MODEL else None
        s["model_from_drive"] = bool(not s["model"] and A.drive_model(cfg["locations"]))
        s["model_update"] = MODEL_UPD.refresh_local() if MODEL_UPD else None
        s["vision_model"] = A.vision_ready()
        s["vision_install"] = dict(VISION.state) if VISION else None
        s["sfxgen_model"] = A.sfxgen_ready()
        s["sfxgen_install"] = dict(SFXGEN.state) if SFXGEN else None
        s["create_sfx_running"] = bool(STATE["create_sfx"]["job"].get("running"))
        s["clean_split_model"] = A.clean_split_ready()
        s["clean_split_install"] = dict(CLEAN_SPLIT.state) if CLEAN_SPLIT else None
        s["clean_split_running"] = bool(STATE["clean_split"]["job"].get("running"))
        s["conductor_model"] = A.conductor_ready()
        s["conductor_total_mb"] = CD.CONDUCTOR_TOTAL_MB
        s["conductor_install"] = dict(CONDUCTOR.state) if CONDUCTOR else None
        s["editor"] = A.editor_settings_public(cfg)
        s["theme"] = A.theme_settings_public(cfg)
        s["workspace"] = A.workspace_settings_public(cfg)
        s["shortcuts"] = A.shortcuts_settings_public(cfg)
        s["extensions"] = NX.extensions_status()
        s["studio"] = STUDIO.snapshot(SPOT_SESSION_PATH, cfg)
        s["spot_cues"] = len(((_peek_spot_session() or {}).get("cues")) or [])
        s["spot_running"] = bool(STATE["spot"]["job"].get("running"))
        s["ota"] = OTA.snapshot() if OTA else None
        s["report"] = any(x["report"] for x in s["locations"])
        s["paths_ok"] = 1.0
        sy = dict(STATE["sync"])
        sy["log"] = sy["log"][-3:]
        sy.pop("last", None)
        sy["queue"] = list(STATE["queue"])
        s["sync"] = sy
        return s
    lib = L.resolve_library()
    s["library"] = {"how": lib["how"], "saved": lib["saved"], "missing": lib["missing"],
                    "can_choose": _can_choose_dialog()}
    s["code_version"] = CODE_VERSION
    s["update_ready"] = STATE.get("code_on_disk") not in (None, CODE_VERSION)
    s["version"] = STATE["version"]
    s["auto"] = STATE["auto"]
    s["model"] = L.Clap.audio_available()
    s["report"] = os.path.exists(os.path.join(L.reports_dir(), "library-check.html"))
    sample = index.recs[::max(1, len(index.recs) // 60)][:60]
    s["paths_ok"] = (sum(1 for r in sample if os.path.exists(index.path(r))) / float(len(sample))) if sample else 1.0
    sy = dict(STATE["sync"])
    sy["log"] = sy["log"][-3:]
    s["sync"] = sy
    ch = STATE.get("changes")
    if ch:
        s["changes"] = {k: ch.get(k) for k in ("ok", "error", "new", "changed", "removed", "unlistened", "where",
                                               "on_disk", "stable", "lock", "model", "checked_at")}
        s["changes"]["pending"] = needs_sync(ch)
        s["changes"]["needs_ok"] = needs_sync(ch) and not safe_for_auto(ch)
    return s


# ------------------------------------------------------------------ HTTP
class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "SFXSearch/2"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self._ext_authed():
            self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin") or "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-SFX, X-SFX-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if getattr(self, "_head_only", False):
            return
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _file(self, path, ctype):
        try:
            size = os.path.getsize(path)
        except OSError:
            return self._send(404, {"error": "file not found"})
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if (self.headers.get("Origin") or "").strip().lower() in ("null", "file://") or self._ext_authed():
            self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin") or "*")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()
        if getattr(self, "_head_only", False):
            return
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _rec(self, q):
        index = ix()
        try:
            i = int(q.get("i", ["-1"])[0])
            return index, i, index.recs[i]
        except Exception:
            return index, None, None

    def _ext_authed(self):
        tok = (self.headers.get("X-SFX-Token") or "").strip()
        return bool(tok and tok == EXT_TOKEN)

    def _local(self, post=False):
        """Only this Mac's own page (or local Premiere/Resolve plugin bearing the 0600 runtime token) may use
        the engine. A web page elsewhere can't reach it under another host name (DNS rebinding), and in the app
        can't post without X-SFX: 1 or X-SFX-Token."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("127.0.0.1", "localhost", "::1", ""):
            return False
        if self._ext_authed():
            return True
        if post and APP_MODE:
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin and not (origin.startswith("http://127.0.0.1:") or origin.startswith("http://localhost:")):
                return False
            if self.headers.get("X-SFX") != "1":
                return False
        return True

    def do_OPTIONS(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("127.0.0.1", "localhost", "::1", ""):
            return self._send(403, {"error": "local only"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin") or "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-SFX, X-SFX-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        self._head_only = True
        try:
            return self.do_GET()
        finally:
            self._head_only = False

    def do_GET(self):
        if not self._local():
            return self._send(403, {"error": "local only"})
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        index = ix()
        if u.path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        if u.path == "/":
            touch_active()
            with open(UI, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if u.path.startswith("/fonts/"):
            name = os.path.basename(urllib.parse.unquote(u.path))
            p = os.path.join(HERE, "ui", "fonts", name)
            if name.endswith(".woff2") and os.path.isfile(p):
                with open(p, "rb") as f:
                    return self._send(200, f.read(), "font/woff2")
            return self._send(404, {"error": "not found"})
        if u.path.startswith("/vendor/"):
            name = os.path.basename(urllib.parse.unquote(u.path))
            p = os.path.join(HERE, "ui", "vendor", name)
            if name.endswith(".js") and os.path.isfile(p):
                with open(p, "rb") as f:
                    return self._send(200, f.read(), "application/javascript; charset=utf-8")
            return self._send(404, {"error": "not found"})
        if u.path == "/api/ota" and APP_MODE:
            return self._send(200, OTA.snapshot())
        if u.path == "/api/permissions" and APP_MODE:
            return self._send(200, A.permissions_status())
        if u.path == "/api/theme":
            cfg = A.theme_settings_public() if APP_MODE else {"theme": "neobrutalism", "color_mode": "light", "font_family": "mono", "wallpaper": {"mode": "none", "blur": 14, "dim": 18}}
            return self._send(200, {"ok": True, "theme": cfg})
        if u.path == "/api/workspace":
            ws = A.workspace_settings_public() if APP_MODE else STATE.setdefault("drive_workspace", {"state": {"has_saved": False, "preset": "split"}, "custom_workspaces": []})
            return self._send(200, {"ok": True, "workspace": ws})
        if u.path == "/api/extensions":
            return self._send(200, {"ok": True, "extensions": NX.ensure_installed_extensions_current()})
        if u.path in ("/api/agent", "/api/agent/schema"):
            touch_active()
            sess_now = _peek_spot_session()
            snap_now = STUDIO.snapshot(SPOT_SESSION_PATH, A.load_settings() if APP_MODE else {})
            return self._send(200, AG.build_schema(index=index, studio_snap=snap_now, sess=sess_now, daemon_live=True))
        if u.path == "/api/studio":
            touch_active()
            _peek_spot_session()
            return self._send(200, {"ok": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, A.load_settings() if APP_MODE else {}), "spot": spot_payload()})
        if u.path == "/api/spot":
            touch_active()
            return self._send(200, spot_payload())
        if u.path == "/api/create_sfx":
            touch_active()
            return self._send(200, dict(ok=True, **create_sfx_payload()))
        if u.path == "/api/clean_split":
            touch_active()
            return self._send(200, dict(ok=True, **clean_split_payload()))
        if u.path == "/api/conductor":
            touch_active()
            c_dir = A.conductor_dir() if APP_MODE else CD.conductor_model_dir(SUPPORT)
            cfg = A.spot_settings_public() if APP_MODE else {"conductor_mode": "auto", "has_gemini_key": bool(os.environ.get("SFX_GEMINI_API_KEY"))}
            return self._send(200, {
                "ok": True,
                "ready": A.conductor_ready() if APP_MODE else CD.conductor_ready(c_dir),
                "neural_ready": CD.conductor_ready(c_dir, require_full_weights=True),
                "total_mb": CD.CONDUCTOR_TOTAL_MB,
                "install": dict(CONDUCTOR.state) if CONDUCTOR else None,
                "settings": cfg,
            })
        if u.path == "/clean_split_audio":
            touch_active()
            jid = (q.get("job", [""])[0] or "").strip()
            layer = (q.get("layer", ["clean_mix"])[0] or "clean_mix").strip().lower()
            with _CLEAN_SPLIT_LOCK:
                jm = next((x for x in STATE["clean_split"]["jobs"] if x.get("id") == jid), None)
            if not jm:
                return self._send(404, {"error": "clean job not found"})
            if layer == "original":
                tp = jm.get("original_wav") or ""
            elif layer == "clean_mix":
                tp = jm.get("clean_mix_wav") or ""
            else:
                tp = ((jm.get("layers") or {}).get(layer) or {}).get("path") or ""
            if tp and os.path.isfile(tp):
                return self._file(tp, "audio/wav")
            return self._send(404, {"error": "layer audio not found"})
        if u.path == "/guide_override_audio":
            touch_active()
            sess = _peek_spot_session()
            gp = str((sess or {}).get("guide_override_path") or "").strip()
            if gp and os.path.isfile(gp):
                return self._file(gp, "audio/wav")
            return self._send(404, {"error": "no guide override"})
        if u.path == "/created_sfx_audio":
            touch_active()
            tid = (q.get("id", [""])[0] or "").strip()
            with _CREATE_SFX_LOCK:
                tk = next((t for t in STATE["create_sfx"]["takes"] if t.get("id") == tid), None)
            tp = (tk or {}).get("saved_path") or (tk or {}).get("path") or ""
            if tp and os.path.isfile(tp):
                return self._file(tp, "audio/wav")
            return self._send(404, {"error": "file not found"})
        if u.path == "/api/guide_peaks":
            touch_active()
            sess = _peek_spot_session()
            gp = str((sess or {}).get("guide_override_path") or "").strip()
            vp = gp if (gp and os.path.isfile(gp)) else (((sess or {}).get("video") or {}).get("path") or "")
            try:
                bins = int(q.get("bins", ["240"])[0] or 240)
            except ValueError:
                bins = 240
            cdir = os.path.join(A.cache_dir() if APP_MODE else CACHE, "guide_peaks")
            pk_data = ST.extract_guide_peaks(vp, bins=bins, cache_dir=cdir)
            return self._send(200, dict(
                ok=True,
                overridden=bool(gp and os.path.isfile(gp)),
                override_label=str((sess or {}).get("guide_override_label") or ""),
                guide_muted=bool((sess or {}).get("guide_muted")),
                **pk_data,
            ))
        if u.path == "/spot_video":
            touch_active()
            sess = _peek_spot_session()
            vp = ((sess or {}).get("video") or {}).get("path") or ""
            if not vp or not _check_video_online_cached(vp):
                return self._send(404, {"error": "video not found"})
            if q.get("proxy", [""])[0] == "1":
                px = _spot_video_proxy_path(vp)
                if px and os.path.isfile(px):
                    return self._file(px, "video/mp4")
            ext = os.path.splitext(vp)[1].lower()
            return self._file(vp, VIDEO_MIME.get(ext, "video/mp4"))
        if u.path == "/spot_clip_audio":
            touch_active()
            try:
                s_in = float(q.get("start", ["0"])[0] or 0.0)
                dur_s = float(q.get("dur", ["15"])[0] or 15.0)
            except ValueError:
                s_in, dur_s = 0.0, 15.0
            cid_q = (q.get("cid", [""])[0] or "").strip()
            if cid_q:
                sess_c = _peek_spot_session()
                cue_c = next((c for c in ((sess_c or {}).get("cues") or []) if c.get("id") == cid_q), None)
                cands_c = (cue_c or {}).get("candidates") or []
                cand_c = cands_c[min(max(0, int((cue_c or {}).get("selected") or 0)), len(cands_c) - 1)] if cands_c else None
                cp_c = (cand_c or {}).get("path") or ""
                if cp_c and os.path.isfile(cp_c):
                    wav_b = _spot_clip_wav_bytes(cp_c, s_in, dur_s)
                    if wav_b:
                        return self._send(200, wav_b, "audio/wav")
                    return self._file(cp_c, "audio/wav")
                return self._send(404, {"error": "file not found"})
            if index is None:
                return self._send(503, {"error": "loading"})
            index, i, r = self._rec(q)
            if r is None or not os.path.exists(index.path(r)):
                return self._send(404, {"error": "file not found"})
            wav_b = _spot_clip_wav_bytes(index.path(r), s_in, dur_s)
            if wav_b:
                return self._send(200, wav_b, "audio/wav")
            p = preview_path(index, r)
            if p:
                return self._file(p, "audio/wav")
            return self._file(index.path(r), L.MIME.get(r.get("ext", "wav"), "application/octet-stream"))
        if index is None:
            return self._send(503, {"error": "loading"})
        if u.path == "/api/status":
            if q.get("active", [""])[0] == "1":
                touch_active()
            return self._send(200, status_payload(index))
        if u.path == "/api/facets":
            mode = q.get("mode", [""])[0] or None
            loc = q.get("loc", [""])[0] or None
            return self._send(200, {"folders": L.folder_tree(index.recs, mode, loc), "version": STATE["version"],
                                    "locations": [x["key"] for x in index.sources] if index.multi else []})
        if u.path == "/api/locations":
            if not APP_MODE:
                return self._send(404, {"error": "only in the Mac app"})
            return self._send(200, {"locations": locations_payload(index)})
        if u.path == "/api/search":
            touch_active()
            qq = q.get("q", [""])[0]
            k = min(200, int(q.get("k", ["60"])[0]))
            hits = index.search(qq, k, parse_filters(q), explain=True) if qq.strip() else []
            pset = _pull_keys_set()
            return self._send(200, {"q": qq, "results": [item(index, h, pset) for h in hits]})
        if u.path == "/api/similar":
            touch_active()
            index, i, r = self._rec(q)
            if r is None:
                return self._send(404, {"error": "not found"})
            hits = index.similar(i, 60, parse_filters(q))
            pset = _pull_keys_set()
            return self._send(200, {"like": item(index, {"i": i}, pset), "results": [item(index, h, pset) for h in hits]})
        if u.path == "/api/pulls":
            touch_active()
            pset = _pull_keys_set()
            idxs = _starred_indices(index)
            return self._send(200, {"results": [item(index, {"i": i}, pset) for i in idxs], "pulls": len(idxs)})
        if u.path == "/api/peaks":
            touch_active()
            index, i, r = self._rec(q)
            if r is None or not os.path.exists(index.path(r)):
                return self._send(404, {"error": "file not found"})
            return self._send(200, {"peaks": peaks_for(index, r)})
        if u.path == "/audio":
            touch_active()
            index, i, r = self._rec(q)
            if r is None or not os.path.exists(index.path(r)):
                return self._send(404, {"error": "file not found"})
            return self._file(index.path(r), L.MIME.get(r.get("ext", "wav"), "application/octet-stream"))
        if u.path == "/preview":
            touch_active()
            index, i, r = self._rec(q)
            if r is None:
                return self._send(404, {"error": "not found"})
            p = preview_path(index, r)
            if not p:
                return self._send(500, {"error": "could not convert"})
            return self._file(p, "audio/wav")
        if u.path == "/report":
            if APP_MODE:
                try:
                    loc = A.get_location(A.load_settings(), q.get("loc", [""])[0])
                except ValueError:
                    return self._send(404, "No such location", "text/plain")
                p = os.path.join(_reports_dir_of(loc), "library-check.html")
            else:
                p = os.path.join(L.healthy_reports_dir(L.reports_dir()), "library-check.html")
            if os.path.exists(p):
                with open(p, "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            return self._send(404, "No report yet", "text/plain")
        return self._send(404, {"error": "unknown"})

    def do_POST(self):
        if not self._local(post=True):
            return self._send(403, {"error": "local only"})
        touch_active()
        u = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        if u.path == "/api/ota" and APP_MODE:
            act = body.get("action") or "check"
            if act == "check":
                res = OTA.check(force=bool(body.get("force", True)))
                return self._send(200, {"ok": True, "ota": res})
            if act == "install":
                try:
                    started = OTA.start_install(on_ready_to_quit=_trigger_ota_quit)
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e), "ota": OTA.snapshot()})
                return self._send(200, {"ok": True, "started": started, "ota": OTA.snapshot()})
            return self._send(400, {"error": "unknown ota action"})
        if u.path == "/api/permissions" and APP_MODE:
            act = body.get("action") or "status"
            if act == "onboarding_done":
                done = A.set_onboarding_done(bool(body.get("done", True)))
                return self._send(200, {"ok": True, "onboarding_done": done, "permissions": A.permissions_status()})
            if act == "open_privacy":
                which = body.get("pane") or "files"
                if sys.platform == "darwin":
                    pane_url = (
                        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
                        if which == "accessibility"
                        else "x-apple.systempreferences:com.apple.preference.security?Privacy_FilesAndFolders"
                    )
                    subprocess.Popen(["open", pane_url])
                elif sys.platform == "win32":
                    pane_url = "ms-settings:privacy-microphone" if which == "microphone" else "ms-settings:privacy-broadfilesystemaccess"
                    try:
                        if hasattr(os, "startfile"):
                            os.startfile(pane_url)  # type: ignore[attr-defined]
                    except Exception:
                        pass
                return self._send(200, {"ok": True})
            if act == "grant_drive":
                if not _can_choose_dialog():
                    return self._send(200, {"ok": False, "can_choose": False})
                start_vol = "/Volumes" if sys.platform == "darwin" else None
                p, err = choose_folder(start_vol, "Select an external drive or sound folder so Search FX can index it")
                if err:
                    return self._send(200, {"ok": False, "error": err, "permissions": A.permissions_status()})
                return self._send(200, {"ok": True, "chosen": p, "cancelled": not p, "permissions": A.permissions_status()})
            return self._send(200, {"ok": True, "permissions": A.permissions_status()})
        if u.path == "/api/vision_model" and APP_MODE:
            folder = body.get("folder")
            if body.get("choose"):
                if not _can_choose_dialog():
                    return self._send(200, {"ok": False, "can_choose": False})
                folder, err = choose_folder(None, "Choose the folder holding the Search FX local vision model")
                if err:
                    return self._send(200, {"ok": False, "can_choose": False, "error": err})
                if not folder:
                    return self._send(200, {"ok": False, "cancelled": True})
            if A.vision_ready() and not folder:
                return self._send(200, {"ok": True, "ready": True, "state": VISION.state})
            try:
                started = VISION.start(folder=folder)
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "started": started, "state": VISION.state})
        if u.path == "/api/sfxgen_model" and APP_MODE:
            folder = body.get("folder")
            if body.get("choose"):
                if not _can_choose_dialog():
                    return self._send(200, {"ok": False, "can_choose": False})
                folder, err = choose_folder(None, "Choose the folder holding the Search FX offline SFX generator ONNX model")
                if err:
                    return self._send(200, {"ok": False, "can_choose": False, "error": err})
                if not folder:
                    return self._send(200, {"ok": False, "cancelled": True})
            if A.sfxgen_ready() and not folder:
                return self._send(200, {"ok": True, "ready": True, "state": SFXGEN.state})
            try:
                started = SFXGEN.start(folder=folder)
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "started": started, "state": SFXGEN.state})
        if u.path == "/api/clean_split_model" and APP_MODE:
            folder = body.get("folder")
            if body.get("choose"):
                if not _can_choose_dialog():
                    return self._send(200, {"ok": False, "can_choose": False})
                folder, err = choose_folder(None, "Choose the folder holding the Clean & Split ONNX audio models")
                if err:
                    return self._send(200, {"ok": False, "can_choose": False, "error": err})
                if not folder:
                    return self._send(200, {"ok": False, "cancelled": True})
            if A.clean_split_ready() and not folder:
                return self._send(200, {"ok": True, "ready": True, "state": CLEAN_SPLIT.state})
            try:
                started = CLEAN_SPLIT.start(folder=folder)
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "started": started, "state": CLEAN_SPLIT.state})
        if u.path == "/api/conductor_model" and APP_MODE:
            folder = body.get("folder")
            if body.get("choose"):
                if not _can_choose_dialog():
                    return self._send(200, {"ok": False, "can_choose": False})
                folder, err = choose_folder(None, "Choose the folder holding the Search FX AI Conductor ONNX model")
                if err:
                    return self._send(200, {"ok": False, "can_choose": False, "error": err})
                if not folder:
                    return self._send(200, {"ok": False, "cancelled": True})
            if A.conductor_ready() and not folder:
                return self._send(200, {"ok": True, "ready": True, "state": CONDUCTOR.state})
            try:
                started = CONDUCTOR.start(folder=folder)
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "started": started, "state": CONDUCTOR.state})
        if u.path == "/api/editor" and APP_MODE:
            act = body.get("action") or "status"
            if act == "status":
                return self._send(200, {"ok": True, "editor": A.editor_settings_public()})
            if act == "clear_project":
                ed = A.set_editor_settings(project_sfx_dir="")
                return self._send(200, {"ok": True, "editor": ed})
            if act == "reveal_project":
                pdir, _ = A.active_project_sfx_dir()
                L.open_folder(pdir)
                return self._send(200, {"ok": True, "path": pdir, "editor": A.editor_settings_public()})
            if act == "set":
                pdir = body.get("project_sfx_dir")
                if body.get("choose"):
                    if not _can_choose_dialog():
                        return self._send(200, {"ok": False, "can_choose": False})
                    pdir, err = choose_folder(None, "Choose your editing project's SFX folder (every dropped sound or sub-clip saves cleanly here)")
                    if err:
                        return self._send(200, {"ok": False, "can_choose": False, "error": err})
                    if not pdir:
                        return self._send(200, {"ok": False, "cancelled": True})
                try:
                    ed = A.set_editor_settings(
                        project_sfx_dir=pdir,
                        nle_target=body.get("nle_target"),
                        nle_auto_place=body.get("nle_auto_place") if "nle_auto_place" in body else None,
                    )
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, {"ok": True, "editor": ed})
            return self._send(400, {"ok": False, "error": "unknown editor action"})
        if u.path == "/api/theme":
            if APP_MODE:
                th = A.set_theme_settings(
                    theme=body.get("theme"),
                    color_mode=body.get("color_mode"),
                    font_family=body.get("font_family"),
                    wallpaper=body.get("wallpaper"),
                    pair_font=bool(body.get("pair_font", False)),
                )
            else:
                th = {
                    "theme": body.get("theme") or "neobrutalism",
                    "color_mode": body.get("color_mode") or "light",
                    "font_family": body.get("font_family") or "mono",
                    "wallpaper": body.get("wallpaper") or {"mode": "aurora-mesh", "blur": 14, "dim": 18},
                }
            return self._send(200, {"ok": True, "theme": th})
        if u.path == "/api/shortcuts":
            return self.shortcuts_action(body)
        if u.path == "/api/workspace":
            act = str(body.get("action") or "save_state").strip()
            if not APP_MODE:
                dws = STATE.setdefault("drive_workspace", {"state": {"has_saved": False, "preset": "split"}, "custom_workspaces": []})
                if act == "save_state" and isinstance(body.get("state"), dict):
                    dws["state"].update(body["state"])
                    dws["state"]["has_saved"] = True
                return self._send(200, {"ok": True, "workspace": dws})
            try:
                if act == "save_state":
                    patch = body.get("state") if isinstance(body.get("state"), dict) else body
                    ws = A.set_workspace_state(patch)
                    return self._send(200, {"ok": True, "workspace": ws})
                if act == "save_custom":
                    ws, wid = A.save_custom_workspace(
                        name=body.get("name"),
                        layout_state=body.get("state"),
                        ws_id=body.get("id"),
                    )
                    return self._send(200, {"ok": True, "id": wid, "workspace": ws})
                if act in ("update_custom", "rename_custom"):
                    ws = A.update_custom_workspace(
                        ws_id=body.get("id"),
                        layout_state=body.get("state") if act == "update_custom" else None,
                        new_name=body.get("name") if "name" in body else None,
                    )
                    return self._send(200, {"ok": True, "workspace": ws})
                if act == "delete_custom":
                    ws = A.delete_custom_workspace(body.get("id"))
                    return self._send(200, {"ok": True, "workspace": ws})
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(400, {"ok": False, "error": "unknown workspace action"})
        if u.path == "/api/extensions":
            act = body.get("action") or "status"
            base_root = body.get("base_root") if os.environ.get("SFX_ALLOW_TEST_EXT_ROOT") == "1" else None
            if act == "install":
                st = NX.install_extensions(base_root=base_root, enable_csxs_debug=(base_root is None))
                return self._send(200, {"ok": True, "extensions": st})
            if act == "reveal":
                which = body.get("target") or "premiere"
                paths = NX.extension_paths(base_root)
                target_p = paths["resolve_script"] if which == "resolve" else paths["premiere_dir"]
                L.reveal_in_file_manager(target_p)
                return self._send(200, {"ok": True, "path": target_p, "extensions": NX.extensions_status(base_root)})
            return self._send(200, {"ok": True, "extensions": NX.extensions_status(base_root)})
        index = ix()
        if u.path == "/api/spot":
            return self.spot_action(body, index)
        if u.path == "/api/create_sfx":
            return self.create_sfx_action(body, index)
        if u.path == "/api/clean_split":
            return self.clean_split_action(body, index)
        if u.path == "/api/conductor":
            return self.conductor_action(body, index)
        if u.path == "/api/studio":
            return self.studio_action(body, index)
        if u.path == "/api/agent":
            return self.agent_action(body, index)
        if index is None:
            return self._send(503, {"error": "loading"})
        if u.path == "/api/peaks_batch":
            touch_active()
            raw_ids = body.get("indices") or []
            out_pks = {}
            if isinstance(raw_ids, list):
                for raw_i in raw_ids[:96]:
                    try:
                        ii = int(raw_i)
                        rr = index.recs[ii]
                        if os.path.exists(index.path(rr)):
                            out_pks[str(ii)] = peaks_for(index, rr)[:64]
                    except Exception:
                        continue
            return self._send(200, {"ok": True, "peaks": out_pks})
        if u.path == "/api/isolate_hit":
            try:
                r = index.recs[int(body.get("i"))]
            except Exception:
                return self._send(404, {"ok": False, "error": "not found"})
            p = index.path(r)
            if not os.path.isfile(p):
                return self._send(404, {"ok": False, "error": "file not found"})
            pks = peaks_for(index, r)
            around = body.get("around")
            t_in, t_out = L.auto_isolate_hit(pks, float(r.get("dur") or 0.0), float(around) if around is not None else None)
            return self._send(200, {"ok": True, "start": t_in, "end": t_out, "dur": round(t_out - t_in, 3)})
        if u.path == "/api/subclip":
            try:
                r = index.recs[int(body.get("i"))]
            except Exception:
                return self._send(404, {"ok": False, "error": "not found"})
            p = index.path(r)
            if not os.path.isfile(p):
                return self._send(404, {"ok": False, "error": "file not found"})
            if APP_MODE:
                pdir, is_pinned = A.active_project_sfx_dir()
                out_dir = pdir if (is_pinned or body.get("to_project")) else os.path.join(A.cache_dir(), "subclips")
            else:
                out_dir = os.path.join(CACHE, "subclips")
                is_pinned = False
            try:
                clip = L.render_subclip(
                    r, p, out_dir,
                    start_s=body.get("start"),
                    end_s=body.get("end"),
                    semitones=body.get("semitones") or 0.0,
                )
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, dict(ok=True, in_project=is_pinned, **clip))
        if u.path == "/api/nle_drop":
            try:
                r = index.recs[int(body.get("i"))]
            except Exception:
                return self._send(404, {"ok": False, "error": "not found"})
            p = index.path(r)
            if not os.path.isfile(p):
                return self._send(404, {"ok": False, "error": "file not found"})
            pdir, is_pinned = A.active_project_sfx_dir() if APP_MODE else (os.path.join(CACHE, "pulls"), False)
            has_trim = (body.get("start") is not None) or (body.get("end") is not None)
            semi = float(body.get("semitones") or 0.0)
            try:
                if has_trim or abs(semi) >= 0.05:
                    clip = L.render_subclip(r, p, pdir, start_s=body.get("start"), end_s=body.get("end"), semitones=semi)
                    staged = clip["path"]
                elif APP_MODE:
                    staged = A.stage_file_in_project(p, pdir)
                else:
                    os.makedirs(pdir, exist_ok=True)
                    staged = os.path.join(pdir, os.path.basename(p))
                    if not os.path.exists(staged):
                        shutil.copy2(p, staged)
                if body.get("stage_only"):
                    return self._send(200, {"ok": True, "path": staged, "dest_dir": pdir, "project_pinned": is_pinned, "staged_only": True})
                res = A.send_clip_to_nle(staged, target=body.get("target"), auto_place=body.get("auto_place")) if APP_MODE else {
                    "ok": True, "path": staged, "nle": "finder", "nle_name": "Finder", "note": "Copied to pulls folder",
                }
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, dict(res, dest_dir=pdir, project_pinned=is_pinned))
        if u.path == "/api/reveal":
            try:
                r = index.recs[int(body.get("i"))]
            except Exception:
                return self._send(404, {"error": "not found"})
            p = index.path(r)
            L.reveal_in_file_manager(p)
            return self._send(200, {"ok": True, "path": p})
        if u.path == "/api/copy_file":
            try:
                r = index.recs[int(body.get("i"))]
            except Exception:
                return self._send(404, {"error": "not found"})
            p = index.path(r)
            if not os.path.isfile(p):
                return self._send(404, {"error": "file not found"})
            if sys.platform in ("darwin", "win32"):
                if L.copy_file_to_clipboard(p):
                    return self._send(200, {"ok": True, "path": p})
                return self._send(500, {"error": "Couldn't copy file to clipboard"})
            return self._send(200, {"ok": False, "can_copy_file": False, "path": p})
        if u.path == "/api/pulls":
            act = body.get("action") or "toggle"
            if act == "toggle":
                try:
                    r = index.recs[int(body.get("i"))]
                except Exception:
                    return self._send(404, {"error": "not found"})
                k = _pull_key(r)
                with _PULLS_LOCK:
                    rows = _load_pulls()
                    have = any(isinstance(x, dict) and x.get("key") == k for x in rows)
                    want = (not have) if body.get("on") is None else bool(body.get("on"))
                    if want and not have:
                        rows.append({"key": k, "fp": r.get("fp"), "rel": r["rel"], "name": r.get("name"), "at": time.time()})
                    elif not want and have:
                        rows = [x for x in rows if not (isinstance(x, dict) and x.get("key") == k)]
                    _save_pulls(rows)
                return self._send(200, {"ok": True, "starred": want, "pulls": len(_starred_indices(index))})
            if act == "clear":
                _save_pulls([])
                return self._send(200, {"ok": True, "pulls": 0})
            if act == "export":
                dest = body.get("dest")
                if not dest and APP_MODE and body.get("use_project"):
                    pdir, is_pinned = A.active_project_sfx_dir()
                    if is_pinned:
                        dest = pdir
                if body.get("choose") and not dest:
                    if not _can_choose_dialog():
                        return self._send(200, {"ok": False, "can_choose": False})
                    dest, err = choose_folder(None, "Choose a folder to copy your pulled sounds into")
                    if err:
                        return self._send(200, {"ok": False, "can_choose": False, "error": err})
                    if not dest:
                        return self._send(200, {"ok": False, "cancelled": True})
                try:
                    res = _copy_pulls_to(index, dest)
                except (ValueError, OSError) as e:
                    return self._send(400, {"error": str(e)})
                if body.get("reveal", True):
                    L.open_folder(res["dest"])
                return self._send(200, dict(ok=True, **res))
            return self._send(400, {"error": "unknown pulls action"})
        if u.path == "/api/tag":
            try:
                r = index.recs[int(body.get("i"))]
            except Exception:
                return self._send(404, {"error": "not found"})
            tag = re.sub(r"\s+", " ", str(body.get("tag", ""))).strip()[:60]
            if not tag:
                return self._send(400, {"error": "empty tag"})
            remove = bool(body.get("remove"))
            d = L.active_host_dir(index.source_of(r)["idx"])
            os.makedirs(d, exist_ok=True)
            note = {"fp": r.get("fp"), "rel": L.lrel(r), ("untag" if remove else "tag"): tag, "at": time.time(),
                    "by": L.host_id()}
            with open(os.path.join(d, "notes.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(note) + "\n")
            st = os.path.join(d, "state.json")
            s = L.read_json(st, {}) or {}
            s.update(updated_at=time.time(), host=L.host_id())
            L.write_json(st, s)
            tags = r.setdefault("tags", [])
            if remove:
                if tag in tags:
                    tags.remove(tag)
            elif tag not in tags:
                tags.append(tag)
            index.bm25 = L.BM25([L.doc_terms(x) for x in index.recs])
            return self._send(200, {"ok": True, "tags": list(tags)})
        if u.path == "/api/kind":
            # "show this in music / sound effects / both" (or back to automatic), shared with the team like tags
            try:
                r = index.recs[int(body.get("i"))]
            except Exception:
                return self._send(404, {"error": "not found"})
            kind = body.get("kind")
            if kind not in ("music", "sfx", "both", "auto"):
                return self._send(400, {"error": "kind must be music, sfx, both or auto"})
            d = L.active_host_dir(index.source_of(r)["idx"])
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "notes.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"fp": r.get("fp"), "rel": L.lrel(r), "kind": kind, "at": time.time(),
                                    "by": L.host_id()}) + "\n")
            st = os.path.join(d, "state.json")
            s = L.read_json(st, {}) or {}
            s.update(updated_at=time.time(), host=L.host_id())
            L.write_json(st, s)
            for key in (r.get("fp"), r["rel"]):
                if key:
                    if kind == "auto":
                        index.kind_set.pop(key, None)
                    else:
                        index.kind_set[key] = kind
            index.classify()
            return self._send(200, {"ok": True, "type": r["type"], "type_how": r["type_how"],
                                    "kinds": {"sfx": index.n_sfx, "music": index.n_music}})
        if u.path == "/api/check":
            if APP_MODE:
                check_changes_app()
            else:
                check_changes()
            return self._send(200, {"ok": True, "status": status_payload(ix())})
        if u.path in ("/api/sync", "/api/rescan"):
            if APP_MODE:
                ids = [body["id"]] if body.get("id") else None
                if ids is None and body.get("pending"):  # only the locations that have something to do
                    if not STATE.get("changes"):
                        check_changes_app()
                    ids = [k for k, ch in (STATE.get("changes") or {}).items() if needs_sync(ch)]
                    if not ids:
                        check_changes_app()
                        ids = [k for k, ch in (STATE.get("changes") or {}).items() if needs_sync(ch)]
                started = start_sync(manual=True, loc_ids=ids)
            else:
                started = start_sync(manual=True)
            return self._send(200, {"ok": True, "started": started})
        if u.path == "/api/locations" and APP_MODE:
            return self.locations_action(body)
        if u.path == "/api/model" and APP_MODE:
            act = body.get("action")
            if act == "check_update":
                res = MODEL_UPD.check(force=bool(body.get("force", True)))
                return self._send(200, {"ok": True, "model_update": res})
            if act == "update":
                try:
                    started = MODEL.start(A.load_settings()["locations"], on_done=model_updated,
                                          update=True, remote_meta=MODEL_UPD.remote_meta)
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, {"ok": True, "started": started, "state": MODEL.state})
            folder = body.get("folder")
            if body.get("choose"):
                if not _can_choose_dialog():
                    return self._send(200, {"ok": False, "can_choose": False})
                folder, err = choose_folder(None, "Choose the folder holding the Search FX listening model")
                if err:
                    return self._send(200, {"ok": False, "can_choose": False, "error": err})
                if not folder:
                    return self._send(200, {"ok": False, "cancelled": True})
            if L.Clap.audio_available() and not folder:
                return self._send(200, {"ok": True, "ready": True})
            try:
                started = MODEL.start(A.load_settings()["locations"], on_done=model_installed, folder=folder,
                                      force_download=bool(body.get("download")))
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "started": started, "state": MODEL.state})
        if u.path == "/api/open":
            return self.open_action(body)
        if u.path == "/api/restart":
            if APP_MODE:
                return self._send(400, {"error": "The app updates by installing a new version."})
            if STATE["sync"]["running"]:
                return self._send(409, {"error": "an update is running; try again when it finishes"})
            self._send(200, {"ok": True})
            threading.Timer(0.4, restart_self).start()
            return
        if u.path == "/api/auto":
            STATE["auto"] = bool(body.get("on"))
            save_settings()
            return self._send(200, {"ok": True, "auto": STATE["auto"]})
        if u.path == "/api/library":
            if APP_MODE:
                return self._send(400, {"error": "In the app, add or remove locations instead."})
            if STATE["sync"]["running"]:
                return self._send(409, {"error": "The library is being updated. Try again when that finishes."})
            try:
                if body.get("auto"):
                    L.forget_library()
                else:
                    path = body.get("path")
                    if body.get("choose"):
                        if not _can_choose_dialog():
                            return self._send(200, {"ok": False, "can_choose": False})
                        path, err = choose_folder(L.library_root())
                        if err:
                            return self._send(200, {"ok": False, "can_choose": False, "error": err})
                        if not path:
                            return self._send(200, {"ok": False, "cancelled": True})
                    if not path:
                        return self._send(400, {"error": "No folder given."})
                    L.save_library(path)
            except (ValueError, OSError) as e:
                return self._send(400, {"error": str(e)})
            switch_library()
            return self._send(200, {"ok": True, "root": L.library_root(), "status": status_payload(ix())})
        return self._send(404, {"error": "unknown"})

    # --- Keyboard Shortcuts & NLE (.kys / .txt / .commandset / .json) Importer
    def _get_shortcuts_cfg(self):
        if APP_MODE:
            return A.shortcuts_settings_public()
        raw = L.read_json(SETTINGS, {}) or {}
        preset = raw.get("shortcut_preset") if raw.get("shortcut_preset") in SC.VALID_PRESETS else "premiere"
        return {
            "preset": preset,
            "source": str(raw.get("shortcut_source") or "")[:120],
            "overrides": SC.clean_overrides_dict(raw.get("shortcuts")),
        }

    def _save_shortcuts_cfg(self, preset=None, overrides=None, merge=False, source=None):
        if APP_MODE:
            return A.set_shortcuts_settings(preset=preset, overrides=overrides, merge=merge, source=source)
        s = L.read_json(SETTINGS, {}) or {}
        if preset in SC.VALID_PRESETS:
            s["shortcut_preset"] = preset
        if overrides is not None and isinstance(overrides, dict):
            cleaned = SC.clean_overrides_dict(overrides)
            if merge:
                cur = SC.clean_overrides_dict(s.get("shortcuts"))
                for k, v in cleaned.items():
                    if v == "__DEFAULT__":
                        cur.pop(k, None)
                    else:
                        cur[k] = v
                s["shortcuts"] = cur
            else:
                s["shortcuts"] = {k: v for k, v in cleaned.items() if v != "__DEFAULT__"}
        if source is not None:
            s["shortcut_source"] = str(source or "").strip()[:120]
        os.makedirs(SUPPORT, exist_ok=True)
        L.write_json(SETTINGS, s)
        return self._get_shortcuts_cfg()

    def shortcuts_action(self, body):
        act = str(body.get("action") or "status").strip()
        if act in ("status", "discover"):
            return self._send(200, {
                "ok": True,
                "shortcuts": self._get_shortcuts_cfg(),
                "discovered": SC.discover_nle_profiles(),
            })
        if act == "set":
            sc = self._save_shortcuts_cfg(
                preset=body.get("preset"),
                overrides=body.get("overrides") if isinstance(body.get("overrides"), dict) else None,
                merge=bool(body.get("merge", False)),
                source=body.get("source"),
            )
            return self._send(200, {"ok": True, "shortcuts": sc})
        if act == "reset":
            target_preset = body.get("preset") if body.get("preset") in SC.VALID_PRESETS else "premiere"
            sc = self._save_shortcuts_cfg(preset=target_preset, overrides={}, merge=False, source="")
            return self._send(200, {"ok": True, "shortcuts": sc})
        if act == "import_discovered":
            profs = SC.discover_nle_profiles()
            target_path = ""
            if body.get("choose"):
                if DIALOG_BRIDGE is not None and hasattr(DIALOG_BRIDGE, "choose_shortcut_file"):
                    try:
                        target_path = DIALOG_BRIDGE.choose_shortcut_file() or ""
                    except Exception:
                        target_path = ""
                if not target_path and sys.platform == "win32":
                    ps = (
                        "Add-Type -AssemblyName System.Windows.Forms; "
                        "$d = New-Object System.Windows.Forms.OpenFileDialog; "
                        "$d.Title = 'Import NLE Keyboard Shortcuts (.kys, .txt, .commandset, .json)'; "
                        "$d.Filter = 'Shortcut Profiles (*.kys;*.txt;*.commandset;*.json)|*.kys;*.txt;*.commandset;*.json|All Files (*.*)|*.*'; "
                        "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.FileName }"
                    )
                    chosen, err = _win_ps_dialog(ps)
                    if err:
                        return self._send(400, {"ok": False, "error": err})
                    target_path = chosen or ""
                elif not target_path and sys.platform == "darwin":
                    script = 'POSIX path of (choose file with prompt "Choose your Premiere Pro (.kys), DaVinci Resolve (.txt), Final Cut Pro (.commandset), or Search FX (.json) shortcut file")'
                    r = subprocess.run(["osascript", "-e", "activate", "-e", script], capture_output=True, text=True, timeout=900)
                    if r.returncode != 0:
                        if "-128" in (r.stderr or ""):
                            return self._send(200, {"ok": False, "cancelled": True})
                        return self._send(400, {"ok": False, "error": (r.stderr or "").strip() or "Could not open file picker."})
                    target_path = r.stdout.strip()
                if not target_path:
                    return self._send(200, {"ok": False, "cancelled": True})
            else:
                idx_p = body.get("index")
                req_p = str(body.get("path") or "").strip()
                if isinstance(idx_p, int) and 0 <= idx_p < len(profs):
                    target_path = profs[idx_p]["path"]
                elif req_p:
                    allowed = {os.path.realpath(x["path"]): x["path"] for x in profs}
                    target_path = allowed.get(os.path.realpath(req_p), "")
            if not target_path or not os.path.isfile(target_path):
                return self._send(404, {"ok": False, "error": "Shortcut profile file not found."})
            try:
                with open(target_path, "rb") as f:
                    parsed = SC.parse_shortcut_file(target_path, f.read())
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            base_preset = parsed.get("preset") or (
                "resolve" if parsed["format"] == "resolve_txt"
                else ("fcp" if parsed["format"] == "fcp_commandset" else "premiere")
            )
            src_lbl = "%s · %s" % (parsed["format_label"], parsed.get("source_name") or os.path.basename(target_path))
            sc = self._save_shortcuts_cfg(preset=base_preset, overrides=parsed["overrides"], merge=False, source=src_lbl)
            return self._send(200, {"ok": True, "imported": parsed, "shortcuts": sc})
        if act == "import_upload":
            fn = str(body.get("filename") or "shortcuts.kys").strip()
            b64 = body.get("content_base64")
            if b64:
                import base64
                try:
                    raw_b = base64.b64decode(str(b64))
                except Exception:
                    return self._send(400, {"ok": False, "error": "Could not decode shortcut file."})
            else:
                raw_b = str(body.get("content") or "").encode("utf-8", "replace")
            try:
                parsed = SC.parse_shortcut_file(fn, raw_b)
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            base_preset = parsed.get("preset") or (
                "resolve" if parsed["format"] == "resolve_txt"
                else ("fcp" if parsed["format"] == "fcp_commandset" else "premiere")
            )
            src_lbl = "%s · %s" % (parsed["format_label"], parsed.get("source_name") or fn)
            sc = self._save_shortcuts_cfg(preset=base_preset, overrides=parsed["overrides"], merge=False, source=src_lbl)
            return self._send(200, {"ok": True, "imported": parsed, "shortcuts": sc})
        return self._send(400, {"ok": False, "error": "Unknown shortcuts action: %s" % act})

    # --- app: locations
    def locations_action(self, body):
        act = body.get("action")
        lid = body.get("id")
        try:
            if act == "add":
                paths = body.get("paths") or ([body["path"]] if body.get("path") else [])
                if body.get("choose"):
                    if not _can_choose_dialog():
                        return self._send(200, {"ok": False, "can_choose": False})
                    p, err = choose_folder(None, "Choose a folder your sounds are in")
                    if err:
                        return self._send(200, {"ok": False, "can_choose": False, "error": err})
                    if not p:
                        return self._send(200, {"ok": False, "cancelled": True})
                    paths = [p]
                if not paths:
                    return self._send(400, {"error": "No folder given."})
                added, errors = [], []
                for p in paths:
                    try:
                        added.append(A.add_location(p, body.get("name") if len(paths) == 1 else None))
                    except ValueError as e:
                        errors.append(str(e))
                if added:
                    locations_changed([x["id"] for x in added])
                if not added:
                    return self._send(400, {"error": errors[0] if errors else "Nothing added."})
                return self._send(200, {"ok": True, "added": added, "errors": errors})
            if act == "remove":
                if STATE["sync"]["running"] and STATE["sync"].get("loc") == lid:
                    return self._send(409, {"error": "That location is being updated. Try again when it finishes."})
                with LOCK:
                    STATE["queue"] = [x for x in STATE["queue"] if x != lid]
                loc = A.remove_location(lid)
                locations_changed([])
                return self._send(200, {"ok": True, "removed": loc})
            if act == "rename":
                loc = A.update_location(lid, name=str(body.get("name") or ""))
                locations_changed([])
                return self._send(200, {"ok": True, "location": loc})
            if act == "enable":
                loc = A.update_location(lid, enabled=bool(body.get("on")))
                locations_changed([lid] if loc["enabled"] else [])
                return self._send(200, {"ok": True, "location": loc})
            if act == "locate":
                p = body.get("path")
                if body.get("choose"):
                    if not _can_choose_dialog():
                        return self._send(200, {"ok": False, "can_choose": False})
                    p, err = choose_folder(None, "Where is this location now?")
                    if err or not p:
                        return self._send(200, {"ok": False, "cancelled": not err, "error": err})
                loc = A.locate_location(lid, p)
                locations_changed([lid])
                return self._send(200, {"ok": True, "location": loc})
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except OSError as e:
            return self._send(400, {"error": "Couldn't do that: %s" % e})
        return self._send(400, {"error": "unknown action"})

    # --- open things outside the app's window: the report in the browser, a folder in Finder
    def open_action(self, body):
        what = body.get("what")
        if what == "report":
            url = "http://127.0.0.1:%d/report" % self.server.server_address[1]
            if APP_MODE:
                url += "?loc=" + urllib.parse.quote(str(body.get("id") or ""))
            webbrowser.open(url)
            return self._send(200, {"ok": True, "url": url})
        if what == "folder" and APP_MODE:
            try:
                loc = A.get_location(A.load_settings(), body.get("id"))
            except ValueError as e:
                return self._send(404, {"error": str(e)})
            L.open_folder(loc["path"])
            return self._send(200, {"ok": True, "path": loc["path"]})
        if what == "release" and APP_MODE:
            url = (OTA.snapshot().get("release_url") if OTA else None) or ("https://github.com/%s/releases" % A.GITHUB_REPO)
            webbrowser.open(url)
            return self._send(200, {"ok": True, "url": url})
        return self._send(400, {"error": "unknown"})

    # --- Video Spotter actions
    def spot_action(self, body, index):
        act = body.get("action") or "status"
        if act in ("analyze", "smart_respot", "respot_range", "describe_change", "add_cue", "next_alt", "export", "open_nle") and index is None:
            return self._send(503, {"ok": False, "error": "Sound library index is still loading — try again in a moment."})
        if act == "settings":
            if not APP_MODE:
                return self._send(400, {"error": "Spotter settings are managed in the Mac app."})
            pub = A.set_spot_settings(
                gemini_api_key=body.get("gemini_api_key") if "gemini_api_key" in body else None,
                spot_engine=body.get("spot_engine"),
                spot_sound_source=body.get("spot_sound_source"),
                conductor_mode=body.get("conductor_mode"),
            )
            return self._send(200, {"ok": True, "settings": pub, "spot": spot_payload()})

        if act == "analyze":
            cfg = A.load_settings() if APP_MODE else {}
            req_src = body.get("sound_source") or cfg.get("spot_sound_source") or "smart"
            sound_source, src_err = _validate_spot_sound_source(index, req_src)
            if src_err:
                return self._send(400, src_err)
            vp = body.get("path")
            if body.get("choose") and not vp:
                if not _can_choose_dialog():
                    return self._send(200, {"ok": False, "can_choose": False})
                vp, err = choose_video_file()
                if err:
                    return self._send(200, {"ok": False, "can_choose": False, "error": err})
                if not vp:
                    return self._send(200, {"ok": False, "cancelled": True})
            if not vp:
                sess = _load_spot_session()
                vp = ((sess or {}).get("video") or {}).get("path")
            if not vp:
                return self._send(400, {"ok": False, "error": "Choose a video file first."})
            mode = body.get("mode") or cfg.get("spot_engine") or "auto"
            if mode not in ("auto", "local", "gemini"):
                mode = "auto"
            density = body.get("density") or "balanced"
            if density not in ("sparse", "balanced", "rich"):
                density = "balanced"
            design_style = str(body.get("design_style") or "auto").strip().lower()
            if design_style != "auto" and design_style not in SP.SOUND_DESIGN_STYLES_BY_ID:
                design_style = "auto"
            try:
                start_spot_job(vp, mode=mode, density=density, design_style=design_style, sound_source=sound_source)
            except (ValueError, RuntimeError, OSError) as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "spot": spot_payload()})

        if act == "cancel":
            with _SPOT_LOCK:
                p = STATE["spot"].get("proc")
                if p is not None and p.poll() is None:
                    try:
                        p.terminate()
                    except Exception:
                        pass
                STATE["spot"]["job"].update(running=False, phase="cancelled", finished=time.time())
            return self._send(200, {"ok": True, "spot": spot_payload()})

        if act == "clear":
            _save_spot_session(None)
            with _SPOT_LOCK:
                STATE["spot"]["last_export"] = None
            return self._send(200, {"ok": True, "spot": spot_payload()})

        sess = _load_spot_session()
        if not sess:
            return self._send(400, {"ok": False, "error": "No spotted video yet. Drop or choose a video first."})

        if act == "apply_design_style":
            req_style = str(body.get("design_style") or "auto").strip().lower()
            if req_style != "auto" and req_style not in SP.SOUND_DESIGN_STYLES_BY_ID:
                return self._send(400, {"ok": False, "error": "Unknown sound design style: %s" % req_style})
            SP.enrich_session_design_style(sess)
            SP.apply_design_style_to_session(sess, style_id=req_style, mode=("auto" if req_style == "auto" else "manual"))
            _save_spot_session(sess)
            return self._send(200, {"ok": True, "design_style": sess.get("design_style"), "spot": spot_payload()})

        if act == "smart_respot":
            cfg = A.load_settings() if APP_MODE else {}
            req_src = body.get("sound_source") or sess.get("sound_source") or cfg.get("spot_sound_source") or "smart"
            resolved_src, src_err = _validate_spot_sound_source(index, req_src)
            if src_err:
                return self._send(400, src_err)
            scope = str(body.get("scope") or "other_tracks").strip().lower()
            if scope not in ("other_tracks", "lanes", "range", "all"):
                scope = "other_tracks"
            lanes = body.get("lanes")
            if isinstance(lanes, str):
                lanes = [x.strip().lower() for x in lanes.split(",") if x.strip()]
            raw_in = body.get("in_time", sess.get("in_point"))
            raw_out = body.get("out_time", sess.get("out_point"))
            if scope == "range" and (raw_in is None or raw_out is None):
                return self._send(400, {"ok": False, "error": "Mark both In (I) and Out (O) on the timeline first."})
            try:
                start_respot_job(
                    sess,
                    scope=scope,
                    lanes=lanes,
                    in_time=raw_in,
                    out_time=raw_out,
                    sound_source=resolved_src,
                    steering_prompt=str(body.get("steering_prompt") or body.get("prompt") or "").strip(),
                    keep_approved=bool(body.get("keep_approved", True)),
                    replan_cues=bool(body.get("replan_cues", True)),
                    density=body.get("density") or sess.get("density") or "balanced",
                    design_style=body.get("design_style") or sess.get("design_style") or "auto",
                    mode=cfg.get("spot_engine") or "auto",
                    preferred_create_engine=body.get("create_engine") or cfg.get("create_sfx_engine") or "forge",
                )
            except (ValueError, RuntimeError, OSError) as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "spot": spot_payload()})

        if act == "respot_range":
            raw_in = body.get("in_time", sess.get("in_point"))
            raw_out = body.get("out_time", sess.get("out_point"))
            if raw_in is None or raw_out is None:
                return self._send(400, {"ok": False, "error": "Mark both In (I) and Out (O) on the timeline first."})
            cfg = A.load_settings() if APP_MODE else {}
            req_src = body.get("sound_source") or sess.get("sound_source") or cfg.get("spot_sound_source") or "smart"
            resolved_src, src_err = _validate_spot_sound_source(index, req_src)
            if src_err:
                return self._send(400, src_err)
            prev_sess = copy.deepcopy(sess)
            try:
                new_sess = SP.respot_existing_session(
                    sess,
                    index,
                    scope="range",
                    lanes=body.get("lanes"),
                    in_time=raw_in,
                    out_time=raw_out,
                    sound_source=resolved_src,
                    steering_prompt=str(body.get("steering_prompt") or body.get("prompt") or "").strip(),
                    keep_approved=bool(body.get("keep_approved", True)),
                    replan_cues=bool(body.get("replan_cues", True)),
                    density=str(body.get("density") or sess.get("density") or "balanced"),
                    design_style=str(sess.get("design_style") or "auto"),
                    mode=cfg.get("spot_engine") or "auto",
                    gemini_key=str(cfg.get("gemini_api_key") or os.environ.get("SFX_GEMINI_API_KEY") or "").strip(),
                    data_root=SUPPORT,
                    sfxgen_dir=A.sfxgen_dir() if APP_MODE else FG.sfxgen_model_dir(SUPPORT),
                    conductor_dir=A.conductor_dir() if APP_MODE else CD.conductor_model_dir(SUPPORT),
                    conductor_mode=str(cfg.get("conductor_mode") or "auto"),
                    elevenlabs_key=str(cfg.get("elevenlabs_api_key") or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip(),
                    preferred_create_engine=str(cfg.get("create_sfx_engine") or "forge"),
                    vdir=A.vision_dir() if APP_MODE else SP.vision_model_dir(),
                    peaks_fn=peaks_for,
                )
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            last_rsp = new_sess.get("last_respot") or {}
            _save_spot_session(new_sess, push_history=True, prev_sess=prev_sess)
            if int(last_rsp.get("created_stems") or 0) > 0:
                _ensure_generated_sfx_location_synced()
            return self._send(200, {
                "ok": True,
                "replaced_in_range": int(last_rsp.get("replaced_cues") or 0),
                "created_stems": int(last_rsp.get("created_stems") or 0),
                "spot": spot_payload(),
            })

        if act == "update_cue":
            cid = str(body.get("id") or "")
            cues = sess.get("cues") or []
            target = next((c for c in cues if c.get("id") == cid), None)
            if not target:
                return self._send(404, {"ok": False, "error": "Cue not found."})
            if "lane" in body and body["lane"] in SP.LANE_META:
                target["lane"] = body["lane"]
            if "query" in body and str(body["query"]).strip() and str(body["query"]).strip() != target.get("query"):
                parsed = SP.parse_sound_instruction(body["query"], prev_query="")
                target["query"] = parsed["query"]
                if body.get("label"):
                    target["label"] = str(body["label"]).strip()[:64]
                if parsed["shape"]:
                    target["shape"] = parsed["shape"]
                if parsed["gain_delta"]:
                    target["gain_db"] = round(max(-36.0, min(12.0, float(target.get("gain_db") or -6.0) + parsed["gain_delta"])), 1)
                re_matched = SP.match_cue_to_library(
                    index, target, peaks_fn=peaks_for, top_n=24,
                    exclude_terms=parsed["exclude_terms"],
                    dur_min_override=parsed["dur_min"],
                    dur_max_override=parsed["dur_max"],
                )
                target["candidates"] = re_matched["candidates"]
                target["selected"] = 0
            if "selected" in body:
                cands = target.get("candidates") or []
                sel = max(0, min(int(body["selected"] or 0), max(0, len(cands) - 1)))
                target["selected"] = sel
                if cands:
                    SP.ensure_candidate_peak(index, cands[sel], target.get("lane") or "hits", peaks_fn=peaks_for)
            if "muted" in body:
                target["muted"] = bool(body["muted"])
            if "marked" in body:
                target["marked"] = bool(body["marked"])
            if "approved" in body:
                target["approved"] = bool(body["approved"])
            if "nudge_sec" in body:
                target["nudge_sec"] = round(max(-10.0, min(10.0, float(body["nudge_sec"] or 0.0))), 4)
            if "gain_db" in body:
                target["gain_db"] = round(max(-36.0, min(12.0, float(body["gain_db"] or 0.0))), 1)
            if "space" in body and str(body["space"] or "dry").lower() in ST.ACOUSTIC_SPACES:
                target["space"] = str(body["space"] or "dry").lower()
            if "pan" in body:
                target["pan"] = round(max(-1.0, min(1.0, float(body["pan"] or 0.0))), 2)
            if "distance" in body:
                target["distance"] = round(max(0.0, min(1.0, float(body["distance"] or 0.0))), 2)
            SP._recompute_cue_placement(target, video_dur=float(sess["video"]["duration"]))
            _save_spot_session(sess)
            return self._send(200, {"ok": True, "cue": target, "spot": spot_payload()})

        if act == "next_alt":
            # Endless 1-click alternative cycling (single cue or batch of marked cues!)
            ids = body.get("ids") or ([body["id"]] if body.get("id") else [])
            ids_set = {str(x) for x in ids if x}
            step = int(body.get("step") or 1)
            cues = sess.get("cues") or []
            targets = [c for c in cues if c.get("id") in ids_set]
            if not targets:
                return self._send(404, {"ok": False, "error": "Cue not found."})
            vdur = float(sess["video"]["duration"])
            updated = []
            for target in targets:
                cands = target.get("candidates") or []
                cur_sel = max(0, min(int(target.get("selected") or 0), max(0, len(cands) - 1)))
                cur_cand = cands[cur_sel] if cands else None
                # Auto-expand older 3-candidate sessions (or exhausted pools) up to 32 distinct library matches!
                want_pool = 24 if len(cands) <= 3 else (len(cands) + 12 if (cur_sel + step >= len(cands) and len(cands) < 48) else 0)
                if want_pool and index is not None and len(index.recs) > 0:
                    excl_terms = set(target.get("exclude_terms") or ())
                    re_m = SP.match_cue_to_library(index, target, peaks_fn=peaks_for, top_n=want_pool, exclude_terms=excl_terms)
                    fresh = re_m.get("candidates") or []
                    if cur_cand:
                        existing_i = {x.get("i") for x in cands if x.get("i") is not None}
                        for fc in fresh:
                            if fc.get("i") not in existing_i:
                                cands.append(fc)
                                existing_i.add(fc.get("i"))
                        target["candidates"] = cands
                    else:
                        cands = fresh
                        target["candidates"] = cands
                if cands:
                    new_sel = (cur_sel + step) % len(cands)
                    target["selected"] = new_sel
                    SP.ensure_candidate_peak(index, cands[new_sel], target.get("lane") or "hits", peaks_fn=peaks_for)
                    SP._recompute_cue_placement(target, video_dur=vdur)
                updated.append(target)
            _save_spot_session(sess)
            return self._send(200, {"ok": True, "cue": updated[0], "updated": len(updated), "spot": spot_payload()})

        if act == "describe_change":
            # Natural-language replacement for one cue OR all marked cues ("heavier iron sword clang, no gore")
            # Cohesive Smart Fill: queries real vault recordings first, and automatically synthesizes via AI when missing/weak!
            ids = body.get("ids") or ([body["id"]] if body.get("id") else [])
            ids_set = {str(x) for x in ids if x}
            prompt = re.sub(r"\s+", " ", str(body.get("prompt") or "")).strip()
            if not prompt:
                return self._send(400, {"ok": False, "error": "Describe how you want this sound changed."})
            cues = sess.get("cues") or []
            targets = [c for c in cues if c.get("id") in ids_set]
            if not targets:
                return self._send(404, {"ok": False, "error": "Select or mark at least one cue first."})
            prev_sess = copy.deepcopy(sess)
            vdur = float(sess["video"]["duration"])
            cfg = A.load_settings() if APP_MODE else {}
            eff_src = str(body.get("sound_source") or sess.get("sound_source") or cfg.get("spot_sound_source") or "smart").strip().lower()
            force_ai = bool(body.get("force_ai")) or eff_src in ("create_ai", "create_forge")
            mdir = A.sfxgen_dir() if APP_MODE else FG.sfxgen_model_dir(SUPPORT)
            ai_ready = A.sfxgen_ready() if APP_MODE else FG.sfxgen_ready(mdir)
            xi_key = str(cfg.get("elevenlabs_api_key") or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip()
            can_ai_synth = bool(ai_ready or xi_key)
            style_id = str(sess.get("design_style") or "vertical_ott")
            style_prof = SP.SOUND_DESIGN_STYLES_BY_ID.get(style_id)
            used_counts = {}
            updated = []
            needs_ai_targets = []
            for target in targets:
                cands = target.get("candidates") or []
                cur_sel = max(0, min(int(target.get("selected") or 0), max(0, len(cands) - 1)))
                old_q_words = set(re.findall(r"[a-z0-9]{3,}", str(target.get("query") or "").lower()))
                parsed = SP.parse_sound_instruction(prompt, prev_query=target.get("query") or "")
                new_only_words = set(re.findall(r"[a-z0-9]{3,}", parsed["query"].lower())) - old_q_words
                rej = list(target.get("rejected_ids") or [])
                rej_paths = list(target.get("rejected_paths") or [])
                if cands:
                    cur_nm_toks = set(re.findall(r"[a-z0-9]{3,}", str(cands[cur_sel].get("name") or "").lower()))
                    # Never blacklist the current file if the user just switched to a brand-new subject that explicitly names it!
                    matches_new_subject = bool(new_only_words and len(cur_nm_toks & new_only_words) >= 2)
                    if not matches_new_subject:
                        if cands[cur_sel].get("i") is not None and isinstance(cands[cur_sel].get("i"), int) and cands[cur_sel]["i"] >= 0:
                            cur_i = cands[cur_sel]["i"]
                            if cur_i not in rej:
                                rej.append(cur_i)
                        cur_p = str(cands[cur_sel].get("path") or "").strip()
                        if cur_p:
                            rp = os.path.realpath(cur_p)
                            if rp not in rej_paths:
                                rej_paths.append(rp)
                target["rejected_ids"] = rej[-24:]
                target["rejected_paths"] = rej_paths[-24:]
                all_excl = set(target.get("exclude_terms") or ()) | parsed["exclude_terms"]
                target["exclude_terms"] = sorted(all_excl - set(re.findall(r"[a-z0-9]{3,}", parsed["query"].lower())))
                if parsed["query"].lower() != str(target.get("query") or "").lower():
                    target.pop("bank_id", None)
                target["query"] = parsed["query"]
                target["user_note"] = prompt[:100]
                target.pop("created_by", None)
                if len(targets) == 1 or body.get("rename_label", True):
                    short_lbl = re.sub(r"(?:,|\b)\s*(?:no|not|without|less)\s+.*$", "", prompt, flags=re.I).strip(" ,.;:-")
                    if short_lbl and len(short_lbl) >= 3:
                        target["label"] = short_lbl[:54]
                if parsed["shape"]:
                    target["shape"] = parsed["shape"]
                if parsed["gain_delta"]:
                    target["gain_db"] = round(max(-36.0, min(12.0, float(target.get("gain_db") or -6.0) + parsed["gain_delta"])), 1)
                if body.get("lane") in SP.LANE_META:
                    target["lane"] = body["lane"]
                cond_dir_res = self._conduct_prompt_isolated(
                    parsed["query"], lane=target.get("lane") or "hits", style_id=style_id
                )
                target["conductor_ai_prompt"] = cond_dir_res.get("ai_prompt") or ""
                target["conductor_forge_layers"] = list(cond_dir_res.get("forge_layers") or [])
                re_m = CD.multi_query_match_cue(
                    index, target, cond_dir_res,
                    match_fn=lambda ix_, c_, **kw: SP.match_cue_to_library(
                        ix_, c_,
                        dur_min_override=parsed["dur_min"],
                        dur_max_override=parsed["dur_max"],
                        **kw,
                    ),
                    peaks_fn=peaks_for, used_counts=used_counts, top_n=24,
                    exclude_indices=target["rejected_ids"],
                    exclude_terms=all_excl,
                    style_profile=style_prof,
                    exclude_paths=target["rejected_paths"],
                    exclude_generated=True,
                )
                if not re_m["candidates"] and not (can_ai_synth and eff_src != "library"):
                    target_fb = dict(target, _ignore_rejected=True)
                    re_m = CD.multi_query_match_cue(
                        index, target_fb, cond_dir_res,
                        match_fn=SP.match_cue_to_library,
                        peaks_fn=peaks_for, used_counts=used_counts, top_n=24,
                        exclude_terms=all_excl,
                        style_profile=style_prof,
                    )
                target["candidates"] = re_m["candidates"]
                target["selected"] = 0
                target["muted"] = False
                target["conductor_route"] = re_m.get("conductor_route") or "offline_vault"
                target["conductor_note"] = re_m.get("conductor_note") or ""
                if body.get("clear_mark"):
                    target["marked"] = False

                if force_ai or (eff_src != "library" and can_ai_synth):
                    ok_lib, _ = FG.evaluate_offline_cue_appropriateness(target, style_profile=style_prof, promote_alternatives=True)
                    if force_ai or not ok_lib:
                        needs_ai_targets.append(target)

                SP._recompute_cue_placement(target, video_dur=vdur)
                updated.append(target)

            created_n = 0
            if needs_ai_targets:
                try:
                    c_stats = FG.auto_create_cues_for_spot_session(
                        cues=needs_ai_targets,
                        index=index,
                        sound_source=("create_forge" if eff_src == "create_forge" else "create_ai"),
                        data_root=SUPPORT,
                        model_dir=mdir,
                        elevenlabs_key=xi_key,
                        preferred_engine=str(cfg.get("create_sfx_engine") or "local_ai"),
                        style_profile=style_prof,
                    )
                    created_n = int(c_stats.get("created_cues") or 0)
                    for t_ai in needs_ai_targets:
                        if t_ai.get("created_by"):
                            t_ai["conductor_route"] = "ai_synthesized" if t_ai["created_by"] != "forge" else "hybrid_forged"
                            t_ai["conductor_note"] = "Synthesized custom sound for '%s'" % prompt[:48]
                            SP._recompute_cue_placement(t_ai, video_dur=vdur)
                    if int(c_stats.get("created_stems") or 0) > 0:
                        _ensure_generated_sfx_location_synced()
                except Exception:
                    pass

            _save_spot_session(sess, push_history=True, prev_sess=prev_sess)
            return self._send(200, {"ok": True, "cue": updated[0], "updated": len(updated), "ai_created": created_n, "spot": spot_payload()})

        if act == "mark":
            cues = sess.get("cues") or []
            if body.get("clear_all"):
                for c in cues:
                    c["marked"] = False
            elif body.get("mute_marked") is not None:
                want_m = bool(body["mute_marked"])
                for c in cues:
                    if c.get("marked"):
                        c["muted"] = want_m
            else:
                cid = str(body.get("id") or "")
                target = next((c for c in cues if c.get("id") == cid), None)
                if not target:
                    return self._send(404, {"ok": False, "error": "Cue not found."})
                target["marked"] = (not target.get("marked")) if body.get("on") is None else bool(body["on"])
            _save_spot_session(sess)
            return self._send(200, {"ok": True, "spot": spot_payload()})

        if act == "add_cue":
            vdur = float(sess["video"]["duration"])
            t_hit = max(0.0, min(vdur - 0.05, float(body.get("time") or 0.0)))
            ln = str(body.get("lane") or "hits").lower()
            if ln not in SP.LANE_META:
                ln = "hits"
            raw_prompt = re.sub(r"\s+", " ", str(body.get("query") or "")).strip()
            is_mark_pin = bool(body.get("mark_only"))
            if not raw_prompt and not is_mark_pin:
                return self._send(400, {"ok": False, "error": "Type a sound description for the new cue."})
            parsed = SP.parse_sound_instruction(raw_prompt or "cinematic impact hit", prev_query="")
            raw_c = {
                "id": "cue_%d" % int(time.time() * 1000),
                "lane": ln,
                "start": round(t_hit if ln in ("ambience", "foley") else max(0.0, t_hit - 0.2), 4),
                "hit": round(t_hit, 4),
                "end": round(min(vdur, t_hit + (5.0 if ln == "ambience" else 2.0)), 4),
                "label": ("⚑ Marked Spot — Describe sound…" if is_mark_pin and not raw_prompt else str(body.get("label") or raw_prompt)[:60]),
                "query": parsed["query"],
                "shape": parsed["shape"] or ("steady" if ln == "ambience" else "one-shot"),
                "gain_db": round(SP.LANE_META[ln]["default_gain"] + parsed["gain_delta"], 1),
                "confidence": 1.0,
                "source": "manual",
                "marked": bool(body.get("marked", is_mark_pin)),
                "exclude_terms": sorted(parsed["exclude_terms"]),
            }
            matched = SP.match_cue_to_library(
                index, raw_c, peaks_fn=peaks_for, top_n=24,
                exclude_terms=parsed["exclude_terms"],
                dur_min_override=parsed["dur_min"],
                dur_max_override=parsed["dur_max"],
            )
            matched["marked"] = raw_c["marked"]
            matched["exclude_terms"] = raw_c["exclude_terms"]
            if is_mark_pin and not raw_prompt:
                matched["muted"] = True  # silent pin until the user describes what sound they want!
            SP._recompute_cue_placement(matched, video_dur=vdur)
            sess.setdefault("cues", []).append(matched)
            sess["cues"].sort(key=lambda c: (float(c.get("hit") or 0), SP.LANE_ORDER.index(c.get("lane") or "hits")))
            _save_spot_session(sess)
            return self._send(200, {"ok": True, "cue": matched, "spot": spot_payload()})

        if act == "delete_cue":
            cid = str(body.get("id") or "")
            sess["cues"] = [c for c in (sess.get("cues") or []) if c.get("id") != cid]
            _save_spot_session(sess)
            return self._send(200, {"ok": True, "spot": spot_payload()})

        if act == "regenerate_cue_ai":
            cid = str(body.get("id") or "")
            target = next((c for c in (sess.get("cues") or []) if c.get("id") == cid), None)
            if not target:
                return self._send(404, {"ok": False, "error": "Clip not found on timeline."})
            prev_sess = copy.deepcopy(sess)
            vdur = max(1.0, float((sess.get("video") or {}).get("duration") or 30.0))
            t_in = float(target.get("timeline_in") if target.get("timeline_in") is not None else (target.get("start") or 0.0))
            t_out = float(target.get("timeline_out") if target.get("timeline_out") is not None else (target.get("end") or (t_in + 1.8)))
            dur_s = round(max(0.8, min(14.0, t_out - t_in)), 2)
            ln = str(target.get("lane") or "hits").lower()
            style_id = str(sess.get("design_style") or "vertical_ott")
            style_prof = dict(SP.SOUND_DESIGN_STYLES_BY_ID.get(style_id) or SP.SOUND_DESIGN_STYLES[0])
            style_prof["world_era"] = sess.get("world_era") or "contemporary"
            custom_p = str(body.get("prompt") or "").strip()

            # Blacklist current active candidate so regenerating always produces a fresh take
            cur_cands = list(target.get("candidates") or [])
            if cur_cands:
                csel = max(0, min(int(target.get("selected") or 0), len(cur_cands) - 1))
                cp = str(cur_cands[csel].get("path") or "").strip()
                if cp:
                    rpaths = list(target.get("rejected_paths") or [])
                    rp_real = os.path.realpath(cp)
                    if rp_real not in rpaths:
                        rpaths.append(rp_real)
                    target["rejected_paths"] = rpaths[-24:]

            if custom_p:
                cond_res = self._conduct_prompt_isolated(custom_p, lane=ln, style_id=style_id)
                ai_prompt = str(cond_res.get("ai_prompt") or "").strip() or FG.apply_style_to_sfx_prompt(custom_p, lane=ln, style_profile=style_prof)
                forge_layers = cond_res.get("forge_layers")
            else:
                cond_p = str(target.get("conductor_ai_prompt") or "").strip()
                ai_prompt = cond_p or FG.build_hollywood_ai_prompt(target, style_profile=style_prof)
                forge_layers = target.get("conductor_forge_layers")

            cfg = A.load_settings() if APP_MODE else {}
            mdir = A.sfxgen_dir() if APP_MODE else FG.sfxgen_model_dir(SUPPORT)
            xi_key = str(cfg.get("elevenlabs_api_key") or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip()
            pref_eng = str(body.get("engine") or cfg.get("create_sfx_engine") or "local_ai").strip().lower()
            if pref_eng == "forge" and (FG.sfxgen_ready(mdir) or xi_key) and not body.get("engine"):
                pref_eng = "local_ai"
            stg = FG.staging_dir(SUPPORT)
            try:
                takes, eng_used = FG.synthesize_stem_cascade(
                    prompt=ai_prompt,
                    duration_s=dur_s,
                    lane=ln,
                    variations=1,
                    preferred_engine=pref_eng,
                    model_dir=mdir,
                    elevenlabs_key=xi_key,
                    index=index,
                    out_dir=stg,
                    style_profile=style_prof,
                    hero_climax=bool(target.get("hero_climax")),
                    forge_layers=forge_layers,
                )
                tk = takes[0]
                _prepend_created_takes(takes[:1])
                saved_p = FG.persist_take_to_generated_library(tk, SUPPORT, str(custom_p or target.get("label") or "AI Sound")[:54])
                _ensure_generated_sfx_location_synced()
                cand_entry = FG.take_to_spot_candidate(tk, saved_p)
                cands = list(target.get("candidates") or [])
                cands.insert(0, cand_entry)
                if len(takes) > 1:
                    bak_p = FG.persist_take_to_generated_library(takes[1], SUPPORT, str((custom_p or target.get("label") or "AI Sound")[:48] + "_forge"))
                    cands.insert(1, FG.take_to_spot_candidate(takes[1], bak_p))
                target["candidates"] = cands
                target["selected"] = 0
                target["muted"] = False
                target["created_by"] = eng_used
                target["conductor_route"] = "ai_synthesized" if eng_used != "forge" else "hybrid_forged"
                target["conductor_note"] = "Regenerated via %s" % ("Offline Local AI" if eng_used == "local_ai" else ("Cloud Studio" if eng_used == "cloud_byok" else "3-Layer Hybrid Forger"))
                if custom_p:
                    target["label"] = custom_p[:54]
                    target["query"] = custom_p[:140]
                if not target.get("custom_trim"):
                    SP._recompute_cue_placement(target, video_dur=vdur)
                _save_spot_session(sess, push_history=True, prev_sess=prev_sess)
            except Exception as e:
                err_s = str(e)
                needs_ai = ("install offline local ai" in err_s.lower())
                return self._send(400, {"ok": False, "needs_local_ai": needs_ai, "error": err_s})
            return self._send(200, {"ok": True, "cue": target, "engine_used": eng_used, "spot": spot_payload()})

        if act == "export":
            dest = body.get("dest")
            if body.get("choose") and not dest:
                if not _can_choose_dialog():
                    return self._send(200, {"ok": False, "can_choose": False})
                start_dir = os.path.dirname((sess.get("video") or {}).get("path") or "") or None
                dest, err = choose_folder(start_dir, "Choose your project or episode folder for the Premiere / Resolve timeline package")
                if err:
                    return self._send(200, {"ok": False, "can_choose": False, "error": err})
                if not dest:
                    return self._send(200, {"ok": False, "cancelled": True})
            if not dest:
                # Use pinned Project SFX parent folder when set, else beside video or cache
                if APP_MODE:
                    pdir, is_pinned = A.active_project_sfx_dir()
                    if is_pinned and os.access(pdir, os.W_OK):
                        dest = pdir
                if not dest:
                    vdir_parent = os.path.dirname((sess.get("video") or {}).get("path") or "")
                    dest = vdir_parent if (vdir_parent and os.access(vdir_parent, os.W_OK)) else (A.cache_dir() if APP_MODE else CACHE)
            try:
                res = SP.export_spot_package(sess, index, dest, include_alternates=bool(body.get("include_alternates", True)))
            except (ValueError, RuntimeError, OSError) as e:
                return self._send(400, {"ok": False, "error": str(e)})
            with _SPOT_LOCK:
                STATE["spot"]["last_export"] = res
            if body.get("reveal"):
                L.open_folder(res["folder"])
            return self._send(200, dict(ok=True, export=res, spot=spot_payload()))

        if act == "open_nle":
            target = str(body.get("target") or "finder").lower()
            with _SPOT_LOCK:
                exp = STATE["spot"].get("last_export")
            if not exp or not os.path.isfile(exp.get("premiere_xml") or ""):
                vdir_parent = os.path.dirname((sess.get("video") or {}).get("path") or "")
                dest = vdir_parent if (vdir_parent and os.access(vdir_parent, os.W_OK)) else (A.cache_dir() if APP_MODE else CACHE)
                exp = SP.export_spot_package(sess, index, dest, include_alternates=True)
                with _SPOT_LOCK:
                    STATE["spot"]["last_export"] = exp
            try:
                res = SP.open_in_nle(target, exp["premiere_xml"], exp["resolve_fcpxml"], exp["folder"])
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, dict(res, export=exp, spot=spot_payload()))

        return self._send(400, {"ok": False, "error": "Unknown spot action."})

    # --- 3-Engine AI Sound Creation Suite (Option D Hybrid Forger + Option A Offline ONNX + Option C Cloud BYOK)
    def create_sfx_action(self, body, index):
        act = str(body.get("action") or "status").strip()
        if act == "status":
            return self._send(200, dict(ok=True, **create_sfx_payload()))

        if act == "settings":
            if not APP_MODE:
                return self._send(400, {"ok": False, "error": "Cloud API keys are managed in the desktop app."})
            A.set_create_sfx_settings(
                elevenlabs_api_key=body.get("elevenlabs_api_key") if "elevenlabs_api_key" in body else None,
                create_engine=body.get("create_engine"),
            )
            return self._send(200, dict(ok=True, **create_sfx_payload()))

        if act == "cancel":
            with _CREATE_SFX_LOCK:
                p = STATE["create_sfx"].get("proc")
                if p is not None and p.poll() is None:
                    try:
                        p.terminate()
                    except Exception:
                        pass
                STATE["create_sfx"]["job"].update(running=False, phase="cancelled", finished=time.time())
            return self._send(200, dict(ok=True, **create_sfx_payload()))

        if act == "analyze_range":
            sess = _load_spot_session()
            if not sess or not isinstance(sess.get("video"), dict):
                return self._send(400, {"ok": False, "error": "Load a video cut in SearchFX Studio first."})
            vp = str(sess["video"].get("path") or "").strip()
            if not vp or not os.path.isfile(vp):
                return self._send(400, {"ok": False, "error": "Active episode has no online video file to analyze."})
            raw_in = body.get("in_time", sess.get("in_point"))
            raw_out = body.get("out_time", sess.get("out_point"))
            if raw_in is None or raw_out is None:
                return self._send(400, {"ok": False, "error": "Mark In (I) and Out (O) on the timeline first."})
            try:
                seg = SP.analyze_video_inout_segment(
                    vp, raw_in, raw_out,
                    design_style=str(sess.get("design_style") or "auto"),
                    vdir=A.vision_dir() if APP_MODE else SP.vision_model_dir(),
                )
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, dict(ok=True, analysis=seg, **create_sfx_payload()))

        if act == "generate_for_range":
            sess = _load_spot_session()
            if not sess or not isinstance(sess.get("video"), dict):
                return self._send(400, {"ok": False, "error": "Open a video episode in SearchFX Studio first."})
            vdur = max(0.5, float(sess["video"].get("duration") or 30.0))
            raw_in = body.get("in_time", sess.get("in_point"))
            raw_out = body.get("out_time", sess.get("out_point"))
            if raw_in is None or raw_out is None:
                return self._send(400, {"ok": False, "error": "Mark In (I) and Out (O) on the timeline first."})
            t_in = max(0.0, min(vdur - 0.1, float(raw_in)))
            t_out = max(t_in + 0.15, min(vdur, float(raw_out)))
            dur_s = round(min(20.0, max(0.6, t_out - t_in)), 2)

            vp = str(sess["video"].get("path") or "").strip()
            user_prompt = str(body.get("prompt") or "").strip()
            want_lane = str(body.get("lane") or "auto").strip().lower()
            seg_info = None
            if (not user_prompt or want_lane == "auto") and vp and os.path.isfile(vp):
                try:
                    seg_info = SP.analyze_video_inout_segment(
                        vp, t_in, t_out,
                        design_style=str(sess.get("design_style") or "auto"),
                        vdir=A.vision_dir() if APP_MODE else SP.vision_model_dir(),
                    )
                except Exception:
                    seg_info = None

            if want_lane not in SP.LANE_META:
                want_lane = (seg_info or {}).get("recommended_lane") or ("ambience" if dur_s >= 6.0 else "foley")
            style_id = str(sess.get("design_style") or (seg_info or {}).get("style_id") or "vertical_ott")
            style_prof = SP.SOUND_DESIGN_STYLES_BY_ID.get(style_id)

            raw_prompt = user_prompt or (seg_info or {}).get("suggested_prompt") or "close realistic foley and sound effect"
            cond_rng = self._conduct_prompt_isolated(raw_prompt, lane=want_lane, style_id=style_id) if user_prompt else None
            final_prompt = (cond_rng.get("ai_prompt") if cond_rng and req_eng in ("local_ai", "cloud_byok") else None) if False else (
                (cond_rng.get("ai_prompt") if (cond_rng and cond_rng.get("ai_prompt")) else FG.apply_style_to_sfx_prompt(raw_prompt, lane=want_lane, style_profile=style_prof))
            )
            forge_layers_rng = cond_rng.get("forge_layers") if cond_rng else None
            vis_label = (user_prompt[:54] if user_prompt else ((seg_info or {}).get("visual_label") or raw_prompt[:54]))

            ai_ready = A.sfxgen_ready() if APP_MODE else FG.sfxgen_ready(FG.sfxgen_model_dir(SUPPORT))
            cfg = A.load_settings() if APP_MODE else {}
            cloud_ready = bool(str(cfg.get("elevenlabs_api_key") or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip())
            req_eng = str(body.get("engine") or "auto").strip().lower()
            if req_eng not in ("forge", "local_ai", "cloud_byok"):
                if ai_ready:
                    req_eng = "local_ai"
                elif cloud_ready and cfg.get("create_sfx_engine") == "cloud_byok":
                    req_eng = "cloud_byok"
                elif index is not None and len(index.recs) > 0:
                    req_eng = "forge"
                elif cloud_ready:
                    req_eng = "cloud_byok"
                else:
                    return self._send(400, {
                        "ok": False,
                        "needs_local_ai": True,
                        "error": "Install Offline Local AI (~%d MB) or connect a sound library to create sounds for In–Out." % FG.SFXGEN_TOTAL_MB,
                    })

            range_spec = {
                "in_time": t_in,
                "out_time": t_out,
                "hit_time": (seg_info or {}).get("hit_time", t_in),
                "lane": want_lane,
                "label": vis_label,
            }

            if req_eng == "forge":
                if index is None or len(index.recs) == 0:
                    return self._send(400, {"ok": False, "error": "Hybrid Forger needs a connected library folder (or switch Engine to Local AI)."})
                try:
                    takes = FG.forge_hybrid_sfx(
                        index=index, prompt=final_prompt, duration_s=dur_s, variations=1,
                        out_dir=FG.staging_dir(SUPPORT), layer_queries=forge_layers_rng,
                        exclude_terms=(style_prof or {}).get("inappropriate_terms"),
                    )
                    _prepend_created_takes(takes)
                    placed_cue = _place_created_take_at_range(takes[0], range_spec)
                    with _CREATE_SFX_LOCK:
                        STATE["create_sfx"]["job"].update(
                            running=False, phase="done", done=1, total=1,
                            error=None, engine="forge", prompt=final_prompt,
                            range_mode=True, placed_cue_id=(placed_cue or {}).get("id") or "",
                            finished=time.time(),
                        )
                except Exception as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, dict(
                    ok=True, synchronous=True, cue=placed_cue, analysis=seg_info,
                    spot=spot_payload(), **create_sfx_payload(),
                ))

            if req_eng == "local_ai" and not ai_ready:
                return self._send(400, {
                    "ok": False, "needs_local_ai": True,
                    "error": "Install Offline Local AI (~%d MB) first, or switch Engine to Hybrid Forger." % FG.SFXGEN_TOTAL_MB,
                })
            if req_eng == "cloud_byok" and not cloud_ready:
                return self._send(400, {
                    "ok": False, "needs_cloud_key": True,
                    "error": "Add your ElevenLabs API key in Create -> Cloud Studio first.",
                })
            try:
                start_create_sfx_job(req_eng, final_prompt, duration_s=dur_s, variations=1, range_spec=range_spec)
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, dict(ok=True, synchronous=False, analysis=seg_info, **create_sfx_payload()))

        if act == "generate":
            eng = str(body.get("engine") or "forge").strip().lower()
            if eng not in ("forge", "local_ai", "cloud_byok"):
                eng = "forge"
            prompt = str(body.get("prompt") or "").strip()
            if not prompt:
                return self._send(400, {"ok": False, "error": "Describe the sound effect you want to create."})
            dur_s = float(body.get("duration") or 4.0)
            n_vars = int(body.get("variations") or (3 if eng == "forge" else 1))
            if APP_MODE:
                A.set_create_sfx_settings(create_engine=eng)

            sess_cur = _peek_spot_session()
            cur_style_id = str((sess_cur or {}).get("design_style") or "vertical_ott")
            cond_gen = self._conduct_prompt_isolated(prompt, lane="hits", style_id=cur_style_id)
            if eng == "forge":
                if index is None:
                    return self._send(503, {"ok": False, "error": "Sound library index is still loading — try again in a moment."})
                try:
                    takes = FG.forge_hybrid_sfx(
                        index=index, prompt=cond_gen.get("primary_query") or prompt, duration_s=dur_s, variations=n_vars,
                        out_dir=FG.staging_dir(SUPPORT), layer_queries=cond_gen.get("forge_layers"),
                    )
                    _prepend_created_takes(takes)
                    with _CREATE_SFX_LOCK:
                        STATE["create_sfx"]["job"].update(
                            running=False, phase="done", done=len(takes), total=len(takes),
                            error=None, engine="forge", prompt=prompt, finished=time.time(),
                        )
                except Exception as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, dict(ok=True, synchronous=True, created=len(takes), **create_sfx_payload()))

            if eng == "local_ai":
                ready_now = A.sfxgen_ready() if APP_MODE else FG.sfxgen_ready(FG.sfxgen_model_dir(SUPPORT))
                if not ready_now:
                    return self._send(400, {
                        "ok": False,
                        "needs_local_ai": True,
                        "error": "Install the offline AI SFX model (~%d MB) first, or use Hybrid Forger instantly." % FG.SFXGEN_TOTAL_MB,
                    })
                try:
                    start_create_sfx_job("local_ai", cond_gen.get("ai_prompt") or prompt, duration_s=dur_s, variations=n_vars)
                except Exception as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, dict(ok=True, synchronous=False, conductor=cond_gen, **create_sfx_payload()))

            if eng == "cloud_byok":
                cfg = A.load_settings() if APP_MODE else {}
                has_k = bool(str(cfg.get("elevenlabs_api_key") or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip())
                if not has_k:
                    return self._send(400, {
                        "ok": False,
                        "needs_cloud_key": True,
                        "error": "Add your ElevenLabs API key first, or use Hybrid Forger / Local AI for free.",
                    })
                try:
                    start_create_sfx_job("cloud_byok", cond_gen.get("ai_prompt") or prompt, duration_s=dur_s, variations=n_vars)
                except Exception as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, dict(ok=True, synchronous=False, conductor=cond_gen, **create_sfx_payload()))

        tid = str(body.get("id") or "").strip()
        with _CREATE_SFX_LOCK:
            take = next((t for t in STATE["create_sfx"]["takes"] if t.get("id") == tid), None)
        if not take or not os.path.isfile(take.get("path") or ""):
            return self._send(404, {"ok": False, "error": "Created sound take not found."})

        if act == "save_to_library":
            saved_p = FG.persist_take_to_generated_library(take, SUPPORT, str(body.get("title") or ""))
            loc_registered = _ensure_generated_sfx_location_synced()
            return self._send(200, dict(
                ok=True, saved_path=saved_p, filename=os.path.basename(saved_p),
                library_synced=loc_registered, **create_sfx_payload(),
            ))

        if act == "copy_file":
            p_use = take.get("saved_path") if (take.get("saved_path") and os.path.isfile(take["saved_path"])) else take["path"]
            if sys.platform in ("darwin", "win32") and L.copy_file_to_clipboard(p_use):
                return self._send(200, {"ok": True, "path": p_use})
            return self._send(200, {"ok": False, "can_copy_file": False, "path": p_use})

        if act == "reveal":
            p_use = take.get("saved_path") if (take.get("saved_path") and os.path.isfile(take["saved_path"])) else take["path"]
            L.reveal_in_file_manager(p_use)
            return self._send(200, {"ok": True, "path": p_use})

        if act == "place_on_timeline":
            sess = _load_spot_session()
            if not sess or not isinstance(sess.get("video"), dict):
                return self._send(400, {"ok": False, "error": "Open or create an episode in SearchFX Studio first."})
            prev_sess = copy.deepcopy(sess)
            saved_p = FG.persist_take_to_generated_library(take, SUPPORT, str(body.get("title") or ""))
            _ensure_generated_sfx_location_synced()
            vdur = max(1.0, float(sess["video"].get("duration") or 30.0))
            fps = max(1.0, float(sess["video"].get("fps") or 24.0))
            snap_f = lambda t: round(round(max(0.0, float(t)) * fps) / fps, 4)
            cand_entry = FG.take_to_spot_candidate(take, saved_p)
            rep_id = str(body.get("replace_cue_id") or "").strip()
            target_cue = next((c for c in (sess.get("cues") or []) if c.get("id") == rep_id), None) if rep_id else None
            if target_cue:
                cands = list(target_cue.get("candidates") or [])
                cands.insert(0, cand_entry)
                target_cue["candidates"] = cands
                target_cue["selected"] = 0
                target_cue["muted"] = False
                target_cue["label"] = (take.get("title") or target_cue.get("label") or "Created SFX")[:54]
                if not target_cue.get("custom_trim"):
                    SP._recompute_cue_placement(target_cue, video_dur=vdur)
                placed_cue = target_cue
            else:
                want_lane = str(body.get("lane") or take.get("lane") or "hits").strip().lower()
                if want_lane not in SP.LANE_META:
                    want_lane = "hits"
                t_hit = snap_f(min(vdur - 0.1, max(0.0, float(body.get("time") or 0.0))))
                pk_off = float(take.get("peak_offset") or 0.0)
                t_in = snap_f(max(0.0, t_hit - min(pk_off, 0.35)))
                s_in = round(max(0.0, pk_off - (t_hit - t_in)), 4)
                clip_len = max(2.0 / fps, min(vdur - t_in, float(take.get("dur") or 2.0) - s_in))
                placed_cue = {
                    "id": "cue_gen_" + uuid.uuid4().hex[:8],
                    "lane": want_lane,
                    "start": t_in,
                    "hit": t_hit,
                    "end": snap_f(t_in + clip_len),
                    "timeline_in": t_in,
                    "timeline_out": snap_f(t_in + clip_len),
                    "source_in": s_in,
                    "nudge_sec": 0.0,
                    "label": (take.get("title") or "Created SFX")[:54],
                    "query": take.get("prompt") or "",
                    "shape": "evolving" if want_lane == "ambience" else "one-shot",
                    "gain_db": float(SP.LANE_META.get(want_lane, {}).get("default_gain", -6.0)),
                    "fade_in": 0.08 if want_lane == "ambience" else 0.015,
                    "fade_out": 0.18 if want_lane == "ambience" else 0.06,
                    "space": "dry",
                    "pan": 0.0,
                    "distance": 0.0,
                    "vol_points": [],
                    "selected": 0,
                    "candidates": [cand_entry],
                    "muted": False,
                    "marked": False,
                    "approved": False,
                    "source": "manual",
                }
                sess.setdefault("cues", []).append(placed_cue)
                sess["cues"].sort(key=lambda x: (float(x.get("timeline_in") or x.get("start") or 0.0), x.get("lane") or ""))
            _save_spot_session(sess, push_history=True, prev_sess=prev_sess)
            return self._send(200, dict(ok=True, cue=placed_cue, spot=spot_payload(), **create_sfx_payload()))

        return self._send(400, {"ok": False, "error": "Unknown create_sfx action: %s" % act})

    # --- AI Sound Conductor (Offline Qwen3-1.7B INT4 ONNX + Gemini Cloud + Neuro-Acoustic Loop)
    def _conduct_prompt_isolated(self, prompt, lane="hits", style_id="vertical_ott"):
        p_raw = str(prompt or "").strip()
        style_prof = SP.SOUND_DESIGN_STYLES_BY_ID.get(style_id) or SP.SOUND_DESIGN_STYLES[0]
        if not p_raw:
            return CD.deterministic_conduct_cue("", lane=lane, style_profile=style_prof)
        cfg = A.load_settings() if APP_MODE else {}
        cmode = str(cfg.get("conductor_mode") or "auto").strip().lower()
        s_eng = str(cfg.get("spot_engine") or "auto").strip().lower()
        if s_eng == "local" and cmode == "auto":
            cmode = "local"
        gem_key = "" if (s_eng == "local" or cmode == "local") else str(cfg.get("gemini_api_key") or os.environ.get("SFX_GEMINI_API_KEY") or "").strip()
        c_dir = A.conductor_dir() if APP_MODE else CD.conductor_model_dir(SUPPORT)
        has_neural = CD.conductor_ready(c_dir, require_full_weights=True)

        if cmode == "fast_acoustic" or (not has_neural and not gem_key):
            return CD.deterministic_conduct_cue(p_raw, lane=lane, style_profile=style_prof)

        # Spawn short-lived E-core worker (`Search FX --sfx-run conductor`) so 0 MB of LLM weights stay in resident RAM
        out_json = os.path.join(A.cache_dir() if APP_MODE else CACHE, "cond-%d-%s.json" % (int(time.time() * 1000), uuid.uuid4().hex[:6]))
        os.makedirs(os.path.dirname(out_json), exist_ok=True)
        cmd = worker_cmd("conductor", [
            "--action", "prompt",
            "--prompt", p_raw,
            "--lane", str(lane or "hits"),
            "--style", str(style_id or "vertical_ott"),
            "--model-dir", c_dir,
            "--data-root", SUPPORT,
            "--mode", cmode,
            "--out", out_json,
        ])
        if sys.platform == "darwin" and os.path.exists("/usr/sbin/taskpolicy") and os.environ.get("SFX_NO_TASKPOLICY") != "1":
            cmd = ["/usr/sbin/taskpolicy", "-b"] + cmd
        env = dict(os.environ)
        env["SFX_CONDUCTOR_MODELS"] = c_dir
        if gem_key:
            env["SFX_GEMINI_API_KEY"] = gem_key
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=28, env=env, **L.subproc_kw(background=True))
            if r.returncode == 0 and os.path.isfile(out_json):
                res = L.read_json(out_json) or {}
                if isinstance(res.get("directive"), dict):
                    return res["directive"]
        except Exception:
            pass
        finally:
            try:
                if os.path.exists(out_json):
                    os.remove(out_json)
            except OSError:
                pass
        return CD.deterministic_conduct_cue(p_raw, lane=lane, style_profile=style_prof)

    def conductor_action(self, body, index):
        act = str(body.get("action") or "status").strip().lower()
        c_dir = A.conductor_dir() if APP_MODE else CD.conductor_model_dir(SUPPORT)
        if act == "status":
            cfg = A.spot_settings_public() if APP_MODE else {"conductor_mode": "auto", "has_gemini_key": bool(os.environ.get("SFX_GEMINI_API_KEY"))}
            return self._send(200, {
                "ok": True,
                "ready": A.conductor_ready() if APP_MODE else CD.conductor_ready(c_dir),
                "neural_ready": CD.conductor_ready(c_dir, require_full_weights=True),
                "total_mb": CD.CONDUCTOR_TOTAL_MB,
                "install": dict(CONDUCTOR.state) if CONDUCTOR else None,
                "settings": cfg,
            })
        if act == "translate_prompt":
            p_in = str(body.get("prompt") or "").strip()
            if not p_in:
                return self._send(400, {"ok": False, "error": "Provide a sound description or director note to translate."})
            ln = str(body.get("lane") or "hits").strip().lower()
            sess = _peek_spot_session()
            st_id = str(body.get("design_style") or (sess or {}).get("design_style") or "vertical_ott")
            res = self._conduct_prompt_isolated(p_in, lane=ln, style_id=st_id)
            return self._send(200, {"ok": True, "directive": res})
        if act == "diagnose_guide":
            sess = _load_spot_session()
            vp = str(body.get("path") or ((sess or {}).get("video") or {}).get("path") or "").strip()
            if not vp or not os.path.isfile(vp):
                return self._send(400, {"ok": False, "error": "Load a video episode in SearchFX Studio first."})
            diag = CD.diagnose_guide_audio(vp)
            if isinstance(sess, dict):
                sess["guide_diagnosis"] = diag
                if isinstance(sess.get("conductor_brief"), dict):
                    sess["conductor_brief"]["guide_diagnosis"] = diag
                _save_spot_session(sess, push_history=False)
            return self._send(200, {"ok": True, "guide_diagnosis": diag, "spot": spot_payload()})
        return self._send(400, {"ok": False, "error": "Unknown conductor action: %s" % act})

    # --- Offline 3-Model AI Audio Cleaning & 6-Layer Stem Separation (`Clean & Split`)
    def clean_split_action(self, body, index):
        act = str(body.get("action") or "status").strip()
        if act == "status":
            return self._send(200, dict(ok=True, **clean_split_payload()))

        if act == "cancel":
            with _CLEAN_SPLIT_LOCK:
                p = STATE["clean_split"].get("proc")
                if p is not None and p.poll() is None:
                    try:
                        p.terminate()
                    except Exception:
                        pass
                STATE["clean_split"]["job"].update(running=False, phase="cancelled", finished=time.time())
            return self._send(200, dict(ok=True, **clean_split_payload()))

        if act == "run":
            cs_ready = A.clean_split_ready() if APP_MODE else AC.clean_split_ready(AC.clean_split_model_dir(SUPPORT))
            if not cs_ready:
                return self._send(400, {
                    "ok": False,
                    "needs_clean_model": True,
                    "error": "Install the offline Clean & Split AI models (~%d MB, one-time) first." % AC.CLEAN_SPLIT_TOTAL_MB,
                })
            src_kind = str(body.get("source_kind") or "guide").strip().lower()
            src_path = ""
            start_s = max(0.0, float(body.get("start_s") or 0.0))
            max_dur_s = max(0.25, min(300.0, float(body.get("max_dur_s") or 180.0)))
            title_lbl = str(body.get("title") or "").strip()
            src_cue_id = ""

            if src_kind in ("guide", "inout"):
                sess = _load_spot_session()
                if not sess or not isinstance(sess.get("video"), dict):
                    return self._send(400, {"ok": False, "error": "Open a video episode in SearchFX Studio first, or choose an external file."})
                vp = str(sess["video"].get("path") or "").strip()
                if not vp or not os.path.isfile(vp):
                    return self._send(400, {"ok": False, "error": "Active Studio episode has no online video file."})
                src_path = vp
                vdur = max(0.5, float(sess["video"].get("duration") or 30.0))
                if src_kind == "inout":
                    r_in = body.get("in_time", sess.get("in_point"))
                    r_out = body.get("out_time", sess.get("out_point"))
                    if r_in is None or r_out is None:
                        return self._send(400, {"ok": False, "error": "Mark both In (I) and Out (O) on the timeline first."})
                    start_s = max(0.0, min(vdur - 0.2, float(r_in)))
                    max_dur_s = max(0.25, min(vdur - start_s, float(r_out) - start_s))
                    title_lbl = title_lbl or ("%s [In-Out]" % (sess["video"].get("stem") or "Guide"))
                else:
                    start_s = 0.0
                    max_dur_s = min(300.0, vdur)
                    title_lbl = title_lbl or ("%s Guide" % (sess["video"].get("stem") or "Video"))
            elif src_kind == "library":
                if index is None:
                    return self._send(503, {"ok": False, "error": "Sound library index is still loading."})
                try:
                    rec_i = int(body.get("i"))
                    r = index.recs[rec_i]
                except Exception:
                    return self._send(404, {"ok": False, "error": "Sound not found in library."})
                src_path = index.path(r)
                if "start_s" in body or "end_s" in body:
                    start_s = max(0.0, float(body.get("start_s") or 0.0))
                    if body.get("end_s") is not None:
                        max_dur_s = max(0.2, float(body["end_s"]) - start_s)
                title_lbl = title_lbl or str(r.get("name") or os.path.splitext(os.path.basename(src_path))[0])
            elif src_kind == "cue":
                sess = _load_spot_session()
                cid = str(body.get("cue_id") or body.get("id") or "").strip()
                cue = next((c for c in ((sess or {}).get("cues") or []) if c.get("id") == cid), None)
                if not cue:
                    return self._send(404, {"ok": False, "error": "Timeline clip not found."})
                cands = cue.get("candidates") or []
                cand = cands[min(max(0, int(cue.get("selected") or 0)), len(cands) - 1)] if cands else None
                src_path = (cand or {}).get("path") or ""
                if not src_path and cand and index is not None and isinstance(cand.get("i"), int) and 0 <= cand["i"] < len(index.recs):
                    src_path = index.path(index.recs[cand["i"]])
                t_in = float(cue.get("timeline_in") if cue.get("timeline_in") is not None else (cue.get("start") or 0.0))
                t_out = float(cue.get("timeline_out") if cue.get("timeline_out") is not None else (cue.get("end") or (t_in + 2.0)))
                start_s = max(0.0, float(cue.get("source_in") or 0.0))
                max_dur_s = max(0.25, min(120.0, t_out - t_in))
                src_cue_id = cid
                title_lbl = title_lbl or str(cue.get("label") or (cand or {}).get("name") or "Clip")
            else:
                src_path = str(body.get("path") or "").strip()
                if body.get("choose_file") and not src_path:
                    if not _can_choose_dialog():
                        return self._send(200, {"ok": False, "can_choose": False})
                    chosen, err = choose_media_file()
                    if err:
                        return self._send(400, {"ok": False, "error": err})
                    if not chosen:
                        return self._send(200, {"ok": False, "cancelled": True})
                    src_path = chosen
                if src_path:
                    title_lbl = title_lbl or os.path.splitext(os.path.basename(src_path))[0]

            if not src_path or not os.path.isfile(os.path.expanduser(src_path)):
                return self._send(400, {"ok": False, "error": "Choose an audio or video file to clean or split."})

            preset_id = str(body.get("preset") or "dialogue_only").strip().lower()
            p_cfg = AC.CLEAN_PRESETS.get(preset_id, AC.CLEAN_PRESETS["dialogue_only"])
            split_stems = bool(body["split_stems"]) if "split_stems" in body else bool(p_cfg["split_stems"])
            keep_stems = body.get("keep_stems") if isinstance(body.get("keep_stems"), list) else list(p_cfg["keep_stems"])
            denoise = float(body["denoise"]) if "denoise" in body else float(p_cfg["denoise"])
            dereverb = float(body["dereverb"]) if "dereverb" in body else float(p_cfg["dereverb"])

            try:
                start_clean_split_job(
                    source_path=src_path, title=title_lbl, source_kind=src_kind, source_cue_id=src_cue_id,
                    start_s=start_s, max_dur_s=max_dur_s, preset_id=preset_id,
                    split_stems=split_stems, keep_stems=keep_stems, denoise=denoise, dereverb=dereverb,
                )
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, dict(ok=True, **clean_split_payload()))

        jid = str(body.get("job_id") or body.get("id") or "").strip()
        with _CLEAN_SPLIT_LOCK:
            jm = next((x for x in STATE["clean_split"]["jobs"] if x.get("id") == jid), None) if jid else (
                STATE["clean_split"]["jobs"][0] if STATE["clean_split"]["jobs"] else None
            )
        if not jm or not os.path.isfile(jm.get("original_wav") or ""):
            return self._send(404, {"ok": False, "error": "Run Clean & Split on a sound or video track first."})

        if act == "remix":
            mdir = A.clean_split_dir() if APP_MODE else AC.clean_split_model_dir(SUPPORT)
            try:
                with _CLEAN_SPLIT_LOCK:
                    AC.remix_clean_split_output(
                        jm,
                        keep_stems=body.get("keep_stems") if isinstance(body.get("keep_stems"), list) else jm.get("keep_stems"),
                        stem_gains_db=body.get("stem_gains_db") if isinstance(body.get("stem_gains_db"), dict) else jm.get("stem_gains_db"),
                        denoise=body.get("denoise", jm.get("denoise", 0.0)),
                        dereverb=body.get("dereverb", jm.get("dereverb", 0.0)),
                        model_dir=mdir,
                    )
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, dict(ok=True, active_job=_public_clean_job(jm), **clean_split_payload()))

        def _layer_wav_and_cat(layer_key):
            lk = str(layer_key or "clean_mix").strip().lower()
            if lk == "clean_mix":
                return jm.get("clean_mix_wav"), "Cleaned Audio", "%s Clean" % (jm.get("title") or "Track")
            if lk == "original":
                return jm.get("original_wav"), "Cleaned Audio", "%s Original" % (jm.get("title") or "Track")
            lv = (jm.get("layers") or {}).get(lk)
            if not lv:
                return "", "Cleaned Audio", ""
            return lv.get("path"), lv.get("category") or "Separated Stems", "%s %s" % (jm.get("title") or "Track", lv.get("label") or lk)

        if act == "save_to_library":
            wav_p, cat, def_title = _layer_wav_and_cat(body.get("layer") or "clean_mix")
            if not wav_p or not os.path.isfile(wav_p):
                return self._send(404, {"ok": False, "error": "Requested stem WAV not found."})
            saved_p = AC.persist_cleaned_file_to_library(wav_p, SUPPORT, category=cat, custom_title=str(body.get("title") or def_title))
            _ensure_cleaned_stems_location_synced()
            return self._send(200, dict(ok=True, saved_path=saved_p, filename=os.path.basename(saved_p), **clean_split_payload()))

        if act == "copy_file":
            wav_p, _, _ = _layer_wav_and_cat(body.get("layer") or "clean_mix")
            if not wav_p or not os.path.isfile(wav_p):
                return self._send(404, {"ok": False, "error": "Audio file not found."})
            if sys.platform in ("darwin", "win32") and L.copy_file_to_clipboard(wav_p):
                return self._send(200, {"ok": True, "path": wav_p})
            return self._send(200, {"ok": False, "can_copy_file": False, "path": wav_p})

        if act == "reveal":
            wav_p, _, _ = _layer_wav_and_cat(body.get("layer") or "clean_mix")
            if not wav_p or not os.path.isfile(wav_p):
                return self._send(404, {"ok": False, "error": "Audio file not found."})
            L.reveal_in_file_manager(wav_p)
            return self._send(200, {"ok": True, "path": wav_p})

        if act == "apply_to_guide":
            sess = _load_spot_session()
            if not sess or not isinstance(sess.get("video"), dict):
                return self._send(400, {"ok": False, "error": "Open an episode timeline in SearchFX Studio first."})
            wav_p, cat, def_title = _layer_wav_and_cat(body.get("layer") or "clean_mix")
            saved_p = AC.persist_cleaned_file_to_library(wav_p, SUPPORT, category="Cleaned Dialogue & VO", custom_title=str(body.get("title") or def_title))
            _ensure_cleaned_stems_location_synced()
            res = STUDIO.apply_timeline_action(
                sess, {"sub_action": "set_guide_override", "path": saved_p, "label": str(body.get("label") or def_title)[:64]},
                index, peaks_fn=peaks_for,
            )
            _sync_spot_mirror(res["session"])
            return self._send(200, dict(ok=True, saved_path=saved_p, spot=spot_payload(), **clean_split_payload()))

        if act == "extract_to_vo":
            sess = _load_spot_session()
            if not sess or not isinstance(sess.get("video"), dict):
                return self._send(400, {"ok": False, "error": "Open an episode timeline in SearchFX Studio first."})
            lk_use = "voice" if ("voice" in (jm.get("layers") or {}) and len(jm.get("keep_stems") or []) > 1 and not body.get("use_mix")) else "clean_mix"
            wav_p, _, def_title = _layer_wav_and_cat(body.get("layer") or lk_use)
            saved_p = AC.persist_cleaned_file_to_library(wav_p, SUPPORT, category="Cleaned Dialogue & VO", custom_title=str(body.get("title") or def_title))
            _ensure_cleaned_stems_location_synced()
            prev_sess = copy.deepcopy(sess)
            if body.get("mute_guide", True):
                sess["guide_muted"] = True
            res = STUDIO.apply_timeline_action(
                sess,
                {"sub_action": "add_vo_clip", "path": saved_p, "time": float(body.get("time") if body.get("time") is not None else (jm.get("start_s") or 0.0)),
                 "label": str(body.get("label") or "Cleaned Dialogue")[:64], "source": "ai_clean_vo"},
                index, peaks_fn=peaks_for,
            )
            # Ensure undo restores mute_guide + vo clip in a single Cmd+Z step
            if STUDIO._undo.get(STUDIO.snapshot().get("active_episode_id") or ""):
                STUDIO._undo[STUDIO.snapshot()["active_episode_id"]][-1] = STUDIO._clone_for_history(prev_sess)
            _sync_spot_mirror(res["session"])
            return self._send(200, dict(ok=True, cue=res["cue"], saved_path=saved_p, spot=spot_payload(), **clean_split_payload()))

        if act == "explode_to_timeline":
            sess = _load_spot_session()
            if not sess or not isinstance(sess.get("video"), dict):
                return self._send(400, {"ok": False, "error": "Open an episode timeline in SearchFX Studio first."})
            if not jm.get("has_stems"):
                return self._send(400, {"ok": False, "error": "Run a stem-splitting preset (such as Split All 4 Layers) first."})
            prev_sess = copy.deepcopy(sess)
            vdur = max(1.0, float(sess["video"].get("duration") or 30.0))
            fps = max(1.0, float(sess["video"].get("fps") or 24.0))
            snap_f = lambda t: round(round(max(0.0, float(t)) * fps) / fps, 4)
            t0 = snap_f(min(vdur - 0.15, max(0.0, float(body.get("time") if body.get("time") is not None else (jm.get("start_s") or 0.0)))))
            kept = [k for k in (body.get("keep_stems") or jm.get("keep_stems") or AC.STEM_KEYS) if k in (jm.get("layers") or {})]
            locked_lns = set(sess.get("locked_lanes") or [])
            placed = []
            for sk in kept:
                lv = jm["layers"][sk]
                if not lv.get("audible", True) and not body.get("include_silent"):
                    continue
                ln = AC.STEM_META[sk]["lane"]
                if ln in locked_lns:
                    continue
                saved_p = AC.persist_cleaned_file_to_library(lv["path"], SUPPORT, category=AC.STEM_META[sk]["category"],
                                                              custom_title="%s %s" % (jm.get("title") or "Track", AC.STEM_META[sk]["label"]))
                sdur = max(0.15, float(jm.get("dur") or 2.0))
                clen = min(sdur, max(0.15, vdur - t0))
                g_trim = float((jm.get("stem_gains_db") or {}).get(sk, 0.0) or 0.0)
                base_g = -1.5 if ln == "vo" else (-11.0 if ln == "music" else -5.5)
                stem_cue = {
                    "id": "cue_stm_%s_%s" % (sk[:3], uuid.uuid4().hex[:6]),
                    "lane": ln,
                    "start": t0,
                    "hit": t0,
                    "end": snap_f(t0 + clen),
                    "timeline_in": t0,
                    "timeline_out": snap_f(t0 + clen),
                    "source_in": 0.0,
                    "custom_trim": True,
                    "fade_in": 0.02,
                    "fade_out": 0.06,
                    "space": "dry",
                    "pan": 0.0,
                    "distance": 0.0,
                    "vol_points": [],
                    "label": ("%s · %s" % (AC.STEM_META[sk]["label"], jm.get("title") or "Stem"))[:64],
                    "query": AC.STEM_META[sk]["label"].lower(),
                    "shape": "steady" if ln in ("vo", "music") else "one-shot",
                    "gain_db": round(base_g + g_trim, 1),
                    "confidence": 1.0,
                    "source": "clean_split_stem",
                    "created_by": "clean_split",
                    "selected": 0,
                    "muted": False,
                    "marked": False,
                    "approved": True,
                    "nudge_sec": 0.0,
                    "candidates": [{
                        "i": None, "name": os.path.splitext(os.path.basename(saved_p))[0],
                        "path": saved_p, "dur": sdur, "sr": 48000, "ch": 2, "bits": 24,
                        "peak_offset": 0.0, "peak_ready": True, "peaks": lv.get("peaks") or [],
                        "created_by": "clean_split", "created_badge": "AI Stem",
                    }],
                }
                SP._recompute_cue_placement(stem_cue, video_dur=vdur)
                sess.setdefault("cues", []).append(stem_cue)
                placed.append(stem_cue)
            if jm.get("source_kind") == "guide" and body.get("mute_guide", True) and placed:
                sess["guide_muted"] = True
            sess.setdefault("cues", []).sort(key=lambda x: (float(x.get("timeline_in") or 0.0), x.get("lane") or ""))
            _ensure_cleaned_stems_location_synced()
            _save_spot_session(sess, push_history=True, prev_sess=prev_sess)
            return self._send(200, dict(ok=True, placed_count=len(placed), spot=spot_payload(), **clean_split_payload()))

        if act == "replace_cue":
            sess = _load_spot_session()
            cid = str(body.get("cue_id") or jm.get("source_cue_id") or "").strip()
            target = next((c for c in ((sess or {}).get("cues") or []) if c.get("id") == cid), None)
            if not target:
                return self._send(404, {"ok": False, "error": "Select a timeline clip to replace."})
            prev_sess = copy.deepcopy(sess)
            wav_p, cat, def_title = _layer_wav_and_cat(body.get("layer") or "clean_mix")
            saved_p = AC.persist_cleaned_file_to_library(wav_p, SUPPORT, category=cat, custom_title=def_title)
            _ensure_cleaned_stems_location_synced()
            sdur = max(0.15, float(jm.get("dur") or 2.0))
            pks = jm.get("clean_mix_peaks") if (body.get("layer") or "clean_mix") == "clean_mix" else (((jm.get("layers") or {}).get(body.get("layer")) or {}).get("peaks") or [])
            ln = target.get("lane") or "hits"
            pk_off = 0.0 if ln in ("music", "ambience", "vo") else SP._transient_offset_sec(pks, sdur, ln)
            new_cand = {
                "i": None, "name": os.path.splitext(os.path.basename(saved_p))[0],
                "path": saved_p, "dur": sdur, "sr": 48000, "ch": 2, "bits": 24,
                "peak_offset": pk_off, "peak_ready": True, "peaks": pks,
                "created_by": "clean_split", "created_badge": "AI Cleaned",
            }
            cands = list(target.get("candidates") or [])
            cands.insert(0, new_cand)
            target["candidates"] = cands
            target["selected"] = 0
            target["source_in"] = 0.0
            target["muted"] = False
            SP._recompute_cue_placement(target, video_dur=float(sess["video"]["duration"]))
            _save_spot_session(sess, push_history=True, prev_sess=prev_sess)
            return self._send(200, dict(ok=True, cue=target, spot=spot_payload(), **clean_split_payload()))

        return self._send(400, {"ok": False, "error": "Unknown clean_split action: %s" % act})

    # --- SearchFX Studio Project Management, 6-Track Timeline & Master Mixdown
    def studio_action(self, body, index):
        cfg = A.load_settings() if APP_MODE else {}
        act = str(body.get("action") or "status").strip()

        if act == "activate_license":
            if not APP_MODE:
                return self._send(400, {"ok": False, "error": "Studio license keys are managed in the Mac app."})
            ent = A.set_studio_license_key(body.get("license_key") or "")
            return self._send(200, {"ok": True, "entitlement": ent, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, A.load_settings())})

        ent = ST.studio_entitlement(cfg)
        if not ent["unlocked"] and act != "status":
            return self._send(402, {"ok": False, "error": "SearchFX Studio requires a license key.", "entitlement": ent})

        if act == "status":
            _load_spot_session()
            return self._send(200, {"ok": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

        try:
            if act == "create_project":
                root_override = body.get("root_dir")
                if body.get("choose_root") and not root_override and _can_choose_dialog():
                    root_override, err = choose_folder(None, "Choose where to create this SearchFX Studio project folder")
                    if err:
                        return self._send(400, {"ok": False, "error": err})
                    if not root_override:
                        return self._send(200, {"ok": False, "cancelled": True})
                proj = STUDIO.create_project(body.get("name"), custom_root=root_override)
                _sync_spot_mirror(None)
                return self._send(200, {"ok": True, "project": proj, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "select_project":
                proj = STUDIO.select_project(body.get("id"))
                _sync_spot_mirror(STUDIO.load_active_session())
                return self._send(200, {"ok": True, "project": proj, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "rename_project":
                proj = STUDIO.rename_project(body.get("id"), body.get("name"))
                return self._send(200, {"ok": True, "project": proj, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg)})

            if act == "delete_project":
                STUDIO.delete_project(body.get("id"))
                _sync_spot_mirror(STUDIO.load_active_session())
                return self._send(200, {"ok": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "reveal_project":
                snap = STUDIO.snapshot(SPOT_SESSION_PATH, cfg)
                proj = next((p for p in snap["projects"] if p["id"] == (body.get("id") or snap["active_project_id"])), None)
                if proj:
                    L.open_folder(proj["root_dir"])
                return self._send(200, {"ok": True, "path": proj["root_dir"] if proj else ""})

            if act == "create_folder":
                fld = STUDIO.create_folder(body.get("project_id"), body.get("name"), parent_id=body.get("parent_id") or "")
                return self._send(200, {"ok": True, "folder": fld, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg)})

            if act == "rename_folder":
                fld = STUDIO.rename_folder(body.get("project_id"), body.get("id"), body.get("name"))
                return self._send(200, {"ok": True, "folder": fld, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg)})

            if act == "delete_folder":
                STUDIO.delete_folder(body.get("project_id"), body.get("id"))
                return self._send(200, {"ok": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg)})

            if act == "create_episode":
                vp = body.get("video_path") or ""
                if body.get("choose_video") and not vp:
                    if not _can_choose_dialog():
                        return self._send(200, {"ok": False, "can_choose": False})
                    vp, err = choose_video_file("Choose video cut for this SearchFX Studio episode")
                    if err:
                        return self._send(400, {"ok": False, "error": err})
                    if not vp:
                        return self._send(200, {"ok": False, "cancelled": True})
                ep, sess = STUDIO.create_episode(
                    project_id=body.get("project_id") or "",
                    folder_id=body.get("folder_id") or "",
                    name=body.get("name") or "",
                    video_path=vp,
                    duration=body.get("duration") or 30.0,
                    fps=body.get("fps") or 24.0,
                    copy_video=bool(body.get("copy_video", False)),
                )
                _sync_spot_mirror(sess)
                req_ep_src = body.get("sound_source") or cfg.get("spot_sound_source") or "smart"
                resolved_src, src_err = _validate_spot_sound_source(index, req_ep_src)
                if vp and body.get("auto_spot", True) and src_err is None:
                    mode = body.get("mode") or cfg.get("spot_engine") or "auto"
                    density = body.get("density") or "balanced"
                    start_spot_job(ep["video_path"], mode=mode if mode in ("auto", "local", "gemini") else "auto",
                                   density=density if density in ("sparse", "balanced", "rich") else "balanced",
                                   sound_source=resolved_src)
                return self._send(200, {"ok": True, "episode": ep, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "select_episode":
                ep, sess = STUDIO.select_episode(body.get("id"))
                _sync_spot_mirror(sess)
                return self._send(200, {"ok": True, "episode": ep, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "duplicate_episode":
                ep, sess = STUDIO.duplicate_episode(body.get("id"), new_name=body.get("name") or "")
                _sync_spot_mirror(sess)
                return self._send(200, {"ok": True, "episode": ep, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "rename_episode":
                ep = STUDIO.rename_episode(body.get("id"), body.get("name") or "", folder_id=body.get("folder_id"))
                return self._send(200, {"ok": True, "episode": ep, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg)})

            if act == "delete_episode":
                STUDIO.delete_episode(body.get("id"))
                _sync_spot_mirror(STUDIO.load_active_session())
                return self._send(200, {"ok": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "undo":
                prev = STUDIO.undo()
                if prev is None:
                    return self._send(200, {"ok": False, "nothing_to_undo": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})
                _sync_spot_mirror(prev)
                return self._send(200, {"ok": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "redo":
                nxt = STUDIO.redo()
                if nxt is None:
                    return self._send(200, {"ok": False, "nothing_to_redo": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})
                _sync_spot_mirror(nxt)
                return self._send(200, {"ok": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "import_vo_file":
                sess = _load_spot_session()
                if not sess:
                    return self._send(400, {"ok": False, "error": "Select or create an episode timeline first."})
                ap = str(body.get("path") or "").strip()
                if body.get("choose") and not ap:
                    if not _can_choose_dialog():
                        return self._send(200, {"ok": False, "can_choose": False})
                    ap, err = choose_audio_file("Choose Voice-Over or ADR audio file (.wav, .mp3, .m4a)")
                    if err:
                        return self._send(400, {"ok": False, "error": err})
                    if not ap:
                        return self._send(200, {"ok": False, "cancelled": True})
                res = STUDIO.apply_timeline_action(
                    sess,
                    {"sub_action": "add_vo_clip", "path": ap, "time": body.get("time") or 0.0,
                     "label": body.get("label") or "", "source": "vo_import"},
                    index, peaks_fn=peaks_for,
                )
                _sync_spot_mirror(res["session"])
                return self._send(200, {"ok": True, "cue": res["cue"], "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "upload_vo_recording":
                sess = _load_spot_session()
                if not sess:
                    return self._send(400, {"ok": False, "error": "Select or create an episode timeline first."})
                b64 = str(body.get("wav_base64") or "").strip()
                if "," in b64 and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                if not b64:
                    return self._send(400, {"ok": False, "error": "Empty voice-over recording."})
                import base64
                raw_bytes = base64.b64decode(b64)
                if len(raw_bytes) < 64 or len(raw_bytes) > 64 * 1024 * 1024:
                    return self._send(400, {"ok": False, "error": "Invalid voice-over recording size."})
                snap_now = STUDIO.snapshot(SPOT_SESSION_PATH, cfg)
                vo_dir = os.path.join(snap_now.get("active_project_sfx_dir") or SUPPORT, "VO_Recordings")
                os.makedirs(vo_dir, exist_ok=True)
                stamp = time.strftime("%Y%m%d_%H%M%S")
                take_lbl = ST._slug(body.get("label") or ("Scratch_VO_%s" % stamp), "Scratch_VO")
                out_wav = os.path.join(vo_dir, "%s.wav" % take_lbl)
                idx_v = 2
                while os.path.exists(out_wav):
                    out_wav = os.path.join(vo_dir, "%s_%d.wav" % (take_lbl, idx_v))
                    idx_v += 1
                with open(out_wav, "wb") as wf:
                    wf.write(raw_bytes)
                res = STUDIO.apply_timeline_action(
                    sess,
                    {"sub_action": "add_vo_clip", "path": out_wav, "time": body.get("time") or 0.0,
                     "label": body.get("label") or take_lbl.replace("_", " "), "source": "mic_recording"},
                    index, peaks_fn=peaks_for,
                )
                _sync_spot_mirror(res["session"])
                return self._send(200, {"ok": True, "cue": res["cue"], "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "save_fx_preset":
                import fx_dsp as FX
                pname = str(body.get("name") or "").strip()[:36]
                if not pname:
                    return self._send(400, {"ok": False, "error": "Enter a preset name."})
                fx_norm = FX.normalize_fx_chain(body.get("fx"))
                pid = "usr_" + re.sub(r"[^a-z0-9]+", "_", pname.lower()).strip("_")[:24] + "_" + str(int(time.time()) % 10000)
                entry = {"id": pid, "name": pname, "cat": "Saved", "custom": True, "fx": fx_norm}
                if APP_MODE:
                    s_cur = A.load_settings()
                    cur_list = [p for p in (s_cur.get("custom_fx_presets") or []) if isinstance(p, dict) and p.get("name", "").lower() != pname.lower()]
                    cur_list.append(entry)
                    s_cur["custom_fx_presets"] = cur_list[-32:]
                    A.save_settings(s_cur)
                    cfg = s_cur
                return self._send(200, {"ok": True, "preset": entry, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg)})

            if act == "delete_fx_preset":
                pid = str(body.get("id") or "").strip()
                if APP_MODE and pid:
                    s_cur = A.load_settings()
                    s_cur["custom_fx_presets"] = [p for p in (s_cur.get("custom_fx_presets") or []) if isinstance(p, dict) and p.get("id") != pid]
                    A.save_settings(s_cur)
                    cfg = s_cur
                return self._send(200, {"ok": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg)})

            if act in ("drop_library_item", "add_vo_clip", "auto_score_music", "trim_clip", "split_clip",
                       "duplicate_clip", "add_marker", "update_marker", "delete_marker", "toggle_lane_lock",
                       "set_auto_duck", "set_mix_console", "set_clip_fx", "set_track_fx",
                       "set_inout", "lift_range", "ripple_extract_range",
                       "set_guide_override", "restore_guide_audio", "set_guide_mute",
                       "reverse_clip", "pitch_clip", "normalize_clip", "paste_clip",
                       "fill_room_tone_gaps", "track_bulk"):
                if act in ("drop_library_item", "auto_score_music") and index is None:
                    return self._send(503, {"ok": False, "error": "Sound library index is still loading — try again in a moment."})
                sess = _load_spot_session()
                req_body = dict(body, sub_action=act, _custom_presets=list((cfg or {}).get("custom_fx_presets") or []))
                res = STUDIO.apply_timeline_action(sess, req_body, index, peaks_fn=peaks_for)
                _sync_spot_mirror(res["session"])
                out = {"ok": True, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()}
                for k in ("cue", "left", "marker", "locked_lanes", "auto_duck_music", "mix_console",
                          "fx", "track_fx", "cues_updated", "lane",
                          "in_point", "out_point", "lifted_count", "rippled_count",
                          "guide_override_path", "guide_override_label", "guide_muted",
                          "filled", "changed"):
                    if k in res:
                        out[k] = res[k]
                return self._send(200, out)

            if act == "preflight_mix":
                sess = _load_spot_session()
                if not sess:
                    return self._send(400, {"ok": False, "error": "Open an episode timeline first."})
                audit = ST.audit_studio_mix_preflight(sess, index)
                return self._send(200, {"ok": True, "preflight": audit, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg)})

            if act == "auto_balance_mix":
                sess = _load_spot_session()
                if not sess:
                    return self._send(400, {"ok": False, "error": "Open an episode timeline first."})
                audit = ST.auto_balance_studio_mix(STUDIO, sess, index)
                _sync_spot_mirror(sess)
                return self._send(200, {"ok": True, "preflight": audit, "studio": STUDIO.snapshot(SPOT_SESSION_PATH, cfg), "spot": spot_payload()})

            if act == "export_mixdown":
                if index is None:
                    return self._send(503, {"ok": False, "error": "Sound library index is still loading — try again in a moment."})
                sess = _load_spot_session()
                if not sess:
                    return self._send(400, {"ok": False, "error": "Select or spot an episode timeline first."})
                snap = STUDIO.snapshot(SPOT_SESSION_PATH, cfg)
                dest = body.get("dest")
                if body.get("choose") and not dest and _can_choose_dialog():
                    dest, err = choose_folder(snap.get("active_project_exports_dir") or None,
                                              "Choose destination folder for 48 kHz Broadcast Master WAV, Stems & Mastered Video")
                    if err:
                        return self._send(400, {"ok": False, "error": err})
                    if not dest:
                        return self._send(200, {"ok": False, "cancelled": True})
                if not dest:
                    base_exp = snap.get("active_project_exports_dir") or (A.cache_dir() if APP_MODE else CACHE)
                    stem = re.sub(r"[^\w\-\.]+", "_", str((sess.get("video") or {}).get("stem") or "Studio_Cut"))
                    dest = os.path.join(base_exp, "%s_Broadcast_Master" % stem)
                mix = ST.render_studio_mixdown(
                    sess, index, dest,
                    include_stems=bool(body.get("include_stems", True)),
                    mux_video=bool(body.get("mux_video", True)),
                    loudness_target=body.get("loudness_target"),
                )
                if body.get("reveal", True):
                    L.open_folder(mix["folder"])
                return self._send(200, {"ok": True, "mixdown": mix, "studio": snap})

        except (ValueError, RuntimeError, OSError) as e:
            return self._send(400, {"ok": False, "error": str(e)})

        return self._send(400, {"ok": False, "error": "Unknown studio action: %s" % act})

    # --- High-Speed Token-Lean AI Agentic Endpoint (~4 ms in-memory fast path for CLI & MCP)
    def agent_action(self, body, index):
        touch_active()
        act = str(body.get("action") or "schema").strip()
        cfg = A.load_settings() if APP_MODE else {}
        if act == "schema":
            return self._send(200, AG.build_schema(
                index=index,
                studio_snap=STUDIO.snapshot(SPOT_SESSION_PATH, cfg),
                sess=_peek_spot_session(),
                daemon_live=True,
            ))
        if act == "studio_cues":
            return self._send(200, AG.compact_studio_cues(
                _peek_spot_session(),
                STUDIO.snapshot(SPOT_SESSION_PATH, cfg),
            ))
        if index is None:
            return self._send(503, {"ok": False, "error": "Sound library index is still loading."})
        try:
            if act == "search":
                q_str = str(body.get("query") or "").strip()
                top = max(1, min(100, int(body.get("top") or 10)))
                flt = body.get("filters") if isinstance(body.get("filters"), dict) else {}
                for fk in ("mode", "ch", "kind", "dur_min", "dur_max"):
                    if body.get(fk) is not None and fk not in flt:
                        flt[fk] = body[fk]
                hits = index.search(q_str, top, flt, explain=bool(body.get("explain", True))) if q_str else []
                if body.get("compact", True):
                    rows = [AG.compact_hit(index, h, index.path(index.recs[h["i"]]), peaks_fn=peaks_for, compute_peak_offset=(k < 5)) for k, h in enumerate(hits)]
                else:
                    pset = _pull_keys_set()
                    rows = [item(index, h, pset) for h in hits]
                return self._send(200, {"ok": True, "query": q_str, "results": rows})

            if act == "layers":
                qs = [str(x).strip() for x in (body.get("queries") or []) if str(x).strip()]
                top = max(1, min(50, int(body.get("top") or 5)))
                flt = body.get("filters") if isinstance(body.get("filters"), dict) else {}
                for fk in ("mode", "ch", "kind", "dur_min", "dur_max"):
                    if body.get(fk) is not None and fk not in flt:
                        flt[fk] = body[fk]
                compact = bool(body.get("compact", True))
                pset = None if compact else _pull_keys_set()
                layers = {}
                for q_str in qs[:32]:
                    hits = index.search(q_str, top, flt, explain=bool(body.get("explain", True)))
                    if compact:
                        layers[q_str] = [AG.compact_hit(index, h, index.path(index.recs[h["i"]]), peaks_fn=peaks_for, compute_peak_offset=(k < 3)) for k, h in enumerate(hits)]
                    else:
                        layers[q_str] = [item(index, h, pset) for h in hits]
                return self._send(200, {"ok": True, "layers": layers})

            if act == "pull":
                res = AG.pull_sound_with_fx(
                    index,
                    dest_dir=body.get("dest_dir"),
                    query=body.get("query") or "",
                    rec_idx=body.get("i"),
                    filters=body.get("filters") if isinstance(body.get("filters"), dict) else {},
                    out_name=body.get("out_name") or "",
                    start_s=body.get("start_s"),
                    end_s=body.get("end_s"),
                    semitones=float(body.get("semitones") or 0.0),
                    gain_db=float(body.get("gain_db") or 0.0),
                    preset=body.get("preset") or "",
                    fx_patch=body.get("fx") if isinstance(body.get("fx"), dict) else None,
                    peaks_fn=peaks_for,
                )
                return self._send(200, res)

            if act == "studio_spot":
                vp = str(body.get("video_path") or "").strip()
                if not vp:
                    return self._send(400, {"ok": False, "error": "video_path is required."})
                density = body.get("density") if body.get("density") in ("sparse", "balanced", "rich") else "balanced"
                mode = body.get("mode") if body.get("mode") in ("auto", "local", "gemini") else "auto"
                req_ag_src = body.get("sound_source") or cfg.get("spot_sound_source") or "smart"
                resolved_ag_src, ag_err = _validate_spot_sound_source(index, req_ag_src)
                if ag_err:
                    return self._send(400, ag_err)
                start_spot_job(vp, mode=mode, density=density, sound_source=resolved_ag_src)
                if body.get("wait", True):
                    deadline = time.time() + 175.0
                    while time.time() < deadline:
                        time.sleep(0.25)
                        with _SPOT_LOCK:
                            j = dict(STATE["spot"]["job"])
                        if not j.get("running"):
                            if j.get("phase") == "error":
                                return self._send(400, {"ok": False, "error": j.get("error") or "Spotter failed."})
                            break
                return self._send(200, AG.compact_studio_cues(_peek_spot_session(), STUDIO.snapshot(SPOT_SESSION_PATH, cfg)))

            if act == "studio_edit":
                op = str(body.get("op") or "").strip()
                if op in ("set_fx", "set_clip_fx", "set_track_fx"):
                    sess = _load_spot_session()
                    if not sess:
                        return self._send(400, {"ok": False, "error": "No active Studio session."})
                    sub = "set_track_fx" if op == "set_track_fx" else "set_clip_fx"
                    req = {
                        "sub_action": sub,
                        "id": body.get("id"),
                        "ids": body.get("ids"),
                        "lane": body.get("lane") or body.get("id"),
                        "preset": body.get("preset"),
                        "fx": body.get("fx"),
                        "_custom_presets": list((cfg or {}).get("custom_fx_presets") or []),
                    }
                    res = STUDIO.apply_timeline_action(sess, req, index, peaks_fn=peaks_for)
                    _sync_spot_mirror(res["session"])
                    return self._send(200, AG.compact_studio_cues(_peek_spot_session(), STUDIO.snapshot(SPOT_SESSION_PATH, cfg)))
                if op in ("next_alt", "describe_change", "update_cue"):
                    if op == "next_alt":
                        self.spot_action({"action": "next_alt", "id": body.get("id"), "step": int(body.get("step") or 1)}, index)
                        return
                    if op == "describe_change":
                        self.spot_action({"action": "describe_change", "id": body.get("id"), "prompt": body.get("prompt") or ""}, index)
                        return
                    if op == "update_cue":
                        self.spot_action(dict(body, action="update_cue"), index)
                        return
                return self._send(400, {"ok": False, "error": "Unknown studio_edit op: %s" % op})

            if act == "studio_deliver":
                sess = _load_spot_session()
                if not sess:
                    return self._send(400, {"ok": False, "error": "No active Studio session."})
                snap = STUDIO.snapshot(SPOT_SESSION_PATH, cfg)
                fmt = body.get("format") or "all"
                target = body.get("target") or "neomyth_ott"
                base_out = str(body.get("out_dir") or "").strip() or snap.get("active_project_exports_dir") or (A.cache_dir() if APP_MODE else CACHE)
                stem = re.sub(r"[^\w\-\.]+", "_", str((sess.get("video") or {}).get("stem") or "Studio_Cut"))
                out = {"ok": True}
                if fmt in ("master", "all"):
                    out["mixdown"] = ST.render_studio_mixdown(
                        sess, index, os.path.join(base_out, "%s_Broadcast_Master" % stem),
                        include_stems=bool(body.get("include_stems", True)),
                        mux_video=bool(body.get("mux_video", True)),
                        loudness_target=target,
                    )
                if fmt in ("nle", "all"):
                    exp = SP.export_spot_package(sess, index, base_out, include_alternates=True)
                    with _SPOT_LOCK:
                        STATE["spot"]["last_export"] = exp
                    out["nle_export"] = exp
                return self._send(200, out)
        except (ValueError, RuntimeError, OSError) as e:
            return self._send(400, {"ok": False, "error": str(e)})
        return self._send(400, {"ok": False, "error": "Unknown agent action: %s" % act})


def locations_changed(sync_ids):
    """After a location was added, removed, renamed, switched on or off: reload, then update the new ones."""
    def go():
        try:
            load_index()
        except Exception as e:
            print("reload failed: %s" % e, flush=True)
        STATE["changes"] = {}
        if sync_ids:
            start_sync(manual=True, loc_ids=sync_ids)
    if STATE["sync"]["running"] or STATE["queue"]:
        # the running update reloads when it finishes; just queue the new ones
        if sync_ids:
            start_sync(manual=True, loc_ids=sync_ids)
        return
    threading.Thread(target=go, daemon=True).start()


def model_installed():
    """The listening model just arrived: reload with it, then listen to everything."""
    if MODEL_UPD:
        MODEL_UPD.mark_updated()
    load_index()
    STATE["changes"] = {}
    start_sync(manual=True)


def model_updated():
    """Updated listening-model weights were swapped in atomically: refresh text/prompt sessions and calibration."""
    if MODEL_UPD:
        MODEL_UPD.mark_updated()
    load_index()
    STATE["changes"] = {}


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def restart_self():
    """Start again on the code that's on the drive now (after an update)."""
    try:
        if SRV is not None:
            SRV.server_close()
    except Exception:
        pass
    os.execv(sys.executable, [sys.executable, os.path.join(HERE, "server.py"), "--no-browser"])


def running_status(url):
    try:
        import urllib.request
        with urllib.request.urlopen(url + "api/status", timeout=3) as r:
            return json.loads(r.read())
    except Exception:
        return None


def stop_other_copy(port):
    """Stop an SFX Search left running from before (older code, or another library)."""
    try:
        out = subprocess.run(["lsof", "-nP", "-t", "-iTCP:%d" % port, "-sTCP:LISTEN"],
                             capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return False
    stopped = False
    for tok in out.split():
        if not tok.strip().isdigit() or int(tok) == os.getpid():
            continue
        pid = int(tok)
        try:
            cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout
        except Exception:
            cmd = ""
        if "server.py" in cmd and ("SFX Search" in cmd or "/engine/" in cmd):
            try:
                os.kill(pid, signal.SIGTERM)
                stopped = True
            except OSError:
                pass
    return stopped


def bind(port):
    for _ in range(60):
        try:
            return Server(("127.0.0.1", port), Handler)
        except OSError:
            time.sleep(0.1)
    return None


def boot():
    try:
        NX.ensure_installed_extensions_current()
    except Exception:
        pass
    load_index()
    if not APP_MODE:
        L.note_where()
    threading.Thread(target=watcher, daemon=True).start()


def start_app(port=None):
    """The Mac app's way in: a server on a private port, already loading. Returns (server, url)."""
    global SRV
    srv = Server(("127.0.0.1", PORT if port is None else port), Handler)
    SRV = srv
    try:
        NX.write_runtime_discovery(SUPPORT, srv.server_address[1], EXT_TOKEN)
    except Exception:
        pass
    threading.Thread(target=boot, daemon=True).start()
    return srv, "http://127.0.0.1:%d/" % srv.server_address[1]


def shutdown():
    """Quitting: stop an update that's running (it resumes next time) and the server."""
    STATE["stopping"] = True
    with LOCK:
        STATE["queue"] = []
    p = STATE.get("proc")
    if p is not None and p.poll() is None:
        try:
            p.terminate()
            p.wait(timeout=15)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    sp = STATE["spot"].get("proc")
    if sp is not None and sp.poll() is None:
        try:
            sp.terminate()
            sp.wait(timeout=5)
        except Exception:
            try:
                sp.kill()
            except Exception:
                pass
    for sub_k in ("create_sfx", "clean_split"):
        cp = (STATE.get(sub_k) or {}).get("proc")
        if cp is not None and cp.poll() is None:
            try:
                cp.terminate()
                cp.wait(timeout=3)
            except Exception:
                try:
                    cp.kill()
                except Exception:
                    pass
    if SRV is not None:
        try:
            SRV.shutdown()
            SRV.server_close()
        except Exception:
            pass


def main():
    global SRV
    if APP_MODE:
        srv, url = start_app()
        print("Search FX (app mode): %s" % url, flush=True)
        if "--no-browser" not in sys.argv:
            threading.Timer(0.8, lambda: webbrowser.open(url)).start()
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            shutdown()
        return
    url = "http://127.0.0.1:%d/" % PORT
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        other = running_status(url)
        same = (other and other.get("code_version") == CODE_VERSION
                and os.path.realpath(other.get("library_root") or "") == os.path.realpath(L.library_root()))
        if same:
            print("Search FX is already running at %s" % url)
            if "--no-browser" not in sys.argv:
                webbrowser.open(url)
            return
        print("An older Search FX was still running. Replacing it with this one...", flush=True)
        srv = bind(PORT) if stop_other_copy(PORT) else None
        if srv is None:
            print("Something else is using port %d. Close any other Search FX window and try again." % PORT)
            return
    SRV = srv
    try:
        NX.write_runtime_discovery(SUPPORT, srv.server_address[1], EXT_TOKEN)
    except Exception:
        pass
    threading.Thread(target=boot, daemon=True).start()
    print("Search FX by NeoMyth.AI: %s  (close this window to quit)" % url, flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
