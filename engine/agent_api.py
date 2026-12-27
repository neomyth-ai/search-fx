#!/usr/bin/env python3
"""Token-efficient AI Agentic sound-search, FX-pull, and Studio post-production helpers.

Shared by:
  - `GET/POST /api/agent` inside `engine/server.py` (~4 ms in-memory fast path)
  - `engine/sfx.py` (`--compact` / `--agent`, `schema`, `pull`, `studio`)
  - `engine/mcp_server.py` (`Search FX --sfx-run mcp` STDIO MCP server)
"""

import json
import os
import re
import shutil
import urllib.error
import urllib.request

import fx_dsp as FX
import sfxlib as L
import spotter as SP
import studio as ST


def discover_live_daemon():
    """Return `(base_url, token)` if a local Search FX daemon is running and reachable, else `(None, None)`."""
    try:
        import appdata as A
        rt_path = os.path.join(A.data_dir(), "runtime_server.json")
    except Exception:
        rt_path = ""
    env_rt = os.environ.get("SFX_RUNTIME_JSON") or ""
    if env_rt:
        rt_path = env_rt
    if not rt_path or not os.path.isfile(rt_path):
        return None, None
    try:
        with open(rt_path, "r", encoding="utf-8") as f:
            info = json.load(f)
        url = str(info.get("url") or "").rstrip("/")
        tok = str(info.get("token") or "").strip()
        pid = int(info.get("pid") or 0)
        if not url.startswith("http://127.0.0.1:") or not tok:
            return None, None
        if pid > 0:
            try:
                os.kill(pid, 0)
            except OSError:
                return None, None
        return url, tok
    except Exception:
        return None, None


def call_live_daemon(payload, timeout=30.0):
    """POST `payload` to the running Search FX daemon's `/api/agent` endpoint. Returns dict or None if offline."""
    url, tok = discover_live_daemon()
    if not url:
        return None
    req = urllib.request.Request(
        url + "/api/agent",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-SFX": "1", "X-SFX-Token": tok},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read() or b"{}")
            if isinstance(body, dict):
                return body
        except Exception:
            pass
        return None
    except Exception:
        return None


def compact_hit(index, h, path_str, peaks_fn=None, compute_peak_offset=False):
    """Token-lean (~85% smaller) sound record with exact `peak_offset_s` transient timestamp for frame-accurate edits."""
    rec_i = int(h["i"])
    r = index.recs[rec_i]
    dur_s = round(float(r.get("dur") or 0.0), 3)
    peak_off = 0.0
    if compute_peak_offset and dur_s > 0.05:
        try:
            pks = peaks_fn(index, r) if peaks_fn else L.waveform_peaks(path_str)
            if pks:
                idx_max = max(range(len(pks)), key=lambda k: pks[k])
                peak_off = round((idx_max + 0.5) / max(1, len(pks)) * dur_s, 3)
        except Exception:
            peak_off = 0.0
    score = h.get("score")
    if score is None:
        score = max(float(h.get("sound") or 0.0), float(h.get("label") or 0.0), float(h.get("kw") or 0.0) * 0.18)
    row = {
        "i": rec_i,
        "name": r.get("name") or os.path.splitext(os.path.basename(path_str))[0],
        "path": path_str,
        "dur": dur_s,
        "ch": int(r.get("ch") or 2),
        "peak_db": round(float(r.get("peak_db") or -6.0), 1),
        "peak_offset_s": peak_off,
        "kind": r.get("kind") or "one-shot",
        "type": r.get("type") or "sfx",
        "score": round(float(score or 0.0), 3),
    }
    heard = (r.get("mus") if r.get("type") == "music" else r.get("heard")) or []
    if heard:
        row["heard"] = list(heard[:3])
    return row


def build_schema(index=None, studio_snap=None, sess=None, daemon_live=False):
    """Self-describing ~350-token capability manifest for AI coding, sound-design, and video-editing agents."""
    st = index.stats() if index is not None else {"files": 0, "semantic": False, "with_audio": 0}
    act_proj = None
    act_ep = None
    if isinstance(studio_snap, dict):
        pid = studio_snap.get("active_project_id")
        eid = studio_snap.get("active_episode_id")
        act_proj = next((p for p in (studio_snap.get("projects") or []) if p.get("id") == pid), None)
        if act_proj:
            act_ep = next((e for e in (act_proj.get("episodes") or []) if e.get("id") == eid), None)
    vid = ((sess or {}).get("video") or {}) if isinstance(sess, dict) else {}
    return {
        "ok": True,
        "engine": "Search FX & SearchFX Studio",
        "version": ST.STUDIO_VERSION,
        "daemon_live": bool(daemon_live),
        "library": {
            "sounds": int(st.get("files") or 0),
            "semantic_clap": bool(st.get("semantic")),
            "listened": int(st.get("with_audio") or 0),
            "kinds": st.get("kinds") or {},
        },
        "active_studio": {
            "project": (act_proj or {}).get("name") or "",
            "episode": (act_ep or {}).get("name") or vid.get("stem") or "",
            "video": vid.get("path") or (act_ep or {}).get("video_path") or "",
            "duration_s": round(float(vid.get("duration") or (act_ep or {}).get("duration") or 0.0), 3),
            "fps": float(vid.get("fps") or (act_ep or {}).get("fps") or 24.0),
            "cues": len((sess or {}).get("cues") or []),
        },
        "fx_presets": [p["id"] for p in FX.STORY_FX_PRESETS],
        "reverb_spaces": list(FX.REVERB_SPACES.keys()),
        "worldizers": list(FX.WORLDIZER_MODES.keys()),
        "loudness_targets": {k: v["lufs"] for k, v in ST.LOUDNESS_TARGETS.items()},
        "actions": [
            "schema", "search", "layers", "similar", "pull",
            "studio_cues", "studio_spot", "studio_edit", "studio_deliver",
        ],
    }


def compact_studio_cues(sess, studio_snap=None):
    """Token-lean representation of a Studio timeline (~85% smaller than raw spot_session.json)."""
    if not isinstance(sess, dict) or not sess.get("video"):
        return {"ok": True, "has_session": False, "cues": []}
    vid = sess.get("video") or {}
    cues_out = []
    for c in (sess.get("cues") or []):
        cands = c.get("candidates") or []
        sel = min(max(0, int(c.get("selected") or 0)), max(0, len(cands) - 1))
        cand = cands[sel] if cands else {}
        fx_labels = FX.active_fx_modules(c.get("fx")) if isinstance(c.get("fx"), dict) else []
        row = {
            "id": c.get("id"),
            "shot": int(c.get("shot") or 1),
            "lane": c.get("lane") or "hits",
            "in_s": round(float(c.get("timeline_in") if c.get("timeline_in") is not None else (c.get("start") or 0.0)), 3),
            "out_s": round(float(c.get("timeline_out") if c.get("timeline_out") is not None else (c.get("end") or 0.0)), 3),
            "hit_s": round(float((c.get("hit") or c.get("time") or 0.0) + float(c.get("nudge_sec") or 0.0)), 3),
            "label": c.get("label") or "",
            "file": cand.get("name") or "",
            "gain_db": round(float(c.get("gain_db") if c.get("gain_db") is not None else -6.0), 1),
            "alt": "%d/%d" % (sel + 1, len(cands)) if cands else "0/0",
        }
        if c.get("muted"):
            row["muted"] = True
        if fx_labels:
            row["fx"] = fx_labels
        cues_out.append(row)
    return {
        "ok": True,
        "has_session": True,
        "video": vid.get("name") or "Audio Timeline",
        "video_path": vid.get("path") or "",
        "duration_s": round(float(vid.get("duration") or 0.0), 3),
        "fps": float(vid.get("fps") or 24.0),
        "cue_count": len(cues_out),
        "cues": cues_out,
    }


def pull_sound_with_fx(
    index,
    dest_dir,
    query="",
    rec_idx=None,
    filters=None,
    out_name="",
    start_s=None,
    end_s=None,
    semitones=0.0,
    gain_db=0.0,
    preset="",
    fx_patch=None,
    peaks_fn=None,
):
    """Search or pick a sound, optionally trim / pitch / render 8-module Story FX, and stage into `dest_dir`
    without ever modifying original library files."""
    if index is None or len(index.recs) == 0:
        raise ValueError("Sound library index is empty or still loading.")
    if rec_idx is not None:
        idx = int(rec_idx)
        if idx < 0 or idx >= len(index.recs):
            raise ValueError("Sound index %d out of range (0..%d)." % (idx, len(index.recs) - 1))
        hit = {"i": idx, "score": 1.0}
    else:
        q = str(query or "").strip()
        if not q:
            raise ValueError("Provide a sound query or record index `i`.")
        hits = index.search(q, 5, filters or {}, explain=True)
        if not hits:
            raise ValueError("No sounds matched %r." % q)
        hit = hits[0]
        idx = int(hit["i"])

    rec = index.recs[idx]
    src_path = index.path(rec)
    if not os.path.isfile(src_path):
        raise ValueError("Source audio file is offline: %s" % src_path)

    dest_dir = os.path.abspath(os.path.expanduser(str(dest_dir or "").strip()))
    if not dest_dir:
        raise ValueError("dest_dir is required.")
    os.makedirs(dest_dir, exist_ok=True)

    fx_chain = None
    if preset and preset != "clean":
        fx_chain = FX.preset_fx_chain(preset)
    if isinstance(fx_patch, dict) and fx_patch:
        base = fx_chain if fx_chain is not None else dict(FX.DEFAULT_FX_CHAIN, enabled=True)
        base.update(fx_patch)
        fx_chain = FX.normalize_fx_chain(base)
    if fx_chain is not None and abs(float(semitones or 0.0)) >= 0.05:
        fx_chain["pitch_st"] = float(semitones)
        fx_chain = FX.normalize_fx_chain(fx_chain)

    has_fx = bool(fx_chain and FX.has_active_fx(fx_chain))
    has_trim = (start_s is not None) or (end_s is not None)
    has_gain = abs(float(gain_db or 0.0)) >= 0.1
    has_pitch = abs(float(semitones or 0.0)) >= 0.05

    safe_stem = re.sub(r"[^\w\-\.]+", "_", str(out_name or rec.get("name") or "SFX_Pull")).strip("_")
    if safe_stem.lower().endswith((".wav", ".mp3", ".aiff", ".flac")):
        safe_stem = os.path.splitext(safe_stem)[0]

    if has_fx or has_gain:
        full_dur = float(rec.get("dur") or 2.0)
        s0 = max(0.0, float(start_s or 0.0))
        s1 = min(full_dur, float(end_s)) if end_s is not None else full_dur
        clip_dur = max(0.08, s1 - s0)
        out_path = os.path.join(dest_dir, "%s.wav" % safe_stem)
        cue_stub = {
            "fade_in": 0.015 if has_trim else 0.005,
            "fade_out": 0.03 if has_trim else 0.01,
            "fx": fx_chain or dict(FX.DEFAULT_FX_CHAIN, enabled=False),
            "vol_points": [{"t": 0.5, "db": float(gain_db)}] if has_gain else [],
        }
        info = FX.render_cue_wet_wav(
            src_path=src_path,
            s_in=s0,
            dur_s=clip_dur,
            cue=cue_stub,
            out_wav=out_path,
            sr=48000,
        )
        if not info:
            raise RuntimeError("Failed to render Wet-FX WAV for %s" % src_path)
        final_path = info["path"]
        final_dur = round(float(info["dur"]), 3)
        fx_tags = list(info.get("fx_modules") or [])
        if has_gain:
            fx_tags.append("Gain %+.1fdB" % float(gain_db))
    elif has_trim or has_pitch:
        clip = L.render_subclip(rec, src_path, dest_dir, start_s=start_s, end_s=end_s, semitones=float(semitones or 0.0))
        final_path = clip["path"]
        if out_name:
            want_p = os.path.join(dest_dir, "%s.wav" % safe_stem)
            if os.path.abspath(final_path) != os.path.abspath(want_p):
                shutil.move(final_path, want_p)
                final_path = want_p
        final_dur = round(float(clip.get("dur") or 0.0), 3)
        fx_tags = ["Pitch %+.1fst" % float(semitones)] if has_pitch else ["Trimmed"]
    else:
        ext = os.path.splitext(src_path)[1] or ".wav"
        final_path = os.path.join(dest_dir, "%s%s" % (safe_stem, ext))
        if os.path.abspath(src_path) == os.path.abspath(final_path):
            raise ValueError("Destination matches original library file — refusing to overwrite original.")
        shutil.copy2(src_path, final_path)
        final_dur = round(float(rec.get("dur") or 0.0), 3)
        fx_tags = []

    row = compact_hit(index, hit, final_path, peaks_fn=peaks_fn, compute_peak_offset=True)
    row["source_path"] = src_path
    row["dur"] = final_dur
    row["fx_applied"] = fx_tags
    row["ok"] = True
    return row
