#!/usr/bin/env python3
"""SearchFX Studio — Multi-Project Post-Production Sound & Music Editing Suite.
Copyright (c) 2026 NeoMyth.ai. Governed by STUDIO-LICENSE.txt (Free Beta / Proprietary Commercial Rights Reserved).

Provides:
1. Modular Studio Entitlement Gate (`studio_entitlement`) ready for future standalone licensing/monetization.
2. Complete Hierarchical Project Management (`Projects -> Folders -> Nested Subfolders -> Episodes / Video Cuts`)
   with automatic on-disk workspace folders (`01_Videos/`, `02_SFX/`, `03_Music/`, `04_Exports/`).
3. Pro 6-Track Sound & Music Timeline Operations (frame-accurate non-destructive clip trimming, split/razor at
   playhead, fade-in/fade-out, gain, color-coded SMPTE timeline markers, per-track locks, AI Music Auto-Score
   with Dialogue Auto-Ducking, and a 30-step Undo/Redo history stack).
4. Sample-Accurate 48 kHz 24-bit Stereo WAV Master & Stem Mixdown + muxed Video `.mp4` Renderer so creators can
   finish sound & music mixes completely inside SearchFX Studio or hand off via Premiere `.xml` / Resolve `.fcpxml`.
"""

import copy
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

import numpy as np

try:
    import soundfile as sf
except Exception:
    sf = None

import sfxlib as L
import spotter as SP

STUDIO_EDITION = "free_beta"
STUDIO_VERSION = "2.0.0"
MARKER_COLORS = ("gold", "red", "emerald", "cyan", "violet")


def studio_entitlement(settings=None):
    """Central entitlement boundary for SearchFX Studio (1-line switch for future paid license activation)."""
    s = settings or {}
    lic_key = str(s.get("studio_license_key") or "").strip()
    require_paid = os.environ.get("SFX_STUDIO_REQUIRE_KEY") == "1"
    unlocked = (not require_paid) or (len(lic_key) >= 12 and lic_key.upper().startswith("NFX-"))
    return {
        "edition": "pro_licensed" if lic_key.upper().startswith("NFX-") else STUDIO_EDITION,
        "tier_label": "SearchFX Studio · Licensed" if lic_key.upper().startswith("NFX-") else "SearchFX Studio · Free Beta",
        "unlocked": unlocked,
        "has_key": bool(lic_key),
        "license_file": "STUDIO-LICENSE.txt",
    }


def _slug(name, fallback="Untitled"):
    s = re.sub(r"[^\w\-\. ]+", "_", str(name or "").strip()).strip(" ._")
    return (re.sub(r"\s+", "_", s)[:64] or fallback)


def format_smpte(sec, fps=24.0):
    fps_i = max(1, int(round(float(fps or 24.0))))
    tot_f = max(0, int(round(max(0.0, float(sec or 0.0)) * float(fps or 24.0))))
    ff = tot_f % fps_i
    tot_s = tot_f // fps_i
    ss = tot_s % 60
    mm = (tot_s // 60) % 60
    hh = tot_s // 3600
    return "%02d:%02d:%02d:%02d" % (hh, mm, ss, ff)


class StudioManager(object):
    """Thread-safe Project / Folder / Subfolder / Episode & Undo-Redo Timeline manager for SearchFX Studio."""

    MAX_UNDO = 30

    def __init__(self, support_dir, default_projects_root=None):
        self.support_dir = support_dir
        self.manifest_path = os.path.join(support_dir, "studio_projects.json")
        self.sessions_dir = os.path.join(support_dir, "studio_sessions")
        os.makedirs(self.sessions_dir, exist_ok=True)
        if default_projects_root:
            self.projects_root = default_projects_root
        elif "SFX_DATA" in os.environ:
            self.projects_root = os.path.join(support_dir, "Studio_Projects")
        else:
            self.projects_root = os.path.join(os.path.expanduser("~/Movies"), "SearchFX Studio")
        os.makedirs(self.projects_root, exist_ok=True)
        self._lock = threading.RLock()
        self._undo = {}   # episode_id -> [session_snapshots]
        self._redo = {}   # episode_id -> [session_snapshots]

    # ------------------------------------------------------------------ Manifest & Legacy Migration
    def _load_manifest(self):
        with self._lock:
            m = L.read_json(self.manifest_path)
            if not isinstance(m, dict) or not isinstance(m.get("projects"), list):
                m = {
                    "version": 1,
                    "active_project_id": "",
                    "active_episode_id": "",
                    "projects": [],
                }
            return m

    def _save_manifest(self, m):
        with self._lock:
            os.makedirs(self.support_dir, exist_ok=True)
            L.write_json(self.manifest_path, m)

    def _ensure_project_dirs(self, root_dir):
        for sub in ("01_Videos", "02_SFX", "03_Music", "04_Exports"):
            try:
                os.makedirs(os.path.join(root_dir, sub), exist_ok=True)
            except OSError:
                pass

    def _session_path(self, ep_id):
        return os.path.join(self.sessions_dir, "%s.json" % ep_id)

    def ensure_initialized(self, legacy_spot_session_path=None):
        """Ensure at least one Studio project exists, migrating any existing v1.3/v1.4 spot_session.json seamlessly."""
        with self._lock:
            m = self._load_manifest()
            if m["projects"]:
                return m
            proj_id = "proj_" + uuid.uuid4().hex[:8]
            p_root = os.path.join(self.projects_root, "Studio_Workspace")
            self._ensure_project_dirs(p_root)
            fld_id = "fld_" + uuid.uuid4().hex[:8]
            proj = {
                "id": proj_id,
                "name": "Studio Workspace",
                "root_dir": p_root,
                "created_at": time.time(),
                "updated_at": time.time(),
                "folders": [{"id": fld_id, "name": "Episodes & Cuts", "parent_id": ""}],
                "episodes": [],
            }
            if legacy_spot_session_path and os.path.isfile(legacy_spot_session_path):
                legacy = L.read_json(legacy_spot_session_path)
                if isinstance(legacy, dict) and isinstance(legacy.get("video"), dict):
                    vp = legacy["video"].get("path") or ""
                    if vp or legacy.get("cues"):
                        ep_id = "ep_" + uuid.uuid4().hex[:8]
                        legacy.setdefault("markers", [])
                        legacy.setdefault("locked_lanes", [])
                        legacy.setdefault("auto_duck_music", True)
                        L.write_json(self._session_path(ep_id), legacy)
                        proj["episodes"].append({
                            "id": ep_id,
                            "name": legacy["video"].get("stem") or os.path.basename(vp),
                            "folder_id": fld_id,
                            "video_path": vp,
                            "video_name": legacy["video"].get("name") or os.path.basename(vp),
                            "duration": float(legacy["video"].get("duration") or 0.0),
                            "fps": float(legacy["video"].get("fps") or 24.0),
                            "cue_count": len(legacy.get("cues") or []),
                            "created_at": legacy.get("created_at") or time.time(),
                            "updated_at": time.time(),
                        })
                        m["active_episode_id"] = ep_id
            m["projects"].append(proj)
            m["active_project_id"] = proj_id
            self._save_manifest(m)
            return m

    def snapshot(self, legacy_spot_session_path=None, settings=None):
        with self._lock:
            m = self.ensure_initialized(legacy_spot_session_path)
            active_proj = next((p for p in m["projects"] if p["id"] == m.get("active_project_id")), None)
            if not active_proj and m["projects"]:
                active_proj = m["projects"][0]
                m["active_project_id"] = active_proj["id"]
                self._save_manifest(m)
            ep_id = m.get("active_episode_id") or ""
            return {
                "entitlement": studio_entitlement(settings),
                "projects_root": self.projects_root,
                "active_project_id": m.get("active_project_id") or "",
                "active_episode_id": ep_id,
                "projects": m["projects"],
                "active_project_sfx_dir": os.path.join(active_proj["root_dir"], "02_SFX") if active_proj else "",
                "active_project_exports_dir": os.path.join(active_proj["root_dir"], "04_Exports") if active_proj else "",
                "undo_count": len(self._undo.get(ep_id) or []),
                "redo_count": len(self._redo.get(ep_id) or []),
            }

    def load_active_session(self, legacy_spot_session_path=None):
        with self._lock:
            m = self.ensure_initialized(legacy_spot_session_path)
            ep_id = m.get("active_episode_id") or ""
            if not ep_id:
                return None
            p = self._session_path(ep_id)
            sess = L.read_json(p)
            if isinstance(sess, dict):
                sess.setdefault("markers", [])
                sess.setdefault("locked_lanes", [])
                sess.setdefault("auto_duck_music", True)
                return sess
            return None

    def save_active_session(self, sess, push_history=False, prev_sess=None):
        with self._lock:
            m = self.ensure_initialized()
            ep_id = m.get("active_episode_id") or ""
            if not ep_id:
                # Auto-create an episode entry under active project if spotter finished without one selected
                proj = next((p for p in m["projects"] if p["id"] == m.get("active_project_id")), None) or m["projects"][0]
                ep_id = "ep_" + uuid.uuid4().hex[:8]
                vid = (sess or {}).get("video") or {}
                fld_id = proj["folders"][0]["id"] if proj.get("folders") else ""
                proj.setdefault("episodes", []).append({
                    "id": ep_id,
                    "name": vid.get("stem") or "Untitled Cut",
                    "folder_id": fld_id,
                    "video_path": vid.get("path") or "",
                    "video_name": vid.get("name") or "Audio Timeline",
                    "duration": float(vid.get("duration") or 30.0),
                    "fps": float(vid.get("fps") or 24.0),
                    "cue_count": len((sess or {}).get("cues") or []),
                    "created_at": time.time(),
                    "updated_at": time.time(),
                })
                m["active_project_id"] = proj["id"]
                m["active_episode_id"] = ep_id

            if sess is None:
                try:
                    os.remove(self._session_path(ep_id))
                except OSError:
                    pass
                self._undo.pop(ep_id, None)
                self._redo.pop(ep_id, None)
                return

            if push_history and isinstance(prev_sess, dict):
                stack = self._undo.setdefault(ep_id, [])
                stack.append(copy.deepcopy(prev_sess))
                if len(stack) > self.MAX_UNDO:
                    stack.pop(0)
                self._redo[ep_id] = []

            sess.setdefault("markers", [])
            sess.setdefault("locked_lanes", [])
            sess.setdefault("auto_duck_music", True)
            L.write_json(self._session_path(ep_id), sess)

            # Sync episode metadata in manifest
            for p in m["projects"]:
                for ep in p.get("episodes", []):
                    if ep["id"] == ep_id:
                        vid = sess.get("video") or {}
                        ep["cue_count"] = len(sess.get("cues") or [])
                        if vid.get("duration"):
                            ep["duration"] = float(vid["duration"])
                        if vid.get("fps"):
                            ep["fps"] = float(vid["fps"])
                        if vid.get("path"):
                            ep["video_path"] = vid["path"]
                            ep["video_name"] = vid.get("name") or os.path.basename(vid["path"])
                        ep["updated_at"] = time.time()
                        p["updated_at"] = time.time()
            self._save_manifest(m)

    # ------------------------------------------------------------------ Project / Folder / Subfolder / Episode CRUD
    def create_project(self, name, custom_root=None):
        clean = str(name or "").strip()[:80]
        if not clean:
            raise ValueError("Enter a project name.")
        with self._lock:
            m = self.ensure_initialized()
            pid = "proj_" + uuid.uuid4().hex[:8]
            if custom_root and str(custom_root).strip():
                base = os.path.realpath(os.path.abspath(os.path.expanduser(str(custom_root).strip())))
                root_dir = os.path.join(base, _slug(clean))
            else:
                root_dir = os.path.join(self.projects_root, _slug(clean))
                idx = 2
                while os.path.exists(root_dir):
                    root_dir = os.path.join(self.projects_root, "%s_%d" % (_slug(clean), idx))
                    idx += 1
            self._ensure_project_dirs(root_dir)
            f1 = "fld_" + uuid.uuid4().hex[:8]
            f2 = "fld_" + uuid.uuid4().hex[:8]
            proj = {
                "id": pid,
                "name": clean,
                "root_dir": root_dir,
                "created_at": time.time(),
                "updated_at": time.time(),
                "folders": [
                    {"id": f1, "name": "Episodes", "parent_id": ""},
                    {"id": f2, "name": "Reels & Cutdowns", "parent_id": ""},
                ],
                "episodes": [],
            }
            m["projects"].append(proj)
            m["active_project_id"] = pid
            m["active_episode_id"] = ""
            self._save_manifest(m)
            return proj

    def select_project(self, project_id):
        with self._lock:
            m = self.ensure_initialized()
            proj = next((p for p in m["projects"] if p["id"] == project_id), None)
            if not proj:
                raise ValueError("Project not found.")
            m["active_project_id"] = proj["id"]
            eps = proj.get("episodes") or []
            if not any(e["id"] == m.get("active_episode_id") for e in eps):
                m["active_episode_id"] = eps[0]["id"] if eps else ""
            self._save_manifest(m)
            return proj

    def rename_project(self, project_id, new_name):
        clean = str(new_name or "").strip()[:80]
        if not clean:
            raise ValueError("Enter a project name.")
        with self._lock:
            m = self.ensure_initialized()
            proj = next((p for p in m["projects"] if p["id"] == project_id), None)
            if not proj:
                raise ValueError("Project not found.")
            proj["name"] = clean
            proj["updated_at"] = time.time()
            self._save_manifest(m)
            return proj

    def delete_project(self, project_id):
        with self._lock:
            m = self.ensure_initialized()
            if len(m["projects"]) <= 1:
                raise ValueError("Keep at least one project in SearchFX Studio.")
            proj = next((p for p in m["projects"] if p["id"] == project_id), None)
            if not proj:
                raise ValueError("Project not found.")
            for ep in proj.get("episodes", []):
                try:
                    os.remove(self._session_path(ep["id"]))
                except OSError:
                    pass
                self._undo.pop(ep["id"], None)
                self._redo.pop(ep["id"], None)
            m["projects"] = [p for p in m["projects"] if p["id"] != project_id]
            if m.get("active_project_id") == project_id:
                m["active_project_id"] = m["projects"][0]["id"]
                eps = m["projects"][0].get("episodes") or []
                m["active_episode_id"] = eps[0]["id"] if eps else ""
            self._save_manifest(m)
            return True

    def create_folder(self, project_id, name, parent_id=""):
        clean = str(name or "").strip()[:64]
        if not clean:
            raise ValueError("Enter a folder name.")
        with self._lock:
            m = self.ensure_initialized()
            proj = next((p for p in m["projects"] if p["id"] == (project_id or m.get("active_project_id"))), None)
            if not proj:
                raise ValueError("Project not found.")
            pid = str(parent_id or "").strip()
            if pid and not any(f["id"] == pid for f in proj.get("folders", [])):
                raise ValueError("Parent folder not found.")
            fld = {"id": "fld_" + uuid.uuid4().hex[:8], "name": clean, "parent_id": pid}
            proj.setdefault("folders", []).append(fld)
            # Mirror human folder hierarchy inside 01_Videos on disk
            chain = [clean]
            cur_p = pid
            fmap = {f["id"]: f for f in proj["folders"]}
            while cur_p and cur_p in fmap:
                chain.insert(0, fmap[cur_p]["name"])
                cur_p = fmap[cur_p].get("parent_id") or ""
            try:
                os.makedirs(os.path.join(proj["root_dir"], "01_Videos", *[_slug(x) for x in chain]), exist_ok=True)
            except OSError:
                pass
            proj["updated_at"] = time.time()
            self._save_manifest(m)
            return fld

    def rename_folder(self, project_id, folder_id, new_name):
        clean = str(new_name or "").strip()[:64]
        if not clean:
            raise ValueError("Enter a folder name.")
        with self._lock:
            m = self.ensure_initialized()
            proj = next((p for p in m["projects"] if p["id"] == (project_id or m.get("active_project_id"))), None)
            if not proj:
                raise ValueError("Project not found.")
            fld = next((f for f in proj.get("folders", []) if f["id"] == folder_id), None)
            if not fld:
                raise ValueError("Folder not found.")
            fld["name"] = clean
            proj["updated_at"] = time.time()
            self._save_manifest(m)
            return fld

    def delete_folder(self, project_id, folder_id):
        with self._lock:
            m = self.ensure_initialized()
            proj = next((p for p in m["projects"] if p["id"] == (project_id or m.get("active_project_id"))), None)
            if not proj:
                raise ValueError("Project not found.")
            # Collect folder + all nested descendant subfolders
            to_del = {folder_id}
            added = True
            while added:
                added = False
                for f in proj.get("folders", []):
                    if f.get("parent_id") in to_del and f["id"] not in to_del:
                        to_del.add(f["id"])
                        added = True
            proj["folders"] = [f for f in proj.get("folders", []) if f["id"] not in to_del]
            fallback_fld = proj["folders"][0]["id"] if proj["folders"] else ""
            for ep in proj.get("episodes", []):
                if ep.get("folder_id") in to_del:
                    ep["folder_id"] = fallback_fld
            proj["updated_at"] = time.time()
            self._save_manifest(m)
            return True

    def create_episode(self, project_id="", folder_id="", name="", video_path="", duration=30.0, fps=24.0, copy_video=False):
        with self._lock:
            m = self.ensure_initialized()
            proj = next((p for p in m["projects"] if p["id"] == (project_id or m.get("active_project_id"))), None)
            if not proj:
                proj = m["projects"][0]
            self._ensure_project_dirs(proj["root_dir"])
            fld = str(folder_id or "").strip()
            if not fld and proj.get("folders"):
                fld = proj["folders"][0]["id"]

            vp = str(video_path or "").strip()
            if vp:
                vp = os.path.realpath(os.path.abspath(os.path.expanduser(vp)))
                if not os.path.isfile(vp):
                    raise ValueError("Video file not found: %s" % video_path)
                if copy_video:
                    dst_v = os.path.join(proj["root_dir"], "01_Videos", os.path.basename(vp))
                    if os.path.realpath(dst_v) != vp and not os.path.exists(dst_v):
                        shutil.copy2(vp, dst_v)
                    vp = dst_v
                vinfo = SP.probe_video(vp)
            else:
                dur = max(3.0, min(7200.0, float(duration or 30.0)))
                rate_fps = float(fps or 24.0)
                stem = _slug(name or "Audio_Sequence")
                vinfo = {
                    "path": "",
                    "name": "%s (Audio Timeline)" % (name or "Untitled Sequence"),
                    "stem": stem,
                    "duration": dur,
                    "fps": rate_fps,
                    "width": 1920,
                    "height": 1080,
                    "has_audio": False,
                }

            ep_name = str(name or "").strip()[:80] or vinfo["stem"]
            ep_id = "ep_" + uuid.uuid4().hex[:8]
            blank_sess = {
                "ok": True,
                "engine": "studio_manual",
                "density": "balanced",
                "created_at": time.time(),
                "video": vinfo,
                "shots": [{"shot": 1, "start": 0.0, "end": float(vinfo["duration"]), "mid": round(float(vinfo["duration"]) * 0.5, 4), "peak_t": round(float(vinfo["duration"]) * 0.5, 4), "peak_strength": 1.0, "whip_in": False}],
                "guide_has_speech": False,
                "auto_duck_music": True,
                "markers": [],
                "locked_lanes": [],
                "cues": [],
            }
            L.write_json(self._session_path(ep_id), blank_sess)
            ep_meta = {
                "id": ep_id,
                "name": ep_name,
                "folder_id": fld,
                "video_path": vinfo["path"],
                "video_name": vinfo["name"],
                "duration": float(vinfo["duration"]),
                "fps": float(vinfo["fps"]),
                "cue_count": 0,
                "created_at": time.time(),
                "updated_at": time.time(),
            }
            proj.setdefault("episodes", []).append(ep_meta)
            m["active_project_id"] = proj["id"]
            m["active_episode_id"] = ep_id
            proj["updated_at"] = time.time()
            self._save_manifest(m)
            return ep_meta, blank_sess

    def select_episode(self, episode_id):
        with self._lock:
            m = self.ensure_initialized()
            for p in m["projects"]:
                for ep in p.get("episodes", []):
                    if ep["id"] == episode_id:
                        m["active_project_id"] = p["id"]
                        m["active_episode_id"] = ep["id"]
                        self._save_manifest(m)
                        return ep, L.read_json(self._session_path(ep["id"]))
            raise ValueError("Episode or video cut not found.")

    def duplicate_episode(self, episode_id, new_name=""):
        with self._lock:
            m = self.ensure_initialized()
            for p in m["projects"]:
                for ep in p.get("episodes", []):
                    if ep["id"] == episode_id:
                        new_id = "ep_" + uuid.uuid4().hex[:8]
                        sess = copy.deepcopy(L.read_json(self._session_path(ep["id"])) or {})
                        sess["created_at"] = time.time()
                        L.write_json(self._session_path(new_id), sess)
                        dup = dict(ep)
                        dup["id"] = new_id
                        dup["name"] = (str(new_name or "").strip() or ("%s (Cut Copy)" % ep["name"]))[:80]
                        dup["created_at"] = time.time()
                        dup["updated_at"] = time.time()
                        p["episodes"].append(dup)
                        m["active_project_id"] = p["id"]
                        m["active_episode_id"] = new_id
                        self._save_manifest(m)
                        return dup, sess
            raise ValueError("Episode not found.")

    def rename_episode(self, episode_id, new_name, folder_id=None):
        clean = str(new_name or "").strip()[:80]
        with self._lock:
            m = self.ensure_initialized()
            for p in m["projects"]:
                for ep in p.get("episodes", []):
                    if ep["id"] == episode_id:
                        if clean:
                            ep["name"] = clean
                        if folder_id is not None:
                            ep["folder_id"] = str(folder_id)
                        ep["updated_at"] = time.time()
                        self._save_manifest(m)
                        return ep
            raise ValueError("Episode not found.")

    def delete_episode(self, episode_id):
        with self._lock:
            m = self.ensure_initialized()
            for p in m["projects"]:
                before = len(p.get("episodes") or [])
                p["episodes"] = [e for e in (p.get("episodes") or []) if e["id"] != episode_id]
                if len(p["episodes"]) != before:
                    try:
                        os.remove(self._session_path(episode_id))
                    except OSError:
                        pass
                    self._undo.pop(episode_id, None)
                    self._redo.pop(episode_id, None)
                    if m.get("active_episode_id") == episode_id:
                        m["active_episode_id"] = p["episodes"][0]["id"] if p["episodes"] else ""
                    self._save_manifest(m)
                    return True
            raise ValueError("Episode not found.")

    # ------------------------------------------------------------------ Multi-Step Undo / Redo (Cmd+Z / Shift+Cmd+Z)
    def undo(self):
        with self._lock:
            m = self.ensure_initialized()
            ep_id = m.get("active_episode_id") or ""
            stack = self._undo.get(ep_id) or []
            if not ep_id or not stack:
                return None
            cur = L.read_json(self._session_path(ep_id))
            if isinstance(cur, dict):
                self._redo.setdefault(ep_id, []).append(copy.deepcopy(cur))
            prev = stack.pop()
            self.save_active_session(prev, push_history=False)
            return prev

    def redo(self):
        with self._lock:
            m = self.ensure_initialized()
            ep_id = m.get("active_episode_id") or ""
            rstack = self._redo.get(ep_id) or []
            if not ep_id or not rstack:
                return None
            cur = L.read_json(self._session_path(ep_id))
            if isinstance(cur, dict):
                self._undo.setdefault(ep_id, []).append(copy.deepcopy(cur))
            nxt = rstack.pop()
            self.save_active_session(nxt, push_history=False)
            return nxt

    # ------------------------------------------------------------------ Pro 6-Track Timeline Editing Operations
    def apply_timeline_action(self, sess, body, index, peaks_fn=None):
        """Execute non-destructive NLE timeline actions with automatic Undo snapshot recording."""
        if not isinstance(sess, dict) or not isinstance(sess.get("video"), dict):
            raise ValueError("Select or create an episode timeline first.")
        prev = copy.deepcopy(sess)
        act = str(body.get("sub_action") or body.get("action") or "").strip()
        vdur = max(0.5, float(sess["video"].get("duration") or 30.0))
        fps = max(1.0, float(sess["video"].get("fps") or 24.0))
        locked = set(sess.get("locked_lanes") or [])

        def snap_f(t_val):
            return round(round(max(0.0, float(t_val)) * fps) / fps, 4)

        if act == "drop_library_item":
            rec_i = int(body.get("i"))
            if rec_i < 0 or rec_i >= len(index.recs):
                raise ValueError("Sound record not found in library.")
            r = index.recs[rec_i]
            p = index.path(r)
            if not os.path.isfile(p):
                raise ValueError("Audio file is offline: %s" % p)
            ln = str(body.get("lane") or ("music" if r.get("type") == "music" else "hits")).lower()
            if ln not in SP.LANE_META:
                ln = "hits"
            if ln in locked:
                raise ValueError("The %s track is currently locked. Unlock it first." % ln.upper())

            t_at = snap_f(min(vdur - 0.08, max(0.0, float(body.get("time") or 0.0))))
            pr = L.public_record(r, p)
            pr["i"] = rec_i
            sdur = max(0.12, float(r.get("dur") or 1.0))
            pks = peaks_fn(index, r) if peaks_fn else L.waveform_peaks(r, p, bins=96)
            pr["peak_offset"] = 0.0 if ln in ("music", "ambience") else SP._transient_offset_sec(pks, sdur, ln)
            pr["peak_ready"] = True

            s_in = float(body.get("source_in") or 0.0)
            clip_dur = float(body.get("clip_dur") or (min(sdur - s_in, vdur - t_at) if ln in ("music", "ambience") else min(sdur - s_in, 4.5)))
            clip_dur = max(0.12, min(sdur - s_in, vdur - t_at, clip_dur))
            gain = SP.LANE_META[ln]["default_gain"]
            if ln == "music" and sess.get("auto_duck_music") and sess.get("guide_has_speech"):
                gain -= 5.5

            has_custom_slice = ("source_in" in body) or ("clip_dur" in body)
            new_cue = {
                "id": "cue_%s" % uuid.uuid4().hex[:8],
                "lane": ln,
                "start": t_at,
                "hit": t_at,
                "end": round(min(vdur, t_at + clip_dur), 4),
                "timeline_in": t_at,
                "timeline_out": round(min(vdur, t_at + clip_dur), 4),
                "source_in": round(s_in, 4),
                "custom_trim": bool(has_custom_slice or ln == "music"),
                "fade_in": 0.45 if ln == "music" else (0.18 if ln == "ambience" else 0.015),
                "fade_out": 0.90 if ln == "music" else (0.24 if ln == "ambience" else 0.06),
                "label": str(body.get("label") or r.get("name") or "Library Sound")[:64],
                "query": str(r.get("name") or "")[:100],
                "shape": r.get("kind") or ("steady" if ln in ("music", "ambience") else "one-shot"),
                "gain_db": round(float(body.get("gain_db") if body.get("gain_db") is not None else gain), 1),
                "confidence": 1.0,
                "source": "library_drop",
                "selected": 0,
                "muted": False,
                "marked": False,
                "approved": True,
                "nudge_sec": 0.0,
                "candidates": [pr],
            }
            SP._recompute_cue_placement(new_cue, video_dur=vdur)
            sess.setdefault("cues", []).append(new_cue)
            sess["cues"].sort(key=lambda c: (float(c.get("timeline_in") or c.get("hit") or 0), SP.LANE_ORDER.index(c.get("lane") or "hits")))
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": new_cue, "session": sess}

        if act == "auto_score_music":
            if "music" in locked:
                raise ValueError("Unlock the Music track before running Auto-Score.")
            mood = str(body.get("prompt") or "").strip()
            if not mood:
                # Infer mood from spotted ambience/hit cues
                cue_words = " ".join(str(c.get("label") or "") for c in (sess.get("cues") or [])[:10]).lower()
                if any(w in cue_words for w in ("sword", "fight", "blast", "explosion", "fire", "gun")):
                    mood = "intense dramatic action percussion strings score"
                elif any(w in cue_words for w in ("horror", "dark", "cave", "night", "storm")):
                    mood = "dark suspenseful atmospheric tension underscore"
                else:
                    mood = "cinematic film underscore emotional pulse"
            gain = -14.0 - (5.5 if (sess.get("auto_duck_music") and sess.get("guide_has_speech")) else 0.0)
            raw_music = {
                "id": "cue_mus_%s" % uuid.uuid4().hex[:6],
                "lane": "music",
                "start": 0.0,
                "hit": 0.0,
                "end": vdur,
                "label": "Score · %s" % mood[:42].title(),
                "query": mood,
                "shape": "evolving",
                "gain_db": round(gain, 1),
                "fade_in": 0.5,
                "fade_out": 1.4,
                "confidence": 1.0,
                "source": "auto_score",
            }
            matched = SP.match_cue_to_library(index, raw_music, peaks_fn=peaks_fn, top_n=24)
            if not matched.get("candidates"):
                raise ValueError("No music or underscore tracks found in your library yet.")
            SP._recompute_cue_placement(matched, video_dur=vdur)
            if body.get("replace_existing", True):
                sess["cues"] = [c for c in (sess.get("cues") or []) if c.get("lane") != "music"]
            sess.setdefault("cues", []).append(matched)
            sess["cues"].sort(key=lambda c: (float(c.get("timeline_in") or c.get("hit") or 0), SP.LANE_ORDER.index(c.get("lane") or "hits")))
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": matched, "session": sess}

        if act == "trim_clip":
            cid = str(body.get("id") or "")
            cue = next((c for c in (sess.get("cues") or []) if c.get("id") == cid), None)
            if not cue:
                raise ValueError("Clip not found on timeline.")
            if cue.get("lane") in locked:
                raise ValueError("This track is locked.")
            cands = cue.get("candidates") or []
            sdur = float(cands[min(cue.get("selected") or 0, len(cands) - 1)].get("dur") or 30.0) if cands else 30.0

            if "lane" in body and body["lane"] in SP.LANE_META and body["lane"] not in locked:
                cue["lane"] = body["lane"]
            if "timeline_in" in body or "timeline_out" in body or "source_in" in body:
                t_in = snap_f(body.get("timeline_in", cue.get("timeline_in") or 0.0))
                s_in = max(0.0, min(sdur - 0.06, float(body.get("source_in", cue.get("source_in") or 0.0))))
                max_t_out = min(vdur, t_in + max(0.08, sdur - s_in))
                t_out = snap_f(min(max_t_out, max(t_in + (2.0 / fps), float(body.get("timeline_out", cue.get("timeline_out") or max_t_out)))))
                cue["timeline_in"] = t_in
                cue["timeline_out"] = t_out
                cue["source_in"] = round(s_in, 4)
                cue["start"] = t_in
                cue["end"] = t_out
                cue["hit"] = t_in
                cue["nudge_sec"] = 0.0
                cue["custom_trim"] = True
            if "fade_in" in body:
                cue["fade_in"] = round(max(0.0, min(10.0, float(body["fade_in"] or 0.0))), 3)
            if "fade_out" in body:
                cue["fade_out"] = round(max(0.0, min(10.0, float(body["fade_out"] or 0.0))), 3)
            if "gain_db" in body:
                cue["gain_db"] = round(max(-42.0, min(12.0, float(body["gain_db"] or 0.0))), 1)
            if "reset_trim" in body and body["reset_trim"]:
                cue["custom_trim"] = False
            SP._recompute_cue_placement(cue, video_dur=vdur)
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": cue, "session": sess}

        if act == "split_clip":
            cid = str(body.get("id") or "")
            cue = next((c for c in (sess.get("cues") or []) if c.get("id") == cid), None)
            if not cue:
                raise ValueError("Select a clip to split.")
            if cue.get("lane") in locked:
                raise ValueError("Unlock this track before splitting clips.")
            t_split = snap_f(float(body.get("time") or 0.0))
            t_in = float(cue.get("timeline_in") or 0.0)
            t_out = float(cue.get("timeline_out") or 0.0)
            min_seg = max(0.08, 2.0 / fps)
            if not (t_in + min_seg <= t_split <= t_out - min_seg):
                raise ValueError("Place the red playhead inside the selected clip to split it.")
            s_in = float(cue.get("source_in") or 0.0)
            right = copy.deepcopy(cue)
            right["id"] = "cue_%s" % uuid.uuid4().hex[:8]
            cue["timeline_out"] = t_split
            cue["end"] = t_split
            cue["fade_out"] = min(float(cue.get("fade_out") or 0.04), 0.04)
            cue["custom_trim"] = True

            right["timeline_in"] = t_split
            right["start"] = t_split
            right["hit"] = t_split
            right["nudge_sec"] = 0.0
            right["source_in"] = round(s_in + (t_split - t_in), 4)
            right["fade_in"] = min(float(right.get("fade_in") or 0.04), 0.04)
            right["custom_trim"] = True

            SP._recompute_cue_placement(cue, video_dur=vdur)
            SP._recompute_cue_placement(right, video_dur=vdur)
            sess.setdefault("cues", []).append(right)
            sess["cues"].sort(key=lambda c: (float(c.get("timeline_in") or 0), SP.LANE_ORDER.index(c.get("lane") or "hits")))
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": right, "left": cue, "session": sess}

        if act == "duplicate_clip":
            cid = str(body.get("id") or "")
            cue = next((c for c in (sess.get("cues") or []) if c.get("id") == cid), None)
            if not cue:
                raise ValueError("Select a clip to duplicate.")
            if cue.get("lane") in locked:
                raise ValueError("Track is locked.")
            dup = copy.deepcopy(cue)
            dup["id"] = "cue_%s" % uuid.uuid4().hex[:8]
            span = max(0.12, float(cue.get("timeline_out") or 1.0) - float(cue.get("timeline_in") or 0.0))
            new_in = snap_f(min(max(0.0, vdur - span), float(body.get("time") if body.get("time") is not None else (float(cue.get("timeline_out") or 0.0) + (1.0 / fps)))))
            dup["timeline_in"] = new_in
            dup["timeline_out"] = round(min(vdur, new_in + span), 4)
            dup["start"] = new_in
            dup["hit"] = new_in
            dup["end"] = dup["timeline_out"]
            dup["nudge_sec"] = 0.0
            dup["custom_trim"] = True
            SP._recompute_cue_placement(dup, video_dur=vdur)
            sess.setdefault("cues", []).append(dup)
            sess["cues"].sort(key=lambda c: (float(c.get("timeline_in") or 0), SP.LANE_ORDER.index(c.get("lane") or "hits")))
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": dup, "session": sess}

        if act == "add_marker":
            t_m = snap_f(min(vdur, max(0.0, float(body.get("time") or 0.0))))
            col = str(body.get("color") or "gold").lower()
            if col not in MARKER_COLORS:
                col = "gold"
            mk = {
                "id": "mk_" + uuid.uuid4().hex[:7],
                "time": t_m,
                "smpte": format_smpte(t_m, fps),
                "name": str(body.get("name") or "Marker %d" % (len(sess.get("markers") or []) + 1)).strip()[:56],
                "note": str(body.get("note") or "").strip()[:160],
                "color": col,
            }
            sess.setdefault("markers", []).append(mk)
            sess["markers"].sort(key=lambda x: float(x.get("time") or 0.0))
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"marker": mk, "session": sess}

        if act == "update_marker":
            mid = str(body.get("id") or "")
            mk = next((x for x in (sess.get("markers") or []) if x.get("id") == mid), None)
            if not mk:
                raise ValueError("Marker not found.")
            if "name" in body and str(body["name"]).strip():
                mk["name"] = str(body["name"]).strip()[:56]
            if "note" in body:
                mk["note"] = str(body["note"] or "").strip()[:160]
            if "color" in body and str(body["color"]).lower() in MARKER_COLORS:
                mk["color"] = str(body["color"]).lower()
            if "time" in body:
                mk["time"] = snap_f(min(vdur, max(0.0, float(body["time"] or 0.0))))
                mk["smpte"] = format_smpte(mk["time"], fps)
                sess["markers"].sort(key=lambda x: float(x.get("time") or 0.0))
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"marker": mk, "session": sess}

        if act == "delete_marker":
            mid = str(body.get("id") or "")
            sess["markers"] = [x for x in (sess.get("markers") or []) if x.get("id") != mid]
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"session": sess}

        if act == "toggle_lane_lock":
            ln = str(body.get("lane") or "").lower()
            cur = set(sess.get("locked_lanes") or [])
            if ln in cur:
                cur.remove(ln)
            elif ln in SP.LANE_META:
                cur.add(ln)
            sess["locked_lanes"] = sorted(cur)
            self.save_active_session(sess, push_history=False)
            return {"locked_lanes": sess["locked_lanes"], "session": sess}

        if act == "set_auto_duck":
            on = bool(body.get("on", True))
            sess["auto_duck_music"] = on
            delta = -5.5 if (on and sess.get("guide_has_speech")) else 5.5
            for c in (sess.get("cues") or []):
                if c.get("lane") == "music":
                    c["gain_db"] = round(max(-36.0, min(6.0, float(c.get("gain_db") or -14.0) + delta)), 1)
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"auto_duck_music": on, "session": sess}

        raise ValueError("Unknown timeline action: %s" % act)


def render_studio_mixdown(sess, index, out_dir, include_stems=True, mux_video=True):
    """Render a sample-accurate 48 kHz 24-bit Stereo WAV master mix (plus optional per-lane stems and muxed .mp4)
    so users can complete an entire sound & music mix right inside SearchFX Studio."""
    if sf is None:
        raise RuntimeError("soundfile is required to render 48 kHz Studio WAV mixes.")
    if not sess or not isinstance(sess.get("video"), dict):
        raise ValueError("Open an episode timeline first.")
    os.makedirs(out_dir, exist_ok=True)
    vid = sess["video"]
    sr = 48000
    dur = max(0.5, float(vid.get("duration") or 10.0))
    n_total = max(1, int(round(dur * sr)))
    stem_name = _slug(vid.get("stem") or "Studio_Sequence")

    stems = {ln: np.zeros((n_total, 2), dtype=np.float32) for ln in SP.LANE_ORDER}
    used_clips = 0

    for cue in (sess.get("cues") or []):
        if cue.get("muted"):
            continue
        cands = cue.get("candidates") or []
        if not cands:
            continue
        sel = min(max(0, int(cue.get("selected") or 0)), len(cands) - 1)
        cand = cands[sel]
        src_p = cand.get("path")
        if not src_p and index is not None and isinstance(cand.get("i"), int) and 0 <= cand["i"] < len(index.recs):
            src_p = index.path(index.recs[cand["i"]])
        if not src_p or not os.path.isfile(src_p):
            continue

        t_in = max(0.0, float(cue.get("timeline_in") or 0.0))
        t_out = min(dur, max(t_in + 0.05, float(cue.get("timeline_out") or (t_in + 1.0))))
        s_in = max(0.0, float(cue.get("source_in") or 0.0))
        want_sec = t_out - t_in
        if want_sec <= 0.02:
            continue

        # Decode slice via render_subclip / soundfile
        pcm = None
        src_sr = sr
        try:
            info = sf.info(src_p)
            src_sr = int(info.samplerate)
            f0 = max(0, min(info.frames - 1, int(round(s_in * src_sr))))
            f1 = max(f0 + 1, min(info.frames, int(round((s_in + want_sec) * src_sr))))
            pcm, _ = sf.read(src_p, start=f0, stop=f1, dtype="float32", always_2d=True)
        except Exception:
            tmp_dir = os.path.join(out_dir, ".tmp_dec")
            try:
                sub = L.render_subclip({"name": "tmp", "bits": 24}, src_p, tmp_dir, start_s=s_in, end_s=s_in + want_sec)
                pcm, src_sr = sf.read(sub["path"], dtype="float32", always_2d=True)
            except Exception:
                pcm = None
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        if pcm is None or len(pcm) == 0:
            continue

        if pcm.shape[1] == 1:
            pcm = np.repeat(pcm, 2, axis=1)
        elif pcm.shape[1] > 2:
            pcm = pcm[:, :2]

        if src_sr != sr and len(pcm) > 1:
            n_target = max(1, int(round(len(pcm) * (sr / float(src_sr)))))
            xp = np.linspace(0.0, 1.0, len(pcm), dtype=np.float64)
            xq = np.linspace(0.0, 1.0, n_target, dtype=np.float64)
            pcm = np.stack([np.interp(xq, xp, pcm[:, 0]).astype(np.float32),
                            np.interp(xq, xp, pcm[:, 1]).astype(np.float32)], axis=1)

        dst0 = max(0, min(n_total - 1, int(round(t_in * sr))))
        dst1 = min(n_total, dst0 + len(pcm))
        n_copy = dst1 - dst0
        if n_copy <= 8:
            continue
        seg = pcm[:n_copy].copy()

        # Apply Fade-In, Fade-Out & dB Gain
        fi = min(n_copy // 2, int(round(float(cue.get("fade_in") or 0.015) * sr)))
        fo = min(n_copy // 2, int(round(float(cue.get("fade_out") or 0.05) * sr)))
        if fi > 1:
            seg[:fi] *= (0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fi, dtype=np.float32)))).reshape(-1, 1)
        if fo > 1:
            seg[-fo:] *= (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fo, dtype=np.float32)))).reshape(-1, 1)

        gain_lin = float(10.0 ** (float(cue.get("gain_db") if cue.get("gain_db") is not None else -6.0) / 20.0))
        seg *= gain_lin
        ln = cue.get("lane") if cue.get("lane") in stems else "hits"
        stems[ln][dst0:dst1] += seg
        used_clips += 1

    master = np.zeros((n_total, 2), dtype=np.float32)
    for arr in stems.values():
        master += arr

    # Transparent -1.0 dBTP true-peak ceiling limiter (0.89125)
    ceiling = 0.89125
    pk = float(np.abs(master).max()) if len(master) else 0.0
    if pk > ceiling:
        master = np.tanh(master / ceiling) * ceiling

    master_wav = os.path.join(out_dir, "%s_Studio_SFX_Music_Mix_48k24b.wav" % stem_name)
    sf.write(master_wav, master, sr, subtype="PCM_24")

    stem_paths = {}
    if include_stems:
        stems_dir = os.path.join(out_dir, "Stems")
        os.makedirs(stems_dir, exist_ok=True)
        for ln, arr in stems.items():
            if float(np.abs(arr).max()) > 1e-5:
                sp = os.path.join(stems_dir, "%s_Stem_%s_48k24b.wav" % (stem_name, ln.upper()))
                sf.write(sp, np.clip(arr, -ceiling, ceiling), sr, subtype="PCM_24")
                stem_paths[ln] = sp

    muxed_mp4 = ""
    vp = str(vid.get("path") or "").strip()
    ffmpeg = shutil.which("ffmpeg")
    if mux_video and vp and os.path.isfile(vp) and ffmpeg:
        cand_mp4 = os.path.join(out_dir, "%s_SearchFX_Studio_Preview.mp4" % stem_name)
        try:
            if vid.get("has_audio"):
                fc = "[0:a]volume=0.88[ga];[1:a]volume=1.0[sa];[ga][sa]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=-1.1dB:level=false[aout]"
                cmd = [ffmpeg, "-y", "-v", "error", "-i", vp, "-i", master_wav, "-filter_complex", fc,
                       "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", cand_mp4]
            else:
                cmd = [ffmpeg, "-y", "-v", "error", "-i", vp, "-i", master_wav,
                       "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-shortest", cand_mp4]
            rc = subprocess.run(cmd, capture_output=True, timeout=120)
            if rc.returncode == 0 and os.path.isfile(cand_mp4):
                muxed_mp4 = cand_mp4
        except Exception:
            muxed_mp4 = ""

    return {
        "ok": True,
        "folder": out_dir,
        "master_wav": master_wav,
        "stems": stem_paths,
        "preview_mp4": muxed_mp4,
        "mixed_clips": used_clips,
        "duration": round(dur, 3),
        "sample_rate": sr,
    }
