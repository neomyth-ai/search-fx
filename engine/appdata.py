#!/usr/bin/env python3
"""Search FX for Mac: settings, sound locations and the listening model.

The Mac app keeps its own things in ~/Library/Application Support/Search FX
(SFX_DATA overrides it, for tests):

    settings.json        the locations, auto-add
    models/clap/         the listening model, downloaded or copied once
    indexes/<id>/        the index of a location whose folder can't be written to

A location is a folder of sounds, anywhere: the Mac's own disk, an external
drive, a network share. Its index lives with the sounds when the folder can be
written to (<folder>/.searchfx, hidden in Finder), so a drive carries its index
to any Mac with Search FX and nothing is listened to twice. A folder that
already has the drive edition (<folder>/_SFX Search/index) keeps using that
index, so the drive edition and the app can share one library.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

import sfxlib as L

APP_NAME = "Search FX"
INDEX_DIRNAME = ".searchfx"
MODEL_URL = "https://huggingface.co/Xenova/larger_clap_general/resolve/main"
MODEL_FILES = ["tokenizer.json", "preprocessor_config.json", "config.json", "tokenizer_config.json",
               "special_tokens_map.json", "onnx/text_model.onnx", "onnx/audio_model.onnx"]
MODEL_REQUIRED = ("tokenizer.json", "onnx/text_model.onnx", "onnx/audio_model.onnx")
MODEL_GUESS_BYTES = {"onnx/text_model.onnx": 502_000_000, "onnx/audio_model.onnx": 282_000_000,
                     "tokenizer.json": 2_110_000}
_SETTINGS_LOCK = threading.RLock()


# ------------------------------------------------------------------ folders
def _home_dir(kind, fallback):
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~/Library"), kind, APP_NAME)
    return os.path.join(os.path.expanduser(fallback), APP_NAME)


def data_dir():
    d = os.environ.get("SFX_DATA") or _home_dir("Application Support", "~/.local/share")
    os.makedirs(d, exist_ok=True)
    return d


def logs_dir():
    d = os.environ.get("SFX_LOGS") or (_home_dir("Logs", "~/.local/state") if "SFX_DATA" not in os.environ
                                       else os.path.join(data_dir(), "logs"))
    os.makedirs(d, exist_ok=True)
    return d


def cache_dir():
    d = os.environ.get("SFX_CACHE") or (_home_dir("Caches", "~/.cache") if "SFX_DATA" not in os.environ
                                        else os.path.join(data_dir(), "cache"))
    os.makedirs(d, exist_ok=True)
    return d


def model_dir():
    """Where the app looks for the listening model: SFX_MODELS (a model built into the app, or tests), else the
    copy in Application Support."""
    return os.environ.get("SFX_MODELS") or os.path.join(data_dir(), "models", "clap")


def settings_path():
    return os.path.join(data_dir(), "settings.json")


# ------------------------------------------------------------------ settings
def load_settings():
    with _SETTINGS_LOCK:
        s = L.read_json(settings_path(), {}) or {}
    s.setdefault("locations", [])
    s.setdefault("auto", True)
    return s


def save_settings(s):
    with _SETTINGS_LOCK:
        L.write_json(settings_path(), s)


def _norm(p):
    return os.path.realpath(os.path.abspath(os.path.expanduser(str(p).strip())))


def _inside(a, b):
    """True when folder a is b or inside it."""
    a, b = _norm(a), _norm(b)
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def safe_name(name):
    n = re.sub(r"[/\\:]+", "-", str(name or "")).strip(" .")
    return re.sub(r"\s+", " ", n)[:60] or "Sounds"


def unique_name(name, taken):
    base, low = safe_name(name), {t.lower() for t in taken}
    n, i = base, 2
    while n.lower() in low:
        n, i = "%s %d" % (base, i), i + 1
    return n


def default_name(path):
    p = _norm(path)
    return os.path.basename(p.rstrip(os.sep)) or p


TOO_BIG = ("/", "/Volumes", "/Users", "/System", "/Library", "/Applications", "/private", "/usr")


def _check_folder(p):
    if not os.path.isdir(p):
        raise ValueError("That folder isn't there: %s" % p)
    if p in TOO_BIG or p == _norm("~"):
        raise ValueError("That's a whole disk or your whole home folder. Pick the folder your sounds are in.")
    if _inside(p, data_dir()):
        raise ValueError("That's Search FX's own folder. Pick the folder your sounds are in.")
    if INDEX_DIRNAME in p.split(os.sep) or L.APP_DIRNAME in p.split(os.sep):
        raise ValueError("That's an index folder, not a folder of sounds.")


# ------------------------------------------------------------------ where each location's index lives
def sample_rels(idx, per_layer=60):
    out = []
    for layer in L.layer_dirs(idx):
        try:
            with open(os.path.join(layer, "files.jsonl"), "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            continue
        for line in lines[::max(1, len(lines) // per_layer)][:per_layer]:
            try:
                out.append(json.loads(line)["rel"])
            except Exception:
                pass
    return out


def legacy_index_for(path):
    """A drive-edition index (in _SFX Search, inside this folder or beside it) whose paths are relative to this
    folder. Reusing it means nothing is read or listened to again."""
    p = _norm(path)
    for app in (os.path.join(p, L.APP_DIRNAME), os.path.join(os.path.dirname(p), L.APP_DIRNAME)):
        idx = os.path.join(app, "index")
        if not (os.path.isdir(os.path.join(idx, "base")) or os.path.isdir(os.path.join(idx, "hosts"))):
            continue
        rels = sample_rels(idx)
        if rels and L._share_found(p, rels) >= 0.5:
            return idx
    return None


def _writable(d):
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, ".write-test-%d" % os.getpid())
        with open(probe, "w") as f:
            f.write("ok")
    except OSError:
        return False
    try:
        os.remove(probe)
    except OSError:
        pass
    return True


README_TEXT = """This hidden folder is Search FX's index of the sounds in the folder above it:
names, details and what each sound sounds like to the app. It travels with the
drive, so any Mac with Search FX can search these sounds without listening to
them again. It's safe to delete; Search FX would rebuild it, which takes time.
"""


def choose_index(path, loc_id):
    """(index folder, how): 'legacy' (the drive edition's index), 'drive' (<folder>/.searchfx) or 'local'."""
    legacy = legacy_index_for(path)
    if legacy:
        return legacy, "legacy"
    d = os.path.join(_norm(path), INDEX_DIRNAME)
    if _writable(d):
        try:
            if not os.path.exists(os.path.join(d, "README.txt")):
                L.write_text(os.path.join(d, "README.txt"), README_TEXT)
        except OSError:
            pass
        return d, "drive"
    d = os.path.join(data_dir(), "indexes", loc_id)
    os.makedirs(d, exist_ok=True)
    return d, "local"


# ------------------------------------------------------------------ locations
def add_location(path, name=None):
    with _SETTINGS_LOCK:
        s = load_settings()
        p = _norm(path)
        _check_folder(p)
        for loc in s["locations"]:
            if _inside(p, loc["path"]):
                raise ValueError('That folder is already searched, as part of "%s".' % loc["name"])
            if _inside(loc["path"], p):
                raise ValueError('That folder holds "%s", which is already added. Remove "%s" first, then add this '
                                 'one.' % (loc["name"], loc["name"]))
        loc_id = uuid.uuid4().hex[:10]
        idx, how = choose_index(p, loc_id)
        loc = {"id": loc_id, "path": p, "name": unique_name(name or default_name(p), [x["name"] for x in s["locations"]]),
               "enabled": True, "index": idx, "index_how": how, "added_at": time.time()}
        s["locations"].append(loc)
        save_settings(s)
        return loc


def get_location(s, loc_id):
    for loc in s["locations"]:
        if loc["id"] == loc_id:
            return loc
    raise ValueError("No such location.")


def remove_location(loc_id):
    """Stop searching a location. Its index stays where it is, so adding it again later is instant."""
    with _SETTINGS_LOCK:
        s = load_settings()
        loc = get_location(s, loc_id)
        s["locations"] = [x for x in s["locations"] if x["id"] != loc_id]
        save_settings(s)
        return loc


def update_location(loc_id, name=None, enabled=None):
    with _SETTINGS_LOCK:
        s = load_settings()
        loc = get_location(s, loc_id)
        if name is not None and safe_name(name) != loc["name"]:
            loc["name"] = unique_name(name, [x["name"] for x in s["locations"] if x["id"] != loc_id])
        if enabled is not None:
            loc["enabled"] = bool(enabled)
        save_settings(s)
        return loc


def locate_location(loc_id, path):
    """Point a location at its folder again (a drive renamed, a folder moved)."""
    with _SETTINGS_LOCK:
        s = load_settings()
        loc = get_location(s, loc_id)
        p = _norm(path)
        _check_folder(p)
        for other in s["locations"]:
            if other["id"] != loc_id and (_inside(p, other["path"]) or _inside(other["path"], p)):
                raise ValueError('That folder overlaps "%s", which is already added.' % other["name"])
        loc["path"] = p
        if loc.get("index_how") != "local":
            loc["index"], loc["index_how"] = choose_index(p, loc_id)
        save_settings(s)
        return loc


def online(loc):
    return os.path.isdir(loc["path"]) and os.path.isdir(os.path.dirname(loc["index"]) or "/")


def sources(s=None):
    """The locations to search right now: switched on and connected."""
    s = s or load_settings()
    return [{"key": loc["name"], "root": loc["path"], "idx": loc["index"], "id": loc["id"]}
            for loc in s["locations"] if loc.get("enabled", True) and online(loc)]


# ------------------------------------------------------------------ the listening model
def model_ready(mdir=None):
    mdir = mdir or model_dir()
    for f in MODEL_REQUIRED:
        p = os.path.join(mdir, f)
        if not os.path.isfile(p) or os.path.getsize(p) == 0:
            return False
    return True


def drive_model(locations):
    """A complete model inside a drive edition next to one of the locations: copying beats downloading 750 MB."""
    for loc in locations:
        for app in (os.path.join(loc["path"], L.APP_DIRNAME), os.path.join(os.path.dirname(loc["path"]), L.APP_DIRNAME)):
            d = os.path.join(app, "models", "clap")
            if model_ready(d):
                return d
    return None


def find_model_in(folder):
    """Find a complete CLAP model inside a user-chosen folder (itself, its parent if onnx/ was picked, or a child)."""
    if not folder:
        raise ValueError("No folder given.")
    p = _norm(folder)
    if not os.path.isdir(p):
        raise ValueError("That folder isn't there: %s" % folder)
    cands = [
        p,
        os.path.dirname(p),
        os.path.join(p, "clap"),
        os.path.join(p, "models", "clap"),
        os.path.join(p, L.APP_DIRNAME, "models", "clap"),
    ]
    try:
        for sub in sorted(os.listdir(p)):
            sp = os.path.join(p, sub)
            if not sub.startswith(".") and os.path.isdir(sp):
                cands.extend([sp, os.path.join(sp, "clap"), os.path.join(sp, "models", "clap")])
    except OSError:
        pass
    for c in cands:
        if model_ready(c):
            return c
    raise ValueError("That folder doesn't have the Search FX listening model "
                     "(look for the folder with tokenizer.json and an onnx folder inside).")


class ModelInstall(object):
    """Gets the listening model into model_dir(): copied from a user-chosen folder or drive edition when given,
    else downloaded (with resume). One at a time; state is read by the status endpoint."""

    def __init__(self):
        self.state = {"state": "idle", "done": 0, "total": 0, "file": None, "error": None, "source": None}
        self._t = None

    def running(self):
        return self._t is not None and self._t.is_alive()

    def start(self, locations, on_done=None, folder=None, force_download=False):
        if self.running():
            return False
        chosen = find_model_in(folder) if folder else None
        self.state = {"state": "starting", "done": 0, "total": 0, "file": None, "error": None, "source": None,
                      "started": time.time()}
        self._t = threading.Thread(target=self._run, args=(locations, on_done, chosen, force_download), daemon=True)
        self._t.start()
        return True

    def _run(self, locations, on_done, chosen=None, force_download=False):
        dest = model_dir()
        try:
            os.makedirs(os.path.join(dest, "onnx"), exist_ok=True)
            if chosen:
                if _norm(chosen) != _norm(dest):
                    self._copy(chosen, dest, source="folder")
                else:
                    self.state.update(source="folder")
            else:
                src = None if force_download else drive_model(locations)
                if src:
                    self._copy(src, dest, source="drive")
                else:
                    self._download(dest)
            if not model_ready(dest):
                raise RuntimeError("the model files are incomplete")
            self.state.update(state="done", finished=time.time())
        except Exception as e:
            self.state.update(state="error", error=str(e) or e.__class__.__name__)
            return
        if on_done:
            try:
                on_done()
            except Exception:
                pass

    def _copy(self, src, dest, source="drive"):
        files = [f for f in MODEL_FILES if os.path.exists(os.path.join(src, f))]
        self.state.update(state="copying", source=source, total=sum(os.path.getsize(os.path.join(src, f)) for f in files))
        done = 0
        for f in files:
            out = os.path.join(dest, f)
            if os.path.exists(out) and os.path.getsize(out) == os.path.getsize(os.path.join(src, f)):
                done += os.path.getsize(out)
                self.state["done"] = done
                continue
            self.state["file"] = f
            tmp = out + ".part"
            with open(os.path.join(src, f), "rb") as fi, open(tmp, "wb") as fo:
                while True:
                    b = fi.read(8 << 20)
                    if not b:
                        break
                    fo.write(b)
                    done += len(b)
                    self.state["done"] = done
            os.replace(tmp, out)

    def _download(self, dest):
        base = (os.environ.get("SFX_MODEL_URL") or MODEL_URL).rstrip("/")
        self.state.update(state="downloading", source="internet")
        sizes = {f: self._remote_size(base + "/" + f) or MODEL_GUESS_BYTES.get(f, 4000) for f in MODEL_FILES}
        self.state["total"] = sum(sizes.values())
        finished = 0
        for f in MODEL_FILES:
            out = os.path.join(dest, f)
            if os.path.exists(out) and os.path.getsize(out) > 0:
                finished += sizes[f]
                self.state["done"] = finished
                continue
            self.state["file"] = f
            ok = self._fetch(base + "/" + f, out, lambda n, f=f: self.state.__setitem__("done", finished + n))
            if not ok and f in MODEL_REQUIRED:
                raise RuntimeError("couldn't download %s. Check the internet connection and try again." % f)
            finished += sizes[f]
            self.state["done"] = finished

    @staticmethod
    def _remote_size(url):
        curl = shutil.which("curl")
        if not curl:
            return 0
        try:
            out = subprocess.run([curl, "-sIL", "--max-time", "30", url], capture_output=True, text=True, timeout=40).stdout
            sizes = re.findall(r"(?im)^content-length:\s*(\d+)", out)
            return int(sizes[-1]) if sizes else 0
        except Exception:
            return 0

    def _fetch(self, url, out, progress):
        """Download with resume. curl when the Mac has it (it trusts the Mac's certificates); urllib otherwise."""
        tmp = out + ".part"
        curl = shutil.which("curl")
        if curl:
            p = subprocess.Popen([curl, "-fsSL", "--retry", "3", "-C", "-", "-o", tmp, url],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            while p.poll() is None:
                try:
                    progress(os.path.getsize(tmp))
                except OSError:
                    pass
                time.sleep(0.5)
            if p.returncode != 0 or not os.path.exists(tmp):
                return False
        else:
            import urllib.request
            have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
            req = urllib.request.Request(url, headers={"Range": "bytes=%d-" % have} if have else {})
            try:
                with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "ab" if have and r.status == 206 else "wb") as fo:
                    n = have if r.status == 206 else 0
                    while True:
                        b = r.read(1 << 20)
                        if not b:
                            break
                        fo.write(b)
                        n += len(b)
                        progress(n)
            except Exception:
                return False
        os.replace(tmp, out)
        return True
