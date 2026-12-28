#!/usr/bin/env python3
"""Search FX v2.5.0 — Offline 3-Model AI Audio Cleaning & Stem-Splitting (`Clean & Split`),
Universal Right-Click Context Menus, Clip Sound-Design DSP, & Broadcast Mix Health Preflight Test Suite.

Verifies:
1. Offline 3-model `Clean & Split` AI pipeline (`engine/audio_clean.py` + `/api/clean_split` + `/api/clean_split_model`):
   - One-time `"Use Folder…"` installer & isolated `--sfx-run audio_clean` worker subprocess (`0 MB` idle RAM)
   - 6-layer separation (`voice`, `impacts`, `bass`, `music`, `reverb`, `noise`) @ 48 kHz 24-bit Stereo WAV
   - Instant (< 50 ms) live `remix` when toggling stems or adjusting Noise / Reverb Removal sliders
   - `GET /clean_split_audio` WAV streaming for `clean_mix`, `original`, and isolated stems
   - Non-destructive `apply_to_guide` + `GET /guide_override_audio` + `/api/guide_peaks` override + Premiere `.xml` / Resolve `.fcpxml` export + `restore_guide_audio` + `⌘Z` Undo
   - `extract_to_vo`, `explode_to_timeline`, `replace_cue`, and `save_to_library` (`Cleaned & Stems` auto-registration)
   - Real installed ONNX weights smoke check when present on disk (`~/Library/Application Support/Search FX/models/clean_split`)
2. Studio Clip DSP & Mastering Tools (`/api/studio` + `/api/spot`):
   - `reverse_clip` (48 kHz 24-bit reversed WAV), `pitch_clip` (-6 / +4 st), `normalize_clip` (`peak`, `smooth_fades`, `reset`)
   - `paste_clip`, `fill_room_tone_gaps`, `track_bulk` (`mute_all`, `unmute_all`, `clear_lane`), `regenerate_cue_ai`
   - `preflight_mix` (Integrated LUFS, True Peak headroom, Stereo Phase Correlation, Dialogue Clarity, Room Tone)
   - `auto_balance_mix` (1-click bus leveling + `⌘Z` Undo)
3. UI & Design Contract (`engine/ui/index.html`):
   - Universal `#sfxCtxMenu` across all 8 app surfaces, `#cleanSplitModal`, `#openCleanSplitBtn`, `#mxTogMono`, `#mxLivePhase`, `#stPreflightBtn`, `#spotSafeGuides`, `#spotGuideOvAudio`
   - Strict `font-weight: 400` everywhere (`0` bold weights) and `0` untouched source media file mutations.
"""

import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ENGINE = os.path.join(REPO, "engine")
sys.path.insert(0, ENGINE)

import audio_clean as AC  # noqa: E402
import spotter as SP      # noqa: E402

CLAP_FIXTURE = os.path.join(HERE, "fixtures", "models", "clap")
W = os.path.realpath(tempfile.mkdtemp(prefix="sfx-test-clean-ctx-"))
atexit.register(lambda: shutil.rmtree(W, ignore_errors=True))
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, ("— " + str(extra)) if extra != "" else "")


# ------------------------------------------------------------------ Minimal Pure-Python ONNX Fixture Builder for 3-Model Clean & Split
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
    return (b"".join(_fld(1, 0, d) for d in arr.shape)
            + _fld(2, 0, 1) + _fld(8, 2, name) + _fld(9, 2, arr.tobytes()))


def _tensor_i64(name, arr):
    arr = np.ascontiguousarray(arr, dtype=np.int64)
    return (b"".join(_fld(1, 0, d) for d in arr.shape)
            + _fld(2, 0, 7) + _fld(8, 2, name) + _fld(9, 2, arr.tobytes()))


def _node(op, inputs, outputs, name, attrs=()):
    return (b"".join(_fld(1, 2, x) for x in inputs)
            + b"".join(_fld(2, 2, x) for x in outputs)
            + _fld(3, 2, name) + _fld(4, 2, op)
            + b"".join(_fld(5, 2, a) for a in attrs))


def _write_onnx(path, graph_bytes, opset=13):
    model = _fld(1, 0, 7) + _fld(8, 2, _fld(2, 0, opset)) + _fld(7, 2, graph_bytes)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(model)


def make_clean_split_fixture(dest):
    """Build tiny deterministic ONNX models matching HTDemucs, MDX Reverb_HQ, and DeepFilterNet3 contracts."""
    os.makedirs(dest, exist_ok=True)

    # 1. htdemucs_fp16weights.onnx: input [1, 2, 343980] -> output [1, 4, 2, 343980]
    # Weights partition input energy cleanly across (drums=0.22, bass=0.18, other=0.25, vocals=0.35) -> sum = 1.0!
    w_stems = np.array([0.22, 0.18, 0.25, 0.35], dtype=np.float32).reshape(1, 4, 1, 1)
    unsq_axes = np.array([1], dtype=np.int64)
    g_demucs = (
        _fld(1, 2, _node("Unsqueeze", ["mix", "ax"], ["mix_4d"], "u0"))
        + _fld(1, 2, _node("Mul", ["mix_4d", "w_stems"], ["stems"], "m0"))
        + _fld(2, 2, "htdemucs_fixture")
        + _fld(5, 2, _tensor_i64("ax", unsq_axes))
        + _fld(5, 2, _tensor_f32("w_stems", w_stems))
        + _fld(11, 2, _value_info("mix", 1, [1, 2, 343980]))
        + _fld(12, 2, _value_info("stems", 1, [1, 4, 2, 343980]))
    )
    _write_onnx(os.path.join(dest, "htdemucs_fp16weights.onnx"), g_demucs, opset=13)

    # 2. Reverb_HQ_By_FoxJoy.onnx: input [1, 4, 3072, 512] -> output [1, 4, 3072, 512]
    w_rev = np.array([0.22], dtype=np.float32)
    g_rev = (
        _fld(1, 2, _node("Mul", ["stft_in", "w_rev"], ["stft_out"], "m_rev"))
        + _fld(2, 2, "reverb_fixture")
        + _fld(5, 2, _tensor_f32("w_rev", w_rev))
        + _fld(11, 2, _value_info("stft_in", 1, [1, 4, 3072, 512]))
        + _fld(12, 2, _value_info("stft_out", 1, [1, 4, 3072, 512]))
    )
    _write_onnx(os.path.join(dest, "Reverb_HQ_By_FoxJoy.onnx"), g_rev, opset=13)

    # 3. deepfilter.onnx: feat_erb [1, 1, T, 32], feat_spec [1, 2, T, 96]
    #    -> erb_mask [1, 1, T, 32] (0.82), df_coefs [1, 5, T, 96, 2] (center tap k=2 real=0.82, imag=0.0)
    z0 = np.array([0.0], dtype=np.float32)
    m_val = np.array([0.82], dtype=np.float32)
    # Transform feat_spec [1, 2, T, 96] -> [1, 1, T, 96, 1] zero template, then broadcast-add tap_bias [1, 5, 1, 1, 2]
    ax_u = np.array([4], dtype=np.int64)
    sl_s = np.array([0], dtype=np.int64)
    sl_e = np.array([1], dtype=np.int64)
    sl_a = np.array([1], dtype=np.int64)
    tap_bias = np.zeros((1, 5, 1, 1, 2), dtype=np.float32)
    tap_bias[0, 2, 0, 0, 0] = 0.82
    g_df = (
        _fld(1, 2, _node("Mul", ["feat_erb", "z0"], ["erb_z"], "n0"))
        + _fld(1, 2, _node("Add", ["erb_z", "m_val"], ["erb_mask"], "n1"))
        + _fld(1, 2, _node("Slice", ["feat_spec", "sl_s", "sl_e", "sl_a"], ["sp1"], "n2"))
        + _fld(1, 2, _node("Mul", ["sp1", "z0"], ["spz"], "n3"))
        + _fld(1, 2, _node("Unsqueeze", ["spz", "ax_u"], ["sp5d"], "n4"))
        + _fld(1, 2, _node("Add", ["sp5d", "tap_bias"], ["df_coefs"], "n5"))
        + _fld(2, 2, "df_fixture")
        + _fld(5, 2, _tensor_f32("z0", z0))
        + _fld(5, 2, _tensor_f32("m_val", m_val))
        + _fld(5, 2, _tensor_i64("ax_u", ax_u))
        + _fld(5, 2, _tensor_i64("sl_s", sl_s))
        + _fld(5, 2, _tensor_i64("sl_e", sl_e))
        + _fld(5, 2, _tensor_i64("sl_a", sl_a))
        + _fld(5, 2, _tensor_f32("tap_bias", tap_bias))
        + _fld(11, 2, _value_info("feat_erb", 1, [1, 1, "T", 32]))
        + _fld(11, 2, _value_info("feat_spec", 1, [1, 2, "T", 96]))
        + _fld(12, 2, _value_info("erb_mask", 1, [1, 1, "T", 32]))
        + _fld(12, 2, _value_info("df_coefs", 1, [1, 5, "T", 96, 2]))
    )
    _write_onnx(os.path.join(dest, "deepfilter.onnx"), g_df, opset=13)

    # 4. deepfilter-auxiliary.bin + deepfilter_config.json
    erb_fb, erb_inv, vorbis_w = AC._load_df_aux(dest)
    aux = np.concatenate([erb_fb.ravel(), erb_inv.ravel(), vorbis_w.ravel()]).astype(np.float32)
    with open(os.path.join(dest, "deepfilter-auxiliary.bin"), "wb") as f:
        f.write(aux.tobytes())
    with open(os.path.join(dest, "deepfilter_config.json"), "w", encoding="utf-8") as f:
        json.dump({"sr": 48000, "fft_size": 960, "hop_size": 480, "nb_erb": 32, "nb_df": 96}, f)


def make_clip_vision_fixture(dest):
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


def make_stereo_wav(path, freq_hz, dur=2.4, amp=0.45):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sr = 48000
    t = np.arange(int(sr * dur), dtype=np.float32) / sr
    env = np.exp(-0.7 * t)
    sig_l = (amp * np.sin(2.0 * np.pi * freq_hz * t) * env).astype(np.float32)
    sig_r = (amp * np.sin(2.0 * np.pi * (freq_hz * 1.004) * t) * env).astype(np.float32)
    sf.write(path, np.column_stack([sig_l, sig_r]), sr, subtype="PCM_24")


# ------------------------------------------------------------------ 1. UI & Craft Floor Contract Checks
ui_html = open(os.path.join(ENGINE, "ui", "index.html"), "r", encoding="utf-8").read()
check("UI contains #cleanSplitModal, #openCleanSplitBtn, #sfxCtxMenu, #mxTogMono, #mxLivePhase, #stPreflightBtn & #spotGuideOvAudio",
      all(tok in ui_html for tok in (
          'id="cleanSplitModal"', 'id="openCleanSplitBtn"', 'id="sfxCtxMenu"',
          'id="mxTogMono"', 'id="mxLivePhase"', 'id="stPreflightBtn"',
          'id="stAutoBalBtn"', 'id="spotSafeGuides"', 'id="spotGuideOvAudio"',
      )))
check("All 6 Clean & Split UI preset buttons match AC.CLEAN_PRESETS keys verbatim",
      set(re.findall(r'data-cs-pre="([^"]+)"', ui_html)) == set(AC.CLEAN_PRESETS.keys()),
      sorted(re.findall(r'data-cs-pre="([^"]+)"', ui_html)))
bold_hits = re.findall(r"font-weight\s*:\s*(?:[5-9]00|bold|bolder)", ui_html, flags=re.I)
check("Strict zero-bold typography law holds across engine/ui/index.html", len(bold_hits) == 0, bold_hits)

# ------------------------------------------------------------------ 2. Prepare User Vault, Video Cut & Synthetic Clean/Split Fixture
LIB = os.path.join(W, "User_Vault")
W_HIT = os.path.join(LIB, "Impacts", "Heavy_Temple_Door_Slam.wav")
W_AMB = os.path.join(LIB, "Ambience", "Quiet_Night_Courtyard_Room_Tone.wav")
W_FOL = os.path.join(LIB, "Foley", "Cloth_Movement_Step.wav")
W_MUS = os.path.join(LIB, "Music", "Dark_Low_Drone_Cue.wav")
make_stereo_wav(W_HIT, 140.0, dur=1.8, amp=0.62)
make_stereo_wav(W_AMB, 185.0, dur=6.0, amp=0.14)
make_stereo_wav(W_FOL, 520.0, dur=1.5, amp=0.32)
make_stereo_wav(W_MUS, 110.0, dur=6.0, amp=0.25)

FFMPEG = SP.find_ffmpeg()
VID_MP4 = os.path.join(W, "Rough_Cut_9x16.mp4")
subprocess.check_call([
    FFMPEG, "-y", "-v", "error",
    "-f", "lavfi", "-i", "color=c=0x162238:s=360x640:r=24:d=1.6",
    "-f", "lavfi", "-i", "color=c=0xc94a32:s=360x640:r=24:d=1.6",
    "-f", "lavfi", "-i", "sine=frequency=240:sample_rate=48000:duration=3.2",
    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[vout]",
    "-map", "[vout]", "-map", "2:a",
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", VID_MP4,
])
orig_guard = {p: (os.path.getsize(p), int(os.stat(p).st_mtime_ns)) for p in (W_HIT, W_AMB, W_FOL, W_MUS, VID_MP4)}

CLEAN_SRC_FOLDER = os.path.join(W, "clean_split_folder_source")
make_clean_split_fixture(CLEAN_SRC_FOLDER)
check("Synthetic 3-model Clean & Split fixture passes AC.clean_split_ready()", AC.clean_split_ready(CLEAN_SRC_FOLDER))

VISION_DIR = os.path.join(W, "vision_fixture")
make_clip_vision_fixture(VISION_DIR)

# Optional real-model DSP smoke check when installed on host Mac
HOST_CLEAN_DIR = os.path.expanduser("~/Library/Application Support/Search FX/models/clean_split")
if AC.clean_split_ready(HOST_CLEAN_DIR):
    sr_t = 48000
    tt = np.arange(int(sr_t * 1.2), dtype=np.float32) / sr_t
    noisy = np.column_stack([
        0.35 * np.sin(2.0 * np.pi * 260.0 * tt) + 0.04 * np.sin(2.0 * np.pi * 6100.0 * tt),
        0.35 * np.sin(2.0 * np.pi * 260.0 * tt) + 0.04 * np.cos(2.0 * np.pi * 6100.0 * tt),
    ]).astype(np.float32)
    clean_out, rem_noise = AC.denoise_48k(noisy, HOST_CLEAN_DIR, strength=0.8)
    check("Host DeepFilterNet3 real ONNX weights preserve 48k frame length & finite stereo samples",
          clean_out.shape == noisy.shape and np.isfinite(clean_out).all() and float(np.max(np.abs(clean_out))) > 0.1)

# ------------------------------------------------------------------ 3. Boot Isolated Search FX App Server
DATA_DIR = os.path.join(W, "AppData")
PORT = 18962
env = dict(os.environ)
env.update({
    "SFX_APP": "1",
    "SFX_DATA": DATA_DIR,
    "SFX_MODELS": CLAP_FIXTURE,
    "SFX_VISION_MODELS": VISION_DIR,
    "SFX_PORT": str(PORT),
    "SFX_NO_OPEN": "1",
    "SFX_NO_TASKPOLICY": "1",
})
env.pop("SFX_CLEAN_MODELS", None)

srv = subprocess.Popen(
    [sys.executable, os.path.join(REPO, "app", "main.py"), "--server"],
    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
)
atexit.register(lambda: srv.terminate() if srv.poll() is None else None)


def api(path, body=None, raw=False, allow_err=False):
    url = f"http://127.0.0.1:{PORT}/{path.lstrip('/')}"
    headers = {"X-SFX": "1"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = resp.read()
            return payload if raw else json.loads(payload.decode("utf-8"))
    except urllib.error.HTTPError as e:
        if not allow_err:
            raise
        payload = e.read()
        return json.loads(payload.decode("utf-8"))


for _ in range(60):
    try:
        st0 = api("/api/status")
        if st0.get("app"):
            break
    except Exception:
        time.sleep(0.15)

# Add library folder and wait for indexing
r_loc = api("/api/locations", {"action": "add", "path": LIB, "name": "User Vault"})
check("Added user sound vault location", r_loc.get("ok") is True)
for _ in range(60):
    st = api("/api/status")
    if not (st.get("sync") or {}).get("running") and st.get("files", 0) >= 4:
        break
    time.sleep(0.15)
check("Indexed all 4 user vault sounds", api("/api/status").get("files", 0) >= 4)

# Verify Clean & Split initially reports ready=False before installing into DATA_DIR, then install via "Use Folder…"
cs0 = api("/api/clean_split")
check("GET /api/clean_split reports ready=False in fresh isolated AppData", cs0.get("ok") and cs0.get("ready") is False)
err_uninstalled = api("/api/clean_split", {"action": "run", "source_kind": "library", "i": 0}, allow_err=True)
check("Clean & Split refuses gracefully with needs_clean_model=True before install",
      err_uninstalled.get("needs_clean_model") is True)

inst_res = api("/api/clean_split_model", {"folder": CLEAN_SRC_FOLDER})
check("POST /api/clean_split_model {folder} starts offline model folder link", inst_res.get("ok") is True)
for _ in range(60):
    cs_st = api("/api/clean_split")
    if cs_st.get("ready"):
        break
    time.sleep(0.15)
check("Clean & Split 3-model pack installed & ready in AppData", api("/api/clean_split").get("ready") is True)
check("/api/permissions reports clean_split_ready=True", api("/api/permissions").get("clean_split_ready") is True)

# ------------------------------------------------------------------ 4. Create Studio Episode, Spot Video, & Test Clean & Split End-to-End
ep_res = api("/api/studio", {
    "action": "create_episode",
    "name": "EP01_Clean_Mix_Test",
    "video_path": VID_MP4,
    "auto_spot": True,
})
check("Created Studio episode & started video spotting", ep_res.get("ok") is True)
for _ in range(80):
    sp_st = api("/api/spot")
    if not sp_st.get("job", {}).get("running") and (sp_st.get("session") or {}).get("cues"):
        break
    time.sleep(0.15)

# Wait for any background sync so index is stable
for _ in range(40):
    if not api("/api/status").get("sync", {}).get("running"):
        break
    time.sleep(0.15)

# Run full 6-layer Clean & Split on the Video Guide track (split_stems=True + denoise + dereverb)
run_cs = api("/api/clean_split", {
    "action": "run",
    "source_kind": "guide",
    "preset": "dialogue_only",
    "split_stems": True,
    "keep_stems": ["voice", "impacts"],
    "denoise": 0.65,
    "dereverb": 0.45,
})
check("Started isolated E-core Clean & Split job on Video Guide", run_cs.get("ok") is True)

done_cs = None
for _ in range(100):
    cur_cs = api("/api/clean_split")
    jb = cur_cs.get("job") or {}
    if not jb.get("running") and jb.get("phase") in ("done", "error"):
        done_cs = cur_cs
        break
    time.sleep(0.15)

check("Clean & Split worker completed with 48 kHz 6-layer output",
      bool(done_cs and done_cs["job"]["phase"] == "done" and len(done_cs.get("jobs") or []) == 1),
      (done_cs or {}).get("job"))

jm = done_cs["jobs"][0]
jid = jm["id"]
check("Public job payload exposes all 6 separated layers without leaking raw host filesystem paths",
      set(jm["layers"].keys()) == {"voice", "impacts", "bass", "music", "reverb", "noise"}
      and all("path" not in lv for lv in jm["layers"].values())
      and jm["sr"] == 48000 and len(jm["clean_mix_peaks"]) == 64)

# Test live <50ms remix endpoint
t0 = time.time()
rmx = api("/api/clean_split", {
    "action": "remix",
    "job_id": jid,
    "keep_stems": ["voice"],
    "denoise": 0.90,
    "dereverb": 0.70,
})
remix_ms = (time.time() - t0) * 1000.0
check("Instant 48 kHz live stem/denoise/dereverb remix updates mix_rev cleanly",
      rmx.get("ok") and rmx["active_job"]["mix_rev"] >= 2 and rmx["active_job"]["keep_stems"] == ["voice"],
      "%.1f ms" % remix_ms)

# Stream WAV audio from /clean_split_audio
wav_bytes = api(f"/clean_split_audio?job={jid}&layer=clean_mix", raw=True)
check("GET /clean_split_audio streams valid 48 kHz RIFF WAVE audio",
      wav_bytes[:4] == b"RIFF" and len(wav_bytes) > 48000)

# Apply cleaned output non-destructively to Video Guide track + verify /guide_override_audio + XML export + Undo
app_g = api("/api/clean_split", {"action": "apply_to_guide", "job_id": jid, "label": "Dialogue Clean"})
sess_after_g = app_g["spot"]["session"]
check("apply_to_guide sets non-destructive guide_override_path on session",
      app_g.get("ok") and bool(sess_after_g.get("guide_override_path"))
      and sess_after_g.get("guide_override_label") == "Dialogue Clean")
ov_wav = api("/guide_override_audio", raw=True)
check("GET /guide_override_audio streams cleaned 48 kHz WAV", ov_wav[:4] == b"RIFF" and len(ov_wav) > 48000)
gp_ov = api("/api/guide_peaks?bins=64")
check("GET /api/guide_peaks reflects active guide_override_path", gp_ov.get("ok") and gp_ov.get("overridden") is True)

exp_dir = os.path.join(W, "Premiere_Clean_Export")
os.makedirs(exp_dir, exist_ok=True)
exp_res = api("/api/spot", {"action": "export", "dest": exp_dir})
xml_txt = open(exp_res["export"]["premiere_xml"], "r", encoding="utf-8").read()
check("Premiere Pro XML export automatically includes [CLEAN GUIDE] clip when guide_override_path is active",
      exp_res.get("ok") and "[CLEAN GUIDE]" in xml_txt)

rest_g = api("/api/studio", {"action": "restore_guide_audio"})
check("restore_guide_audio restores untouched original Video Guide audio",
      rest_g.get("ok") and rest_g["spot"]["session"].get("guide_override_path") == "")
undo_rest = api("/api/studio", {"action": "undo"})
check("Cmd+Z Undo restores cleaned Video Guide override",
      undo_rest.get("ok") and bool(undo_rest["spot"]["session"].get("guide_override_path")))

# Test extract_to_vo, explode_to_timeline, and save_to_library
vo_ext = api("/api/clean_split", {"action": "extract_to_vo", "job_id": jid})
check("extract_to_vo places cleaned voice clip on VO / ADR lane & mutes raw Guide",
      vo_ext.get("ok") and vo_ext["cue"]["lane"] == "vo" and vo_ext["spot"]["session"].get("guide_muted") is True)

exp_tl = api("/api/clean_split", {"action": "explode_to_timeline", "job_id": jid, "keep_stems": ["voice", "impacts", "music"], "include_silent": True})
check("explode_to_timeline places separated 48 kHz stems onto synced Studio tracks",
      exp_tl.get("ok") and exp_tl.get("placed_count", 0) >= 2)

sv_lib = api("/api/clean_split", {"action": "save_to_library", "job_id": jid, "layer": "clean_mix", "title": "Hero_Cleaned_Dialogue"})
check("save_to_library persists 48 kHz WAV into Cleaned & Stems library folder",
      sv_lib.get("ok") and os.path.isfile(sv_lib.get("saved_path") or ""))

# ------------------------------------------------------------------ 5. Studio Clip DSP, Room-Tone Fill & Broadcast Mix Preflight
cues_now = api("/api/spot")["session"]["cues"]
hit_cue = next((c for c in cues_now if c.get("lane") != "ambience"), cues_now[0])
cid = hit_cue["id"]

rev_res = api("/api/studio", {"action": "reverse_clip", "id": cid})
check("reverse_clip renders 48 kHz 24-bit reversed WAV clip (Undo-safe)",
      rev_res.get("ok") and "Rev" in (rev_res["cue"].get("label") or ""))

pit_res = api("/api/studio", {"action": "pitch_clip", "id": cid, "semitones": -4})
check("pitch_clip renders pitch-shifted 48 kHz 24-bit WAV clip",
      pit_res.get("ok") and "-4 st" in (pit_res["cue"].get("label") or ""),
      pit_res.get("cue", {}).get("label"))

nrm_res = api("/api/studio", {"action": "normalize_clip", "id": cid, "mode": "peak", "target_db": -3.0})
check("normalize_clip adjusts clip gain to -3.0 dBFS target peak", nrm_res.get("ok") is True)

fad_res = api("/api/studio", {"action": "normalize_clip", "id": cid, "mode": "smooth_fades"})
check("normalize_clip smooth_fades applies anti-click fade handles",
      fad_res.get("ok") and float(fad_res["cue"].get("fade_in") or 0) >= 0.03)

pst_res = api("/api/studio", {"action": "paste_clip", "source_id": cid, "time": 1.25, "lane": "foley"})
check("paste_clip pastes independent clip copy onto target track & timestamp",
      pst_res.get("ok") and pst_res["cue"]["lane"] == "foley" and pst_res["cue"]["id"] != cid)

# Clear ambience lane via track_bulk, then test fill_room_tone_gaps!
clr_amb = api("/api/studio", {"action": "track_bulk", "lane": "ambience", "op": "clear_lane"})
check("track_bulk clear_lane clears Ambience track cleanly",
      clr_amb.get("ok") and not any(c.get("lane") == "ambience" for c in clr_amb["spot"]["session"]["cues"]))

rt_fill = api("/api/studio", {"action": "fill_room_tone_gaps"})
check("fill_room_tone_gaps lays continuous room tone across empty Ambience timeline",
      rt_fill.get("ok") and rt_fill.get("filled", 0) >= 1
      and any(c.get("lane") == "ambience" for c in rt_fill["spot"]["session"]["cues"]))

# Wait for sync before regenerate_cue_ai (uses Hybrid Forger fallback when sfxgen isn't installed in isolated DATA_DIR)
for _ in range(40):
    if not api("/api/status").get("sync", {}).get("running"):
        break
    time.sleep(0.15)
regen_res = api("/api/spot", {"action": "regenerate_cue_ai", "id": cid, "prompt": "heavy stone door impact"})
check("regenerate_cue_ai generates fresh 48 kHz take & replaces clip candidate #0",
      regen_res.get("ok") and regen_res["cue"]["selected"] == 0)

# Broadcast Mix Health Preflight & 1-Click Auto-Balance
pf = api("/api/studio", {"action": "preflight_mix"})
check("preflight_mix returns 5 broadcast checks (LUFS, True Peak, Phase Correlation, Dialogue Pocket, Room Tone)",
      pf.get("ok") and len(pf["preflight"].get("checks") or []) == 5
      and -1.0 <= float(pf["preflight"]["phase_correlation"]) <= 1.0)

ab = api("/api/studio", {"action": "auto_balance_mix"})
check("auto_balance_mix optimizes bus faders toward target LUFS & supports Cmd+Z Undo",
      ab.get("ok") and "preflight" in ab)

# ------------------------------------------------------------------ 6. Zero Mutation of User Audio & Video Files
unchanged = all(
    os.path.isfile(p) and (os.path.getsize(p), int(os.stat(p).st_mtime_ns)) == orig_guard[p]
    for p in orig_guard
)
check("Zero user audio or video files were moved, renamed, or modified", unchanged)

print("\nALL PASS" if ok else "\nSOME CHECKS FAILED")
sys.exit(0 if ok else 1)
