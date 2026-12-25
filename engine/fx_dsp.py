"""SearchFX Studio v2.3.0 — 8-Module 48 kHz Float64 Sound-Design & FX DSP Engine.

Provides 100% parity between live WebAudio preview, in-studio 48 kHz 24-bit broadcast mastering,
and Premiere Pro (.xml) / DaVinci Resolve (.fcpxml) Wet-FX + Muted-Dry timeline exports (Option 2A),
while never modifying any user library audio file on disk.
"""
import copy
import math
import os
import shutil
import threading

import numpy as np

try:
    import soundfile as sf
except Exception:
    sf = None

import sfxlib as L

_IR_CACHE = {}
_IR_LOCK = threading.Lock()

# ------------------------------------------------------------------ 1. Physical Reverb Spaces & Worldizers
REVERB_SPACES = {
    "small_room": {"label": "Small Room",    "base_decay": 0.42, "predelay_ms": 6.0,  "damp": 0.42, "er_ms": (7, 13, 21, 31)},
    "tile_bath":  {"label": "Tile Bathroom", "base_decay": 0.78, "predelay_ms": 4.0,  "damp": 0.14, "er_ms": (4, 8, 13, 19, 27)},
    "car":        {"label": "Car Interior",  "base_decay": 0.22, "predelay_ms": 2.5,  "damp": 0.74, "er_ms": (3, 6, 10, 15)},
    "street":     {"label": "Urban Alley",   "base_decay": 0.95, "predelay_ms": 22.0, "damp": 0.36, "er_ms": (19, 38, 63, 94)},
    "forest":     {"label": "Forest Woods",  "base_decay": 1.25, "predelay_ms": 26.0, "damp": 0.58, "er_ms": (22, 43, 68, 102)},
    "stone_hall": {"label": "Stone Hall",    "base_decay": 1.95, "predelay_ms": 18.0, "damp": 0.32, "er_ms": (14, 29, 47, 71, 98)},
    "cathedral":  {"label": "Temple / Vault","base_decay": 3.10, "predelay_ms": 28.0, "damp": 0.38, "er_ms": (21, 44, 73, 109, 148)},
    "canyon":     {"label": "Vast Canyon",   "base_decay": 3.80, "predelay_ms": 58.0, "damp": 0.48, "er_ms": (52, 112, 178, 254)},
    "plate":      {"label": "Studio Plate",  "base_decay": 1.55, "predelay_ms": 8.0,  "damp": 0.20, "er_ms": (5, 11, 18, 26)},
}

WORLDIZER_MODES = {
    "none":          {"label": "None (Direct)"},
    "next_room":     {"label": "Next Room / Door",  "hp": 65.0,  "lp": 720.0,  "res_hz": 240.0,  "res_db": 4.0,  "drive": 0.04},
    "car_trunk":     {"label": "Inside Trunk / Box","hp": 80.0,  "lp": 540.0,  "res_hz": 165.0,  "res_db": 5.5,  "drive": 0.06},
    "cell_phone":    {"label": "Phone Speaker",     "hp": 430.0, "lp": 3400.0, "res_hz": 1450.0, "res_db": 5.0,  "drive": 0.20},
    "walkie":        {"label": "Walkie-Talkie",     "hp": 580.0, "lp": 2700.0, "res_hz": 1650.0, "res_db": 7.0,  "drive": 0.42},
    "vintage_radio": {"label": "Vintage Radio",     "hp": 320.0, "lp": 4100.0, "res_hz": 1150.0, "res_db": 4.5,  "drive": 0.26},
    "megaphone":     {"label": "PA / Megaphone",    "hp": 520.0, "lp": 3900.0, "res_hz": 2050.0, "res_db": 8.0,  "drive": 0.36},
    "helmet":        {"label": "Helmet / Visor POV","hp": 110.0, "lp": 1350.0, "res_hz": 380.0,  "res_db": 5.0,  "drive": 0.08},
    "underwater":    {"label": "Underwater",        "hp": 40.0,  "lp": 460.0,  "res_hz": 210.0,  "res_db": 6.0,  "drive": 0.03},
}

DEFAULT_FX_CHAIN = {
    "enabled": True,
    "preset": "clean",
    # 1. Pitch & Reverse
    "reverse": False,
    "pitch_st": 0.0,          # -12.0 .. +12.0 semitones
    # 2. Worldizer
    "worldizer": "none",
    "world_amt": 0.85,        # 0.0 .. 1.0
    # 3. 3-Band Visual Parametric EQ
    "eq_on": False,
    "eq_low_cut_hz": 20.0,    # 20 .. 1200 Hz
    "eq_mid_hz": 1600.0,      # 150 .. 8000 Hz
    "eq_mid_db": 0.0,         # -15 .. +15 dB
    "eq_high_cut_hz": 20000.0,# 400 .. 20000 Hz
    # 4. Impact Punch, Sub-Bass & Tape Saturation
    "punch_on": False,
    "transient_db": 0.0,      # -9 .. +9 dB
    "sub_bass": 0.0,          # 0.0 .. 1.0
    "tape_drive": 0.0,        # 0.0 .. 1.0
    # 5. Dynamics (Compressor & Noise Gate)
    "dyn_on": False,
    "comp_amt": 0.0,          # 0.0 .. 1.0
    "gate_db": -80.0,         # -80 (off) .. -24 dB
    # 6. Stereo / Ping-Pong Tape Echo
    "echo_on": False,
    "echo_ms": 260.0,         # 25 .. 1200 ms
    "echo_feedback": 0.32,    # 0.0 .. 0.85
    "echo_mix": 0.24,         # 0.0 .. 1.0
    "echo_tone_hz": 3400.0,   # 600 .. 12000 Hz
    "echo_pingpong": True,
    # 7. Physical Space / Convolution Reverb
    "rev_on": False,
    "rev_space": "stone_hall",
    "rev_decay": 1.65,        # 0.15 .. 6.0 s
    "rev_predelay_ms": 18.0,  # 0 .. 120 ms
    "rev_damp": 0.35,         # 0.0 (bright) .. 1.0 (warm)
    "rev_mix": 0.28,          # 0.0 .. 1.0
    "tail_extend": True,
    # 8. Stereo Stage
    "pan": 0.0,               # -1.0 .. +1.0
    "stereo_width": 1.0,      # 0.0 .. 2.0
}

STORY_FX_PRESETS = [
    {"id": "clean",          "name": "Clean Dry",       "cat": "Studio",  "fx": {}},
    {"id": "next_room",      "name": "Next-Room Door",  "cat": "World",   "fx": {
        "worldizer": "next_room", "world_amt": 0.88,
        "rev_on": True, "rev_space": "small_room", "rev_decay": 0.55, "rev_damp": 0.68, "rev_mix": 0.24,
    }},
    {"id": "cell_phone",     "name": "Phone Speaker",   "cat": "World",   "fx": {
        "worldizer": "cell_phone", "world_amt": 0.92, "dyn_on": True, "comp_amt": 0.45, "stereo_width": 0.25,
    }},
    {"id": "walkie",         "name": "Walkie-Talkie",   "cat": "World",   "fx": {
        "worldizer": "walkie", "world_amt": 0.95, "punch_on": True, "tape_drive": 0.35,
        "dyn_on": True, "comp_amt": 0.60, "stereo_width": 0.0,
    }},
    {"id": "temple_echo",    "name": "Temple Vault",    "cat": "Space",   "fx": {
        "rev_on": True, "rev_space": "cathedral", "rev_decay": 2.85, "rev_predelay_ms": 26.0, "rev_damp": 0.36, "rev_mix": 0.38,
        "echo_on": True, "echo_ms": 340.0, "echo_feedback": 0.28, "echo_mix": 0.18, "echo_tone_hz": 2800.0, "echo_pingpong": True,
        "tail_extend": True,
    }},
    {"id": "dream_flashback","name": "Dream Flashback", "cat": "Space",   "fx": {
        "eq_on": True, "eq_low_cut_hz": 175.0, "eq_mid_hz": 2200.0, "eq_mid_db": -2.5, "eq_high_cut_hz": 5800.0,
        "echo_on": True, "echo_ms": 420.0, "echo_feedback": 0.52, "echo_mix": 0.34, "echo_tone_hz": 2100.0, "echo_pingpong": True,
        "rev_on": True, "rev_space": "canyon", "rev_decay": 3.60, "rev_predelay_ms": 38.0, "rev_damp": 0.52, "rev_mix": 0.46,
        "stereo_width": 1.45, "tail_extend": True,
    }},
    {"id": "slap_alley",     "name": "Alley Slapback",  "cat": "Space",   "fx": {
        "echo_on": True, "echo_ms": 118.0, "echo_feedback": 0.22, "echo_mix": 0.28, "echo_tone_hz": 3800.0, "echo_pingpong": False,
        "rev_on": True, "rev_space": "street", "rev_decay": 0.95, "rev_predelay_ms": 18.0, "rev_damp": 0.35, "rev_mix": 0.22,
    }},
    {"id": "sub_impact",     "name": "Cinema Sub Hit",  "cat": "Design",  "fx": {
        "punch_on": True, "transient_db": 5.5, "sub_bass": 0.68, "tape_drive": 0.24,
        "dyn_on": True, "comp_amt": 0.34,
        "rev_on": True, "rev_space": "stone_hall", "rev_decay": 1.35, "rev_damp": 0.44, "rev_mix": 0.18,
    }},
    {"id": "reverse_riser",  "name": "Reverse Riser",   "cat": "Design",  "fx": {
        "reverse": True,
        "rev_on": True, "rev_space": "plate", "rev_decay": 1.45, "rev_damp": 0.25, "rev_mix": 0.26,
        "stereo_width": 1.35, "tail_extend": True,
    }},
    {"id": "helmet_pov",     "name": "Helmet POV",      "cat": "World",   "fx": {
        "worldizer": "helmet", "world_amt": 0.86,
        "rev_on": True, "rev_space": "car", "rev_decay": 0.26, "rev_damp": 0.72, "rev_mix": 0.25,
        "punch_on": True, "sub_bass": 0.22,
    }},
    {"id": "underwater",     "name": "Underwater",      "cat": "World",   "fx": {
        "worldizer": "underwater", "world_amt": 0.94,
        "eq_on": True, "eq_low_cut_hz": 35.0, "eq_high_cut_hz": 520.0,
        "rev_on": True, "rev_space": "canyon", "rev_decay": 2.10, "rev_damp": 0.88, "rev_mix": 0.34,
    }},
    {"id": "tape_warmth",    "name": "Analog Tape",     "cat": "Studio",  "fx": {
        "punch_on": True, "tape_drive": 0.38, "sub_bass": 0.16,
        "eq_on": True, "eq_low_cut_hz": 42.0, "eq_mid_hz": 2400.0, "eq_mid_db": 1.8, "eq_high_cut_hz": 14500.0,
        "dyn_on": True, "comp_amt": 0.28,
    }},
]


def _clamp(val, lo, hi, fallback):
    try:
        v = float(val)
        if math.isnan(v) or math.isinf(v):
            return fallback
        return max(lo, min(hi, v))
    except (TypeError, ValueError):
        return fallback


def normalize_fx_chain(fx=None, legacy_cue=None):
    """Normalize a clip or track FX dictionary while upgrading legacy v2.2 space/pan/distance seamlessly."""
    out = copy.deepcopy(DEFAULT_FX_CHAIN)
    raw = fx if isinstance(fx, dict) else {}

    # Migrate legacy v2.2 cue fields when explicit fx hasn't overridden them yet
    if isinstance(legacy_cue, dict) and not raw:
        sp_leg = str(legacy_cue.get("space") or "dry").strip().lower()
        if sp_leg and sp_leg != "dry" and sp_leg in REVERB_SPACES:
            spec = REVERB_SPACES[sp_leg]
            out["rev_on"] = True
            out["rev_space"] = sp_leg
            out["rev_decay"] = spec["base_decay"]
            out["rev_predelay_ms"] = spec["predelay_ms"]
            out["rev_damp"] = spec["damp"]
            out["rev_mix"] = 0.26
        dist_leg = _clamp(legacy_cue.get("distance"), 0.0, 1.0, 0.0)
        if dist_leg > 0.02:
            out["eq_on"] = True
            out["eq_high_cut_hz"] = round(max(650.0, 19000.0 * (0.058 ** dist_leg)), 1)
        out["pan"] = round(_clamp(legacy_cue.get("pan"), -1.0, 1.0, 0.0), 3)

    if "enabled" in raw:
        out["enabled"] = bool(raw["enabled"])
    if "preset" in raw:
        out["preset"] = str(raw.get("preset") or "custom").strip()[:40]
    if "reverse" in raw:
        out["reverse"] = bool(raw["reverse"])
    out["pitch_st"] = round(_clamp(raw.get("pitch_st", out["pitch_st"]), -12.0, 12.0, 0.0), 2)

    wm = str(raw.get("worldizer", out["worldizer"]) or "none").strip().lower()
    out["worldizer"] = wm if wm in WORLDIZER_MODES else "none"
    out["world_amt"] = round(_clamp(raw.get("world_amt", out["world_amt"]), 0.0, 1.0, 0.85), 3)

    if "eq_on" in raw:
        out["eq_on"] = bool(raw["eq_on"])
    out["eq_low_cut_hz"] = round(_clamp(raw.get("eq_low_cut_hz", out["eq_low_cut_hz"]), 20.0, 1200.0, 20.0), 1)
    out["eq_mid_hz"] = round(_clamp(raw.get("eq_mid_hz", out["eq_mid_hz"]), 150.0, 8000.0, 1600.0), 1)
    out["eq_mid_db"] = round(_clamp(raw.get("eq_mid_db", out["eq_mid_db"]), -15.0, 15.0, 0.0), 2)
    out["eq_high_cut_hz"] = round(_clamp(raw.get("eq_high_cut_hz", out["eq_high_cut_hz"]), 400.0, 20000.0, 20000.0), 1)

    if "punch_on" in raw:
        out["punch_on"] = bool(raw["punch_on"])
    out["transient_db"] = round(_clamp(raw.get("transient_db", out["transient_db"]), -9.0, 9.0, 0.0), 2)
    out["sub_bass"] = round(_clamp(raw.get("sub_bass", out["sub_bass"]), 0.0, 1.0, 0.0), 3)
    out["tape_drive"] = round(_clamp(raw.get("tape_drive", out["tape_drive"]), 0.0, 1.0, 0.0), 3)

    if "dyn_on" in raw:
        out["dyn_on"] = bool(raw["dyn_on"])
    out["comp_amt"] = round(_clamp(raw.get("comp_amt", out["comp_amt"]), 0.0, 1.0, 0.0), 3)
    out["gate_db"] = round(_clamp(raw.get("gate_db", out["gate_db"]), -80.0, -24.0, -80.0), 1)

    if "echo_on" in raw:
        out["echo_on"] = bool(raw["echo_on"])
    out["echo_ms"] = round(_clamp(raw.get("echo_ms", out["echo_ms"]), 25.0, 1200.0, 260.0), 1)
    out["echo_feedback"] = round(_clamp(raw.get("echo_feedback", out["echo_feedback"]), 0.0, 0.85, 0.32), 3)
    out["echo_mix"] = round(_clamp(raw.get("echo_mix", out["echo_mix"]), 0.0, 1.0, 0.24), 3)
    out["echo_tone_hz"] = round(_clamp(raw.get("echo_tone_hz", out["echo_tone_hz"]), 600.0, 12000.0, 3400.0), 1)
    if "echo_pingpong" in raw:
        out["echo_pingpong"] = bool(raw["echo_pingpong"])

    if "rev_on" in raw:
        out["rev_on"] = bool(raw["rev_on"])
    rsp = str(raw.get("rev_space", out["rev_space"]) or "stone_hall").strip().lower()
    out["rev_space"] = rsp if rsp in REVERB_SPACES else "stone_hall"
    out["rev_decay"] = round(_clamp(raw.get("rev_decay", out["rev_decay"]), 0.15, 6.0, 1.65), 2)
    out["rev_predelay_ms"] = round(_clamp(raw.get("rev_predelay_ms", out["rev_predelay_ms"]), 0.0, 120.0, 18.0), 1)
    out["rev_damp"] = round(_clamp(raw.get("rev_damp", out["rev_damp"]), 0.0, 1.0, 0.35), 3)
    out["rev_mix"] = round(_clamp(raw.get("rev_mix", out["rev_mix"]), 0.0, 1.0, 0.28), 3)
    if "tail_extend" in raw:
        out["tail_extend"] = bool(raw["tail_extend"])

    out["pan"] = round(_clamp(raw.get("pan", out["pan"]), -1.0, 1.0, 0.0), 3)
    out["stereo_width"] = round(_clamp(raw.get("stereo_width", out["stereo_width"]), 0.0, 2.0, 1.0), 3)
    return out


def preset_fx_chain(preset_id, custom_presets=None):
    pid = str(preset_id or "clean").strip()
    for p in STORY_FX_PRESETS:
        if p["id"] == pid:
            fx = normalize_fx_chain(p["fx"])
            fx["preset"] = pid
            return fx
    for p in (custom_presets or []):
        if isinstance(p, dict) and p.get("id") == pid:
            fx = normalize_fx_chain(p.get("fx"))
            fx["preset"] = pid
            return fx
    return normalize_fx_chain({})


def active_fx_modules(fx):
    """Return list of human-readable module badges currently active on an FX chain."""
    c = normalize_fx_chain(fx)
    if not c.get("enabled", True):
        return []
    mods = []
    if c["reverse"]:
        mods.append("Reverse")
    if abs(c["pitch_st"]) >= 0.05:
        mods.append("%+.1fst" % c["pitch_st"] if c["pitch_st"] % 1 else "%+dst" % int(c["pitch_st"]))
    if c["worldizer"] != "none" and c["world_amt"] > 0.03:
        mods.append(WORLDIZER_MODES[c["worldizer"]]["label"])
    if c["eq_on"] and (c["eq_low_cut_hz"] > 24.0 or c["eq_high_cut_hz"] < 19200.0 or abs(c["eq_mid_db"]) >= 0.25):
        mods.append("EQ")
    if c["punch_on"] and (abs(c["transient_db"]) >= 0.25 or c["sub_bass"] > 0.03 or c["tape_drive"] > 0.03):
        mods.append("Punch")
    if c["dyn_on"] and (c["comp_amt"] > 0.03 or c["gate_db"] > -78.0):
        mods.append("Dyn")
    if c["echo_on"] and c["echo_mix"] > 0.02:
        mods.append("Echo")
    if c["rev_on"] and c["rev_mix"] > 0.02:
        mods.append(REVERB_SPACES[c["rev_space"]]["label"])
    if abs(c["pan"]) >= 0.04:
        mods.append(("L%d" % abs(int(round(c["pan"] * 100)))) if c["pan"] < 0 else ("R%d" % int(round(c["pan"] * 100))))
    if abs(c["stereo_width"] - 1.0) >= 0.06:
        mods.append("%d%% Wide" % int(round(c["stereo_width"] * 100)))
    return mods


def has_active_fx(fx):
    return len(active_fx_modules(fx)) > 0


def compute_fx_tail_seconds(fx):
    """Extra decay tail duration needed so reverb and echo never chop abruptly at the clip edge."""
    c = normalize_fx_chain(fx)
    if not c.get("enabled", True) or not c.get("tail_extend", True):
        return 0.0
    tail = 0.0
    if c["rev_on"] and c["rev_mix"] > 0.02:
        tail = max(tail, float(c["rev_decay"]) * 0.92 + (float(c["rev_predelay_ms"]) / 1000.0))
    if c["echo_on"] and c["echo_mix"] > 0.02:
        repeats = 1.5 + 5.5 * float(c["echo_feedback"])
        tail = max(tail, (float(c["echo_ms"]) / 1000.0) * repeats)
    return round(min(4.8, max(0.0, tail)), 3)


# ------------------------------------------------------------------ 2. Float64 DSP Primitives
def _fft_filter_stereo(buf, sr, curve_fn):
    n = len(buf)
    if n < 16:
        return buf
    nfft = 1 << int(math.ceil(math.log2(max(32, n))))
    freqs = np.fft.rfftfreq(nfft, d=1.0 / float(sr))
    h = np.asarray(curve_fn(freqs), dtype=np.float64)
    out = np.empty_like(buf, dtype=np.float32)
    for ch in range(buf.shape[1]):
        spec = np.fft.rfft(buf[:, ch].astype(np.float64), n=nfft)
        y = np.fft.irfft(spec * h, n=nfft)[:n]
        out[:, ch] = y.astype(np.float32)
    return out


def _smooth_env_frames(frames, hop_s, atk_s, rel_s):
    out = np.empty_like(frames, dtype=np.float64)
    a_atk = math.exp(-hop_s / max(0.0005, atk_s))
    a_rel = math.exp(-hop_s / max(0.001, rel_s))
    cur = float(frames[0]) if len(frames) else 0.0
    for i in range(len(frames)):
        x = float(frames[i])
        cur = a_atk * cur + (1.0 - a_atk) * x if x > cur else a_rel * cur + (1.0 - a_rel) * x
        out[i] = cur
    return out


def _build_reverb_ir(space_id, decay_s, predelay_ms, damp, sr=48000):
    sp = REVERB_SPACES.get(space_id, REVERB_SPACES["stone_hall"])
    q_decay = round(max(0.15, min(6.0, float(decay_s))), 2)
    q_pre = round(max(0.0, min(120.0, float(predelay_ms))), 1)
    q_damp = round(max(0.0, min(1.0, float(damp))), 2)
    key = (space_id, q_decay, q_pre, q_damp, int(sr))
    with _IR_LOCK:
        if key in _IR_CACHE:
            return _IR_CACHE[key]
        n = max(128, int(round((q_decay + (q_pre / 1000.0) + 0.08) * sr)))
        rng = np.random.default_rng((abs(hash(space_id)) + int(q_decay * 100)) % (2 ** 31))
        t = np.arange(n, dtype=np.float64) / float(sr)
        pre_s = q_pre / 1000.0
        pre_idx = min(n - 1, int(round(pre_s * sr)))
        env = np.exp(-6.9078 * np.maximum(0.0, t - pre_s) / max(0.08, q_decay))
        env[:pre_idx] = 0.0
        nl = rng.standard_normal(n) * env
        nr = rng.standard_normal(n) * env

        # Air absorption damping (0.0 = bright 11 kHz plate -> 1.0 = warm 1.5 kHz stone/water)
        freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
        fc = 11500.0 * ((1500.0 / 11500.0) ** q_damp)
        lp = (1.0 / np.sqrt(1.0 + (freqs / fc) ** 4)) * (1.0 / np.sqrt(1.0 + (85.0 / np.maximum(1.0, freqs)) ** 4))
        ir_l = np.fft.irfft(np.fft.rfft(nl) * lp, n=n)
        ir_r = np.fft.irfft(np.fft.rfft(nr) * lp, n=n)

        # Scaled stereo early reflections
        scale_er = max(0.45, min(2.0, q_decay / max(0.2, sp["base_decay"])))
        for idx_er, ms in enumerate(sp.get("er_ms") or ()):
            pos = int(round(((q_pre * 0.35 + ms * scale_er) / 1000.0) * sr))
            if 0 <= pos < n:
                amp = 0.38 * (0.76 ** idx_er)
                if idx_er % 2 == 0:
                    ir_l[pos] += amp
                    ir_r[min(n - 1, pos + 19)] += amp * 0.72
                else:
                    ir_r[pos] += amp
                    ir_l[min(n - 1, pos + 23)] += amp * 0.72

        ir = np.stack([ir_l.astype(np.float32), ir_r.astype(np.float32)], axis=1)
        energy = float(np.sqrt(np.sum(ir.astype(np.float64) ** 2) / 2.0 + 1e-12))
        if energy > 1e-7:
            ir *= float(0.72 / energy)
        if len(_IR_CACHE) > 48:
            _IR_CACHE.clear()
        _IR_CACHE[key] = ir
        return ir


def _convolve_reverb_stereo(buf, ir):
    n_x = len(buf)
    n_h = len(ir)
    n_out = n_x + n_h - 1
    nfft = 1 << int(math.ceil(math.log2(max(32, n_out))))
    out = np.zeros((n_out, 2), dtype=np.float32)
    for ch in range(2):
        X = np.fft.rfft(buf[:, ch].astype(np.float64), n=nfft)
        H = np.fft.rfft(ir[:, ch].astype(np.float64), n=nfft)
        out[:, ch] = np.fft.irfft(X * H, n=nfft)[:n_out].astype(np.float32)
    return out


# ------------------------------------------------------------------ 3. Complete 8-Module FX Chain Processor
def render_fx_chain_stereo(pcm, sr, fx, allow_tail=True):
    """Apply all 8 sound-design FX modules to a 2-channel float32 buffer at `sr` Hz."""
    if pcm is None or len(pcm) == 0:
        return pcm
    c = normalize_fx_chain(fx)
    if not c.get("enabled", True) or not has_active_fx(c):
        return pcm

    buf = pcm.astype(np.float32, copy=True)
    if buf.ndim == 1:
        buf = np.stack([buf, buf], axis=1)
    elif buf.shape[1] == 1:
        buf = np.repeat(buf, 2, axis=1)

    # Module 1A: 1-Click Reverse (Whoosh / Riser Builder)
    if c["reverse"]:
        buf = buf[::-1].copy()

    # Module 1B: Varispeed Pitch Shift (-12 .. +12 semitones)
    if abs(c["pitch_st"]) >= 0.05 and len(buf) > 4:
        ratio = float(2.0 ** (c["pitch_st"] / 12.0))
        n_new = max(8, int(round(len(buf) / ratio)))
        xp = np.linspace(0.0, 1.0, len(buf), dtype=np.float64)
        xq = np.linspace(0.0, 1.0, n_new, dtype=np.float64)
        buf = np.stack([
            np.interp(xq, xp, buf[:, 0]).astype(np.float32),
            np.interp(xq, xp, buf[:, 1]).astype(np.float32),
        ], axis=1)

    # Module 5: Dynamics (Noise Gate + Smooth Optical Punch Compressor)
    if c["dyn_on"] and len(buf) >= 64:
        hop = max(32, int(round(0.006 * sr)))
        n_f = max(1, int(math.ceil(len(buf) / float(hop))))
        pad = n_f * hop - len(buf)
        padded = np.pad(buf, ((0, pad), (0, 0))) if pad > 0 else buf
        mono_sq = np.mean(padded.reshape(n_f, hop, 2).astype(np.float64) ** 2, axis=(1, 2))
        rms_db = 10.0 * np.log10(np.maximum(1e-10, mono_sq))
        gain_f = np.zeros(n_f, dtype=np.float64)

        if c["gate_db"] > -78.0:
            below = np.maximum(0.0, float(c["gate_db"]) - rms_db)
            gate_att = -np.minimum(36.0, below * 1.8)
            gain_f += _smooth_env_frames(gate_att, hop / float(sr), 0.003, 0.065)

        if c["comp_amt"] > 0.03:
            amt = float(c["comp_amt"])
            thresh = -12.0 - 16.0 * amt
            ratio = 1.5 + 5.5 * amt
            over = np.maximum(0.0, rms_db - thresh)
            comp_gr = -over * (1.0 - (1.0 / ratio))
            sm_gr = _smooth_env_frames(comp_gr, hop / float(sr), 0.008, 0.090)
            makeup = (0.38 * (12.0 * amt))
            gain_f += sm_gr + makeup

        g_lin = np.interp(
            np.arange(len(buf), dtype=np.float64),
            np.linspace(0.0, len(buf) - 1, n_f, dtype=np.float64),
            10.0 ** (gain_f / 20.0),
        ).astype(np.float32)
        buf *= g_lin.reshape(-1, 1)

    # Module 2: Worldizer ("Behind Door / Phone / Walkie / Radio / Helmet / Underwater")
    if c["worldizer"] != "none" and c["world_amt"] > 0.03 and len(buf) >= 32:
        wspec = WORLDIZER_MODES[c["worldizer"]]
        hp_f = float(wspec["hp"])
        lp_f = float(wspec["lp"])
        res_f = float(wspec["res_hz"])
        res_g = float(10.0 ** (float(wspec["res_db"]) / 20.0)) - 1.0

        def world_curve(freqs):
            f_safe = np.maximum(1.0, freqs)
            hp = 1.0 / np.sqrt(1.0 + (hp_f / f_safe) ** 6)
            lp = 1.0 / np.sqrt(1.0 + (f_safe / lp_f) ** 6)
            bell = 1.0 + res_g * np.exp(-0.5 * ((np.log2(f_safe / res_f)) / 0.42) ** 2)
            return hp * lp * bell

        wet_w = _fft_filter_stereo(buf, sr, world_curve)
        drv = float(wspec.get("drive") or 0.0)
        if drv > 0.01:
            k = 1.0 + 7.5 * drv
            wet_w = (np.tanh(wet_w * k) / math.tanh(k)).astype(np.float32)
        amt = float(c["world_amt"])
        buf = ((1.0 - amt) * buf + amt * wet_w).astype(np.float32)

    # Module 3: 3-Band Visual Parametric & Sculpting EQ
    if c["eq_on"] and len(buf) >= 32:
        lc = float(c["eq_low_cut_hz"])
        hc = float(c["eq_high_cut_hz"])
        mf = float(c["eq_mid_hz"])
        mdb = float(c["eq_mid_db"])

        def eq_curve(freqs):
            f_safe = np.maximum(1.0, freqs)
            h = np.ones_like(f_safe, dtype=np.float64)
            if lc > 22.0:
                h *= 1.0 / np.sqrt(1.0 + (lc / f_safe) ** 4)
            if hc < 19500.0:
                h *= 1.0 / np.sqrt(1.0 + (f_safe / hc) ** 4)
            if abs(mdb) >= 0.15:
                lin_m = 10.0 ** (mdb / 20.0)
                shape = np.exp(-0.5 * ((np.log2(f_safe / mf)) / 0.65) ** 2)
                h *= 1.0 + (lin_m - 1.0) * shape
            return h

        buf = _fft_filter_stereo(buf, sr, eq_curve)

    # Module 4: Impact Punch (Transient Shaper + Cinema Sub-Bass + Analog Tape Drive)
    if c["punch_on"] and len(buf) >= 64:
        # 4A. Differential Fast/Slow Envelope Transient Shaper
        if abs(c["transient_db"]) >= 0.2:
            hop = max(24, int(round(0.002 * sr)))
            n_f = max(1, int(math.ceil(len(buf) / float(hop))))
            pad = n_f * hop - len(buf)
            padded = np.pad(buf, ((0, pad), (0, 0))) if pad > 0 else buf
            env_raw = np.max(np.abs(padded.reshape(n_f, hop, 2)), axis=(1, 2)).astype(np.float64) + 1e-6
            fast_e = _smooth_env_frames(env_raw, hop / float(sr), 0.0015, 0.018)
            slow_e = _smooth_env_frames(env_raw, hop / float(sr), 0.028, 0.110)
            diff = np.clip((fast_e - slow_e) / np.maximum(1e-4, fast_e), 0.0, 1.0)
            tr_db = diff * float(c["transient_db"])
            tr_lin = np.interp(
                np.arange(len(buf), dtype=np.float64),
                np.linspace(0.0, len(buf) - 1, n_f, dtype=np.float64),
                10.0 ** (tr_db / 20.0),
            ).astype(np.float32)
            buf *= tr_lin.reshape(-1, 1)

        # 4B. Cinema Sub-Bass Harmonic Weight (42-88 Hz)
        if c["sub_bass"] > 0.02:
            sub_band = _fft_filter_stereo(
                buf, sr,
                lambda f: (1.0 / np.sqrt(1.0 + (36.0 / np.maximum(1.0, f)) ** 4)) * (1.0 / np.sqrt(1.0 + (f / 88.0) ** 6)),
            )
            sub_sat = np.tanh(sub_band * 2.4).astype(np.float32)
            buf = buf + (float(c["sub_bass"]) * 0.65) * sub_sat

        # 4C. Warm Analog Tape Drive
        if c["tape_drive"] > 0.02:
            drv = float(c["tape_drive"])
            k = 1.0 + 4.2 * drv
            norm = 1.0 / math.tanh(k)
            buf = (np.tanh(buf * k) * norm * (1.0 - 0.12 * drv)).astype(np.float32)

    # Extend buffer when reverb or echo tail extension is active
    tail_sec = compute_fx_tail_seconds(c) if allow_tail else 0.0
    if tail_sec > 0.02:
        n_tail = int(round(tail_sec * sr))
        buf = np.pad(buf, ((0, n_tail), (0, 0)), mode="constant")

    # Module 6: Stereo / Ping-Pong Tape Echo
    if c["echo_on"] and c["echo_mix"] > 0.02 and len(buf) >= 32:
        d_samp = max(16, int(round((float(c["echo_ms"]) / 1000.0) * sr)))
        fb = float(c["echo_feedback"])
        mix_e = float(c["echo_mix"])
        tone_fc = float(c["echo_tone_hz"])
        wet_e = np.zeros_like(buf, dtype=np.float32)

        # Filtered source for warm tape repeats
        tap_sig = _fft_filter_stereo(
            buf, sr,
            lambda f: (1.0 / np.sqrt(1.0 + (140.0 / np.maximum(1.0, f)) ** 2)) * (1.0 / np.sqrt(1.0 + (f / tone_fc) ** 3)),
        )
        gain_tap = 1.0
        for tap_idx in range(1, 12):
            off = d_samp * tap_idx
            if off >= len(buf) or gain_tap < 0.015:
                break
            span = len(buf) - off
            if c["echo_pingpong"]:
                if tap_idx % 2 == 1:
                    wet_e[off:, 0] += tap_sig[:span, 0] * (gain_tap * 0.92)
                    wet_e[off:, 1] += tap_sig[:span, 1] * (gain_tap * 0.25)
                else:
                    wet_e[off:, 1] += tap_sig[:span, 1] * (gain_tap * 0.92)
                    wet_e[off:, 0] += tap_sig[:span, 0] * (gain_tap * 0.25)
            else:
                wet_e[off:] += tap_sig[:span] * gain_tap
            gain_tap *= fb
            if tap_idx in (2, 4, 6):
                tap_sig = _fft_filter_stereo(tap_sig, sr, lambda f: 1.0 / np.sqrt(1.0 + (f / max(500.0, tone_fc * 0.78)) ** 2))
        buf = ((1.0 - 0.35 * mix_e) * buf + mix_e * wet_e).astype(np.float32)

    # Module 7: Chroma-Style Physical Convolution Reverb
    if c["rev_on"] and c["rev_mix"] > 0.02 and len(buf) >= 32:
        ir = _build_reverb_ir(c["rev_space"], c["rev_decay"], c["rev_predelay_ms"], c["rev_damp"], sr=sr)
        wet_full = _convolve_reverb_stereo(buf, ir)
        wet_r = wet_full[:len(buf)]
        mix_r = float(c["rev_mix"])
        dry_g = math.cos(mix_r * math.pi * 0.38)
        wet_g = math.sin(mix_r * math.pi * 0.5)
        buf = (dry_g * buf + wet_g * wet_r).astype(np.float32)

    # Module 8: Stereo Stage (Mid/Side Width + Equal-Power Screen Pan)
    w = float(c["stereo_width"])
    if abs(w - 1.0) >= 0.03:
        mid = 0.5 * (buf[:, 0] + buf[:, 1])
        side = 0.5 * (buf[:, 0] - buf[:, 1]) * w
        buf = np.stack([mid + side, mid - side], axis=1).astype(np.float32)

    pan_val = float(c["pan"])
    if abs(pan_val) >= 0.02:
        angle = (pan_val + 1.0) * (math.pi / 4.0)
        buf[:, 0] *= float(math.cos(angle) * 1.4142)
        buf[:, 1] *= float(math.sin(angle) * 1.4142)

    # Gentle safety ceiling at -0.4 dBFS so extreme boosts never clip intermediate stems
    pk = float(np.max(np.abs(buf))) if len(buf) else 0.0
    if pk > 0.955:
        buf = (np.tanh(buf / 0.955) * 0.955).astype(np.float32)
    return buf


def render_cue_wet_wav(src_path, s_in, dur_s, cue, track_fx=None, out_wav="", sr=48000):
    """Read `[s_in .. s_in + dur_s]` from `src_path` (leaving `src_path` 100% untouched!), apply
    fades, rubber-band volume points, Clip FX, and Track Bus FX (with full reverb/echo tail),
    and write a 48 kHz 24-bit Stereo Wet WAV to `out_wav` for Premiere Pro / DaVinci Resolve Option 2A export."""
    if sf is None or not src_path or not os.path.isfile(src_path) or not out_wav:
        return None
    dur_s = max(0.05, float(dur_s))
    s_in = max(0.0, float(s_in))
    pcm = None
    src_sr = sr
    try:
        info = sf.info(src_path)
        src_sr = int(info.samplerate)
        f0 = max(0, min(max(0, info.frames - 1), int(round(s_in * src_sr))))
        f1 = max(f0 + 1, min(info.frames, int(round((s_in + dur_s) * src_sr))))
        pcm, _ = sf.read(src_path, start=f0, stop=f1, dtype="float32", always_2d=True)
    except Exception:
        tmp_dir = out_wav + ".tmp_dec"
        try:
            os.makedirs(tmp_dir, exist_ok=True)
            sub = L.render_subclip({"name": "tmp", "bits": 24}, src_path, tmp_dir, start_s=s_in, end_s=s_in + dur_s)
            pcm, src_sr = sf.read(sub["path"], dtype="float32", always_2d=True)
        except Exception:
            pcm = None
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    if pcm is None or len(pcm) == 0:
        return None

    if pcm.shape[1] == 1:
        pcm = np.repeat(pcm, 2, axis=1)
    elif pcm.shape[1] > 2:
        pcm = pcm[:, :2]

    if src_sr != sr and len(pcm) > 1:
        n_target = max(1, int(round(len(pcm) * (sr / float(src_sr)))))
        xp = np.linspace(0.0, 1.0, len(pcm), dtype=np.float64)
        xq = np.linspace(0.0, 1.0, n_target, dtype=np.float64)
        pcm = np.stack([
            np.interp(xq, xp, pcm[:, 0]).astype(np.float32),
            np.interp(xq, xp, pcm[:, 1]).astype(np.float32),
        ], axis=1)

    n_copy = len(pcm)
    seg = pcm.copy()
    fi = min(n_copy // 2, int(round(float(cue.get("fade_in") or 0.015) * sr)))
    fo = min(n_copy // 2, int(round(float(cue.get("fade_out") or 0.05) * sr)))
    if fi > 1:
        seg[:fi] *= (0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fi, dtype=np.float32)))).reshape(-1, 1)
    if fo > 1:
        seg[-fo:] *= (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fo, dtype=np.float32)))).reshape(-1, 1)

    vpts = cue.get("vol_points") or []
    if len(vpts) >= 1:
        xs = [0.0] + [max(0.0, min(1.0, float(pt.get("t") or 0.0))) for pt in vpts] + [1.0]
        ys = [float(vpts[0].get("db") or 0.0)] + [float(pt.get("db") or 0.0) for pt in vpts] + [float(vpts[-1].get("db") or 0.0)]
        env_db = np.interp(np.linspace(0.0, 1.0, n_copy, dtype=np.float32), xs, ys).astype(np.float32)
        seg *= (10.0 ** (env_db / 20.0)).reshape(-1, 1)

    cue_fx = normalize_fx_chain(cue.get("fx"), legacy_cue=cue)
    if has_active_fx(cue_fx):
        seg = render_fx_chain_stereo(seg, sr, cue_fx, allow_tail=True)
    trk_fx = normalize_fx_chain(track_fx) if isinstance(track_fx, dict) else None
    if trk_fx and has_active_fx(trk_fx):
        seg = render_fx_chain_stereo(seg, sr, trk_fx, allow_tail=True)

    os.makedirs(os.path.dirname(out_wav), exist_ok=True)
    sf.write(out_wav, seg, sr, subtype="PCM_24")
    return {
        "path": out_wav,
        "dur": round(len(seg) / float(sr), 4),
        "sr": sr,
        "ch": 2,
        "bits": 24,
        "fx_modules": active_fx_modules(cue_fx) + ([("Track: " + m) for m in active_fx_modules(trk_fx)] if trk_fx else []),
    }
