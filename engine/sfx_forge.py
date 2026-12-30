"""Search FX AI Sound Creation Suite (v2.5.0):
1. Option D — Hybrid 48 kHz Sound Forger (`0 MB` download, `<0.25s`, layers Attack + Body + Tail from user's real library)
2. Option A — Local Offline AI Sound Generator (`Stable Audio 3.0 Small SFX` 4-bit ONNX, `~683 MB`, isolated E-core worker -> `0 MB` idle RAM)
3. Option C — Optional Cloud Studio SFX (`Bring-Your-Own-Key` ElevenLabs Sound Effects v2 -> `48 kHz 24-bit WAV`)

Never modifies, moves, or renames any existing user sound files. Newly saved sounds are stored in a dedicated
`Generated SFX` folder and can be auditioned, copied as `.wav`, saved to the library, or dropped directly onto
any SearchFX Studio timeline track.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

import numpy as np

try:
    import soundfile as sf
except Exception:  # pragma: no cover
    sf = None

import fx_dsp as FX
import sfxlib as L

TARGET_SR = 48000
SA3_SR = 44100

SFX_ONNX_BASE = "https://huggingface.co/phanlipo/stable-audio-3-small-sfx-onnx/resolve/main"
SHARED_ONNX_BASE = "https://huggingface.co/lsb/stable-audio-3-small-music-onnx/resolve/main"

# (rel_path, base_url, approx_bytes, required_for_download)
SFXGEN_MANIFEST = (
    ("tokenizer/tokenizer.json", SHARED_ONNX_BASE, 34_360_000, True),
    ("onnx/number_conditioner.onnx", SFX_ONNX_BASE, 798_844, True),
    ("onnx/text_encoder_q4.onnx", SFX_ONNX_BASE, 3_019_351, True),
    ("onnx/text_encoder_q4_chunk_0.data", SHARED_ONNX_BASE, 98_304_000, True),
    ("onnx/text_encoder_q4_chunk_1.data", SHARED_ONNX_BASE, 99_418_112, True),
    ("onnx/text_encoder_q4_chunk_2.data", SHARED_ONNX_BASE, 14_811_136, True),
    ("onnx/dit_q4.onnx", SFX_ONNX_BASE, 5_929_366, True),
    ("onnx/dit_q4_chunk_0.data", SFX_ONNX_BASE, 96_468_992, True),
    ("onnx/dit_q4_chunk_1.data", SFX_ONNX_BASE, 99_614_720, True),
    ("onnx/dit_q4_chunk_2.data", SFX_ONNX_BASE, 99_614_720, True),
    ("onnx/dit_q4_chunk_3.data", SFX_ONNX_BASE, 84_451_328, True),
    ("onnx/decoder_q4.onnx", SHARED_ONNX_BASE, 1_653_261, True),
    ("onnx/decoder_q4_chunk_0.data", SHARED_ONNX_BASE, 44_894_208, True),
    ("LICENSE.md", SFX_ONNX_BASE, 12_000, False),
    ("LICENSE_GEMMA.md", SFX_ONNX_BASE, 10_000, False),
    ("NOTICE", SFX_ONNX_BASE, 1_200, False),
)

SFXGEN_CORE_GRAPHS = (
    "tokenizer/tokenizer.json",
    "onnx/number_conditioner.onnx",
    "onnx/text_encoder_q4.onnx",
    "onnx/dit_q4.onnx",
    "onnx/decoder_q4.onnx",
)
SFXGEN_ALL_REQUIRED = tuple(r[0] for r in SFXGEN_MANIFEST if r[3])
SFXGEN_TOTAL_MB = round(sum(r[2] for r in SFXGEN_MANIFEST) / 1e6)


def sfxgen_model_dir(data_root=None):
    if os.environ.get("SFX_GEN_MODELS"):
        return os.environ["SFX_GEN_MODELS"]
    if data_root:
        return os.path.join(data_root, "models", "sfxgen")
    import appdata as A
    return os.path.join(A.data_dir(), "models", "sfxgen")


def sfxgen_ready(mdir=None, require_chunks=False):
    d = mdir or sfxgen_model_dir()
    must = SFXGEN_ALL_REQUIRED if require_chunks else SFXGEN_CORE_GRAPHS
    for rel in must:
        p = os.path.join(d, *rel.split("/"))
        if not os.path.isfile(p) or os.path.getsize(p) <= 0:
            return False
    # If external chunk marker exists (real quantized graphs >1 MB), ensure all chunk files exist too
    dit_p = os.path.join(d, "onnx", "dit_q4.onnx")
    if os.path.getsize(dit_p) > 500_000:
        for rel in SFXGEN_ALL_REQUIRED:
            p = os.path.join(d, *rel.split("/"))
            if not os.path.isfile(p) or os.path.getsize(p) <= 0:
                return False
    return True


def find_sfxgen_in(folder):
    """Locate a valid Stable Audio 3 Small SFX ONNX folder chosen by the user."""
    if not folder:
        raise ValueError("Choose a folder holding the offline SFX generator model files.")
    root = os.path.realpath(os.path.abspath(os.path.expanduser(str(folder).strip())))
    if not os.path.isdir(root):
        raise ValueError("That folder does not exist: %s" % folder)
    for cand in (root, os.path.join(root, "sfxgen"), os.path.join(root, "models", "sfxgen")):
        if os.path.isdir(cand) and sfxgen_ready(cand):
            return cand
    raise ValueError(
        "That folder doesn't hold the Search FX offline SFX generator ONNX files "
        "(expected tokenizer/tokenizer.json and onnx/dit_q4.onnx)."
    )


def staging_dir(data_root):
    d = os.path.join(data_root, "Generated_Staging")
    os.makedirs(d, exist_ok=True)
    return d


def generated_library_dir(data_root):
    d = os.path.join(data_root, "Generated SFX")
    os.makedirs(d, exist_ok=True)
    return d


VALID_SOUND_SOURCES = ("smart", "library", "create_forge", "create_ai")
ENGINE_BADGES = {
    "forge": "Forged",
    "local_ai": "Local AI",
    "cloud_byok": "Cloud",
}


def persist_take_to_generated_library(take, data_root, custom_title=""):
    """Copy a staged 48 kHz 24-bit WAV take into `<data_root>/Generated SFX/<Category>/` permanently."""
    if take.get("saved_path") and os.path.isfile(take["saved_path"]):
        return take["saved_path"]
    gen_root = generated_library_dir(data_root)
    cat_dir = os.path.join(gen_root, take.get("category") or "Impacts & Designed SFX")
    os.makedirs(cat_dir, exist_ok=True)
    base_slug = _clean_slug(custom_title or take.get("title") or "Custom_SFX")
    dest_p = os.path.join(cat_dir, "%s.wav" % base_slug)
    n_try = 2
    while os.path.exists(dest_p):
        dest_p = os.path.join(cat_dir, "%s_%02d.wav" % (base_slug, n_try))
        n_try += 1
    shutil.copy2(take["path"], dest_p)
    take["saved_path"] = dest_p
    return dest_p


def take_to_spot_candidate(take, saved_path):
    """Build a SearchFX Studio timeline candidate entry from a created 48 kHz WAV take."""
    eng = str(take.get("engine") or "forge")
    return {
        "name": os.path.splitext(os.path.basename(saved_path))[0],
        "path": saved_path,
        "dur": float(take.get("dur") or 2.0),
        "sr": int(take.get("sr") or TARGET_SR),
        "ch": int(take.get("ch") or 2),
        "ext": "wav",
        "kind": "sfx",
        "direct_vo": True,
        "peak_ready": True,
        "peak_offset": float(take.get("peak_offset") or 0.0),
        "peaks": list(take.get("peaks") or []),
        "score": 1.0,
        "created_by": eng,
        "created_badge": ENGINE_BADGES.get(eng, "Created"),
    }


def _clean_slug(text, fallback="Custom_SFX"):
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", str(text or "").strip()).strip("_")
    return (cleaned[:44] or fallback)


def _infer_lane_and_category(prompt, duration_s):
    low = str(prompt or "").lower()
    if any(k in low for k in ("riser", "whoosh", "swish", "sweep", "transition", "stinger", "reverse")):
        return "transitions", "Transitions & Risers"
    if duration_s >= 6.5 or any(k in low for k in ("ambience", "room tone", "atmosphere", "wind", "rain", "crowd", "drone", "forest", "temple air")):
        return "ambience", "Ambiences & Textures"
    if any(k in low for k in ("footstep", "cloth", "rustle", "creak", "breath", "pour", "keys", "walk", "leather", "chain")):
        return "foley", "Foley & Props"
    return "hits", "Impacts & Designed SFX"


def _resample_stereo(pcm, in_sr, out_sr=TARGET_SR):
    arr = np.asarray(pcm, dtype=np.float64)
    if arr.ndim == 1:
        arr = np.column_stack([arr, arr])
    elif arr.shape[1] == 1:
        arr = np.repeat(arr, 2, axis=1)
    elif arr.shape[1] > 2:
        arr = arr[:, :2]
    if int(in_sr) == int(out_sr) or len(arr) < 4:
        return arr
    out_n = max(2, int(round(len(arr) * (float(out_sr) / float(in_sr)))))
    x_old = np.linspace(0.0, 1.0, len(arr), dtype=np.float64)
    x_new = np.linspace(0.0, 1.0, out_n, dtype=np.float64)
    ch0 = np.interp(x_new, x_old, arr[:, 0])
    ch1 = np.interp(x_new, x_old, arr[:, 1])
    return np.column_stack([ch0, ch1])


def _master_and_analyze_pcm(pcm_48k, fade_in_s=0.006, fade_out_s=0.075, target_peak_db=-1.5):
    """Apply click-free micro-fades, DC removal, peak normalization (-1.5 dBFS), 64-bar waveform peaks,
    and transient peak_offset detection (in seconds)."""
    arr = np.asarray(pcm_48k, dtype=np.float64).copy()
    if arr.ndim == 1:
        arr = np.column_stack([arr, arr])
    if len(arr) == 0:
        arr = np.zeros((int(TARGET_SR * 0.5), 2), dtype=np.float64)
    arr -= np.mean(arr, axis=0, keepdims=True)

    fi = min(len(arr) // 3, max(1, int(round(fade_in_s * TARGET_SR))))
    fo = min(len(arr) // 2, max(1, int(round(fade_out_s * TARGET_SR))))
    if fi > 1:
        arr[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float64)[:, None]
    if fo > 1:
        arr[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float64)[:, None]

    pk = float(np.max(np.abs(arr)))
    ceiling = 10.0 ** (float(target_peak_db) / 20.0)
    if pk > 1e-5:
        arr *= (ceiling / pk)
    arr = np.clip(arr, -0.98, 0.98)

    mono = np.max(np.abs(arr), axis=1)
    # 64-bar visual waveform peaks
    n_bars = 64
    chunks = np.array_split(mono, min(n_bars, max(1, len(mono))))
    raw_bars = [float(np.max(c)) if len(c) else 0.0 for c in chunks]
    mx_b = max(raw_bars) if raw_bars else 1.0
    if mx_b <= 1e-6:
        mx_b = 1.0
    while len(raw_bars) < n_bars:
        raw_bars.append(0.0)
    peaks = [round(v / mx_b, 3) for v in raw_bars[:n_bars]]

    # Transient peak offset in 20 ms RMS frames
    hop = max(1, int(0.02 * TARGET_SR))
    n_fr = max(1, len(mono) // hop)
    rms = np.array([float(np.sqrt(np.mean(mono[i * hop:(i + 1) * hop] ** 2) + 1e-12)) for i in range(n_fr)])
    peak_idx = int(np.argmax(rms)) if len(rms) else 0
    peak_offset = round((peak_idx * hop) / float(TARGET_SR), 4)
    return arr, peaks, peak_offset


def _write_staged_take(pcm_48k, prompt, duration_s, engine_id, engine_label, recipe, out_dir, idx=0,
                       fade_in_s=None, fade_out_s=None):
    fi_use = float(fade_in_s) if fade_in_s is not None else (0.08 if duration_s >= 6.0 else 0.005)
    fo_use = float(fade_out_s) if fade_out_s is not None else (0.24 if duration_s >= 6.0 else 0.075)
    arr, peaks, peak_offset = _master_and_analyze_pcm(
        pcm_48k,
        fade_in_s=fi_use,
        fade_out_s=fo_use,
    )
    take_id = "gen_" + uuid.uuid4().hex[:10]
    slug = _clean_slug(prompt)
    fname = "%s__%s_%d_%s.wav" % (slug, engine_id, idx + 1, take_id[-4:])
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, fname)
    if sf is not None:
        sf.write(out_path, arr.astype(np.float32), TARGET_SR, subtype="PCM_24")
    else:  # pragma: no cover
        import wave
        pcm16 = np.clip(arr * 32767.0, -32768, 32767).astype(np.int16)
        with wave.open(out_path, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_SR)
            wf.writeframes(pcm16.tobytes())
    lane, category = _infer_lane_and_category(prompt, len(arr) / float(TARGET_SR))
    pretty_title = str(prompt or "Custom Sound Effect").strip()
    if len(pretty_title) > 54:
        pretty_title = pretty_title[:51].rstrip() + "…"
    return {
        "id": take_id,
        "name": "%s (%s #%d)" % (pretty_title, engine_label, idx + 1),
        "title": pretty_title,
        "prompt": str(prompt or "").strip(),
        "engine": engine_id,
        "engine_label": engine_label,
        "recipe": recipe,
        "path": out_path,
        "filename": fname,
        "dur": round(len(arr) / float(TARGET_SR), 2),
        "sr": TARGET_SR,
        "ch": 2,
        "bits": 24,
        "peaks": peaks,
        "peak_offset": peak_offset,
        "lane": lane,
        "category": category,
        "saved_path": "",
        "created_at": time.time(),
    }


# ================================================================== Engine 1 (Option D): Hybrid 48 kHz Sound Forger
def _read_layer_window(src_path, target_dur_s):
    """Read up to target_dur_s + 2.5s around the strongest transient in src_path without modifying src_path."""
    if sf is not None:
        info = sf.info(src_path)
        sr = int(info.samplerate or TARGET_SR)
        total_frames = int(info.frames or 0)
        max_read = min(total_frames, int(round((target_dur_s + 4.0) * sr)))
        data, _ = sf.read(src_path, frames=max_read, dtype="float32", always_2d=True)
    else:  # pragma: no cover
        import wave
        with wave.open(src_path, "rb") as wf:
            sr = wf.getframerate()
            ch = wf.getnchannels()
            raw = wf.readframes(int((target_dur_s + 4.0) * sr))
            arr16 = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            data = arr16.reshape(-1, ch) if ch > 1 else arr16[:, None]
    st48 = _resample_stereo(data, sr, TARGET_SR)
    # Find transient peak in st48
    mono = np.max(np.abs(st48), axis=1)
    hop = max(1, int(0.015 * TARGET_SR))
    n_fr = max(1, len(mono) // hop)
    rms = np.array([float(np.mean(mono[i * hop:(i + 1) * hop] ** 2)) for i in range(n_fr)])
    pk_sample = int(np.argmax(rms)) * hop
    pre = min(pk_sample, int(0.18 * TARGET_SR))
    start = max(0, pk_sample - pre)
    end = min(len(st48), start + int(round((target_dur_s + 0.6) * TARGET_SR)))
    sliced = st48[start:end]
    local_pk = pk_sample - start
    return sliced, local_pk


def forge_hybrid_sfx(index, prompt, duration_s=4.0, variations=3, out_dir="", layer_queries=None, exclude_terms=None, progress=None):
    """Layer Attack + Body + Tail from 2-3 real library recordings aligned on their transient peaks
    and sculpted through 48 kHz studio DSP to forge brand-new commercial-safe sound effects in <0.25s."""
    if index is None or not getattr(index, "recs", None):
        raise ValueError("Add at least one sound library folder first (or switch to Local AI / Cloud Studio).")
    p_clean = str(prompt or "").strip()
    if not p_clean:
        raise ValueError("Describe the sound effect you want to create.")
    dur_s = max(0.6, min(15.0, float(duration_s or 4.0)))
    n_vars = max(1, min(3, int(variations or 3)))
    lane_kind, _ = _infer_lane_and_category(p_clean, dur_s)
    is_bed = (lane_kind == "ambience")
    excl_set = {str(t).lower() for t in (exclude_terms or ()) if t}

    if progress:
        progress("search", 1, 4)

    # Search 3 complementary sub-queries across SFX records (Conductor-supplied Attack/Body/Tail or auto-derived)
    if isinstance(layer_queries, (list, tuple)) and len(layer_queries) >= 3 and all(str(x or "").strip() for x in layer_queries[:3]):
        q_attack = str(layer_queries[0]).strip()
        q_body = str(layer_queries[1]).strip()
        q_tail = str(layer_queries[2]).strip()
    else:
        q_attack = p_clean if is_bed else (p_clean + " sharp impact attack close")
        q_body = (p_clean + " deep atmosphere texture") if is_bed else (p_clean + " heavy body weight punch")
        q_tail = (p_clean + " air room wind resonance") if is_bed else (p_clean + " resonance tail debris decay")

    def _valid_pool(q_str):
        out_p = []
        for hit in index.search(q_str, k=18, filters={"mode": "sfx"}):
            r_idx = hit.get("i") if isinstance(hit, dict) else None
            if r_idx is None or not (0 <= r_idx < len(index.recs)):
                continue
            rec = index.recs[r_idx]
            if excl_set:
                hay = ("%s %s %s" % (rec.get("name") or "", rec.get("rel") or "", " ".join(rec.get("tags") or []))).lower()
                if any(b in hay for b in excl_set):
                    continue
            rp = index.path(rec)
            if rp and os.path.isfile(rp):
                out_p.append((rec, rp))
        return out_p

    list_a = _valid_pool(q_attack)
    list_b = _valid_pool(q_body)
    list_c = _valid_pool(q_tail)

    # Interleave Attack, Body, and Tail pools in round-robin triplets so variation picks genuinely layer all 3 ingredients!
    combined = []
    seen_paths = set()
    max_len = max(len(list_a), len(list_b), len(list_c), 0)
    for row_i in range(max_len):
        for lst in (list_a, list_b, list_c):
            if row_i < len(lst):
                rec, rp = lst[row_i]
                if rp not in seen_paths:
                    seen_paths.add(rp)
                    combined.append((rec, rp))
    if not combined:
        # Fallback to any online SFX file in index
        for rec in index.recs[:32]:
            rp = index.path(rec)
            if rp and os.path.isfile(rp) and rp not in seen_paths:
                seen_paths.add(rp)
                combined.append((rec, rp))
                if len(combined) >= 6:
                    break
    if not combined:
        raise ValueError("No readable sound files were found in your connected library folders.")

    if progress:
        progress("layers", 2, 4)

    # Variation recipes (distinct layer triplets + pitch/space/punch character)
    var_profiles = (
        {
            "tag": "Balanced Layer",
            "body_pitch": 0.0,
            "fx": {"enabled": True, "punch_on": not is_bed, "transient_db": 2.0, "sub_bass": 0.16, "tape_drive": 0.12},
            "gains": (0.88, 0.72, 0.48),
        },
        {
            "tag": "Heavy Cinema Weight",
            "body_pitch": -2.5,
            "fx": {"enabled": True, "punch_on": True, "transient_db": 2.8, "sub_bass": 0.34, "tape_drive": 0.22,
                   "rev_on": True, "rev_space": "stone_hall", "rev_mix": 0.16, "rev_decay": 1.8},
            "gains": (0.82, 0.90, 0.56),
        },
        {
            "tag": "Crisp Focused Cut",
            "body_pitch": 1.5,
            "fx": {"enabled": True, "eq_on": True, "eq_low_cut_hz": 95.0, "eq_mid_hz": 2900.0, "eq_mid_db": 2.4,
                   "punch_on": not is_bed, "transient_db": 2.5, "sub_bass": 0.08},
            "gains": (0.95, 0.62, 0.34),
        },
    )

    total_samples = int(round(dur_s * TARGET_SR))
    anchor_pk = int(round((0.28 if is_bed else 0.14) * TARGET_SR))
    takes = []

    for v_idx in range(n_vars):
        prof = var_profiles[v_idx % len(var_profiles)]
        # Rotate through distinct candidates so each variation picks fresh texture combinations when available
        n_c = len(combined)
        picks = [
            combined[(v_idx * 2) % n_c],
            combined[(v_idx * 2 + 1) % n_c],
            combined[(v_idx * 2 + 2) % n_c],
        ]
        mix_buf = np.zeros((total_samples, 2), dtype=np.float64)
        used_names = []

        for l_idx, ((rec, rp), g_lin) in enumerate(zip(picks, prof["gains"])):
            try:
                wav48, l_pk = _read_layer_window(rp, dur_s)
            except Exception:
                continue
            if len(wav48) < 16:
                continue
            if l_idx == 1 and abs(prof["body_pitch"]) > 0.05:
                ratio = 2.0 ** (prof["body_pitch"] / 12.0)
                wav48 = _resample_stereo(wav48, int(round(TARGET_SR * ratio)), TARGET_SR)
                l_pk = int(round(l_pk / ratio))
            if l_idx == 2:
                # Smooth attack swell on tail layer so it blooms behind the transient hit
                sw = min(len(wav48), int(0.09 * TARGET_SR))
                if sw > 4:
                    wav48 = wav48.copy()
                    wav48[:sw] *= np.linspace(0.0, 1.0, sw, dtype=np.float64)[:, None]

            # Micro-stagger peaks (0 ms, +9 ms, +38 ms) to avoid comb-filtering and build stereo width
            stagger = (0, int(0.009 * TARGET_SR), int(0.038 * TARGET_SR))[l_idx]
            if l_idx == 2:
                wav48 = wav48[:, ::-1]  # widen stereo image on tail layer
            dst_start = max(0, anchor_pk + stagger - l_pk)
            src_start = max(0, l_pk - (anchor_pk + stagger))
            avail = min(total_samples - dst_start, len(wav48) - src_start)
            if avail > 16:
                mix_buf[dst_start:dst_start + avail] += wav48[src_start:src_start + avail] * float(g_lin)
                nm = rec.get("name") or os.path.splitext(os.path.basename(rp))[0]
                if nm not in used_names:
                    used_names.append(nm)

        # Apply variation's 48 kHz FX DSP chain
        fx_norm = FX.normalize_fx_chain(prof["fx"])
        sculpted = FX.render_fx_chain_stereo(mix_buf, TARGET_SR, fx_norm, allow_tail=False)
        if len(sculpted) > total_samples:
            sculpted = sculpted[:total_samples]

        recipe_txt = "%s · Layered: %s" % (prof["tag"], " + ".join(used_names[:3]) or "Studio DSP")
        takes.append(_write_staged_take(
            sculpted, p_clean, dur_s,
            engine_id="forge", engine_label="Forged 48k",
            recipe=recipe_txt, out_dir=out_dir, idx=v_idx,
        ))

    if progress:
        progress("done", 4, 4)
    return takes


# ================================================================== Engine 2 (Option A): Offline Stable Audio 3.0 Small SFX ONNX
def generate_local_onnx_sfx(model_dir, prompt, duration_s=4.0, variations=1, seed=-1, steps=8, out_dir="", progress=None):
    """Run Stable Audio 3.0 Small SFX (4-bit ONNX) end-to-end in onnxruntime + tokenizers + numpy.
    Designed to run inside `--sfx-run sfxgen` so all ONNX sessions free back to 0 MB RAM on exit."""
    if not sfxgen_ready(model_dir):
        raise RuntimeError("Local AI SFX model isn't installed yet. Click 'Install Local AI (~683 MB)' first.")

    import onnxruntime as ort
    from tokenizers import Tokenizer

    p_clean = str(prompt or "").strip()
    if not p_clean:
        raise ValueError("Describe the sound effect you want to generate.")
    sa3_prompt = p_clean if p_clean.lower().startswith("tracktype:") else ("TrackType: SFX. " + p_clean)
    dur_s = max(0.8, min(12.0, float(duration_s or 4.0)))
    n_vars = max(1, min(3, int(variations or 1)))
    n_steps = max(4, min(16, int(steps or 8)))

    if progress:
        progress("loading_model", 0, n_steps * n_vars + 2)

    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = max(1, min(6, (os.cpu_count() or 4)))
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    providers = ["CPUExecutionProvider"]

    tok = Tokenizer.from_file(os.path.join(model_dir, "tokenizer", "tokenizer.json"))
    enc = tok.encode(sa3_prompt)
    ids = list(enc.ids[:256])
    mask = [1] * len(ids)
    if len(ids) < 256:
        pad_n = 256 - len(ids)
        ids.extend([0] * pad_n)
        mask.extend([0] * pad_n)
    input_ids = np.array([ids], dtype=np.int64)
    attention_mask = np.array([mask], dtype=np.int64)

    te_sess = ort.InferenceSession(os.path.join(model_dir, "onnx", "text_encoder_q4.onnx"), sess_options=sess_opts, providers=providers)
    text_hidden = te_sess.run(None, {"input_ids": input_ids, "attention_mask": attention_mask})[0].astype(np.float32)
    del te_sess  # immediately free 215 MB text encoder before loading DiT!

    nc_sess = ort.InferenceSession(os.path.join(model_dir, "onnx", "number_conditioner.onnx"), sess_options=sess_opts, providers=providers)
    dur_emb = nc_sess.run(None, {"seconds": np.array([dur_s], dtype=np.float32)})[0].astype(np.float32)
    del nc_sess
    if dur_emb.ndim == 2:
        dur_emb = dur_emb[:, None, :]

    cross_attn_cond = np.concatenate([text_hidden, dur_emb], axis=1).astype(np.float32)
    global_embed = dur_emb[:, 0, :].astype(np.float32)

    # Variable-length latent sizing matching Stability-AI/stable-audio-3
    t_lat = max(4, int(math.ceil((dur_s + 6.0) * SA3_SR / 8192.0)) * 2)
    valid_tokens = min(t_lat, max(2, int(math.ceil((dur_s + 5.0) * SA3_SR / 4096.0))))
    padding_mask = np.zeros((1, t_lat), dtype=bool)
    padding_mask[:, :valid_tokens] = True
    local_add_cond = np.zeros((1, 257, t_lat), dtype=np.float32)

    # LogSNRShift(rate=0, anchor_logsnr=-6.2, logsnr_end=2.0) schedule
    t_lin = np.linspace(1.0, 0.0, n_steps + 1, dtype=np.float64)
    logsnr = 2.0 - t_lin * (2.0 - (-6.2))
    sigmas = 1.0 / (1.0 + np.exp(logsnr))
    sigmas[0] = 1.0
    sigmas[-1] = 0.0

    dit_sess = ort.InferenceSession(os.path.join(model_dir, "onnx", "dit_q4.onnx"), sess_options=sess_opts, providers=providers)
    latents_out = []
    base_seed = int(seed) if (seed is not None and int(seed) >= 0) else (int(time.time() * 1000) & 0x7FFFFFFF)

    for v_idx in range(n_vars):
        rng = np.random.RandomState((base_seed + v_idx * 7919) & 0x7FFFFFFF)
        x = rng.standard_normal((1, 256, t_lat)).astype(np.float32)
        for s_idx in range(n_steps):
            if progress:
                progress("generating", v_idx * n_steps + s_idx + 1, n_steps * n_vars + 2)
            t_curr = float(sigmas[s_idx])
            t_next = float(sigmas[s_idx + 1])
            v_pred = dit_sess.run(None, {
                "x": x,
                "t": np.array([t_curr], dtype=np.float32),
                "cross_attn_cond": cross_attn_cond,
                "global_embed": global_embed,
                "local_add_cond": local_add_cond,
                "padding_mask": padding_mask,
            })[0].astype(np.float32)
            denoised = x - (t_curr * v_pred)
            if t_next > 0.0:
                noise_next = rng.standard_normal(x.shape).astype(np.float32)
                x = ((1.0 - t_next) * denoised + t_next * noise_next).astype(np.float32)
            else:
                x = denoised.astype(np.float32)
        latents_out.append((x, base_seed + v_idx * 7919))

    del dit_sess  # free 385 MB DiT before running SAME-S decoder!

    if progress:
        progress("decoding", n_steps * n_vars + 1, n_steps * n_vars + 2)

    dec_sess = ort.InferenceSession(os.path.join(model_dir, "onnx", "decoder_q4.onnx"), sess_options=sess_opts, providers=providers)
    want_samples_44k = max(256, int(round(dur_s * SA3_SR)))
    takes = []
    for v_idx, (lat_x, used_seed) in enumerate(latents_out):
        dec_audio = dec_sess.run(None, {"latents": lat_x})[0]  # (1, 2, T)
        st_44k = np.asarray(dec_audio[0], dtype=np.float64).T
        if len(st_44k) > want_samples_44k:
            st_44k = st_44k[:want_samples_44k]
        st_48k = _resample_stereo(st_44k, SA3_SR, TARGET_SR)
        takes.append(_write_staged_take(
            st_48k, p_clean, dur_s,
            engine_id="local_ai", engine_label="Local AI",
            recipe="Offline Stable Audio 3 SFX · %d steps · Seed %d" % (n_steps, used_seed),
            out_dir=out_dir, idx=v_idx,
        ))
    del dec_sess

    if progress:
        progress("done", n_steps * n_vars + 2, n_steps * n_vars + 2)
    return takes


def generate_local_onnx_sfx_batch(model_dir, stem_specs, steps=8, seed=-1, out_dir="", progress=None):
    """Single-load batched Offline Stable Audio 3.0 Small SFX generator for full-video spotting.
    Loads Text Encoder once, DiT once, and Decoder once across all deduplicated video stems (~15x less disk I/O,
    <530 MB peak RAM, 0 MB idle RAM once the spotter worker exits)."""
    if not stem_specs:
        return {}
    if not sfxgen_ready(model_dir):
        raise RuntimeError("Offline Local AI SFX model (~683 MB) isn't installed yet.")

    import onnxruntime as ort
    from tokenizers import Tokenizer

    n_steps = max(4, min(16, int(steps or 8)))
    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = max(1, min(6, (os.cpu_count() or 4)))
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    providers = ["CPUExecutionProvider"]

    total_stems = len(stem_specs)
    if progress:
        progress("create_ai", 0, total_stems)

    tok = Tokenizer.from_file(os.path.join(model_dir, "tokenizer", "tokenizer.json"))
    te_sess = ort.InferenceSession(os.path.join(model_dir, "onnx", "text_encoder_q4.onnx"), sess_options=sess_opts, providers=providers)
    nc_sess = ort.InferenceSession(os.path.join(model_dir, "onnx", "number_conditioner.onnx"), sess_options=sess_opts, providers=providers)

    encoded = []
    for sp in stem_specs:
        p_clean = str(sp.get("prompt") or "cinematic sound effect").strip()
        sa3_p = p_clean if p_clean.lower().startswith("tracktype:") else ("TrackType: SFX. " + p_clean)
        dur_s = max(0.8, min(12.0, float(sp.get("duration_s") or 3.5)))
        n_vars = max(1, min(2, int(sp.get("variations") or 1)))
        enc = tok.encode(sa3_p)
        ids = list(enc.ids[:256])
        mask = [1] * len(ids)
        if len(ids) < 256:
            pad_n = 256 - len(ids)
            ids.extend([0] * pad_n)
            mask.extend([0] * pad_n)
        text_hidden = te_sess.run(None, {
            "input_ids": np.array([ids], dtype=np.int64),
            "attention_mask": np.array([mask], dtype=np.int64),
        })[0].astype(np.float32)
        dur_emb = nc_sess.run(None, {"seconds": np.array([dur_s], dtype=np.float32)})[0].astype(np.float32)
        if dur_emb.ndim == 2:
            dur_emb = dur_emb[:, None, :]
        encoded.append({
            "key": sp["key"],
            "prompt": p_clean,
            "dur_s": dur_s,
            "n_vars": n_vars,
            "lane": str(sp.get("lane") or "hits").lower(),
            "hero_climax": bool(sp.get("hero_climax")),
            "style_profile": sp.get("style_profile") if isinstance(sp.get("style_profile"), dict) else None,
            "cross_attn": np.concatenate([text_hidden, dur_emb], axis=1).astype(np.float32),
            "global_embed": dur_emb[:, 0, :].astype(np.float32),
        })

    del te_sess, nc_sess, tok  # free ~250 MB before loading DiT!

    t_lin = np.linspace(1.0, 0.0, n_steps + 1, dtype=np.float64)
    logsnr = 2.0 - t_lin * (2.0 - (-6.2))
    sigmas = 1.0 / (1.0 + np.exp(logsnr))
    sigmas[0] = 1.0
    sigmas[-1] = 0.0

    dit_sess = ort.InferenceSession(os.path.join(model_dir, "onnx", "dit_q4.onnx"), sess_options=sess_opts, providers=providers)
    base_seed = int(seed) if (seed is not None and int(seed) >= 0) else (int(time.time() * 1000) & 0x7FFFFFFF)
    synthesized = []

    for st_idx, item in enumerate(encoded):
        dur_s = item["dur_s"]
        t_lat = max(4, int(math.ceil((dur_s + 6.0) * SA3_SR / 8192.0)) * 2)
        valid_tokens = min(t_lat, max(2, int(math.ceil((dur_s + 5.0) * SA3_SR / 4096.0))))
        padding_mask = np.zeros((1, t_lat), dtype=bool)
        padding_mask[:, :valid_tokens] = True
        local_add_cond = np.zeros((1, 257, t_lat), dtype=np.float32)
        var_lats = []
        for v_idx in range(item["n_vars"]):
            u_seed = (base_seed + st_idx * 4099 + v_idx * 7919) & 0x7FFFFFFF
            rng = np.random.RandomState(u_seed)
            x = rng.standard_normal((1, 256, t_lat)).astype(np.float32)
            for s_idx in range(n_steps):
                t_curr = float(sigmas[s_idx])
                t_next = float(sigmas[s_idx + 1])
                v_pred = dit_sess.run(None, {
                    "x": x,
                    "t": np.array([t_curr], dtype=np.float32),
                    "cross_attn_cond": item["cross_attn"],
                    "global_embed": item["global_embed"],
                    "local_add_cond": local_add_cond,
                    "padding_mask": padding_mask,
                })[0].astype(np.float32)
                denoised = x - (t_curr * v_pred)
                if t_next > 0.0:
                    x = ((1.0 - t_next) * denoised + t_next * rng.standard_normal(x.shape).astype(np.float32)).astype(np.float32)
                else:
                    x = denoised.astype(np.float32)
            var_lats.append((x, u_seed))
        synthesized.append((item, var_lats))
        if progress:
            progress("create_ai", st_idx + 1, total_stems)

    del dit_sess  # free ~385 MB DiT before running decoder!

    dec_sess = ort.InferenceSession(os.path.join(model_dir, "onnx", "decoder_q4.onnx"), sess_options=sess_opts, providers=providers)
    out_map = {}
    for item, var_lats in synthesized:
        want_44k = max(256, int(round(item["dur_s"] * SA3_SR)))
        takes_k = []
        for v_idx, (lat_x, u_seed) in enumerate(var_lats):
            dec_audio = dec_sess.run(None, {"latents": lat_x})[0]
            st_44k = np.asarray(dec_audio[0], dtype=np.float64).T
            if len(st_44k) > want_44k:
                st_44k = st_44k[:want_44k]
            st_48k = _resample_stereo(st_44k, SA3_SR, TARGET_SR)
            st_48k = _polish_generated_take_for_lane(
                st_48k,
                lane=item.get("lane") or "hits",
                style_profile=item.get("style_profile"),
                hero_climax=bool(item.get("hero_climax")),
            )
            takes_k.append(_write_staged_take(
                st_48k, item["prompt"], round(len(st_48k) / float(TARGET_SR), 3),
                engine_id="local_ai", engine_label="Local AI",
                recipe="Offline Stable Audio 3 SFX · %d steps · Seed %d" % (n_steps, u_seed),
                out_dir=out_dir, idx=v_idx,
                fade_in_s=0.18 if item.get("lane") == "ambience" else 0.008,
                fade_out_s=0.28 if item.get("lane") == "ambience" else 0.075,
            ))
        out_map[item["key"]] = takes_k
    del dec_sess
    return out_map


def _polish_generated_take_for_lane(pcm_48k, lane="hits", style_profile=None, hero_climax=False):
    """Apply fast zero-phase 48 kHz broadcast EQ sculpting & leading dead-air onset trimming tailored to the
    target lane and active Sound Design Skill (audio-mixer & cinematic-director/genre-playbooks.md rules)."""
    arr = np.asarray(pcm_48k, dtype=np.float64)
    if arr.ndim == 1:
        arr = np.column_stack([arr, arr])
    n = len(arr)
    if n < 512:
        return arr

    ln = str(lane or "hits").lower()
    st_prof = style_profile if isinstance(style_profile, dict) else {}
    has_speech = bool(st_prof.get("guide_has_speech"))
    is_vert = bool(st_prof.get("is_vertical"))
    forge_pref = str(st_prof.get("forge_profile") or "balanced")

    # 1. Trim excessive leading dead silence (< -44 dBFS) on one-shots & foley so attacks snap frame-accurately
    if ln in ("hits", "foley", "transitions") and n > int(TARGET_SR * 0.45):
        env = np.max(np.abs(arr), axis=1)
        pk = float(np.max(env))
        if pk > 1e-4:
            thresh = pk * (0.045 if ln == "hits" else 0.03)
            hit_i = int(np.argmax(env >= thresh))
            pre_keep = int(TARGET_SR * (0.018 if ln == "hits" else 0.045))
            trim_i = max(0, min(int(n * 0.35), hit_i - pre_keep))
            if trim_i > int(TARGET_SR * 0.04) and (n - trim_i) >= int(TARGET_SR * 0.35):
                arr = arr[trim_i:]
                n = len(arr)

    # 2. Zero-phase FFT spectral shaping (gentle musical shelves so sub-rumble is tamed without brickwall artifacts)
    freqs = np.fft.rfftfreq(n, d=1.0 / float(TARGET_SR))
    gain = np.ones_like(freqs, dtype=np.float64)
    if ln == "foley":
        # Clean sub-95 Hz room mud; add subtle 2.2-5.5 kHz close-mic tactile presence
        low_mask = freqs < 95.0
        gain[low_mask] *= 0.36 + 0.64 * np.clip(freqs[low_mask] / 95.0, 0.0, 1.0)
        pres = np.exp(-0.5 * ((freqs - 3400.0) / 1600.0) ** 2)
        gain *= (1.0 + 0.18 * pres)
    elif ln == "ambience":
        # Clean sub-105 Hz mud under vertical/dialogue cuts and carve a gentle 2-4 kHz voice pocket (audio-mixer rule)
        cut_hz = 110.0 if (has_speech or is_vert) else 65.0
        low_mask = freqs < cut_hz
        gain[low_mask] *= 0.38 + 0.62 * np.clip(freqs[low_mask] / cut_hz, 0.0, 1.0)
        if has_speech:
            pocket = np.exp(-0.5 * ((freqs - 2900.0) / 950.0) ** 2)
            gain *= (1.0 - 0.22 * pocket)
    elif ln in ("hits", "transitions"):
        # Clean sub-26 Hz DC while boosting 65-125 Hz small-speaker chest translation & 2.8-5.5 kHz transient snap
        dc_mask = freqs < 26.0
        gain[dc_mask] *= 0.35 + 0.65 * np.clip(freqs[dc_mask] / 26.0, 0.0, 1.0)
        punch_amt = 0.34 if (hero_climax or forge_pref == "heavy" or is_vert) else 0.20
        body_band = np.exp(-0.5 * ((freqs - 88.0) / 34.0) ** 2)
        snap_band = np.exp(-0.5 * ((freqs - 3600.0) / 1500.0) ** 2)
        gain *= (1.0 + punch_amt * body_band + 0.18 * snap_band)

    spec = np.fft.rfft(arr, axis=0)
    shaped = np.fft.irfft(spec * gain[:, None], n=n, axis=0)
    return np.asarray(shaped, dtype=np.float64)


_GENERIC_PROMPT_WORDS = {
    "sound", "effect", "sfx", "audio", "clean", "subtle", "sharp", "soft", "heavy",
    "deep", "big", "fast", "slow", "short", "long", "close", "distant", "ambient",
    "background", "room", "tone", "hit", "impact", "foley", "transition", "and",
    "with", "the", "for", "from", "into", "over", "under", "cut", "shot", "scene",
    "steady", "open", "quiet", "dark", "low", "high", "hard", "warm", "cold",
    "outdoor", "indoor", "large", "small", "cinematic", "natural", "organic",
}

# Per-cue & category Hollywood Supervising Sound Editor Semantic Guards:
# `must_any` = required core subject/material tokens (unless pure CLAP audio similarity >= 0.45)
# `reject`   = hard semantic contradictions (e.g. draft horses for human running, city-library voices for ancient stone temples)
_NON_CROWD_AMBIENCE_REJECTS = (
    "voice", "voices", "talking", "speech", "dialogue", "chatter", "chattering",
    "library", "restaurant", "cafe", "supermarket", "mall", "airport", "applause",
    "laughter", "laughing", "singing", "music", "toasting", "party", "cocktail",
)
_HUMAN_STEP_REJECTS = (
    "horse", "horses", "hoof", "hooves", "gallop", "equine", "dog", "paw",
    "monster", "dinosaur", "mech", "robot", "vehicle", "car", "drum",
)
_SYNTH_BASS_WUB_REJECTS = (
    "wub", "dubstep", "edm", "techno", "house", "synth_bass", "808",
    "arcade", "8bit", "chiptune", "boing", "cartoon", "comedy",
)
_MUSICAL_DRUMKIT_REJECTS = (
    "snare", "hihat", "hi-hat", "cymbal_loop", "drum_loop", "drumkit",
    "drum_kit", "drum_hit", "tambourine", "bongo", "conga",
) + _SYNTH_BASS_WUB_REJECTS
_MULTI_HIT_MONTAGE_REJECTS = (
    "multiple", "montage", "compilation", "sequence", "fight_scene", "battle_loop",
)

CUE_SEMANTIC_GUARDS = {
    "amb_hall_stone": {
        "must_any": ("temple", "hall", "stone", "cathedral", "church", "cave", "cavern", "chamber", "crypt", "monastery", "palace", "dungeon"),
        "reject": _NON_CROWD_AMBIENCE_REJECTS + ("city", "traffic", "street", "bird", "birds", "chorus", "dawn", "office"),
    },
    "amb_temple_fire": {
        "must_any": ("temple", "fire", "torch", "flame", "hearth", "brazier", "stone", "hall", "shrine", "courtyard"),
        "reject": _NON_CROWD_AMBIENCE_REJECTS + ("city", "traffic", "office", "car"),
    },
    "amb_cave_dungeon": {
        "must_any": ("cave", "cavern", "dungeon", "underground", "tunnel", "drip", "crypt", "mine"),
        "reject": _NON_CROWD_AMBIENCE_REJECTS + ("city", "traffic", "bird", "chorus", "office"),
    },
    "amb_fire_hearth": {
        "must_any": ("fire", "flame", "flames", "burn", "burning", "campfire", "torch", "hearth", "ember", "crackle", "blaze"),
        "reject": _NON_CROWD_AMBIENCE_REJECTS + ("traffic", "office"),
    },
    "amb_forest_day": {"must_any": ("forest", "wood", "woods", "tree", "trees", "leaves", "jungle", "bush", "bird", "breeze"), "reject": _NON_CROWD_AMBIENCE_REJECTS + ("traffic", "office", "indoor")},
    "amb_forest_night": {"must_any": ("night", "cricket", "crickets", "forest", "woods", "owl", "wind", "insect"), "reject": _NON_CROWD_AMBIENCE_REJECTS + ("dawn", "morning", "traffic", "office")},
    "amb_jungle_ancient": {"must_any": ("jungle", "forest", "trees", "leaves", "woods", "tropical", "wind", "wildlife"), "reject": _NON_CROWD_AMBIENCE_REJECTS + ("traffic", "city", "office")},
    "amb_battlefield_smoke": {"must_any": ("wind", "fire", "ember", "rumble", "smoke", "storm", "dust", "desolate", "barren"), "reject": _NON_CROWD_AMBIENCE_REJECTS + ("office", "library", "restaurant", "dawn", "chorus")},
    "amb_wind_mountain": {"must_any": ("wind", "gust", "breeze", "mountain", "desert", "howl", "cold", "air"), "reject": _NON_CROWD_AMBIENCE_REJECTS + ("traffic", "office", "indoor")},
    "amb_rain_night": {"must_any": ("rain", "rainfall", "drizzle", "shower", "wet", "downpour", "storm"), "reject": _NON_CROWD_AMBIENCE_REJECTS},
    "amb_rain_heavy": {"must_any": ("rain", "downpour", "storm", "rainstorm", "thunder"), "reject": _NON_CROWD_AMBIENCE_REJECTS},
    "amb_thunder_sky": {"must_any": ("thunder", "storm", "lightning", "rumble", "wind"), "reject": _NON_CROWD_AMBIENCE_REJECTS},
    "amb_ocean_beach": {"must_any": ("ocean", "sea", "wave", "waves", "beach", "shore", "coast", "surf", "water"), "strict_must": True, "reject": _NON_CROWD_AMBIENCE_REJECTS + ("traffic", "office")},
    "amb_river_stream": {"must_any": ("river", "stream", "creek", "brook", "water", "waterfall", "flowing", "rushing"), "strict_must": True, "reject": _NON_CROWD_AMBIENCE_REJECTS + ("traffic", "office")},
    "amb_city_day": {"must_any": ("city", "street", "urban", "traffic", "town", "road", "exterior", "ambience"), "reject": ("music", "applause", "laughter", "singing", "toasting", "party") + _SYNTH_BASS_WUB_REJECTS},
    "amb_city_night": {"must_any": ("night", "city", "street", "urban", "alley", "hum", "distant", "traffic", "ambience"), "reject": ("applause", "laughter", "party", "toasting", "music", "dawn", "morning")},
    "amb_crowd_market": {
        "must_any": ("crowd", "market", "bazaar", "town", "village", "plaza", "street", "people", "murmur", "walla", "wallah", "gathering"),
        "reject": ("concert", "lobby", "party", "toasting", "cocktail", "applause", "cheering", "stadium", "nightclub", "bar", "pub", "casino", "airport", "mall", "supermarket", "music"),
    },
    "amb_village_rural": {
        "must_any": ("village", "rural", "country", "countryside", "field", "wind", "breeze", "outdoor", "exterior", "nature", "farm"),
        "reject": ("concert", "lobby", "party", "toasting", "traffic", "highway", "office", "mall", "airport", "music", "applause"),
    },
    "amb_horror_dark": {
        "must_any": ("horror", "dark", "eerie", "dread", "drone", "ominous", "suspense", "creepy", "cave", "wind", "tension", "atmosphere"),
        "reject": _NON_CROWD_AMBIENCE_REJECTS + ("cheerful", "cartoon", "upbeat", "birds", "morning"),
    },
    "amb_industrial": {
        "must_any": ("industrial", "factory", "warehouse", "machinery", "hum", "ventilation", "vent", "room", "metal", "drone"),
        "reject": _NON_CROWD_AMBIENCE_REJECTS + ("bird", "forest", "ocean"),
    },
    "amb_scifi_ship": {
        "must_any": ("scifi", "sci-fi", "spaceship", "cockpit", "cabin", "engine", "hum", "drone", "futuristic", "control", "room"),
        "reject": _NON_CROWD_AMBIENCE_REJECTS + ("horse", "bird", "forest"),
    },
    "amb_office_tech": {
        "must_any": ("office", "room", "tone", "computer", "air", "vent", "hvac", "hum", "interior", "server"),
        "reject": ("talking", "speech", "voices", "chatter", "party", "toasting", "thunder", "explosion"),
    },
    "amb_room_quiet": {"must_any": ("room", "interior", "tone", "air", "quiet", "house", "apartment"), "reject": _NON_CROWD_AMBIENCE_REJECTS + ("traffic", "crowd", "thunder", "explosion")},
    "hit_sword_blade": {
        "must_any": ("sword", "swords", "blade", "blades", "knife", "dagger", "katana", "saber", "axe", "spear", "steel", "clang", "slash", "shing", "clash", "parry", "weapon"),
        "reject": ("gun", "gunshot", "pistol", "rifle", "laser", "blaster", "car", "glass", "boing", "gore", "guts", "splatter", "squelch", "drop") + _MULTI_HIT_MONTAGE_REJECTS + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_mace_heavy": {
        "must_any": ("mace", "club", "hammer", "smash", "crush", "slam", "impact", "thud", "heavy", "metal", "stone", "armor"),
        "reject": ("gun", "laser", "ui", "click", "glass", "typing") + _MULTI_HIT_MONTAGE_REJECTS + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_arrow_bow": {
        "must_any": ("arrow", "bow", "bowstring", "twang", "whiz", "projectile", "spear", "dart"),
        "strict_must": True,
        "reject": ("gun", "rifle", "laser", "car") + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_rock_crumble": {
        "must_any": ("rock", "rocks", "stone", "boulder", "debris", "rubble", "crumble", "collapse", "smash", "earth", "crack"),
        "reject": ("glass", "ui", "click", "laser") + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_shockwave_divine": {
        "must_any": ("boom", "shockwave", "thunder", "explosion", "blast", "impact", "sub", "drop", "surge", "wave"),
        "reject": ("ui", "click", "typing", "cartoon") + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_dramatic_boom": {
        "must_any": ("boom", "impact", "sub", "cinematic", "slam", "hit", "thunder", "deep", "taiko", "kettle", "low"),
        "reject": ("ui", "click", "typing", "voice", "voices", "talking") + _MULTI_HIT_MONTAGE_REJECTS + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_explosion": {
        "must_any": ("explosion", "explode", "blast", "detonation", "bomb", "boom", "debris", "fireball"),
        "strict_must": True,
        "reject": ("ui", "click", "voice", "talking") + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_lightning": {
        "must_any": ("lightning", "thunder", "thunderclap", "crack", "bolt", "storm", "electric", "spark"),
        "strict_must": True,
        "reject": ("car", "ui", "voice", "talking") + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_gunshot": {
        "must_any": ("gun", "gunshot", "shot", "rifle", "pistol", "shotgun", "firearm", "muzzle", "blast"),
        "strict_must": True,
        "reject": ("sword", "bell", "cartoon", "wub", "voice"),
    },
    "hit_car_crash": {
        "must_any": ("car", "vehicle", "crash", "collision", "metal", "smash", "wreck", "impact"),
        "strict_must": True,
        "reject": ("sword", "bell", "ui", "voice") + _SYNTH_BASS_WUB_REJECTS,
    },
    "hit_table_drop": {
        "must_any": ("table", "desk", "wood", "wooden", "slam", "slap", "thud", "drop", "book", "object", "hit"),
        "reject": ("gun", "laser", "explosion", "car") + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_ui_click": {
        "must_any": ("click", "button", "ui", "interface", "tap", "pop", "switch", "beep", "select"),
        "strict_must": True,
        "reject": ("explosion", "thunder", "horse", "crowd", "voice"),
    },
    "hit_body_fall": {
        "must_any": ("body", "fall", "thud", "drop", "hit", "ground", "floor", "slam", "impact"),
        "reject": ("gun", "laser", "bell", "glass") + _MULTI_HIT_MONTAGE_REJECTS + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_punch_fight": {
        "must_any": ("punch", "body", "fight", "hit", "slap", "kick", "smack", "thud", "combat", "flesh", "impact"),
        "reject": ("gun", "laser", "car", "bell", "chirp") + _MULTI_HIT_MONTAGE_REJECTS + _MUSICAL_DRUMKIT_REJECTS,
    },
    "hit_bell_gong": {
        "must_any": ("bell", "bells", "gong", "chime", "chimes", "bowl", "cymbal", "tolling"),
        "strict_must": True,
        "reject": ("gun", "car", "crash", "punch", "explosion", "aluminium", "aluminum") + _SYNTH_BASS_WUB_REJECTS,
    },
    "hit_fire_burst": {
        "must_any": ("fire", "fireball", "flame", "torch", "flare", "ignite", "ignition", "burn", "blaze"),
        "strict_must": True,
        "reject": ("water", "splash", "ui", "click", "bell") + _SYNTH_BASS_WUB_REJECTS,
    },
    "hit_door_wood": {"must_any": ("door", "wood", "wooden", "creak", "latch", "slam", "close", "cabinet"), "reject": ("gun", "laser", "explosion") + _SYNTH_BASS_WUB_REJECTS},
    "hit_door_metal": {"must_any": ("gate", "door", "metal", "iron", "steel", "prison", "cell", "clang", "latch"), "reject": ("wood_only", "ui", "bird") + _SYNTH_BASS_WUB_REJECTS},
    "hit_glass_break": {"must_any": ("glass", "shatter", "window", "bottle", "break", "smash", "shard"), "reject": ("bell", "wood") + _SYNTH_BASS_WUB_REJECTS},
    "hit_water_splash": {"must_any": ("water", "splash", "plunge", "wave", "liquid", "dive"), "reject": ("fire", "flame", "gun") + _SYNTH_BASS_WUB_REJECTS},
    "fol_run_chase": {
        "must_any": ("run", "running", "sprint", "jog", "chase", "footstep", "footsteps", "feet"),
        "reject": _HUMAN_STEP_REJECTS + ("walk", "walking", "stroll", "slow", "shuffle"),
    },
    "fol_walk_stone": {
        "must_any": ("footstep", "footsteps", "walk", "walking", "step", "steps", "boot", "shoe", "feet"),
        "reject": _HUMAN_STEP_REJECTS,
    },
    "fol_barefoot_dirt": {
        "must_any": ("footstep", "footsteps", "step", "steps", "dirt", "earth", "sand", "gravel", "mud", "barefoot", "leather", "ground"),
        "reject": _HUMAN_STEP_REJECTS + ("asphalt", "concrete", "heel", "heels", "metal_stairs"),
    },
    "fol_walk_snow": {"must_any": ("snow", "ice", "crust", "footstep", "footsteps", "crunch"), "reject": _HUMAN_STEP_REJECTS},
    "fol_horse_ride": {"must_any": ("horse", "horses", "hoof", "hooves", "gallop", "trot", "cavalry"), "strict_must": True, "reject": ("car", "motorcycle", "engine")},
    "fol_cloth_move": {"must_any": ("cloth", "fabric", "robe", "coat", "cape", "clothing", "rustle", "jacket", "movement", "garment"), "reject": ("horse", "car", "gun", "explosion")},
    "fol_armor_leather": {"must_any": ("armor", "armour", "leather", "strap", "chainmail", "shield", "sheath", "scabbard", "buckle", "gear", "weapon", "metal"), "reject": ("car", "typing", "phone")},
    "fol_torch_crackle": {"must_any": ("torch", "fire", "flame", "crackle", "lamp", "burn", "ember"), "reject": ("water", "car", "typing")},
    "fol_birds_wings": {
        "must_any": ("wing", "wings", "flap", "flapping", "flutter", "bird", "birds", "crow", "pigeon", "eagle", "feather"),
        "strict_must": True,
        "reject": ("car", "gun", "explosion", "plastic", "urban", "paper", "horse", "horses", "hoof", "hooves", "gallop", "dog"),
    },
    "fol_chains_metal": {"must_any": ("chain", "chains", "shackle", "rattle", "metal", "iron", "clink", "key", "keys"), "reject": ("horse", "bird", "water")},
    "fol_liquid_pour": {"must_any": ("pour", "pouring", "liquid", "water", "drink", "cup", "glass", "trickle", "splash"), "reject": ("fire", "gun", "car")},
    "trn_whoosh_fast": {
        "must_any": ("whoosh", "swish", "swoosh", "whip", "pass", "air", "wind", "transition", "flyby", "rush"),
        "reject": _SYNTH_BASS_WUB_REJECTS + ("voice", "voices", "talking", "crowd", "gun", "glass", "footstep", "horse"),
    },
    "trn_flame_whoosh": {
        "must_any": ("fire", "flame", "torch", "flare", "blaze", "burn", "ember", "fireball"),
        "strict_must": True,
        "reject": _SYNTH_BASS_WUB_REJECTS + ("water", "splash", "classical_whoosh_soft", "ui", "click", "voice"),
    },
    "trn_riser_tense": {
        "must_any": ("riser", "rise", "swell", "build", "tension", "suspense", "crescendo", "sweep", "reverse"),
        "strict_must": True,
        "reject": _SYNTH_BASS_WUB_REJECTS + ("footstep", "door", "voice", "voices", "talking", "crowd"),
    },
    "trn_sub_drop": {
        "must_any": ("sub", "drop", "boom", "low", "bass", "impact", "downer", "thud", "hit"),
        "reject": _SYNTH_BASS_WUB_REJECTS + ("voice", "voices", "talking", "snare", "hihat", "drum_hit", "footstep") + _MULTI_HIT_MONTAGE_REJECTS,
    },
}


def is_generated_sfx_record(rec_or_cand, path=""):
    """Return True if a library record or timeline candidate originated from Search FX's own `Generated SFX`
    or `Generated_Staging` synthetic folders (so Smart Fill never mistakes old synthetic clips for real recordings)."""
    rec = rec_or_cand or {}
    if rec.get("created_by"):
        return True
    lib_name = str(rec.get("library") or "").strip().lower()
    if lib_name in ("generated sfx", "generated_staging"):
        return True
    joined = ("%s | %s | %s" % (path or "", rec.get("path") or "", rec.get("rel") or "")).replace("\\", "/").lower()
    if "/generated sfx/" in joined or "/generated_staging/" in joined:
        return True
    nm = str(rec.get("name") or "").lower()
    if any(tag in nm for tag in ("__local_ai_", "__forge_", "__cloud_byok_")):
        return True
    return False


def analyze_waveform_envelope(peaks, dur, lane, bank_id=""):
    """Inspect a candidate's 64-160 bar waveform envelope to verify physical acoustic shape:
    - steady sustained floor for `ambience` (rejecting spiky 1-shot slams disguised as room tone)
    - focused single transient for `hits` (rejecting 5s multi-scrape battle montages or flat hum drones)
    - rising crescendo into cut for `trn_riser_tense` and focused sweep for `transitions`."""
    d = max(0.05, float(dur or 1.0))
    ln = str(lane or "hits").lower()
    bid = str(bank_id or "").lower()
    if not peaks:
        return {"fit": 0.0, "sustain": 0.5, "spikiness": 2.0, "multi_peaks": 1, "rising": False, "end_peak_sec": round(d * 0.85, 4)}
    arr = np.asarray(peaks, dtype=np.float32)
    n = len(arr)
    mx = float(arr.max()) if n else 0.0
    if n < 4 or mx <= 1e-5:
        return {"fit": -0.25, "sustain": 0.0, "spikiness": 1.0, "multi_peaks": 0, "rising": False, "end_peak_sec": 0.0}
    norm = arr / mx
    sustain = float(np.mean(norm >= 0.22))
    med = float(np.median(norm))
    spikiness = round(float(1.0 / max(0.04, med)), 3)

    # Count distinct major peaks (>= 0.58 of max) separated by >= 0.28s with a real valley (< 0.42) between them
    bar_dt = d / float(n)
    min_sep = max(2, int(round(0.28 / max(0.005, bar_dt))))
    peak_bars = []
    for i in range(n):
        v = float(norm[i])
        if v < 0.58:
            continue
        lo = max(0, i - 1)
        hi = min(n, i + 2)
        if v >= float(norm[lo:hi].max()) - 1e-6:
            if not peak_bars:
                peak_bars.append(i)
            elif (i - peak_bars[-1]) >= min_sep:
                valley = float(norm[peak_bars[-1]:i + 1].min())
                if valley < 0.42:
                    peak_bars.append(i)
            elif v > float(norm[peak_bars[-1]]):
                peak_bars[-1] = i
    multi_peaks = max(1, len(peak_bars))

    idx_grid = np.arange(n, dtype=np.float32)
    tot_mass = float(norm.sum()) + 1e-6
    com = float(np.sum(idx_grid * norm) / (tot_mass * max(1, n - 1)))
    pk_idx = int(np.argmax(norm))
    pk_pos = (pk_idx + 0.5) / float(n)
    high_bars = np.where(norm >= 0.78)[0]
    last_hi_idx = int(high_bars[-1]) if len(high_bars) else pk_idx
    end_peak_sec = round(min(d - 0.02, max(0.05, ((last_hi_idx + 0.5) / float(n)) * d)), 4)
    rising = bool(com >= 0.47 and pk_pos >= 0.42)

    fit = 0.0
    if ln == "ambience":
        if d >= 6.0:
            fit += 0.16
        elif d < 3.5:
            fit -= 0.30
        if sustain >= 0.42:
            fit += 0.18
        elif sustain < 0.22:
            fit -= 0.38
        if spikiness <= 4.8:
            fit += 0.08
        elif spikiness > 7.8:
            fit -= 0.32
    elif ln == "hits":
        if multi_peaks <= 2 and 0.20 <= d <= 4.8 and spikiness >= 1.8:
            fit += 0.22
        if multi_peaks >= 3 and d >= 2.2:
            fit -= 0.44
        if sustain > 0.84 and spikiness < 1.32 and d > 3.2:
            fit -= 0.34
    elif ln == "transitions":
        is_riser = ("riser" in bid or "swell" in bid or "build" in bid)
        if is_riser:
            fit += 0.24 if rising else (-0.22 if com < 0.28 else 0.0)
        else:
            if 0.25 <= d <= 4.5 and multi_peaks <= 2:
                fit += 0.20
            if d > 7.0 or (multi_peaks >= 3 and d > 2.2):
                fit -= 0.36
    elif ln == "foley":
        is_loco = bid in ("fol_walk_stone", "fol_barefoot_dirt", "fol_run_chase", "fol_walk_snow", "fol_horse_ride")
        if is_loco:
            if d >= 1.8 and multi_peaks >= 2:
                fit += 0.18
            elif d < 0.85:
                fit -= 0.25
        elif 0.20 <= d <= 4.2:
            fit += 0.10

    return {
        "fit": round(float(fit), 4),
        "sustain": round(sustain, 3),
        "spikiness": spikiness,
        "multi_peaks": int(multi_peaks),
        "rising": rising,
        "com": round(com, 3),
        "end_peak_sec": end_peak_sec,
    }


def _tokenize_sound_hay(text):
    raw = str(text or "").lower()
    # Split camelCase library prefixes like `FEETHors_Draft` or `FOLYMisc_FabricMask` cleanly too!
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text or "")).lower()
    toks = set(re.findall(r"[a-z0-9]{3,}", raw + " " + spaced))
    return raw, toks


def _guard_for_cue(cue):
    bid = str((cue or {}).get("bank_id") or "").strip()
    if bid in CUE_SEMANTIC_GUARDS:
        return CUE_SEMANTIC_GUARDS[bid]
    q_low = ("%s %s" % ((cue or {}).get("label") or "", (cue or {}).get("query") or "")).lower()
    ln = str((cue or {}).get("lane") or "hits").lower()
    if "running" in q_low and ("footstep" in q_low or "step" in q_low):
        return CUE_SEMANTIC_GUARDS["fol_run_chase"]
    if ("footstep" in q_low or "walking" in q_low) and "horse" not in q_low:
        return CUE_SEMANTIC_GUARDS["fol_walk_stone"]
    if ln == "ambience" and "crowd" not in q_low and "market" not in q_low and "chatter" not in q_low:
        return {"must_any": (), "reject": _NON_CROWD_AMBIENCE_REJECTS}
    if ln == "transitions":
        if "riser" in q_low or "swell" in q_low or "build" in q_low:
            return CUE_SEMANTIC_GUARDS["trn_riser_tense"]
        if "fire" in q_low or "flame" in q_low:
            return CUE_SEMANTIC_GUARDS["trn_flame_whoosh"]
        if "sub" in q_low or "drop" in q_low:
            return CUE_SEMANTIC_GUARDS["trn_sub_drop"]
        return CUE_SEMANTIC_GUARDS["trn_whoosh_fast"]
    if ln == "hits":
        return {"must_any": (), "reject": _SYNTH_BASS_WUB_REJECTS + _MULTI_HIT_MONTAGE_REJECTS + ("drum_hit", "voice", "voices", "talking")}
    return {"must_any": (), "reject": ()}


def count_cue_anchor_matches(cue, text_hay):
    """Count how many concrete physical subject/material tokens `text_hay` shares with `cue`."""
    raw_h, cand_toks = _tokenize_sound_hay(text_hay)
    guard = _guard_for_cue(cue)
    must_any = tuple(guard.get("must_any") or ())
    hits = 0
    if must_any:
        for m in must_any:
            if m in cand_toks or (len(m) >= 5 and m in raw_h):
                hits += 1
    extra_qs = " ".join(str(x or "") for x in (cue.get("conductor_queries") or ()))
    q_words = {
        w for w in re.findall(r"[a-z]{3,}", ("%s %s %s" % (cue.get("label") or "", cue.get("query") or "", extra_qs)).lower())
        if w not in _GENERIC_PROMPT_WORDS
    }
    hits += len(q_words & cand_toks)
    return hits


def offline_record_contradicts_cue(cue, rec_or_cand, style_profile=None):
    """Return non-empty contradiction reason if an offline library record semantically clashes with `cue`
    or the active Sound Design Skill / detected World Era (e.g. horse hooves for human running, city library voices
    for ancient stone temples, modern asphalt/cars in mythic period scenes, or raw 4-ch Ambisonic B-format)."""
    rec = rec_or_cand or {}
    hay_str = "%s %s %s %s" % (
        rec.get("name") or "",
        rec.get("rel") or "",
        rec.get("desc") or "",
        " ".join(rec.get("tags") or ()),
    )
    raw_h, toks = _tokenize_sound_hay(hay_str)

    # 1. Reject raw multi-channel (>2ch) or un-decoded Ambisonic B-format files for stereo spotting
    if int(rec.get("ch") or 2) > 2 or any(b in raw_h for b in ("ambisonic", "b-format", "b_format", "fuma", "ambix")):
        return "raw multi-channel ambisonic recording"

    # 2. Active Sound Design Skill & World-Era restraint bans (never ban a word the cue/user explicitly asked for!)
    norm_h = " " + re.sub(r"[^a-z0-9]+", " ", raw_h).strip() + " "
    explicit_q = set(re.findall(r"[a-z0-9]{3,}", ("%s %s" % ((cue or {}).get("query") or "", (cue or {}).get("label") or "")).lower()))
    inapp = (set((style_profile or {}).get("inappropriate_terms") or ()) | set((cue or {}).get("exclude_terms") or ())) - explicit_q
    for bad in inapp:
        b = str(bad).strip().lower()
        if not b:
            continue
        b_phrase = " " + re.sub(r"[^a-z0-9]+", " ", b).strip() + " "
        if b in toks or (len(b) >= 5 and b in raw_h) or ("_" in b and b_phrase in norm_h):
            return "clashes with %s world/style restraint (%s)" % ((style_profile or {}).get("short_name") or "era", b)

    # 3. Cue-specific hard semantic contradictions (e.g. FEETHors / Draft Horse on human footsteps, voices in room tone)
    guard = _guard_for_cue(cue)
    for rej in (guard.get("reject") or ()):
        rj = str(rej).strip().lower()
        if not rj:
            continue
        rj_phrase = " " + re.sub(r"[^a-z0-9]+", " ", rj).strip() + " "
        if rj in toks or (len(rj) >= 5 and rj in raw_h) or ( "_" in rj and rj_phrase in norm_h) or (rj == "horse" and "feethors" in raw_h):
            return "contradicts shot subject (%s)" % rj
    return ""


def apply_style_to_sfx_prompt(prompt, lane="hits", style_profile=None):
    """Steer any AI or Hybrid Forger prompt using the active Sound Design Skill's sonic directive."""
    p = str(prompt or "isolated studio sound effect").strip()
    if not style_profile or not isinstance(style_profile, dict):
        return p
    directive = str(style_profile.get("ai_directive") or "").strip()
    if not directive:
        return p
    low_p = p.lower()
    if directive[:24].lower() in low_p:
        return p
    lane_prefix = {
        "foley": "close tactile foley recording: ",
        "ambience": "continuous environmental room and location air: ",
        "transitions": "organic cut transition movement: ",
        "hits": "focused physical impact recording: ",
    }.get(str(lane or "hits").lower(), "")
    return "%s%s, %s. Isolated sound effect, no music, no speech." % (lane_prefix, p, directive)


def build_hollywood_ai_prompt(cue, style_profile=None):
    """Construct a shot-specific, physically grounded prompt for Stable Audio 3.0 Small SFX combining:
    1) the cue's physical action & material,
    2) visual context from the actual shot (environment, framing distance, motion energy, world era), and
    3) the active Hollywood Sound Design Skill's material & restraint rules (zero generic AI buzzwords)."""
    ln = str((cue or {}).get("lane") or "hits").lower()
    base_q = str((cue or {}).get("query") or (cue or {}).get("label") or "physical sound effect").strip()
    ctx = (cue or {}).get("shot_context") if isinstance((cue or {}).get("shot_context"), dict) else {}
    era = str(ctx.get("world_era") or (cue or {}).get("world_era") or (style_profile or {}).get("world_era") or "contemporary")
    motion = str(ctx.get("motion") or "kinetic")
    framing = str(ctx.get("framing") or "medium/wide")
    envs = [str(e).lower() for e in (ctx.get("env") or ()) if e]
    is_climax = bool((cue or {}).get("hero_climax"))

    parts = []
    if ln == "foley":
        persp = "Close-mic dry foley stage recording" if framing == "close-up" else "Natural perspective physical foley recording"
        parts.append("%s of %s" % (persp, base_q))
    elif ln == "ambience":
        parts.append("Continuous seamless environmental ambience of %s, steady natural acoustic floor" % base_q)
    elif ln == "transitions":
        parts.append("Organic physical transition sound of %s, smooth dynamic swell and crisp stop" % base_q)
    else:
        if is_climax or motion == "explosive":
            parts.append("High-energy close physical impact of %s, sharp transient attack with deep resonant low-end weight" % base_q)
        else:
            parts.append("Crisp physical spot sound effect of %s, clean transient attack and natural decay" % base_q)

    # Acoustic space cue from the shot's visual environment (without bleeding unwanted crowd/bird noise into dry hits)
    if envs and ln in ("hits", "foley"):
        top_env = envs[0]
        if any(k in top_env for k in ("temple", "stone hall", "cave", "dungeon")):
            parts.append("subtle natural stone chamber reflection")
        elif any(k in top_env for k in ("rain", "ocean", "river", "water")):
            parts.append("damp wet surface texture")
        elif any(k in top_env for k in ("forest", "jungle", "village", "mountain", "battlefield")):
            parts.append("open outdoor earth acoustics")

    if era == "period_mythic":
        parts.append("authentic ancient iron, bronze, stone, timber, leather and natural fire materials only")
    elif style_profile and style_profile.get("ai_directive"):
        parts.append(str(style_profile["ai_directive"]))

    d_note = str((cue or {}).get("director_note") or (style_profile or {}).get("director_note") or "").strip()
    if d_note:
        parts.append(d_note)

    parts.append("clean isolated 48kHz studio sound effect, no music, no speech, no vocals")
    return ", ".join(parts)


def _evaluate_single_candidate(cue, cand, prior_reuse=0, style_profile=None):
    """Evaluate one offline candidate against Hollywood relevance, skill/era restraint, physical waveform envelope,
    rejection memory, and calibrated CLAP listening confidence."""
    ln = str(cue.get("lane") or "hits").lower()
    cand_p = str(cand.get("path") or "").strip()
    rej_paths = {os.path.realpath(x) for x in (cue.get("rejected_paths") or ()) if x}
    if cand_p and rej_paths and os.path.realpath(cand_p) in rej_paths:
        return False, "previously rejected by user or prior re-spot"
    rej_ids = set(cue.get("rejected_ids") or ())
    if cand.get("i") is not None and cand.get("i") in rej_ids:
        return False, "previously rejected library candidate"

    if not cue.get("allow_generated_reuse") and not cue.get("created_by") and is_generated_sfx_record(cand, cand_p):
        return False, "previous synthetic stem in Generated SFX — synthesizing fresh shot-matched take"

    contradiction = offline_record_contradicts_cue(cue, cand, style_profile=style_profile)
    if contradiction:
        return False, contradiction

    max_reuse = 1 if ln in ("hits", "transitions", "foley") else 2
    if int(prior_reuse or 0) >= max_reuse:
        return False, "offline file already used on an earlier shot"

    span = max(0.25, float(cue.get("end") or 2.0) - float(cue.get("start") or 0.0))
    cand_dur = float(cand.get("dur") or 0.0)
    bid = str(cue.get("bank_id") or "")
    is_loco = bid in ("fol_walk_stone", "fol_barefoot_dirt", "fol_run_chase", "fol_walk_snow", "fol_horse_ride")
    if ln == "ambience" and span >= 2.5 and 0.0 < cand_dur < min(4.8, span * 0.50):
        return False, "offline ambience too short (%.1fs) for %.1fs scene bed" % (cand_dur, span)
    if is_loco and span >= 2.0 and 0.0 < cand_dur < min(2.0, span * 0.58):
        return False, "single-step offline sample (%.2fs) too short for %.1fs movement shot" % (cand_dur, span)
    if ln == "foley" and span >= 1.4 and 0.0 < cand_dur < min(0.90, span * 0.38):
        return False, "offline foley clip too short (%.2fs) for %.1fs action" % (cand_dur, span)
    if ln == "transitions" and cand_dur > 7.5:
        return False, "offline file too long (%.1fs) for a crisp cut transition" % cand_dur

    env = cand.get("env_stats")
    if not isinstance(env, dict) and cand.get("peaks"):
        env = analyze_waveform_envelope(cand.get("peaks"), cand_dur or 2.0, ln, bank_id=bid)
    if isinstance(env, dict):
        if ln == "ambience" and span >= 3.5 and (env.get("sustain", 0.5) < 0.22 or env.get("spikiness", 2.0) > 8.0):
            return False, "offline file is a spiky one-shot rather than a steady ambience bed"
        if ln == "hits" and env.get("multi_peaks", 1) >= 3 and cand_dur >= 2.2:
            return False, "offline file contains %d separate impacts rather than a focused single hit" % int(env["multi_peaks"])
        if ln == "transitions" and env.get("multi_peaks", 1) >= 3 and cand_dur >= 2.2:
            return False, "offline file is a multi-hit sequence rather than a clean transition"

    cand_hay = "%s %s %s" % (cand.get("name") or "", cand.get("rel") or "", cand.get("desc") or "")
    guard = _guard_for_cue(cue)
    must_any = tuple(guard.get("must_any") or ())
    _, cand_toks = _tokenize_sound_hay(cand_hay)
    raw_h = cand_hay.lower()

    snd = float(cand.get("sound") or 0.0)
    lbl = float(cand.get("label") or 0.0)

    if must_any:
        must_hits = sum(1 for m in must_any if (m in cand_toks or (len(m) >= 5 and m in raw_h)))
        strict_must = bool(guard.get("strict_must"))
        if must_hits == 0 and (strict_must or snd < 0.46):
            return False, "offline file missing required subject/material (%s)" % "/".join(must_any[:3])

    anchor_hits = count_cue_anchor_matches(cue, cand_hay)

    # Calibrated CLAP neural listening gate (no longer lets weak `snd=0.18..0.28` or accidental BM25 `kw` slip through!)
    if snd > 0.0 or lbl > 0.0:
        if ln == "foley":
            if (snd >= 0.35 and anchor_hits >= 1) or (snd >= 0.305 and anchor_hits >= 2) or (snd >= 0.24 and anchor_hits >= 3) or snd >= 0.44:
                return True, ""
            return False, "weak offline foley acoustic match (CLAP %.2f)" % snd
        if ln in ("hits", "transitions"):
            if (snd >= 0.365 and anchor_hits >= 1) or (snd >= 0.32 and anchor_hits >= 2) or (snd >= 0.25 and anchor_hits >= 3) or snd >= 0.45:
                return True, ""
            return False, "weak offline impact/transition acoustic match (CLAP %.2f)" % snd
        # ambience
        if (snd >= 0.35 and anchor_hits >= 1) or (snd >= 0.305 and anchor_hits >= 2) or (snd >= 0.24 and anchor_hits >= 3) or snd >= 0.435:
            return True, ""
        return False, "weak offline ambience acoustic match (CLAP %.2f)" % snd

    # Keyword-only unlistened library fallback: require >= 2 concrete non-generic physical subject/material words
    if anchor_hits >= 2:
        return True, ""
    return False, "unlistened offline file lacks strong subject/material match"


def evaluate_offline_cue_appropriateness(cue, style_profile=None, promote_alternatives=True):
    """Audit whether `cue` has a genuinely Hollywood-appropriate offline sound for this shot & Sound Design Skill.
    If candidate #0 fails (e.g. over-reused or weak acoustic score) and `promote_alternatives` is True, checks
    candidates #1..#7 for a genuinely strong unused match before triggering bespoke Local AI generation."""
    cands = list(cue.get("candidates") or [])
    if not cands:
        return False, "no offline match found"

    used_counts_map = cue.get("_session_used_paths")
    c0_path = cands[0].get("path") or ""
    tracked_c0 = int(used_counts_map.get(c0_path, 0)) if isinstance(used_counts_map, dict) else (1 if isinstance(used_counts_map, set) and c0_path in used_counts_map else 0)
    eff_reuse0 = max(int(cue.get("_prior_reuse") or 0), tracked_c0)

    ok0, reason0 = _evaluate_single_candidate(
        cue, cands[0], prior_reuse=eff_reuse0, style_profile=style_profile,
    )
    if ok0:
        return True, ""

    if promote_alternatives and len(cands) > 1:
        for alt_idx in range(1, min(8, len(cands))):
            alt = cands[alt_idx]
            ap = alt.get("path") or ""
            alt_reuse = int(used_counts_map.get(ap, 0)) if isinstance(used_counts_map, dict) else (1 if isinstance(used_counts_map, set) and ap in used_counts_map else 0)
            ok_alt, _ = _evaluate_single_candidate(cue, alt, prior_reuse=alt_reuse, style_profile=style_profile)
            if ok_alt:
                promoted = [alt] + cands[:alt_idx] + cands[alt_idx + 1:]
                cue["candidates"] = promoted
                cue["selected"] = 0
                return True, ""

    return False, reason0


def _cue_has_strong_library_match(cue, style_profile=None):
    ok_match, _ = evaluate_offline_cue_appropriateness(cue, style_profile=style_profile)
    return ok_match


def _stem_dedup_key(cue):
    ln = str(cue.get("lane") or "hits").lower()
    base = str(cue.get("label") or cue.get("query") or ln).strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", base).strip("_")
    ctx = cue.get("shot_context") if isinstance(cue.get("shot_context"), dict) else {}
    mot = "climax" if cue.get("hero_climax") else ("exp" if ctx.get("motion") == "explosive" else "std")
    return "%s::%s::%s" % (ln, slug[:36] or "cue", mot)


def _target_stem_duration(cues_group, lane):
    spans = [max(0.8, float(c.get("end") or 2.0) - float(c.get("start") or 0.0)) for c in cues_group]
    hi = max(spans) if spans else 2.5
    if lane in ("ambience", "music"):
        return round(min(7.5, max(4.5, hi)), 1)
    if lane == "transitions":
        return round(min(3.6, max(1.6, hi + 0.4)), 1)
    if lane == "foley":
        return round(min(4.8, max(1.8, hi + 0.3)), 1)
    return round(min(3.6, max(1.6, hi + 0.35)), 1)


def _rerank_takes_with_clap(takes_list, target_query, index):
    """When CLAP audio listening is loaded and >=2 AI variations were synthesized, listen to the generated
    48 kHz WAVs with CLAP and put the highest-scoring acoustic match first!"""
    if not takes_list or len(takes_list) < 2 or index is None:
        return takes_list
    clap = getattr(index, "clap", None)
    if clap is None or not hasattr(clap, "embed_text") or not hasattr(clap, "embed_audio"):
        return takes_list
    paths = [t.get("path") for t in takes_list if t.get("path") and os.path.isfile(t.get("path"))]
    if len(paths) != len(takes_list):
        return takes_list
    try:
        q_vec = clap.embed_text([str(target_query or "sound effect")])[0]
        a_vecs = clap.embed_audio(paths)
        if a_vecs is None or len(a_vecs) != len(takes_list):
            return takes_list
        sims = [float(np.dot(a_vecs[i], q_vec)) for i in range(len(takes_list))]
        order = sorted(range(len(takes_list)), key=lambda i: -sims[i])
        return [takes_list[i] for i in order]
    except Exception:
        return takes_list


def auto_create_cues_for_spot_session(
    cues,
    index,
    sound_source="smart",
    data_root="",
    model_dir="",
    elevenlabs_key="",
    preferred_engine="forge",
    style_profile=None,
    progress=None,
):
    """Automatically forge or AI-generate sounds for an uploaded video's spotted cues, steered by `style_profile`:
    - `library`: keep library matches only
    - `smart`: keep appropriate library matches, and automatically generate any missing or inappropriate SFX/foley
      portions using the onboarded Local AI model (or Cloud / Skill-Directed Hybrid Forger fallback)
    - `create_forge`: forge custom skill-steered layered 48 kHz WAVs for every SFX cue (~2-4s total)
    - `create_ai`: generate 100% brand-new skill-steered AI WAV stems for every cue on the video"""
    src_mode = str(sound_source or "smart").strip().lower()
    if src_mode not in VALID_SOUND_SOURCES or src_mode == "library" or not cues:
        return {"created_stems": 0, "created_cues": 0, "engine_used": "library"}

    has_lib = bool(index is not None and len(getattr(index, "recs", None) or ()) > 0)
    ai_ok = sfxgen_ready(model_dir) if model_dir else sfxgen_ready()
    cloud_ok = bool(str(elevenlabs_key or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip())

    # Decide which cues need creation and which creation engine will synthesize them
    target_cues = []
    cue_reasons = {}
    if src_mode == "smart":
        if not has_lib:
            target_cues = [c for c in cues if c.get("lane") != "vo"]
            for c in target_cues:
                cue_reasons[id(c)] = "no offline library connected"
        else:
            session_used_paths = {}
            for c in cues:
                if c.get("lane") in ("vo", "music"):
                    continue
                c["_session_used_paths"] = session_used_paths
                is_app, why_not = evaluate_offline_cue_appropriateness(c, style_profile=style_profile, promote_alternatives=True)
                c.pop("_session_used_paths", None)
                if is_app:
                    top_p = ((c.get("candidates") or [{}])[0]).get("path")
                    if top_p:
                        session_used_paths[top_p] = session_used_paths.get(top_p, 0) + 1
                else:
                    target_cues.append(c)
                    cue_reasons[id(c)] = why_not
        if not target_cues:
            return {"created_stems": 0, "created_cues": 0, "engine_used": "library"}
        # Always prioritize the onboarded Local AI model (or Cloud BYOK if user explicitly picked Cloud) for inappropriate portions!
        if preferred_engine == "cloud_byok" and cloud_ok:
            eng_use = "cloud_byok"
        elif ai_ok:
            eng_use = "local_ai"
        elif cloud_ok:
            eng_use = "cloud_byok"
        elif has_lib:
            eng_use = "forge"
        else:
            raise RuntimeError("No sound library connected and Offline Local AI (~683 MB) isn't installed yet.")
    elif src_mode == "create_forge":
        target_cues = [c for c in cues if c.get("lane") not in ("vo", "music")]
        if has_lib:
            eng_use = "forge"
        elif ai_ok:
            eng_use = "local_ai"
        elif cloud_ok:
            eng_use = "cloud_byok"
        else:
            raise RuntimeError("Add a sound library folder to use Forge All, or install Offline Local AI (~683 MB).")
    else:  # create_ai
        target_cues = [c for c in cues if c.get("lane") != "vo"]
        if preferred_engine == "cloud_byok" and cloud_ok:
            eng_use = "cloud_byok"
        elif ai_ok:
            eng_use = "local_ai"
        elif cloud_ok:
            eng_use = "cloud_byok"
        else:
            raise RuntimeError("Install Offline Local AI (~683 MB) or add an ElevenLabs API key to use AI Create All.")

    if not target_cues:
        return {"created_stems": 0, "created_cues": 0, "engine_used": "library"}

    # Deduplicate repeated beats into reusable stems so an 80-cue cut only renders ~12-18 unique stems
    max_stems = 24 if eng_use == "forge" else 18
    groups = {}
    ordered_keys = []
    for c in target_cues:
        k = _stem_dedup_key(c)
        if k not in groups:
            if len(ordered_keys) >= max_stems:
                # Merge overflow cues onto the closest same-lane stem so compute stays bounded
                same_ln = next((ek for ek in ordered_keys if ek.startswith((c.get("lane") or "hits") + "::")), ordered_keys[0])
                groups[same_ln].append(c)
                continue
            groups[k] = []
            ordered_keys.append(k)
        groups[k].append(c)

    stg = staging_dir(data_root)
    takes_by_key = {}

    def _forge_for_group(grp, rep_c):
        forge_pref = (style_profile or {}).get("forge_profile") or "balanced"
        inapp_terms = (style_profile or {}).get("inappropriate_terms") or ()
        raw_p = str(rep_c.get("query") or rep_c.get("label") or "cinematic sound effect").strip()
        prompt_f = apply_style_to_sfx_prompt(raw_p, lane=rep_c.get("lane") or "hits", style_profile=style_profile)
        dur_f = _target_stem_duration(grp, rep_c.get("lane") or "hits")
        forged_list = forge_hybrid_sfx(
            index=index, prompt=prompt_f, duration_s=dur_f,
            variations=3, out_dir=stg,
            layer_queries=rep_c.get("conductor_forge_layers"),
            exclude_terms=inapp_terms,
        )
        if forge_pref == "heavy" and len(forged_list) >= 2:
            forged_list = [forged_list[1], forged_list[0]]
        elif forge_pref == "crisp" and len(forged_list) >= 3:
            forged_list = [forged_list[2], forged_list[0]]
        else:
            forged_list = forged_list[:2]
        return _rerank_takes_with_clap(forged_list, raw_p, index)

    def _run_local_ai_for_keys(keys_subset):
        specs = []
        for k in keys_subset:
            grp = groups[k]
            rep_c = grp[0]
            ln_k = str(rep_c.get("lane") or "hits").lower()
            is_hero = any(bool(g_c.get("hero_climax")) for g_c in grp)
            want_vars = 2 if (len(grp) >= 2 and ln_k in ("hits", "foley")) else 1
            cond_p = str(rep_c.get("conductor_ai_prompt") or "").strip()
            specs.append({
                "key": k,
                "prompt": cond_p or build_hollywood_ai_prompt(rep_c, style_profile=style_profile),
                "duration_s": _target_stem_duration(grp, ln_k),
                "variations": want_vars,
                "lane": ln_k,
                "hero_climax": is_hero,
                "style_profile": style_profile,
            })
        batch_out = generate_local_onnx_sfx_batch(
            model_dir=model_dir or sfxgen_model_dir(data_root),
            stem_specs=specs, steps=10, out_dir=stg, progress=progress,
        )
        inapp_terms = (style_profile or {}).get("inappropriate_terms") or ()
        for k in keys_subset:
            if k in batch_out and batch_out[k]:
                rep_c = groups[k][0]
                rep_q = str(rep_c.get("query") or rep_c.get("label") or "")
                if len(batch_out[k]) >= 2:
                    batch_out[k] = _rerank_takes_with_clap(batch_out[k], rep_q, index)
                if has_lib:
                    try:
                        f_bak = forge_hybrid_sfx(
                            index=index, prompt=rep_q or "foley",
                            duration_s=_target_stem_duration(groups[k], rep_c.get("lane") or "hits"),
                            variations=1, out_dir=stg,
                            layer_queries=rep_c.get("conductor_forge_layers"),
                            exclude_terms=inapp_terms,
                        )
                        if f_bak:
                            batch_out[k] = list(batch_out[k]) + f_bak[:1]
                    except Exception:
                        pass
        return batch_out

    key_engine = {}
    if eng_use == "forge":
        for idx_k, k in enumerate(ordered_keys):
            grp = groups[k]
            rep_c = grp[0]
            if progress:
                progress("create_forge", idx_k + 1, len(ordered_keys))
            takes_by_key[k] = _forge_for_group(grp, rep_c)
            key_engine[k] = "forge"
    elif eng_use == "local_ai":
        try:
            takes_by_key = _run_local_ai_for_keys(ordered_keys)
            for k in takes_by_key:
                key_engine[k] = "local_ai"
        except Exception:
            if cloud_ok:
                for idx_k, k in enumerate(ordered_keys):
                    grp = groups[k]
                    rep_c = grp[0]
                    if progress:
                        progress("create_cloud", idx_k + 1, len(ordered_keys))
                    cond_p = str(rep_c.get("conductor_ai_prompt") or "").strip()
                    prompt_k = cond_p or build_hollywood_ai_prompt(rep_c, style_profile=style_profile)
                    dur_k = _target_stem_duration(grp, rep_c.get("lane") or "hits")
                    try:
                        takes_by_key[k] = generate_cloud_byok_sfx(api_key=elevenlabs_key, prompt=prompt_k, duration_s=dur_k, variations=1, out_dir=stg)
                        key_engine[k] = "cloud_byok"
                    except Exception:
                        if has_lib:
                            takes_by_key[k] = _forge_for_group(grp, rep_c)
                            key_engine[k] = "forge"
            elif has_lib:
                for idx_k, k in enumerate(ordered_keys):
                    takes_by_key[k] = _forge_for_group(groups[k], groups[k][0])
                    key_engine[k] = "forge"
            else:
                raise
    else:  # cloud_byok with resilient fallback to local_ai -> forge if Cloud API errors/throttles!
        fallback_ai_keys = []
        for idx_k, k in enumerate(ordered_keys):
            grp = groups[k]
            rep_c = grp[0]
            if progress:
                progress("create_cloud", idx_k + 1, len(ordered_keys))
            cond_p = str(rep_c.get("conductor_ai_prompt") or "").strip()
            prompt_k = cond_p or build_hollywood_ai_prompt(rep_c, style_profile=style_profile)
            dur_k = _target_stem_duration(grp, rep_c.get("lane") or "hits")
            try:
                cloud_tks = generate_cloud_byok_sfx(
                    api_key=elevenlabs_key, prompt=prompt_k, duration_s=dur_k,
                    variations=1, out_dir=stg,
                )
                if has_lib:
                    try:
                        f_bak = forge_hybrid_sfx(
                            index=index, prompt=str(rep_c.get("query") or rep_c.get("label") or "sfx"),
                            duration_s=dur_k, variations=1, out_dir=stg,
                            layer_queries=rep_c.get("conductor_forge_layers"),
                            exclude_terms=(style_profile or {}).get("inappropriate_terms") or (),
                        )
                        if f_bak:
                            cloud_tks = list(cloud_tks) + f_bak[:1]
                    except Exception:
                        pass
                takes_by_key[k] = cloud_tks
                key_engine[k] = "cloud_byok"
            except Exception:
                if ai_ok:
                    fallback_ai_keys.append(k)
                elif has_lib:
                    takes_by_key[k] = _forge_for_group(grp, rep_c)
                    key_engine[k] = "forge"
                else:
                    raise
        if fallback_ai_keys:
            try:
                ai_map = _run_local_ai_for_keys(fallback_ai_keys)
                for fk, fv in ai_map.items():
                    takes_by_key[fk] = fv
                    key_engine[fk] = "local_ai"
            except Exception:
                if has_lib:
                    for fk in fallback_ai_keys:
                        takes_by_key[fk] = _forge_for_group(groups[fk], groups[fk][0])
                        key_engine[fk] = "forge"
                else:
                    raise

    created_cues = 0
    created_stems = 0
    primary_engines = []
    for k in ordered_keys:
        t_list = takes_by_key.get(k) or []
        if not t_list:
            continue
        k_eng = key_engine.get(k) or eng_use
        primary_engines.append(k_eng)
        grp = groups[k]
        rep_title = str(grp[0].get("label") or grp[0].get("query") or "Created_SFX").strip()
        cands_new = []
        for v_i, tk in enumerate(t_list):
            title_use = rep_title if v_i == 0 else ("%s_v%d" % (rep_title, v_i + 1))
            saved_p = persist_take_to_generated_library(tk, data_root, custom_title=title_use)
            cands_new.append(take_to_spot_candidate(tk, saved_p))
        created_stems += len(cands_new)
        primary_cands = [c for c in cands_new if c.get("created_by") == k_eng] or cands_new[:1]
        backup_cands = [c for c in cands_new if c.get("created_by") != k_eng]
        for c_idx_in_grp, c_obj in enumerate(grp):
            existing = list(c_obj.get("candidates") or [])
            rot = c_idx_in_grp % len(primary_cands)
            rotated = primary_cands[rot:] + primary_cands[:rot] + backup_cands
            c_obj["candidates"] = rotated + existing
            c_obj["selected"] = 0
            c_obj["created_by"] = k_eng
            if id(c_obj) in cue_reasons:
                c_obj["auto_replaced_reason"] = cue_reasons[id(c_obj)]
            created_cues += 1

    final_eng = primary_engines[0] if primary_engines else eng_use
    return {
        "created_stems": created_stems,
        "created_cues": created_cues,
        "engine_used": final_eng,
    }


def synthesize_stem_cascade(
    prompt,
    duration_s=2.5,
    lane="hits",
    variations=1,
    preferred_engine="local_ai",
    model_dir="",
    elevenlabs_key="",
    index=None,
    out_dir="",
    style_profile=None,
    hero_climax=False,
    forge_layers=None,
):
    """Single-cue resilient synthesis cascade used by `regenerate_cue_ai` and `describe_change`:
    tries the preferred neural engine (`local_ai` or `cloud_byok`) first, cascading automatically across
    `cloud_byok <-> local_ai -> forge` so one-click AI regeneration never fails or crashes."""
    mdir = model_dir or sfxgen_model_dir()
    ai_ok = sfxgen_ready(mdir)
    xi_k = str(elevenlabs_key or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip()
    cloud_ok = bool(xi_k)
    has_lib = bool(index is not None and len(getattr(index, "recs", None) or ()) > 0)
    dur_s = round(max(0.8, min(14.0, float(duration_s or 2.5))), 2)
    pref = str(preferred_engine or "local_ai").strip().lower()

    if pref == "forge":
        order = ["forge", "local_ai", "cloud_byok"]
    elif pref == "cloud_byok":
        order = ["cloud_byok", "local_ai", "forge"]
    else:
        order = ["local_ai", "cloud_byok", "forge"]

    last_err = None
    for eng in order:
        if eng == "local_ai" and ai_ok:
            try:
                batch_res = generate_local_onnx_sfx_batch(
                    model_dir=mdir,
                    stem_specs=[{
                        "key": "single",
                        "prompt": prompt,
                        "duration_s": dur_s,
                        "variations": max(1, int(variations or 1)),
                        "lane": lane,
                        "hero_climax": bool(hero_climax),
                        "style_profile": style_profile,
                    }],
                    steps=10,
                    out_dir=out_dir,
                )
                tks = list(batch_res.get("single") or [])
                if tks:
                    if has_lib:
                        try:
                            fb = forge_hybrid_sfx(
                                index=index, prompt=prompt, duration_s=dur_s, variations=1,
                                out_dir=out_dir, layer_queries=forge_layers,
                                exclude_terms=(style_profile or {}).get("inappropriate_terms") or (),
                            )
                            if fb:
                                tks.extend(fb[:1])
                        except Exception:
                            pass
                    return tks, "local_ai"
            except Exception as e:
                last_err = e
        elif eng == "cloud_byok" and cloud_ok:
            try:
                tks = generate_cloud_byok_sfx(
                    api_key=xi_k, prompt=prompt, duration_s=dur_s,
                    variations=max(1, int(variations or 1)), out_dir=out_dir,
                )
                if tks:
                    return tks, "cloud_byok"
            except Exception as e:
                last_err = e
        elif eng == "forge" and has_lib:
            try:
                tks = forge_hybrid_sfx(
                    index=index, prompt=prompt, duration_s=dur_s,
                    variations=max(1, int(variations or 1)), out_dir=out_dir,
                    layer_queries=forge_layers,
                    exclude_terms=(style_profile or {}).get("inappropriate_terms") or (),
                )
                if tks:
                    return tks, "forge"
            except Exception as e:
                last_err = e

    if last_err:
        raise RuntimeError(str(last_err))
    raise RuntimeError("Install Offline Local AI (~%d MB) or connect a sound folder first." % SFXGEN_TOTAL_MB)


# ================================================================== Engine 3 (Option C): Optional Cloud Studio SFX (BYOK)
def generate_cloud_byok_sfx(api_key, prompt, duration_s=4.0, variations=1, out_dir="", api_url=None, progress=None):
    """Generate 48 kHz 24-bit stereo WAV sound effects using the user's optional Bring-Your-Own ElevenLabs key."""
    key = str(api_key or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip()
    if not key:
        raise ValueError("Paste your ElevenLabs API key in Cloud Studio settings first, or use Hybrid Forger / Local AI for free.")
    p_clean = str(prompt or "").strip()
    if not p_clean:
        raise ValueError("Describe the sound effect you want to generate.")
    dur_s = round(max(0.5, min(22.0, float(duration_s or 4.0))), 1)
    n_vars = max(1, min(3, int(variations or 1)))
    endpoint = (api_url or os.environ.get("SFX_CLOUD_API_URL") or "https://api.elevenlabs.io/v1/sound-generation").strip()

    import ssl
    ctx = None
    if endpoint.startswith("https://"):
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = ssl.create_default_context()

    takes = []
    for v_idx in range(n_vars):
        if progress:
            progress("cloud_gen", v_idx + 1, n_vars + 1)
        payload = json.dumps({
            "text": p_clean,
            "duration_seconds": dur_s,
            "prompt_influence": round(min(0.75, 0.42 + 0.08 * v_idx), 2),
        }).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "xi-api-key": key,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg, audio/wav, */*",
                "User-Agent": "SearchFX-Studio/2.5",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
                audio_bytes = resp.read()
        except urllib.error.HTTPError as he:
            detail = ""
            try:
                err_b = he.read().decode("utf-8", "replace")
                err_j = json.loads(err_b)
                detail = ((err_j.get("detail") or {}).get("message") if isinstance(err_j.get("detail"), dict)
                          else str(err_j.get("detail") or err_j.get("error") or ""))
            except Exception:
                pass
            raise RuntimeError("Cloud SFX API returned HTTP %d%s" % (he.code, (": " + detail) if detail else ""))
        except Exception as e:
            raise RuntimeError("Cloud SFX request failed: %s" % e)

        st_48k = _decode_audio_bytes_to_48k(audio_bytes)
        takes.append(_write_staged_take(
            st_48k, p_clean, dur_s,
            engine_id="cloud_byok", engine_label="Cloud Studio",
            recipe="ElevenLabs Sound Effects v2 · %.1fs · 48 kHz 24-bit Master" % dur_s,
            out_dir=out_dir, idx=v_idx,
        ))

    if progress:
        progress("done", n_vars + 1, n_vars + 1)
    return takes


def _decode_audio_bytes_to_48k(raw_bytes):
    if not raw_bytes or len(raw_bytes) < 44:
        raise RuntimeError("Cloud SFX response returned empty audio.")
    if sf is not None:
        try:
            data, sr = sf.read(io.BytesIO(raw_bytes), dtype="float32", always_2d=True)
            return _resample_stereo(data, sr, TARGET_SR)
        except Exception:
            pass
    # Fallback via ffmpeg for compressed MP3 streams if libsndfile lacks MP3 codec on an older machine
    import spotter as SP
    ff = SP.find_ffmpeg()
    if not ff:
        raise RuntimeError("Could not decode returned audio stream (ffmpeg not found).")
    with tempfile.TemporaryDirectory(prefix="sfx-cloud-") as td:
        in_p = os.path.join(td, "in.audio")
        out_p = os.path.join(td, "out.wav")
        with open(in_p, "wb") as f:
            f.write(raw_bytes)
        subprocess.check_call(
            [ff, "-y", "-v", "error", "-i", in_p, "-ar", str(TARGET_SR), "-ac", "2", out_p],
            **L.subproc_kw(background=True),
        )
        data, sr = sf.read(out_p, dtype="float32", always_2d=True)
        return _resample_stereo(data, sr, TARGET_SR)


# ================================================================== Isolated Subprocess CLI (`--sfx-run sfxgen`)
def main(argv=None):
    ap = argparse.ArgumentParser(prog="sfxgen")
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--duration", type=float, default=4.0)
    ap.add_argument("--variations", type=int, default=1)
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--seed", type=int, default=-1)
    ap.add_argument("--model-dir", default="")
    ap.add_argument("--staging-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    def _emit(phase, done, total):
        print("@@" + json.dumps({"phase": phase, "done": int(done), "total": int(total)}), flush=True)

    mdir = args.model_dir or sfxgen_model_dir()
    os.makedirs(args.staging_dir, exist_ok=True)
    takes = generate_local_onnx_sfx(
        model_dir=mdir,
        prompt=args.prompt,
        duration_s=args.duration,
        variations=args.variations,
        seed=args.seed,
        steps=args.steps,
        out_dir=args.staging_dir,
        progress=_emit,
    )
    L.write_json(args.out, {"ok": True, "takes": takes})


if __name__ == "__main__":
    main()
