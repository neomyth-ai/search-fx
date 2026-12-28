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


def _write_staged_take(pcm_48k, prompt, duration_s, engine_id, engine_label, recipe, out_dir, idx=0):
    arr, peaks, peak_offset = _master_and_analyze_pcm(
        pcm_48k,
        fade_in_s=(0.08 if duration_s >= 6.0 else 0.005),
        fade_out_s=(0.24 if duration_s >= 6.0 else 0.075),
    )
    take_id = "gen_" + uuid.uuid4().hex[:10]
    slug = _clean_slug(prompt)
    fname = "%s__%s_%d_%s.wav" % (slug, engine_id, idx + 1, take_id[-4:])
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


def forge_hybrid_sfx(index, prompt, duration_s=4.0, variations=3, out_dir="", progress=None):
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

    if progress:
        progress("search", 1, 4)

    # Search 3 complementary sub-queries across SFX records
    q_attack = p_clean if is_bed else (p_clean + " sharp impact attack close")
    q_body = (p_clean + " deep atmosphere texture") if is_bed else (p_clean + " heavy body weight punch")
    q_tail = (p_clean + " air room wind resonance") if is_bed else (p_clean + " resonance tail debris decay")

    pool_a = index.search(q_attack, k=18, filters={"mode": "sfx"})
    pool_b = index.search(q_body, k=18, filters={"mode": "sfx"})
    pool_c = index.search(q_tail, k=18, filters={"mode": "sfx"})
    combined = []
    seen_paths = set()
    for pool in (pool_a, pool_b, pool_c):
        for hit in pool:
            r_idx = hit.get("i") if isinstance(hit, dict) else None
            if r_idx is None or not (0 <= r_idx < len(index.recs)):
                continue
            rec = index.recs[r_idx]
            rp = index.path(rec)
            if rp and os.path.isfile(rp) and rp not in seen_paths:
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
            takes_k.append(_write_staged_take(
                st_48k, item["prompt"], item["dur_s"],
                engine_id="local_ai", engine_label="Local AI",
                recipe="Offline Stable Audio 3 SFX · %d steps · Seed %d" % (n_steps, u_seed),
                out_dir=out_dir, idx=v_idx,
            ))
        out_map[item["key"]] = takes_k
    del dec_sess
    return out_map


_GENERIC_PROMPT_WORDS = {
    "sound", "effect", "sfx", "audio", "clean", "subtle", "sharp", "soft", "heavy",
    "deep", "big", "fast", "slow", "short", "long", "close", "distant", "ambient",
    "background", "room", "tone", "hit", "impact", "foley", "transition", "and",
    "with", "the", "for", "from", "into", "over", "under", "cut", "shot", "scene",
}


def apply_style_to_sfx_prompt(prompt, lane="hits", style_profile=None):
    """Steer any AI or Hybrid Forger prompt using the active Sound Design Skill's sonic directive."""
    p = str(prompt or "cinematic sound effect").strip()
    if not style_profile or not isinstance(style_profile, dict):
        return p
    directive = str(style_profile.get("ai_directive") or "").strip()
    if not directive:
        return p
    # Avoid duplicating directive if already appended by In-Out Video Analyzer
    low_p = p.lower()
    if directive[:24].lower() in low_p:
        return p
    lane_prefix = {
        "foley": "close tactile foley: ",
        "ambience": "continuous environmental ambience: ",
        "transitions": "cinematic cut transition: ",
        "hits": "",
    }.get(str(lane or "hits").lower(), "")
    return "%s%s, %s" % (lane_prefix, p, directive)


def evaluate_offline_cue_appropriateness(cue, style_profile=None):
    """Audit whether the offline library candidate placed on `cue` is truly appropriate for the shot & active
    Sound Design Skill. Returns `(is_appropriate, reason_if_not)`.
    Inappropriate offline SFX or foley cues are automatically replaced by the onboarded Local AI model!"""
    cands = cue.get("candidates") or []
    if not cands:
        return False, "no offline match found"
    top = cands[0]
    ln = str(cue.get("lane") or "hits").lower()
    cand_text = ("%s %s" % (top.get("name") or "", top.get("rel") or "")).lower()

    # 1. Sound Design Skill Taboo / Era / Restraint check
    inapp_terms = set((style_profile or {}).get("inappropriate_terms") or ())
    if inapp_terms:
        cand_toks = set(re.findall(r"[a-z0-9_]{3,}", cand_text))
        for bad in inapp_terms:
            b_clean = str(bad).strip().lower()
            if b_clean and (b_clean in cand_toks or b_clean in cand_text):
                return False, "clashes with %s restraint (%s)" % ((style_profile or {}).get("short_name") or "style", b_clean)

    # 2. Repetitive over-reuse fatigue (>= 2 prior placements of the exact same offline WAV on this cut)
    if int(cue.get("_prior_reuse") or 0) >= 2:
        return False, "offline file over-reused on timeline"

    # 3. Duration / envelope appropriateness for continuous foley & ambience portions
    span = max(0.25, float(cue.get("end") or 2.0) - float(cue.get("start") or 0.0))
    cand_dur = float(top.get("dur") or 0.0)
    if ln in ("foley", "ambience") and span >= 1.5 and 0.0 < cand_dur < min(0.55, span * 0.32):
        return False, "offline clip too short (%.2fs) for %.1fs %s portion" % (cand_dur, span, ln)

    # 4. Acoustic & semantic confidence + material/action alignment
    snd = float(top.get("sound") or 0.0)
    lbl = float(top.get("label") or 0.0)
    kw = float(top.get("kw") or 0.0)
    q_words = {
        w for w in re.findall(r"[a-z]{3,}", str(cue.get("query") or cue.get("label") or "").lower())
        if w not in _GENERIC_PROMPT_WORDS
    }
    cand_words = set(re.findall(r"[a-z]{3,}", cand_text))
    overlap = len(q_words & cand_words)

    # Foley requires concrete physical action/surface alignment or strong CLAP listening score (>= 0.27)
    if ln == "foley":
        if snd >= 0.27 or lbl >= 0.31 or (kw >= 2.6 and overlap >= 1) or overlap >= 2:
            return True, ""
        if overlap == 1 and (snd >= 0.19 or lbl >= 0.22 or kw >= 1.5):
            return True, ""
        return False, "offline foley match lacks physical surface/action fit"

    if snd >= 0.25 or lbl >= 0.29 or kw >= 2.4:
        return True, ""
    if overlap >= 1 and (snd >= 0.17 or lbl >= 0.20 or kw >= 1.1 or (snd == 0.0 and lbl == 0.0)):
        return True, ""
    return False, "weak offline acoustic & keyword match"


def _cue_has_strong_library_match(cue, style_profile=None):
    ok_match, _ = evaluate_offline_cue_appropriateness(cue, style_profile=style_profile)
    return ok_match


def _stem_dedup_key(cue):
    ln = str(cue.get("lane") or "hits").lower()
    base = str(cue.get("label") or cue.get("query") or ln).strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", base).strip("_")
    return "%s::%s" % (ln, slug[:42] or "cue")


def _target_stem_duration(cues_group, lane):
    spans = [max(0.8, float(c.get("end") or 2.0) - float(c.get("start") or 0.0)) for c in cues_group]
    hi = max(spans) if spans else 2.5
    if lane in ("ambience", "music"):
        return round(min(10.0, max(4.5, hi)), 1)
    if lane == "transitions":
        return round(min(5.0, max(1.8, hi + 0.5)), 1)
    return round(min(4.5, max(1.6, hi + 0.4)), 1)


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
            for c in cues:
                if c.get("lane") in ("vo", "music"):
                    continue
                is_app, why_not = evaluate_offline_cue_appropriateness(c, style_profile=style_profile)
                if not is_app:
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

    if eng_use == "forge":
        forge_pref = (style_profile or {}).get("forge_profile") or "balanced"
        for idx_k, k in enumerate(ordered_keys):
            grp = groups[k]
            rep_c = grp[0]
            if progress:
                progress("create_forge", idx_k + 1, len(ordered_keys))
            raw_p = str(rep_c.get("query") or rep_c.get("label") or "cinematic sound effect").strip()
            prompt_k = apply_style_to_sfx_prompt(raw_p, lane=rep_c.get("lane") or "hits", style_profile=style_profile)
            dur_k = _target_stem_duration(grp, rep_c.get("lane") or "hits")
            forged_list = forge_hybrid_sfx(
                index=index, prompt=prompt_k, duration_s=dur_k,
                variations=3, out_dir=stg,
            )
            # Reorder forged variations so Variation #1 matches the Sound Design Skill's character (`heavy` / `crisp` / `balanced`)
            if forge_pref == "heavy" and len(forged_list) >= 2:
                forged_list = [forged_list[1], forged_list[0]]
            elif forge_pref == "crisp" and len(forged_list) >= 3:
                forged_list = [forged_list[2], forged_list[0]]
            else:
                forged_list = forged_list[:2]
            takes_by_key[k] = forged_list
    elif eng_use == "local_ai":
        specs = []
        for k in ordered_keys:
            grp = groups[k]
            rep_c = grp[0]
            raw_p = str(rep_c.get("query") or rep_c.get("label") or "cinematic sound effect").strip()
            specs.append({
                "key": k,
                "prompt": apply_style_to_sfx_prompt(raw_p, lane=rep_c.get("lane") or "hits", style_profile=style_profile),
                "duration_s": _target_stem_duration(grp, rep_c.get("lane") or "hits"),
                "variations": 1,
            })
        takes_by_key = generate_local_onnx_sfx_batch(
            model_dir=model_dir or sfxgen_model_dir(data_root),
            stem_specs=specs, steps=8, out_dir=stg, progress=progress,
        )
    else:  # cloud_byok
        for idx_k, k in enumerate(ordered_keys):
            grp = groups[k]
            rep_c = grp[0]
            if progress:
                progress("create_cloud", idx_k + 1, len(ordered_keys))
            raw_p = str(rep_c.get("query") or rep_c.get("label") or "cinematic sound effect").strip()
            prompt_k = apply_style_to_sfx_prompt(raw_p, lane=rep_c.get("lane") or "hits", style_profile=style_profile)
            dur_k = _target_stem_duration(grp, rep_c.get("lane") or "hits")
            takes_by_key[k] = generate_cloud_byok_sfx(
                api_key=elevenlabs_key, prompt=prompt_k, duration_s=dur_k,
                variations=1, out_dir=stg,
            )

    created_cues = 0
    created_stems = 0
    for k in ordered_keys:
        t_list = takes_by_key.get(k) or []
        if not t_list:
            continue
        grp = groups[k]
        rep_title = str(grp[0].get("label") or grp[0].get("query") or "Created_SFX").strip()
        cands_new = []
        for v_i, tk in enumerate(t_list):
            title_use = rep_title if v_i == 0 else ("%s_v%d" % (rep_title, v_i + 1))
            saved_p = persist_take_to_generated_library(tk, data_root, custom_title=title_use)
            cands_new.append(take_to_spot_candidate(tk, saved_p))
        created_stems += len(cands_new)
        for c_idx_in_grp, c_obj in enumerate(grp):
            existing = list(c_obj.get("candidates") or [])
            # Rotate primary variation across repeated occurrences when >1 variation exists so consecutive hits never sound robotic!
            rot = c_idx_in_grp % len(cands_new)
            rotated = cands_new[rot:] + cands_new[:rot]
            c_obj["candidates"] = rotated + existing
            c_obj["selected"] = 0
            c_obj["created_by"] = eng_use
            if id(c_obj) in cue_reasons:
                c_obj["auto_replaced_reason"] = cue_reasons[id(c_obj)]
            created_cues += 1

    return {
        "created_stems": created_stems,
        "created_cues": created_cues,
        "engine_used": eng_use,
    }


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
