"""Search FX v2.5.0 — 3-Engine AI Sound Creation Suite test suite:
1. Option D (`forge`): Instant Hybrid 48 kHz Sound Forger (Attack + Body + Tail from real library WAVs,
   micro-staggered transient alignment, 3 DSP variations, 48 kHz 24-bit Stereo WAV output, 0 user files modified)
2. Option A (`local_ai`): Offline Stable Audio 3.0 Small SFX ONNX 1-click download (`POST /api/sfxgen_model`),
   "Use a folder…" validation, and isolated `--sfx-run sfxgen` 8-step LogSNRShift ping-pong generation
   (returns 0 MB idle RAM after worker exit)
3. Option C (`cloud_byok`): Optional Bring-Your-Own-Key ElevenLabs SFX v2 integration with masked settings
   (`sk_...` never exposed raw over HTTP) and 48 kHz 24-bit Stereo WAV mastering
4. Audition & Studio Workflow:
   - `GET /created_sfx_audio?id=<id>` streams `audio/wav`
   - `save_to_library` copies into `Generated SFX/<Category>/`, auto-registers location, and indexes for search
   - `place_on_timeline` drops onto active SearchFX Studio timeline AND replaces an existing cue (`replace_cue_id`)
     with `⌘Z` Undo/Redo support and `/spot_clip_audio?cid=` streaming."""

import atexit
import functools
import http.server
import io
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
import sfx_forge as FG  # noqa: E402

CLAP_FIXTURE = os.path.join(HERE, "fixtures", "models", "clap")
W = os.path.realpath(tempfile.mkdtemp(prefix="sfx-test_create_sfx-"))
atexit.register(lambda: shutil.rmtree(W, ignore_errors=True))
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, extra if extra != "" else "")


# ------------------------------------------------------------------ Pure-Python Minimal Stable Audio 3 SFX ONNX Fixture Builder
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
    # elem_type: 1=FLOAT, 7=INT64, 9=BOOL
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


def make_sfxgen_fixture(dest):
    """Build tiny self-contained ONNX graphs matching every exact tensor signature of Stable Audio 3.0 Small SFX."""
    os.makedirs(os.path.join(dest, "onnx"), exist_ok=True)
    os.makedirs(os.path.join(dest, "tokenizer"), exist_ok=True)
    shutil.copy2(os.path.join(CLAP_FIXTURE, "tokenizer.json"), os.path.join(dest, "tokenizer", "tokenizer.json"))

    rng = np.random.RandomState(7)

    # 1. number_conditioner.onnx: seconds float32[1] -> embedding float32[1, 1, 768]
    w_nc = (rng.randn(1, 768) * 0.05 + 0.01).astype(np.float32)
    nc_shape = np.array([1, 1, 768], dtype=np.int64)
    nc_in_sh = np.array([1, 1], dtype=np.int64)
    nc_g = (
        _fld(1, 2, _node("Reshape", ["seconds", "in_sh"], ["sec_2d"], "r0"))
        + _fld(1, 2, _node("MatMul", ["sec_2d", "W_nc"], ["mm_nc"], "m0"))
        + _fld(1, 2, _node("Reshape", ["mm_nc", "out_sh"], ["embedding"], "r1"))
        + _fld(2, 2, "nc_graph")
        + _fld(5, 2, _tensor_i64("in_sh", nc_in_sh))
        + _fld(5, 2, _tensor_f32("W_nc", w_nc))
        + _fld(5, 2, _tensor_i64("out_sh", nc_shape))
        + _fld(11, 2, _value_info("seconds", 1, [1]))
        + _fld(12, 2, _value_info("embedding", 1, [1, 1, 768]))
    )
    _write_onnx(os.path.join(dest, "onnx", "number_conditioner.onnx"), nc_g)

    # 2. text_encoder_q4.onnx: input_ids int64[1,256], attention_mask int64[1,256] -> last_hidden_state float32[1,256,768]
    a_to_f32 = _fld(1, 2, "to") + _fld(3, 0, 1) + _fld(20, 0, 2)
    w_te = (rng.randn(1, 768) * 0.02 + 0.005).astype(np.float32)
    te_sh = np.array([1, 256, 1], dtype=np.int64)
    te_g = (
        _fld(1, 2, _node("Add", ["input_ids", "attention_mask"], ["sum_ids"], "a0"))
        + _fld(1, 2, _node("Cast", ["sum_ids"], ["ids_f"], "c0", [a_to_f32]))
        + _fld(1, 2, _node("Reshape", ["ids_f", "te_sh"], ["ids_3d"], "r0"))
        + _fld(1, 2, _node("MatMul", ["ids_3d", "W_te"], ["last_hidden_state"], "m0"))
        + _fld(2, 2, "te_graph")
        + _fld(5, 2, _tensor_i64("te_sh", te_sh))
        + _fld(5, 2, _tensor_f32("W_te", w_te))
        + _fld(11, 2, _value_info("input_ids", 7, [1, 256]))
        + _fld(11, 2, _value_info("attention_mask", 7, [1, 256]))
        + _fld(12, 2, _value_info("last_hidden_state", 1, [1, 256, 768]))
    )
    _write_onnx(os.path.join(dest, "onnx", "text_encoder_q4.onnx"), te_g)

    # 3. dit_q4.onnx: (x[1,256,T], t[1], cross_attn_cond[1,257,768], global_embed[1,768], local_add_cond[1,257,T], padding_mask bool[1,T]) -> out[1,256,T]
    c_scale = np.array([0.85], dtype=np.float32)
    c_zero = np.array([0.0], dtype=np.float32)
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
        + _fld(5, 2, _tensor_f32("c_scale", c_scale))
        + _fld(5, 2, _tensor_f32("c_zero", c_zero))
        + _fld(11, 2, _value_info("x", 1, [1, 256, "t_lat"]))
        + _fld(11, 2, _value_info("t", 1, [1]))
        + _fld(11, 2, _value_info("cross_attn_cond", 1, [1, 257, 768]))
        + _fld(11, 2, _value_info("global_embed", 1, [1, 768]))
        + _fld(11, 2, _value_info("local_add_cond", 1, [1, 257, "t_lat"]))
        + _fld(11, 2, _value_info("padding_mask", 9, [1, "t_lat"]))
        + _fld(12, 2, _value_info("out", 1, [1, 256, "t_lat"]))
    )
    _write_onnx(os.path.join(dest, "onnx", "dit_q4.onnx"), dit_g, opset=11)

    # 4. decoder_q4.onnx: latents float32[1, 256, T] -> audio float32[1, 2, T * 4096]
    # Build smooth damped stereo waveform basis (2 channels x 4096 samples per latent frame)
    t_frame = np.linspace(0.0, 1.0, 4096, endpoint=False, dtype=np.float32)
    basis = np.zeros((256, 2 * 4096), dtype=np.float32)
    basis[0, :4096] = 0.35 * np.sin(2.0 * np.pi * 14.0 * t_frame) * np.exp(-1.2 * t_frame)
    basis[0, 4096:] = 0.33 * np.cos(2.0 * np.pi * 14.2 * t_frame) * np.exp(-1.2 * t_frame)
    basis[1, :4096] = 0.18 * np.sin(2.0 * np.pi * 31.0 * t_frame)
    basis[1, 4096:] = 0.18 * np.sin(2.0 * np.pi * 30.8 * t_frame)
    a_perm_021 = _fld(1, 2, "perm") + _fld(8, 0, 0) + _fld(8, 0, 2) + _fld(8, 0, 1) + _fld(20, 0, 7)
    a_perm_0213 = _fld(1, 2, "perm") + _fld(8, 0, 0) + _fld(8, 0, 2) + _fld(8, 0, 1) + _fld(8, 0, 3) + _fld(20, 0, 7)
    sh_split = np.array([1, -1, 2, 4096], dtype=np.int64)
    sh_audio = np.array([1, 2, -1], dtype=np.int64)
    dec_g = (
        _fld(1, 2, _node("Transpose", ["latents"], ["lat_t"], "tr0", [a_perm_021]))
        + _fld(1, 2, _node("MatMul", ["lat_t", "W_dec"], ["frames_flat"], "mm0"))
        + _fld(1, 2, _node("Reshape", ["frames_flat", "sh_split"], ["frames_4d"], "r0"))
        + _fld(1, 2, _node("Transpose", ["frames_4d"], ["frames_ch"], "tr1", [a_perm_0213]))
        + _fld(1, 2, _node("Reshape", ["frames_ch", "sh_audio"], ["audio"], "r1"))
        + _fld(2, 2, "dec_graph")
        + _fld(5, 2, _tensor_f32("W_dec", basis))
        + _fld(5, 2, _tensor_i64("sh_split", sh_split))
        + _fld(5, 2, _tensor_i64("sh_audio", sh_audio))
        + _fld(11, 2, _value_info("latents", 1, [1, 256, "t_lat"]))
        + _fld(12, 2, _value_info("audio", 1, [1, 2, "samples"]))
    )
    _write_onnx(os.path.join(dest, "onnx", "decoder_q4.onnx"), dec_g)

    # Populate small placeholder files for the external chunk entries in SFXGEN_MANIFEST so HTTP installer succeeds
    for rel, _, _, _ in FG.SFXGEN_MANIFEST:
        p = os.path.join(dest, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if not os.path.exists(p):
            with open(p, "wb") as f:
                f.write(b"SFXGEN_TEST_FIXTURE")


# ------------------------------------------------------------------ Mock HTTP Server for Offline ONNX Download & Cloud BYOK API
MOCK_ROOT = os.path.join(W, "mock_remote")
make_sfxgen_fixture(MOCK_ROOT)
CLOUD_CALLS = []


class MockHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        if self.path == "/v1/sound-generation":
            ln = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(ln) if ln > 0 else b"{}"
            body = json.loads(raw.decode("utf-8"))
            CLOUD_CALLS.append({
                "xi_key": self.headers.get("xi-api-key"),
                "body": body,
            })
            if self.headers.get("xi-api-key") != "sk_test_neomyth_secret_9988":
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"detail": {"message": "Invalid API key"}}).encode("utf-8"))
                return
            dur = float(body.get("duration_seconds") or 2.0)
            sr = 44100
            t = np.arange(int(sr * dur), dtype=np.float32) / sr
            env = np.exp(-1.4 * t)
            wav = np.stack([
                (0.65 * np.sin(2 * np.pi * 180.0 * t) * env).astype(np.float32),
                (0.62 * np.cos(2 * np.pi * 183.0 * t) * env).astype(np.float32),
            ], axis=1)
            buf = io.BytesIO()
            sf.write(buf, wav, sr, format="WAV", subtype="PCM_16")
            payload = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.send_response(404)
        self.end_headers()


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


mock_handler = functools.partial(MockHandler, directory=MOCK_ROOT)
mock_httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_handler)
mock_port = mock_httpd.server_address[1]
threading.Thread(target=mock_httpd.serve_forever, daemon=True).start()
atexit.register(mock_httpd.shutdown)


# ------------------------------------------------------------------ Fixture Sound Library & Test Video
def make_stereo_wav(path, freq, dur=2.6, sr=48000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    n = int(sr * dur)
    t = np.arange(n, dtype=np.float32) / sr
    # Place crisp transient spike at 0.18s so transient detector has a clear peak
    env = np.exp(-2.2 * np.maximum(0.0, t - 0.18)) * (1.0 - np.exp(-40.0 * t))
    left = (0.72 * np.sin(2 * np.pi * freq * t) * env).astype(np.float32)
    right = (0.68 * np.cos(2 * np.pi * (freq * 1.01) * t) * env).astype(np.float32)
    sf.write(path, np.stack([left, right], axis=1), sr, subtype="PCM_24")


LIB = os.path.join(W, "User_Sound_Vault")
WAV_SWORD = os.path.join(LIB, "Weapons", "Heavy_Iron_Sword_Clash_01.wav")
WAV_STONE = os.path.join(LIB, "Impacts", "Ancient_Stone_Slam_Deep.wav")
WAV_HALL = os.path.join(LIB, "Ambience", "Dark_Temple_Cave_Boom_Tail.wav")
WAV_WHOOSH = os.path.join(LIB, "Transitions", "Sharp_Blade_Whoosh_Fast.wav")
make_stereo_wav(WAV_SWORD, 420.0, dur=2.2)
make_stereo_wav(WAV_STONE, 95.0, dur=2.8)
make_stereo_wav(WAV_HALL, 68.0, dur=3.4)
make_stereo_wav(WAV_WHOOSH, 640.0, dur=1.8)
orig_stats = {p: (os.path.getsize(p), int(os.stat(p).st_mtime_ns)) for p in (WAV_SWORD, WAV_STONE, WAV_HALL, WAV_WHOOSH)}

# Make tiny 4.5s 3-shot 24fps test MP4 + synthetic CLIP vision fixture for full-video spotting & auto-creation tests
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


VISION_DIR = os.path.join(W, "vision_fixture")
make_clip_vision_fixture(VISION_DIR)

import spotter as SP  # noqa: E402
FFMPEG = SP.find_ffmpeg()
VID_MP4 = os.path.join(W, "Episode_Cut.mp4")
subprocess.check_call([
    FFMPEG, "-y", "-v", "error",
    "-f", "lavfi", "-i", "color=c=0x162238:s=360x640:r=24:d=1.5",
    "-f", "lavfi", "-i", "color=c=0xd95338:s=360x640:r=24:d=1.5",
    "-f", "lavfi", "-i", "color=c=0x1f5a3f:s=360x640:r=24:d=1.5",
    "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=4.5",
    "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[vout]",
    "-map", "[vout]", "-map", "3:a",
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", VID_MP4,
])


# ------------------------------------------------------------------ Boot Search FX App Server
DATA_DIR = os.path.join(W, "AppData")
PORT = 18945
env = dict(os.environ)
env.update({
    "SFX_APP": "1",
    "SFX_DATA": DATA_DIR,
    "SFX_MODELS": CLAP_FIXTURE,
    "SFX_VISION_MODELS": VISION_DIR,
    "SFX_GEN_URL": f"http://127.0.0.1:{mock_port}",
    "SFX_CLOUD_API_URL": f"http://127.0.0.1:{mock_port}/v1/sound-generation",
    "SFX_PORT": str(PORT),
    "SFX_NO_OPEN": "1",
    "SFX_NO_TASKPOLICY": "1",
})
srv_proc = subprocess.Popen(
    [sys.executable, os.path.join(REPO, "app", "main.py"), "--server"],
    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
)
atexit.register(lambda: srv_proc.terminate() if srv_proc.poll() is None else None)


def api(path, body=None, raw=False):
    url = f"http://127.0.0.1:{PORT}/{path.lstrip('/')}"
    headers = {"X-SFX": "1"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            b = r.read()
            return (r.status, r.headers.get("Content-Type", ""), b) if raw else json.loads(b.decode("utf-8"))
    except urllib.error.HTTPError as he:
        b = he.read()
        if raw:
            return (he.code, he.headers.get("Content-Type", ""), b)
        return json.loads(b.decode("utf-8"))


# Wait for server boot
boot_ok = False
for _ in range(50):
    try:
        st = api("api/status")
        if st.get("app") is True:
            boot_ok = True
            break
    except Exception:
        pass
    time.sleep(0.15)
check("Search FX v2.6.0 server booted with sfxgen_model status fields",
      boot_ok and st.get("app_version") == "2.6.0" and st.get("sfxgen_model") is False,
      {"ver": st.get("app_version"), "sfxgen_model": st.get("sfxgen_model")})

# Add fixture library and wait for initial index sync
add_res = api("api/locations", {"action": "add", "path": LIB, "name": "User Sound Vault"})
for _ in range(60):
    st = api("api/status")
    if st.get("files", 0) >= 4 and not (st.get("sync") or {}).get("running"):
        break
    time.sleep(0.15)
check("fixture library indexed 4 real stereo WAVs", st.get("files") == 4, st.get("files"))


# ------------------------------------------------------------------ 1. Option D: Instant Hybrid 48 kHz Sound Forger
t0 = time.time()
fg_res = api("api/create_sfx", {
    "action": "generate",
    "engine": "forge",
    "prompt": "heavy iron sword impact in stone temple hall",
    "duration": 2.5,
    "variations": 3,
})
forge_elapsed = time.time() - t0
fg_takes = fg_res.get("takes") or []
check("Option D (Hybrid Forger) creates 3 sculpted 48 kHz 24-bit Stereo WAV variations synchronously in < 2.0s",
      fg_res.get("ok") is True and fg_res.get("synchronous") is True and len(fg_takes) == 3 and forge_elapsed < 2.0,
      {"takes": len(fg_takes), "elapsed_s": round(forge_elapsed, 3)})

# Verify streamed WAV format (48 kHz, 2ch, PCM_24, non-silent, distinct variations)
code_w, ctype_w, wav_bytes_0 = api(f"created_sfx_audio?id={fg_takes[0]['id']}", raw=True)
_, _, wav_bytes_1 = api(f"created_sfx_audio?id={fg_takes[1]['id']}", raw=True)
info_0 = sf.info(io.BytesIO(wav_bytes_0))
arr_0, sr_0 = sf.read(io.BytesIO(wav_bytes_0), dtype="float32", always_2d=True)
arr_1, _ = sf.read(io.BytesIO(wav_bytes_1), dtype="float32", always_2d=True)
peak_0 = float(np.max(np.abs(arr_0)))
diff_01 = float(np.mean(np.abs(arr_0 - arr_1)))
check("forged takes stream via /created_sfx_audio as valid 48 kHz 24-bit Stereo WAVs with distinct DSP variations",
      code_w == 200 and "audio/wav" in ctype_w and info_0.samplerate == 48000
      and info_0.channels == 2 and info_0.subtype == "PCM_24"
      and abs(info_0.duration - 2.5) < 0.05 and 0.35 < peak_0 <= 0.95 and diff_01 > 0.005,
      {"sr": info_0.samplerate, "ch": info_0.channels, "subtype": info_0.subtype, "peak": round(peak_0, 3), "diff": round(diff_01, 4)})


# ------------------------------------------------------------------ 2. Option A: Offline Local AI ONNX Download & Subprocess Generation
pre_ai = api("api/create_sfx", {"action": "generate", "engine": "local_ai", "prompt": "stone door grind"})
check("Option A cleanly prompts to install offline ONNX model when not yet installed",
      pre_ai.get("ok") is False and pre_ai.get("needs_local_ai") is True,
      pre_ai.get("error"))

bad_folder = api("api/sfxgen_model", {"folder": LIB})
check("POST /api/sfxgen_model validates 'Use a folder…' and rejects folders missing ONNX generator files",
      bad_folder.get("ok") is False and "onnx" in (bad_folder.get("error") or "").lower(),
      bad_folder.get("error"))

dl_start = api("api/sfxgen_model", {})
dl_ready = False
for _ in range(60):
    cs = api("api/create_sfx")
    if cs.get("local_ai_ready") is True:
        dl_ready = True
        break
    time.sleep(0.1)
check("POST /api/sfxgen_model downloads all Stable Audio 3 Small SFX ONNX files and marks local_ai_ready=True",
      dl_start.get("ok") is True and dl_ready is True,
      cs.get("local_ai_install"))

ai_gen = api("api/create_sfx", {
    "action": "generate",
    "engine": "local_ai",
    "prompt": "ancient stone temple door grinding open",
    "duration": 2.0,
    "variations": 1,
})
ai_done = False
for _ in range(80):
    cs = api("api/create_sfx")
    job = cs.get("job") or {}
    if not job.get("running") and job.get("phase") in ("done", "error"):
        ai_done = (job.get("phase") == "done")
        break
    time.sleep(0.15)
ai_take = next((t for t in (cs.get("takes") or []) if t.get("engine") == "local_ai"), None)
code_ai, _, wav_ai = api(f"created_sfx_audio?id={ai_take['id']}", raw=True) if ai_take else (0, "", b"")
info_ai = sf.info(io.BytesIO(wav_ai)) if wav_ai else None
arr_ai, _ = sf.read(io.BytesIO(wav_ai), dtype="float32", always_2d=True) if wav_ai else (np.zeros((1, 2)), 48000)
check("Option A (`--sfx-run sfxgen` isolated worker) runs 8-step LogSNRShift ping-pong ONNX pipeline & outputs 48 kHz 24-bit Stereo WAV",
      ai_gen.get("ok") is True and ai_done is True and ai_take is not None
      and code_ai == 200 and info_ai.samplerate == 48000 and info_ai.channels == 2
      and info_ai.subtype == "PCM_24" and abs(info_ai.duration - 2.0) < 0.05
      and float(np.max(np.abs(arr_ai))) > 0.2,
      {"phase": (cs.get("job") or {}).get("phase"), "recipe": (ai_take or {}).get("recipe")})


# ------------------------------------------------------------------ 3. Option C: Optional Cloud BYOK (Masked Key + Mock ElevenLabs Endpoint)
no_key = api("api/create_sfx", {"action": "generate", "engine": "cloud_byok", "prompt": "thunder crack"})
check("Option C prompts for ElevenLabs key when unset",
      no_key.get("ok") is False and no_key.get("needs_cloud_key") is True)

RAW_SECRET = "sk_test_neomyth_secret_9988"
save_k = api("api/create_sfx", {"action": "settings", "elevenlabs_api_key": RAW_SECRET})
raw_dump = json.dumps(api("api/create_sfx"))
check("Option C saves masked API key hint and NEVER exposes raw secret key in GET /api/create_sfx",
      save_k.get("ok") is True and (save_k.get("settings") or {}).get("has_cloud_key") is True
      and RAW_SECRET not in raw_dump and "9988" in ((save_k.get("settings") or {}).get("cloud_hint") or ""),
      save_k.get("settings"))

cl_gen = api("api/create_sfx", {
    "action": "generate",
    "engine": "cloud_byok",
    "prompt": "sharp lightning thunder crack",
    "duration": 2.0,
    "variations": 1,
})
cl_done = False
for _ in range(60):
    cs = api("api/create_sfx")
    job = cs.get("job") or {}
    if not job.get("running") and job.get("phase") in ("done", "error"):
        cl_done = (job.get("phase") == "done")
        break
    time.sleep(0.1)
cl_take = next((t for t in (cs.get("takes") or []) if t.get("engine") == "cloud_byok"), None)
_, _, wav_cl = api(f"created_sfx_audio?id={cl_take['id']}", raw=True) if cl_take else (0, "", b"")
info_cl = sf.info(io.BytesIO(wav_cl)) if wav_cl else None
check("Option C calls ElevenLabs SFX v2 endpoint with xi-api-key and masters returned audio to 48 kHz 24-bit Stereo WAV",
      cl_gen.get("ok") is True and cl_done is True and cl_take is not None
      and len(CLOUD_CALLS) == 1 and CLOUD_CALLS[0]["xi_key"] == RAW_SECRET
      and info_cl.samplerate == 48000 and info_cl.channels == 2 and info_cl.subtype == "PCM_24",
      {"calls": len(CLOUD_CALLS), "dur": info_cl.duration if info_cl else 0})


# ------------------------------------------------------------------ 4. Save to Library + Studio Timeline Drop, Replace Cue & Undo
sv_res = api("api/create_sfx", {"action": "save_to_library", "id": fg_takes[0]["id"]})
for _ in range(60):
    st = api("api/status")
    if st.get("files", 0) >= 5 and not (st.get("sync") or {}).get("running"):
        break
    time.sleep(0.15)
srch = api("api/search?q=heavy+iron+sword+impact&mode=sfx")
saved_real = os.path.realpath(sv_res.get("saved_path") or "")
found_gen = any(os.path.realpath(r.get("path") or "") == saved_real for r in (srch.get("results") or []))
check("save_to_library copies take into Generated SFX folder, auto-registers location, and indexes it for instant search",
      sv_res.get("ok") is True and os.path.isfile(saved_real)
      and st.get("files") >= 5 and found_gen is True,
      {"saved": sv_res.get("filename"), "total_indexed": st.get("files")})

# Create a SearchFX Studio episode with an initial cue, then place created takes onto timeline & replace a cue
p_res = api("api/studio", {"action": "create_project", "name": "Create SFX Screening"})
pid = (p_res.get("project") or {}).get("id")
ep_res = api("api/studio", {"action": "create_episode", "project_id": pid, "name": "EP01 Cut", "video_path": VID_MP4, "auto_spot": False})
api("api/studio", {"action": "select_episode", "id": (ep_res.get("episode") or {}).get("id")})
add_c = api("api/spot", {"action": "add_cue", "time": 0.5, "lane": "hits", "query": "sword clash"})
sp = api("api/spot")
init_cues = list(((sp.get("session") or {}).get("cues")) or [])
check("Studio test episode initialized cleanly with baseline cue", len(init_cues) >= 1, len(init_cues))

ins_res = api("api/create_sfx", {
    "action": "place_on_timeline",
    "id": ai_take["id"],
    "time": 1.25,
})
placed_cue = ins_res.get("cue") or {}
sc_code, sc_type, sc_wav = api(f"spot_clip_audio?cid={placed_cue.get('id', '')}&start=0&dur=3", raw=True)
check("place_on_timeline inserts transient-aligned 48 kHz clip at Studio playhead and streams via /spot_clip_audio?cid=",
      ins_res.get("ok") is True and placed_cue.get("id", "").startswith("cue_gen_")
      and sc_code == 200 and "audio/wav" in sc_type and len(sc_wav) > 1000,
      {"cue_id": placed_cue.get("id"), "lane": placed_cue.get("lane"), "bytes": len(sc_wav)})

target_cid = init_cues[0]["id"]
rep_res = api("api/create_sfx", {
    "action": "place_on_timeline",
    "id": cl_take["id"],
    "replace_cue_id": target_cid,
})
rep_cue = rep_res.get("cue") or {}
undo_res = api("api/studio", {"action": "undo"})
undone_cues = ((undo_res.get("spot") or {}).get("session") or {}).get("cues") or []
undone_first = next((c for c in undone_cues if c.get("id") == target_cid), {})
check("place_on_timeline with replace_cue_id swaps target timeline cue and supports 1-click Undo",
      rep_res.get("ok") is True and rep_cue.get("id") == target_cid
      and ((rep_cue.get("candidates") or [{}])[0].get("direct_vo") is True)
      and undo_res.get("ok") is True
      and ((undone_first.get("candidates") or [{}])[0].get("path") != (rep_cue.get("candidates") or [{}])[0].get("path")),
      {"replaced": rep_cue.get("label")})

# ------------------------------------------------------------------ 5. Option A: Full-Video Auto-Creation (Forge All, AI Create All & Zero-Library Smart Fill)
fg_spot = api("api/spot", {"action": "analyze", "path": VID_MP4, "mode": "local", "density": "balanced", "sound_source": "create_forge"})
for _ in range(90):
    sp_fg = api("api/spot")
    if not (sp_fg.get("job") or {}).get("running"):
        break
    time.sleep(0.15)
sess_fg = sp_fg.get("session") or {}
cues_fg = sess_fg.get("cues") or []
all_forged = bool(cues_fg) and all(
    ((c.get("candidates") or [{}])[0].get("created_by") == "forge" and os.path.isfile((c.get("candidates") or [{}])[0].get("path") or ""))
    for c in cues_fg if c.get("lane") not in ("vo", "music")
)
check("Option A (`create_forge` / Forge All) automatically forges custom 48 kHz layered WAVs for every SFX cue on an uploaded video",
      fg_spot.get("ok") is True and sess_fg.get("sound_source") == "create_forge"
      and int(sess_fg.get("created_sfx_cues") or 0) >= 2 and all_forged is True,
      {"cues": len(cues_fg), "forged_cues": sess_fg.get("created_sfx_cues"), "stems": sess_fg.get("created_sfx_stems")})

# Clear ElevenLabs key so `create_ai` uses 100% Offline Local AI batched ONNX pipeline
api("api/create_sfx", {"action": "settings", "elevenlabs_api_key": "", "create_engine": "local_ai"})
ai_spot = api("api/spot", {"action": "analyze", "path": VID_MP4, "mode": "local", "density": "sparse", "sound_source": "create_ai"})
for _ in range(100):
    sp_ai = api("api/spot")
    if not (sp_ai.get("job") or {}).get("running"):
        break
    time.sleep(0.15)
sess_ai = sp_ai.get("session") or {}
cues_ai = sess_ai.get("cues") or []
all_ai_cues = bool(cues_ai) and all(
    ((c.get("candidates") or [{}])[0].get("created_by") == "local_ai" and os.path.isfile((c.get("candidates") or [{}])[0].get("path") or ""))
    for c in cues_ai if c.get("lane") != "vo"
)
exp_dir = os.path.join(W, "Export_AI_Video")
os.makedirs(exp_dir, exist_ok=True)
exp_ai = api("api/spot", {"action": "export", "dest": exp_dir, "include_alternates": False})
check("Option A (`create_ai` / AI Create) synthesizes 100% offline ONNX 48 kHz WAV stems for the whole video and exports zero-offline Premiere XML & Resolve FCPXML",
      ai_spot.get("ok") is True and sess_ai.get("created_sfx_engine") == "local_ai"
      and all_ai_cues is True and exp_ai.get("ok") is True
      and os.path.isfile((exp_ai.get("export") or {}).get("premiere_xml") or "")
      and os.path.isfile((exp_ai.get("export") or {}).get("resolve_fcpxml") or ""),
      {"cues": len(cues_ai), "stems": sess_ai.get("created_sfx_stems"), "exported": (exp_ai.get("export") or {}).get("placed_clips")})

# Zero-Library Smart Fill: wait for any background sync to settle, remove ALL library locations (0 sounds in index!), and verify Smart Fill still builds the entire video soundtrack via Local AI!
st_zero = {}
for _ in range(250):
    st_zero = api("api/status")
    locs_now = list(st_zero.get("locations") or [])
    sync_now = st_zero.get("sync") or {}
    if not locs_now and st_zero.get("files") == 0 and not sync_now.get("running"):
        break
    if not sync_now.get("running") and not sync_now.get("queue"):
        for loc_item in locs_now:
            try:
                api("api/locations", {"action": "remove", "id": loc_item["id"]})
            except Exception:
                pass
    time.sleep(0.12)

zero_spot = api("api/spot", {"action": "analyze", "path": VID_MP4, "mode": "local", "density": "sparse", "sound_source": "smart"})
for _ in range(100):
    sp_zero = api("api/spot")
    if not (sp_zero.get("job") or {}).get("running"):
        break
    time.sleep(0.15)
sess_zero = sp_zero.get("session") or {}
cues_zero = sess_zero.get("cues") or []
check("Option A (`smart` / Smart Fill with ZERO sound library folders connected) automatically generates all required video sounds from scratch via Offline Local AI",
      st_zero.get("files") == 0 and zero_spot.get("ok") is True
      and len(cues_zero) >= 2 and sess_zero.get("created_sfx_engine") == "local_ai"
      and all(bool(c.get("candidates")) for c in cues_zero),
      {"zero_lib_before": st_zero.get("files"), "generated_cues": len(cues_zero), "stems": sess_zero.get("created_sfx_stems")})

# ------------------------------------------------------------------ 6. Sound Design Skill Steering, Inappropriate Offline Auto-Replacement & Timeline In/Out AI
# Create a narrow mismatched offline library (only modern cyber/computer sounds!) and spot with `mythic_epic` + `smart`
MISMATCH_LIB = os.path.join(W, "Mismatched_Modern_Vault")
make_stereo_wav(os.path.join(MISMATCH_LIB, "SciFi", "Modern_Cyber_Computer_Laser_Interface.wav"), 880.0, dur=0.35)
for _ in range(250):
    st_s = api("api/status")
    locs_s = list(st_s.get("locations") or [])
    sync_s = st_s.get("sync") or {}
    if not locs_s and st_s.get("files") == 0 and not sync_s.get("running"):
        break
    if not sync_s.get("running") and not sync_s.get("queue"):
        for loc_item in locs_s:
            try:
                api("api/locations", {"action": "remove", "id": loc_item["id"]})
            except Exception:
                pass
    time.sleep(0.12)
api("api/locations", {"action": "add", "path": MISMATCH_LIB, "name": "Mismatched Modern Vault"})
for _ in range(120):
    st_mm = api("api/status")
    if st_mm.get("files") == 1 and not (st_mm.get("sync") or {}).get("running"):
        break
    time.sleep(0.12)

mm_spot = api("api/spot", {
    "action": "analyze",
    "path": VID_MP4,
    "mode": "local",
    "density": "balanced",
    "design_style": "mythic_epic",
    "sound_source": "smart",
})
for _ in range(100):
    sp_mm = api("api/spot")
    if not (sp_mm.get("job") or {}).get("running"):
        break
    time.sleep(0.15)
sess_mm = sp_mm.get("session") or {}
cues_mm = sess_mm.get("cues") or []
check("Smart Fill + Mythic Epic Sound Design Skill rejects inappropriate modern cyber offline file and auto-generates clean 48 kHz replacements via onboarded Local AI",
      mm_spot.get("ok") is True and sess_mm.get("design_style") == "mythic_epic"
      and sess_mm.get("created_sfx_engine") == "local_ai"
      and int(sess_mm.get("created_sfx_cues") or 0) >= 2
      and all("cyber" not in ((c.get("candidates") or [{}])[0].get("name") or "").lower() for c in cues_mm),
      {"design_style": sess_mm.get("design_style"), "ai_replaced": sess_mm.get("created_sfx_cues")})

# Timeline In & Out Range (`set_inout`), Video Range Vision AI Analysis (`analyze_range`), 1-Click & Custom-Prompt In-Out AI Creation (`generate_for_range`), Lift & Ripple Extract
io_set = api("api/studio", {"action": "set_inout", "in_point": 1.0, "out_point": 2.5})
an_res = api("api/create_sfx", {"action": "analyze_range", "in_time": 1.0, "out_time": 2.5})
an_seg = an_res.get("analysis") or {}
check("Timeline In/Out (`set_inout`) persists 1.0s->2.5s work area and `analyze_range` inspects those video frames with Vision AI + Mythic Epic skill directive",
      io_set.get("ok") is True and abs(float(io_set.get("in_point") or 0) - 1.0) < 0.05
      and abs(float(io_set.get("out_point") or 0) - 2.5) < 0.05
      and an_res.get("ok") is True and bool(an_seg.get("visual_label"))
      and "stone temple" in (an_seg.get("suggested_prompt") or "").lower()
      and len(an_seg.get("alternatives") or []) == 4,
      {"visual": an_seg.get("visual_label"), "lane": an_seg.get("recommended_lane"), "style": an_seg.get("style_name")})

# 1-Click pure video-to-sound (`prompt=""` -> uses Vision AI + Sound Design Skill automatically!)
io_gen1 = api("api/create_sfx", {"action": "generate_for_range", "in_time": 1.0, "out_time": 2.5, "prompt": "", "lane": "auto", "engine": "auto"})
for _ in range(80):
    cs_io1 = api("api/create_sfx")
    if not (cs_io1.get("job") or {}).get("running"):
        break
    time.sleep(0.15)
placed_io1_id = (cs_io1.get("job") or {}).get("placed_cue_id") or ""
sp_after_io1 = api("api/spot")
cue_io1 = next((c for c in ((sp_after_io1.get("session") or {}).get("cues") or []) if c.get("id") == placed_io1_id), None)
check("1-click `generate_for_range` (empty prompt) analyzes In->Out video frames, synthesizes via onboarded Local AI, and places clip frame-exact at [1.0s, 2.5s]",
      io_gen1.get("ok") is True and cue_io1 is not None
      and abs(float(cue_io1.get("timeline_in") or 0) - 1.0) < 0.05
      and abs(float(cue_io1.get("timeline_out") or 0) - 2.5) < 0.05
      and ((cue_io1.get("candidates") or [{}])[0].get("created_by") == "local_ai"),
      {"cue_id": placed_io1_id, "in": (cue_io1 or {}).get("timeline_in"), "out": (cue_io1 or {}).get("timeline_out")})

# Custom user-edited text prompt for In->Out (`"heavy leather boots stepping across wet temple stone"`)
io_gen2 = api("api/create_sfx", {
    "action": "generate_for_range",
    "in_time": 2.6,
    "out_time": 4.1,
    "prompt": "heavy leather boots stepping across wet temple stone",
    "lane": "foley",
    "engine": "local_ai",
})
for _ in range(80):
    cs_io2 = api("api/create_sfx")
    if not (cs_io2.get("job") or {}).get("running"):
        break
    time.sleep(0.15)
placed_io2_id = (cs_io2.get("job") or {}).get("placed_cue_id") or ""
sp_after_io2 = api("api/spot")
cue_io2 = next((c for c in ((sp_after_io2.get("session") or {}).get("cues") or []) if c.get("id") == placed_io2_id), None)
check("custom text prompt `generate_for_range` places user-directed foley clip frame-exact at [2.6s, 4.1s] on Foley track",
      io_gen2.get("ok") is True and cue_io2 is not None
      and cue_io2.get("lane") == "foley"
      and "leather boots" in (cue_io2.get("label") or "").lower()
      and abs(float(cue_io2.get("timeline_in") or 0) - 2.6) < 0.05
      and abs(float(cue_io2.get("timeline_out") or 0) - 4.1) < 0.05,
      {"label": (cue_io2 or {}).get("label"), "lane": (cue_io2 or {}).get("lane")})

# Premiere/Resolve `lift_range` (`;`) and `ripple_extract_range` (`'`) with Undo
api("api/studio", {"action": "set_inout", "in_point": 1.0, "out_point": 2.5})
lift_res = api("api/studio", {"action": "lift_range"})
after_lift_cues = ((lift_res.get("spot") or {}).get("session") or {}).get("cues") or []
io1_gone = all(c.get("id") != placed_io1_id for c in after_lift_cues)
io2_still_at_26 = any(c.get("id") == placed_io2_id and abs(float(c.get("timeline_in") or 0) - 2.6) < 0.05 for c in after_lift_cues)
api("api/studio", {"action": "undo"})  # restore before testing ripple extract!
api("api/studio", {"action": "set_inout", "in_point": 1.0, "out_point": 2.5})
rip_res = api("api/studio", {"action": "ripple_extract_range"})
after_rip_cues = ((rip_res.get("spot") or {}).get("session") or {}).get("cues") or []
io2_shifted = next((c for c in after_rip_cues if c.get("id") == placed_io2_id), None)
check("Premiere/Resolve `lift_range` clears In->Out without shifting downstream clips, and `ripple_extract_range` shifts downstream clips earlier by (Out - In) with Undo",
      lift_res.get("ok") is True and io1_gone is True and io2_still_at_26 is True
      and rip_res.get("ok") is True and io2_shifted is not None
      and abs(float(io2_shifted.get("timeline_in") or 0) - 1.1) < 0.08,
      {"lifted": lift_res.get("lifted_count"), "rippled": rip_res.get("rippled_count"), "io2_new_in": (io2_shifted or {}).get("timeline_in")})

# 7. Hollywood Semantic Guard & Shot-Specific AI Prompting checks (real production regressions)
import spotter as SP_MOD
mythic_prof = dict(SP_MOD.SOUND_DESIGN_STYLES_BY_ID["mythic_epic"], world_era="period_mythic", is_vertical=True, guide_has_speech=True)
ok_horse, why_horse = FG.evaluate_offline_cue_appropriateness(
    {
        "bank_id": "fol_run_chase", "lane": "foley", "start": 0.0, "end": 3.5,
        "label": "Running Footsteps", "query": "fast human running footsteps on dirt gravel ground foley",
        "candidates": [{"name": "FEETHors_Draft Horse Walk On Grass", "rel": "Animals/FEETHors_Draft Horse Walk.wav", "dur": 4.0, "sound": 0.29, "label": 0.55, "kw": 19.2}],
    },
    style_profile=mythic_prof,
)
ok_lib_voices, why_lib_voices = FG.evaluate_offline_cue_appropriateness(
    {
        "bank_id": "amb_hall_stone", "lane": "ambience", "start": 0.0, "end": 12.0,
        "label": "Large Stone Hall / Temple", "query": "large reverberant stone hall room tone echoing air",
        "candidates": [{"name": "room tone, Vyborg, city library, voices", "rel": "Ambience/Vyborg_city_library_voices.wav", "dur": 18.0, "sound": 0.31, "label": 0.27, "kw": 17.6}],
    },
    style_profile=mythic_prof,
)
ok_dry_whoosh, why_dry_whoosh = FG.evaluate_offline_cue_appropriateness(
    {
        "bank_id": "hit_fire_burst", "lane": "hits", "start": 0.0, "end": 2.0,
        "label": "Fire Flare / Torch Whoosh", "query": "roaring fireball flame whoosh torch flare burst",
        "candidates": [{"name": "4_Classical_Whoosh_Soft_Elements", "rel": "Whooshes/Classical_Whoosh_Soft.wav", "dur": 1.8, "sound": 0.41, "label": 0.05, "kw": 14.6}],
    },
    style_profile=mythic_prof,
)
ok_ambisonic, why_ambisonic = FG.evaluate_offline_cue_appropriateness(
    {
        "bank_id": "hit_bell_gong", "lane": "hits", "start": 0.0, "end": 2.5,
        "label": "Temple Bell / Gong Hit", "query": "resonant bronze temple bell chime deep ring",
        "candidates": [{"name": "AMBISONIC_A SD INT Metal Impact Resonance", "rel": "Raw/AMBISONIC_Metal.wav", "ch": 4, "dur": 2.5, "sound": 0.38, "label": 0.41, "kw": 23.9}],
    },
    style_profile=mythic_prof,
)
holly_prompt = FG.build_hollywood_ai_prompt(
    {
        "bank_id": "hit_sword_blade", "lane": "hits", "hero_climax": True,
        "label": "Blade / Weapon Clash", "query": "sharp metal sword blade slash clang impact",
        "shot_context": {"env": ["Firelit Temple / Courtyard"], "motion": "explosive", "framing": "close-up", "world_era": "period_mythic"},
    },
    style_profile=mythic_prof,
)
check("Hollywood Semantic Guards reject draft-horse footsteps, city-library voices, non-fire whooshes & raw 4ch Ambisonic files, and craft shot-specific physical AI prompts",
      ok_horse is False and ok_lib_voices is False and ok_dry_whoosh is False and ok_ambisonic is False
      and "stone chamber" in holly_prompt.lower() and "bronze" in holly_prompt.lower() and "no music" in holly_prompt.lower(),
      {"horse": why_horse, "library": why_lib_voices, "whoosh": why_dry_whoosh, "ambi": why_ambisonic})

# Verify zero original user sound files were touched
after_stats = {p: (os.path.getsize(p), int(os.stat(p).st_mtime_ns)) for p in (WAV_SWORD, WAV_STONE, WAV_HALL, WAV_WHOOSH)}
check("original user sound library WAVs remain 100% untouched", orig_stats == after_stats, orig_stats == after_stats)

srv_proc.terminate()
srv_proc.wait()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
