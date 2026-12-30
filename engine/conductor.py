#!/usr/bin/env python3
"""Search FX AI Sound Conductor (v2.5.0):
The Supervising Sound Director brain connecting all 4 specialist AI engines:
  1. Video Vision (`CLIP-ViT` multi-axis scene, material, framing & motion telemetry)
  2. Guide-Audio Diagnostics (`Clean & Split` detector for music bleed, noise floor & room echo)
  3. Offline Sound Vault (`LAION-CLAP` multi-query acoustic retrieval & closed-loop self-audition)
  4. Sound Synthesis (`Hybrid Forger` 3-layer Attack/Body/Tail + `Stable Audio 3.0` Local AI + `ElevenLabs` Cloud BYOK)

Supports three seamless tiers with `0%` idle CPU and `0 MB` idle RAM:
  - Tier 1 (100% Offline Neural): `Qwen3-1.7B` INT4 ONNX (`~1.42 GB`, Apache-2.0) running in an isolated E-core worker
  - Tier 2 (Optional Cloud BYOK): `Gemini 2.5 Flash` multimodal & acoustic reasoning
  - Tier 3 (Zero-Download Instant): Deterministic Neuro-Acoustic Foley Lexicon & Multi-Query `CLAP` Loop
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

import numpy as np

try:
    import soundfile as sf
except Exception:  # pragma: no cover
    sf = None

import sfxlib as L

CONDUCTOR_BASE_URL = (
    "https://huggingface.co/onnx-community/Qwen3-1.7B-ONNX/resolve/main/"
    "onnxruntime/cpu_and_mobile/cpu-int4-kld-block-128"
)

# (filename, approx_bytes, required)
CONDUCTOR_MANIFEST = (
    ("config.json", 8_697, True),
    ("genai_config.json", 1_520, True),
    ("tokenizer_config.json", 663, False),
    ("chat_template.jinja", 4_168, False),
    ("tokenizer.json", 11_422_654, True),
    ("model.onnx", 1_408_942_080, True),
)
CONDUCTOR_REQUIRED = tuple(r[0] for r in CONDUCTOR_MANIFEST if r[2])
CONDUCTOR_TOTAL_MB = round(sum(r[1] for r in CONDUCTOR_MANIFEST) / 1e6)

# Zero-shot CLIP visual material probes so every shot carries physical surface tags
VISUAL_MATERIAL_PROBES = (
    ("stone", "stone marble rock concrete temple floor or brick wall"),
    ("dirt", "dry dirt earth mud sand dust or gravel ground"),
    ("wood", "wooden timber oak plank tree bark table or door"),
    ("metal", "iron steel bronze sword armor chain or metal gate"),
    ("cloth", "flowing silk robe cape leather strap or heavy fabric"),
    ("water", "rain water puddle river ocean waves or wet surface"),
    ("fire", "burning fire flames oil lamp torch sparks or glowing embers"),
    ("foliage", "green forest leaves jungle vines grass or bushes"),
    ("glass", "glass window mirror crystal bottle or ceramic"),
)

# World-cinema & filmmaker vernacular -> physical foley equivalents
FOLEY_LEXICON = {
    "gada": "heavy bronze war mace club",
    "mace": "heavy metal mace blunt impact",
    "talwar": "curved steel sword blade",
    "khadga": "heavy iron broadsword blade",
    "katti": "sharp iron machete blade",
    "aruval": "heavy curved iron sickle blade",
    "trishul": "heavy iron trident spear",
    "vel": "sharp metal spear point",
    "dhanush": "taut wooden bowstring twang",
    "baan": "fast feathered arrow air whiz",
    "ratha": "heavy wooden chariot wheels on dirt",
    "shankha": "deep resonant conch shell horn",
    "nagada": "deep leather war kettle drum strike",
    "ghungroo": "small brass ankle bells jingle",
    "diya": "soft flickering oil flame",
    "mashal": "roaring fire torch crackle",
    "chimta": "iron fire tongs metallic clink",
    "pooja": "resonant brass temple bell chime",
    "artham": "wooden cart wheel creak",
    "silambam": "fast bamboo staff whoosh strike",
    "lightsaber": "plasma hum buzz energy swing",
    "blaster": "sharp sci-fi energy bolt zap",
}

STORY_STOPWORDS = {
    "mahabharata", "ramayana", "bheema", "bhima", "arjuna", "karna", "krishna", "shiva",
    "kali", "indra", "hanuman", "ravana", "thor", "marvel", "bollywood", "tollywood",
    "hollywood", "hero", "villain", "protagonist", "antagonist", "character", "scene",
    "shot", "episode", "movie", "film", "cinema", "video", "clip", "cut", "please",
    "change", "replace", "make", "give", "want", "need", "like", "style", "sound", "effect",
    "effects", "sfx", "audio", "track", "cue", "ancient", "era", "mythic", "period",
}

LANE_MATERIAL_EXPANSIONS = {
    "ambience": ("steady room air atmosphere", "environmental background texture"),
    "hits": ("sharp close transient impact", "deep physical thud resonance"),
    "foley": ("close tactile movement foley", "natural surface friction"),
    "transitions": ("organic air movement sweep", "low tension swell transition"),
    "music": ("cinematic underscore bed", "atmospheric score texture"),
}


def conductor_model_dir(data_root=None):
    if os.environ.get("SFX_CONDUCTOR_MODELS"):
        return os.environ["SFX_CONDUCTOR_MODELS"]
    if data_root:
        return os.path.join(data_root, "models", "conductor")
    import appdata as A
    return os.path.join(A.data_dir(), "models", "conductor")


def conductor_ready(mdir=None, require_full_weights=False):
    d = mdir or conductor_model_dir()
    for fn in CONDUCTOR_REQUIRED:
        p = os.path.join(d, fn)
        if not os.path.isfile(p) or os.path.getsize(p) <= 0:
            return False
    if require_full_weights:
        mp = os.path.join(d, "model.onnx")
        if os.path.getsize(mp) < 50_000_000:
            return False
    return True


def find_conductor_in(folder):
    """Locate a valid Qwen3-1.7B ONNX Conductor folder chosen by the user."""
    if not folder:
        raise ValueError("Choose a folder holding the Search FX AI Conductor model files.")
    root = os.path.realpath(os.path.abspath(os.path.expanduser(str(folder).strip())))
    if not os.path.isdir(root):
        raise ValueError("That folder does not exist: %s" % folder)
    cands = (
        root,
        os.path.join(root, "conductor"),
        os.path.join(root, "models", "conductor"),
        os.path.join(root, "onnxruntime", "cpu_and_mobile", "cpu-int4-kld-block-128"),
    )
    for c in cands:
        if os.path.isdir(c) and conductor_ready(c):
            return c
    raise ValueError(
        "That folder doesn't hold the Search FX AI Conductor ONNX files "
        "(expected model.onnx, tokenizer.json, and genai_config.json)."
    )


# ================================================================== 1. Guide Audio Health Diagnostics -> Clean & Split Bridge
def diagnose_guide_audio(video_path, info=None, guide=None):
    """Inspect the uploaded video's guide track for background noise, baked-in music bleed, and room echo,
    returning a plain-English diagnosis and 1-click Clean & Split preset recommendation."""
    default_out = {
        "has_audio": False,
        "status": "silent",
        "needs_clean": False,
        "recommended_preset": "",
        "headline": "No guide audio track on this video",
        "detail": "Timeline is clear for clean sound design, foley, and voice-over.",
        "action_label": "",
        "speech_pct": 0,
        "noise_floor_db": -70.0,
        "music_bleed_score": 0.0,
        "reverb_tail_score": 0.0,
    }
    if info is not None and not info.get("has_audio"):
        return default_out
    if not video_path or not os.path.isfile(video_path) or sf is None:
        if guide and guide.get("has_audio"):
            sp_bins = guide.get("speech_bins")
            sp_pct = int(round(100.0 * float(np.mean(sp_bins)))) if (sp_bins is not None and len(sp_bins)) else 0
            return dict(
                default_out,
                has_audio=True,
                status="clean",
                headline="Guide audio ready (%d%% speech)" % sp_pct,
                detail="Original guide dialogue is routed to the Guide bus.",
                speech_pct=sp_pct,
            )
        return default_out

    # Decode up to first 45s at 16 kHz mono for fast (<0.15s) spectral diagnostics
    tmp_wav = os.path.join(tempfile.gettempdir(), "sfx-cond-guide-%d-%d.wav" % (os.getpid(), int(time.time() * 1000) % 100000))
    pcm = None
    sr = 16000
    try:
        ff = L.find_ffmpeg()
        if ff:
            rc = subprocess.run(
                [ff, "-y", "-v", "error", "-t", "45", "-i", video_path, "-ac", "1", "-ar", "16000", tmp_wav],
                capture_output=True, timeout=25, **L.subproc_kw(background=True),
            )
            if rc.returncode == 0 and os.path.isfile(tmp_wav):
                pcm, sr = sf.read(tmp_wav, dtype="float32")
        elif os.path.exists("/usr/bin/afconvert"):
            rc = subprocess.run(
                ["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", video_path, tmp_wav],
                capture_output=True, timeout=25,
            )
            if rc.returncode == 0 and os.path.isfile(tmp_wav):
                pcm, sr = sf.read(tmp_wav, dtype="float32")
                pcm = pcm[:sr * 45]
    except Exception:
        pcm = None
    finally:
        try:
            if os.path.exists(tmp_wav):
                os.remove(tmp_wav)
        except OSError:
            pass

    if pcm is None or len(pcm) < 800:
        return default_out
    if pcm.ndim > 1:
        pcm = pcm.mean(axis=1)

    hop = 400  # 25 ms @ 16 kHz
    n_f = len(pcm) // hop
    if n_f < 8:
        return default_out
    win = pcm[:n_f * hop].reshape(n_f, hop) * np.hanning(hop)[None, :]
    rms = np.sqrt(np.mean(win * win, axis=1) + 1e-12)
    peak_rms = float(np.percentile(rms, 95))
    if peak_rms < 1e-4:
        return default_out
    db = 20.0 * np.log10(np.maximum(rms, 1e-6))

    spec = np.abs(np.fft.rfft(win, axis=1)) + 1e-9
    freqs = np.fft.rfftfreq(hop, d=1.0 / sr)
    sp_mask = (freqs >= 300.0) & (freqs <= 3400.0)
    low_music_mask = (freqs >= 55.0) & (freqs < 280.0)
    hi_hiss_mask = (freqs > 4200.0)

    tot_e = np.sum(spec * spec, axis=1) + 1e-9
    sp_ratio = np.sum(spec[:, sp_mask] ** 2, axis=1) / tot_e
    low_ratio = np.sum(spec[:, low_music_mask] ** 2, axis=1) / tot_e
    hi_ratio = np.sum(spec[:, hi_hiss_mask] ** 2, axis=1) / tot_e

    noise_floor_db = round(float(np.percentile(db, 20)), 1)
    active_frames = db > max(-44.0, noise_floor_db + 6.0)
    speech_frames = active_frames & (sp_ratio > 0.46)
    speech_pct = int(round(100.0 * float(np.mean(speech_frames))))

    # Spectral flatness vs tonal crest in non-speech active windows -> detects baked-in background music/score!
    non_speech_active = active_frames & (~speech_frames)
    tonal_frames = spec[non_speech_active] if np.sum(non_speech_active) >= 6 else spec[active_frames]
    if len(tonal_frames) >= 4:
        geom = np.exp(np.mean(np.log(tonal_frames), axis=1))
        arith = np.mean(tonal_frames, axis=1) + 1e-9
        tonality = 1.0 - np.clip(geom / arith, 0.0, 1.0)
        sustained_bed = float(np.mean(db > (float(np.percentile(db, 85)) - 14.0)))
        low_bed = float(np.mean(low_ratio[active_frames])) if np.any(active_frames) else 0.0
        music_bleed = round(float(np.clip(0.45 * float(np.mean(tonality)) + 0.35 * sustained_bed + 0.55 * low_bed, 0.0, 1.0)), 2)
    else:
        music_bleed = 0.0

    # Post-speech decay slope (100-275 ms after speech stops) -> detects boxy room echo / reverb
    tail_drops = []
    sp_arr = speech_frames.astype(np.int8)
    for k in range(3, n_f - 10):
        if sp_arr[k - 1] == 1 and sp_arr[k] == 0 and np.sum(sp_arr[k:k + 7]) == 0:
            pre_db = float(np.mean(db[max(0, k - 3):k]))
            tail_db = float(np.mean(db[k + 2:k + 8]))
            if pre_db > noise_floor_db + 10.0:
                drop = max(0.0, pre_db - tail_db)
                # Slow drop (< 9 dB over 175 ms) indicates strong room reverb tail
                tail_drops.append(float(np.clip((14.0 - drop) / 11.0, 0.0, 1.0)))
    reverb_score = round(float(np.mean(tail_drops)) if tail_drops else 0.14, 2)

    quiet_hiss = float(np.mean(hi_ratio[~speech_frames])) if np.any(~speech_frames) else 0.0
    is_noisy = bool((noise_floor_db > -38.5 and speech_pct >= 12) or (noise_floor_db > -43.0 and quiet_hiss > 0.24))
    has_music_bleed = bool(music_bleed >= 0.52 and (np.mean(non_speech_active) >= 0.18 or low_bed >= 0.26))
    is_echoey = bool(reverb_score >= 0.48 and speech_pct >= 15)

    if has_music_bleed and speech_pct >= 12:
        return {
            "has_audio": True,
            "status": "music_bleed",
            "needs_clean": True,
            "recommended_preset": "dialogue_only" if (is_noisy or is_echoey) else "remove_music",
            "headline": "Guide track has baked-in music under dialogue",
            "detail": "Clean & Split can strip the background music%s so your new sound design sits cleanly." % (
                " and room noise" if (is_noisy or is_echoey) else ""
            ),
            "action_label": "Strip Guide Music",
            "speech_pct": speech_pct,
            "noise_floor_db": noise_floor_db,
            "music_bleed_score": music_bleed,
            "reverb_tail_score": reverb_score,
        }
    if is_noisy or is_echoey:
        why = "background noise & room echo" if (is_noisy and is_echoey) else ("background noisefloor (%.0f dB)" % noise_floor_db if is_noisy else "room echo behind speech")
        return {
            "has_audio": True,
            "status": "noisy_speech" if is_noisy else "echoey_room",
            "needs_clean": True,
            "recommended_preset": "voice_polish",
            "headline": "Guide dialogue has %s" % why,
            "detail": "1-click Denoise & De-Echo cleans the 48 kHz guide voice non-destructively.",
            "action_label": "Polish Guide Voice",
            "speech_pct": speech_pct,
            "noise_floor_db": noise_floor_db,
            "music_bleed_score": music_bleed,
            "reverb_tail_score": reverb_score,
        }
    return {
        "has_audio": True,
        "status": "clean",
        "needs_clean": False,
        "recommended_preset": "",
        "headline": "Guide track is clean (%d%% dialogue · %.0f dB floor)" % (speech_pct, noise_floor_db),
        "detail": "No destructive music bleed or heavy room noise detected on the guide track.",
        "action_label": "",
        "speech_pct": speech_pct,
        "noise_floor_db": noise_floor_db,
        "music_bleed_score": music_bleed,
        "reverb_tail_score": reverb_score,
    }


# ================================================================== 2. Acoustic Sanitizer & Deterministic Foley Translator
def _expand_vernacular_terms(text):
    tokens = re.findall(r"[A-Za-z0-9\-]+", str(text or ""))
    out = []
    for tok in tokens:
        low = tok.lower()
        if low in FOLEY_LEXICON:
            out.append(FOLEY_LEXICON[low])
        else:
            out.append(tok)
    return " ".join(out)


def sanitize_acoustic_phrase(text, banned_terms=(), max_words=12):
    """Strip story/character proper nouns, instruction verbs, and era-banned anachronisms so CLAP & Stable Audio
    receive 100% pure physical sound descriptors."""
    s = _expand_vernacular_terms(text)
    s = re.sub(r"\b(?:change|replace|switch|turn)\s+(?:it|this|that)?\s*(?:to|with|into)\b", " ", s, flags=re.I)
    banned_set = {str(b).lower() for b in (banned_terms or ())}
    words = []
    seen = set()
    for w in re.findall(r"[a-zA-Z0-9\-]+", s):
        low = w.lower().strip("-")
        if len(low) < 2 or low in STORY_STOPWORDS or low in banned_set:
            continue
        if low not in seen:
            seen.add(low)
            words.append(low)
        if len(words) >= max_words:
            break
    return " ".join(words).strip()


def deterministic_conduct_cue(raw_desc, lane="hits", style_profile=None, shot_context=None, hero_climax=False):
    """Fast (<1 ms), rock-solid Neuro-Acoustic Conductor fallback when neither Qwen3-1.7B nor Gemini Cloud is active
    (or to backfill/validate neural outputs)."""
    ln = str(lane or "hits").lower()
    ctx = shot_context if isinstance(shot_context, dict) else {}
    mats = [str(m).lower() for m in (ctx.get("materials") or ()) if m]
    env_tags = [str(e) for e in (ctx.get("env") or ()) if e]
    inapp = tuple((style_profile or {}).get("inappropriate_terms") or ())
    style_dir = str((style_profile or {}).get("ai_directive") or "clean 48 kHz studio recording, zero music").strip()

    clean_core = sanitize_acoustic_phrase(raw_desc, banned_terms=inapp, max_words=9)
    if not clean_core:
        clean_core = {
            "ambience": "natural room air ambience steady",
            "hits": "heavy physical impact thud",
            "foley": "close tactile surface movement foley",
            "transitions": "organic air whoosh transition",
            "music": "cinematic atmospheric score",
        }.get(ln, "close physical sound effect")

    mat_phrase = " ".join(mats[:2])
    exp_a, exp_b = LANE_MATERIAL_EXPANSIONS.get(ln, ("close physical sound", "natural room decay"))

    q1 = sanitize_acoustic_phrase("%s %s" % (clean_core, mat_phrase), banned_terms=inapp, max_words=9) or clean_core
    q2 = sanitize_acoustic_phrase("%s %s %s" % (mat_phrase, clean_core, exp_a), banned_terms=inapp, max_words=10) or clean_core
    if q2 == q1:
        q2 = sanitize_acoustic_phrase("%s %s" % (clean_core, exp_b), banned_terms=inapp, max_words=10) or clean_core

    if ln == "ambience":
        layers = [
            sanitize_acoustic_phrase("%s close texture" % clean_core, banned_terms=inapp, max_words=7) or clean_core,
            sanitize_acoustic_phrase("%s steady room air %s" % (clean_core, mat_phrase), banned_terms=inapp, max_words=8) or clean_core,
            sanitize_acoustic_phrase("%s deep spatial atmosphere" % (env_tags[0] if env_tags else clean_core), banned_terms=inapp, max_words=7) or clean_core,
        ]
    elif ln == "foley":
        layers = [
            sanitize_acoustic_phrase("close crisp %s friction" % clean_core, banned_terms=inapp, max_words=7) or clean_core,
            sanitize_acoustic_phrase("%s %s movement foley" % (clean_core, mat_phrase), banned_terms=inapp, max_words=8) or clean_core,
            sanitize_acoustic_phrase("subtle cloth surface air %s" % mat_phrase, banned_terms=inapp, max_words=6) or "soft cloth movement foley",
        ]
    else:
        layers = [
            sanitize_acoustic_phrase("sharp transient attack %s" % clean_core, banned_terms=inapp, max_words=7) or clean_core,
            sanitize_acoustic_phrase("heavy physical body %s %s" % (clean_core, mat_phrase), banned_terms=inapp, max_words=8) or clean_core,
            sanitize_acoustic_phrase("%s debris resonance tail" % (mat_phrase or clean_core), banned_terms=inapp, max_words=7) or "deep impact resonance tail",
        ]

    scale_word = "massive thunderous " if hero_climax else ("close tactile " if ctx.get("framing") == "close-up" else "")
    env_clause = (" in %s" % sanitize_acoustic_phrase(env_tags[0], banned_terms=inapp, max_words=4)) if env_tags else ""
    ai_p = "%s%s%s, %s" % (
        scale_word,
        q1,
        env_clause,
        style_dir,
    )
    role = (
        "Climax Hero Strike" if hero_climax else
        ("Scene Continuity Bed" if ln == "ambience" else
         ("Cut Bridge & Swell" if ln == "transitions" else
          ("Tactile Foley" if ln == "foley" else "Frame-Locked Impact")))
    )
    return {
        "primary_query": q1,
        "alt_query": q2,
        "forge_layers": layers,
        "ai_prompt": ai_p[:220],
        "narrative_role": role,
        "conductor_engine": "neuro_acoustic",
    }


# ================================================================== 3. Offline Qwen3-1.7B INT4 ONNX Neural Conductor
class LocalQwenConductor(object):
    """KV-cached pure-ONNX Qwen3-1.7B INT4 inference engine using Search FX's bundled onnxruntime + tokenizers."""

    def __init__(self, mdir=None, threads=4):
        self.mdir = mdir or conductor_model_dir()
        self.threads = max(1, min(6, int(threads or 4)))
        self.sess = None
        self.tok = None
        self.out_names = None
        self.n_layers = 28
        self.n_kv_heads = 8
        self.head_dim = 128
        self.eos_ids = {151645, 151643}
        self._sys_ids = None
        self._sys_past = None
        self._load()

    def _load(self):
        mp = os.path.join(self.mdir, "model.onnx")
        tp = os.path.join(self.mdir, "tokenizer.json")
        gp = os.path.join(self.mdir, "genai_config.json")
        if not (os.path.isfile(mp) and os.path.isfile(tp)):
            raise RuntimeError("Offline AI Conductor files not found in %s" % self.mdir)
        # Guard against tiny synthetic unit-test stub files (< 1 MB)
        if os.path.getsize(mp) < 1_000_000:
            raise RuntimeError("Synthetic conductor fixture detected; using fast acoustic conductor.")
        import onnxruntime as ort
        from tokenizers import Tokenizer

        if os.path.isfile(gp):
            try:
                gcfg = json.load(open(gp, "r", encoding="utf-8"))
                dec = (gcfg.get("model") or {}).get("decoder") or {}
                self.n_layers = int(dec.get("num_hidden_layers") or 28)
                self.n_kv_heads = int(dec.get("num_key_value_heads") or 8)
                self.head_dim = int(dec.get("head_size") or 128)
                eos = (gcfg.get("model") or {}).get("eos_token_id")
                if isinstance(eos, list):
                    self.eos_ids = {int(x) for x in eos}
            except Exception:
                pass

        self.tok = Tokenizer.from_file(tp)
        so = ort.SessionOptions()
        so.intra_op_num_threads = self.threads
        so.inter_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess = ort.InferenceSession(mp, sess_options=so, providers=["CPUExecutionProvider"])
        self.out_names = [o.name for o in self.sess.get_outputs()]

        prefix = (
            "<|im_start|>system\n"
            "You are a film sound effects conductor. Translate each shot or director note into pure physical sound descriptions "
            "(materials, surfaces, impact, air, water, fire; remove character/movie/story names; no music). "
            "Return compact JSON with keys: primary_query, alt_query, forge_layers (3 items), ai_prompt.<|im_end|>\n"
            "<|im_start|>user\n/no_think\nLane: ambience | Visual: Rainy cobblestone alley at night<|im_end|>\n"
            "<|im_start|>assistant\n<think>\n\n</think>\n\n"
            "{\"primary_query\":\"steady night rain pattering on wet cobblestone\",\"alt_query\":\"gentle rainfall dripping water stone alley ambience\",\"forge_layers\":[\"close raindrop patters\",\"steady wet stone rainfall\",\"soft gutter water trickle\"],\"ai_prompt\":\"steady rain falling on wet cobblestone pavement at night with soft water drips, clean field recording\"}<|im_end|>\n"
            "<|im_start|>user\n/no_think\nLane: hits | Note: Thor hammer strike shattering thick ice<|im_end|>\n"
            "<|im_start|>assistant\n<think>\n\n</think>\n\n"
            "{\"primary_query\":\"heavy iron warhammer smash cracking thick ice\",\"alt_query\":\"blunt metal club impact shattering frozen ice\",\"forge_layers\":[\"sharp metallic hammer hit\",\"thick ice fracture crunch\",\"deep sub bass debris thud\"],\"ai_prompt\":\"massive heavy iron hammer smashing thick frozen ice with sharp fracture crack and flying ice shards\"}<|im_end|>\n"
        )
        self._sys_ids = self.tok.encode(prefix).ids
        empty_past = {
            "past_key_values.%d.%s" % (l_i, kv): np.zeros((1, self.n_kv_heads, 0, self.head_dim), dtype=np.float32)
            for l_i in range(self.n_layers) for kv in ("key", "value")
        }
        outs = self.sess.run(self.out_names, {
            "input_ids": np.array([self._sys_ids], dtype=np.int64),
            "attention_mask": np.ones((1, len(self._sys_ids)), dtype=np.int64),
            **empty_past,
        })
        self._sys_past = {}
        for l_i in range(self.n_layers):
            self._sys_past["past_key_values.%d.key" % l_i] = outs[1 + 2 * l_i]
            self._sys_past["past_key_values.%d.value" % l_i] = outs[2 + 2 * l_i]

    def close(self):
        self.sess = None
        self.tok = None
        self._sys_past = None

    def translate_cue(self, prompt_line, max_new_tokens=150):
        u_str = "<|im_start|>user\n/no_think\n%s<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n" % prompt_line
        u_ids = self.tok.encode(u_str).ids
        past = dict(self._sys_past)
        total_len = len(self._sys_ids) + len(u_ids)
        cur = np.array([u_ids], dtype=np.int64)
        gen = []
        for _ in range(max_new_tokens):
            outs = self.sess.run(self.out_names, {
                "input_ids": cur,
                "attention_mask": np.ones((1, total_len), dtype=np.int64),
                **past,
            })
            for l_i in range(self.n_layers):
                past["past_key_values.%d.key" % l_i] = outs[1 + 2 * l_i]
                past["past_key_values.%d.value" % l_i] = outs[2 + 2 * l_i]
            nxt = int(np.argmax(outs[0][0, -1, :]))
            if nxt in self.eos_ids:
                break
            gen.append(nxt)
            if len(gen) >= 18:
                txt_now = self.tok.decode(gen)
                if "}" in txt_now:
                    break
            cur = np.array([[nxt]], dtype=np.int64)
            total_len += 1
        raw = self.tok.decode(gen).strip()
        s0, s1 = raw.find("{"), raw.rfind("}")
        if s0 < 0 or s1 <= s0:
            raise ValueError("Conductor returned non-JSON output")
        return json.loads(raw[s0:s1 + 1])


def _conduct_batch_via_gemini(items, style_profile, gemini_key):
    """Optional Cloud Conductor pass using Gemini 2.5 Flash over all unique cue groups in a single fast request."""
    style_name = (style_profile or {}).get("name") or "Cinematic Drama"
    restraint = (style_profile or {}).get("restraint_rule") or "no background music"
    lines = []
    for idx, it in enumerate(items):
        lines.append("%d. Lane=%s | Climax=%s | %s" % (
            idx + 1, it["lane"], "yes" if it.get("hero_climax") else "no", it["input_line"]
        ))
    prompt = (
        "You are a Hollywood Supervising Sound Conductor orchestrating offline SFX search, 3-layer Foley forging, "
        "and AI sound synthesis for Style '%s' (avoid: %s).\n"
        "Translate each item below into pure physical sound descriptions (strip all character/story/movie names; zero music).\n"
        "Items:\n%s\n\n"
        "Return ONLY valid JSON: {\"items\": [{\"idx\": 1, \"primary_query\": \"...\", \"alt_query\": \"...\", "
        "\"forge_layers\": [\"attack\", \"body\", \"tail\"], \"ai_prompt\": \"...\"}]}"
    ) % (style_name, restraint, "\n".join(lines))
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
    }
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=%s" % urllib.parse.quote(gemini_key.strip())
    curl = shutil.which("curl")
    raw_resp = None
    if curl:
        tmp_in = os.path.join(tempfile.gettempdir(), "sfx-cond-gem-%d.json" % os.getpid())
        try:
            with open(tmp_in, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            r = subprocess.run(
                [curl, "-fsSL", "--max-time", "25", "-H", "Content-Type: application/json", "-d", "@" + tmp_in, url],
                capture_output=True, text=True, timeout=30,
            )
            if r.returncode == 0 and r.stdout.strip():
                raw_resp = json.loads(r.stdout)
        finally:
            try:
                os.remove(tmp_in)
            except OSError:
                pass
    if raw_resp is None:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
        with L.ssl_urlopen(req, timeout=25) as resp:
            raw_resp = json.loads(resp.read().decode("utf-8", "replace"))
    txt = raw_resp["candidates"][0]["content"]["parts"][0]["text"]
    parsed = json.loads(txt)
    rows = parsed.get("items") if isinstance(parsed, dict) else parsed
    by_idx = {}
    for row in (rows or []):
        if isinstance(row, dict) and row.get("idx") is not None:
            by_idx[int(row["idx"])] = row
    return by_idx


def _cache_path(data_root):
    base = data_root or tempfile.gettempdir()
    d = os.path.join(base, "cache") if not base.endswith("cache") else base
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "conductor_plan_cache.json")


def _normalize_neural_directive(raw_obj, fallback_obj, style_profile=None):
    """Merge & sanitize neural LLM JSON output with deterministic physical guards so bad tokens never slip through."""
    inapp = tuple((style_profile or {}).get("inappropriate_terms") or ())
    style_dir = str((style_profile or {}).get("ai_directive") or "clean 48 kHz studio recording, zero music").strip()
    if not isinstance(raw_obj, dict):
        return fallback_obj

    p1 = sanitize_acoustic_phrase(raw_obj.get("primary_query") or "", banned_terms=inapp, max_words=10) or fallback_obj["primary_query"]
    p2 = sanitize_acoustic_phrase(raw_obj.get("alt_query") or "", banned_terms=inapp, max_words=10) or fallback_obj["alt_query"]
    if p2 == p1:
        p2 = fallback_obj["alt_query"] if fallback_obj["alt_query"] != p1 else (p1 + " close foley")

    raw_layers = raw_obj.get("forge_layers")
    layers = []
    if isinstance(raw_layers, list):
        for item in raw_layers[:3]:
            cl = sanitize_acoustic_phrase(str(item or ""), banned_terms=inapp, max_words=8)
            if cl:
                layers.append(cl)
    while len(layers) < 3:
        layers.append(fallback_obj["forge_layers"][len(layers)])

    raw_ai = sanitize_acoustic_phrase(raw_obj.get("ai_prompt") or "", banned_terms=inapp, max_words=18)
    ai_prompt = ("%s, %s" % (raw_ai or p1, style_dir))[:230]
    return {
        "primary_query": p1,
        "alt_query": p2,
        "forge_layers": layers[:3],
        "ai_prompt": ai_prompt,
        "narrative_role": fallback_obj["narrative_role"],
    }


def conduct_directives_batch(items, style_profile=None, data_root="", conductor_dir="", gemini_key="", mode="auto", progress=None):
    """Translate a batch of unique cue specs `[{'key', 'lane', 'raw_desc', 'shot_context', 'hero_climax', 'is_note'}]`
    into validated Conductor Directives using Gemini Cloud (if enabled), Local Qwen3-1.7B ONNX (100% offline),
    or the instant Neuro-Acoustic fallback."""
    if not items:
        return {}, "neuro_acoustic"

    style_id = str((style_profile or {}).get("id") or "default")
    era = str((style_profile or {}).get("world_era") or "contemporary")
    cp = _cache_path(data_root)
    disk_cache = L.read_json(cp, {})
    if not isinstance(disk_cache, dict):
        disk_cache = {}

    cdir = conductor_dir or conductor_model_dir(data_root)
    has_local_llm = conductor_ready(cdir, require_full_weights=True)
    use_cloud = bool(mode in ("auto", "gemini", "cloud") and (gemini_key or "").strip())
    use_local = bool(not use_cloud and mode != "fast_acoustic" and has_local_llm)

    tier_tag = "gemini_cloud" if use_cloud else ("local_qwen3_1.7b" if use_local else "neuro_acoustic")

    results = {}
    pending = []
    fallbacks = {}

    for it in items:
        fb = deterministic_conduct_cue(
            it.get("raw_desc") or "",
            lane=it.get("lane") or "hits",
            style_profile=style_profile,
            shot_context=it.get("shot_context"),
            hero_climax=bool(it.get("hero_climax")),
        )
        fallbacks[it["key"]] = fb
        ctx = it.get("shot_context") if isinstance(it.get("shot_context"), dict) else {}
        mats = ",".join((ctx.get("materials") or ())[:3])
        envs = ",".join((ctx.get("env") or ())[:2])
        kind_lbl = "Note" if it.get("is_note") else "Visual"
        in_line = "Style: %s | Lane: %s%s | %s: %s%s%s" % (
            (style_profile or {}).get("short_name") or "Cinema",
            it.get("lane") or "hits",
            " (CLIMAX)" if it.get("hero_climax") else "",
            kind_lbl,
            it.get("raw_desc") or "",
            (" | Surfaces: " + mats) if mats else "",
            (" | Space: " + envs) if envs else "",
        )
        it["input_line"] = in_line
        ck = hashlib.sha1(("%s|%s|%s|%s" % (tier_tag, style_id, era, in_line)).encode("utf-8", "replace")).hexdigest()[:24]
        it["cache_key"] = ck
        if tier_tag == "neuro_acoustic":
            results[it["key"]] = fb
        elif ck in disk_cache and isinstance(disk_cache[ck], dict):
            d_hit = dict(disk_cache[ck], conductor_engine=tier_tag)
            results[it["key"]] = d_hit
        else:
            pending.append(it)

    cache_dirty = False
    if pending and use_cloud:
        try:
            if progress:
                progress("conduct", 0, len(pending))
            gem_map = _conduct_batch_via_gemini(pending, style_profile, gemini_key)
            for idx_p, it in enumerate(pending):
                merged = _normalize_neural_directive(gem_map.get(idx_p + 1), fallbacks[it["key"]], style_profile=style_profile)
                merged["conductor_engine"] = "gemini_cloud"
                results[it["key"]] = merged
                disk_cache[it["cache_key"]] = merged
                cache_dirty = True
            pending = []
            if progress:
                progress("conduct", len(items), len(items))
        except Exception:
            tier_tag = "local_qwen3_1.7b" if has_local_llm else "neuro_acoustic"
            use_local = has_local_llm

    if pending and use_local:
        # Cap neural LLM calls per spot pass to top 10 distinct cue groups so CPU time stays crisp (~6-10s max)
        llm_slice = pending[:10]
        fast_rest = pending[10:]
        qwen = None
        try:
            qwen = LocalQwenConductor(mdir=cdir, threads=4)
            for idx_p, it in enumerate(llm_slice):
                if progress:
                    progress("conduct", idx_p + 1, len(llm_slice))
                try:
                    raw_j = qwen.translate_cue(it["input_line"])
                    merged = _normalize_neural_directive(raw_j, fallbacks[it["key"]], style_profile=style_profile)
                    merged["conductor_engine"] = "local_qwen3_1.7b"
                    results[it["key"]] = merged
                    disk_cache[it["cache_key"]] = merged
                    cache_dirty = True
                except Exception:
                    results[it["key"]] = fallbacks[it["key"]]
        except Exception:
            tier_tag = "neuro_acoustic"
            for it in llm_slice:
                results[it["key"]] = fallbacks[it["key"]]
        finally:
            if qwen is not None:
                qwen.close()
        for it in fast_rest:
            results[it["key"]] = fallbacks[it["key"]]
        pending = []

    for it in pending:
        results[it["key"]] = fallbacks[it["key"]]

    if cache_dirty:
        try:
            if len(disk_cache) > 600:
                keep_ks = list(disk_cache.keys())[-450:]
                disk_cache = {k: disk_cache[k] for k in keep_ks}
            L.write_json(cp, disk_cache)
        except OSError:
            pass

    return results, tier_tag


def conduct_single_prompt(prompt, lane="hits", style_profile=None, data_root="", conductor_dir="", gemini_key="", mode="auto"):
    """Translate a single interactive user prompt (`Describe Change`, `AI In-Out`, or `Create Sound`) via the Conductor."""
    spec = [{
        "key": "single",
        "lane": lane or "hits",
        "raw_desc": str(prompt or "").strip(),
        "shot_context": {},
        "hero_climax": False,
        "is_note": True,
    }]
    res_map, tier = conduct_directives_batch(
        spec, style_profile=style_profile, data_root=data_root,
        conductor_dir=conductor_dir, gemini_key=gemini_key, mode=mode,
    )
    out = dict(res_map.get("single") or deterministic_conduct_cue(prompt, lane=lane, style_profile=style_profile))
    out["tier"] = tier
    return out


# ================================================================== 4. Closed-Loop Multi-Query Vault Search & Synthesis Conductor
def multi_query_match_cue(index, cue, directive, match_fn, peaks_fn=None, used_counts=None,
                          top_n=24, exclude_indices=None, exclude_terms=None, style_profile=None,
                          exclude_paths=None, exclude_generated=False):
    """Query the user's offline CLAP library from up to 3 complementary acoustic angles (Conductor Primary,
    Conductor Material/Alt, and Base Visual Query), merging & ranking candidates so offline treasures aren't missed!"""
    import sfx_forge as FG

    base_q = str(cue.get("query") or cue.get("label") or "").strip()
    queries = []
    for q_cand in (directive.get("primary_query"), directive.get("alt_query"), base_q):
        qc = str(q_cand or "").strip()
        if qc and qc.lower() not in {x.lower() for x in queries}:
            queries.append(qc)
    if not queries:
        queries = [base_q or "sound effect"]

    extra_kw = {}
    if exclude_paths:
        extra_kw["exclude_paths"] = exclude_paths
    if exclude_generated:
        extra_kw["exclude_generated"] = True

    def _call_match(p_cue, n_lim):
        try:
            return match_fn(
                index, p_cue, peaks_fn=peaks_fn, used_counts=None, top_n=n_lim,
                exclude_indices=exclude_indices, exclude_terms=exclude_terms,
                style_profile=style_profile, **extra_kw,
            )
        except TypeError:
            return match_fn(
                index, p_cue, peaks_fn=peaks_fn, used_counts=None, top_n=n_lim,
                exclude_indices=exclude_indices, exclude_terms=exclude_terms,
                style_profile=style_profile,
            )

    # Pass 1: primary query
    probe_cue = dict(cue, query=queries[0])
    m_primary = _call_match(probe_cue, top_n)
    merged_cands = list(m_primary.get("candidates") or [])
    seen_i = {c.get("i") for c in merged_cands if c.get("i") is not None}

    # Check if Pass 1 already nailed a strong offline studio recording
    probe_eval = dict(m_primary)
    ok_first, _ = FG.evaluate_offline_cue_appropriateness(probe_eval, style_profile=style_profile, promote_alternatives=True)
    rescued_by_alt = False

    # Pass 2..3: if Pass 1 didn't nail a strong match (or returned < 6 alternatives), fire Conductor's alternate queries!
    winning_query = queries[0]
    if (not ok_first or len(merged_cands) < 6) and index is not None and getattr(index, "recs", None):
        for alt_q in queries[1:]:
            alt_probe = dict(cue, query=alt_q, conductor_queries=queries)
            m_alt = _call_match(alt_probe, max(12, top_n // 2))
            alt_cands = list(m_alt.get("candidates") or [])
            for ac in alt_cands:
                if ac.get("i") not in seen_i:
                    ac["matched_via_query"] = alt_q
                    merged_cands.append(ac)
                    seen_i.add(ac.get("i"))
            # Re-evaluate appropriateness across the expanded pool using the Conductor's active query family
            test_cue = dict(cue, query=alt_q, conductor_queries=queries, candidates=list(merged_cands), selected=0)
            ok_now, _ = FG.evaluate_offline_cue_appropriateness(test_cue, style_profile=style_profile, promote_alternatives=True)
            if ok_now and not ok_first:
                merged_cands = list(test_cue["candidates"])
                winning_query = alt_q
                rescued_by_alt = True
                break

    if used_counts is not None and merged_cands:
        top_idx = merged_cands[0].get("i")
        if top_idx is not None:
            used_counts[top_idx] = used_counts.get(top_idx, 0) + 1

    out_cue = dict(m_primary)
    out_cue["query"] = winning_query
    out_cue["conductor_queries"] = queries
    out_cue["conductor_forge_layers"] = list(directive.get("forge_layers") or [])
    out_cue["conductor_ai_prompt"] = str(directive.get("ai_prompt") or "")
    out_cue["narrative_role"] = str(directive.get("narrative_role") or "")
    out_cue["candidates"] = merged_cands[:top_n]
    out_cue["selected"] = 0
    out_cue["conductor_rescued_offline"] = rescued_by_alt
    if rescued_by_alt:
        out_cue["conductor_route"] = "offline_vault_alt"
        out_cue["conductor_note"] = "Conductor found a stronger library match via alternate acoustic query"
    elif merged_cands:
        out_cue["conductor_route"] = "offline_vault"
        out_cue["conductor_note"] = "Matched in your offline sound library"
    else:
        out_cue["conductor_route"] = "needs_synthesis"
        out_cue["conductor_note"] = "Queued for AI Sound Synthesis"
    return out_cue


def build_conductor_session_brief(cues, tier_tag, style_profile, guide_diag, create_stats=None):
    """Assemble the transparent filmmaker-readable Conductor Brief stored on the Studio session."""
    create_stats = create_stats or {}
    total = len(cues or [])
    rescued = sum(1 for c in (cues or []) if c.get("conductor_rescued_offline"))
    created_n = sum(1 for c in (cues or []) if c.get("created_by") in ("local_ai", "cloud_byok"))
    forged_n = sum(1 for c in (cues or []) if c.get("created_by") == "forge")
    vault_n = max(0, total - created_n - forged_n)

    tier_labels = {
        "local_qwen3_1.7b": "Local Qwen3-1.7B Neural Conductor",
        "gemini_cloud": "Gemini Flash Cloud Conductor",
        "neuro_acoustic": "Acoustic Sound Conductor",
    }
    eng_lbl = tier_labels.get(tier_tag, "AI Sound Conductor")
    st_name = (style_profile or {}).get("name") or "Studio Sound Design"

    parts = []
    if vault_n:
        parts.append("%d from library%s" % (vault_n, (" (%d rescued via multi-query)" % rescued) if rescued else ""))
    if created_n:
        parts.append("%d bespoke AI-generated" % created_n)
    if forged_n:
        parts.append("%d 3-layer forged" % forged_n)
    mix_line = ", ".join(parts) if parts else ("%d cues spotted" % total)

    return {
        "engine": tier_tag,
        "engine_label": eng_lbl,
        "style_name": st_name,
        "world_era": (style_profile or {}).get("world_era") or "contemporary",
        "summary": "%s · %s (%s)." % (eng_lbl, st_name, mix_line),
        "counts": {
            "total": total,
            "offline_vault": vault_n,
            "multi_query_rescued": rescued,
            "ai_created": created_n,
            "hybrid_forged": forged_n,
        },
        "guide_diagnosis": guide_diag or {},
    }


# ================================================================== 5. Subprocess Worker Entry Point (`--sfx-run conductor`)
def main(argv=None):
    L.enable_background_qos()
    ap = argparse.ArgumentParser(prog="conductor", description="Search FX Isolated E-core AI Sound Conductor")
    ap.add_argument("--action", default="prompt", choices=("prompt", "diagnose_guide"))
    ap.add_argument("--prompt", default="")
    ap.add_argument("--lane", default="hits")
    ap.add_argument("--style", default="vertical_ott")
    ap.add_argument("--video", default="")
    ap.add_argument("--model-dir", default="")
    ap.add_argument("--data-root", default="")
    ap.add_argument("--mode", default="auto")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    if a.action == "diagnose_guide":
        diag = diagnose_guide_audio(a.video)
        L.write_json(a.out, {"ok": True, "guide_diagnosis": diag})
        return

    import spotter as SP
    st_prof = SP.SOUND_DESIGN_STYLES_BY_ID.get(a.style) or SP.SOUND_DESIGN_STYLES[0]
    gem_k = str(os.environ.get("SFX_GEMINI_API_KEY") or "").strip()
    res = conduct_single_prompt(
        prompt=a.prompt,
        lane=a.lane,
        style_profile=st_prof,
        data_root=a.data_root,
        conductor_dir=a.model_dir,
        gemini_key=gem_k,
        mode=a.mode,
    )
    L.write_json(a.out, {"ok": True, "directive": res})


if __name__ == "__main__":
    main()
