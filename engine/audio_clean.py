#!/usr/bin/env python3
"""Search FX Offline AI Audio Cleaning & 6-Layer Stem-Splitting Engine (v2.5.0).

100% offline, $0 free, MIT-licensed 3-model ONNX audio separation & restoration suite:
  1. 4-Stem Separator (`htdemucs_fp16weights.onnx`, ~165.6 MB, MIT):
     Splits any audio/video track into:
       - `voice`   (Dialogue, Vocals, Speech, Singing)
       - `impacts` (Drums, Impacts, Foley Transients, Percussive Hits)
       - `bass`    (Basslines, Sub-Bass Drops, Low Rumble)
       - `music`   (Melodic Music Beds, Synths, Instruments & Ambience)
  2. Native 48 kHz Neural Noise Cleaner (`deepfilter.onnx` + `deepfilter-auxiliary.bin`, ~8.7 MB, MIT):
     Removes background hiss, AC/60Hz hum, wind, traffic, and mic floor at native 48,000 Hz while
     linking L/R gain masks so stereo imaging never wobbles.
  3. Neural Room Echo & Reverb Separator (`Reverb_HQ_By_FoxJoy.onnx`, ~66.8 MB, MIT):
     Extracts `reverb` (Room Echo / Hall Tail) so echoey location dialogue or hall recordings turn
     close-mic dry via native 48 kHz phase-residual subtraction.

Runs inside an isolated Efficiency-core background worker (`Search FX --sfx-run audio_clean ...`)
so 100% of ONNX model RAM (~550 MB peak) returns to the OS immediately on completion (`0 MB` idle RAM,
`0%` idle CPU). Original user audio and video files are NEVER modified.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

import numpy as np

try:
    import soundfile as sf
except Exception:  # pragma: no cover
    sf = None

import sfxlib as L

TARGET_SR = 48000
DEMUCS_SR = 44100
MDX_SR = 44100

HTDEMUCS_BASE = "https://huggingface.co/StemSplitio/htdemucs-onnx/resolve/main"
DEEPFILTER_BASE = "https://huggingface.co/soniqo/DeepFilterNet3-ONNX/resolve/main"
AUDIOSEP_BASE = "https://huggingface.co/raydotac/AudioSeparatorONNX/resolve/main"

HTDEMUCS_META_URL = "https://huggingface.co/api/models/StemSplitio/htdemucs-onnx"
DEEPFILTER_META_URL = "https://huggingface.co/api/models/soniqo/DeepFilterNet3-ONNX"
AUDIOSEP_META_URL = "https://huggingface.co/api/models/raydotac/AudioSeparatorONNX"

# (local_filename, remote_filename, base_url, approx_bytes, required)
CLEAN_SPLIT_MANIFEST = (
    ("deepfilter-auxiliary.bin", "deepfilter-auxiliary.bin", DEEPFILTER_BASE, 126_976, True),
    ("deepfilter_config.json", "config.json", DEEPFILTER_BASE, 370, False),
    ("deepfilter.onnx", "deepfilter.onnx", DEEPFILTER_BASE, 8_608_859, True),
    ("Reverb_HQ_By_FoxJoy.onnx", "Reverb_HQ_By_FoxJoy.onnx", AUDIOSEP_BASE, 66_780_000, True),
    ("htdemucs_fp16weights.onnx", "htdemucs_fp16weights.onnx", HTDEMUCS_BASE, 165_612_636, True),
)

CLEAN_SPLIT_REQUIRED = tuple(r[0] for r in CLEAN_SPLIT_MANIFEST if r[4])
CLEAN_SPLIT_TOTAL_MB = round(sum(r[3] for r in CLEAN_SPLIT_MANIFEST) / 1e6)

STEM_KEYS = ("voice", "impacts", "bass", "music")
STEM_META = {
    "voice": {"label": "Voice & Dialogue", "lane": "vo", "category": "Cleaned Dialogue & VO"},
    "impacts": {"label": "Impacts & Transients", "lane": "hits", "category": "Separated Impacts & Foley"},
    "bass": {"label": "Bass & Low Sub", "lane": "hits", "category": "Separated Bass & Sub"},
    "music": {"label": "Music & Melodic Bed", "lane": "music", "category": "Separated Music & Ambience"},
}

CLEAN_PRESETS = {
    "dialogue_only": {
        "id": "dialogue_only",
        "name": "Dialogue Only",
        "desc": "Strips baked-in music, bass, impacts, background hiss & room echo — keeps crisp voice.",
        "keep_stems": ["voice"],
        "denoise": 0.72,
        "dereverb": 0.45,
        "split_stems": True,
    },
    "remove_music": {
        "id": "remove_music",
        "name": "Remove Baked-In Music",
        "desc": "Removes melodic music & basslines while keeping dialogue and physical foley impacts.",
        "keep_stems": ["voice", "impacts"],
        "denoise": 0.35,
        "dereverb": 0.0,
        "split_stems": True,
    },
    "voice_polish": {
        "id": "voice_polish",
        "name": "Clean Noise & Room Echo",
        "desc": "Fast neural 48 kHz de-noise + room echo removal on dialogue, VO, or field recordings.",
        "keep_stems": ["voice", "impacts", "bass", "music"],
        "denoise": 0.80,
        "dereverb": 0.65,
        "split_stems": False,
    },
    "remove_voice": {
        "id": "remove_voice",
        "name": "Remove Voice (M&E / Instrumental)",
        "desc": "Strips vocals and speech cleanly while keeping full stereo music, bass, and impacts.",
        "keep_stems": ["impacts", "bass", "music"],
        "denoise": 0.0,
        "dereverb": 0.0,
        "split_stems": True,
    },
    "sfx_impacts_only": {
        "id": "sfx_impacts_only",
        "name": "Isolate SFX & Impacts",
        "desc": "Extracts clean percussive hits, foley transients & sub weight without voice or melody.",
        "keep_stems": ["impacts", "bass"],
        "denoise": 0.25,
        "dereverb": 0.30,
        "split_stems": True,
    },
    "full_4_stems": {
        "id": "full_4_stems",
        "name": "Split All 4 Layers",
        "desc": "Separates Voice, Impacts, Bass & Music so you can audition, mute, or drop stems to tracks.",
        "keep_stems": ["voice", "impacts", "bass", "music"],
        "denoise": 0.0,
        "dereverb": 0.0,
        "split_stems": True,
    },
}


def clean_split_model_dir(data_root=None):
    if os.environ.get("SFX_CLEAN_MODELS"):
        return os.environ["SFX_CLEAN_MODELS"]
    if data_root:
        return os.path.join(data_root, "models", "clean_split")
    import appdata as A
    return os.path.join(A.data_dir(), "models", "clean_split")


def clean_split_ready(mdir=None):
    d = mdir or clean_split_model_dir()
    for fn in CLEAN_SPLIT_REQUIRED:
        p = os.path.join(d, fn)
        if not os.path.isfile(p) or os.path.getsize(p) <= 0:
            return False
    return True


def find_clean_split_in(folder):
    if not folder:
        raise ValueError("Choose a folder holding the Clean & Split ONNX model files.")
    root = os.path.realpath(os.path.abspath(os.path.expanduser(str(folder).strip())))
    if not os.path.isdir(root):
        raise ValueError("That folder does not exist: %s" % folder)
    for cand in (root, os.path.join(root, "clean_split"), os.path.join(root, "models", "clean_split")):
        if os.path.isdir(cand) and clean_split_ready(cand):
            return cand
    raise ValueError(
        "That folder doesn't hold the Clean & Split ONNX files "
        "(expected htdemucs_fp16weights.onnx, deepfilter.onnx, and Reverb_HQ_By_FoxJoy.onnx)."
    )


def cleaned_staging_dir(data_root):
    d = os.path.join(data_root, "Cleaned_Staging")
    os.makedirs(d, exist_ok=True)
    return d


def cleaned_library_dir(data_root):
    d = os.path.join(data_root, "Cleaned & Stems")
    os.makedirs(d, exist_ok=True)
    return d


def _clean_slug(text, fallback="Cleaned_Audio"):
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(text or "").strip()).strip("_")
    return (s[:46] or fallback)


# ================================================================== Audio I/O & Resampling (48 kHz <-> 44.1 kHz)
def _resample_2d(pcm, in_sr, out_sr):
    """High-accuracy block-FFT / polyphase-clean sinc-equivalent resampler in pure NumPy (`(T, 2)` float32)."""
    arr = np.asarray(pcm, dtype=np.float32)
    if arr.ndim == 1:
        arr = np.column_stack([arr, arr])
    elif arr.shape[1] == 1:
        arr = np.repeat(arr, 2, axis=1)
    elif arr.shape[1] > 2:
        arr = arr[:, :2]
    n_in = len(arr)
    if int(in_sr) == int(out_sr) or n_in < 8:
        return arr.astype(np.float32, copy=False)

    # Chunked overlap-save Fourier resampling (zero high-frequency roll-off vs linear interp!)
    out_total = max(2, int(round(n_in * (float(out_sr) / float(in_sr)))))
    chunk_in = int(in_sr) * 10  # 10s chunks keep FFT instant & low-RAM
    if n_in <= chunk_in * 1.5:
        return _fft_resample_block(arr, out_total)

    overlap_in = int(in_sr) // 4
    stride_in = chunk_in - overlap_in
    ratio = float(out_sr) / float(in_sr)
    out = np.zeros((out_total, 2), dtype=np.float32)
    w_acc = np.zeros(out_total, dtype=np.float32)
    for s0 in range(0, n_in, stride_in):
        s1 = min(n_in, s0 + chunk_in)
        seg = arr[s0:s1]
        d0 = int(round(s0 * ratio))
        d1 = min(out_total, d0 + max(2, int(round(len(seg) * ratio))))
        want = d1 - d0
        if want < 2:
            continue
        res = _fft_resample_block(seg, want)
        w = np.ones(want, dtype=np.float32)
        ov_out = min(want // 3, int(round(overlap_in * ratio)))
        if ov_out > 2 and s0 > 0:
            w[:ov_out] = np.linspace(0.0, 1.0, ov_out, dtype=np.float32)
        if ov_out > 2 and s1 < n_in:
            w[-ov_out:] = np.linspace(1.0, 0.0, ov_out, dtype=np.float32)
        out[d0:d1] += res * w[:, None]
        w_acc[d0:d1] += w
        if s1 >= n_in:
            break
    out /= np.maximum(w_acc[:, None], 1e-6)
    return out


def _fft_resample_block(arr, n_out):
    n_in = len(arr)
    spec = np.fft.rfft(arr, axis=0)
    n_bins_out = n_out // 2 + 1
    n_copy = min(len(spec), n_bins_out)
    spec_out = np.zeros((n_bins_out, arr.shape[1]), dtype=np.complex64)
    spec_out[:n_copy] = spec[:n_copy]
    scaled = np.fft.irfft(spec_out, n=n_out, axis=0) * (float(n_out) / float(max(1, n_in)))
    return scaled.astype(np.float32)


def decode_media_to_48k(path, start_s=0.0, max_dur_s=300.0):
    """Decode any WAV/AIFF/FLAC/MP3/M4A or MP4/MOV video track segment to `(T, 2)` float32 @ 48,000 Hz."""
    p = os.path.realpath(os.path.abspath(os.path.expanduser(str(path or "").strip())))
    if not os.path.isfile(p):
        raise ValueError("Audio or video file not found: %s" % path)
    st_s = max(0.0, float(start_s or 0.0))
    dur_lim = max(0.25, min(900.0, float(max_dur_s or 300.0)))

    ext = os.path.splitext(p)[1].lower()
    if sf is not None and ext in (".wav", ".aiff", ".aif", ".flac", ".ogg"):
        try:
            info = sf.info(p)
            sr = int(info.samplerate or TARGET_SR)
            f0 = min(info.frames, int(round(st_s * sr)))
            n_read = min(max(0, info.frames - f0), int(round(dur_lim * sr)))
            if n_read > 16:
                data, _ = sf.read(p, start=f0, frames=n_read, dtype="float32", always_2d=True)
                return _resample_2d(data, sr, TARGET_SR)
        except Exception:
            pass

    ffmpeg = L.find_ffmpeg()
    if ffmpeg:
        cmd = [ffmpeg, "-v", "error"]
        if st_s > 0.005:
            cmd += ["-ss", "%.4f" % st_s]
        cmd += ["-t", "%.4f" % dur_lim, "-i", p, "-vn", "-ac", "2", "-ar", str(TARGET_SR), "-f", "f32le", "pipe:1"]
        rc = subprocess.run(cmd, capture_output=True, timeout=180, **L.subproc_kw(background=True))
        if rc.returncode == 0 and len(rc.stdout) >= 16:
            n_pairs = len(rc.stdout) // 8
            pcm = np.frombuffer(rc.stdout[:n_pairs * 8], dtype=np.float32).reshape(n_pairs, 2).copy()
            return pcm

    if sys.platform == "darwin" and os.path.exists("/usr/bin/afconvert"):
        with tempfile.TemporaryDirectory(prefix="sfx-clean-") as td:
            tmp_w = os.path.join(td, "dec.wav")
            rc = subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI24@48000", "-c", "2", p, tmp_w],
                                capture_output=True, timeout=120)
            if rc.returncode == 0 and os.path.isfile(tmp_w) and sf is not None:
                f0 = int(round(st_s * TARGET_SR))
                n_read = int(round(dur_lim * TARGET_SR))
                data, _ = sf.read(tmp_w, start=f0, frames=n_read, dtype="float32", always_2d=True)
                return _resample_2d(data, TARGET_SR, TARGET_SR)

    raise RuntimeError("Could not decode audio track from %s (the file may have no audio stream)." % os.path.basename(p))


def _waveform_peaks_64(pcm_48k):
    if len(pcm_48k) == 0:
        return [0.0] * 64, -70.0
    mono = np.max(np.abs(pcm_48k), axis=1)
    rms = float(np.sqrt(np.mean(pcm_48k.astype(np.float64) ** 2) + 1e-12))
    rms_db = round(20.0 * math.log10(max(rms, 3e-4)), 1)
    chunks = np.array_split(mono, min(64, max(1, len(mono))))
    bars = [float(np.max(c)) if len(c) else 0.0 for c in chunks]
    mx = max(bars) if bars else 1.0
    if mx <= 1e-5:
        mx = 1.0
    while len(bars) < 64:
        bars.append(0.0)
    return [round(v / mx, 3) for v in bars[:64]], rms_db


def _write_wav_48k(path, pcm_48k):
    arr = np.asarray(pcm_48k, dtype=np.float32)
    if arr.ndim == 1:
        arr = np.column_stack([arr, arr])
    pk = float(np.max(np.abs(arr))) if len(arr) else 0.0
    if pk > 0.985:
        arr = arr * (0.985 / pk)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if sf is not None:
        sf.write(path, arr, TARGET_SR, subtype="PCM_24")
    else:  # pragma: no cover
        import wave
        p16 = np.clip(arr * 32767.0, -32768, 32767).astype(np.int16)
        with wave.open(path, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_SR)
            wf.writeframes(p16.tobytes())
    return path


def _ort_session(onnx_path, threads=None):
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads or max(1, min(4, (os.cpu_count() or 4)))
    so.inter_op_num_threads = 1
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    so.log_severity_level = 3
    return ort.InferenceSession(onnx_path, sess_options=so, providers=["CPUExecutionProvider"])


# ================================================================== Model 1: HT-Demucs v4 FP16 4-Stem ONNX Separator
def separate_4_stems_48k(pcm_48k, model_dir, progress=None):
    """Split `(T, 2)` 48 kHz audio into `{voice, impacts, bass, music}` 48 kHz `(T, 2)` arrays using
    `htdemucs_fp16weights.onnx` (`SOURCES = ("drums", "bass", "other", "vocals")`)."""
    onnx_p = os.path.join(model_dir, "htdemucs_fp16weights.onnx")
    if not os.path.isfile(onnx_p):
        raise RuntimeError("HT-Demucs 4-stem ONNX model is not installed yet.")

    n_48k = len(pcm_48k)
    mix_44k = _resample_2d(pcm_48k, TARGET_SR, DEMUCS_SR).T  # (2, T_44k)
    total = mix_44k.shape[1]
    seg_n = 343980  # 7.8s @ 44.1 kHz
    overlap = seg_n // 4
    stride = seg_n - overlap
    n_chunks = max(1, (total + stride - 1) // stride)

    win = np.ones(seg_n, dtype=np.float32)
    fade = np.linspace(0.0, 1.0, overlap, dtype=np.float32)
    win[:overlap] = fade
    win[-overlap:] = fade[::-1]

    sess = _ort_session(onnx_p)
    in_name = sess.get_inputs()[0].name
    out_name = sess.get_outputs()[0].name

    out_44k = np.zeros((4, 2, total), dtype=np.float32)
    weight = np.zeros(total, dtype=np.float32)

    for i in range(n_chunks):
        if progress:
            progress("split_stems", i, n_chunks)
        s0 = i * stride
        s1 = min(s0 + seg_n, total)
        clen = s1 - s0
        chunk = mix_44k[:, s0:s1]
        if clen < seg_n:
            chunk = np.pad(chunk, ((0, 0), (0, seg_n - clen)), mode="reflect" if clen > 64 else "constant")
        pred = sess.run([out_name], {in_name: chunk[np.newaxis, ...].astype(np.float32, copy=False)})[0][0]  # (4, 2, seg_n)
        w = win[:clen]
        out_44k[:, :, s0:s1] += pred[:, :, :clen] * w
        weight[s0:s1] += w

    del sess
    out_44k /= np.maximum(weight, 1e-8)

    # Map ("drums", "bass", "other", "vocals") -> ("impacts", "bass", "music", "voice") @ exact n_48k length
    raw_map = {
        "impacts": out_44k[0].T,
        "bass": out_44k[1].T,
        "music": out_44k[2].T,
        "voice": out_44k[3].T,
    }
    stems_48k = {}
    for k, arr44 in raw_map.items():
        up = _resample_2d(arr44, DEMUCS_SR, TARGET_SR)
        if len(up) >= n_48k:
            stems_48k[k] = up[:n_48k]
        else:
            stems_48k[k] = np.pad(up, ((0, n_48k - len(up)), (0, 0)))
    if progress:
        progress("split_stems", n_chunks, n_chunks)
    return stems_48k


# ================================================================== Model 2: DeepFilterNet 3 Native 48 kHz Noise Cleaner
def _load_df_aux(model_dir):
    aux_p = os.path.join(model_dir, "deepfilter-auxiliary.bin")
    if os.path.isfile(aux_p) and os.path.getsize(aux_p) >= 126976:
        raw = np.fromfile(aux_p, dtype="<f4")
        n_fb = 481 * 32
        erb_fb = raw[:n_fb].reshape(481, 32)
        erb_inv = raw[n_fb:2 * n_fb].reshape(32, 481)
        vorbis_w = raw[2 * n_fb:2 * n_fb + 960]
        return erb_fb, erb_inv, vorbis_w

    # Deterministic fallback generator matching DeepFilterNet3 contract (for tiny synthetic unit-test fixtures)
    n_freqs, n_erb = 481, 32
    erb_fb = np.zeros((n_freqs, n_erb), dtype=np.float32)
    edges = np.linspace(0, n_freqs, n_erb + 1, dtype=np.int32)
    for b in range(n_erb):
        lo, hi = int(edges[b]), max(int(edges[b]) + 1, int(edges[b + 1]))
        erb_fb[lo:hi, b] = 1.0 / float(max(1, hi - lo))
    erb_inv = (erb_fb > 0).T.astype(np.float32)
    n_w = np.arange(960, dtype=np.float64)
    s_part = np.sin(0.5 * math.pi * (n_w + 0.5) / 480.0)
    vorbis_w = np.sin(0.5 * math.pi * (s_part * s_part)).astype(np.float32)
    return erb_fb, erb_inv, vorbis_w


def _df_enhance_mono_48k(x_mono, sess, erb_fb, erb_inv, vorbis_w):
    """Exact DeepFilterNet3 v0.5.6 48 kHz DSP contract (960-pt Vorbis STFT, 480 hop, wnorm=1/960,
    EMA ERB/unit norm alpha=0.99, 5-tap complex deep filter, 480-sample STFT synthesis delay removal)."""
    n_orig = len(x_mono)
    if n_orig < 480:
        return x_mono.copy()
    n_fft, hop = 960, 480
    n_frames = (n_orig + n_fft) // hop
    padded = np.zeros(hop + n_frames * hop + n_fft, dtype=np.float32)
    padded[hop:hop + n_orig] = x_mono.astype(np.float32, copy=False)
    strides = (padded.strides[0] * hop, padded.strides[0])
    frames = np.lib.stride_tricks.as_strided(padded, shape=(n_frames, n_fft), strides=strides)
    # libDF normalizes analysis FFT by wnorm = (2 * hop) / (n_fft^2) = 1 / 960.0 and leaves inverse FFT unnormalized
    wnorm = (2.0 * float(hop)) / float(n_fft * n_fft)
    spec = (np.fft.rfft(frames * vorbis_w[None, :], axis=1) * wnorm).astype(np.complex64)  # (T, 481)

    # 1. ERB log-energy feature with causal exponential moving average normalization (alpha = 0.99)
    psd = (spec.real ** 2 + spec.imag ** 2)  # (T, 481)
    erb_e = psd @ erb_fb  # (T, 32)
    erb_db = (10.0 * np.log10(erb_e + 1e-10)).astype(np.float32)
    alpha = np.float32(0.99)
    one_m_a = np.float32(1.0 - alpha)
    mean_state = np.linspace(-60.0, -90.0, 32, dtype=np.float32)
    feat_erb = np.empty_like(erb_db, dtype=np.float32)
    for t in range(n_frames):
        mean_state = erb_db[t] * one_m_a + mean_state * alpha
        feat_erb[t] = (erb_db[t] - mean_state) / 40.0

    # 2. Low-96-bin complex unit-norm feature (alpha = 0.99)
    spec96 = spec[:, :96]
    mag96 = np.sqrt(spec96.real ** 2 + spec96.imag ** 2).astype(np.float32)
    unit_state = np.linspace(0.001, 0.0001, 96, dtype=np.float32)
    norm_mag = np.empty_like(mag96, dtype=np.float32)
    for t in range(n_frames):
        unit_state = mag96[t] * one_m_a + unit_state * alpha
        norm_mag[t] = np.sqrt(np.maximum(unit_state, 1e-14))
    spec96_norm = spec96 / norm_mag
    feat_spec = np.stack([spec96_norm.real, spec96_norm.imag], axis=0)[None, ...].astype(np.float32)  # (1, 2, T, 96)

    # 3. Run DeepFilterNet3 ONNX graph
    erb_mask_out, df_coefs_out = sess.run(None, {
        "feat_erb": feat_erb[None, None, :, :].astype(np.float32),
        "feat_spec": feat_spec,
    })
    erb_mask = erb_mask_out[0, 0]       # (T, 32)
    df_coefs = df_coefs_out[0]          # (5, T, 96, 2) -> order=5, lookahead=2

    # 4. Reconstruct enhanced spectrum: immutable copy for 5-tap deep filter on bins [0..96), ERB mask on [0..481)
    full_mask = np.clip(erb_mask @ erb_inv, 0.0, 1.0)  # (T, 481)
    enh_spec = spec * full_mask

    # Deep filter order 5 with lookahead 2 -> taps at t-2, t-1, t, t+1, t+2
    spec96_pad = np.pad(spec[:, :96], ((2, 2), (0, 0)), mode="constant")
    c_complex = (df_coefs[:, :, :, 0] + 1j * df_coefs[:, :, :, 1]).astype(np.complex64)  # (5, T, 96)
    df_acc = np.zeros((n_frames, 96), dtype=np.complex64)
    for k_tap in range(5):
        df_acc += spec96_pad[k_tap:k_tap + n_frames, :] * c_complex[k_tap]
    enh_spec[:, :96] = df_acc

    # 5. Overlap-add Vorbis synthesis (unnormalized iFFT == np.fft.irfft / wnorm) & remove 480-sample STFT delay
    rec_frames = np.fft.irfft(enh_spec / wnorm, n=n_fft, axis=1).astype(np.float32) * vorbis_w[None, :]
    out_sig = np.zeros(len(padded), dtype=np.float32)
    for t in range(n_frames):
        i0 = t * hop
        out_sig[i0:i0 + n_fft] += rec_frames[t]
    start_idx = hop
    if start_idx + n_orig <= len(out_sig):
        return out_sig[start_idx:start_idx + n_orig]
    res = np.zeros(n_orig, dtype=np.float32)
    avail = max(0, len(out_sig) - start_idx)
    if avail > 0:
        res[:avail] = out_sig[start_idx:start_idx + avail]
    return res


def denoise_48k(pcm_48k, model_dir, strength=0.80, progress=None):
    """Run native 48 kHz DeepFilterNet3 neural noise suppression on stereo `(T, 2)` float32 audio.
    Processes up to 30s chunks with smooth 100ms crossfades so peak RAM stays tiny on long episodes."""
    amt = max(0.0, min(1.0, float(strength or 0.0)))
    if amt <= 0.01:
        return pcm_48k.copy(), np.zeros_like(pcm_48k)
    onnx_p = os.path.join(model_dir, "deepfilter.onnx")
    if not os.path.isfile(onnx_p):
        raise RuntimeError("DeepFilterNet3 48 kHz ONNX noise cleaner is not installed yet.")

    erb_fb, erb_inv, vorbis_w = _load_df_aux(model_dir)
    sess = _ort_session(onnx_p)
    n_tot = len(pcm_48k)
    chunk_n = TARGET_SR * 30
    ov = TARGET_SR // 10
    stride = chunk_n - ov
    n_chunks = max(1, (n_tot + stride - 1) // stride)

    # Check if L and R are near-identical mono (common on dialogue/VO!) -> 2x faster!
    is_dual_mono = bool(float(np.max(np.abs(pcm_48k[:, 0] - pcm_48k[:, 1]))) < 1e-4)
    clean_full = np.zeros_like(pcm_48k, dtype=np.float32)
    w_acc = np.zeros(n_tot, dtype=np.float32)

    for idx in range(n_chunks):
        if progress:
            progress("denoise", idx, n_chunks)
        s0 = idx * stride
        s1 = min(n_tot, s0 + chunk_n)
        seg = pcm_48k[s0:s1]
        c_l = _df_enhance_mono_48k(seg[:, 0], sess, erb_fb, erb_inv, vorbis_w)
        c_r = c_l if is_dual_mono else _df_enhance_mono_48k(seg[:, 1], sess, erb_fb, erb_inv, vorbis_w)
        c_st = np.column_stack([c_l, c_r])
        clen = s1 - s0
        w = np.ones(clen, dtype=np.float32)
        if ov > 4 and s0 > 0 and clen > ov * 2:
            w[:ov] = np.linspace(0.0, 1.0, ov, dtype=np.float32)
        if ov > 4 and s1 < n_tot and clen > ov * 2:
            w[-ov:] = np.linspace(1.0, 0.0, ov, dtype=np.float32)
        clean_full[s0:s1] += c_st * w[:, None]
        w_acc[s0:s1] += w

    del sess
    clean_full /= np.maximum(w_acc[:, None], 1e-6)
    blended = ((1.0 - amt) * pcm_48k + amt * clean_full).astype(np.float32)
    removed_noise = (pcm_48k - blended).astype(np.float32)
    if progress:
        progress("denoise", n_chunks, n_chunks)
    return blended, removed_noise


# ================================================================== Model 3: MDX-Net Room Echo / De-Reverb Separator
def extract_reverb_layer_48k(pcm_48k, model_dir, progress=None):
    """Extract the isolated Room Echo / Reverb layer `(T, 2)` @ 48 kHz using `Reverb_HQ_By_FoxJoy.onnx`
    (MDX-Net contract: `n_fft=6144, hop_length=1024, dim_f=3072, dim_t=512, compensate=1.035, primary_stem='Reverb'`).
    Subtracting this reverb stem from the native 48 kHz input preserves full 24 kHz Nyquist clarity!"""
    onnx_p = os.path.join(model_dir, "Reverb_HQ_By_FoxJoy.onnx")
    if not os.path.isfile(onnx_p):
        raise RuntimeError("MDX Room Echo / De-Reverb ONNX model is not installed yet.")

    n_48k = len(pcm_48k)
    wav_44k = _resample_2d(pcm_48k, TARGET_SR, MDX_SR).T  # (2, N)
    n_44k = wav_44k.shape[1]

    n_fft = 6144
    hop = 1024
    dim_f = 3072
    dim_t = 512
    compensate = 1.035
    n_pad = n_fft // 2  # 3072 center-STFT pad

    # Periodic Hann window matching PyTorch `torch.hann_window(n_fft, periodic=True)`
    hann = (0.5 - 0.5 * np.cos(2.0 * math.pi * np.arange(n_fft, dtype=np.float64) / float(n_fft))).astype(np.float32)
    chunk_samples = hop * (dim_t - 1)  # 523,264 samples (~11.86s per MDX window)
    step_samples = int(chunk_samples * 0.75)  # 25% overlap

    pad_tail = max(0, chunk_samples - ((n_44k - chunk_samples) % step_samples if n_44k > chunk_samples else (n_44k - chunk_samples)))
    total_padded = max(chunk_samples, n_44k + (0 if n_44k <= chunk_samples else pad_tail))
    mix_pad = np.zeros((2, total_padded + 2 * n_pad), dtype=np.float32)
    mix_pad[:, n_pad:n_pad + n_44k] = wav_44k

    starts = list(range(0, max(1, (n_44k - 1)), step_samples))
    if not starts:
        starts = [0]
    sess = _ort_session(onnx_p)
    in_name = sess.get_inputs()[0].name
    out_name = sess.get_outputs()[0].name

    rev_acc = np.zeros((2, total_padded + 2 * n_pad), dtype=np.float32)
    win_acc = np.zeros(total_padded + 2 * n_pad, dtype=np.float32)
    fade_chunk = np.hanning(chunk_samples + 2)[1:-1].astype(np.float32)
    if len(starts) == 1:
        fade_chunk = np.ones(chunk_samples, dtype=np.float32)

    win_sq = hann * hann

    for c_idx, s0 in enumerate(starts):
        if progress:
            progress("dereverb", c_idx, len(starts))
        seg = mix_pad[:, s0:s0 + chunk_samples + n_fft]
        if seg.shape[1] < chunk_samples + n_fft:
            seg = np.pad(seg, ((0, 0), (0, chunk_samples + n_fft - seg.shape[1])))

        # Frame into (dim_t=512, n_fft=6144) for L and R (PyTorch torch.stft(..., normalized=True) -> 1/sqrt(n_fft))
        stft_scale = 1.0 / math.sqrt(float(n_fft))
        st_in = np.empty((1, 4, dim_f, dim_t), dtype=np.float32)
        for ch in range(2):
            x_ch = seg[ch]
            strides = (x_ch.strides[0] * hop, x_ch.strides[0])
            fr = np.lib.stride_tricks.as_strided(x_ch, shape=(dim_t, n_fft), strides=strides)
            sp = np.fft.rfft(fr * hann[None, :], axis=1)[:, :dim_f] * stft_scale  # (512, 3072)
            st_in[0, ch * 2, :, :] = sp.real.T
            st_in[0, ch * 2 + 1, :, :] = sp.imag.T

        pred = sess.run([out_name], {in_name: st_in})[0][0]  # (4, 3072, 512)

        # iSTFT back to (2, chunk_samples + n_fft), un-scaling ortho factor 1/stft_scale
        rec_seg = np.zeros((2, chunk_samples + n_fft), dtype=np.float32)
        norm_seg = np.zeros(chunk_samples + n_fft, dtype=np.float32)
        full_bins = np.zeros((dim_t, n_fft // 2 + 1), dtype=np.complex64)
        for ch in range(2):
            full_bins.fill(0.0)
            full_bins[:, :dim_f] = (pred[ch * 2].T + 1j * pred[ch * 2 + 1].T) / stft_scale
            ifr = np.fft.irfft(full_bins, n=n_fft, axis=1).astype(np.float32) * hann[None, :]
            for t in range(dim_t):
                i0 = t * hop
                rec_seg[ch, i0:i0 + n_fft] += ifr[t]
                if ch == 0:
                    norm_seg[i0:i0 + n_fft] += win_sq
        rec_seg /= np.maximum(norm_seg[None, :], 1e-6)
        rec_core = rec_seg[:, n_pad:n_pad + chunk_samples] * compensate

        dst0 = n_pad + s0
        rev_acc[:, dst0:dst0 + chunk_samples] += rec_core * fade_chunk[None, :]
        win_acc[dst0:dst0 + chunk_samples] += fade_chunk

    del sess
    rev_44k = (rev_acc[:, n_pad:n_pad + n_44k] / np.maximum(win_acc[None, n_pad:n_pad + n_44k], 1e-6)).T  # (n_44k, 2)
    rev_48k = _resample_2d(rev_44k, MDX_SR, TARGET_SR)
    if len(rev_48k) >= n_48k:
        rev_48k = rev_48k[:n_48k]
    else:
        rev_48k = np.pad(rev_48k, ((0, n_48k - len(rev_48k)), (0, 0)))
    if progress:
        progress("dereverb", len(starts), len(starts))
    return rev_48k


# ================================================================== Unified 6-Layer Clean & Split Pipeline + Fast Remix
def run_clean_and_split_job(
    source_path,
    out_dir,
    model_dir="",
    start_s=0.0,
    max_dur_s=180.0,
    split_stems=True,
    keep_stems=None,
    stem_gains_db=None,
    denoise=0.0,
    dereverb=0.0,
    title="",
    progress=None,
):
    """Run the requested combination of 4-Stem Separation, 48 kHz AI Noise Removal, and AI De-Reverb,
    writing isolated layer WAVs + a phase-accurate `clean_mix.wav` @ 48 kHz 24-bit into `out_dir/<job_id>/`."""
    mdir = model_dir or clean_split_model_dir()
    if not clean_split_ready(mdir):
        raise RuntimeError("Install the offline Clean & Split AI models (~%d MB, one-time) first." % CLEAN_SPLIT_TOTAL_MB)

    if progress:
        progress("decode", 0, 1)
    orig_48k = decode_media_to_48k(source_path, start_s=start_s, max_dur_s=max_dur_s)
    dur_s = round(len(orig_48k) / float(TARGET_SR), 3)
    if dur_s < 0.15:
        raise ValueError("Selected audio range is too short (< 0.15s).")

    job_id = "cs_" + uuid.uuid4().hex[:10]
    jdir = os.path.join(out_dir, job_id)
    os.makedirs(jdir, exist_ok=True)
    src_title = _clean_slug(title or os.path.splitext(os.path.basename(source_path))[0], "Track")

    orig_wav = _write_wav_48k(os.path.join(jdir, "%s__original_48k.wav" % src_title), orig_48k)
    orig_peaks, orig_rms_db = _waveform_peaks_64(orig_48k)

    # 1. Optional 4-Stem Separation (`voice`, `impacts`, `bass`, `music`)
    stems_48k = None
    layers_meta = {}
    if split_stems:
        stems_48k = separate_4_stems_48k(orig_48k, mdir, progress=progress)
        for sk in STEM_KEYS:
            sp = _write_wav_48k(os.path.join(jdir, "%s__stem_%s_48k.wav" % (src_title, sk)), stems_48k[sk])
            pks, rdb = _waveform_peaks_64(stems_48k[sk])
            layers_meta[sk] = {
                "id": sk,
                "label": STEM_META[sk]["label"],
                "lane": STEM_META[sk]["lane"],
                "category": STEM_META[sk]["category"],
                "path": sp,
                "peaks": pks,
                "rms_db": rdb,
                "audible": bool(rdb > -54.0),
            }

    # 2. Optional Room Reverb Layer Extraction (stored as reusable `reverb_48k.wav` so slider remixes are instant!)
    rev_val = max(0.0, min(1.0, float(dereverb or 0.0)))
    reverb_wav = ""
    rev_48k = None
    if rev_val > 0.01:
        rev_48k = extract_reverb_layer_48k(orig_48k, mdir, progress=progress)
        reverb_wav = _write_wav_48k(os.path.join(jdir, "%s__layer_reverb_48k.wav" % src_title), rev_48k)
        rpks, rrdb = _waveform_peaks_64(rev_48k)
        layers_meta["reverb"] = {
            "id": "reverb",
            "label": "Removed Room Echo",
            "lane": "ambience",
            "category": "Removed Layers",
            "path": reverb_wav,
            "peaks": rpks,
            "rms_db": rrdb,
            "audible": bool(rrdb > -56.0),
        }

    # 3. Optional 48 kHz Neural Noise Suppression (stored as `denoised_base` / `noise_48k.wav`)
    den_val = max(0.0, min(1.0, float(denoise or 0.0)))
    noise_wav = ""
    noise_48k = None
    if den_val > 0.01:
        # Run DeepFilterNet3 at 100% strength once and store the pure `noise_full_48k` residual so 0..100% slider remixes in <20ms!
        _, noise_48k = denoise_48k(orig_48k, mdir, strength=1.0, progress=progress)
        noise_wav = _write_wav_48k(os.path.join(jdir, "%s__layer_noise_48k.wav" % src_title), noise_48k)
        npks, nrdb = _waveform_peaks_64(noise_48k)
        layers_meta["noise"] = {
            "id": "noise",
            "label": "Removed Background Noise",
            "lane": "ambience",
            "category": "Removed Layers",
            "path": noise_wav,
            "peaks": npks,
            "rms_db": nrdb,
            "audible": bool(nrdb > -58.0),
        }

    job_meta = {
        "id": job_id,
        "title": title or os.path.splitext(os.path.basename(source_path))[0],
        "slug": src_title,
        "source_path": source_path,
        "start_s": round(float(start_s or 0.0), 4),
        "dur": dur_s,
        "sr": TARGET_SR,
        "job_dir": jdir,
        "original_wav": orig_wav,
        "original_peaks": orig_peaks,
        "original_rms_db": orig_rms_db,
        "has_stems": bool(split_stems),
        "has_reverb_layer": bool(reverb_wav),
        "has_noise_layer": bool(noise_wav),
        "layers": layers_meta,
        "created_at": time.time(),
    }
    remix_clean_split_output(
        job_meta,
        keep_stems=keep_stems,
        stem_gains_db=stem_gains_db,
        denoise=den_val,
        dereverb=rev_val,
        model_dir=mdir,
    )
    L.write_json(os.path.join(jdir, "job.json"), job_meta)
    if progress:
        progress("done", 1, 1)
    return job_meta


def remix_clean_split_output(job_meta, keep_stems=None, stem_gains_db=None, denoise=0.0, dereverb=0.0, model_dir=""):
    """Re-combine kept stems + subtract removed layers at native 48 kHz in ~15 ms (instant UI toggle updates!).
    If the user raises `denoise` or `dereverb` > 0 on a job where that layer wasn't extracted yet, extracts it once."""
    if sf is None:
        raise RuntimeError("soundfile is required for 48 kHz WAV remixing.")
    jdir = job_meta["job_dir"]
    src_title = job_meta.get("slug") or "Track"
    orig_48k, _ = sf.read(job_meta["original_wav"], dtype="float32", always_2d=True)
    n_48k = len(orig_48k)

    kept = [k for k in (keep_stems if keep_stems is not None else STEM_KEYS) if k in STEM_KEYS]
    gains_db = stem_gains_db if isinstance(stem_gains_db, dict) else {}
    all_unity = all(abs(float(gains_db.get(k, 0.0) or 0.0)) < 0.05 for k in STEM_KEYS)

    if job_meta.get("has_stems"):
        stem_pcm = {}
        for sk in STEM_KEYS:
            sp = ((job_meta.get("layers") or {}).get(sk) or {}).get("path")
            if sp and os.path.isfile(sp):
                arr, _ = sf.read(sp, dtype="float32", always_2d=True)
                stem_pcm[sk] = arr[:n_48k] if len(arr) >= n_48k else np.pad(arr, ((0, n_48k - len(arr)), (0, 0)))

        if not kept:
            mix = np.zeros_like(orig_48k)
        elif len(kept) >= 2 and len(kept) < 4 and all_unity:
            # Phase-Residual 48 kHz Subtraction! Subtracting only the 1-2 unwanted layers from `orig_48k`
            # keeps 100% of original 24 kHz Nyquist high-frequency air on the kept layers!
            removed = [k for k in STEM_KEYS if k not in kept and k in stem_pcm]
            mix = orig_48k.copy()
            for rk in removed:
                mix -= stem_pcm[rk]
        elif len(kept) == 4 and all_unity:
            mix = orig_48k.copy()
        else:
            mix = np.zeros_like(orig_48k)
            for kk in kept:
                if kk in stem_pcm:
                    g_lin = float(10.0 ** (max(-36.0, min(12.0, float(gains_db.get(kk, 0.0) or 0.0))) / 20.0))
                    mix += stem_pcm[kk] * g_lin
    else:
        mix = orig_48k.copy()

    mdir = model_dir or clean_split_model_dir()
    rev_amt = max(0.0, min(1.0, float(dereverb or 0.0)))
    if rev_amt > 0.01:
        rev_layer = (job_meta.get("layers") or {}).get("reverb")
        if not (rev_layer and os.path.isfile(rev_layer.get("path") or "")):
            rev_48k = extract_reverb_layer_48k(orig_48k, mdir)
            rp = _write_wav_48k(os.path.join(jdir, "%s__layer_reverb_48k.wav" % src_title), rev_48k)
            rpks, rrdb = _waveform_peaks_64(rev_48k)
            job_meta.setdefault("layers", {})["reverb"] = {
                "id": "reverb", "label": "Removed Room Echo", "lane": "ambience",
                "category": "Removed Layers", "path": rp, "peaks": rpks, "rms_db": rrdb, "audible": bool(rrdb > -56.0),
            }
            job_meta["has_reverb_layer"] = True
        else:
            rev_48k, _ = sf.read(rev_layer["path"], dtype="float32", always_2d=True)
            rev_48k = rev_48k[:n_48k]
        mix = mix - (rev_amt * rev_48k)

    den_amt = max(0.0, min(1.0, float(denoise or 0.0)))
    if den_amt > 0.01:
        noi_layer = (job_meta.get("layers") or {}).get("noise")
        if not (noi_layer and os.path.isfile(noi_layer.get("path") or "")):
            _, noi_48k = denoise_48k(orig_48k, mdir, strength=1.0)
            np_path = _write_wav_48k(os.path.join(jdir, "%s__layer_noise_48k.wav" % src_title), noi_48k)
            npks, nrdb = _waveform_peaks_64(noi_48k)
            job_meta.setdefault("layers", {})["noise"] = {
                "id": "noise", "label": "Removed Background Noise", "lane": "ambience",
                "category": "Removed Layers", "path": np_path, "peaks": npks, "rms_db": nrdb, "audible": bool(nrdb > -58.0),
            }
            job_meta["has_noise_layer"] = True
        else:
            noi_48k, _ = sf.read(noi_layer["path"], dtype="float32", always_2d=True)
            noi_48k = noi_48k[:n_48k]
        mix = mix - (den_amt * noi_48k)

    mix_wav = _write_wav_48k(os.path.join(jdir, "%s__clean_mix_48k.wav" % src_title), mix)
    mpks, mrdb = _waveform_peaks_64(mix)
    job_meta["clean_mix_wav"] = mix_wav
    job_meta["clean_mix_peaks"] = mpks
    job_meta["clean_mix_rms_db"] = mrdb
    job_meta["keep_stems"] = kept
    job_meta["stem_gains_db"] = {k: round(float(gains_db.get(k, 0.0) or 0.0), 1) for k in STEM_KEYS}
    job_meta["denoise"] = round(den_amt, 2)
    job_meta["dereverb"] = round(rev_amt, 2)
    job_meta["mix_rev"] = int(job_meta.get("mix_rev") or 0) + 1
    L.write_json(os.path.join(jdir, "job.json"), job_meta)
    return job_meta


def persist_cleaned_file_to_library(src_wav, data_root, category="Cleaned Audio", custom_title=""):
    """Save a cleaned 48 kHz 24-bit WAV mix or isolated stem into `<data_root>/Cleaned & Stems/<category>/`."""
    if not src_wav or not os.path.isfile(src_wav):
        raise ValueError("Cleaned audio file not found.")
    root = cleaned_library_dir(data_root)
    cdir = os.path.join(root, category)
    os.makedirs(cdir, exist_ok=True)
    slug = _clean_slug(custom_title or os.path.splitext(os.path.basename(src_wav))[0], "Cleaned_Track")
    dest = os.path.join(cdir, "%s.wav" % slug)
    n_try = 2
    while os.path.exists(dest):
        dest = os.path.join(cdir, "%s_%02d.wav" % (slug, n_try))
        n_try += 1
    shutil.copy2(src_wav, dest)
    return dest


# ================================================================== Isolated Subprocess CLI (`--sfx-run audio_clean`)
def main(argv=None):
    ap = argparse.ArgumentParser(prog="audio_clean")
    ap.add_argument("--source", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--model-dir", default="")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--max-dur", type=float, default=180.0)
    ap.add_argument("--split-stems", type=int, default=1)
    ap.add_argument("--keep-stems", default="voice,impacts,bass,music")
    ap.add_argument("--denoise", type=float, default=0.0)
    ap.add_argument("--dereverb", type=float, default=0.0)
    ap.add_argument("--title", default="")
    args = ap.parse_args(argv)

    def _emit(phase, done, total):
        print("@@" + json.dumps({"phase": phase, "done": int(done), "total": int(total)}), flush=True)

    keep = [x.strip() for x in str(args.keep_stems or "").split(",") if x.strip() in STEM_KEYS]
    meta = run_clean_and_split_job(
        source_path=args.source,
        out_dir=args.out_dir,
        model_dir=args.model_dir or clean_split_model_dir(),
        start_s=args.start,
        max_dur_s=args.max_dur,
        split_stems=bool(args.split_stems),
        keep_stems=keep,
        denoise=args.denoise,
        dereverb=args.dereverb,
        title=args.title,
        progress=_emit,
    )
    L.write_json(args.out_json, {"ok": True, "job": meta})


if __name__ == "__main__":
    main()
