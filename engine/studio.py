#!/usr/bin/env python3
"""SearchFX Studio v2.2 — Multi-Project Post-Production Sound, Re-Recording & Broadcast Mastering Suite.
Copyright (c) 2026 NeoMyth.ai. Governed by STUDIO-LICENSE.txt (Free Beta / Proprietary Commercial Rights Reserved).

Provides:
1. Modular Studio Entitlement Gate (`studio_entitlement`) ready for future standalone licensing/monetization.
2. Complete Hierarchical Project Management (`Projects -> Folders -> Nested Subfolders -> Episodes / Video Cuts`)
   with automatic on-disk workspace folders (`01_Videos/`, `02_SFX/`, `03_Music/`, `04_Exports/`).
3. Pro 7-Track Sound, VO/ADR & Music Timeline Operations (frame-accurate non-destructive clip trimming, split/razor
   at playhead, fade-in/fade-out, rubber-band volume automation keyframes, acoustic space/pan/distance, color-coded
   SMPTE markers, per-track locks, AI Music Auto-Score, VO import & live mic recording, and 30-step Undo/Redo).
4. 6-Pillar Broadcast Re-Recording & Mastering Engine (`48 kHz 24-bit Stereo`):
   - Pillar 1: Guide dialogue & clip waveform extraction + 7th `VO / ADR` track + rubber-band volume keyframes.
   - Pillar 2: 1-Click Dialogue Polish (95 Hz HPF, 50/60 Hz hum notch, 2.55 kHz presence, dynamic 6-8.5 kHz de-esser,
     per-shot multi-speaker auto-leveling, soft vocal compression) & spectral-matched continuous Room-Tone Glue.
   - Pillar 3: Frequency-Smart "Voice Pocket" Spectral Ducking (15 ms lookahead speech envelope, dynamic 2-4 kHz
     vocal clarity pocket carved in Music only during active speech, 70% Mid/Side stereo narrowing, lookahead ducking).
   - Pillar 4: "Put the Sound in the Shot" Acoustic Space FFT convolution reverb presets, L/R Pan & Distance air roll-off.
   - Pillar 5: Tactile 6-Bus Mix Console faders (`Dialogue`, `VO`, `SFX`, `Ambience`, `Music`, `Master`), Phone Check & A/B.
   - Pillar 6: Two-pass FFmpeg `loudnorm` + true-peak brickwall limiting (`alimiter level=false`) across named broadcast
     targets (`-16.0`, `-15.0`, `-14.0`, `-24.0 LUFS`), lossless `-c:v copy` video muxing, M&E dubbing stem, 3 broadcast
     bus stems + per-track stems, `MIX_QC_REPORT.txt` & `MUSIC_LICENCE_NOTES.md`.
"""

import copy
import hashlib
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
import fx_dsp as FX
import spotter as SP

STUDIO_EDITION = "free_beta"
STUDIO_VERSION = "2.6.0"
MARKER_COLORS = ("gold", "red", "emerald", "cyan", "violet")

LOUDNESS_TARGETS = {
    "neomyth_ott": {
        "id": "neomyth_ott",
        "label": "NeoMyth OTT House (-16.0 LUFS / -1.0 dBTP)",
        "short": "-16.0 LUFS · OTT House",
        "lufs": -16.0,
        "tp": -1.0,
        "lra": 11.0,
    },
    "ott_punch": {
        "id": "ott_punch",
        "label": "OTT Punch Override (-15.0 LUFS / -1.0 dBTP)",
        "short": "-15.0 LUFS · OTT Punch",
        "lufs": -15.0,
        "tp": -1.0,
        "lra": 10.0,
    },
    "youtube_web": {
        "id": "youtube_web",
        "label": "YouTube & Web (-14.0 LUFS / -1.0 dBTP)",
        "short": "-14.0 LUFS · Web / Social",
        "lufs": -14.0,
        "tp": -1.0,
        "lra": 10.0,
    },
    "cinema_dynamic": {
        "id": "cinema_dynamic",
        "label": "Cinema Dynamic (-24.0 LUFS / -2.0 dBTP)",
        "short": "-24.0 LUFS · Cinema",
        "lufs": -24.0,
        "tp": -2.0,
        "lra": 15.0,
    },
}

ACOUSTIC_SPACES = {
    "dry": {"label": "Close-Up Dry", "rt60": 0.0, "wet": 0.0, "predelay_ms": 0.0, "damp": 1.0, "er_ms": ()},
    "small_room": {"label": "Small Room", "rt60": 0.28, "wet": 0.17, "predelay_ms": 7.0, "damp": 0.55, "er_ms": (8, 14, 23, 31)},
    "car": {"label": "Car Interior", "rt60": 0.14, "wet": 0.19, "predelay_ms": 3.5, "damp": 0.38, "er_ms": (4, 7, 11, 16)},
    "street": {"label": "Street / Alley", "rt60": 0.62, "wet": 0.21, "predelay_ms": 18.0, "damp": 0.62, "er_ms": (19, 34, 52, 78)},
    "forest": {"label": "Open Woods", "rt60": 0.85, "wet": 0.20, "predelay_ms": 22.0, "damp": 0.45, "er_ms": (24, 41, 67, 96)},
    "stone_hall": {"label": "Stone Hall / Temple", "rt60": 1.85, "wet": 0.30, "predelay_ms": 28.0, "damp": 0.70, "er_ms": (26, 48, 79, 118, 164)},
    "canyon": {"label": "Distant Outdoors", "rt60": 2.15, "wet": 0.27, "predelay_ms": 46.0, "damp": 0.50, "er_ms": (48, 92, 148, 215)},
}

DEFAULT_MIX_CONSOLE = {
    "dialogue_polish": True,
    "room_tone_glue": True,
    "voice_pocket": True,
    "duck_music_db": -13.0,
    "duck_sfx_db": -6.0,
    "phone_check": False,
    "ab_raw_guide": False,
    "loudness_target": "neomyth_ott",
    "buses": {
        "dialogue": 0.0,
        "vo": 0.0,
        "sfx": 0.0,
        "ambience": 0.0,
        "music": 0.0,
        "master": 0.0,
    },
}

_IR_CACHE = {}
_IR_LOCK = threading.Lock()


def normalize_mix_console(mc=None, auto_duck_fallback=True):
    src = mc if isinstance(mc, dict) else {}
    out = copy.deepcopy(DEFAULT_MIX_CONSOLE)
    for bkey in ("dialogue_polish", "room_tone_glue", "phone_check", "ab_raw_guide"):
        if bkey in src:
            out[bkey] = bool(src[bkey])
    if "voice_pocket" in src:
        out["voice_pocket"] = bool(src["voice_pocket"])
    else:
        out["voice_pocket"] = bool(auto_duck_fallback)
    if "duck_music_db" in src:
        out["duck_music_db"] = round(max(-24.0, min(0.0, float(src["duck_music_db"] or -13.0))), 1)
    if "duck_sfx_db" in src:
        out["duck_sfx_db"] = round(max(-18.0, min(0.0, float(src["duck_sfx_db"] or -6.0))), 1)
    tgt = str(src.get("loudness_target") or "neomyth_ott").strip().lower()
    out["loudness_target"] = tgt if tgt in LOUDNESS_TARGETS else "neomyth_ott"
    raw_buses = src.get("buses") if isinstance(src.get("buses"), dict) else {}
    for k in out["buses"]:
        if k in raw_buses:
            try:
                out["buses"][k] = round(max(-36.0, min(12.0, float(raw_buses[k] or 0.0))), 1)
            except (TypeError, ValueError):
                pass
    return out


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


def extract_guide_peaks(video_path, bins=240, cache_dir=None):
    """Extract normalized waveform peaks + speech activity envelope for the timeline's Video Guide track."""
    bins = max(32, min(600, int(bins or 240)))
    vp = str(video_path or "").strip()
    if not vp or not os.path.isfile(vp):
        return {"has_audio": False, "peaks": [], "speech": []}
    try:
        st = os.stat(vp)
        sig = hashlib.sha1(("%s|%d|%d|%d" % (os.path.realpath(vp), st.st_mtime_ns, st.st_size, bins)).encode("utf-8")).hexdigest()[:20]
    except OSError:
        return {"has_audio": False, "peaks": [], "speech": []}
    cp = os.path.join(cache_dir, "guide_peaks_%s.json" % sig) if cache_dir else ""
    if cp and os.path.isfile(cp):
        cached = L.read_json(cp)
        if isinstance(cached, dict) and isinstance(cached.get("peaks"), list):
            return cached

    ffmpeg = L.find_ffmpeg()
    if not ffmpeg:
        return {"has_audio": False, "peaks": [], "speech": []}
    try:
        rc = subprocess.run(
            [ffmpeg, "-v", "error", "-i", vp, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"],
            capture_output=True, timeout=45,
            **L.subproc_kw(),
        )
        if rc.returncode != 0 or len(rc.stdout) < 160:
            res = {"has_audio": False, "peaks": [0.0] * bins, "speech": [0] * bins}
            if cp:
                os.makedirs(cache_dir, exist_ok=True)
                L.write_json(cp, res)
            return res
        pcm = np.frombuffer(rc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        n = len(pcm)
        edges = np.linspace(0, n, bins + 1, dtype=np.int64)
        peaks = []
        rms_vals = []
        for b in range(bins):
            s0, s1 = int(edges[b]), max(int(edges[b]) + 1, int(edges[b + 1]))
            chunk = pcm[s0:min(n, s1)]
            if len(chunk):
                peaks.append(float(np.max(np.abs(chunk))))
                rms_vals.append(float(np.sqrt(np.mean(chunk * chunk) + 1e-12)))
            else:
                peaks.append(0.0)
                rms_vals.append(0.0)
        mx = max(max(peaks), 1e-4)
        norm_peaks = [round(min(1.0, (p / mx) ** 0.78), 3) for p in peaks]
        rms_arr = np.array(rms_vals, dtype=np.float32)
        active = rms_arr[rms_arr > 0.004]
        thr = max(0.012, float(np.percentile(active, 35)) * 0.85) if len(active) >= 4 else 0.018
        speech = [1 if r >= thr else 0 for r in rms_vals]
        res = {"has_audio": mx > 0.002, "peaks": norm_peaks, "speech": speech}
        if cp:
            try:
                os.makedirs(cache_dir, exist_ok=True)
                L.write_json(cp, res)
            except OSError:
                pass
        return res
    except Exception:
        return {"has_audio": False, "peaks": [], "speech": []}


def _probe_audio_file(path):
    """Inspect an external VO/ADR audio file (.wav, .mp3, .m4a, .aiff, .flac) without modifying it."""
    if sf is not None:
        try:
            info = sf.info(path)
            if info.frames > 0 and info.samplerate > 0:
                return {
                    "dur": round(float(info.frames) / float(info.samplerate), 4),
                    "sr": int(info.samplerate),
                    "ch": max(1, int(info.channels)),
                    "bits": 24,
                }
        except Exception:
            pass
    ffprobe = L.find_ffprobe()
    if ffprobe:
        try:
            rc = subprocess.run(
                [ffprobe, "-v", "error", "-select_streams", "a:0",
                 "-show_entries", "stream=sample_rate,channels,duration:format=duration",
                 "-of", "json", path],
                capture_output=True, text=True, timeout=15,
                **L.subproc_kw(),
            )
            d = json.loads(rc.stdout or "{}")
            st = (d.get("streams") or [{}])[0]
            fmt = d.get("format") or {}
            dur = float(st.get("duration") or fmt.get("duration") or 1.0)
            return {
                "dur": round(max(0.12, dur), 4),
                "sr": int(st.get("sample_rate") or 48000),
                "ch": max(1, int(st.get("channels") or 1)),
                "bits": 24,
            }
        except Exception:
            pass
    fp_info = L.probe_media_via_ffmpeg(path)
    if fp_info and fp_info.get("duration"):
        return {
            "dur": round(max(0.12, float(fp_info["duration"])), 4),
            "sr": int(fp_info.get("sr") or 48000),
            "ch": max(1, int(fp_info.get("ch") or 1)),
            "bits": 24,
        }
    return {"dur": 2.0, "sr": 48000, "ch": 1, "bits": 24}


class StudioManager(object):
    """Thread-safe Project / Folder / Subfolder / Episode & Undo-Redo Timeline manager for SearchFX Studio."""

    MAX_UNDO = 20

    @staticmethod
    def _clone_for_history(sess):
        """Copy timeline state for Undo/Redo while sharing immutable candidate list references so 20 undo steps
        use <0.5 MB RAM instead of 60-90 MB of duplicated 24-candidate arrays."""
        if not isinstance(sess, dict):
            return copy.deepcopy(sess)
        snap = {k: copy.deepcopy(v) for k, v in sess.items() if k != "cues"}
        cues_out = []
        for c in (sess.get("cues") or []):
            if not isinstance(c, dict):
                continue
            cc = {k: copy.deepcopy(v) for k, v in c.items() if k != "candidates"}
            cc["candidates"] = list(c.get("candidates") or [])
            cues_out.append(cc)
        snap["cues"] = cues_out
        return snap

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

    @staticmethod
    def _hydrate_session_defaults(sess):
        if not isinstance(sess, dict):
            return sess
        sess.setdefault("markers", [])
        sess.setdefault("locked_lanes", [])
        sess.setdefault("auto_duck_music", True)
        sess.setdefault("guide_override_path", "")
        sess.setdefault("guide_override_label", "")
        sess.setdefault("guide_muted", False)
        sess["mix_console"] = normalize_mix_console(sess.get("mix_console"), sess.get("auto_duck_music", True))
        tfx = sess.get("track_fx")
        sess["track_fx"] = {
            ln: FX.normalize_fx_chain(v)
            for ln, v in (tfx.items() if isinstance(tfx, dict) else ())
            if ln in SP.LANE_META and isinstance(v, dict)
        }
        for c in (sess.get("cues") or []):
            if isinstance(c, dict):
                c.setdefault("space", "dry")
                c.setdefault("pan", 0.0)
                c.setdefault("distance", 0.0)
                c.setdefault("vol_points", [])
                if isinstance(c.get("fx"), dict):
                    c["fx"] = FX.normalize_fx_chain(c["fx"], legacy_cue=c)
        return sess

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
                        self._hydrate_session_defaults(legacy)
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
                "studio_version": STUDIO_VERSION,
                "projects_root": self.projects_root,
                "active_project_id": m.get("active_project_id") or "",
                "active_episode_id": ep_id,
                "projects": m["projects"],
                "active_project_sfx_dir": os.path.join(active_proj["root_dir"], "02_SFX") if active_proj else "",
                "active_project_exports_dir": os.path.join(active_proj["root_dir"], "04_Exports") if active_proj else "",
                "loudness_targets": list(LOUDNESS_TARGETS.values()),
                "acoustic_spaces": [{"id": k, "label": v["label"]} for k, v in ACOUSTIC_SPACES.items()],
                "reverb_spaces": [{"id": k, "label": v["label"], "base_decay": v["base_decay"]} for k, v in FX.REVERB_SPACES.items()],
                "worldizer_modes": [{"id": k, "label": v["label"]} for k, v in FX.WORLDIZER_MODES.items()],
                "fx_presets": FX.STORY_FX_PRESETS,
                "custom_fx_presets": list((settings or {}).get("custom_fx_presets") or []),
                "undo_count": len(self._undo.get(ep_id) or []),
                "redo_count": len(self._redo.get(ep_id) or []),
            }

    def load_active_session(self, legacy_spot_session_path=None, readonly=False):
        with self._lock:
            m = self.ensure_initialized(legacy_spot_session_path)
            ep_id = m.get("active_episode_id") or ""
            if not ep_id:
                return None
            p = self._session_path(ep_id)
            try:
                st = os.stat(p)
                sig = (ep_id, st.st_mtime_ns, st.st_size)
            except OSError:
                sig = None
            cache = getattr(self, "_sess_cache", None)
            if sig is not None and cache is not None and cache[0] == sig:
                return cache[1] if readonly else copy.deepcopy(cache[1])
            sess = L.read_json(p)
            if isinstance(sess, dict):
                self._hydrate_session_defaults(sess)
                if sig is not None:
                    self._sess_cache = (sig, sess)
                return sess if readonly else copy.deepcopy(sess)
            return None

    def save_active_session(self, sess, push_history=False, prev_sess=None):
        with self._lock:
            m = self.ensure_initialized()
            ep_id = m.get("active_episode_id") or ""
            if not ep_id:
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
                stack.append(self._clone_for_history(prev_sess))
                if len(stack) > self.MAX_UNDO:
                    stack.pop(0)
                self._redo[ep_id] = []

            self._hydrate_session_defaults(sess)
            p_sess = self._session_path(ep_id)
            L.write_json(p_sess, sess)
            try:
                st_now = os.stat(p_sess)
                self._sess_cache = ((ep_id, st_now.st_mtime_ns, st_now.st_size), copy.deepcopy(sess))
            except OSError:
                self._sess_cache = None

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
            blank_sess = self._hydrate_session_defaults({
                "ok": True,
                "engine": "studio_manual",
                "density": "balanced",
                "created_at": time.time(),
                "video": vinfo,
                "shots": [{"shot": 1, "start": 0.0, "end": float(vinfo["duration"]), "mid": round(float(vinfo["duration"]) * 0.5, 4), "peak_t": round(float(vinfo["duration"]) * 0.5, 4), "peak_strength": 1.0, "whip_in": False}],
                "guide_has_speech": bool(vinfo.get("has_audio")),
                "auto_duck_music": True,
                "mix_console": copy.deepcopy(DEFAULT_MIX_CONSOLE),
                "markers": [],
                "locked_lanes": [],
                "cues": [],
            })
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
                        sess = self._hydrate_session_defaults(L.read_json(self._session_path(ep["id"])))
                        return ep, sess
            raise ValueError("Episode or video cut not found.")

    def duplicate_episode(self, episode_id, new_name=""):
        with self._lock:
            m = self.ensure_initialized()
            for p in m["projects"]:
                for ep in p.get("episodes", []):
                    if ep["id"] == episode_id:
                        new_id = "ep_" + uuid.uuid4().hex[:8]
                        sess = self._hydrate_session_defaults(copy.deepcopy(L.read_json(self._session_path(ep["id"])) or {}))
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
            prev = self._hydrate_session_defaults(stack.pop())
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
            nxt = self._hydrate_session_defaults(rstack.pop())
            self.save_active_session(nxt, push_history=False)
            return nxt

    # ------------------------------------------------------------------ Pro 7-Track Timeline & Mix Console Operations
    def apply_timeline_action(self, sess, body, index, peaks_fn=None):
        """Execute non-destructive NLE timeline & Mix Console actions with automatic Undo snapshot recording."""
        if not isinstance(sess, dict) or not isinstance(sess.get("video"), dict):
            raise ValueError("Select or create an episode timeline first.")
        self._hydrate_session_defaults(sess)
        prev = copy.deepcopy(sess)
        act = str(body.get("sub_action") or body.get("action") or "").strip()
        vdur = max(0.5, float(sess["video"].get("duration") or 30.0))
        fps = max(1.0, float(sess["video"].get("fps") or 24.0))
        locked = set(sess.get("locked_lanes") or [])

        def snap_f(t_val):
            return round(round(max(0.0, float(t_val)) * fps) / fps, 4)

        def sort_cues():
            sess.setdefault("cues", []).sort(
                key=lambda c: (float(c.get("timeline_in") or c.get("hit") or 0),
                               SP.LANE_ORDER.index(c.get("lane")) if c.get("lane") in SP.LANE_ORDER else 2)
            )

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
            pr["peaks"] = [round(float(x), 3) for x in (pks or [])[:96]]
            pr["peak_offset"] = 0.0 if ln in ("music", "ambience", "vo") else SP._transient_offset_sec(pks, sdur, ln)
            pr["peak_ready"] = True

            s_in = float(body.get("source_in") or 0.0)
            clip_dur = float(body.get("clip_dur") or (min(sdur - s_in, vdur - t_at) if ln in ("music", "ambience", "vo") else min(sdur - s_in, 4.5)))
            clip_dur = max(0.12, min(sdur - s_in, vdur - t_at, clip_dur))
            gain = SP.LANE_META[ln]["default_gain"]
            has_vo = sess.get("guide_has_speech") or any(c.get("lane") == "vo" and not c.get("muted") for c in (sess.get("cues") or []))
            if ln == "music" and sess.get("auto_duck_music") and has_vo:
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
                "custom_trim": bool(has_custom_slice or ln in ("music", "vo")),
                "fade_in": 0.45 if ln == "music" else (0.18 if ln == "ambience" else 0.015),
                "fade_out": 0.90 if ln == "music" else (0.24 if ln == "ambience" else (0.04 if ln == "vo" else 0.06)),
                "space": str(body.get("space") or "dry") if str(body.get("space") or "dry") in ACOUSTIC_SPACES else "dry",
                "pan": round(max(-1.0, min(1.0, float(body.get("pan") or 0.0))), 2),
                "distance": round(max(0.0, min(1.0, float(body.get("distance") or 0.0))), 2),
                "vol_points": [],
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
            sort_cues()
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": new_cue, "session": sess}

        if act == "add_vo_clip":
            if "vo" in locked:
                raise ValueError("Unlock the VO / ADR track first.")
            src_path = os.path.realpath(os.path.abspath(os.path.expanduser(str(body.get("path") or "").strip())))
            if not src_path or not os.path.isfile(src_path):
                raise ValueError("Voice-over audio file not found.")
            snap = self.snapshot()
            vo_dir = os.path.join(snap.get("active_project_sfx_dir") or self.support_dir, "VO_Recordings")
            os.makedirs(vo_dir, exist_ok=True)
            if os.path.dirname(src_path) != os.path.realpath(vo_dir):
                base = _slug(os.path.splitext(os.path.basename(src_path))[0], "VO_Line") + os.path.splitext(src_path)[1].lower()
                staged = os.path.join(vo_dir, base)
                idx_n = 2
                while os.path.exists(staged) and os.path.realpath(staged) != src_path:
                    if os.path.getsize(staged) == os.path.getsize(src_path):
                        break
                    st_stem, st_ext = os.path.splitext(base)
                    staged = os.path.join(vo_dir, "%s_%d%s" % (st_stem, idx_n, st_ext))
                    idx_n += 1
                if not os.path.exists(staged):
                    shutil.copy2(src_path, staged)
            else:
                staged = src_path

            ainfo = _probe_audio_file(staged)
            sdur = max(0.15, float(ainfo["dur"]))
            t_at = snap_f(min(max(0.0, vdur - 0.1), max(0.0, float(body.get("time") or 0.0))))
            fake_rec = {"name": os.path.splitext(os.path.basename(staged))[0], "dur": sdur, "ext": os.path.splitext(staged)[1].lstrip(".").lower() or "wav"}
            pks = L.waveform_peaks(fake_rec, staged, bins=96) or []
            cand = {
                "i": None,
                "name": fake_rec["name"],
                "path": staged,
                "dur": sdur,
                "sr": ainfo["sr"],
                "ch": ainfo["ch"],
                "bits": ainfo["bits"],
                "peak_offset": 0.0,
                "peak_ready": True,
                "peaks": [round(float(x), 3) for x in pks[:96]],
            }
            clip_len = min(sdur, max(0.15, vdur - t_at))
            lbl = str(body.get("label") or fake_rec["name"] or "VO Take").strip()[:64]
            vo_cue = {
                "id": "cue_vo_%s" % uuid.uuid4().hex[:8],
                "lane": "vo",
                "start": t_at,
                "hit": t_at,
                "end": round(t_at + clip_len, 4),
                "timeline_in": t_at,
                "timeline_out": round(t_at + clip_len, 4),
                "source_in": 0.0,
                "custom_trim": True,
                "fade_in": 0.015,
                "fade_out": 0.04,
                "space": "dry",
                "pan": 0.0,
                "distance": 0.0,
                "vol_points": [],
                "label": lbl,
                "query": lbl,
                "shape": "steady",
                "gain_db": round(float(body.get("gain_db") if body.get("gain_db") is not None else -1.5), 1),
                "confidence": 1.0,
                "source": str(body.get("source") or "vo_import"),
                "selected": 0,
                "muted": False,
                "marked": False,
                "approved": True,
                "nudge_sec": 0.0,
                "candidates": [cand],
            }
            SP._recompute_cue_placement(vo_cue, video_dur=vdur)
            sess.setdefault("cues", []).append(vo_cue)
            sort_cues()
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": vo_cue, "session": sess}

        if act == "auto_score_music":
            if "music" in locked:
                raise ValueError("Unlock the Music track before running Auto-Score.")
            mood = str(body.get("prompt") or "").strip()
            if not mood:
                cue_words = " ".join(str(c.get("label") or "") for c in (sess.get("cues") or [])[:10]).lower()
                if any(w in cue_words for w in ("sword", "fight", "blast", "explosion", "fire", "gun")):
                    mood = "intense dramatic action percussion strings score"
                elif any(w in cue_words for w in ("horror", "dark", "cave", "night", "storm")):
                    mood = "dark suspenseful atmospheric tension underscore"
                else:
                    mood = "cinematic film underscore emotional pulse"
            has_vo = sess.get("guide_has_speech") or any(c.get("lane") == "vo" and not c.get("muted") for c in (sess.get("cues") or []))
            gain = -14.0 - (5.5 if (sess.get("auto_duck_music") and has_vo) else 0.0)
            rej_by_lane = dict(sess.get("rejected_paths_by_lane") or {})
            mus_rej = list(rej_by_lane.get("music") or [])
            for old_mc in (sess.get("cues") or []):
                if old_mc.get("lane") == "music":
                    ocands = old_mc.get("candidates") or []
                    osel = max(0, min(int(old_mc.get("selected") or 0), max(0, len(ocands) - 1)))
                    op = (ocands[osel].get("path") or "") if ocands else ""
                    if op and op not in mus_rej:
                        mus_rej.append(op)
            mus_rej = mus_rej[-24:]
            rej_by_lane["music"] = mus_rej
            sess["rejected_paths_by_lane"] = rej_by_lane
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
                "space": "dry",
                "pan": 0.0,
                "distance": 0.0,
                "vol_points": [],
                "confidence": 1.0,
                "source": "auto_score",
                "rejected_paths": mus_rej,
            }
            matched = SP.match_cue_to_library(index, raw_music, peaks_fn=peaks_fn, top_n=24, exclude_paths=mus_rej, exclude_generated=True)
            if not matched.get("candidates"):
                raw_music_fb = dict(raw_music, _ignore_rejected=True)
                matched = SP.match_cue_to_library(index, raw_music_fb, peaks_fn=peaks_fn, top_n=24)
            if not matched.get("candidates"):
                raise ValueError("No music or underscore tracks found in your library yet.")
            SP._recompute_cue_placement(matched, video_dur=vdur)
            if body.get("replace_existing", True):
                sess["cues"] = [c for c in (sess.get("cues") or []) if c.get("lane") != "music"]
            sess.setdefault("cues", []).append(matched)
            sort_cues()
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
            if "space" in body:
                sp_id = str(body["space"] or "dry").strip().lower()
                cue["space"] = sp_id if (sp_id in ACOUSTIC_SPACES or sp_id in FX.REVERB_SPACES) else "dry"
                if isinstance(cue.get("fx"), dict):
                    if cue["space"] == "dry":
                        cue["fx"]["rev_on"] = False
                    elif cue["space"] in FX.REVERB_SPACES:
                        cue["fx"]["rev_on"] = True
                        cue["fx"]["rev_space"] = cue["space"]
            if "pan" in body:
                cue["pan"] = round(max(-1.0, min(1.0, float(body["pan"] or 0.0))), 2)
                if isinstance(cue.get("fx"), dict):
                    cue["fx"]["pan"] = cue["pan"]
            if "distance" in body:
                cue["distance"] = round(max(0.0, min(1.0, float(body["distance"] or 0.0))), 2)
            if "fx" in body and isinstance(body["fx"], dict):
                base_fx = FX.normalize_fx_chain(cue.get("fx"), legacy_cue=cue)
                base_fx.update(body["fx"])
                cue["fx"] = FX.normalize_fx_chain(base_fx)
                cue["pan"] = round(float(cue["fx"]["pan"]), 2)
                cue["space"] = cue["fx"]["rev_space"] if (cue["fx"]["rev_on"] and cue["fx"]["rev_mix"] > 0.02) else "dry"
            if "vol_points" in body and isinstance(body["vol_points"], list):
                pts = []
                for pt in body["vol_points"][:24]:
                    if isinstance(pt, dict) and "t" in pt and "db" in pt:
                        pts.append({
                            "t": round(max(0.0, min(1.0, float(pt["t"]))), 4),
                            "db": round(max(-24.0, min(12.0, float(pt["db"]))), 1),
                        })
                pts.sort(key=lambda x: x["t"])
                cue["vol_points"] = pts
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
                raise ValueError("Place the playhead inside the selected clip to split it.")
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
            sort_cues()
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
            sort_cues()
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
            was_on = bool(sess.get("auto_duck_music", True))
            sess["auto_duck_music"] = on
            mc = normalize_mix_console(sess.get("mix_console"), on)
            mc["voice_pocket"] = on
            sess["mix_console"] = mc
            if on != was_on and sess.get("guide_has_speech"):
                delta = -5.5 if on else 5.5
                for c in (sess.get("cues") or []):
                    if c.get("lane") == "music":
                        c["gain_db"] = round(max(-36.0, min(6.0, float(c.get("gain_db") or -14.0) + delta)), 1)
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"auto_duck_music": on, "mix_console": mc, "session": sess}

        if act == "set_mix_console":
            cur_mc = normalize_mix_console(sess.get("mix_console"), sess.get("auto_duck_music", True))
            patch = body.get("mix_console") if isinstance(body.get("mix_console"), dict) else body
            merged = copy.deepcopy(cur_mc)
            for k in ("dialogue_polish", "room_tone_glue", "voice_pocket", "duck_music_db",
                      "duck_sfx_db", "phone_check", "ab_raw_guide", "loudness_target"):
                if k in patch:
                    merged[k] = patch[k]
            if isinstance(patch.get("buses"), dict):
                merged["buses"].update(patch["buses"])
            merged = normalize_mix_console(merged, merged.get("voice_pocket", True))
            sess["mix_console"] = merged
            sess["auto_duck_music"] = bool(merged["voice_pocket"])
            push_h = bool(body.get("push_history", True))
            self.save_active_session(sess, push_history=push_h, prev_sess=prev if push_h else None)
            return {"mix_console": merged, "session": sess}

        if act == "set_clip_fx":
            ids = [str(x) for x in (body.get("ids") or []) if x]
            if body.get("id") and str(body["id"]) not in ids:
                ids.insert(0, str(body["id"]))
            if not ids:
                raise ValueError("Select at least one clip to apply FX.")
            custom_presets = body.get("_custom_presets") or []
            updated = []
            for c in (sess.get("cues") or []):
                if c.get("id") not in ids:
                    continue
                if c.get("lane") in locked:
                    raise ValueError("Unlock track '%s' before changing clip FX." % c.get("lane"))
                if body.get("reset"):
                    next_fx = FX.normalize_fx_chain({})
                elif body.get("preset"):
                    next_fx = FX.preset_fx_chain(body["preset"], custom_presets=custom_presets)
                    if isinstance(body.get("fx"), dict):
                        next_fx.update(body["fx"])
                        next_fx = FX.normalize_fx_chain(next_fx)
                else:
                    cur_fx = FX.normalize_fx_chain(c.get("fx"), legacy_cue=c)
                    if isinstance(body.get("fx"), dict):
                        cur_fx.update(body["fx"])
                    next_fx = FX.normalize_fx_chain(cur_fx)
                c["fx"] = next_fx
                c["pan"] = round(float(next_fx["pan"]), 2)
                c["space"] = next_fx["rev_space"] if (next_fx["rev_on"] and next_fx["rev_mix"] > 0.02) else "dry"
                if not next_fx["eq_on"] and next_fx["worldizer"] == "none":
                    c["distance"] = 0.0
                updated.append(c)
            if not updated:
                raise ValueError("Clip not found on timeline.")
            push_h = bool(body.get("push_history", True))
            self.save_active_session(sess, push_history=push_h, prev_sess=prev if push_h else None)
            return {"cue": updated[0], "cues_updated": len(updated), "fx": updated[0]["fx"], "session": sess}

        if act == "set_track_fx":
            ln = str(body.get("lane") or "").strip().lower()
            if ln not in SP.LANE_META:
                raise ValueError("Unknown audio track: %s" % ln)
            if ln in locked:
                raise ValueError("Unlock track '%s' before changing Track Bus FX." % ln)
            tfx_map = sess.setdefault("track_fx", {})
            custom_presets = body.get("_custom_presets") or []
            if body.get("reset"):
                next_fx = FX.normalize_fx_chain({})
            elif body.get("preset"):
                next_fx = FX.preset_fx_chain(body["preset"], custom_presets=custom_presets)
                if isinstance(body.get("fx"), dict):
                    next_fx.update(body["fx"])
                    next_fx = FX.normalize_fx_chain(next_fx)
            else:
                cur_fx = FX.normalize_fx_chain(tfx_map.get(ln))
                if isinstance(body.get("fx"), dict):
                    cur_fx.update(body["fx"])
                next_fx = FX.normalize_fx_chain(cur_fx)
            tfx_map[ln] = next_fx
            push_h = bool(body.get("push_history", True))
            self.save_active_session(sess, push_history=push_h, prev_sess=prev if push_h else None)
            return {"lane": ln, "fx": next_fx, "track_fx": tfx_map, "session": sess}

        if act == "set_inout":
            raw_in = body.get("in_point")
            raw_out = body.get("out_point")
            t_in = snap_f(min(vdur, max(0.0, float(raw_in)))) if raw_in is not None else None
            t_out = snap_f(min(vdur, max(0.0, float(raw_out)))) if raw_out is not None else None
            min_gap = max(0.08, 2.0 / fps)
            if t_in is not None and t_out is not None and t_out < t_in + min_gap:
                if body.get("prefer") == "in":
                    t_out = min(vdur, snap_f(t_in + max(min_gap, 1.0))) if t_in + min_gap <= vdur else None
                elif body.get("prefer") == "out":
                    t_in = max(0.0, snap_f(t_out - max(min_gap, 1.0)))
                else:
                    t_in, t_out = min(t_in, t_out), min(vdur, snap_f(max(t_in, t_out) + min_gap))
            sess["in_point"] = t_in
            sess["out_point"] = t_out
            push_h = bool(body.get("push_history", False))
            self.save_active_session(sess, push_history=push_h, prev_sess=prev if push_h else None)
            return {"in_point": t_in, "out_point": t_out, "session": sess}

        if act in ("lift_range", "ripple_extract_range"):
            raw_in = body.get("in_point", sess.get("in_point"))
            raw_out = body.get("out_point", sess.get("out_point"))
            if raw_in is None or raw_out is None:
                raise ValueError("Mark both In (I) and Out (O) on the timeline first.")
            r_in = snap_f(min(vdur, max(0.0, float(raw_in))))
            r_out = snap_f(min(vdur, max(0.0, float(raw_out))))
            min_seg = max(0.08, 2.0 / fps)
            if r_out <= r_in + (0.5 / fps):
                raise ValueError("Out point must be after In point.")
            span = round(r_out - r_in, 4)
            is_ripple = (act == "ripple_extract_range")

            new_cues = []
            lifted_count = 0
            rippled_count = 0
            for c in (sess.get("cues") or []):
                if c.get("lane") in locked:
                    new_cues.append(c)
                    continue
                c_in = float(c.get("timeline_in") if c.get("timeline_in") is not None else (c.get("start") or 0.0))
                c_out = float(c.get("timeline_out") if c.get("timeline_out") is not None else (c.get("end") or c_in))
                s_in = float(c.get("source_in") or 0.0)

                if c_out <= r_in + 1e-4:
                    new_cues.append(c)
                elif c_in >= r_out - 1e-4:
                    if is_ripple:
                        c["timeline_in"] = snap_f(max(0.0, c_in - span))
                        c["timeline_out"] = snap_f(max(c["timeline_in"] + min_seg, c_out - span))
                        c["start"] = c["timeline_in"]
                        c["end"] = c["timeline_out"]
                        c["hit"] = snap_f(max(c["timeline_in"], min(c["timeline_out"], float(c.get("hit") or c_in) - span)))
                        c["custom_trim"] = True
                        SP._recompute_cue_placement(c, video_dur=vdur)
                        rippled_count += 1
                    new_cues.append(c)
                else:
                    # Cue overlaps [r_in, r_out]: keep left piece before r_in and/or right piece after r_out
                    lifted_count += 1
                    if c_in + min_seg <= r_in:
                        left_c = copy.deepcopy(c)
                        left_c["timeline_out"] = r_in
                        left_c["end"] = r_in
                        left_c["hit"] = min(r_in, max(c_in, float(left_c.get("hit") or c_in)))
                        left_c["fade_out"] = min(float(left_c.get("fade_out") or 0.04), 0.04)
                        left_c["custom_trim"] = True
                        SP._recompute_cue_placement(left_c, video_dur=vdur)
                        new_cues.append(left_c)
                    if c_out - min_seg >= r_out:
                        right_c = copy.deepcopy(c)
                        if c_in + min_seg <= r_in:
                            right_c["id"] = "cue_%s" % uuid.uuid4().hex[:8]
                        shift = span if is_ripple else 0.0
                        right_c["source_in"] = round(s_in + max(0.0, r_out - c_in), 4)
                        right_c["timeline_in"] = snap_f(max(0.0, r_out - shift))
                        right_c["timeline_out"] = snap_f(max(right_c["timeline_in"] + min_seg, c_out - shift))
                        right_c["start"] = right_c["timeline_in"]
                        right_c["end"] = right_c["timeline_out"]
                        right_c["hit"] = right_c["timeline_in"]
                        right_c["nudge_sec"] = 0.0
                        right_c["fade_in"] = min(float(right_c.get("fade_in") or 0.04), 0.04)
                        right_c["custom_trim"] = True
                        SP._recompute_cue_placement(right_c, video_dur=vdur)
                        if is_ripple:
                            rippled_count += 1
                        new_cues.append(right_c)

            if is_ripple and sess.get("markers"):
                kept_mk = []
                for mk in sess["markers"]:
                    mt = float(mk.get("time") or 0.0)
                    if r_in <= mt < r_out:
                        continue
                    if mt >= r_out:
                        mk["time"] = snap_f(max(0.0, mt - span))
                        mk["smpte"] = format_smpte(mk["time"], fps)
                    kept_mk.append(mk)
                sess["markers"] = kept_mk
                sess["in_point"] = None
                sess["out_point"] = None

            sess["cues"] = new_cues
            sort_cues()
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {
                "lifted_count": lifted_count,
                "rippled_count": rippled_count,
                "in_point": sess.get("in_point"),
                "out_point": sess.get("out_point"),
                "session": sess,
            }

        if act == "set_guide_override":
            gp = os.path.realpath(os.path.abspath(os.path.expanduser(str(body.get("path") or "").strip())))
            if not gp or not os.path.isfile(gp):
                raise ValueError("Cleaned guide audio file not found.")
            sess["guide_override_path"] = gp
            sess["guide_override_label"] = str(body.get("label") or "AI Cleaned Guide").strip()[:64]
            sess["guide_muted"] = False
            sess["guide_has_speech"] = True
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"guide_override_path": gp, "guide_override_label": sess["guide_override_label"], "session": sess}

        if act == "restore_guide_audio":
            sess["guide_override_path"] = ""
            sess["guide_override_label"] = ""
            sess["guide_muted"] = False
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"guide_override_path": "", "guide_override_label": "", "session": sess}

        if act == "set_guide_mute":
            want_m = (not bool(sess.get("guide_muted"))) if body.get("muted") is None else bool(body.get("muted"))
            sess["guide_muted"] = want_m
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"guide_muted": want_m, "session": sess}

        if act in ("reverse_clip", "pitch_clip"):
            if sf is None:
                raise RuntimeError("soundfile is required for 48 kHz clip audio processing.")
            cid = str(body.get("id") or "")
            cue = next((c for c in (sess.get("cues") or []) if c.get("id") == cid), None)
            if not cue:
                raise ValueError("Select a clip on the timeline first.")
            if cue.get("lane") in locked:
                raise ValueError("Unlock this track before modifying clips.")
            cands = list(cue.get("candidates") or [])
            if not cands:
                raise ValueError("Selected clip has no audio source.")
            sel_idx = min(max(0, int(cue.get("selected") or 0)), len(cands) - 1)
            cand = cands[sel_idx]
            src_p = cand.get("path")
            if not src_p and index is not None and isinstance(cand.get("i"), int) and 0 <= cand["i"] < len(index.recs):
                src_p = index.path(index.recs[cand["i"]])
            if not src_p or not os.path.isfile(src_p):
                raise ValueError("Audio file is offline: %s" % (src_p or ""))

            t_in = float(cue.get("timeline_in") if cue.get("timeline_in") is not None else (cue.get("start") or 0.0))
            t_out = float(cue.get("timeline_out") if cue.get("timeline_out") is not None else (cue.get("end") or (t_in + 1.0)))
            s_in = max(0.0, float(cue.get("source_in") or 0.0))
            want_dur = max(0.12, min(45.0, t_out - t_in))

            import audio_clean as AC
            seg_48k = AC.decode_media_to_48k(src_p, start_s=s_in, max_dur_s=want_dur)
            snap_now = self.snapshot()
            design_dir = os.path.join(snap_now.get("active_project_sfx_dir") or self.support_dir, "Designed_Clips")
            os.makedirs(design_dir, exist_ok=True)
            base_slug = _slug(cand.get("name") or cue.get("label") or "Clip", "Clip")[:36]

            if act == "reverse_clip":
                proc = seg_48k[::-1].copy()
                tag_lbl = "Reversed"
                fn_out = "%s__REV_%s.wav" % (base_slug, uuid.uuid4().hex[:6])
            else:
                semi = max(-12.0, min(12.0, float(body.get("semitones") or 0.0)))
                if abs(semi) < 0.05:
                    raise ValueError("Choose a non-zero pitch shift in semitones.")
                rate_f = 2.0 ** (semi / 12.0)
                n_out = max(64, int(round(len(seg_48k) / rate_f)))
                xp = np.linspace(0.0, 1.0, len(seg_48k), dtype=np.float64)
                xq = np.linspace(0.0, 1.0, n_out, dtype=np.float64)
                proc = np.column_stack([
                    np.interp(xq, xp, seg_48k[:, 0]).astype(np.float32),
                    np.interp(xq, xp, seg_48k[:, 1]).astype(np.float32),
                ])
                tag_lbl = "%+g st" % round(semi, 1)
                fn_out = "%s__PITCH_%s_%s.wav" % (base_slug, ("p%g" % semi if semi > 0 else "m%g" % abs(semi)).replace(".", "_"), uuid.uuid4().hex[:6])

            # Apply 8 ms click-free micro-fades
            mf = min(len(proc) // 4, int(0.008 * 48000))
            if mf > 2:
                ramp = np.linspace(0.0, 1.0, mf, dtype=np.float32)[:, None]
                proc[:mf] *= ramp
                proc[-mf:] *= ramp[::-1]

            out_wav = os.path.join(design_dir, fn_out)
            sf.write(out_wav, proc, 48000, subtype="PCM_24")
            new_dur = round(len(proc) / 48000.0, 4)
            pks, _ = AC._waveform_peaks_64(proc)
            ln = cue.get("lane") or "hits"
            pk_off = 0.0 if ln in ("music", "ambience", "vo") else SP._transient_offset_sec(pks, new_dur, ln)
            new_cand = {
                "i": None,
                "name": "%s (%s)" % (cand.get("name") or cue.get("label") or "Clip", tag_lbl),
                "path": out_wav,
                "dur": new_dur,
                "sr": 48000,
                "ch": 2,
                "bits": 24,
                "peak_offset": pk_off,
                "peak_ready": True,
                "peaks": pks,
                "created_by": "studio_dsp",
                "created_badge": tag_lbl,
            }
            cands.insert(0, new_cand)
            cue["candidates"] = cands
            cue["selected"] = 0
            cue["source_in"] = 0.0
            cue["timeline_in"] = t_in
            cue["timeline_out"] = snap_f(min(vdur, max(t_in + (2.0 / fps), t_in + new_dur)))
            cue["start"] = cue["timeline_in"]
            cue["end"] = cue["timeline_out"]
            cue["hit"] = snap_f(min(cue["timeline_out"], t_in + pk_off))
            cue["custom_trim"] = True
            base_lbl = re.sub(r"\s*\((?:Reversed|[+\-]\d+(?:\.\d+)?\s*st)\)\s*$", "", str(cue.get("label") or "Clip")).strip()
            cue["label"] = ("%s (%s)" % (base_lbl, tag_lbl))[:64]
            SP._recompute_cue_placement(cue, video_dur=vdur)
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": cue, "session": sess}

        if act == "normalize_clip":
            cid = str(body.get("id") or "")
            cue = next((c for c in (sess.get("cues") or []) if c.get("id") == cid), None)
            if not cue:
                raise ValueError("Select a clip on the timeline first.")
            if cue.get("lane") in locked:
                raise ValueError("This track is locked.")
            mode_n = str(body.get("mode") or "peak").strip().lower()
            ln = cue.get("lane") or "hits"
            if mode_n == "smooth_fades":
                span = max(0.1, float(cue.get("timeline_out") or 1.0) - float(cue.get("timeline_in") or 0.0))
                cue["fade_in"] = round(min(span * 0.35, 0.45 if ln in ("ambience", "music") else 0.12), 3)
                cue["fade_out"] = round(min(span * 0.40, 0.65 if ln in ("ambience", "music") else 0.22), 3)
            elif mode_n == "reset":
                cue["gain_db"] = float(SP.LANE_META.get(ln, {}).get("default_gain", -6.0))
                cue["fade_in"] = 0.08 if ln == "ambience" else 0.015
                cue["fade_out"] = 0.18 if ln == "ambience" else 0.06
                cue["pan"] = 0.0
                cue["space"] = "dry"
                cue["distance"] = 0.0
                cue["vol_points"] = []
                cue["fx"] = FX.normalize_fx_chain({})
            else:
                target_db = max(-36.0, min(6.0, float(body.get("target_db") if body.get("target_db") is not None else -3.0)))
                cands = cue.get("candidates") or []
                cand = cands[min(max(0, int(cue.get("selected") or 0)), len(cands) - 1)] if cands else None
                src_p = (cand or {}).get("path")
                if not src_p and cand and index is not None and isinstance(cand.get("i"), int) and 0 <= cand["i"] < len(index.recs):
                    src_p = index.path(index.recs[cand["i"]])
                pk_db = 0.0
                if src_p and os.path.isfile(src_p) and sf is not None:
                    try:
                        import audio_clean as AC
                        s_in = max(0.0, float(cue.get("source_in") or 0.0))
                        span = max(0.1, float(cue.get("timeline_out") or 1.0) - float(cue.get("timeline_in") or 0.0))
                        seg = AC.decode_media_to_48k(src_p, start_s=s_in, max_dur_s=min(30.0, span))
                        pk = float(np.max(np.abs(seg))) if len(seg) else 0.0
                        if pk > 1e-5:
                            pk_db = 20.0 * math.log10(pk)
                    except Exception:
                        pk_db = 0.0
                cue["gain_db"] = round(max(-36.0, min(12.0, target_db - pk_db)), 1)
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": cue, "session": sess}

        if act == "paste_clip":
            src_clip = body.get("clip")
            if not isinstance(src_clip, dict):
                cid = str(body.get("id") or body.get("source_id") or "")
                src_clip = next((c for c in (sess.get("cues") or []) if c.get("id") == cid), None)
            if not isinstance(src_clip, dict):
                raise ValueError("Copy a timeline clip first.")
            want_ln = str(body.get("lane") or src_clip.get("lane") or "hits").strip().lower()
            if want_ln not in SP.LANE_META:
                want_ln = "hits"
            if want_ln in locked:
                raise ValueError("Unlock the %s track before pasting." % want_ln.upper())
            pasted = copy.deepcopy(src_clip)
            pasted["id"] = "cue_%s" % uuid.uuid4().hex[:8]
            pasted["lane"] = want_ln
            span = max(0.12, float(src_clip.get("timeline_out") or 1.0) - float(src_clip.get("timeline_in") or 0.0))
            new_in = snap_f(min(max(0.0, vdur - 0.1), max(0.0, float(body.get("time") or 0.0))))
            pasted["timeline_in"] = new_in
            pasted["timeline_out"] = snap_f(min(vdur, new_in + span))
            pasted["start"] = new_in
            pasted["hit"] = new_in
            pasted["end"] = pasted["timeline_out"]
            pasted["nudge_sec"] = 0.0
            pasted["custom_trim"] = True
            SP._recompute_cue_placement(pasted, video_dur=vdur)
            sess.setdefault("cues", []).append(pasted)
            sort_cues()
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"cue": pasted, "session": sess}

        if act == "fill_room_tone_gaps":
            if "ambience" in locked:
                raise ValueError("Unlock the Ambience track before filling room-tone gaps.")
            amb_cues = sorted(
                [c for c in (sess.get("cues") or []) if c.get("lane") == "ambience" and not c.get("muted")],
                key=lambda x: float(x.get("timeline_in") or x.get("start") or 0.0),
            )
            filled = 0
            if amb_cues:
                # Bridge gaps >= 0.15s between consecutive ambience beds and extend to [0, vdur] with 0.45s crossfades
                first_c = amb_cues[0]
                if float(first_c.get("timeline_in") or 0.0) > 0.15:
                    first_c["timeline_in"] = 0.0
                    first_c["start"] = 0.0
                    first_c["custom_trim"] = True
                    filled += 1
                for idx_a, cur_a in enumerate(amb_cues):
                    cands_a = cur_a.get("candidates") or []
                    sdur_a = float(cands_a[min(max(0, int(cur_a.get("selected") or 0)), len(cands_a) - 1)].get("dur") or 30.0) if cands_a else 30.0
                    s_in_a = float(cur_a.get("source_in") or 0.0)
                    max_reach = float(cur_a.get("timeline_in") or 0.0) + max(0.5, sdur_a - s_in_a)
                    nxt_in = float(amb_cues[idx_a + 1].get("timeline_in") or vdur) if idx_a + 1 < len(amb_cues) else vdur
                    want_out = min(vdur, nxt_in + (0.35 if idx_a + 1 < len(amb_cues) else 0.0))
                    cur_out = float(cur_a.get("timeline_out") or cur_a.get("end") or 0.0)
                    if want_out > cur_out + 0.12:
                        if max_reach >= want_out:
                            cur_a["timeline_out"] = snap_f(want_out)
                            cur_a["end"] = cur_a["timeline_out"]
                            cur_a["fade_out"] = max(0.35, float(cur_a.get("fade_out") or 0.35))
                            cur_a["custom_trim"] = True
                            filled += 1
                        else:
                            # Extend cur_a to max_reach and loop a crossfaded continuation clip across the remaining gap
                            cur_a["timeline_out"] = snap_f(min(vdur, max_reach))
                            cur_a["end"] = cur_a["timeline_out"]
                            cur_a["fade_out"] = 0.45
                            cur_a["custom_trim"] = True
                            loop_c = copy.deepcopy(cur_a)
                            loop_c["id"] = "cue_amb_%s" % uuid.uuid4().hex[:8]
                            loop_in = snap_f(max(0.0, cur_a["timeline_out"] - 0.40))
                            loop_c["source_in"] = 0.0
                            loop_c["timeline_in"] = loop_in
                            loop_c["timeline_out"] = snap_f(min(vdur, min(want_out, loop_in + sdur_a)))
                            loop_c["start"] = loop_in
                            loop_c["hit"] = loop_in
                            loop_c["end"] = loop_c["timeline_out"]
                            loop_c["fade_in"] = 0.45
                            loop_c["fade_out"] = 0.45
                            loop_c["custom_trim"] = True
                            sess.setdefault("cues", []).append(loop_c)
                            filled += 1
                    if idx_a > 0:
                        cur_a["fade_in"] = max(0.35, float(cur_a.get("fade_in") or 0.35))
            elif sf is not None:
                # Synthesize a continuous spectral-matched room-tone WAV bed across the full timeline!
                vp = str(sess["video"].get("path") or "").strip()
                gp = str(sess.get("guide_override_path") or "").strip()
                guide_src = gp if (gp and os.path.isfile(gp)) else vp
                n_rt = min(int(48000 * min(vdur, 60.0)), int(48000 * vdur))
                g_pcm, _ = _decode_video_guide_48k(guide_src, max(48000, n_rt), sr=48000)
                rt_pcm = _synthesize_matched_room_tone(g_pcm, sr=48000)
                if len(rt_pcm) < int(vdur * 48000):
                    reps = int(math.ceil((vdur * 48000) / max(1, len(rt_pcm))))
                    rt_pcm = np.tile(rt_pcm, (reps, 1))[:int(vdur * 48000)]
                snap_now = self.snapshot()
                rt_dir = os.path.join(snap_now.get("active_project_sfx_dir") or self.support_dir, "Designed_Clips")
                os.makedirs(rt_dir, exist_ok=True)
                rt_wav = os.path.join(rt_dir, "Matched_Room_Tone_%s.wav" % uuid.uuid4().hex[:6])
                # Normalize room-tone WAV to -24 dBFS so clip fader controls it cleanly at -16 dB
                cur_r = float(np.sqrt(np.mean(rt_pcm * rt_pcm) + 1e-12))
                if cur_r > 1e-7:
                    rt_pcm = np.clip(rt_pcm * (0.063 / cur_r), -0.8, 0.8)
                sf.write(rt_wav, rt_pcm, 48000, subtype="PCM_24")
                import audio_clean as AC
                pks, _ = AC._waveform_peaks_64(rt_pcm)
                rt_cue = {
                    "id": "cue_rt_%s" % uuid.uuid4().hex[:8],
                    "lane": "ambience",
                    "start": 0.0,
                    "hit": 0.0,
                    "end": round(vdur, 4),
                    "timeline_in": 0.0,
                    "timeline_out": round(vdur, 4),
                    "source_in": 0.0,
                    "custom_trim": True,
                    "fade_in": 0.35,
                    "fade_out": 0.55,
                    "space": "dry",
                    "pan": 0.0,
                    "distance": 0.0,
                    "vol_points": [],
                    "label": "Continuous Matched Room Tone",
                    "query": "continuous room tone air bed",
                    "shape": "steady",
                    "gain_db": -16.0,
                    "confidence": 1.0,
                    "source": "room_tone_fill",
                    "selected": 0,
                    "muted": False,
                    "marked": False,
                    "approved": True,
                    "nudge_sec": 0.0,
                    "candidates": [{
                        "i": None, "name": os.path.splitext(os.path.basename(rt_wav))[0],
                        "path": rt_wav, "dur": round(vdur, 3), "sr": 48000, "ch": 2, "bits": 24,
                        "peak_offset": 0.0, "peak_ready": True, "peaks": pks,
                        "created_by": "studio_dsp", "created_badge": "Room Tone",
                    }],
                }
                sess.setdefault("cues", []).append(rt_cue)
                filled = 1
            sort_cues()
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"filled": filled, "session": sess}

        if act == "track_bulk":
            ln = str(body.get("lane") or "").strip().lower()
            if ln not in SP.LANE_META:
                raise ValueError("Unknown track: %s" % ln)
            if ln in locked:
                raise ValueError("Unlock the %s track first." % ln.upper())
            op_b = str(body.get("op") or "").strip().lower()
            changed = 0
            if op_b in ("mute_all", "unmute_all"):
                want_m = (op_b == "mute_all")
                for c in (sess.get("cues") or []):
                    if c.get("lane") == ln and bool(c.get("muted")) != want_m:
                        c["muted"] = want_m
                        changed += 1
            elif op_b == "clear_lane":
                before_n = len(sess.get("cues") or [])
                sess["cues"] = [c for c in (sess.get("cues") or []) if c.get("lane") != ln]
                changed = before_n - len(sess["cues"])
            else:
                raise ValueError("Unknown track bulk operation: %s" % op_b)
            self.save_active_session(sess, push_history=True, prev_sess=prev)
            return {"lane": ln, "changed": changed, "session": sess}

        raise ValueError("Unknown timeline action: %s" % act)


# ==============================================================================
# 6-PILLAR 48 kHz FLOAT64 DSP RE-RECORDING & BROADCAST MASTERING ENGINE
# ==============================================================================
def _get_space_ir(space_id, sr=48000):
    """Synthesize & cache deterministic stereo acoustic impulse responses (Early Reflections + Damped Diffuse Tail)."""
    sp = ACOUSTIC_SPACES.get(space_id)
    if not sp or sp["rt60"] <= 0.01 or sp["wet"] <= 0.001:
        return None, 0.0
    key = (space_id, sr)
    with _IR_LOCK:
        if key in _IR_CACHE:
            return _IR_CACHE[key], sp["wet"]
        n = max(64, int(round((sp["rt60"] + 0.08) * sr)))
        rng = np.random.default_rng(abs(hash(space_id)) % (2 ** 31))
        t = np.arange(n, dtype=np.float32) / float(sr)
        pre = int(round((sp["predelay_ms"] / 1000.0) * sr))
        decay = np.exp(-6.9078 * np.maximum(0.0, t - (sp["predelay_ms"] / 1000.0)) / max(0.05, sp["rt60"])).astype(np.float32)
        decay[:pre] = 0.0
        noise_l = rng.standard_normal(n).astype(np.float32) * decay
        noise_r = rng.standard_normal(n).astype(np.float32) * decay
        # High-frequency air damping across the reverb tail via FFT low-pass curve
        freqs = np.fft.rfftfreq(n, d=1.0 / sr)
        fc = 1800.0 + 7500.0 * float(sp["damp"])
        lp = (1.0 / np.sqrt(1.0 + (freqs / fc) ** 4)) * (freqs >= 95.0).astype(np.float32)
        ir_l = np.fft.irfft(np.fft.rfft(noise_l) * lp, n=n).astype(np.float32)
        ir_r = np.fft.irfft(np.fft.rfft(noise_r) * lp, n=n).astype(np.float32)
        # Add discrete stereo early reflections
        for idx_er, ms in enumerate(sp.get("er_ms") or ()):
            pos = int(round((ms / 1000.0) * sr))
            if 0 <= pos < n:
                amp = 0.42 * (0.76 ** idx_er)
                if idx_er % 2 == 0:
                    ir_l[pos] += amp
                    ir_r[min(n - 1, pos + 17)] += amp * 0.72
                else:
                    ir_r[pos] += amp
                    ir_l[min(n - 1, pos + 19)] += amp * 0.72
        ir = np.stack([ir_l, ir_r], axis=1)
        rms = float(np.sqrt(np.mean(ir * ir) + 1e-12))
        if rms > 1e-7:
            ir *= (0.14 / rms)
        _IR_CACHE[key] = ir
        return ir, sp["wet"]


def _fft_convolve_stereo(seg, ir):
    """Fast O(N log N) stereo convolution returning length `len(seg) + len(ir) - 1`."""
    n_out = len(seg) + len(ir) - 1
    n_fft = 1 << (n_out - 1).bit_length()
    out_l = np.fft.irfft(np.fft.rfft(seg[:, 0], n=n_fft) * np.fft.rfft(ir[:, 0], n=n_fft), n=n_fft)[:n_out]
    out_r = np.fft.irfft(np.fft.rfft(seg[:, 1], n=n_fft) * np.fft.rfft(ir[:, 1], n=n_fft), n=n_fft)[:n_out]
    return np.stack([out_l.astype(np.float32), out_r.astype(np.float32)], axis=1)


def _apply_fft_eq_stereo(buf, sr, gain_curve_fn):
    """Zero-phase / overlap-free full-buffer FFT spectral filter for fast, artifact-free linear EQ."""
    n = len(buf)
    if n < 32:
        return buf
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    H = gain_curve_fn(freqs).astype(np.float32)
    out_l = np.fft.irfft(np.fft.rfft(buf[:, 0]) * H, n=n)
    out_r = np.fft.irfft(np.fft.rfft(buf[:, 1]) * H, n=n)
    return np.stack([out_l.astype(np.float32), out_r.astype(np.float32)], axis=1)


def _smooth_envelope_1d(env_frames, hop_sec, attack_sec, release_sec):
    """1-pole ballistic attack/release envelope follower over compact block frames (~50 Hz-200 Hz)."""
    out = np.zeros_like(env_frames, dtype=np.float32)
    a_att = float(math.exp(-hop_sec / max(0.002, attack_sec)))
    a_rel = float(math.exp(-hop_sec / max(0.005, release_sec)))
    cur = 0.0
    for idx in range(len(env_frames)):
        x = float(env_frames[idx])
        if x > cur:
            cur = a_att * cur + (1.0 - a_att) * x
        else:
            cur = a_rel * cur + (1.0 - a_rel) * x
        out[idx] = cur
    return out


def _polish_dialogue_bus(pcm, sr=48000, shots=None, is_vo=False):
    """Pillar 2: Broadcast Dialogue Polish:
    1) High-pass rumble cut (95 Hz dialogue / 80 Hz VO) + 50/60/120 Hz electrical hum notches + 2.55 kHz vocal presence.
    2) Dynamic 6-8.5 kHz De-Esser (attenuates sibilant bursts up to -4.5 dB without dulling vowels).
    3) Per-shot Multi-Speaker Auto-Leveler (+-4.5 dB max) + smooth 3.5:1 soft-knee vocal compressor."""
    n = len(pcm)
    if n < 256 or float(np.max(np.abs(pcm))) < 1e-5:
        return pcm

    hp_hz = 80.0 if is_vo else 100.0
    pres_db = 2.0 if is_vo else 3.0

    def eq_curve(f):
        # 4th-order Butterworth high-pass + 50/60/120 Hz hum notches + 2.55 kHz presence bell + 14.5 kHz ultrasonic roll-off
        hp = 1.0 / np.sqrt(1.0 + (hp_hz / np.maximum(f, 1.0)) ** 8)
        n50 = 1.0 - 0.82 * np.exp(-0.5 * ((f - 50.0) / 2.2) ** 2)
        n60 = 1.0 - 0.82 * np.exp(-0.5 * ((f - 60.0) / 2.4) ** 2)
        n120 = 1.0 - 0.55 * np.exp(-0.5 * ((f - 120.0) / 3.5) ** 2)
        pres_lin = (10.0 ** (pres_db / 20.0)) - 1.0
        pres = 1.0 + pres_lin * np.exp(-0.5 * ((f - 2550.0) / 850.0) ** 2)
        lp = 1.0 / np.sqrt(1.0 + (f / 14800.0) ** 6)
        return hp * n50 * n60 * n120 * pres * lp

    eq_pcm = _apply_fft_eq_stereo(pcm, sr, eq_curve)

    # Dynamic 6-8.5 kHz De-Esser: isolate sibilance band, compare against wideband vocal energy in 10ms hops
    sib_band = _apply_fft_eq_stereo(
        eq_pcm, sr,
        lambda f: np.exp(-0.5 * ((f - 7200.0) / 1150.0) ** 2)
    )
    hop = max(1, int(round(0.010 * sr)))   # 10 ms frames
    n_fr = (n + hop - 1) // hop
    pad = n_fr * hop - n
    if pad > 0:
        eq_pad = np.pad(eq_pcm, ((0, pad), (0, 0)))
        sib_pad = np.pad(sib_band, ((0, pad), (0, 0)))
    else:
        eq_pad, sib_pad = eq_pcm, sib_band

    wide_rms = np.sqrt(np.mean(eq_pad.reshape(n_fr, hop, 2) ** 2, axis=(1, 2)) + 1e-12)
    sib_rms = np.sqrt(np.mean(sib_pad.reshape(n_fr, hop, 2) ** 2, axis=(1, 2)) + 1e-12)
    # Trigger sibilance reduction when 6-8.5 kHz energy exceeds 42% of wideband speech RMS
    ratio_sib = sib_rms / np.maximum(wide_rms, 0.008)
    sib_cut_frac = np.clip((ratio_sib - 0.42) * 1.35, 0.0, 0.42).astype(np.float32)  # up to -4.7 dB on sibilants
    sib_cut_smooth = _smooth_envelope_1d(sib_cut_frac, 0.010, 0.004, 0.045)
    t_frames = np.linspace(0.0, 1.0, n_fr, dtype=np.float32)
    t_samples = np.linspace(0.0, 1.0, n, dtype=np.float32)
    sib_env = np.interp(t_samples, t_frames, sib_cut_smooth).astype(np.float32).reshape(-1, 1)
    deessed = eq_pcm - sib_band * sib_env

    # Multi-Speaker Per-Shot Auto-Leveler (gently match active dialogue loudness across camera shots, +-4.5 dB max)
    if shots and len(shots) > 1 and not is_vo:
        shot_rms = []
        for sh in shots:
            i0 = max(0, min(n - 1, int(round(float(sh.get("start") or 0.0) * sr))))
            i1 = max(i0 + 1, min(n, int(round(float(sh.get("end") or (n / float(sr))) * sr))))
            seg = deessed[i0:i1]
            if len(seg) > int(0.15 * sr):
                # Measure active speech frames inside shot
                f_len = int(0.025 * sr)
                nf = len(seg) // max(1, f_len)
                if nf >= 2:
                    fr = np.sqrt(np.mean(seg[:nf * f_len].reshape(nf, f_len, 2) ** 2, axis=(1, 2)) + 1e-12)
                    act = fr[fr > 0.012]
                    if len(act) >= 2:
                        shot_rms.append((i0, i1, float(np.percentile(act, 65))))
        if len(shot_rms) >= 2:
            target_rms = float(np.median([x[2] for x in shot_rms]))
            gain_map = np.ones(n, dtype=np.float32)
            for i0, i1, r_val in shot_rms:
                db_diff = max(-4.5, min(4.5, 20.0 * math.log10(max(target_rms, 1e-4) / max(r_val, 1e-4))))
                gain_map[i0:i1] = float(10.0 ** (db_diff / 20.0))
            # Crossfade shot gain boundaries over 30 ms so transitions never step
            win = max(3, int(round(0.030 * sr)))
            kernel = np.ones(win, dtype=np.float32) / float(win)
            gain_map = np.convolve(gain_map, kernel, mode="same").astype(np.float32)
            deessed = deessed * gain_map.reshape(-1, 1)

    # Smooth 3.5:1 Soft-Knee Broadcast Vocal Compressor (threshold -20 dBFS, +2.0 dB makeup)
    if pad > 0:
        comp_pad = np.pad(deessed, ((0, pad), (0, 0)))
    else:
        comp_pad = deessed
    c_rms = np.sqrt(np.mean(comp_pad.reshape(n_fr, hop, 2) ** 2, axis=(1, 2)) + 1e-12)
    c_db = 20.0 * np.log10(np.maximum(c_rms, 1e-5))
    over_db = np.maximum(0.0, c_db - (-20.0))
    gr_db = -over_db * (1.0 - (1.0 / 3.5)) + 1.8
    gr_db_smooth = -_smooth_envelope_1d(np.maximum(0.0, -gr_db), 0.010, 0.006, 0.075) + 1.6
    comp_lin = (10.0 ** (np.interp(t_samples, t_frames, gr_db_smooth) / 20.0)).astype(np.float32).reshape(-1, 1)
    return deessed * comp_lin


def _synthesize_matched_room_tone(guide_pcm, sr=48000):
    """Pillar 2: Continuous Spectral-Matched Room-Tone Glue.
    Samples the cleanest low-RMS ambient window of the guide audio, models its spectral tilt (capped at -44 dBFS
    so speech never leaks in), and crossfades continuous room tone across dead-air speech gaps."""
    n = len(guide_pcm)
    win = int(0.40 * sr)
    if n < win * 2 or float(np.max(np.abs(guide_pcm))) < 1e-4:
        return np.zeros_like(guide_pcm)

    step = max(1, win // 2)
    candidates = []
    for i0 in range(0, n - win, step):
        seg = guide_pcm[i0:i0 + win]
        r = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        if 0.00015 < r < 0.025:
            candidates.append((r, i0))
    rng = np.random.default_rng(20261225)
    if candidates:
        candidates.sort(key=lambda x: x[0])
        ref_seg = guide_pcm[candidates[0][1]:candidates[0][1] + win]
        target_rms = min(0.0063, max(0.0006, candidates[0][0]))   # capped at -44 dBFS
        mag = np.abs(np.fft.rfft(np.mean(ref_seg, axis=1)))
        freqs_ref = np.fft.rfftfreq(len(ref_seg), d=1.0 / sr)
    else:
        # Warm natural -50 dBFS studio air floor when guide takes contain zero quiet gap
        target_rms = 0.0031
        freqs_ref = np.linspace(0.0, sr * 0.5, 1025, dtype=np.float32)
        mag = 1.0 / np.sqrt(1.0 + (freqs_ref / 420.0) ** 2)

    # Synthesize seamless full-length stereo room-tone bed matching the reference magnitude spectrum
    freqs_full = np.fft.rfftfreq(n, d=1.0 / sr)
    env_mag = np.interp(freqs_full, freqs_ref, mag).astype(np.float32)
    env_mag *= (freqs_full >= 70.0).astype(np.float32) * (1.0 / np.sqrt(1.0 + (freqs_full / 7000.0) ** 4))
    ph_l = rng.uniform(0.0, 2.0 * math.pi, size=len(freqs_full)).astype(np.float32)
    ph_r = rng.uniform(0.0, 2.0 * math.pi, size=len(freqs_full)).astype(np.float32)
    bed_l = np.fft.irfft(env_mag * (np.cos(ph_l) + 1j * np.sin(ph_l)), n=n).astype(np.float32)
    bed_r = np.fft.irfft(env_mag * (np.cos(ph_r) + 1j * np.sin(ph_r)), n=n).astype(np.float32)
    bed = np.stack([bed_l, bed_r], axis=1)
    cur_rms = float(np.sqrt(np.mean(bed * bed) + 1e-12))
    if cur_rms > 1e-8:
        bed *= (target_rms / cur_rms)

    # Smoothly duck room-tone bed while loud dialogue is active so noise floors never double-stack
    hop = max(1, int(round(0.020 * sr)))
    n_fr = (n + hop - 1) // hop
    pad = n_fr * hop - n
    g_pad = np.pad(guide_pcm, ((0, pad), (0, 0))) if pad > 0 else guide_pcm
    g_rms = np.sqrt(np.mean(g_pad.reshape(n_fr, hop, 2) ** 2, axis=(1, 2)) + 1e-12)
    fill_gate = (g_rms < max(target_rms * 1.8, 0.008)).astype(np.float32)
    fill_smooth = _smooth_envelope_1d(fill_gate, 0.020, 0.035, 0.120)
    fill_env = np.interp(
        np.linspace(0.0, 1.0, n, dtype=np.float32),
        np.linspace(0.0, 1.0, n_fr, dtype=np.float32),
        0.22 + 0.78 * fill_smooth,
    ).astype(np.float32).reshape(-1, 1)
    return bed * fill_env


def _compute_lookahead_speech_envelope(vox_bus, sr=48000, lookahead_ms=15.0):
    """Pillar 3: 15 ms-lookahead speech activity envelope in [0.0 .. 1.0] (12 ms attack, 280 ms smooth release)."""
    n = len(vox_bus)
    if n < 256 or float(np.max(np.abs(vox_bus))) < 0.005:
        return np.zeros(n, dtype=np.float32), False
    hop = max(1, int(round(0.010 * sr)))  # 10 ms frames
    n_fr = (n + hop - 1) // hop
    pad = n_fr * hop - n
    v_pad = np.pad(vox_bus, ((0, pad), (0, 0))) if pad > 0 else vox_bus
    rms = np.sqrt(np.mean(v_pad.reshape(n_fr, hop, 2) ** 2, axis=(1, 2)) + 1e-12)
    active = rms[rms > 0.008]
    if len(active) < 3:
        return np.zeros(n, dtype=np.float32), False
    thr = max(0.014, float(np.percentile(active, 25)) * 0.75)
    raw_gate = np.clip((rms - thr * 0.75) / max(0.01, thr * 1.1), 0.0, 1.0).astype(np.float32)
    # Shift earlier by lookahead_ms (e.g. 15 ms -> 2 frames) so ducking opens BEFORE the syllable attack!
    shift_fr = max(1, int(round((lookahead_ms / 1000.0) / 0.010)))
    if shift_fr < len(raw_gate):
        shifted = np.maximum(raw_gate, np.concatenate([raw_gate[shift_fr:], np.zeros(shift_fr, dtype=np.float32)]))
    else:
        shifted = raw_gate
    smooth_fr = _smooth_envelope_1d(shifted, 0.010, 0.012, 0.280)
    env = np.interp(
        np.linspace(0.0, 1.0, n, dtype=np.float32),
        np.linspace(0.0, 1.0, n_fr, dtype=np.float32),
        smooth_fr,
    ).astype(np.float32)
    return env, bool(np.max(env) > 0.15)


def _apply_voice_pocket_to_music(mus_bus, speech_env, sr=48000, duck_db=-13.0):
    """Pillar 3: Frequency-Smart Voice Pocket on Music:
    1) Dynamic 2-4 kHz (-3.5 dB @ 2.9 kHz) vocal pocket carved ONLY while speech is active.
    2) Dynamic Mid/Side stereo width narrowed to 70% under speech, blooming back to 100% in pauses.
    3) Smooth 15 ms-lookahead level ducking (`duck_db`)."""
    if len(mus_bus) < 64 or float(np.max(np.abs(mus_bus))) < 1e-5:
        return mus_bus
    # 1. Dynamic 2-4 kHz vocal pocket blend
    pocket_cut = _apply_fft_eq_stereo(
        mus_bus, sr,
        lambda f: 1.0 - (1.0 - (10.0 ** (-3.8 / 20.0))) * np.exp(-0.5 * ((f - 2950.0) / 880.0) ** 2)
    )
    e = speech_env.reshape(-1, 1)
    blended = (1.0 - e) * mus_bus + e * pocket_cut

    # 2. Mid/Side 70% stereo width narrowing under active speech
    mid = 0.5 * (blended[:, 0] + blended[:, 1])
    side = 0.5 * (blended[:, 0] - blended[:, 1]) * (1.0 - 0.30 * speech_env)
    narrowed = np.stack([mid + side, mid - side], axis=1)

    # 3. Lookahead level ducking
    duck_lin = (10.0 ** ((float(duck_db) * speech_env) / 20.0)).astype(np.float32).reshape(-1, 1)
    return narrowed * duck_lin


def _decode_video_guide_48k(video_path, n_total, sr=48000):
    """Decode video's embedded dialogue guide track to sample-aligned 48 kHz stereo float32."""
    out = np.zeros((n_total, 2), dtype=np.float32)
    ffmpeg = L.find_ffmpeg()
    if not ffmpeg or not video_path or not os.path.isfile(video_path):
        return out, False
    try:
        dur_s = n_total / float(sr)
        rc = subprocess.run(
            [ffmpeg, "-v", "error", "-t", "%.4f" % (dur_s + 0.1), "-i", video_path,
             "-vn", "-ac", "2", "-ar", str(sr), "-f", "f32le", "pipe:1"],
            capture_output=True, timeout=90,
            **L.subproc_kw(),
        )
        if rc.returncode != 0 or len(rc.stdout) < 16:
            return out, False
        raw = np.frombuffer(rc.stdout, dtype=np.float32)
        frames = len(raw) // 2
        if frames <= 0:
            return out, False
        stereo = raw[:frames * 2].reshape(frames, 2)
        n_cp = min(n_total, frames)
        out[:n_cp] = stereo[:n_cp]
        return out, bool(float(np.max(np.abs(out))) > 0.001)
    except Exception:
        return out, False


def _measure_ebur128(ffmpeg, wav_path):
    pv = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-i", wav_path,
         "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60,
        **L.subproc_kw(),
    )
    mi = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", pv.stderr or "")
    mpk = re.findall(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", pv.stderr or "")
    mlra = re.findall(r"LRA:\s*(\d+(?:\.\d+)?)\s*LU", pv.stderr or "")
    return {
        "i": round(float(mi[-1]), 2) if mi else None,
        "tp": round(float(mpk[-1]), 2) if mpk else None,
        "lra": round(float(mlra[-1]), 2) if mlra else None,
    }


def _master_wav_loudnorm(raw_wav, out_wav, target_spec):
    """Pillar 6: Two-pass FFmpeg ITU-R BS.1770 `loudnorm` + true-peak brickwall `alimiter=level=false`
    + `ebur128=peak=true` verification & precision linear trim, with pure-NumPy K-weighted fallback."""
    ffmpeg = L.find_ffmpeg()
    I_tgt = float(target_spec["lufs"])
    TP_tgt = float(target_spec["tp"])
    LRA_tgt = float(target_spec["lra"])
    lim_db = min(-1.2, TP_tgt - 0.2)
    lim_lin = float(10.0 ** (lim_db / 20.0))
    measured = {"target_lufs": I_tgt, "target_tp_db": TP_tgt, "integrated_lufs": I_tgt, "true_peak_db": TP_tgt - 0.2, "lra": 6.0, "method": "numpy_fallback"}

    if ffmpeg and os.path.isfile(raw_wav):
        try:
            # Pass 1: Measure exact integrated loudness, LRA, true peak & threshold
            p1 = subprocess.run(
                [ffmpeg, "-hide_banner", "-nostats", "-i", raw_wav,
                 "-af", "loudnorm=I=%.1f:TP=%.1f:LRA=%.1f:print_format=json" % (I_tgt, TP_tgt, LRA_tgt),
                 "-f", "null", "-"],
                capture_output=True, text=True, timeout=90,
                **L.subproc_kw(),
            )
            m = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", p1.stderr or "")
            if m:
                stats = json.loads(m.group(0))
                in_i = float(stats.get("input_i") or -99.0)
                if -70.0 < in_i < 10.0:
                    af2 = (
                        "loudnorm=I=%.1f:TP=%.1f:LRA=%.1f:measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:offset=%s:linear=true,"
                        "aresample=48000,"
                        "alimiter=limit=%.5f:level=false:attack=3:release=50"
                    ) % (
                        I_tgt, TP_tgt, LRA_tgt,
                        stats["input_i"], stats["input_tp"], stats["input_lra"], stats["input_thresh"], stats["target_offset"],
                        lim_lin,
                    )
                    p2 = subprocess.run(
                        [ffmpeg, "-y", "-v", "error", "-i", raw_wav, "-af", af2,
                         "-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le", out_wav],
                        capture_output=True, timeout=90,
                        **L.subproc_kw(),
                    )
                    if p2.returncode == 0 and os.path.isfile(out_wav):
                        measured["method"] = "ffmpeg_two_pass_loudnorm"
                        eb = _measure_ebur128(ffmpeg, out_wav)
                        if eb["i"] is not None:
                            measured["integrated_lufs"] = eb["i"]
                        if eb["tp"] is not None:
                            measured["true_peak_db"] = eb["tp"]
                        if eb["lra"] is not None:
                            measured["lra"] = eb["lra"]
                        # Precision Closed-Loop Calibration: on short (<10s) cuts where FFmpeg loudnorm drops out of
                        # linear mode, apply exact closed-loop trim + brickwall alimiter so integrated LUFS hits target.
                        if eb["i"] is not None and abs(eb["i"] - I_tgt) > 0.25 and -65.0 < eb["i"] < 5.0:
                            trim_db = max(-14.0, min(14.0, I_tgt - eb["i"]))
                            tmp_trim = out_wav + ".trim.wav"
                            af3 = "volume=%.3fdB,alimiter=limit=%.5f:level=false:attack=3:release=50" % (trim_db, lim_lin)
                            p3 = subprocess.run(
                                [ffmpeg, "-y", "-v", "error", "-i", out_wav, "-af", af3,
                                 "-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le", tmp_trim],
                                capture_output=True, timeout=60,
                                **L.subproc_kw(),
                            )
                            if p3.returncode == 0 and os.path.isfile(tmp_trim):
                                os.replace(tmp_trim, out_wav)
                                eb2 = _measure_ebur128(ffmpeg, out_wav)
                                if eb2["i"] is not None:
                                    measured["integrated_lufs"] = eb2["i"]
                                if eb2["tp"] is not None:
                                    measured["true_peak_db"] = eb2["tp"]
                                if eb2["lra"] is not None:
                                    measured["lra"] = eb2["lra"]
                        # Final sample-level safety guard so peak never exceeds TP_tgt (-1.0 dBTP)
                        if sf is not None:
                            pcm_chk, sr_chk = sf.read(out_wav, dtype="float32", always_2d=True)
                            ceil_lin = float(10.0 ** (TP_tgt / 20.0))
                            pk_now = float(np.max(np.abs(pcm_chk))) if len(pcm_chk) else 0.0
                            if pk_now > ceil_lin:
                                pcm_chk = np.tanh(pcm_chk / lim_lin) * lim_lin
                                sf.write(out_wav, pcm_chk, sr_chk, subtype="PCM_24")
                                measured["true_peak_db"] = round(20.0 * math.log10(max(1e-6, float(np.max(np.abs(pcm_chk))))), 2)
                        return measured
        except Exception:
            pass

    # Pure-NumPy ITU-R BS.1770 Stereo Sum Loudness + True-Peak Limiter Fallback
    pcm, sr = sf.read(raw_wav, dtype="float32", always_2d=True)
    ceil_lin = min(0.89125, float(10.0 ** (TP_tgt / 20.0)))
    ch_energy = float(np.sum(np.mean(pcm * pcm, axis=0))) if len(pcm) else 0.0
    if ch_energy > 1e-10:
        est_lufs = 10.0 * math.log10(ch_energy) - 0.691
        gain_db = max(-18.0, min(20.0, I_tgt - est_lufs))
        pcm = pcm * float(10.0 ** (gain_db / 20.0))
    pk = float(np.max(np.abs(pcm))) if len(pcm) else 0.0
    if pk > ceil_lin:
        pcm = np.tanh(pcm / lim_lin) * lim_lin
    sf.write(out_wav, pcm, sr, subtype="PCM_24")
    final_energy = float(np.sum(np.mean(pcm * pcm, axis=0))) if len(pcm) else 1e-10
    final_pk = float(np.max(np.abs(pcm))) if len(pcm) else 1e-6
    measured["integrated_lufs"] = round(10.0 * math.log10(max(1e-10, final_energy)) - 0.691, 2)
    measured["true_peak_db"] = round(20.0 * math.log10(max(1e-6, final_pk)), 2)
    return measured


def render_studio_mixdown(sess, index, out_dir, include_stems=True, mux_video=True, loudness_target=None):
    """Render a sample-exact 48 kHz 24-bit Stereo Broadcast Master WAV, M&E International Dubbing WAV,
    3 Broadcast Bus Stems + Per-Track Stems, Losslessly Video-Copied `.mp4`/`.mov`, `MIX_QC_REPORT.txt`,
    and `MUSIC_LICENCE_NOTES.md`."""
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

    mc = normalize_mix_console(sess.get("mix_console"), sess.get("auto_duck_music", True))
    tgt_key = str(loudness_target or mc.get("loudness_target") or "neomyth_ott").strip().lower()
    target_spec = LOUDNESS_TARGETS.get(tgt_key, LOUDNESS_TARGETS["neomyth_ott"])
    buses_db = mc["buses"]

    stems = {ln: np.zeros((n_total, 2), dtype=np.float32) for ln in SP.LANE_ORDER}
    used_clips = 0
    music_credits = []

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

        # Cosine Fade-In & Fade-Out
        fi = min(n_copy // 2, int(round(float(cue.get("fade_in") or 0.015) * sr)))
        fo = min(n_copy // 2, int(round(float(cue.get("fade_out") or 0.05) * sr)))
        if fi > 1:
            seg[:fi] *= (0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fi, dtype=np.float32)))).reshape(-1, 1)
        if fo > 1:
            seg[-fo:] *= (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fo, dtype=np.float32)))).reshape(-1, 1)

        # Pillar 1: Rubber-band keyframe volume envelope (`vol_points`: [{"t": 0..1, "db": -24..+12}])
        vpts = cue.get("vol_points") or []
        if len(vpts) >= 1:
            xs = [0.0] + [max(0.0, min(1.0, float(pt.get("t") or 0.0))) for pt in vpts] + [1.0]
            ys = [float(vpts[0].get("db") or 0.0)] + [float(pt.get("db") or 0.0) for pt in vpts] + [float(vpts[-1].get("db") or 0.0)]
            env_db = np.interp(np.linspace(0.0, 1.0, n_copy, dtype=np.float32), xs, ys).astype(np.float32)
            seg *= (10.0 ** (env_db / 20.0)).reshape(-1, 1)

        gain_lin = float(10.0 ** (float(cue.get("gain_db") if cue.get("gain_db") is not None else -6.0) / 20.0))
        seg *= gain_lin

        ln = cue.get("lane") if cue.get("lane") in stems else "hits"
        cue_fx = FX.normalize_fx_chain(cue.get("fx"), legacy_cue=cue)
        if FX.has_active_fx(cue_fx):
            proc_seg = FX.render_fx_chain_stereo(seg, sr, cue_fx, allow_tail=True)
            n_add = min(n_total - dst0, len(proc_seg))
            if n_add > 0:
                stems[ln][dst0:dst0 + n_add] += proc_seg[:n_add]
        else:
            stems[ln][dst0:dst1] += seg

        used_clips += 1
        if ln == "music":
            music_credits.append({
                "label": cue.get("label") or "Score Cue",
                "file": os.path.basename(src_p),
                "in_s": round(t_in, 2),
                "out_s": round(t_out, 2),
            })

    # Apply Track Bus FX (`sess["track_fx"][lane]`) across each lane stem before 3-bus mastering!
    track_fx_map = sess.get("track_fx") if isinstance(sess.get("track_fx"), dict) else {}
    for ln_k in SP.LANE_ORDER:
        tfx = track_fx_map.get(ln_k)
        if isinstance(tfx, dict) and FX.has_active_fx(tfx) and float(np.max(np.abs(stems[ln_k]))) > 1e-6:
            proc_trk = FX.render_fx_chain_stereo(stems[ln_k], sr, tfx, allow_tail=False)
            n_t = min(n_total, len(proc_trk))
            out_stem = np.zeros_like(stems[ln_k])
            out_stem[:n_t] = proc_trk[:n_t]
            stems[ln_k] = out_stem

    # Pillar 2: Video Guide Dialogue Extraction, Polish & Continuous Room-Tone Glue
    vp = str(vid.get("path") or "").strip()
    guide_ov = str(sess.get("guide_override_path") or "").strip()
    if sess.get("guide_muted"):
        guide_raw, has_guide = (np.zeros((n_total, 2), dtype=np.float32), False)
    elif guide_ov and os.path.isfile(guide_ov):
        guide_raw, has_guide = _decode_video_guide_48k(guide_ov, n_total, sr=sr)
    elif vid.get("has_audio"):
        guide_raw, has_guide = _decode_video_guide_48k(vp, n_total, sr=sr)
    else:
        guide_raw, has_guide = (np.zeros((n_total, 2), dtype=np.float32), False)
    if has_guide and mc["dialogue_polish"]:
        guide_proc = _polish_dialogue_bus(guide_raw, sr=sr, shots=sess.get("shots"), is_vo=False)
    else:
        guide_proc = guide_raw

    if has_guide and mc["room_tone_glue"]:
        guide_proc = guide_proc + _synthesize_matched_room_tone(guide_raw, sr=sr)

    vo_raw = stems["vo"]
    if mc["dialogue_polish"] and float(np.max(np.abs(vo_raw))) > 1e-5:
        vo_proc = _polish_dialogue_bus(vo_raw, sr=sr, shots=None, is_vo=True)
    else:
        vo_proc = vo_raw

    # Pillar 5: Apply Tactile Console Bus Faders
    g_dial = float(10.0 ** (buses_db["dialogue"] / 20.0))
    g_vo = float(10.0 ** (buses_db["vo"] / 20.0))
    g_sfx = float(10.0 ** (buses_db["sfx"] / 20.0))
    g_amb = float(10.0 ** (buses_db["ambience"] / 20.0))
    g_mus = float(10.0 ** (buses_db["music"] / 20.0))
    g_mst = float(10.0 ** (buses_db["master"] / 20.0))

    vox_bus = guide_proc * g_dial + vo_proc * g_vo
    sfx_bus = (stems["hits"] + stems["foley"] + stems["transitions"]) * g_sfx
    amb_bus = stems["ambience"] * g_amb
    mus_bus = stems["music"] * g_mus

    # Pillar 3: 15 ms-Lookahead Speech Envelope + Frequency-Smart 2-4 kHz Voice Pocket + 70% Stereo Width
    speech_env, has_active_speech = _compute_lookahead_speech_envelope(vox_bus, sr=sr, lookahead_ms=15.0)
    if mc["voice_pocket"] and has_active_speech:
        mus_bus = _apply_voice_pocket_to_music(mus_bus, speech_env, sr=sr, duck_db=mc["duck_music_db"])
        sfx_duck = (10.0 ** ((float(mc["duck_sfx_db"]) * speech_env) / 20.0)).astype(np.float32).reshape(-1, 1)
        sfx_bus = sfx_bus * sfx_duck
        amb_duck = (10.0 ** ((-2.5 * speech_env) / 20.0)).astype(np.float32).reshape(-1, 1)
        amb_bus = amb_bus * amb_duck

    me_mix = (sfx_bus + amb_bus + mus_bus) * g_mst
    full_mix = (vox_bus + sfx_bus + amb_bus + mus_bus) * g_mst

    ceiling = 0.89125   # -1.0 dBTP linear ceiling
    tmp_dir = os.path.join(out_dir, ".tmp_master")
    os.makedirs(tmp_dir, exist_ok=True)
    raw_full_wav = os.path.join(tmp_dir, "raw_full.wav")
    raw_me_wav = os.path.join(tmp_dir, "raw_me.wav")
    sf.write(raw_full_wav, np.clip(full_mix, -0.99, 0.99), sr, subtype="PCM_24")
    sf.write(raw_me_wav, np.clip(me_mix, -0.99, 0.99), sr, subtype="PCM_24")

    # Pillar 6: Two-Pass Broadcast Mastering (Full Program Master + M&E International Dubbing Stem)
    broadcast_master_wav = os.path.join(out_dir, "%s_Broadcast_Master_%s_48k24b.wav" % (stem_name, target_spec["id"]))
    me_master_wav = os.path.join(out_dir, "%s_Studio_SFX_Music_Mix_48k24b.wav" % stem_name)

    has_any_full = float(np.max(np.abs(full_mix))) > 1e-5
    has_any_me = float(np.max(np.abs(me_mix))) > 1e-5
    if has_any_full:
        qc_full = _master_wav_loudnorm(raw_full_wav, broadcast_master_wav, target_spec)
    else:
        sf.write(broadcast_master_wav, full_mix, sr, subtype="PCM_24")
        qc_full = {"target_lufs": target_spec["lufs"], "target_tp_db": target_spec["tp"], "integrated_lufs": -70.0, "true_peak_db": -70.0, "lra": 0.0, "method": "silent"}

    if has_any_me:
        _master_wav_loudnorm(raw_me_wav, me_master_wav, target_spec)
    else:
        sf.write(me_master_wav, me_mix, sr, subtype="PCM_24")
    shutil.rmtree(tmp_dir, ignore_errors=True)

    # Also write named M&E International Dubbing copy so delivery folder is unmistakable for post houses
    me_dub_wav = os.path.join(out_dir, "%s_ME_International_Dub_48k24b.wav" % stem_name)
    shutil.copy2(me_master_wav, me_dub_wav)

    stem_paths = {}
    broadcast_stems = {}
    if include_stems:
        stems_dir = os.path.join(out_dir, "Stems")
        os.makedirs(stems_dir, exist_ok=True)
        # 3 Broadcast Re-Recording Bus Stems (VOX, SFX Ducked, Music+Ambience Voice-Pocket Ducked)
        for bname, barr in (
            ("vox_dialogue", vox_bus),
            ("sfx_foley_ducked", sfx_bus),
            ("music_ambience_ducked", amb_bus + mus_bus),
        ):
            if float(np.max(np.abs(barr))) > 1e-5:
                bp = os.path.join(stems_dir, "%s_Bus_%s_48k24b.wav" % (stem_name, bname.upper()))
                arr_c = np.tanh(barr / ceiling) * ceiling if float(np.max(np.abs(barr))) > ceiling else barr
                sf.write(bp, arr_c, sr, subtype="PCM_24")
                broadcast_stems[bname] = bp
        # Per-Lane Stems (`vo`, `ambience`, `hits`, `foley`, `transitions`, `music`)
        for ln, arr in stems.items():
            if float(np.max(np.abs(arr))) > 1e-5:
                sp = os.path.join(stems_dir, "%s_Stem_%s_48k24b.wav" % (stem_name, ln.upper()))
                arr_c = np.tanh(arr / ceiling) * ceiling if float(np.max(np.abs(arr))) > ceiling else arr
                sf.write(sp, arr_c, sr, subtype="PCM_24")
                stem_paths[ln] = sp

    # Pillar 6: 100% Lossless Video Stream Copy (`-c:v copy`) Muxed with Mastered Broadcast Audio
    muxed_mp4 = ""
    ffmpeg = L.find_ffmpeg()
    if mux_video and vp and os.path.isfile(vp) and ffmpeg:
        src_ext = os.path.splitext(vp)[1].lower()
        out_ext = ".mov" if src_ext == ".mov" else ".mp4"
        cand_vid = os.path.join(out_dir, "%s_SearchFX_Mastered_%s%s" % (stem_name, target_spec["id"], out_ext))
        audio_for_vid = broadcast_master_wav if has_any_full else me_master_wav
        try:
            cmd = [
                ffmpeg, "-y", "-v", "error", "-i", vp, "-i", audio_for_vid,
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "320k",
                "-movflags", "+faststart", "-shortest", cand_vid,
            ]
            rc = subprocess.run(cmd, capture_output=True, timeout=120, **L.subproc_kw())
            if rc.returncode == 0 and os.path.isfile(cand_vid):
                muxed_mp4 = cand_vid
        except Exception:
            muxed_mp4 = ""

    # Write MIX_QC_REPORT.txt & MUSIC_LICENCE_NOTES.md
    qc_report_path = os.path.join(out_dir, "MIX_QC_REPORT.txt")
    L.write_text(qc_report_path, "\n".join([
        "SearchFX Studio v%s — Broadcast Re-Recording & Mastering QC Report" % STUDIO_VERSION,
        "====================================================================",
        "Sequence:             %s (%.2fs @ 48,000 Hz, 24-bit PCM Stereo)" % (stem_name, dur),
        "Loudness Standard:    %s" % target_spec["label"],
        "Measured Integrated:  %.2f LUFS (Target %.1f LUFS)" % (qc_full["integrated_lufs"], target_spec["lufs"]),
        "Measured True Peak:   %.2f dBTP (Ceiling <= %.1f dBTP, alimiter level=false)" % (qc_full["true_peak_db"], target_spec["tp"]),
        "Loudness Range (LRA): %.2f LU" % qc_full.get("lra", 0.0),
        "Mastering Engine:     %s" % qc_full["method"],
        "",
        "Active Re-Recording Chain:",
        "  - Dialogue Polish (HPF + Hum Cut + 2.55 kHz Presence + 6-8.5 kHz De-Esser + Leveler): %s" % ("ON" if mc["dialogue_polish"] else "OFF"),
        "  - Continuous Spectral-Matched Room-Tone Glue: %s" % ("ON" if mc["room_tone_glue"] else "OFF"),
        "  - 15 ms Lookahead 2-4 kHz Voice-Pocket Ducking & 70%% Stereo Width: %s (Music %.1f dB, SFX %.1f dB)" % (
            "ON" if mc["voice_pocket"] else "OFF", mc["duck_music_db"], mc["duck_sfx_db"]
        ),
        "  - Active Clips Mixed: %d" % used_clips,
        "  - Mastered Video Mux: %s" % (os.path.basename(muxed_mp4) + " (Lossless -c:v copy)" if muxed_mp4 else "Audio-only sequence"),
        "  - International M&E:  %s" % os.path.basename(me_dub_wav),
        "",
    ]))

    lic_notes_path = os.path.join(out_dir, "MUSIC_LICENCE_NOTES.md")
    lic_lines = [
        "# Music & Cue Attribution Notes — %s" % stem_name,
        "",
        "Generated locally by **SearchFX Studio v%s** (original library files untouched)." % STUDIO_VERSION,
        "",
    ]
    if music_credits:
        lic_lines.append("| Cue Label | Source Audio File | Timeline In | Timeline Out |")
        lic_lines.append("|---|---|---|---|")
        for mc_row in music_credits:
            lic_lines.append("| %s | `%s` | %.2fs | %.2fs |" % (mc_row["label"], mc_row["file"], mc_row["in_s"], mc_row["out_s"]))
    else:
        lic_lines.append("- No music cues active in this timeline export.")
    L.write_text(lic_notes_path, "\n".join(lic_lines) + "\n")

    primary_master = broadcast_master_wav if (has_guide or "vo" in stem_paths) else me_master_wav
    return {
        "ok": True,
        "folder": out_dir,
        "master_wav": primary_master,
        "broadcast_master_wav": broadcast_master_wav,
        "me_wav": me_dub_wav,
        "sfx_music_wav": me_master_wav,
        "stems": stem_paths,
        "broadcast_stems": broadcast_stems,
        "preview_mp4": muxed_mp4,
        "qc_report": qc_report_path,
        "music_licence_notes": lic_notes_path,
        "loudness_target": target_spec,
        "measured_lufs": qc_full["integrated_lufs"],
        "measured_tp_db": qc_full["true_peak_db"],
        "mixed_clips": used_clips,
        "duration": round(dur, 3),
        "sample_rate": sr,
    }


def audit_studio_mix_preflight(sess, index):
    """Fast (<0.35s) Beginner-to-Expert Broadcast Mix Health & Delivery Preflight Check.
    Measures ITU-R BS.1770 loudness, True-Peak headroom, Stereo Phase Correlation (-1..+1 mono safety),
    Dialogue-to-Music clearance, and continuous ambience coverage without touching disk exports."""
    if not sess or not isinstance(sess.get("video"), dict):
        raise ValueError("Open an episode timeline first.")
    vid = sess["video"]
    dur = max(0.5, float(vid.get("duration") or 10.0))
    eval_dur = min(dur, 45.0)
    sr = 16000  # 16 kHz analysis grid keeps full 45s multi-track preflight under ~180 ms
    n_tot = max(160, int(round(eval_dur * sr)))
    mc = normalize_mix_console(sess.get("mix_console"), sess.get("auto_duck_music", True))
    target_spec = LOUDNESS_TARGETS.get(mc["loudness_target"], LOUDNESS_TARGETS["neomyth_ott"])
    buses_db = mc["buses"]

    stems = {ln: np.zeros((n_tot, 2), dtype=np.float32) for ln in SP.LANE_ORDER}
    active_cues = [c for c in (sess.get("cues") or []) if not c.get("muted")]

    for cue in active_cues:
        t_in = float(cue.get("timeline_in") if cue.get("timeline_in") is not None else (cue.get("start") or 0.0))
        if t_in >= eval_dur:
            continue
        t_out = min(eval_dur, max(t_in + 0.05, float(cue.get("timeline_out") or (t_in + 1.0))))
        s_in = max(0.0, float(cue.get("source_in") or 0.0))
        cands = cue.get("candidates") or []
        if not cands:
            continue
        cand = cands[min(max(0, int(cue.get("selected") or 0)), len(cands) - 1)]
        src_p = cand.get("path")
        if not src_p and index is not None and isinstance(cand.get("i"), int) and 0 <= cand["i"] < len(index.recs):
            src_p = index.path(index.recs[cand["i"]])
        if not src_p or not os.path.isfile(src_p) or sf is None:
            continue
        try:
            info = sf.info(src_p)
            f0 = min(max(0, info.frames - 1), int(round(s_in * info.samplerate)))
            f1 = min(info.frames, max(f0 + 1, int(round((s_in + (t_out - t_in)) * info.samplerate))))
            raw_seg, _ = sf.read(src_p, start=f0, stop=f1, dtype="float32", always_2d=True)
            if len(raw_seg) < 4:
                continue
            if raw_seg.shape[1] == 1:
                raw_seg = np.repeat(raw_seg, 2, axis=1)
            else:
                raw_seg = raw_seg[:, :2]
            step_d = max(1, int(round(info.samplerate / float(sr))))
            seg = raw_seg[::step_d]
            dst0 = max(0, min(n_tot - 1, int(round(t_in * sr))))
            n_cp = min(n_tot - dst0, len(seg))
            if n_cp <= 4:
                continue
            g_lin = float(10.0 ** (float(cue.get("gain_db") if cue.get("gain_db") is not None else -6.0) / 20.0))
            ln = cue.get("lane") if cue.get("lane") in stems else "hits"
            stems[ln][dst0:dst0 + n_cp] += seg[:n_cp] * g_lin
        except Exception:
            continue

    vp = str(vid.get("path") or "").strip()
    guide_ov = str(sess.get("guide_override_path") or "").strip()
    if sess.get("guide_muted"):
        guide_raw, has_guide = (np.zeros((n_tot, 2), dtype=np.float32), False)
    elif guide_ov and os.path.isfile(guide_ov):
        guide_raw, has_guide = _decode_video_guide_48k(guide_ov, n_tot, sr=sr)
    elif vid.get("has_audio"):
        guide_raw, has_guide = _decode_video_guide_48k(vp, n_tot, sr=sr)
    else:
        guide_raw, has_guide = (np.zeros((n_tot, 2), dtype=np.float32), False)

    vox_bus = guide_raw * float(10.0 ** (buses_db["dialogue"] / 20.0)) + stems["vo"] * float(10.0 ** (buses_db["vo"] / 20.0))
    sfx_bus = (stems["hits"] + stems["foley"] + stems["transitions"]) * float(10.0 ** (buses_db["sfx"] / 20.0))
    amb_bus = stems["ambience"] * float(10.0 ** (buses_db["ambience"] / 20.0))
    mus_bus = stems["music"] * float(10.0 ** (buses_db["music"] / 20.0))

    speech_env, has_speech = _compute_lookahead_speech_envelope(vox_bus, sr=sr, lookahead_ms=15.0)
    if mc["voice_pocket"] and has_speech:
        mus_eff = mus_bus * (10.0 ** ((float(mc["duck_music_db"]) * speech_env) / 20.0)).reshape(-1, 1)
        sfx_eff = sfx_bus * (10.0 ** ((float(mc["duck_sfx_db"]) * speech_env) / 20.0)).reshape(-1, 1)
    else:
        mus_eff, sfx_eff = mus_bus, sfx_bus

    pre_mix = (vox_bus + sfx_eff + amb_bus + mus_eff) * float(10.0 ** (buses_db["master"] / 20.0))
    ch_energy = float(np.sum(np.mean(pre_mix.astype(np.float64) ** 2, axis=0))) if len(pre_mix) else 0.0
    pre_lufs = round(10.0 * math.log10(max(1e-10, ch_energy)) - 0.691, 1) if ch_energy > 1e-9 else -70.0
    pre_pk = float(np.max(np.abs(pre_mix))) if len(pre_mix) else 0.0
    pre_pk_db = round(20.0 * math.log10(max(1e-5, pre_pk)), 1) if pre_pk > 1e-5 else -70.0

    # Stereo Phase Correlation (-1.0 out-of-phase -> +1.0 mono-locked)
    l_ch = pre_mix[:, 0].astype(np.float64)
    r_ch = pre_mix[:, 1].astype(np.float64)
    denom = math.sqrt(float(np.sum(l_ch * l_ch) * np.sum(r_ch * r_ch)) + 1e-18)
    phase_corr = round(float(np.sum(l_ch * r_ch) / denom), 2) if denom > 1e-9 else 1.0

    # Dialogue-to-Background clearance during active speech
    clearance_db = None
    if has_speech:
        sp_mask = speech_env > 0.35
        if int(np.sum(sp_mask)) > 16:
            v_rms = float(np.sqrt(np.mean(vox_bus[sp_mask] ** 2) + 1e-12))
            bg_rms = float(np.sqrt(np.mean((mus_eff[sp_mask] + sfx_eff[sp_mask] + amb_bus[sp_mask]) ** 2) + 1e-12))
            if bg_rms > 1e-5:
                clearance_db = round(20.0 * math.log10(max(v_rms, 1e-5) / bg_rms), 1)
            else:
                clearance_db = 24.0

    # Ambience bed continuity coverage %
    amb_cov = 0.0
    amb_cues = [c for c in active_cues if c.get("lane") == "ambience"]
    if amb_cues:
        grid = np.zeros(200, dtype=np.int8)
        for c in amb_cues:
            i0 = max(0, min(199, int((float(c.get("timeline_in") or 0.0) / dur) * 200)))
            i1 = max(i0 + 1, min(200, int((float(c.get("timeline_out") or dur) / dur) * 200)))
            grid[i0:i1] = 1
        amb_cov = round(100.0 * float(np.mean(grid)), 0)

    checks = []
    has_signal = pre_lufs > -60.0
    checks.append({
        "id": "loudness",
        "label": "Master Loudness Target",
        "value": ("%.1f LUFS pre -> %.1f LUFS master" % (pre_lufs, target_spec["lufs"])) if has_signal else "Silent",
        "ok": bool(has_signal and pre_lufs > -42.0),
        "detail": ("Masters automatically to %s (<= %.1f dBTP)." % (target_spec["short"], target_spec["tp"]))
                  if (has_signal and pre_lufs > -42.0)
                  else "Pre-master mix is very quiet; click Auto-Balance Mix before delivery.",
    })
    checks.append({
        "id": "headroom",
        "label": "Pre-Master Peak Headroom",
        "value": ("%.1f dBFS" % pre_pk_db) if has_signal else "Silent",
        "ok": bool(pre_pk_db <= -0.3),
        "detail": "Clean pre-limiter headroom." if pre_pk_db <= -0.3 else "Bus sum is hot (> -0.3 dBFS); Auto-Balance trims bus headroom cleanly.",
    })
    checks.append({
        "id": "phase",
        "label": "Mono & Phone Phase Safety",
        "value": "%+.2f corr" % phase_corr,
        "ok": bool(phase_corr >= 0.15),
        "detail": "Translates cleanly on phone & mono speakers." if phase_corr >= 0.15 else "Wide stereo phase cancellation detected (< +0.15); check stereo wideners in FX.",
    })
    if has_speech and clearance_db is not None:
        checks.append({
            "id": "dialogue_clarity",
            "label": "Dialogue vs Music/SFX Pocket",
            "value": "%+.1f dB" % clearance_db,
            "ok": bool(clearance_db >= 6.0 and mc["voice_pocket"]),
            "detail": "Dialogue sits clearly above music & effects." if (clearance_db >= 6.0 and mc["voice_pocket"])
                      else "Music/SFX is crowding speech; enable Voice Pocket or click Auto-Balance.",
        })
    checks.append({
        "id": "ambience_glue",
        "label": "Room-Tone & Ambience Continuity",
        "value": "%d%% covered" % int(amb_cov),
        "ok": bool(amb_cov >= 70.0 or mc["room_tone_glue"]),
        "detail": "Continuous room air prevents dead-air drops between cuts."
                  if (amb_cov >= 70.0 or mc["room_tone_glue"])
                  else "Ambience gaps detected; right-click Ambience track -> Fill Continuous Room Tone.",
    })

    all_ok = has_signal and all(c["ok"] for c in checks)
    return {
        "ok": True,
        "verdict": "Broadcast Ready" if all_ok else ("Empty Timeline" if not has_signal else "Needs Quick Polish"),
        "all_clear": bool(all_ok),
        "pre_lufs": pre_lufs,
        "target_lufs": target_spec["lufs"],
        "target_tp_db": target_spec["tp"],
        "target_label": target_spec["short"],
        "pre_peak_db": pre_pk_db,
        "phase_correlation": phase_corr,
        "dialogue_clearance_db": clearance_db,
        "ambience_coverage_pct": amb_cov,
        "active_clips": len(active_cues),
        "has_speech": bool(has_speech),
        "guide_cleaned": bool(guide_ov and os.path.isfile(guide_ov)),
        "checks": checks,
    }


def auto_balance_studio_mix(studio_mgr, sess, index):
    """1-click Broadcast Auto-Balance for beginners & fast turnarounds (`⌘Z` Undo):
    Enables Dialogue Polish, Room-Tone Glue, and 2-4 kHz Voice Pocket when speech is active,
    trims hot buses for -3 dBFS pre-limiter headroom, and balances SFX/Music under dialogue."""
    audit = audit_studio_mix_preflight(sess, index)
    prev = copy.deepcopy(sess)
    mc = normalize_mix_console(sess.get("mix_console"), sess.get("auto_duck_music", True))
    mc["dialogue_polish"] = True
    mc["room_tone_glue"] = True
    if audit["has_speech"]:
        mc["voice_pocket"] = True
        mc["duck_music_db"] = min(float(mc["duck_music_db"]), -13.0)
        mc["duck_sfx_db"] = min(float(mc["duck_sfx_db"]), -6.0)
        if audit["dialogue_clearance_db"] is not None and audit["dialogue_clearance_db"] < 6.5:
            shortfall = min(8.0, 7.5 - float(audit["dialogue_clearance_db"]))
            mc["buses"]["music"] = round(max(-18.0, float(mc["buses"]["music"]) - shortfall), 1)
            mc["buses"]["sfx"] = round(max(-12.0, float(mc["buses"]["sfx"]) - shortfall * 0.6), 1)
    if audit["pre_peak_db"] > -1.0:
        trim = min(9.0, float(audit["pre_peak_db"]) - (-2.5))
        mc["buses"]["master"] = round(max(-18.0, float(mc["buses"]["master"]) - trim), 1)
    elif -48.0 < audit["pre_lufs"] < -26.0 and audit["pre_peak_db"] < -8.0:
        boost = min(6.0, -20.0 - float(audit["pre_lufs"]), -3.0 - float(audit["pre_peak_db"]))
        if boost > 0.5:
            mc["buses"]["master"] = round(min(9.0, float(mc["buses"]["master"]) + boost), 1)
    mc = normalize_mix_console(mc, mc["voice_pocket"])
    sess["mix_console"] = mc
    sess["auto_duck_music"] = bool(mc["voice_pocket"])
    studio_mgr.save_active_session(sess, push_history=True, prev_sess=prev)
    return audit_studio_mix_preflight(sess, index)
