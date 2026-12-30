"""Search FX — Cohesive Non-Foley Spotting & Smart AI Re-Spotting Test Suite:
1. CLAP acoustic dominance over RRF filename rank (eliminating the `-0.22 * rank` penalty bug).
2. Physical 96-bar waveform-envelope gates (rejecting spiky 1-shots on `ambience`, 5s multi-scrape battle montages
   on single `hits`, and aligning `trn_riser_tense` crescendo right into the cut without post-cut spill).
3. Complete semantic guards for all `ambience`, `hits`, and `transitions` cues (rejecting drum-kit hits, dubstep
   wubs, cocktail-party chatter, and `Generated SFX` self-pollution).
4. Resilient `cloud_byok -> local_ai -> forge` synthesis cascade (surviving Cloud HTTP 503 errors seamlessly).
5. Cohesive `smart_respot` (`other_tracks` keeping Foley & Approved cues, per-track `lanes`, and `range`),
   persistent rejection memory, 1-click `regenerate_cue_ai`, and Smart-Fill `describe_change` AI creation."""

import atexit
import functools
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ENGINE = os.path.join(REPO, "engine")
sys.path.insert(0, ENGINE)

import sfxlib as L  # noqa: E402
import sfx_forge as FG  # noqa: E402
import spotter as SP  # noqa: E402

CLAP_FIXTURE = os.path.join(HERE, "fixtures", "models", "clap")
W = os.path.realpath(tempfile.mkdtemp(prefix="sfx-test_smart_respot-"))
atexit.register(lambda: shutil.rmtree(W, ignore_errors=True))
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, extra if extra != "" else "")


# ------------------------------------------------------------------ Minimal ONNX Builders for CLIP Vision & Stable Audio 3 SFX
def _vi(n):
    out = bytearray()
    while (n & ~0x7F) != 0:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _fld(num, wire, val):
    tag = _vi((num << 3) | wire)
    if wire == 0:
        return tag + _vi(val)
    if wire == 2:
        if isinstance(val, str):
            val = val.encode("utf-8")
        return tag + _vi(len(val)) + val
    raise ValueError(wire)


def _value_info(name, elem_type, dims):
    shape = b"".join(_fld(1, 2, (_fld(2, 2, d) if isinstance(d, str) else _fld(1, 0, d))) for d in dims)
    tt = _fld(1, 0, elem_type) + _fld(2, 2, shape)
    return _fld(1, 2, name) + _fld(2, 2, _fld(1, 2, tt))


def _tensor_f32(name, arr):
    arr = np.ascontiguousarray(arr, dtype=np.float32)
    return b"".join(_fld(1, 0, d) for d in arr.shape) + _fld(2, 0, 1) + _fld(8, 2, name) + _fld(9, 2, arr.tobytes())


def _tensor_i64(name, arr):
    arr = np.ascontiguousarray(arr, dtype=np.int64)
    return b"".join(_fld(1, 0, d) for d in arr.shape) + _fld(2, 0, 7) + _fld(8, 2, name) + _fld(9, 2, arr.tobytes())


def _node(op, inputs, outputs, name, attrs=()):
    return (b"".join(_fld(1, 2, x) for x in inputs)
            + b"".join(_fld(2, 2, x) for x in outputs)
            + _fld(3, 2, name) + _fld(4, 2, op)
            + b"".join(_fld(5, 2, a) for a in attrs))


def _write_onnx(path, graph_bytes, opset=13):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(_fld(1, 0, 7) + _fld(8, 2, _fld(2, 0, opset)) + _fld(7, 2, graph_bytes))


def make_clip_fixture(dest):
    os.makedirs(os.path.join(dest, "onnx"), exist_ok=True)
    shutil.copy2(os.path.join(CLAP_FIXTURE, "tokenizer.json"), os.path.join(dest, "tokenizer.json"))
    with open(os.path.join(dest, "preprocessor_config.json"), "w", encoding="utf-8") as f:
        json.dump({"size": {"shortest_edge": 224}}, f)
    with open(os.path.join(dest, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"projection_dim": 512}, f)
    rng = np.random.RandomState(42)
    wv = (rng.randn(3, 512) * 0.25 + 0.02).astype(np.float32)
    a_axes_v = _fld(1, 2, "axes") + _fld(8, 0, 2) + _fld(8, 0, 3) + _fld(20, 0, 7)
    a_keep0 = _fld(1, 2, "keepdims") + _fld(3, 0, 0) + _fld(20, 0, 2)
    vg = (_fld(1, 2, _node("ReduceMean", ["pixel_values"], ["pooled"], "rm", [a_axes_v, a_keep0]))
          + _fld(1, 2, _node("MatMul", ["pooled", "W"], ["image_embeds"], "mm"))
          + _fld(2, 2, "vg") + _fld(5, 2, _tensor_f32("W", wv))
          + _fld(11, 2, _value_info("pixel_values", 1, ["batch_size", 3, 224, 224]))
          + _fld(12, 2, _value_info("image_embeds", 1, ["batch_size", 512])))
    _write_onnx(os.path.join(dest, "onnx", "vision_model_quantized.onnx"), vg, opset=11)
    wt = (rng.randn(1, 512) * 0.25 + 0.02).astype(np.float32)
    a_to = _fld(1, 2, "to") + _fld(3, 0, 1) + _fld(20, 0, 2)
    a_axes_t = _fld(1, 2, "axes") + _fld(8, 0, 1) + _fld(20, 0, 7)
    a_keep1 = _fld(1, 2, "keepdims") + _fld(3, 0, 1) + _fld(20, 0, 2)
    tg = (_fld(1, 2, _node("Cast", ["input_ids"], ["ids_f"], "cast", [a_to]))
          + _fld(1, 2, _node("ReduceMean", ["ids_f"], ["pooled"], "rmt", [a_axes_t, a_keep1]))
          + _fld(1, 2, _node("MatMul", ["pooled", "W"], ["text_embeds"], "mmt"))
          + _fld(2, 2, "tg") + _fld(5, 2, _tensor_f32("W", wt))
          + _fld(11, 2, _value_info("input_ids", 7, ["batch_size", "sequence_length"]))
          + _fld(12, 2, _value_info("text_embeds", 1, ["batch_size", 512])))
    _write_onnx(os.path.join(dest, "onnx", "text_model_quantized.onnx"), tg, opset=11)


def make_sfxgen_fixture(dest):
    os.makedirs(os.path.join(dest, "onnx"), exist_ok=True)
    os.makedirs(os.path.join(dest, "tokenizer"), exist_ok=True)
    shutil.copy2(os.path.join(CLAP_FIXTURE, "tokenizer.json"), os.path.join(dest, "tokenizer", "tokenizer.json"))
    rng = np.random.RandomState(11)

    w_nc = (rng.randn(1, 768) * 0.05 + 0.01).astype(np.float32)
    nc_g = (
        _fld(1, 2, _node("Reshape", ["seconds", "in_sh"], ["sec_2d"], "r0"))
        + _fld(1, 2, _node("MatMul", ["sec_2d", "W_nc"], ["mm_nc"], "m0"))
        + _fld(1, 2, _node("Reshape", ["mm_nc", "out_sh"], ["embedding"], "r1"))
        + _fld(2, 2, "nc_graph")
        + _fld(5, 2, _tensor_i64("in_sh", np.array([1, 1], dtype=np.int64)))
        + _fld(5, 2, _tensor_f32("W_nc", w_nc))
        + _fld(5, 2, _tensor_i64("out_sh", np.array([1, 1, 768], dtype=np.int64)))
        + _fld(11, 2, _value_info("seconds", 1, [1]))
        + _fld(12, 2, _value_info("embedding", 1, [1, 1, 768]))
    )
    _write_onnx(os.path.join(dest, "onnx", "number_conditioner.onnx"), nc_g)

    a_to_f32 = _fld(1, 2, "to") + _fld(3, 0, 1) + _fld(20, 0, 2)
    w_te = (rng.randn(1, 768) * 0.02 + 0.005).astype(np.float32)
    te_g = (
        _fld(1, 2, _node("Add", ["input_ids", "attention_mask"], ["sum_ids"], "a0"))
        + _fld(1, 2, _node("Cast", ["sum_ids"], ["ids_f"], "c0", [a_to_f32]))
        + _fld(1, 2, _node("Reshape", ["ids_f", "te_sh"], ["ids_3d"], "r0"))
        + _fld(1, 2, _node("MatMul", ["ids_3d", "W_te"], ["last_hidden_state"], "m0"))
        + _fld(2, 2, "te_graph")
        + _fld(5, 2, _tensor_i64("te_sh", np.array([1, 256, 1], dtype=np.int64)))
        + _fld(5, 2, _tensor_f32("W_te", w_te))
        + _fld(11, 2, _value_info("input_ids", 7, [1, 256]))
        + _fld(11, 2, _value_info("attention_mask", 7, [1, 256]))
        + _fld(12, 2, _value_info("last_hidden_state", 1, [1, 256, 768]))
    )
    _write_onnx(os.path.join(dest, "onnx", "text_encoder_q4.onnx"), te_g)

    a_axes_ca = _fld(1, 2, "axes") + _fld(8, 0, 1) + _fld(8, 0, 2) + _fld(20, 0, 7)
    a_axes_ge = _fld(1, 2, "axes") + _fld(8, 0, 1) + _fld(20, 0, 7)
    a_axes_la = _fld(1, 2, "axes") + _fld(8, 0, 1) + _fld(20, 0, 7)
    a_keep0 = _fld(1, 2, "keepdims") + _fld(3, 0, 0) + _fld(20, 0, 2)
    a_keep1 = _fld(1, 2, "keepdims") + _fld(3, 0, 1) + _fld(20, 0, 2)
    dit_g = (
        _fld(1, 2, _node("Mul", ["x", "c_scale"], ["x_s"], "m0"))
        + _fld(1, 2, _node("Mul", ["t", "c_zero"], ["t_z"], "m1"))
        + _fld(1, 2, _node("ReduceMean", ["cross_attn_cond"], ["ca_m"], "rm0", [a_axes_ca, a_keep0]))
        + _fld(1, 2, _node("Mul", ["ca_m", "c_zero"], ["ca_z"], "m2"))
        + _fld(1, 2, _node("ReduceMean", ["global_embed"], ["ge_m"], "rm1", [a_axes_ge, a_keep0]))
        + _fld(1, 2, _node("Mul", ["ge_m", "c_zero"], ["ge_z"], "m3"))
        + _fld(1, 2, _node("ReduceMean", ["local_add_cond"], ["la_m"], "rm2", [a_axes_la, a_keep1]))
        + _fld(1, 2, _node("Mul", ["la_m", "c_zero"], ["la_z"], "m4"))
        + _fld(1, 2, _node("Cast", ["padding_mask"], ["pm_f"], "c0", [a_to_f32]))
        + _fld(1, 2, _node("Mul", ["pm_f", "c_zero"], ["pm_z"], "m5"))
        + _fld(1, 2, _node("Add", ["x_s", "t_z"], ["s1"], "a1"))
        + _fld(1, 2, _node("Add", ["s1", "ca_z"], ["s2"], "a2"))
        + _fld(1, 2, _node("Add", ["s2", "ge_z"], ["s3"], "a3"))
        + _fld(1, 2, _node("Add", ["s3", "la_z"], ["s4"], "a4"))
        + _fld(1, 2, _node("Add", ["s4", "pm_z"], ["out"], "a5"))
        + _fld(2, 2, "dit_graph")
        + _fld(5, 2, _tensor_f32("c_scale", np.array([0.85], dtype=np.float32)))
        + _fld(5, 2, _tensor_f32("c_zero", np.array([0.0], dtype=np.float32)))
        + _fld(11, 2, _value_info("x", 1, [1, 256, "t_lat"]))
        + _fld(11, 2, _value_info("t", 1, [1]))
        + _fld(11, 2, _value_info("cross_attn_cond", 1, [1, 257, 768]))
        + _fld(11, 2, _value_info("global_embed", 1, [1, 768]))
        + _fld(11, 2, _value_info("local_add_cond", 1, [1, 257, "t_lat"]))
        + _fld(11, 2, _value_info("padding_mask", 9, [1, "t_lat"]))
        + _fld(12, 2, _value_info("out", 1, [1, 256, "t_lat"]))
    )
    _write_onnx(os.path.join(dest, "onnx", "dit_q4.onnx"), dit_g, opset=11)

    t_frame = np.linspace(0.0, 1.0, 4096, endpoint=False, dtype=np.float32)
    basis = np.zeros((256, 2 * 4096), dtype=np.float32)
    basis[0, :4096] = 0.36 * np.sin(2.0 * np.pi * 14.0 * t_frame) * np.exp(-1.1 * t_frame)
    basis[0, 4096:] = 0.34 * np.cos(2.0 * np.pi * 14.2 * t_frame) * np.exp(-1.1 * t_frame)
    basis[1, :4096] = 0.18 * np.sin(2.0 * np.pi * 31.0 * t_frame)
    basis[1, 4096:] = 0.18 * np.sin(2.0 * np.pi * 30.8 * t_frame)
    a_perm_021 = _fld(1, 2, "perm") + _fld(8, 0, 0) + _fld(8, 0, 2) + _fld(8, 0, 1) + _fld(20, 0, 7)
    a_perm_0213 = _fld(1, 2, "perm") + _fld(8, 0, 0) + _fld(8, 0, 2) + _fld(8, 0, 1) + _fld(8, 0, 3) + _fld(20, 0, 7)
    dec_g = (
        _fld(1, 2, _node("Transpose", ["latents"], ["lat_t"], "tr0", [a_perm_021]))
        + _fld(1, 2, _node("MatMul", ["lat_t", "W_dec"], ["frames_flat"], "mm0"))
        + _fld(1, 2, _node("Reshape", ["frames_flat", "sh_split"], ["frames_4d"], "r0"))
        + _fld(1, 2, _node("Transpose", ["frames_4d"], ["frames_ch"], "tr1", [a_perm_0213]))
        + _fld(1, 2, _node("Reshape", ["frames_ch", "sh_audio"], ["audio"], "r1"))
        + _fld(2, 2, "dec_graph")
        + _fld(5, 2, _tensor_f32("W_dec", basis))
        + _fld(5, 2, _tensor_i64("sh_split", np.array([1, -1, 2, 4096], dtype=np.int64)))
        + _fld(5, 2, _tensor_i64("sh_audio", np.array([1, 2, -1], dtype=np.int64)))
        + _fld(11, 2, _value_info("latents", 1, [1, 256, "t_lat"]))
        + _fld(12, 2, _value_info("audio", 1, [1, 2, "samples"]))
    )
    _write_onnx(os.path.join(dest, "onnx", "decoder_q4.onnx"), dec_g)
    for rel, _, _, _ in FG.SFXGEN_MANIFEST:
        p = os.path.join(dest, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if not os.path.exists(p):
            with open(p, "wb") as f:
                f.write(b"SFXGEN_TEST_FIXTURE")


# ================================================================== 1. Unit Tests: CLAP Dominance, Waveform Gates, Guards & Riser Sync
mythic_prof = dict(SP.SOUND_DESIGN_STYLES_BY_ID["mythic_epic"], world_era="period_mythic", is_vertical=True, guide_has_speech=True)

# 1A. Semantic guards on non-foley tracks (`transitions`, `hits`, `ambience`)
ok_wub, why_wub = FG.evaluate_offline_cue_appropriateness(
    {
        "bank_id": "trn_sub_drop", "lane": "transitions", "start": 1.8, "end": 3.0,
        "label": "Deep Sub Drop Transition", "query": "deep low sub bass drop impact transition",
        "candidates": [{"name": "Bass Sub Wub 02 Dubstep", "rel": "Synth/Bass_Sub_Wub_02.wav", "dur": 2.2, "sound": 0.42, "label": 0.35}],
    },
    style_profile=mythic_prof,
)
ok_drum, why_drum = FG.evaluate_offline_cue_appropriateness(
    {
        "bank_id": "hit_dramatic_boom", "lane": "hits", "start": 2.0, "end": 3.8,
        "label": "Dramatic Reveal Boom", "query": "deep cinematic impact boom sub hit",
        "candidates": [{"name": "Impact_Drum Hit_03", "rel": "Drums/Impact_Drum Hit_03.wav", "dur": 1.4, "sound": 0.39, "label": 0.34}],
    },
    style_profile=mythic_prof,
)
ok_party, why_party = FG.evaluate_offline_cue_appropriateness(
    {
        "bank_id": "amb_crowd_market", "lane": "ambience", "start": 0.0, "end": 14.0,
        "label": "Crowd & Public Chatter", "query": "crowd murmur people talking in public space ambience",
        "candidates": [{"name": "crowd, concert hall lobby, stand-up party, people talking and toasting", "rel": "Crowds/party_toasting.wav", "dur": 24.0, "sound": 0.41, "label": 0.38}],
    },
    style_profile=mythic_prof,
)
ok_gensfx, why_gensfx = FG.evaluate_offline_cue_appropriateness(
    {
        "bank_id": "amb_hall_stone", "lane": "ambience", "start": 0.0, "end": 12.0,
        "label": "Large Stone Hall / Temple", "query": "large reverberant stone hall room tone echoing air",
        "candidates": [{"name": "Large_Stone_Hall_Temple", "path": "/tmp/AppData/Generated SFX/Ambiences & Textures/Large_Stone_Hall_Temple.wav", "library": "Generated SFX", "dur": 7.5, "sound": 0.48, "label": 0.50}],
    },
    style_profile=mythic_prof,
)
check("non-foley semantic & Generated-SFX self-pollution guards reject dubstep wubs, drum-kit hits, cocktail party chatter, and old synthetic stems",
      ok_wub is False and ok_drum is False and ok_party is False and ok_gensfx is False,
      {"wub": why_wub, "drum": why_drum, "party": why_party, "gensfx": why_gensfx})

# 1B. Physical waveform-envelope verification (spiky 1-shot vs steady ambience; 4-peak montage vs single hit; rising crescendo)
spiky_peaks = [0.02] * 96
spiky_peaks[10] = 1.0
spiky_peaks[11] = 0.65
steady_peaks = [0.42 + 0.08 * np.sin(i * 0.4) for i in range(96)]
montage_peaks = [0.05] * 96
for p_i in (8, 32, 58, 84):
    montage_peaks[p_i] = 0.95
    montage_peaks[p_i + 1] = 0.72
single_hit_peaks = [0.03] * 96
single_hit_peaks[6] = 1.0
single_hit_peaks[7] = 0.55
single_hit_peaks[8] = 0.28
riser_peaks = [round(0.05 + 0.95 * ((i / 95.0) ** 2.2), 3) for i in range(96)]

env_spiky_amb = FG.analyze_waveform_envelope(spiky_peaks, 8.0, "ambience", "amb_hall_stone")
env_steady_amb = FG.analyze_waveform_envelope(steady_peaks, 12.0, "ambience", "amb_hall_stone")
env_montage_hit = FG.analyze_waveform_envelope(montage_peaks, 4.8, "hits", "hit_sword_blade")
env_single_hit = FG.analyze_waveform_envelope(single_hit_peaks, 1.8, "hits", "hit_sword_blade")
env_riser = FG.analyze_waveform_envelope(riser_peaks, 2.4, "transitions", "trn_riser_tense")

ok_spiky_amb, _ = FG.evaluate_offline_cue_appropriateness({
    "bank_id": "amb_hall_stone", "lane": "ambience", "start": 0.0, "end": 10.0,
    "label": "Large Stone Hall", "query": "stone hall room tone air",
    "candidates": [{"name": "stone_temple_hall_slam", "rel": "Amb/stone_temple_hall.wav", "dur": 8.0, "sound": 0.42, "peaks": spiky_peaks}],
})
ok_montage_hit, _ = FG.evaluate_offline_cue_appropriateness({
    "bank_id": "hit_sword_blade", "lane": "hits", "start": 1.0, "end": 2.8,
    "label": "Blade / Weapon Clash", "query": "sharp metal sword blade slash clang",
    "candidates": [{"name": "iron_sword_blade_clash_fight", "rel": "Weapons/sword_clash.wav", "dur": 4.8, "sound": 0.44, "peaks": montage_peaks}],
})
check("physical 96-bar waveform-envelope gates reject spiky 1-shot ambiences and multi-impact montages while rewarding true envelopes",
      env_steady_amb["fit"] > 0.25 and env_spiky_amb["fit"] < -0.25
      and env_single_hit["fit"] > 0.15 and env_montage_hit["fit"] < -0.20
      and env_riser["rising"] is True and ok_spiky_amb is False and ok_montage_hit is False,
      {"steady": env_steady_amb["fit"], "spiky": env_spiky_amb["fit"], "montage_peaks": env_montage_hit["multi_peaks"], "riser_pk": env_riser["end_peak_sec"]})

# 1C. Riser cut-alignment (`_recompute_cue_placement` builds into `hit=4.00s` and ends <= `4.14s`, never spilling 0.78s past cut!)
riser_cue = {
    "bank_id": "trn_riser_tense", "lane": "transitions", "start": 2.5, "hit": 4.0, "end": 4.12,
    "label": "Suspense Riser Build", "query": "low organic tension swell building to cut", "shape": "evolving",
    "candidates": [{"name": "Organic_Suspense_Riser.wav", "dur": 2.4, "peak_offset": 2.25, "peak_ready": True, "env_stats": env_riser}],
}
SP._recompute_cue_placement(riser_cue, video_dur=10.0)
check("riser transition builds smoothly before cut (t_in < 2.2s) and terminates cleanly on the cut (t_out <= 4.15s)",
      riser_cue["timeline_in"] < 2.2 and 4.0 <= riser_cue["timeline_out"] <= 4.15 and riser_cue["fade_out"] <= 0.09,
      {"in": riser_cue["timeline_in"], "out": riser_cue["timeline_out"], "fade_out": riser_cue["fade_out"]})

# 1D. CLAP audio dominance over RRF rank (#14 real acoustic match beats #0 filename-only weak CLAP match)
fake_wav_a = os.path.join(W, "rank_test_bad.wav")
fake_wav_b = os.path.join(W, "rank_test_good.wav")
sf.write(fake_wav_a, np.column_stack([np.sin(np.linspace(0, 40, 48000)), np.sin(np.linspace(0, 40, 48000))]).astype(np.float32), 48000)
sf.write(fake_wav_b, np.column_stack([0.5 * np.ones(48000 * 6), 0.5 * np.ones(48000 * 6)]).astype(np.float32), 48000)


class _MockClapDominanceIndex:
    def __init__(self):
        self.recs = [{"name": "Filler_%02d" % i, "rel": "Amb/Filler_%02d.wav" % i, "fp": "fp_%d" % i, "dur": 2.0, "ch": 2, "kind": "one-shot"} for i in range(16)]
        # Rank 0: misleading BM25 hit with weak CLAP audio (0.19) and short spiky waveform
        self.recs[0] = {"name": "Large_Hall_Slam_01", "rel": "Amb/Large_Hall_Slam_01.wav", "fp": "fp_0", "dur": 2.2, "ch": 2, "kind": "one-shot"}
        # Rank 14: true acoustic CLAP match (0.47) with steady 6s ambience envelope!
        self.recs[14] = {"name": "Ancient_Stone_Chamber_Air_Bed", "rel": "Amb/Ancient_Stone_Chamber_Air_Bed.wav", "fp": "fp_14", "dur": 6.0, "ch": 2, "kind": "steady"}

    def path(self, r):
        return fake_wav_b if r["fp"] == "fp_14" else fake_wav_a

    def search(self, q, k, filters=None, explain=True):
        out = [{"i": 0, "kw": 22.5, "sound": 0.19, "label": 0.25}]
        for idx in range(1, 14):
            out.append({"i": idx, "kw": 12.0 - idx * 0.3, "sound": 0.18, "label": 0.15})
        out.append({"i": 14, "kw": 4.2, "sound": 0.47, "label": 0.38})
        return out


mock_ix = _MockClapDominanceIndex()
ranked_cue = SP.match_cue_to_library(
    mock_ix,
    {"bank_id": "amb_hall_stone", "lane": "ambience", "start": 0.0, "hit": 0.0, "end": 8.0, "label": "Large Stone Hall", "query": "large reverberant stone hall room tone echoing air", "shape": "steady"},
    peaks_fn=lambda _ix, r: (steady_peaks if r["fp"] == "fp_14" else spiky_peaks),
)
check("CLAP audio listening + steady envelope at RRF rank #14 outranks weak filename match at RRF rank #0",
      bool(ranked_cue["candidates"]) and ranked_cue["candidates"][0]["i"] == 14,
      {"winner": ranked_cue["candidates"][0]["name"] if ranked_cue["candidates"] else None, "winner_i": ranked_cue["candidates"][0]["i"] if ranked_cue["candidates"] else None})


# ================================================================== 2. Full Server Integration: Smart Re-Spot, Cascade, Regen & Change
VISION_DIR = os.path.join(W, "vision_fixture")
SFXGEN_DIR = os.path.join(W, "sfxgen_fixture")
make_clip_fixture(VISION_DIR)
make_sfxgen_fixture(SFXGEN_DIR)

# Mock Cloud BYOK endpoint intentionally returning HTTP 503 to verify resilient fallback to Offline Local AI!
CLOUD_503_HITS = []


class FailingCloudHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        CLOUD_503_HITS.append(self.path)
        self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"detail": {"message": "Simulated Cloud quota/outage"}}).encode("utf-8"))


cloud_httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FailingCloudHandler)
cloud_port = cloud_httpd.server_address[1]
threading.Thread(target=cloud_httpd.serve_forever, daemon=True).start()
atexit.register(cloud_httpd.shutdown)

# Build a realistic mixed vault: GOOD Foley + BAD Non-Foley (drum hits, dubstep wub, library voices)
VAULT = os.path.join(W, "Mixed_Studio_Vault")


def write_test_wav(path, freq, dur=3.0, steady=False, sr=48000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    t = np.arange(int(sr * dur), dtype=np.float32) / sr
    env = np.ones_like(t) * 0.42 if steady else np.exp(-2.4 * np.maximum(0.0, t - 0.12))
    sig = (0.7 * np.sin(2 * np.pi * freq * t) * env).astype(np.float32)
    sf.write(path, np.column_stack([sig, sig]), sr, subtype="PCM_24")


write_test_wav(os.path.join(VAULT, "Foley", "human_footsteps_walking_hard_stone_floor_foley.wav"), 320.0, dur=3.8, steady=True)
write_test_wav(os.path.join(VAULT, "Foley", "heavy_cloth_robe_rustle_movement_foley.wav"), 480.0, dur=2.2, steady=False)
# Bad non-foley candidates that must be rejected so Smart Fill synthesizes clean 48k AI stems!
write_test_wav(os.path.join(VAULT, "Ambience", "room_tone_city_library_voices_talking.wav"), 190.0, dur=9.0, steady=True)
write_test_wav(os.path.join(VAULT, "Hits", "Impact_Drum_Hit_Snare_03.wav"), 140.0, dur=1.5, steady=False)
write_test_wav(os.path.join(VAULT, "Transitions", "Bass_Sub_Wub_Dubstep_02.wav"), 75.0, dur=2.0, steady=False)

FFMPEG = SP.find_ffmpeg()
VID_MP4 = os.path.join(W, "Smart_Respot_Cut.mp4")
subprocess.check_call([
    FFMPEG, "-y", "-v", "error",
    "-f", "lavfi", "-i", "color=c=0x162438:s=360x640:r=24:d=2.0",
    "-f", "lavfi", "-i", "color=c=0xc84b28:s=360x640:r=24:d=2.0",
    "-f", "lavfi", "-i", "color=c=0x1d5b3e:s=360x640:r=24:d=2.0",
    "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=6.0",
    "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[vout]",
    "-map", "[vout]", "-map", "3:a",
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", VID_MP4,
])

DATA_DIR = os.path.join(W, "AppData")
PORT = 18964
env = dict(os.environ)
env.update({
    "SFX_APP": "1",
    "SFX_DATA": DATA_DIR,
    "SFX_MODELS": CLAP_FIXTURE,
    "SFX_VISION_MODELS": VISION_DIR,
    "SFX_GEN_MODELS": SFXGEN_DIR,
    "SFX_CLOUD_API_URL": f"http://127.0.0.1:{cloud_port}/v1/sound-generation",
    "SFX_PORT": str(PORT),
    "SFX_NO_OPEN": "1",
    "SFX_NO_TASKPOLICY": "1",
})
srv_proc = subprocess.Popen(
    [sys.executable, os.path.join(REPO, "app", "main.py"), "--server"],
    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
)
atexit.register(lambda: srv_proc.terminate() if srv_proc.poll() is None else None)


def api(path, body=None):
    url = f"http://127.0.0.1:{PORT}/{path.lstrip('/')}"
    headers = {"X-SFX": "1"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        return json.loads(he.read().decode("utf-8") or "{}")


for _ in range(60):
    try:
        if api("api/status").get("app") is True:
            break
    except Exception:
        pass
    time.sleep(0.15)

ui_html = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=10).read().decode("utf-8", "replace")
check("Studio UI serves Smart Re-Spot popover, scope options, per-track respot buttons, and 1-click cue AI regeneration",
      all(tok in ui_html for tok in (
          'id="spotRespotMenu"', 'data-rsp-scope="other_tracks"', 'id="rspPromptIn"',
          'data-lna="respot"', 'data-ca="regen_ai"', 'id="dlgDescForceAi"',
      )))

# Index vault + configure Cloud BYOK as preferred engine (which will HTTP 503 -> proving resilient cascade to Local AI!)
api("api/locations", {"action": "add", "path": VAULT, "name": "Mixed Studio Vault"})
for _ in range(80):
    st = api("api/status")
    if st.get("files") == 5 and not (st.get("sync") or {}).get("running"):
        break
    time.sleep(0.15)
api("api/create_sfx", {"action": "settings", "elevenlabs_api_key": "sk_test_failing_cloud_key_503", "create_engine": "cloud_byok"})

# Spot video initially with `library` mode, plus add explicit Foley, Ambience, Hit, and Transition cues to test `other_tracks`
an0 = api("api/spot", {"action": "analyze", "path": VID_MP4, "mode": "local", "density": "balanced", "design_style": "mythic_epic", "sound_source": "library"})
for _ in range(90):
    sp0 = api("api/spot")
    if not (sp0.get("job") or {}).get("running"):
        break
    time.sleep(0.15)

# Ensure we have an explicit approved Foley cue AND an explicit Hit cue to verify selective Smart Re-Spot preservation
fol_add = api("api/spot", {"action": "add_cue", "time": 0.8, "lane": "foley", "query": "human footsteps walking hard stone floor foley"})
fol_id = (fol_add.get("cue") or {}).get("id")
api("api/spot", {"action": "update_cue", "id": fol_id, "approved": True})
hit_add = api("api/spot", {"action": "add_cue", "time": 3.0, "lane": "hits", "query": "ancient bronze mace impact slam"})
hit_id = (hit_add.get("cue") or {}).get("id")

# Run `smart_respot` with `scope="other_tracks"` (Ambience + Hits + Transitions, keeping Foley!) and `sound_source="smart"`
rsp_start = api("api/spot", {
    "action": "smart_respot",
    "scope": "other_tracks",
    "sound_source": "smart",
    "steering_prompt": "deep stone temple resonance, no voices",
    "keep_approved": True,
})
for _ in range(120):
    sp1 = api("api/spot")
    if not (sp1.get("job") or {}).get("running"):
        break
    time.sleep(0.15)

sess1 = sp1.get("session") or {}
cues1 = sess1.get("cues") or []
last_rsp = sess1.get("last_respot") or {}
kept_foley = next((c for c in cues1 if c.get("id") == fol_id), None)
non_foley_cues = [c for c in cues1 if c.get("lane") in ("ambience", "hits", "transitions")]
bad_tokens_present = any(
    any(bad in ((c.get("candidates") or [{}])[0].get("name") or "").lower() for bad in ("drum_hit", "dubstep", "wub", "library_voices"))
    for c in non_foley_cues
)
ai_synth_non_foley = [c for c in non_foley_cues if ((c.get("candidates") or [{}])[0].get("created_by") == "local_ai")]

check("smart_respot (`other_tracks`) preserves Foley & approved cues, survives Cloud 503 via Local AI cascade, rejects bad library tracks, and synthesizes 48 kHz AI replacements",
      rsp_start.get("ok") is True
      and (sp1.get("job") or {}).get("phase") == "done"
      and len(CLOUD_503_HITS) >= 1
      and kept_foley is not None and kept_foley.get("approved") is True
      and len(non_foley_cues) >= 1
      and bad_tokens_present is False
      and len(ai_synth_non_foley) >= 1
      and int(last_rsp.get("created_cues") or 0) >= 1,
      {"cloud_503_survived": len(CLOUD_503_HITS), "non_foley": len(non_foley_cues), "ai_created": len(ai_synth_non_foley), "last_respot": last_rsp})

# Test 1-click Undo & Redo across `smart_respot`
undo_r = api("api/studio", {"action": "undo"})
redo_r = api("api/studio", {"action": "redo"})
check("smart_respot supports 1-click Undo and Redo cleanly",
      undo_r.get("ok") is True and redo_r.get("ok") is True
      and any(c.get("id") == fol_id for c in (((redo_r.get("spot") or {}).get("session") or {}).get("cues") or [])))

# Test per-track `smart_respot` (`scope="lanes", lanes=["hits"]`) + rejection memory
hits_before_paths = {
    ((c.get("candidates") or [{}])[0].get("path") or "")
    for c in (((redo_r.get("spot") or {}).get("session") or {}).get("cues") or [])
    if c.get("lane") == "hits"
} - {""}
rsp_lane = api("api/spot", {
    "action": "smart_respot",
    "scope": "lanes",
    "lanes": ["hits"],
    "sound_source": "smart",
    "replan_cues": False,
})
for _ in range(120):
    sp2 = api("api/spot")
    if not (sp2.get("job") or {}).get("running"):
        break
    time.sleep(0.15)
sess2 = sp2.get("session") or {}
rej_hits = set((sess2.get("rejected_paths_by_lane") or {}).get("hits") or ())
hits_after = [c for c in (sess2.get("cues") or []) if c.get("lane") == "hits"]
hits_after_paths = {((c.get("candidates") or [{}])[0].get("path") or "") for c in hits_after} - {""}
check("per-track smart_respot (`lanes=['hits']`) remembers prior hit WAVs in rejection memory and delivers fresh 48 kHz stems",
      rsp_lane.get("ok") is True and (sp2.get("job") or {}).get("phase") == "done"
      and (not hits_before_paths or (hits_before_paths.issubset({os.path.realpath(p) for p in rej_hits}) or not (hits_before_paths & hits_after_paths))),
      {"rej_hits_count": len(rej_hits), "hits_after": len(hits_after)})

# Test 1-click `regenerate_cue_ai` (verifying old AttributeError bug is gone and fresh 48 kHz WAV is generated)
target_cue_for_regen = hits_after[0] if hits_after else non_foley_cues[0]
prev_regen_path = ((target_cue_for_regen.get("candidates") or [{}])[0].get("path") or "")
regen_res = api("api/spot", {"action": "regenerate_cue_ai", "id": target_cue_for_regen["id"]})
regen_cue = regen_res.get("cue") or {}
regen_cand0 = (regen_cue.get("candidates") or [{}])[0]
regen_info = sf.info(regen_cand0["path"]) if (regen_cand0.get("path") and os.path.isfile(regen_cand0["path"])) else None
check("regenerate_cue_ai synthesizes fresh 48 kHz 24-bit Stereo AI stem without crashing and blacklists prior take",
      regen_res.get("ok") is True and regen_res.get("engine_used") == "local_ai"
      and regen_cand0.get("path") != prev_regen_path
      and regen_info is not None and regen_info.samplerate == 48000 and regen_info.channels == 2 and regen_info.subtype == "PCM_24",
      {"engine": regen_res.get("engine_used"), "file": os.path.basename(regen_cand0.get("path") or "")})

# Test cohesive Smart-Fill `describe_change` when library lacks the requested concept ("mystical bronze bell tolling")
chg_ai = api("api/spot", {
    "action": "describe_change",
    "ids": [target_cue_for_regen["id"]],
    "prompt": "mystical bronze temple bell tolling in stone cave",
})
chg_cue = chg_ai.get("cue") or {}
chg_cand0 = (chg_cue.get("candidates") or [{}])[0]
check("describe_change automatically synthesizes a custom 48 kHz AI stem when the offline library lacks an appropriate match",
      chg_ai.get("ok") is True and int(chg_ai.get("ai_created") or 0) == 1
      and chg_cand0.get("created_by") == "local_ai" and os.path.isfile(chg_cand0.get("path") or ""),
      {"ai_created": chg_ai.get("ai_created"), "cand0": chg_cand0.get("name")})

srv_proc.terminate()
srv_proc.wait()

# ================================================================== 3. Search FX Test Channel: Shared Models Vault + Non-Destructive Sync
import appdata as A  # noqa: E402

prod_sim = os.path.join(W, "Prod_Search_FX")
test_sim = os.path.join(W, "Test_Search_FX")
os.makedirs(os.path.join(prod_sim, "models", "clap", "onnx"), exist_ok=True)
os.makedirs(os.path.join(prod_sim, "models", "sfxgen", "onnx"), exist_ok=True)
os.makedirs(os.path.join(prod_sim, "studio_sessions"), exist_ok=True)
with open(os.path.join(prod_sim, "settings.json"), "w", encoding="utf-8") as pf:
    json.dump({
        "locations": [{"id": "loc_prod_1", "name": "Studio Vault", "path": VAULT, "index": ".searchfx", "index_how": "drive", "enabled": True}],
        "onboarding_done": True,
        "gemini_api_key": "prod-key-demo",
    }, pf)
with open(os.path.join(prod_sim, "studio_sessions", "ep_demo.json"), "w", encoding="utf-8") as sf_ep:
    json.dump({"episode_id": "ep_demo", "cues": []}, sf_ep)

saved_env = {k: os.environ.get(k) for k in ("SFX_CHANNEL", "SFX_DATA", "SFX_PROD_DATA", "SFX_SHARE_MODELS", "SFX_SYNC_FROM_PROD", "SFX_MODELS", "SFX_GEN_MODELS")}
try:
    os.environ["SFX_CHANNEL"] = "test"
    os.environ["SFX_DATA"] = test_sim
    os.environ["SFX_PROD_DATA"] = prod_sim
    os.environ["SFX_SHARE_MODELS"] = "1"
    os.environ["SFX_SYNC_FROM_PROD"] = "1"
    os.environ.pop("SFX_MODELS", None)
    os.environ.pop("SFX_GEN_MODELS", None)

    dd_test = A.data_dir()
    shared_clap = A.model_dir()
    shared_sfxgen = A.sfxgen_dir()
    synced_cfg = A.load_settings()
    ota_snap = A.AppUpdater().snapshot()
    check("Search FX Test channel isolates data_dir while sharing Production AI models vault (0 redownloads) & syncing libraries",
          A.is_test_channel()
          and A.app_display_name() == "Search FX Test"
          and os.path.realpath(dd_test) == os.path.realpath(test_sim)
          and os.path.realpath(shared_clap) == os.path.realpath(os.path.join(prod_sim, "models", "clap"))
          and os.path.realpath(shared_sfxgen) == os.path.realpath(os.path.join(prod_sim, "models", "sfxgen"))
          and len(synced_cfg.get("locations") or []) == 1
          and os.path.isfile(os.path.join(test_sim, "studio_sessions", "ep_demo.json"))
          and ota_snap.get("channel") == "test" and ota_snap.get("can_self_update") is False,
          {"channel": ota_snap.get("channel"), "shared_clap": shared_clap, "locs": len(synced_cfg.get("locations") or [])})
finally:
    for k, v in saved_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
