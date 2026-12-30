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
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import zipfile

import sfxlib as L
import nle_extensions as NX
import shortcuts as SC
import studio as ST

VALID_THEMES = ("neobrutalism", "cinema", "aurora", "glassmorphism", "bento", "neumorphism")
VALID_MODES = ("light", "dark")
VALID_FONTS = ("mono", "editorial", "avenir", "rounded", "swiss")
THEME_DEFAULT_FONT = {
    "neobrutalism": "mono",
    "cinema": "editorial",
    "aurora": "avenir",
    "glassmorphism": "rounded",
    "bento": "swiss",
    "neumorphism": "rounded",
}
VALID_WALLPAPERS = ("none", "aurora-mesh", "cinema-amber", "midnight-prism", "alpine-mist")

APP_NAME = "Search FX"
TEST_APP_NAME = "Search FX Test"
TEST_BUNDLE_ID = "ai.neomyth.searchfx.test"
GITHUB_REPO = "neomyth-ai/search-fx"
OTA_API_URL = "https://api.github.com/repos/%s/releases/latest" % GITHUB_REPO
OTA_CHECK_INTERVAL = float(os.environ.get("SFX_OTA_CHECK_EVERY", "21600"))
INDEX_DIRNAME = ".searchfx"
MODEL_URL = "https://huggingface.co/Xenova/larger_clap_general/resolve/main"
MODEL_META_URL = "https://huggingface.co/api/models/Xenova/larger_clap_general"
MODEL_CHECK_INTERVAL = float(os.environ.get("SFX_MODEL_CHECK_EVERY", str(7 * 86400)))
MODEL_FILES = ["tokenizer.json", "preprocessor_config.json", "config.json", "tokenizer_config.json",
               "special_tokens_map.json", "onnx/text_model.onnx", "onnx/audio_model.onnx"]
MODEL_REQUIRED = ("tokenizer.json", "onnx/text_model.onnx", "onnx/audio_model.onnx")
MODEL_GUESS_BYTES = {"onnx/text_model.onnx": 502_000_000, "onnx/audio_model.onnx": 282_000_000,
                     "tokenizer.json": 2_110_000}
_SETTINGS_LOCK = threading.RLock()
_TEST_SYNC_LOCK = threading.Lock()
_TEST_SYNCED = set()


def _plat(plat=None):
    return plat or os.environ.get("SFX_TEST_PLATFORM") or sys.platform


def app_channel():
    """Return 'test' when running inside Search FX Test.app (or SFX_CHANNEL=test), else 'prod'."""
    env_ch = (os.environ.get("SFX_CHANNEL") or "").strip().lower()
    if env_ch in ("test", "prod"):
        return env_ch
    here = os.path.dirname(os.path.abspath(__file__))
    for cp in (os.path.join(os.path.dirname(here), "CHANNEL"), os.path.join(here, "CHANNEL")):
        try:
            with open(cp, "r", encoding="utf-8") as f:
                val = f.read().strip().lower()
                if val in ("test", "prod"):
                    return val
        except OSError:
            pass
    b = bundle_app_path()
    if b:
        bname = os.path.basename(b.rstrip("\\/")).lower()
        if bname in ("search fx test.app", "search fx test"):
            return "test"
        plist_p = os.path.join(b, "Contents", "Info.plist")
        if os.path.isfile(plist_p):
            try:
                with open(plist_p, "rb") as f:
                    pl = plistlib.load(f)
                if str(pl.get("CFBundleIdentifier") or "").strip().lower() == TEST_BUNDLE_ID:
                    return "test"
            except Exception:
                pass
    return "prod"


def is_test_channel():
    return app_channel() == "test"


def app_display_name():
    return TEST_APP_NAME if is_test_channel() else APP_NAME


# ------------------------------------------------------------------ folders
def _platform_dir(kind, plat=None, env=None, app_name=None):
    """Resolve OS-native data/cache/logs directory across macOS, Windows 10/11, and Linux."""
    p = _plat(plat)
    e = os.environ if env is None else env
    target_app = app_name or (TEST_APP_NAME if (env is None and is_test_channel()) else APP_NAME)
    if p == "darwin":
        mac_map = {"data": "Application Support", "logs": "Logs", "cache": "Caches"}
        return os.path.join(os.path.expanduser("~/Library"), mac_map[kind], target_app)
    if p == "win32":
        base = os.path.join(e.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local"), target_app)
        if kind == "logs":
            return os.path.join(base, "Logs")
        if kind == "cache":
            return os.path.join(base, "Cache")
        return base
    lin_map = {"data": "~/.local/share", "logs": "~/.local/state", "cache": "~/.cache"}
    return os.path.join(os.path.expanduser(lin_map[kind]), target_app)


def sync_test_profile_from_prod(test_dir=None, prod_dir=None):
    """Non-destructively seed/sync sound locations, local read-only indexes, API keys, and Studio projects
    from Production Search FX into Search FX Test so testing works instantly with zero re-setup and zero
    risk of altering Production sessions."""
    tdir = os.path.abspath(test_dir or _platform_dir("data", app_name=TEST_APP_NAME))
    pdir = os.path.abspath(prod_dir or _platform_dir("data", app_name=APP_NAME))
    if tdir == pdir or not os.path.isdir(pdir):
        return False
    os.makedirs(tdir, exist_ok=True)
    prod_set_p = os.path.join(pdir, "settings.json")
    test_set_p = os.path.join(tdir, "settings.json")
    if os.path.isfile(prod_set_p):
        prod_raw = L.read_json(prod_set_p, {}) or {}
        if not os.path.isfile(test_set_p):
            L.write_json(test_set_p, prod_raw)
        elif isinstance(prod_raw, dict):
            test_raw = L.read_json(test_set_p, {}) or {}
            if isinstance(test_raw, dict):
                changed = False
                t_locs = [x for x in (test_raw.get("locations") or []) if isinstance(x, dict)]
                seen_paths = {os.path.expanduser(str(x.get("path") or "").strip()).rstrip("\\/") for x in t_locs}
                seen_ids = {str(x.get("id") or "") for x in t_locs}
                for ploc in (prod_raw.get("locations") or []):
                    if not isinstance(ploc, dict):
                        continue
                    pp = os.path.expanduser(str(ploc.get("path") or "").strip()).rstrip("\\/")
                    pid = str(ploc.get("id") or "")
                    if pp and pp not in seen_paths and pid not in seen_ids:
                        t_locs.append(dict(ploc))
                        seen_paths.add(pp)
                        seen_ids.add(pid)
                        changed = True
                if changed:
                    test_raw["locations"] = t_locs
                for k in ("gemini_api_key", "elevenlabs_api_key", "studio_license_key"):
                    if not test_raw.get(k) and prod_raw.get(k):
                        test_raw[k] = prod_raw[k]
                        changed = True
                if not test_raw.get("onboarding_done") and prod_raw.get("onboarding_done"):
                    test_raw["onboarding_done"] = True
                    changed = True
                if changed:
                    L.write_json(test_set_p, test_raw)

    prod_idx_root = os.path.join(pdir, "indexes")
    if os.path.isdir(prod_idx_root):
        test_idx_root = os.path.join(tdir, "indexes")
        for sub in os.listdir(prod_idx_root):
            sp = os.path.join(prod_idx_root, sub)
            dp = os.path.join(test_idx_root, sub)
            if os.path.isdir(sp) and not os.path.exists(dp):
                os.makedirs(test_idx_root, exist_ok=True)
                shutil.copytree(sp, dp, dirs_exist_ok=True)

    for fname in ("studio_projects.json", "spot_session.json", "pulls.json"):
        sp = os.path.join(pdir, fname)
        dp = os.path.join(tdir, fname)
        if os.path.isfile(sp) and not os.path.exists(dp):
            shutil.copy2(sp, dp)

    prod_sess_dir = os.path.join(pdir, "studio_sessions")
    if os.path.isdir(prod_sess_dir):
        test_sess_dir = os.path.join(tdir, "studio_sessions")
        os.makedirs(test_sess_dir, exist_ok=True)
        for fn in os.listdir(prod_sess_dir):
            if fn.endswith(".json"):
                sp = os.path.join(prod_sess_dir, fn)
                dp = os.path.join(test_sess_dir, fn)
                if os.path.isfile(sp) and not os.path.exists(dp):
                    shutil.copy2(sp, dp)
    return True


def data_dir():
    d = os.environ.get("SFX_DATA") or _platform_dir("data")
    os.makedirs(d, exist_ok=True)
    if is_test_channel() and ("SFX_DATA" not in os.environ or os.environ.get("SFX_SYNC_FROM_PROD") == "1"):
        prod_d = os.environ.get("SFX_PROD_DATA") or _platform_dir("data", app_name=APP_NAME)
        key = (os.path.abspath(d), os.path.abspath(prod_d))
        if key not in _TEST_SYNCED:
            with _TEST_SYNC_LOCK:
                if key not in _TEST_SYNCED:
                    _TEST_SYNCED.add(key)
                    try:
                        sync_test_profile_from_prod(d, prod_d)
                    except Exception:
                        pass
    return d


def logs_dir():
    d = os.environ.get("SFX_LOGS") or (_platform_dir("logs") if "SFX_DATA" not in os.environ
                                       else os.path.join(data_dir(), "logs"))
    os.makedirs(d, exist_ok=True)
    return d


def cache_dir():
    d = os.environ.get("SFX_CACHE") or (_platform_dir("cache") if "SFX_DATA" not in os.environ
                                        else os.path.join(data_dir(), "cache"))
    os.makedirs(d, exist_ok=True)
    return d


def shared_models_base():
    """Shared canonical AI models folder (~/Library/Application Support/Search FX/models) so Search FX.app,
    Search FX Test.app, and interactive --browser dev runs share all 3.1+ GB of ONNX models with zero redownloads.
    Hermetic unit tests that set SFX_DATA stay isolated unless SFX_SHARE_MODELS=1."""
    if "SFX_DATA" in os.environ and os.environ.get("SFX_SHARE_MODELS") != "1":
        return os.path.join(data_dir(), "models")
    prod_base = os.environ.get("SFX_PROD_DATA") or _platform_dir("data", app_name=APP_NAME)
    mroot = os.path.join(prod_base, "models")
    os.makedirs(mroot, exist_ok=True)
    return mroot


def model_dir():
    """Where the app looks for the listening model: SFX_MODELS (a model built into the app, or tests), else the
    shared copy in Application Support."""
    return os.environ.get("SFX_MODELS") or os.path.join(shared_models_base(), "clap")


def vision_dir():
    """Where the app looks for the local CLIP-ViT vision model (~155 MB, MIT) used by Video Spotter."""
    return os.environ.get("SFX_VISION_MODELS") or os.path.join(shared_models_base(), "clip")


def sfxgen_dir():
    """Where the app looks for the optional local Stable Audio 3.0 Small SFX ONNX generator (~683 MB)."""
    return os.environ.get("SFX_GEN_MODELS") or os.path.join(shared_models_base(), "sfxgen")


def clean_split_dir():
    """Where the app looks for the offline 3-model Clean & Split ONNX pack (~241 MB, MIT)."""
    return os.environ.get("SFX_CLEAN_MODELS") or os.path.join(shared_models_base(), "clean_split")


def conductor_dir():
    """Where the app looks for the offline Qwen3-1.7B INT4 ONNX Sound Conductor (~1.42 GB, Apache-2.0)."""
    return os.environ.get("SFX_CONDUCTOR_MODELS") or os.path.join(shared_models_base(), "conductor")


def settings_path():
    return os.path.join(data_dir(), "settings.json")


def app_version():
    if os.environ.get("SFX_VERSION"):
        return os.environ["SFX_VERSION"].strip()
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(os.path.dirname(here), "VERSION"), os.path.join(here, "VERSION")):
        try:
            with open(p, "r", encoding="utf-8") as f:
                v = f.read().strip()
                if v:
                    return v
        except OSError:
            continue
    return "1.2.0"


def bundle_app_path():
    """Path to the running 'Search FX.app' bundle on macOS or 'Search FX' directory on Windows when packaged
    (or SFX_BUNDLE_APP for tests), else None."""
    override = os.environ.get("SFX_BUNDLE_APP")
    if override:
        return _norm(override)
    for start in (os.path.abspath(__file__), os.path.abspath(sys.executable)):
        cur = os.path.realpath(start)
        while cur and cur != os.path.dirname(cur):
            if cur.endswith(".app") and os.path.isdir(os.path.join(cur, "Contents")):
                return cur
            if sys.platform == "win32" and os.path.isfile(os.path.join(cur, "Search FX.exe")) and os.path.isdir(os.path.join(cur, "Resources")):
                return cur
            cur = os.path.dirname(cur)
    return None


# ------------------------------------------------------------------ settings
def _home_root():
    return os.path.realpath(os.path.abspath(os.path.expanduser("~")))


def _unpack_location(raw):
    loc = dict(raw)
    p = str(loc.get("path") or "").strip()
    if p:
        exp = os.path.abspath(os.path.expanduser(p))
        loc["path"] = os.path.realpath(exp) if os.path.exists(exp) else exp
    idx = str(loc.get("index") or "").strip()
    if idx and not os.path.isabs(idx):
        base = data_dir() if loc.get("index_how") == "local" else loc.get("path", "")
        full_idx = os.path.normpath(os.path.join(base, idx))
        loc["index"] = os.path.realpath(full_idx) if os.path.exists(full_idx) else full_idx
    return loc


def _pack_location(raw):
    loc = dict(raw)
    p = str(loc.get("path") or "").strip()
    idx = str(loc.get("index") or "").strip()
    how = loc.get("index_how")
    if idx and os.path.isabs(idx):
        try:
            if how == "local":
                dd = _norm(data_dir())
                ni = _norm(idx) if os.path.exists(idx) else os.path.abspath(idx)
                if ni == dd or ni.startswith(dd.rstrip(os.sep) + os.sep):
                    loc["index"] = os.path.relpath(ni, dd).replace(os.sep, "/")
            elif p and how in ("drive", "legacy"):
                np_ = _norm(p) if os.path.exists(p) else os.path.abspath(os.path.expanduser(p))
                ni = _norm(idx) if os.path.exists(idx) else os.path.abspath(idx)
                if L._mount_of(np_) == L._mount_of(ni):
                    loc["index"] = os.path.relpath(ni, np_).replace(os.sep, "/")
        except Exception:
            pass
    if p and os.path.isabs(p) and "SFX_DATA" not in os.environ:
        home = _home_root()
        np_ = _norm(p) if os.path.exists(p) else os.path.abspath(p)
        if np_.startswith(home.rstrip(os.sep) + os.sep):
            loc["path"] = "~/" + os.path.relpath(np_, home).replace(os.sep, "/")
    return loc


def load_settings():
    with _SETTINGS_LOCK:
        s = L.read_json(settings_path(), {}) or {}
    s["locations"] = [_unpack_location(x) for x in (s.get("locations") or []) if isinstance(x, dict)]
    pdir = str(s.get("project_sfx_dir") or "").strip()
    if pdir:
        exp_p = os.path.abspath(os.path.expanduser(pdir))
        s["project_sfx_dir"] = os.path.realpath(exp_p) if os.path.exists(exp_p) else exp_p
    else:
        s["project_sfx_dir"] = ""
    s.setdefault("nle_target", "auto")
    s.setdefault("nle_auto_place", False)
    s.setdefault("auto", True)
    s.setdefault("onboarding_done", False)
    s.setdefault("ota_checked_at", 0)
    s.setdefault("model_checked_at", 0)
    s.setdefault("gemini_api_key", "")
    s.setdefault("spot_engine", "auto")
    s.setdefault("theme", "aurora")
    s.setdefault("color_mode", "dark")
    s.setdefault("font_family", "avenir")
    s.setdefault("wallpaper", {"mode": "aurora-mesh", "blur": 18, "dim": 22})
    s.setdefault("studio_license_key", "")
    s.setdefault("shortcut_preset", "premiere")
    s.setdefault("shortcut_source", "")
    s.setdefault("shortcuts", {})
    s.setdefault("workspace_state", {})
    s.setdefault("custom_workspaces", [])
    s.setdefault("window_bounds", {})
    return s


VALID_DOCK_PANELS = ("monitor", "timeline", "cues", "mixer", "fx")
VALID_DOCK_PRESETS = ("split", "premiere", "vertical", "mixing", "custom")


def _clean_dock_tree(node, depth=0):
    if not isinstance(node, dict) or depth > 7:
        return None
    ntype = node.get("type")
    if ntype == "panel":
        pid = str(node.get("id") or "").strip()
        return {"type": "panel", "id": pid} if pid in VALID_DOCK_PANELS else None
    if ntype in ("row", "col"):
        raw_kids = node.get("children")
        if not isinstance(raw_kids, list) or not raw_kids:
            return None
        raw_sizes = node.get("sizes") if isinstance(node.get("sizes"), list) else []
        kids = []
        sizes = []
        for idx, ch in enumerate(raw_kids[:8]):
            cleaned = _clean_dock_tree(ch, depth + 1)
            if cleaned is not None:
                kids.append(cleaned)
                try:
                    w = float(raw_sizes[idx]) if idx < len(raw_sizes) else 0.5
                except (TypeError, ValueError):
                    w = 0.5
                sizes.append(round(max(0.05, min(20.0, w)), 4))
        if not kids:
            return None
        if len(kids) == 1:
            return kids[0]
        tot = sum(sizes) or 1.0
        return {
            "type": ntype,
            "sizes": [round(w / tot, 4) for w in sizes],
            "children": kids,
        }
    return None


def _clean_layout_snapshot(raw, base=None):
    src = raw if isinstance(raw, dict) else {}
    fb = base if isinstance(base, dict) else {}
    preset = src.get("preset", fb.get("preset", "split"))
    if preset not in VALID_DOCK_PRESETS:
        preset = "split"
    tree = _clean_dock_tree(src.get("tree")) if "tree" in src else _clean_dock_tree(fb.get("tree"))
    max_id = str(src.get("max_id", fb.get("max_id", "")) or "").strip()
    if max_id not in VALID_DOCK_PANELS:
        max_id = ""
    try:
        side_w = int(round(float(src.get("side_width", fb.get("side_width", 258)))))
    except (TypeError, ValueError):
        side_w = 258
    side_w = max(184, min(500, side_w))
    return {
        "preset": preset,
        "tree": tree,
        "max_id": max_id,
        "console_open": bool(src.get("console_open", fb.get("console_open", False))),
        "fx_open": bool(src.get("fx_open", fb.get("fx_open", False))),
        "side_width": side_w,
        "side_right": bool(src.get("side_right", fb.get("side_right", False))),
        "side_collapsed": bool(src.get("side_collapsed", fb.get("side_collapsed", False))),
    }


def _clean_workspace_state(raw, base=None):
    src = raw if isinstance(raw, dict) else {}
    fb = base if isinstance(base, dict) else {}
    snap = _clean_layout_snapshot(src, fb)
    view = src.get("view", fb.get("view", "search"))
    if view not in ("search", "video"):
        view = "search"
    kind = src.get("kind", fb.get("kind", "sfx"))
    if kind not in ("sfx", "music"):
        kind = "sfx"
    cid = str(src.get("active_custom_id", fb.get("active_custom_id", "")) or "").strip()[:48]
    snap["view"] = view
    snap["kind"] = kind
    snap["active_custom_id"] = cid
    snap["has_saved"] = bool(src or fb.get("has_saved"))
    return snap


def _clean_custom_workspaces(items):
    if not isinstance(items, list):
        return []
    out = []
    seen = set()
    for it in items[:24]:
        if not isinstance(it, dict):
            continue
        wid = re.sub(r"[^a-zA-Z0-9_-]", "", str(it.get("id") or ""))[:40] or ("ws_" + uuid.uuid4().hex[:8])
        if wid in seen:
            continue
        name = re.sub(r"\s+", " ", str(it.get("name") or "").strip())[:44]
        if not name:
            continue
        seen.add(wid)
        out.append({
            "id": wid,
            "name": name,
            "updated_at": int(it.get("updated_at") or time.time()),
            "layout": _clean_layout_snapshot(it.get("layout") if isinstance(it.get("layout"), dict) else it),
        })
    return out


def window_bounds_public(s=None):
    s = s or load_settings()
    raw = s.get("window_bounds") if isinstance(s.get("window_bounds"), dict) else {}
    out = {}
    try:
        w = int(raw.get("width") or 0)
        h = int(raw.get("height") or 0)
        if 1080 <= w <= 6000 and 680 <= h <= 4000:
            out["width"] = w
            out["height"] = h
    except (TypeError, ValueError):
        pass
    try:
        if "x" in raw and "y" in raw and raw.get("x") is not None and raw.get("y") is not None:
            x = int(raw["x"])
            y = int(raw["y"])
            if -4000 <= x <= 12000 and -2000 <= y <= 8000:
                out["x"] = x
                out["y"] = y
    except (TypeError, ValueError):
        pass
    return out


def set_window_bounds(width=None, height=None, x=None, y=None):
    with _SETTINGS_LOCK:
        s = load_settings()
        cur = window_bounds_public(s)
        try:
            if width is not None and height is not None:
                w, h = int(width), int(height)
                if 1080 <= w <= 6000 and 680 <= h <= 4000:
                    cur["width"] = w
                    cur["height"] = h
        except (TypeError, ValueError):
            pass
        try:
            if x is not None and y is not None:
                xi, yi = int(x), int(y)
                if -4000 <= xi <= 12000 and -2000 <= yi <= 8000:
                    cur["x"] = xi
                    cur["y"] = yi
        except (TypeError, ValueError):
            pass
        s["window_bounds"] = cur
        save_settings(s)
        return cur


def workspace_settings_public(s=None):
    s = s or load_settings()
    customs = _clean_custom_workspaces(s.get("custom_workspaces"))
    valid_ids = {c["id"] for c in customs}
    raw_ws = s.get("workspace_state") if isinstance(s.get("workspace_state"), dict) else {}
    st = _clean_workspace_state(raw_ws)
    if st["active_custom_id"] and st["active_custom_id"] not in valid_ids:
        st["active_custom_id"] = ""
    return {
        "state": st,
        "custom_workspaces": customs,
        "window_bounds": window_bounds_public(s),
    }


def set_workspace_state(patch):
    with _SETTINGS_LOCK:
        s = load_settings()
        cur = _clean_workspace_state(s.get("workspace_state"))
        merged = _clean_workspace_state(patch if isinstance(patch, dict) else {}, cur)
        merged["has_saved"] = True
        customs = _clean_custom_workspaces(s.get("custom_workspaces"))
        if merged["active_custom_id"] and merged["active_custom_id"] not in {c["id"] for c in customs}:
            merged["active_custom_id"] = ""
        s["workspace_state"] = merged
        s["custom_workspaces"] = customs
        save_settings(s)
        return workspace_settings_public(s)


def save_custom_workspace(name, layout_state=None, ws_id=None):
    clean_name = re.sub(r"\s+", " ", str(name or "").strip())[:44]
    if not clean_name:
        raise ValueError("Enter a name for your custom workspace.")
    with _SETTINGS_LOCK:
        s = load_settings()
        cur_state = _clean_workspace_state(s.get("workspace_state"))
        snap = _clean_layout_snapshot(layout_state if isinstance(layout_state, dict) else cur_state, cur_state)
        snap["preset"] = "custom"
        customs = _clean_custom_workspaces(s.get("custom_workspaces"))
        now_ts = int(time.time())
        target = None
        if ws_id:
            target = next((c for c in customs if c["id"] == ws_id), None)
        if target is None:
            target = next((c for c in customs if c["name"].lower() == clean_name.lower()), None)
        if target is not None:
            target["name"] = clean_name
            target["updated_at"] = now_ts
            target["layout"] = snap
            chosen_id = target["id"]
        else:
            if len(customs) >= 24:
                raise ValueError("You can save up to 24 custom workspaces. Delete an unused workspace first.")
            chosen_id = "ws_" + uuid.uuid4().hex[:8]
            customs.append({
                "id": chosen_id,
                "name": clean_name,
                "updated_at": now_ts,
                "layout": snap,
            })
        merged_state = _clean_workspace_state(layout_state if isinstance(layout_state, dict) else {}, cur_state)
        merged_state.update(snap)
        merged_state["active_custom_id"] = chosen_id
        merged_state["has_saved"] = True
        s["custom_workspaces"] = customs
        s["workspace_state"] = merged_state
        save_settings(s)
        return workspace_settings_public(s), chosen_id


def update_custom_workspace(ws_id, layout_state=None, new_name=None):
    wid = str(ws_id or "").strip()
    if not wid:
        raise ValueError("Missing workspace ID.")
    with _SETTINGS_LOCK:
        s = load_settings()
        customs = _clean_custom_workspaces(s.get("custom_workspaces"))
        target = next((c for c in customs if c["id"] == wid), None)
        if target is None:
            raise ValueError("Saved workspace not found.")
        if new_name is not None:
            nm = re.sub(r"\s+", " ", str(new_name).strip())[:44]
            if not nm:
                raise ValueError("Workspace name cannot be empty.")
            target["name"] = nm
        cur_state = _clean_workspace_state(s.get("workspace_state"))
        if isinstance(layout_state, dict):
            snap = _clean_layout_snapshot(layout_state, target.get("layout") or cur_state)
            snap["preset"] = "custom"
            target["layout"] = snap
            cur_state.update(snap)
        cur_state["active_custom_id"] = wid
        cur_state["has_saved"] = True
        target["updated_at"] = int(time.time())
        s["custom_workspaces"] = customs
        s["workspace_state"] = cur_state
        save_settings(s)
        return workspace_settings_public(s)


def delete_custom_workspace(ws_id):
    wid = str(ws_id or "").strip()
    with _SETTINGS_LOCK:
        s = load_settings()
        customs = [c for c in _clean_custom_workspaces(s.get("custom_workspaces")) if c["id"] != wid]
        cur_state = _clean_workspace_state(s.get("workspace_state"))
        if cur_state.get("active_custom_id") == wid:
            cur_state["active_custom_id"] = ""
        s["custom_workspaces"] = customs
        s["workspace_state"] = cur_state
        save_settings(s)
        return workspace_settings_public(s)


def shortcuts_settings_public(s=None):
    s = s or load_settings()
    preset = s.get("shortcut_preset") if s.get("shortcut_preset") in SC.VALID_PRESETS else "premiere"
    return {
        "preset": preset,
        "source": str(s.get("shortcut_source") or "")[:120],
        "overrides": SC.clean_overrides_dict(s.get("shortcuts")),
    }


def set_shortcuts_settings(preset=None, overrides=None, merge=False, source=None):
    with _SETTINGS_LOCK:
        s = load_settings()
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
        save_settings(s)
        return shortcuts_settings_public(s)


def theme_settings_public(s=None):
    s = s or load_settings()
    th = s.get("theme") if s.get("theme") in VALID_THEMES else "aurora"
    cm = s.get("color_mode") if s.get("color_mode") in VALID_MODES else "dark"
    ff = s.get("font_family") if s.get("font_family") in VALID_FONTS else THEME_DEFAULT_FONT.get(th, "avenir")
    wp_raw = s.get("wallpaper") if isinstance(s.get("wallpaper"), dict) else {}
    wp_mode = wp_raw.get("mode") if wp_raw.get("mode") in VALID_WALLPAPERS else "aurora-mesh"
    return {
        "theme": th,
        "color_mode": cm,
        "font_family": ff,
        "wallpaper": {
            "mode": wp_mode,
            "blur": max(0, min(40, int(wp_raw.get("blur", 14)))),
            "dim": max(0, min(75, int(wp_raw.get("dim", 18)))),
        },
    }


def set_theme_settings(theme=None, color_mode=None, font_family=None, wallpaper=None, pair_font=False):
    with _SETTINGS_LOCK:
        s = load_settings()
        if theme in VALID_THEMES:
            s["theme"] = theme
            if pair_font and font_family is None:
                s["font_family"] = THEME_DEFAULT_FONT.get(theme, s.get("font_family", "mono"))
        if color_mode in VALID_MODES:
            s["color_mode"] = color_mode
        if font_family in VALID_FONTS:
            s["font_family"] = font_family
        if isinstance(wallpaper, dict):
            cur = dict(s.get("wallpaper") or {})
            if wallpaper.get("mode") in VALID_WALLPAPERS:
                cur["mode"] = wallpaper["mode"]
            if "blur" in wallpaper:
                cur["blur"] = max(0, min(40, int(wallpaper.get("blur") or 0)))
            if "dim" in wallpaper:
                cur["dim"] = max(0, min(75, int(wallpaper.get("dim") or 0)))
            s["wallpaper"] = cur
        save_settings(s)
        return theme_settings_public(s)


def set_studio_license_key(license_key):
    with _SETTINGS_LOCK:
        s = load_settings()
        s["studio_license_key"] = str(license_key or "").strip()[:120]
        save_settings(s)
        return ST.studio_entitlement(s)


def set_spot_settings(gemini_api_key=None, spot_engine=None, spot_sound_source=None, conductor_mode=None):
    with _SETTINGS_LOCK:
        s = load_settings()
        if gemini_api_key is not None:
            s["gemini_api_key"] = str(gemini_api_key).strip()
        if spot_engine in ("auto", "local", "gemini"):
            s["spot_engine"] = spot_engine
        if spot_sound_source in ("smart", "library", "create_forge", "create_ai"):
            s["spot_sound_source"] = spot_sound_source
        if conductor_mode in ("auto", "local", "cloud", "fast_acoustic"):
            s["conductor_mode"] = conductor_mode
        save_settings(s)
        return spot_settings_public(s)


def spot_settings_public(s=None):
    s = s or load_settings()
    key = str(s.get("gemini_api_key") or os.environ.get("SFX_GEMINI_API_KEY") or "").strip()
    hint = ("%s…%s" % (key[:4], key[-4:])) if len(key) >= 10 else ("set" if key else "")
    ssrc = s.get("spot_sound_source")
    cmode = s.get("conductor_mode")
    return {
        "has_gemini_key": bool(key),
        "gemini_hint": hint,
        "spot_engine": s.get("spot_engine") if s.get("spot_engine") in ("auto", "local", "gemini") else "auto",
        "spot_sound_source": ssrc if ssrc in ("smart", "library", "create_forge", "create_ai") else "smart",
        "conductor_mode": cmode if cmode in ("auto", "local", "cloud", "fast_acoustic") else "auto",
    }


def set_create_sfx_settings(elevenlabs_api_key=None, create_engine=None):
    with _SETTINGS_LOCK:
        s = load_settings()
        if elevenlabs_api_key is not None:
            s["elevenlabs_api_key"] = str(elevenlabs_api_key).strip()
        if create_engine in ("forge", "local_ai", "cloud_byok"):
            s["create_sfx_engine"] = create_engine
        save_settings(s)
        return create_sfx_settings_public(s)


def create_sfx_settings_public(s=None):
    s = s or load_settings()
    key = str(s.get("elevenlabs_api_key") or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip()
    hint = ("%s…%s" % (key[:4], key[-4:])) if len(key) >= 10 else ("set" if key else "")
    eng = s.get("create_sfx_engine")
    if eng not in ("forge", "local_ai", "cloud_byok"):
        eng = "forge"
    return {
        "has_cloud_key": bool(key),
        "cloud_hint": hint,
        "create_engine": eng,
    }


def save_settings(s):
    out = dict(s)
    out["locations"] = [_pack_location(x) for x in (s.get("locations") or []) if isinstance(x, dict)]
    pdir = str(out.get("project_sfx_dir") or "").strip()
    if pdir and os.path.isabs(pdir) and "SFX_DATA" not in os.environ:
        home = _home_root()
        np_ = _norm(pdir) if os.path.exists(pdir) else os.path.abspath(pdir)
        if np_.startswith(home.rstrip(os.sep) + os.sep):
            out["project_sfx_dir"] = "~/" + os.path.relpath(np_, home).replace(os.sep, "/")
    with _SETTINGS_LOCK:
        L.write_json(settings_path(), out)


def set_onboarding_done(done=True):
    with _SETTINGS_LOCK:
        s = load_settings()
        s["onboarding_done"] = bool(done)
        save_settings(s)
        return s["onboarding_done"]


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
TOO_BIG_WIN_LOWER = {r"c:\windows", r"c:\program files", r"c:\program files (x86)", r"c:\users", r"c:\programdata"}


def _check_folder(p):
    if not os.path.isdir(p):
        raise ValueError("That folder isn't there: %s" % p)
    drv, tail = os.path.splitdrive(p)
    if p in TOO_BIG or p == _norm("~") or (drv and tail in ("\\", "/", "")) or p.rstrip("\\/").lower() in TOO_BIG_WIN_LOWER:
        raise ValueError("That's a whole disk or your whole home folder. Pick the folder your sounds are in.")
    gen_sfx_root = _norm(os.path.join(data_dir(), "Generated SFX"))
    clean_stems_root = _norm(os.path.join(data_dir(), "Cleaned & Stems"))
    if _inside(p, data_dir()) and not (_inside(p, gen_sfx_root) or _inside(p, clean_stems_root)):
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


def _copy_readable_tree(src_dir, dst_dir):
    """Best-effort recursive copy of readable index files, skipping any corrupted ghost filesystem entries."""
    try:
        names = os.listdir(src_dir)
    except OSError:
        return
    os.makedirs(dst_dir, exist_ok=True)
    for fn in names:
        if fn.startswith("sync.lock"):
            continue
        sp = os.path.join(src_dir, fn)
        dp = os.path.join(dst_dir, fn)
        try:
            st = os.lstat(sp)
        except OSError:
            continue
        if os.path.isdir(sp) and not os.path.islink(sp):
            _copy_readable_tree(sp, dp)
        elif os.path.isfile(sp):
            try:
                if not os.path.exists(dp) or os.path.getsize(dp) != st.st_size:
                    shutil.copy2(sp, dp)
            except OSError:
                pass


def ensure_writable_index(loc_id):
    """Verify the active host layer for a location can actually be written; if an external drive became read-only
    or its index root is unwritable, seed a local index copy in Application Support so updates still succeed."""
    with _SETTINGS_LOCK:
        s = load_settings()
        try:
            loc = get_location(s, loc_id)
        except ValueError:
            return None
        idx = loc["index"]
        target_host = L.active_host_dir(idx)
        if _writable(os.path.join(target_host, "work")):
            return {"key": loc["name"], "root": loc["path"], "idx": idx, "id": loc["id"]}
        if loc.get("index_how") == "local":
            return {"key": loc["name"], "root": loc["path"], "idx": idx, "id": loc["id"]}
        local_idx = os.path.join(data_dir(), "indexes", loc_id)
        _copy_readable_tree(idx, local_idx)
        loc["index"] = local_idx
        loc["index_how"] = "local"
        save_settings(s)
        return {"key": loc["name"], "root": loc["path"], "idx": local_idx, "id": loc["id"]}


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


def model_meta_path(mdir=None):
    return os.path.join(mdir or model_dir(), "model_meta.json")


def _local_model_sizes(mdir=None):
    d = mdir or model_dir()
    out = {}
    for f in MODEL_REQUIRED:
        p = os.path.join(d, f)
        if os.path.isfile(p):
            out[f] = os.path.getsize(p)
    return out


def _http_json(url, timeout=20):
    curl = shutil.which("curl")
    if curl and not url.startswith("http://127.0.0.1:") and not url.startswith("http://localhost:"):
        try:
            r = subprocess.run(
                [curl, "-fsSL", "--max-time", str(int(timeout)),
                 "-H", "Accept: application/vnd.github+json, application/json",
                 "-H", "User-Agent: SearchFX/%s" % app_version(), url],
                capture_output=True, text=True, timeout=timeout + 10,
                **L.subproc_kw(),
            )
            if r.returncode == 0 and r.stdout.strip():
                return json.loads(r.stdout)
        except Exception:
            pass
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json, application/json",
        "User-Agent: SearchFX/%s" % app_version(): "SearchFX/%s" % app_version(),
    }) if False else urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json, application/json",
        "User-Agent": "SearchFX/%s" % app_version(),
    })
    with L.ssl_urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def fetch_remote_model_meta():
    """Inspect upstream CLAP model metadata (revision + required file sizes) without downloading weights."""
    custom_base = (os.environ.get("SFX_MODEL_URL") or "").strip().rstrip("/")
    if custom_base:
        try:
            d = _http_json(custom_base + "/model_manifest.json", timeout=10)
            if isinstance(d, dict) and (d.get("revision") or d.get("sizes")):
                sizes = {k: int(v) for k, v in (d.get("sizes") or {}).items() if int(v or 0) > 0}
                rev = str(d.get("revision") or "") or ("sizes-" + "-".join("%s:%d" % (f, sizes.get(f, 0)) for f in MODEL_REQUIRED))
                return {"revision": rev, "sizes": sizes, "source": custom_base}
        except Exception:
            pass
        sizes = {}
        for f in MODEL_REQUIRED:
            sz = ModelInstall._remote_size(custom_base + "/" + f)
            if sz > 0:
                sizes[f] = sz
        if len(sizes) == len(MODEL_REQUIRED):
            rev = "sizes-" + "-".join("%s:%d" % (f, sizes[f]) for f in MODEL_REQUIRED)
            return {"revision": rev, "sizes": sizes, "source": custom_base}
        raise RuntimeError("Could not read model update info from %s" % custom_base)

    meta_url = (os.environ.get("SFX_MODEL_META_URL") or MODEL_META_URL).strip()
    try:
        d = _http_json(meta_url, timeout=20)
        if isinstance(d, dict):
            sha = str(d.get("sha") or "").strip()
            sizes = {}
            for sib in (d.get("siblings") or []):
                if not isinstance(sib, dict):
                    continue
                fn = sib.get("rfilename")
                sz = (sib.get("lfs") or {}).get("size") if isinstance(sib.get("lfs"), dict) else None
                if not sz:
                    sz = sib.get("size")
                if fn and sz:
                    sizes[str(fn)] = int(sz)
            if sha or sizes:
                rev = sha or ("sizes-" + "-".join("%s:%d" % (f, sizes.get(f, 0)) for f in MODEL_REQUIRED))
                return {"revision": rev, "sizes": sizes, "source": meta_url}
    except Exception:
        pass

    base = MODEL_URL.rstrip("/")
    sizes = {}
    for f in MODEL_REQUIRED:
        sz = ModelInstall._remote_size(base + "/" + f)
        if sz > 0:
            sizes[f] = sz
    if len(sizes) == len(MODEL_REQUIRED):
        rev = "sizes-" + "-".join("%s:%d" % (f, sizes[f]) for f in MODEL_REQUIRED)
        return {"revision": rev, "sizes": sizes, "source": base}
    raise RuntimeError("Couldn't reach the listening model server. Check your internet connection.")


class ModelInstall(object):
    """Gets the listening model into model_dir(): copied from a user-chosen folder or drive edition when given,
    else downloaded (with resume). Also supports safe atomic updates (.update.stage) so an interrupted update
    never breaks an already-installed model."""

    def __init__(self):
        self.state = {"state": "idle", "done": 0, "total": 0, "file": None, "error": None, "source": None,
                      "update": False}
        self._t = None

    def running(self):
        return self._t is not None and self._t.is_alive()

    def start(self, locations, on_done=None, folder=None, force_download=False, update=False, remote_meta=None):
        if self.running():
            return False
        chosen = find_model_in(folder) if (folder and not update) else None
        self.state = {"state": "starting", "done": 0, "total": 0, "file": None, "error": None, "source": None,
                      "update": bool(update), "started": time.time()}
        self._t = threading.Thread(target=self._run,
                                   args=(locations, on_done, chosen, force_download, bool(update), remote_meta),
                                   daemon=True)
        self._t.start()
        return True

    def _run(self, locations, on_done, chosen=None, force_download=False, update=False, remote_meta=None):
        dest = model_dir()
        try:
            os.makedirs(os.path.join(dest, "onnx"), exist_ok=True)
            if update:
                self._download_update(dest, remote_meta=remote_meta)
            elif chosen:
                if _norm(chosen) != _norm(dest):
                    self._copy(chosen, dest, source="folder")
                else:
                    self.state.update(source="folder")
                self._record_meta(dest, src_dir=chosen)
            else:
                src = None if force_download else drive_model(locations)
                if src:
                    self._copy(src, dest, source="drive")
                    self._record_meta(dest, src_dir=src)
                else:
                    self._download(dest)
                    self._record_meta(dest, remote_meta=remote_meta, fetch_remote=True)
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

    def _record_meta(self, dest, src_dir=None, remote_meta=None, fetch_remote=False):
        if src_dir and _norm(src_dir) != _norm(dest):
            src_meta = L.read_json(model_meta_path(src_dir))
            if isinstance(src_meta, dict) and src_meta.get("revision"):
                meta = dict(src_meta, updated_at=time.time())
                try:
                    L.write_json(model_meta_path(dest), meta)
                except OSError:
                    pass
                return
        meta = remote_meta
        if not meta and fetch_remote:
            try:
                meta = fetch_remote_model_meta()
            except Exception:
                meta = None
        sizes = _local_model_sizes(dest)
        rev = (meta or {}).get("revision") or ("sizes-" + "-".join("%s:%d" % (f, sizes.get(f, 0)) for f in MODEL_REQUIRED))
        try:
            L.write_json(model_meta_path(dest), {
                "revision": rev,
                "sizes": sizes,
                "updated_at": time.time(),
                "checked_at": time.time(),
            })
        except OSError:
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

    def _download_update(self, dest, remote_meta=None):
        """Download updated model files beside the active ones first, then swap atomically and clear stale caches."""
        base = (os.environ.get("SFX_MODEL_URL") or MODEL_URL).rstrip("/")
        self.state.update(state="updating", source="internet", update=True)
        meta_sizes = (remote_meta or {}).get("sizes") or {}
        sizes = {f: int(meta_sizes.get(f) or 0) or self._remote_size(base + "/" + f) or MODEL_GUESS_BYTES.get(f, 4000)
                 for f in MODEL_FILES}
        self.state["total"] = sum(sizes.values())
        finished = 0
        staged_pairs = []
        for f in MODEL_FILES:
            out = os.path.join(dest, f)
            staged = out + ".update.stage"
            self.state["file"] = f
            ok = self._fetch(base + "/" + f, staged, lambda n, f=f: self.state.__setitem__("done", finished + n),
                             part_suffix=".part")
            if not ok:
                if f in MODEL_REQUIRED:
                    raise RuntimeError("couldn't download updated %s. Your existing listening model is untouched." % f)
            elif os.path.isfile(staged) and os.path.getsize(staged) > 0:
                staged_pairs.append((staged, out))
            finished += sizes[f]
            self.state["done"] = finished
        for staged, out in staged_pairs:
            os.replace(staged, out)
        # Clear derived calibration & prompt vector caches so the new weights recalibrate cleanly
        for stale in ("calibration.json", "silence.npy", "prompt_vectors.npz"):
            try:
                os.remove(os.path.join(dest, stale))
            except OSError:
                pass
        try:
            L._PROMPT_CACHE.clear()
        except Exception:
            pass
        self._record_meta(dest, remote_meta=remote_meta, fetch_remote=(remote_meta is None))

    @staticmethod
    def _remote_size(url):
        if url.startswith("http://127.0.0.1:") or url.startswith("http://localhost:"):
            try:
                req = urllib.request.Request(url, method="HEAD")
                with L.ssl_urlopen(req, timeout=10) as r:
                    cl = r.headers.get("Content-Length")
                    return int(cl) if cl else 0
            except Exception:
                pass
        curl = shutil.which("curl")
        if curl:
            try:
                out = subprocess.run([curl, "-sIL", "--max-time", "30", url], capture_output=True, text=True,
                                     timeout=40, **L.subproc_kw()).stdout
                sizes = re.findall(r"(?im)^content-length:\s*(\d+)", out)
                if sizes:
                    return int(sizes[-1])
            except Exception:
                pass
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "SearchFX/%s" % app_version()})
            with L.ssl_urlopen(req, timeout=15) as r:
                cl = r.headers.get("Content-Length")
                return int(cl) if cl else 0
        except Exception:
            return 0

    def _fetch(self, url, out, progress, part_suffix=".part"):
        """Download with resume. curl when the OS has it (trusts OS certificates); urllib + certifi otherwise."""
        tmp = out + part_suffix
        use_urllib = url.startswith("http://127.0.0.1:") or url.startswith("http://localhost:")
        curl = None if use_urllib else shutil.which("curl")
        if curl:
            p = subprocess.Popen([curl, "-fsSL", "--retry", "3", "-C", "-", "-o", tmp, url],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **L.subproc_kw())
            while p.poll() is None:
                try:
                    progress(os.path.getsize(tmp))
                except OSError:
                    pass
                time.sleep(0.35)
            if p.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
                os.replace(tmp, out)
                return True
        have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
        req = urllib.request.Request(url, headers={
            "User-Agent": "SearchFX/%s" % app_version(),
            **({"Range": "bytes=%d-" % have} if have else {}),
        })
        try:
            with L.ssl_urlopen(req, timeout=60) as r:
                status = getattr(r, "status", 200)
                append = bool(have and status == 206)
                with open(tmp, "ab" if append else "wb") as fo:
                    n = have if append else 0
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


class ModelUpdater(object):
    """Periodically checks whether upstream listening-model weights have been updated."""

    def __init__(self):
        self._lock = threading.Lock()
        self.remote_meta = None
        self.state = {
            "state": "idle",
            "available": False,
            "current_rev": None,
            "latest_rev": None,
            "checked_at": 0,
            "error": None,
        }

    def refresh_local(self):
        if not model_ready():
            with self._lock:
                self.state.update(state="not_installed", available=False, current_rev=None, error=None)
            return dict(self.state)
        meta = L.read_json(model_meta_path(), {}) or {}
        with self._lock:
            self.state["current_rev"] = (str(meta.get("revision") or "")[:12] or None)
            if self.state["state"] == "not_installed":
                self.state["state"] = "idle"
        return dict(self.state)

    def mark_updated(self):
        meta = L.read_json(model_meta_path(), {}) or {}
        rev = (str(meta.get("revision") or "")[:12] or None)
        now = time.time()
        with self._lock:
            self.state.update(state="up_to_date", available=False, current_rev=rev, latest_rev=rev,
                              checked_at=now, error=None)
        s = load_settings()
        s["model_checked_at"] = now
        save_settings(s)

    def check(self, force=False):
        if not model_ready():
            return self.refresh_local()
        s = load_settings()
        now = time.time()
        last = float(s.get("model_checked_at") or 0)
        if not force and last and (now - last) < MODEL_CHECK_INTERVAL:
            meta = L.read_json(model_meta_path(), {}) or {}
            rev = (str(meta.get("revision") or "")[:12] or None)
            with self._lock:
                if self.state["state"] in ("idle", "not_installed"):
                    self.state.update(state="up_to_date", available=False, current_rev=rev, latest_rev=rev,
                                      checked_at=last, error=None)
                return dict(self.state)
        with self._lock:
            if self.state["state"] == "checking":
                return dict(self.state)
            self.state.update(state="checking", error=None)
        try:
            remote = fetch_remote_model_meta()
            dest = model_dir()
            local_sizes = _local_model_sizes(dest)
            meta = L.read_json(model_meta_path(dest), {}) or {}
            remote_rev = str(remote.get("revision") or "")
            remote_sizes = remote.get("sizes") or {}
            sizes_match = all(
                (not remote_sizes.get(f)) or (local_sizes.get(f) == int(remote_sizes[f]))
                for f in MODEL_REQUIRED
            )
            if not meta.get("revision"):
                if sizes_match and all(remote_sizes.get(f) for f in MODEL_REQUIRED):
                    # Existing install already matches upstream byte-for-byte: adopt without re-downloading 785 MB
                    meta = {"revision": remote_rev, "sizes": local_sizes, "adopted_at": now, "checked_at": now}
                    try:
                        L.write_json(model_meta_path(dest), meta)
                    except OSError:
                        pass
                    available = False
                else:
                    available = not sizes_match
            else:
                available = (bool(remote_rev) and remote_rev != str(meta.get("revision"))) or (not sizes_match)
                if not available:
                    meta["checked_at"] = now
                    try:
                        L.write_json(model_meta_path(dest), meta)
                    except OSError:
                        pass

            cur_short = (str(meta.get("revision") or "")[:12] or "installed")
            lat_short = (remote_rev[:12] or cur_short)
            with self._lock:
                self.remote_meta = remote
                self.state.update(
                    state="available" if available else "up_to_date",
                    available=bool(available),
                    current_rev=cur_short,
                    latest_rev=lat_short,
                    checked_at=now,
                    error=None,
                )
            s = load_settings()
            s["model_checked_at"] = now
            save_settings(s)
        except Exception as e:
            with self._lock:
                self.state.update(state="error", error=str(e) or e.__class__.__name__, checked_at=now)
        return dict(self.state)


# ------------------------------------------------------------------ in-app OTA updater & permissions
def parse_version(v):
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _pick_ota_asset(assets, plat=None, machine=None):
    p = _plat(plat)
    arch = (machine if machine is not None else (platform.machine() or "")).lower()
    is_arm = arch in ("arm64", "aarch64")
    if p == "win32":
        zips = []
        for a in (assets or []):
            if not isinstance(a, dict):
                continue
            name = str(a.get("name") or "")
            low = name.lower()
            url = str(a.get("browser_download_url") or "")
            if not name or not url or not low.endswith(".zip"):
                continue
            if any(tok in low for tok in ("macos", "darwin", "apple-silicon", "apple_silicon", ".app.zip", ".dmg")):
                continue
            if not any(tok in low for tok in ("windows", "-win-", "_win_", "win64", "win_amd64", "win-x64", "windows_x64", "windows-x64")):
                continue
            if is_arm and ("x64" in low or "x86_64" in low or "amd64" in low) and "arm64" in " ".join(str(x.get("name") or "").lower() for x in (assets or [])):
                continue
            zips.append({"name": name, "url": url, "size": int(a.get("size") or 0)})
        # Prefer OTA archive Search_FX_*_Windows_x64.zip first, then Search-FX-*-Windows-x64.zip
        zips.sort(key=lambda x: (0 if x["name"].lower().startswith("search_fx_") else 1, x["name"]))
        return zips[0] if zips else None

    zips, dmgs = [], []
    for a in (assets or []):
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        low = name.lower()
        url = str(a.get("browser_download_url") or "")
        if not name or not url:
            continue
        if any(tok in low for tok in ("windows", "-win-", "_win_", "win64", "win_amd64", "win-x64", "windows_x64", "windows-x64", ".exe", ".msi")):
            continue
        if is_arm and ("x86_64" in low or "intel" in low) and "universal" not in low:
            continue
        if not is_arm and ("arm64" in low or "apple-silicon" in low or "apple_silicon" in low) and "universal" not in low:
            continue
        item = {"name": name, "url": url, "size": int(a.get("size") or 0)}
        if low.endswith(".zip"):
            zips.append(item)
        elif low.endswith(".dmg"):
            dmgs.append(item)
    # Prefer .app.zip first, then any .zip, then .dmg
    zips.sort(key=lambda x: (0 if x["name"].lower().endswith(".app.zip") else 1, x["name"]))
    return (zips[0] if zips else (dmgs[0] if dmgs else None))


class AppUpdater(object):
    """Checks GitHub Releases for a newer Search FX build, unpacks and verifies it, clears quarantine,
    and atomically swaps + relaunches Search FX.app."""

    def __init__(self):
        self._lock = threading.Lock()
        self._t = None
        self.state = {
            "state": "idle",
            "available": False,
            "current": app_version(),
            "latest": None,
            "notes": "",
            "release_url": "https://github.com/%s/releases" % GITHUB_REPO,
            "asset_name": None,
            "asset_size": 0,
            "download_url": None,
            "done": 0,
            "total": 0,
            "error": None,
            "checked_at": 0,
            "can_self_update": bool(bundle_app_path()),
        }

    def running(self):
        return self._t is not None and self._t.is_alive()

    def snapshot(self):
        with self._lock:
            d = dict(self.state)
        d["current"] = app_version()
        d["channel"] = app_channel()
        if is_test_channel() and "SFX_OTA_URL" not in os.environ:
            d["can_self_update"] = False
            d["available"] = False
        else:
            d["can_self_update"] = bool(bundle_app_path())
        return d

    def check(self, current_version=None, force=False):
        cur = (current_version or app_version()).lstrip("vV").strip()
        if is_test_channel() and "SFX_OTA_URL" not in os.environ:
            with self._lock:
                self.state.update(state="up_to_date", available=False, current=cur, latest=cur,
                                  error=None, checked_at=time.time())
            return self.snapshot()
        s = load_settings()
        now = time.time()
        last = float(s.get("ota_checked_at") or 0)
        if not force and last and (now - last) < OTA_CHECK_INTERVAL and self.state["state"] not in ("idle", "error"):
            return self.snapshot()
        with self._lock:
            if self.state["state"] in ("checking", "downloading", "installing", "restarting"):
                return dict(self.state)
            self.state.update(state="checking", current=cur, error=None)
        url = (os.environ.get("SFX_OTA_URL") or OTA_API_URL).strip()
        try:
            rel = _http_json(url, timeout=20)
            if not isinstance(rel, dict):
                raise RuntimeError("Unexpected update response")
            tag = str(rel.get("tag_name") or rel.get("name") or "").strip()
            latest = tag.lstrip("vV").strip() or cur
            asset = _pick_ota_asset(rel.get("assets") or [])
            newer = parse_version(latest) > parse_version(cur) and asset is not None
            notes = str(rel.get("body") or "").strip()
            if len(notes) > 1200:
                notes = notes[:1200].rsplit("\n", 1)[0] + "\n…"
            with self._lock:
                self.state.update(
                    state="available" if newer else "up_to_date",
                    available=bool(newer),
                    current=cur,
                    latest=latest,
                    notes=notes,
                    release_url=str(rel.get("html_url") or ("https://github.com/%s/releases" % GITHUB_REPO)),
                    asset_name=asset["name"] if asset else None,
                    asset_size=asset["size"] if asset else 0,
                    download_url=asset["url"] if asset else None,
                    done=0,
                    total=asset["size"] if asset else 0,
                    error=None,
                    checked_at=now,
                )
            s = load_settings()
            s["ota_checked_at"] = now
            save_settings(s)
        except Exception as e:
            with self._lock:
                self.state.update(state="error", error=str(e) or e.__class__.__name__, checked_at=now)
        return self.snapshot()

    def start_install(self, current_version=None, target_app=None, on_ready_to_quit=None):
        if self.running():
            return False
        target = target_app or bundle_app_path()
        is_win_bundle = bool(target and os.path.isdir(target) and os.path.isfile(os.path.join(target, "Search FX.exe")))
        is_mac_bundle = bool(target and target.endswith(".app") and os.path.isdir(target))
        if not (is_mac_bundle or is_win_bundle):
            raise ValueError("Direct in-app install works inside the packaged Search FX app. Open the GitHub Release page when running from source.")
        parent = os.path.dirname(target.rstrip("\\/"))
        if not os.access(parent, os.W_OK):
            raise ValueError("Search FX doesn't have permission to replace '%s'. Move Search FX to a user-writable folder or download the update from GitHub." % target)
        with self._lock:
            self.state.update(state="downloading", done=0, error=None)
        self._t = threading.Thread(target=self._run_install, args=(current_version, target, on_ready_to_quit), daemon=True)
        self._t.start()
        return True

    def _run_install(self, current_version, target_app, on_ready_to_quit):
        try:
            snap = self.snapshot()
            if not snap.get("available") or not snap.get("download_url"):
                snap = self.check(current_version=current_version, force=True)
            if not snap.get("available") or not snap.get("download_url"):
                raise RuntimeError("Search FX is already on the latest version (%s)." % snap.get("current"))
            latest = re.sub(r"[^A-Za-z0-9._-]+", "_", str(snap.get("latest") or "latest"))
            stage = os.path.join(cache_dir(), "ota-stage-%s" % latest)
            shutil.rmtree(stage, ignore_errors=True)
            os.makedirs(stage, exist_ok=True)
            asset_name = os.path.basename(snap["asset_name"] or "SearchFX-update.zip")
            archive = os.path.join(stage, asset_name)
            total = int(snap.get("asset_size") or 0) or ModelInstall._remote_size(snap["download_url"])
            with self._lock:
                self.state.update(state="downloading", done=0, total=total, error=None)

            mi = ModelInstall()
            ok = mi._fetch(snap["download_url"], archive, lambda n: self._set_done(n))
            if not ok or not os.path.isfile(archive) or os.path.getsize(archive) == 0:
                raise RuntimeError("Couldn't download the update package. Check your internet connection and try again.")

            with self._lock:
                self.state.update(state="installing", done=total or os.path.getsize(archive))

            unpacked = os.path.join(stage, "unpacked")
            os.makedirs(unpacked, exist_ok=True)
            if asset_name.lower().endswith(".zip"):
                self._unpack_zip(archive, unpacked)
            elif asset_name.lower().endswith(".dmg"):
                self._unpack_dmg(archive, unpacked)
            else:
                raise RuntimeError("Unsupported update archive: %s" % asset_name)

            is_win_target = os.path.isfile(os.path.join(target_app, "Search FX.exe"))
            if is_win_target:
                staged_app = self._find_win_bundle(unpacked)
                if not staged_app:
                    raise RuntimeError("The downloaded Windows update did not contain Search FX.exe.")
                self._verify_win_bundle(staged_app)
                script_path = os.path.join(stage, "apply_searchfx_update.cmd")
                self._write_win_swap_script(script_path, os.getpid(), target_app, staged_app, stage)
            else:
                staged_app = self._find_app_bundle(unpacked)
                if not staged_app:
                    raise RuntimeError("The downloaded update did not contain Search FX.app.")
                self._verify_app_bundle(staged_app)
                if os.path.exists("/usr/bin/xattr"):
                    subprocess.run(["/usr/bin/xattr", "-cr", staged_app], capture_output=True)
                script_path = os.path.join(stage, "apply_searchfx_update.sh")
                self._write_swap_script(script_path, os.getpid(), target_app, staged_app, stage)

            if os.environ.get("SFX_OTA_DRY_RUN") == "1":
                with self._lock:
                    self.state.update(state="ready_dry_run", staged_app=staged_app, script_path=script_path,
                                      finished=time.time())
                return

            with self._lock:
                self.state.update(state="restarting", finished=time.time())
            if is_win_target:
                subprocess.Popen(["cmd.exe", "/c", script_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 **L.subproc_kw(detached=True, plat="win32"))
            else:
                subprocess.Popen(["/bin/bash", script_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            time.sleep(0.35)
            if on_ready_to_quit:
                on_ready_to_quit()
        except Exception as e:
            with self._lock:
                self.state.update(state="error", error=str(e) or e.__class__.__name__)

    def _set_done(self, n):
        with self._lock:
            self.state["done"] = int(n)
            if self.state.get("total", 0) < int(n):
                self.state["total"] = int(n)

    @staticmethod
    def _unpack_zip(archive, dest):
        if os.path.exists("/usr/bin/ditto"):
            r = subprocess.run(["/usr/bin/ditto", "-xk", archive, dest], capture_output=True, text=True, timeout=180)
            if r.returncode == 0:
                return
        with zipfile.ZipFile(archive, "r") as zf:
            for info in zf.infolist():
                out = zf.extract(info, dest)
                mode = info.external_attr >> 16
                if mode:
                    try:
                        os.chmod(out, mode)
                    except OSError:
                        pass

    @staticmethod
    def _unpack_dmg(archive, dest):
        r = subprocess.run(["/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-plist", archive],
                           capture_output=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError("Couldn't open the downloaded DMG.")
        pl = plistlib.loads(r.stdout)
        mount = None
        for ent in (pl.get("system-entities") or []):
            if ent.get("mount-point"):
                mount = ent["mount-point"]
                break
        if not mount:
            raise RuntimeError("Couldn't mount the downloaded DMG.")
        try:
            app_in_dmg = None
            for name in os.listdir(mount):
                if name.endswith(".app"):
                    app_in_dmg = os.path.join(mount, name)
                    break
            if not app_in_dmg:
                raise RuntimeError("No .app bundle found inside the DMG.")
            subprocess.run(["/usr/bin/ditto", app_in_dmg, os.path.join(dest, os.path.basename(app_in_dmg))],
                           check=True, capture_output=True, timeout=180)
        finally:
            subprocess.run(["/usr/bin/hdiutil", "detach", mount, "-quiet"], capture_output=True, timeout=60)

    @staticmethod
    def _find_app_bundle(root):
        for dirpath, dirnames, _ in os.walk(root):
            for d in sorted(dirnames):
                if d.endswith(".app") and not d.startswith("._"):
                    return os.path.join(dirpath, d)
        return None

    @staticmethod
    def _verify_app_bundle(app_path):
        info_p = os.path.join(app_path, "Contents", "Info.plist")
        macos_d = os.path.join(app_path, "Contents", "MacOS")
        if not os.path.isfile(info_p) or not os.path.isdir(macos_d):
            raise RuntimeError("The downloaded Search FX.app bundle is incomplete.")
        exe_name = APP_NAME
        try:
            with open(info_p, "rb") as f:
                pl = plistlib.load(f)
                exe_name = str(pl.get("CFBundleExecutable") or APP_NAME)
        except Exception:
            pass
        exe_p = os.path.join(macos_d, exe_name)
        if not os.path.isfile(exe_p) or not os.access(exe_p, os.X_OK):
            raise RuntimeError("The downloaded Search FX executable is missing or not runnable.")

    @staticmethod
    def _find_win_bundle(root):
        if os.path.isfile(os.path.join(root, "Search FX.exe")):
            return root
        for dirpath, _, filenames in os.walk(root):
            if "Search FX.exe" in filenames:
                return dirpath
        return None

    @staticmethod
    def _verify_win_bundle(win_dir):
        exe_p = os.path.join(win_dir, "Search FX.exe")
        main_p = os.path.join(win_dir, "Resources", "app", "main.py")
        py_dll = os.path.join(win_dir, "Resources", "python", "python312.dll")
        if not os.path.isfile(exe_p) or not os.path.isfile(main_p) or not os.path.isfile(py_dll):
            raise RuntimeError("The downloaded Windows Search FX update package is incomplete.")
        with open(exe_p, "rb") as f:
            if f.read(2) != b"MZ":
                raise RuntimeError("The downloaded Search FX.exe is not a valid Windows executable.")

    @staticmethod
    def _write_win_swap_script(script_path, pid, target_dir, staged_dir, stage_dir):
        t_norm = os.path.normpath(target_dir).rstrip("\\/")
        s_norm = os.path.normpath(staged_dir).rstrip("\\/")
        stg_norm = os.path.normpath(stage_dir).rstrip("\\/")
        script = "\r\n".join([
            "@echo off",
            "setlocal",
            'set "PID=%d"' % int(pid),
            'set "TARGET=%s"' % t_norm,
            'set "STAGED=%s"' % s_norm,
            'set "STAGE_DIR=%s"' % stg_norm,
            'set "BACKUP=%TARGET%.ota-backup"',
            "for /L %%I in (1,1,60) do (",
            '  tasklist /FI "PID eq %PID%" 2>NUL | find /I "%PID%" >NUL',
            "  if errorlevel 1 goto :do_swap",
            "  ping -n 2 127.0.0.1 >NUL",
            ")",
            ":do_swap",
            'if exist "%BACKUP%" rmdir /S /Q "%BACKUP%" >NUL 2>&1',
            'if exist "%TARGET%" move /Y "%TARGET%" "%BACKUP%" >NUL 2>&1',
            'move /Y "%STAGED%" "%TARGET%" >NUL 2>&1',
            "if errorlevel 1 (",
            '  if exist "%BACKUP%" move /Y "%BACKUP%" "%TARGET%" >NUL 2>&1',
            "  exit /b 1",
            ")",
            'if exist "%BACKUP%" rmdir /S /Q "%BACKUP%" >NUL 2>&1',
            'start "" "%TARGET%\\Search FX.exe"',
            'rmdir /S /Q "%STAGE_DIR%" >NUL 2>&1',
            "exit /b 0",
            "",
        ])
        L.write_text(script_path, script)

    @staticmethod
    def _sh_quote(s):
        return "'" + str(s).replace("'", "'\"'\"'") + "'"

    @classmethod
    def _write_swap_script(cls, script_path, pid, target_app, staged_app, stage_dir):
        script = "\n".join([
            "#!/bin/bash",
            "PID=%d" % int(pid),
            "TARGET=%s" % cls._sh_quote(target_app),
            "STAGED=%s" % cls._sh_quote(staged_app),
            "STAGE_DIR=%s" % cls._sh_quote(stage_dir),
            'BACKUP="${TARGET}.ota-backup"',
            "for _ in $(seq 1 120); do",
            '  kill -0 "$PID" 2>/dev/null || break',
            "  sleep 0.25",
            "done",
            'rm -rf "$BACKUP"',
            'if [ -d "$TARGET" ]; then',
            '  mv "$TARGET" "$BACKUP" || exit 1',
            "fi",
            'if mv "$STAGED" "$TARGET"; then',
            '  rm -rf "$BACKUP"',
            '  /usr/bin/xattr -cr "$TARGET" >/dev/null 2>&1 || true',
            '  /usr/bin/open -n "$TARGET" >/dev/null 2>&1 || true',
            '  rm -rf "$STAGE_DIR" >/dev/null 2>&1 || true',
            "else",
            '  [ -d "$BACKUP" ] && mv "$BACKUP" "$TARGET"',
            "  exit 1",
            "fi",
            "",
        ])
        L.write_text(script_path, script)
        os.chmod(script_path, 0o755)


_SYSTEM_VOLUMES = {"macintosh hd", "macintosh hd - data", "preboot", "recovery", "vm", "update", "home", "net"}


def permissions_status():
    """Live readiness & macOS permissions summary for the Setup & Tour screen."""
    s = load_settings()
    vols_ok = True
    ext_count = 0
    if sys.platform == "darwin":
        try:
            names = os.listdir("/Volumes")
            vols_ok = os.access("/Volumes", os.R_OK)
            for n in names:
                if n.startswith(".") or n.lower() in _SYSTEM_VOLUMES:
                    continue
                vp = os.path.join("/Volumes", n)
                try:
                    if os.path.isdir(vp) and os.path.realpath(vp) != "/":
                        ext_count += 1
                except OSError:
                    pass
        except OSError:
            vols_ok = False
    elif sys.platform == "win32":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            mask = int(k32.GetLogicalDrives())
            sys_drv = (os.environ.get("SystemDrive") or "C:").upper().rstrip("\\/")
            for idx_d in range(26):
                if not (mask & (1 << idx_d)):
                    continue
                drv_letter = "%s:" % chr(65 + idx_d)
                drv_root = drv_letter + "\\"
                dtype = int(k32.GetDriveTypeW(ctypes.c_wchar_p(drv_root)))
                # DRIVE_REMOVABLE=2, DRIVE_FIXED=3, DRIVE_REMOTE=4
                if dtype in (2, 3, 4) and drv_letter != sys_drv and os.path.isdir(drv_root):
                    ext_count += 1
        except Exception:
            pass

    locs = []
    for loc in s["locations"]:
        p = loc["path"]
        is_on = online(loc)
        readable = bool(is_on and os.access(p, os.R_OK | os.X_OK))
        locs.append({
            "id": loc["id"],
            "name": loc["name"],
            "path": p,
            "online": is_on,
            "readable": readable,
            "index_how": loc.get("index_how"),
            "index_writable": bool(is_on and _writable(loc["index"])),
        })

    free_gb = 0.0
    try:
        free_gb = round(shutil.disk_usage(data_dir()).free / float(1024 ** 3), 1)
    except OSError:
        pass
    m_ready = model_ready()
    home = os.path.expanduser("~")
    def _dir_readable(sub):
        dp = os.path.join(home, sub)
        return bool(not os.path.exists(dp) or os.access(dp, os.R_OK))
    return {
        "platform": sys.platform,
        "volumes_ok": vols_ok,
        "external_drives": ext_count,
        "desktop_ok": _dir_readable("Desktop"),
        "documents_ok": _dir_readable("Documents"),
        "downloads_ok": _dir_readable("Downloads"),
        "movies_ok": _dir_readable("Videos" if sys.platform == "win32" else "Movies"),
        "locations": locs,
        "all_locations_readable": all(x["readable"] for x in locs if x["online"]),
        "free_gb": free_gb,
        "storage_ok": bool(m_ready or free_gb >= 1.2),
        "model_ready": m_ready,
        "vision_ready": vision_ready(),
        "sfxgen_ready": sfxgen_ready(),
        "clean_split_ready": clean_split_ready(),
        "conductor_ready": conductor_ready(),
        "accessibility_ok": accessibility_trusted(),
        "nle_extensions": NX.extensions_status(),
        "installed_nles": editor_settings_public(s)["installed_nles"],
        "efficiency_qos": bool((sys.platform == "darwin" and os.path.exists("/usr/sbin/taskpolicy")) or sys.platform == "win32"),
        "onboarding_done": bool(s.get("onboarding_done")),
    }


# ------------------------------------------------------------------ Editor's Cut: Project SFX Pin & 1-Click NLE Bridge (v1.4)
_NLE_CACHE = {"at": 0.0, "val": None}


def accessibility_trusted():
    """Return True if macOS Accessibility trust is enabled for optional 1-key playhead keystroke placement."""
    if sys.platform != "darwin":
        return False
    try:
        import ctypes
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        lib.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(lib.AXIsProcessTrusted())
    except Exception:
        return False


def detect_nles(force=False):
    """Discover installed and currently running NLEs (Premiere Pro, DaVinci Resolve, Final Cut Pro) on this Mac."""
    now = time.time()
    if not force and _NLE_CACHE["val"] is not None and (now - _NLE_CACHE["at"] < 8.0):
        return _NLE_CACHE["val"]

    installed = {}
    running = set()
    if sys.platform == "darwin":
        apps_root = "/Applications"
        try:
            entries = sorted(os.listdir(apps_root))
        except OSError:
            entries = []
        # Premiere Pro (matches Adobe Premiere Pro 2027, 2026, 2025, etc.)
        prem_candidates = []
        for e in entries:
            full = os.path.join(apps_root, e)
            if "premiere pro" in e.lower():
                if e.endswith(".app") and os.path.isdir(full):
                    prem_candidates.append(full)
                elif os.path.isdir(full):
                    try:
                        for sub in sorted(os.listdir(full)):
                            if "premiere pro" in sub.lower() and sub.endswith(".app") and "uninstall" not in sub.lower():
                                prem_candidates.append(os.path.join(full, sub))
                    except OSError:
                        pass
        if prem_candidates:
            installed["premiere"] = {"id": "premiere", "label": "Premiere", "full_name": os.path.splitext(os.path.basename(prem_candidates[-1]))[0], "app": prem_candidates[-1]}

        for cand in ("/Applications/DaVinci Resolve/DaVinci Resolve.app", "/Applications/DaVinci Resolve.app"):
            if os.path.isdir(cand):
                installed["resolve"] = {"id": "resolve", "label": "Resolve", "full_name": "DaVinci Resolve", "app": cand}
                break

        if os.path.isdir("/Applications/Final Cut Pro.app"):
            installed["fcp"] = {"id": "fcp", "label": "Final Cut", "full_name": "Final Cut Pro", "app": "/Applications/Final Cut Pro.app"}

        try:
            ps_out = (subprocess.run(["/bin/ps", "-ax", "-o", "comm="], capture_output=True, text=True, timeout=3).stdout or "").lower()
            if "adobe premiere pro" in ps_out:
                running.add("premiere")
            if "davinci resolve" in ps_out or "/resolve" in ps_out:
                running.add("resolve")
            if "final cut pro" in ps_out:
                running.add("fcp")
        except Exception:
            pass
    elif sys.platform == "win32":
        for pf_env in ("ProgramFiles", "ProgramW6432"):
            pf = os.environ.get(pf_env) or r"C:\Program Files"
            adobe_dir = os.path.join(pf, "Adobe")
            if os.path.isdir(adobe_dir):
                try:
                    for sub in sorted(os.listdir(adobe_dir)):
                        if "adobe premiere pro" in sub.lower():
                            exe_p = os.path.join(adobe_dir, sub, "Adobe Premiere Pro.exe")
                            if os.path.isfile(exe_p):
                                installed["premiere"] = {"id": "premiere", "label": "Premiere", "full_name": sub, "app": exe_p}
                except OSError:
                    pass
            res_exe = os.path.join(pf, "Blackmagic Design", "DaVinci Resolve", "Resolve.exe")
            if os.path.isfile(res_exe):
                installed["resolve"] = {"id": "resolve", "label": "Resolve", "full_name": "DaVinci Resolve", "app": res_exe}
        try:
            tl = (subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                                 timeout=4, **L.subproc_kw()).stdout or "").lower()
            if "adobe premiere pro.exe" in tl:
                running.add("premiere")
            if '"resolve.exe"' in tl or "resolve.exe" in tl:
                running.add("resolve")
        except Exception:
            pass

    for k, info in installed.items():
        info["running"] = (k in running)

    # Pick active default target: running NLE first, else installed Premiere -> Resolve -> FCP -> Finder
    active = "finder"
    for pref in ("premiere", "resolve", "fcp"):
        if pref in running and pref in installed:
            active = pref
            break
    if active == "finder":
        for pref in ("premiere", "resolve", "fcp"):
            if pref in installed:
                active = pref
                break

    res = {
        "installed": installed,
        "running": sorted(running),
        "default_target": active,
    }
    _NLE_CACHE["at"] = now
    _NLE_CACHE["val"] = res
    return res


def default_pulls_staging_dir():
    """Fallback project staging folder when no episode SFX folder is pinned yet, so NLE drops never link directly to removable library drives."""
    if "SFX_DATA" in os.environ:
        d = os.path.join(data_dir(), "Project_SFX_Pulls")
    elif sys.platform == "darwin":
        d = os.path.join(os.path.expanduser("~/Movies"), "Search FX Pulls")
    elif sys.platform == "win32":
        vids = os.path.join(os.path.expanduser("~"), "Videos")
        d = os.path.join(vids, "Search FX Pulls") if os.path.isdir(vids) else os.path.join(data_dir(), "Project_SFX_Pulls")
    else:
        d = os.path.join(data_dir(), "Project_SFX_Pulls")
    os.makedirs(d, exist_ok=True)
    return d


def set_editor_settings(project_sfx_dir=None, nle_target=None, nle_auto_place=None):
    with _SETTINGS_LOCK:
        s = load_settings()
        if project_sfx_dir is not None:
            raw = str(project_sfx_dir).strip()
            if not raw:
                s["project_sfx_dir"] = ""
            else:
                p = _norm(raw)
                if not os.path.isdir(p):
                    raise ValueError("That project folder isn't there: %s" % raw)
                for loc in s["locations"]:
                    if _inside(p, loc["path"]):
                        raise ValueError('Pick your editing project\'s SFX folder, not a folder inside your "%s" sound library.' % loc["name"])
                s["project_sfx_dir"] = p
        if nle_target in ("auto", "premiere", "resolve", "fcp", "finder"):
            s["nle_target"] = nle_target
        if nle_auto_place is not None:
            s["nle_auto_place"] = bool(nle_auto_place)
        save_settings(s)
        return editor_settings_public(s)


def active_project_sfx_dir(s=None):
    """Return (path, is_pinned): the pinned Project SFX folder if valid & online, else the auto pulls folder."""
    s = s or load_settings()
    p = str(s.get("project_sfx_dir") or "").strip()
    if p and os.path.isdir(p) and _writable(p):
        return p, True
    return default_pulls_staging_dir(), False


def editor_settings_public(s=None):
    s = s or load_settings()
    p = str(s.get("project_sfx_dir") or "").strip()
    pinned_online = bool(p and os.path.isdir(p))
    nles = detect_nles()
    tgt_pref = s.get("nle_target") if s.get("nle_target") in ("auto", "premiere", "resolve", "fcp", "finder") else "auto"
    resolved = nles["default_target"] if tgt_pref == "auto" else tgt_pref
    inst = nles["installed"].get(resolved)
    fm_short = "Explorer" if sys.platform == "win32" else "Finder"
    fm_full = "File Explorer" if sys.platform == "win32" else "Finder"
    btn_label = inst["label"] if inst else (fm_short if resolved == "finder" else resolved.title())
    return {
        "project_sfx_dir": p,
        "project_sfx_name": os.path.basename(p.rstrip(os.sep)) if p else "",
        "project_pinned": bool(p),
        "project_online": pinned_online,
        "nle_target": tgt_pref,
        "resolved_nle": resolved,
        "nle_label": btn_label,
        "nle_full_name": inst["full_name"] if inst else fm_full,
        "nle_running": bool(inst and inst.get("running")),
        "nle_auto_place": bool(s.get("nle_auto_place")),
        "accessibility_ok": accessibility_trusted(),
        "installed_nles": list(nles["installed"].values()),
    }


def stage_file_in_project(src_path, dest_dir=None):
    """Copy a sound file into the active Project SFX folder (deduplicated by filename + byte size) so the NLE
    always links to a project-local file (0 offline media) while the original library file stays untouched."""
    if not src_path or not os.path.isfile(src_path):
        raise FileNotFoundError("Sound file not found: %s" % src_path)
    target_dir = dest_dir or active_project_sfx_dir()[0]
    os.makedirs(target_dir, exist_ok=True)
    if _norm(os.path.dirname(src_path)) == _norm(target_dir):
        return src_path
    base = os.path.basename(src_path)
    stem, ext = os.path.splitext(base)
    src_size = os.path.getsize(src_path)
    cand = os.path.join(target_dir, base)
    idx = 2
    while os.path.exists(cand):
        try:
            if os.path.getsize(cand) == src_size:
                return cand
        except OSError:
            pass
        cand = os.path.join(target_dir, "%s_%d%s" % (stem, idx, ext))
        idx += 1
    shutil.copy2(src_path, cand)
    return cand


def _try_resolve_direct_script(clip_path):
    """When DaVinci Resolve's free local Python scripting module is available & active, import clip into a
    'Search FX' Media Pool bin and append/place directly on the active timeline."""
    if sys.platform == "win32":
        pdata = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
        mod_dir = os.path.join(pdata, "Blackmagic Design", "DaVinci Resolve", "Support", "Developer", "Scripting", "Modules")
    else:
        mod_dir = "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules"
    if not os.path.isdir(mod_dir):
        return False, ""
    try:
        if mod_dir not in sys.path:
            sys.path.append(mod_dir)
        import DaVinciResolveScript as dvr  # type: ignore
        resolve = dvr.scriptapp("Resolve")
        if not resolve:
            return False, ""
        pm = resolve.GetProjectManager()
        proj = pm.GetCurrentProject() if pm else None
        mp = proj.GetMediaPool() if proj else None
        if not proj or not mp:
            return False, ""
        items = mp.ImportMedia([clip_path])
        if not items:
            return False, ""
        tl = proj.GetCurrentTimeline()
        if tl:
            mp.AppendToTimeline(items)
            return True, "Imported & placed on active DaVinci Resolve timeline"
        return True, "Imported into DaVinci Resolve Media Pool"
    except Exception:
        return False, ""


def send_clip_to_nle(clip_path, target=None, auto_place=None):
    """Copy file to OS clipboard and send directly to Premiere Pro, DaVinci Resolve, Final Cut Pro, Finder, or Explorer."""
    s = load_settings()
    ed = editor_settings_public(s)
    resolved = ed["resolved_nle"] if (not target or target == "auto") else target
    want_auto_place = ed["nle_auto_place"] if auto_place is None else bool(auto_place)
    nles = detect_nles()
    inst = nles["installed"].get(resolved)
    fm_full = "File Explorer" if sys.platform == "win32" else "Finder"
    paste_key = "Ctrl+V" if sys.platform == "win32" else "⌘V"

    if os.environ.get("SFX_NLE_DRY_RUN") == "1" or sys.platform not in ("darwin", "win32"):
        return {
            "ok": True,
            "dry_run": True,
            "path": clip_path,
            "nle": resolved,
            "nle_name": inst["full_name"] if inst else fm_full,
            "auto_placed": bool(want_auto_place and ed["accessibility_ok"]),
            "note": "Staged %s for %s" % (os.path.basename(clip_path), inst["full_name"] if inst else fm_full),
        }

    # 1. Always arm OS File Clipboard (macOS POSIX file or Win32 CF_HDROP) so Cmd+V / Ctrl+V pastes immediately
    L.copy_file_to_clipboard(clip_path)

    # 2. Dispatch to target NLE
    if resolved == "resolve":
        ok_dvr, msg_dvr = _try_resolve_direct_script(clip_path)
        if ok_dvr:
            return {"ok": True, "path": clip_path, "nle": "resolve", "nle_name": "DaVinci Resolve",
                    "auto_placed": True, "note": msg_dvr}

    if sys.platform == "win32":
        if inst and os.path.isfile(inst["app"]):
            try:
                subprocess.Popen([inst["app"], os.path.normpath(clip_path)], **L.subproc_kw())
            except Exception:
                pass
            hint = (
                "Loaded in %s (copied to SFX folder) — press . to drop at playhead or %s to paste" % (inst["label"], paste_key)
                if resolved == "premiere"
                else "Sent to %s (copied to SFX folder & clipboard — press %s on timeline)" % (inst["full_name"], paste_key)
            )
            return {
                "ok": True,
                "path": clip_path,
                "nle": resolved,
                "nle_name": inst["full_name"],
                "auto_placed": False,
                "note": hint,
            }
        L.reveal_in_file_manager(clip_path)
        return {
            "ok": True,
            "path": clip_path,
            "nle": "finder",
            "nle_name": fm_full,
            "auto_placed": False,
            "note": "Copied to SFX folder & clipboard (%s to paste into your NLE)" % paste_key,
        }

    if inst and os.path.isdir(inst["app"]):
        subprocess.Popen(["open", "-a", inst["app"], clip_path])
        placed = False
        if want_auto_place and accessibility_trusted() and resolved in ("premiere", "resolve"):
            key_script = (
                'delay 0.32\ntell application "System Events" to keystroke "."'
                if resolved == "premiere"
                else 'delay 0.32\ntell application "System Events" to key code 109'
            )
            subprocess.Popen(["osascript", "-e", key_script])
            placed = True
        hint = (
            "Sent & dropped at %s playhead!" % inst["label"]
            if placed
            else ("Loaded in %s (copied to SFX folder) — press . to drop at playhead or ⌘V to paste"
                  if resolved == "premiere"
                  else "Sent to %s (copied to SFX folder & clipboard — press ⌘V on timeline)" % inst["full_name"])
        )
        return {
            "ok": True,
            "path": clip_path,
            "nle": resolved,
            "nle_name": inst["full_name"],
            "auto_placed": placed,
            "note": hint,
        }

    L.reveal_in_file_manager(clip_path)
    return {
        "ok": True,
        "path": clip_path,
        "nle": "finder",
        "nle_name": "Finder",
        "auto_placed": False,
        "note": "Copied to SFX folder & clipboard (⌘V to paste into your NLE)",
    }


# ------------------------------------------------------------------ Video Spotter local vision model installer
VISION_URL = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main"
VISION_FILES = [
    "tokenizer.json",
    "preprocessor_config.json",
    "config.json",
    "onnx/vision_model_quantized.onnx",
    "onnx/text_model_quantized.onnx",
]
VISION_REQUIRED = (
    "tokenizer.json",
    "onnx/vision_model_quantized.onnx",
    "onnx/text_model_quantized.onnx",
)
VISION_GUESS_BYTES = {
    "onnx/vision_model_quantized.onnx": 89_120_000,
    "onnx/text_model_quantized.onnx": 64_500_000,
    "tokenizer.json": 2_225_000,
}


def vision_ready(vdir=None):
    d = vdir or vision_dir()
    for f in VISION_REQUIRED:
        p = os.path.join(d, f)
        if not os.path.isfile(p) or os.path.getsize(p) == 0:
            return False
    return True


def find_vision_in(folder):
    if not folder:
        raise ValueError("No folder given.")
    p = _norm(folder)
    if not os.path.isdir(p):
        raise ValueError("That folder isn't there: %s" % folder)
    cands = [p, os.path.dirname(p), os.path.join(p, "clip"), os.path.join(p, "models", "clip")]
    try:
        for sub in sorted(os.listdir(p)):
            sp = os.path.join(p, sub)
            if not sub.startswith(".") and os.path.isdir(sp):
                cands.extend([sp, os.path.join(sp, "clip"), os.path.join(sp, "models", "clip")])
    except OSError:
        pass
    for c in cands:
        if vision_ready(c):
            return c
    raise ValueError("That folder doesn't hold the Search FX local vision model "
                     "(look for tokenizer.json and onnx/vision_model_quantized.onnx).")


class VisionModelInstall(object):
    """Downloads or copies the ~155 MB MIT-licensed CLIP-ViT ONNX vision model on demand."""

    def __init__(self):
        self.state = {"state": "idle", "done": 0, "total": 0, "file": None, "error": None, "source": None}
        self._t = None

    def running(self):
        return self._t is not None and self._t.is_alive()

    def start(self, on_done=None, folder=None):
        if self.running():
            return False
        chosen = find_vision_in(folder) if folder else None
        self.state = {"state": "starting", "done": 0, "total": 0, "file": None, "error": None,
                      "source": None, "started": time.time()}
        self._t = threading.Thread(target=self._run, args=(on_done, chosen), daemon=True)
        self._t.start()
        return True

    def _run(self, on_done, chosen=None):
        dest = vision_dir()
        mi = ModelInstall()
        try:
            os.makedirs(os.path.join(dest, "onnx"), exist_ok=True)
            if chosen:
                if _norm(chosen) != _norm(dest):
                    files = [f for f in VISION_FILES if os.path.exists(os.path.join(chosen, f))]
                    self.state.update(state="copying", source="folder",
                                      total=sum(os.path.getsize(os.path.join(chosen, f)) for f in files))
                    done = 0
                    for f in files:
                        out = os.path.join(dest, f)
                        src_p = os.path.join(chosen, f)
                        self.state["file"] = f
                        tmp = out + ".part"
                        shutil.copy2(src_p, tmp)
                        os.replace(tmp, out)
                        done += os.path.getsize(out)
                        self.state["done"] = done
                else:
                    self.state.update(source="folder")
            else:
                base = (os.environ.get("SFX_VISION_URL") or VISION_URL).rstrip("/")
                self.state.update(state="downloading", source="internet")
                sizes = {f: mi._remote_size(base + "/" + f) or VISION_GUESS_BYTES.get(f, 2000) for f in VISION_FILES}
                self.state["total"] = sum(sizes.values())
                finished = 0
                for f in VISION_FILES:
                    out = os.path.join(dest, f)
                    if os.path.exists(out) and os.path.getsize(out) > 0:
                        finished += sizes[f]
                        self.state["done"] = finished
                        continue
                    self.state["file"] = f
                    ok = mi._fetch(base + "/" + f, out, lambda n, f=f: self.state.__setitem__("done", finished + n))
                    if not ok and f in VISION_REQUIRED:
                        raise RuntimeError("couldn't download %s. Check the internet connection and try again." % f)
                    finished += sizes[f]
                    self.state["done"] = finished
            if not vision_ready(dest):
                raise RuntimeError("the vision model files are incomplete")
            self.state.update(state="done", finished=time.time())
        except Exception as e:
            self.state.update(state="error", error=str(e) or e.__class__.__name__)
            return
        if on_done:
            try:
                on_done()
            except Exception:
                pass


def sfxgen_ready(mdir=None):
    import sfx_forge as FG
    return FG.sfxgen_ready(mdir or sfxgen_dir())


def find_sfxgen_in(folder):
    import sfx_forge as FG
    return FG.find_sfxgen_in(folder)


class SfxGenModelInstall(object):
    """Downloads or copies the optional ~683 MB Stable Audio 3.0 Small SFX 4-bit ONNX bundle on demand."""

    def __init__(self):
        self.state = {"state": "idle", "done": 0, "total": 0, "file": None, "error": None, "source": None}
        self._t = None

    def running(self):
        return self._t is not None and self._t.is_alive()

    def start(self, on_done=None, folder=None):
        if self.running():
            return False
        chosen = find_sfxgen_in(folder) if folder else None
        self.state = {"state": "starting", "done": 0, "total": 0, "file": None, "error": None,
                      "source": None, "started": time.time()}
        self._t = threading.Thread(target=self._run, args=(on_done, chosen), daemon=True)
        self._t.start()
        return True

    def _run(self, on_done, chosen=None):
        import sfx_forge as FG
        dest = sfxgen_dir()
        mi = ModelInstall()
        try:
            os.makedirs(os.path.join(dest, "onnx"), exist_ok=True)
            os.makedirs(os.path.join(dest, "tokenizer"), exist_ok=True)
            if chosen:
                if _norm(chosen) != _norm(dest):
                    all_rels = [r[0] for r in FG.SFXGEN_MANIFEST]
                    files = [rel for rel in all_rels if os.path.isfile(os.path.join(chosen, *rel.split("/")))]
                    self.state.update(state="copying", source="folder",
                                      total=sum(os.path.getsize(os.path.join(chosen, *rel.split("/"))) for rel in files))
                    done = 0
                    for rel in files:
                        out = os.path.join(dest, *rel.split("/"))
                        os.makedirs(os.path.dirname(out), exist_ok=True)
                        src_p = os.path.join(chosen, *rel.split("/"))
                        self.state["file"] = rel
                        tmp = out + ".part"
                        shutil.copy2(src_p, tmp)
                        os.replace(tmp, out)
                        done += os.path.getsize(out)
                        self.state["done"] = done
                else:
                    self.state.update(source="folder")
            else:
                override_base = (os.environ.get("SFX_GEN_URL") or "").strip().rstrip("/")
                self.state.update(state="downloading", source="internet")
                items = []
                for rel, base_url, guess_b, is_req in FG.SFXGEN_MANIFEST:
                    url = (override_base + "/" + rel) if override_base else (base_url.rstrip("/") + "/" + rel)
                    sz = mi._remote_size(url) or guess_b
                    items.append((rel, url, sz, is_req))
                self.state["total"] = sum(x[2] for x in items)
                finished = 0
                for rel, url, sz, is_req in items:
                    out = os.path.join(dest, *rel.split("/"))
                    os.makedirs(os.path.dirname(out), exist_ok=True)
                    if os.path.isfile(out) and os.path.getsize(out) > 0:
                        finished += sz
                        self.state["done"] = finished
                        continue
                    self.state["file"] = rel
                    ok = mi._fetch(url, out, lambda n, fin=finished: self.state.__setitem__("done", fin + n))
                    if not ok and is_req:
                        raise RuntimeError("couldn't download %s. Check the internet connection and try again." % rel)
                    finished += sz
                    self.state["done"] = finished
            if not FG.sfxgen_ready(dest, require_chunks=not bool(chosen or os.environ.get("SFX_GEN_URL"))):
                raise RuntimeError("the offline SFX generator model files are incomplete")
            self.state.update(state="done", finished=time.time())
        except Exception as e:
            self.state.update(state="error", error=str(e) or e.__class__.__name__)
            return
        if on_done:
            try:
                on_done()
            except Exception:
                pass


def clean_split_ready(mdir=None):
    import audio_clean as AC
    return AC.clean_split_ready(mdir or clean_split_dir())


def find_clean_split_in(folder):
    import audio_clean as AC
    return AC.find_clean_split_in(folder)


class CleanSplitModelInstall(object):
    """Downloads or copies the offline ~241 MB MIT-licensed 3-model Clean & Split ONNX pack on demand."""

    def __init__(self):
        self.state = {"state": "idle", "done": 0, "total": 0, "file": None, "error": None, "source": None}
        self._t = None

    def running(self):
        return self._t is not None and self._t.is_alive()

    def start(self, on_done=None, folder=None):
        if self.running():
            return False
        chosen = find_clean_split_in(folder) if folder else None
        self.state = {"state": "starting", "done": 0, "total": 0, "file": None, "error": None,
                      "source": None, "started": time.time()}
        self._t = threading.Thread(target=self._run, args=(on_done, chosen), daemon=True)
        self._t.start()
        return True

    def _run(self, on_done, chosen=None):
        import audio_clean as AC
        dest = clean_split_dir()
        mi = ModelInstall()
        try:
            os.makedirs(dest, exist_ok=True)
            if chosen:
                if _norm(chosen) != _norm(dest):
                    all_fns = [r[0] for r in AC.CLEAN_SPLIT_MANIFEST]
                    files = [fn for fn in all_fns if os.path.isfile(os.path.join(chosen, fn))]
                    self.state.update(state="copying", source="folder",
                                      total=sum(os.path.getsize(os.path.join(chosen, fn)) for fn in files))
                    done = 0
                    for fn in files:
                        out = os.path.join(dest, fn)
                        src_p = os.path.join(chosen, fn)
                        self.state["file"] = fn
                        tmp = out + ".part"
                        shutil.copy2(src_p, tmp)
                        os.replace(tmp, out)
                        done += os.path.getsize(out)
                        self.state["done"] = done
                else:
                    self.state.update(source="folder")
            else:
                override_base = (os.environ.get("SFX_CLEAN_URL") or "").strip().rstrip("/")
                self.state.update(state="downloading", source="internet")
                items = []
                for local_fn, remote_fn, base_url, guess_b, is_req in AC.CLEAN_SPLIT_MANIFEST:
                    url = (override_base + "/" + local_fn) if override_base else (base_url.rstrip("/") + "/" + remote_fn)
                    sz = mi._remote_size(url) or guess_b
                    items.append((local_fn, url, sz, is_req))
                self.state["total"] = sum(x[2] for x in items)
                finished = 0
                for local_fn, url, sz, is_req in items:
                    out = os.path.join(dest, local_fn)
                    if os.path.isfile(out) and os.path.getsize(out) > 0:
                        finished += sz
                        self.state["done"] = finished
                        continue
                    self.state["file"] = local_fn
                    ok = mi._fetch(url, out, lambda n, fin=finished: self.state.__setitem__("done", fin + n))
                    if not ok and is_req:
                        raise RuntimeError("couldn't download %s. Check the internet connection and try again." % local_fn)
                    finished += sz
                    self.state["done"] = finished
            if not AC.clean_split_ready(dest):
                raise RuntimeError("the Clean & Split audio model files are incomplete")
            self.state.update(state="done", finished=time.time())
        except Exception as e:
            self.state.update(state="error", error=str(e) or e.__class__.__name__)
            return
        if on_done:
            try:
                on_done()
            except Exception:
                pass


def conductor_ready(mdir=None):
    import conductor as CD
    return CD.conductor_ready(mdir or conductor_dir())


def find_conductor_in(folder):
    import conductor as CD
    return CD.find_conductor_in(folder)


class ConductorModelInstall(object):
    """Downloads or copies the offline ~1.42 GB Apache-2.0 Qwen3-1.7B INT4 ONNX Sound Conductor on demand."""

    def __init__(self):
        self.state = {"state": "idle", "done": 0, "total": 0, "file": None, "error": None, "source": None}
        self._t = None

    def running(self):
        return self._t is not None and self._t.is_alive()

    def start(self, on_done=None, folder=None):
        if self.running():
            return False
        chosen = find_conductor_in(folder) if folder else None
        self.state = {"state": "starting", "done": 0, "total": 0, "file": None, "error": None,
                      "source": None, "started": time.time()}
        self._t = threading.Thread(target=self._run, args=(on_done, chosen), daemon=True)
        self._t.start()
        return True

    def _run(self, on_done, chosen=None):
        import conductor as CD
        dest = conductor_dir()
        mi = ModelInstall()
        try:
            os.makedirs(dest, exist_ok=True)
            if chosen:
                if _norm(chosen) != _norm(dest):
                    all_fns = [r[0] for r in CD.CONDUCTOR_MANIFEST]
                    files = [fn for fn in all_fns if os.path.isfile(os.path.join(chosen, fn))]
                    self.state.update(state="copying", source="folder",
                                      total=sum(os.path.getsize(os.path.join(chosen, fn)) for fn in files))
                    done = 0
                    for fn in files:
                        out = os.path.join(dest, fn)
                        src_p = os.path.join(chosen, fn)
                        self.state["file"] = fn
                        tmp = out + ".part"
                        shutil.copy2(src_p, tmp)
                        os.replace(tmp, out)
                        done += os.path.getsize(out)
                        self.state["done"] = done
                else:
                    self.state.update(source="folder")
            else:
                base = (os.environ.get("SFX_CONDUCTOR_URL") or CD.CONDUCTOR_BASE_URL).strip().rstrip("/")
                self.state.update(state="downloading", source="internet")
                items = []
                for fn, guess_b, is_req in CD.CONDUCTOR_MANIFEST:
                    url = base + "/" + fn
                    sz = mi._remote_size(url) or guess_b
                    items.append((fn, url, sz, is_req))
                self.state["total"] = sum(x[2] for x in items)
                finished = 0
                for fn, url, sz, is_req in items:
                    out = os.path.join(dest, fn)
                    if os.path.isfile(out) and os.path.getsize(out) > 0:
                        finished += sz
                        self.state["done"] = finished
                        continue
                    self.state["file"] = fn
                    ok = mi._fetch(url, out, lambda n, fin=finished: self.state.__setitem__("done", fin + n))
                    if not ok and is_req:
                        raise RuntimeError("couldn't download %s. Check the internet connection and try again." % fn)
                    finished += sz
                    self.state["done"] = finished
            if not CD.conductor_ready(dest, require_full_weights=not bool(chosen or os.environ.get("SFX_CONDUCTOR_URL"))):
                raise RuntimeError("the AI Sound Conductor model files are incomplete")
            self.state.update(state="done", finished=time.time())
        except Exception as e:
            self.state.update(state="error", error=str(e) or e.__class__.__name__)
            return
        if on_done:
            try:
                on_done()
            except Exception:
                pass
