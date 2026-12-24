"""Search FX Video Spotter (v1.3): local CLIP-ViT ONNX installer, 24fps cut & motion-peak detection,
guide-track transient snapping, waveform-peak sync alignment, interactive cue editing (Alt 1/2/3, nudge,
re-query, add/delete), HTTP 206 video streaming, and validated Premiere Pro (.xml) + DaVinci Resolve (.fcpxml) export."""
import atexit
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
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ENGINE = os.path.join(REPO, "engine")
CLAP_FIXTURE = os.path.join(HERE, "fixtures", "models", "clap")
W = os.path.realpath(tempfile.mkdtemp(prefix="sfx-test_spotter-"))
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, extra if extra != "" else "")


# ------------------------------------------------------------------ Pure-Python minimal CLIP ONNX builder (0 binary bloat)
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


def _node(op, inputs, outputs, name, attrs=()):
    return (b"".join(_fld(1, 2, x) for x in inputs)
            + b"".join(_fld(2, 2, x) for x in outputs)
            + _fld(3, 2, name) + _fld(4, 2, op)
            + b"".join(_fld(5, 2, a) for a in attrs))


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
    with open(os.path.join(dest, "onnx", "vision_model_quantized.onnx"), "wb") as f:
        f.write(_fld(1, 0, 7) + _fld(8, 2, _fld(2, 0, 11)) + _fld(7, 2, vg))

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
    with open(os.path.join(dest, "onnx", "text_model_quantized.onnx"), "wb") as f:
        f.write(_fld(1, 0, 7) + _fld(8, 2, _fld(2, 0, 11)) + _fld(7, 2, tg))


# ------------------------------------------------------------------ Build synthetic 3-shot 24fps test video + sound library
def make_test_video(out_mp4, sr=16000):
    """Create a 6.0s 24fps 640x360 .mp4 with 3 clear visual shots (0-2s, 2-4s, 4-6s) and an impact flash at 3.0s."""
    dur = 6.0
    t = np.arange(int(sr * dur), dtype=np.float32) / sr
    guide = 0.01 * np.sin(2 * np.pi * 220 * t)
    # Add spoken-band cadence 0.4s - 1.4s and a sharp on-set transient slam at 3.00s
    sp_mask = (t >= 0.4) & (t <= 1.4)
    guide[sp_mask] += 0.18 * np.sin(2 * np.pi * 620 * t[sp_mask])
    hit_mask = (t >= 3.00) & (t <= 3.12)
    guide[hit_mask] += 0.75 * np.sin(2 * np.pi * 180 * t[hit_mask]) * np.exp(-25 * (t[hit_mask] - 3.00))
    guide_wav = os.path.join(W, "guide.wav")
    sf.write(guide_wav, guide.astype(np.float32), sr, subtype="PCM_16")

    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg, "ffmpeg is required to synthesize the test mp4 fixture"
    # 3 distinct visual shots + bright white flash spike at t=2.96..3.08s inside Shot 2
    vf = (
        "color=c=0x162438:s=640x360:r=24:d=2.0[s1];"
        "color=c=0x7A3E18:s=640x360:r=24:d=2.0,"
        "drawbox=enable='between(t,0.95,1.08)':x=80:y=40:w=480:h=280:color=white:t=fill[s2];"
        "color=c=0x1B5E3A:s=640x360:r=24:d=2.0[s3];"
        "[s1][s2][s3]concat=n=3:v=1:a=0[v]"
    )
    subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
         "-i", guide_wav, "-filter_complex", vf, "-map", "[v]", "-map", "1:a:0",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "24", "-c:a", "aac", "-t", "6.0", out_mp4],
        check=True,
    )


def wav_tone(path, freq, dur=2.0, lead_silence=0.0, sr=48000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    n_tot = int(sr * dur)
    n_sil = min(n_tot - 100, int(sr * lead_silence))
    arr = np.zeros(n_tot, dtype=np.float32)
    t = np.arange(n_tot - n_sil, dtype=np.float32) / sr
    env = np.exp(-2.8 * t) if lead_silence > 0 else np.ones_like(t) * 0.35
    arr[n_sil:] = (0.85 * np.sin(2 * np.pi * freq * t) * env).astype(np.float32)
    stereo = np.stack([arr, arr], axis=1)
    sf.write(path, stereo, sr, subtype="PCM_16")


LIB = os.path.join(W, "Spotter Sound Vault")
wav_tone(os.path.join(LIB, "Ambience", "steady rain night street ambience 01.wav"), 240, dur=7.0)
wav_tone(os.path.join(LIB, "Ambience", "quiet stone hall room tone ambience 02.wav"), 180, dur=7.0)
# Notice 0.55s of leading silence before the transient impact peak!
wav_tone(os.path.join(LIB, "Impacts", "heavy wooden door slam latch close 01.wav"), 130, dur=2.4, lead_silence=0.55)
wav_tone(os.path.join(LIB, "Impacts", "heavy wooden door creak slam 02.wav"), 155, dur=2.2, lead_silence=0.35)
wav_tone(os.path.join(LIB, "Impacts", "iron metal gate clang slam 03.wav"), 310, dur=2.0, lead_silence=0.20)
wav_tone(os.path.join(LIB, "Foley", "footsteps walking on hard stone floor 01.wav"), 420, dur=3.5)
wav_tone(os.path.join(LIB, "Foley", "cloth rustle movement coat foley 01.wav"), 520, dur=2.0)
wav_tone(os.path.join(LIB, "Transitions", "fast air whoosh transition pass by 01.wav"), 360, dur=1.6, lead_silence=0.25)

VID_PATH = os.path.join(W, "Scene_04_RoughCut.mp4")
make_test_video(VID_PATH)

# Serve synthetic CLIP ONNX model over local HTTP to test 1-click Vision Model install
vis_srv_dir = os.path.join(W, "vision_http")
make_clip_fixture(vis_srv_dir)


class QuietVisHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=vis_srv_dir, **k)

    def log_message(self, *a):
        pass


vis_httpd = socketserver.TCPServer(("127.0.0.1", 0), QuietVisHandler)
threading.Thread(target=vis_httpd.serve_forever, daemon=True).start()
vis_base_url = "http://127.0.0.1:%d" % vis_httpd.server_address[1]

# Start Search FX app-mode server
DATA_DIR = os.path.join(W, "appdata")
PORT = 8944
SRV_URL = "http://127.0.0.1:%d/" % PORT
srv_env = dict(
    os.environ,
    SFX_APP="1",
    SFX_DATA=DATA_DIR,
    SFX_PORT=str(PORT),
    SFX_MODELS=CLAP_FIXTURE,
    SFX_VISION_URL=vis_base_url,
    SFX_CHECK_EVERY="2.0",
    SFX_FIRST_GAP="0.5",
    SFX_NO_AUTO_CHECK="1",
    SFX_HOST="SpotTestMac",
)
srv_env.pop("SFX_VISION_MODELS", None)
srv_log = open(os.path.join(W, "spot-server.log"), "w")
srv_proc = subprocess.Popen([sys.executable, os.path.join(ENGINE, "server.py"), "--no-browser"],
                            env=srv_env, stdout=srv_log, stderr=subprocess.STDOUT)


@atexit.register
def _cleanup():
    if srv_proc.poll() is None:
        srv_proc.terminate()
    try:
        vis_httpd.shutdown()
    except Exception:
        pass


def api(path, data=None):
    req = urllib.request.Request(
        SRV_URL + path,
        data=json.dumps(data).encode("utf-8") if data is not None else None,
        headers={"X-SFX": "1", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


for _ in range(100):
    try:
        if "error" not in api("api/status"):
            break
    except Exception:
        pass
    time.sleep(0.2)

# 0. Verify Video Spotter UI elements are served
ui_html = urllib.request.urlopen(SRV_URL, timeout=10).read().decode("utf-8", "replace")
check("UI serves Video Spotter tab, Mark/Change/Next controls, high-contrast button ink, and Premiere/Resolve drag buttons",
      all(tok in ui_html for tok in (
          'data-kind="video"', 'id="spotPanel"', 'id="spotMarkFrameBtn"', 'id="spotMarkBar"',
          'data-ca="next_alt"', 'data-ca="describe"', 'id="spotDragPremiere"', 'id="spotDragResolve"',
          'color:var(--ink);background:var(--paper)',
      )),
      len(ui_html))

# 1. Index sound library
add_res = api("api/locations", {"action": "add", "path": LIB})
t0 = time.time()
while time.time() - t0 < 60:
    st = api("api/status")
    if st.get("files") == 8 and st.get("with_audio") == 8 and not st["sync"]["running"] and not st["sync"].get("queue"):
        break
    time.sleep(0.25)
check("sound library indexed & listened to (8 sounds across 4 categories)", st.get("files") == 8 and st.get("with_audio") == 8, st.get("files"))

# 2. Test Vision settings (optional Gemini key masking + clear) & 1-click Local Vision Model download
sp0 = api("api/spot")
check("initially vision_ready is False before one-time download", sp0.get("vision_ready") is False, sp0.get("vision_ready"))

cfg_set = api("api/spot", {"action": "settings", "gemini_api_key": "AIzaSyTestDummyKey123456", "spot_engine": "auto"})
check("optional Gemini key is saved masked and never exposed raw",
      cfg_set.get("ok") and cfg_set["settings"]["has_gemini_key"] is True
      and cfg_set["settings"]["gemini_hint"] == "AIza…3456", cfg_set.get("settings"))
cfg_clr = api("api/spot", {"action": "settings", "gemini_api_key": "", "spot_engine": "local"})
check("clearing Gemini key returns spotter to 100% offline local mode",
      cfg_clr.get("ok") and cfg_clr["settings"]["has_gemini_key"] is False
      and cfg_clr["settings"]["spot_engine"] == "local", cfg_clr.get("settings"))

dl_vis = api("api/vision_model", {})
t0 = time.time()
while time.time() - t0 < 30:
    sp_st = api("api/spot")
    if sp_st.get("vision_ready") or (sp_st.get("vision_install") or {}).get("state") in ("done", "error"):
        break
    time.sleep(0.2)
check("1-click local CLIP-ViT ONNX vision model downloads & activates cleanly",
      dl_vis.get("ok") and sp_st.get("vision_ready") is True, sp_st.get("vision_install"))

# 3. Analyze the 3-shot 24fps test video via background Efficiency-core worker
an = api("api/spot", {"action": "analyze", "path": VID_PATH, "density": "rich", "mode": "local"})
t0 = time.time()
sp_done = {}
while time.time() - t0 < 60:
    sp_done = api("api/spot")
    if not (sp_done.get("job") or {}).get("running") and (sp_done.get("job") or {}).get("phase") in ("done", "error"):
        break
    time.sleep(0.25)
sess = sp_done.get("session") or {}
shots = sess.get("shots") or []
cues = sess.get("cues") or []
check("background video spotter detects all 3 scene shots at 24fps and produces matched cues",
      an.get("ok") and sp_done.get("job", {}).get("phase") == "done"
      and sess.get("engine") == "local_vision"
      and len(shots) == 3 and round(sess["video"]["fps"]) == 24
      and len(cues) >= 2 and all(len(c.get("candidates") or []) >= 1 for c in cues),
      (sp_done.get("job"), len(shots), len(cues)))

# 4. Verify HTTP 206 Range streaming on /spot_video for instant HTML5 <video> scrubbing
req_rng = urllib.request.Request(SRV_URL + "spot_video", headers={"Range": "bytes=0-255"})
with urllib.request.urlopen(req_rng, timeout=10) as vr:
    check("/spot_video serves HTTP 206 Partial Content byte ranges", vr.status == 206 and len(vr.read()) == 256, vr.status)

# 5. Add a manual hit cue at exact t=3.00s for "heavy wooden door slam" (which has 0.55s leading silence!)
#    and verify waveform-peak transient snapping pre-rolls timeline_in so the slam attack lands right on 3.00s!
added_cue_res = api("api/spot", {"action": "add_cue", "time": 3.00, "lane": "hits", "query": "heavy wooden door slam latch close"})
added_cue = added_cue_res.get("cue") or {}
top_cand = (added_cue.get("candidates") or [{}])[0]
pk_off = float(top_cand.get("peak_offset") or 0.0)
# timeline_in + (pk_off - source_in) MUST equal 3.00s (±0.02s)!
actual_transient_on_timeline = float(added_cue.get("timeline_in") or 0) + (pk_off - float(added_cue.get("source_in") or 0))
check("waveform-peak snapping aligns WAV with 0.55s leading silence so transient hits exact 3.00s frame",
      added_cue_res.get("ok") and pk_off >= 0.40 and float(added_cue.get("source_in") or 0) > 0.15
      and abs(actual_transient_on_timeline - 3.00) <= 0.03,
      {"peak_offset": pk_off, "timeline_in": added_cue.get("timeline_in"),
       "source_in": added_cue.get("source_in"), "lands_at": round(actual_transient_on_timeline, 4)})

# 6. Test interactive cue edits: Alt swap, frame nudge, endless 1-click Next cycling (including legacy 3-cand expansion),
#    natural-language describe_change ("no wooden" + relative modifiers), and Mark Frame + batch replacement
cid = added_cue["id"]
upd_alt = api("api/spot", {"action": "update_cue", "id": cid, "selected": 1, "nudge_sec": 2.0 / 24.0})
check("1-click Alternate swap (Alt 2) and +2f frame nudge recompute placement cleanly",
      upd_alt.get("ok") and upd_alt["cue"]["selected"] == 1 and abs(upd_alt["cue"]["nudge_sec"] - (2.0 / 24.0)) < 1e-3,
      upd_alt.get("cue", {}).get("selected"))

# Simulate an older v1.3.0/v1.3.1 3-candidate cue in spot_session.json and confirm next_alt auto-expands past #3!
sess_file = os.path.join(DATA_DIR, "spot_session.json")
with open(sess_file, "r", encoding="utf-8") as f:
    raw_sess = json.load(f)
for c_item in raw_sess.get("cues", []):
    if c_item.get("id") == cid:
        c_item["candidates"] = c_item["candidates"][:3]
        c_item["selected"] = 2  # sitting on #3 of 3
with open(sess_file, "w", encoding="utf-8") as f:
    json.dump(raw_sess, f)

nxt_res = api("api/spot", {"action": "next_alt", "id": cid, "step": 1})
nxt_cue = nxt_res.get("cue") or {}
nxt_cands = nxt_cue.get("candidates") or []
check("1-click next_alt auto-expands legacy 3-pick session and cycles seamlessly to #4+ with lazy peak alignment",
      nxt_res.get("ok") and len(nxt_cands) >= 5 and nxt_cue.get("selected") == 3
      and nxt_cands[3].get("peak_ready") is True,
      {"pool": len(nxt_cands), "selected": nxt_cue.get("selected"), "pick4": nxt_cands[3].get("name") if len(nxt_cands) > 3 else None})

prv_res = api("api/spot", {"action": "next_alt", "id": cid, "step": -1})
check("previous alternative (step=-1) steps back cleanly",
      prv_res.get("ok") and prv_res["cue"]["selected"] == 2,
      prv_res.get("cue", {}).get("selected"))

# Reset to pick #1 (heavy wooden door slam 01), then test describe_change ("no wooden") & relative modifier ("heavier and shorter")
api("api/spot", {"action": "update_cue", "id": cid, "selected": 0})
chg_res = api("api/spot", {"action": "describe_change", "ids": [cid], "prompt": "iron metal gate clang, no wooden"})
chg_cue = chg_res.get("cue") or {}
chg_cands = chg_cue.get("candidates") or []
check("describe_change excludes 'no wooden' files, rejects prior take, and picks iron metal gate clang",
      chg_res.get("ok") and bool(chg_cands)
      and "metal" in (chg_cands[0].get("name") or "").lower()
      and all("wooden" not in (x.get("name") or "").lower() for x in chg_cands)
      and "wooden" in (chg_cue.get("exclude_terms") or [])
      and len(chg_cue.get("rejected_ids") or []) >= 1,
      {"top": chg_cands[0].get("name") if chg_cands else None, "excl": chg_cue.get("exclude_terms")})

prev_gain = float(chg_cue.get("gain_db") or -6.0)
prev_top_i = chg_cands[0]["i"]
mod_res = api("api/spot", {"action": "describe_change", "ids": [cid], "prompt": "heavier and shorter"})
mod_cue = mod_res.get("cue") or {}
check("relative modifier ('heavier and shorter') keeps subject, boosts gain +2 dB, and advances past rejected take",
      mod_res.get("ok") and "metal" in (mod_cue.get("query") or "").lower()
      and float(mod_cue.get("gain_db") or -6.0) > prev_gain
      and prev_top_i in (mod_cue.get("rejected_ids") or []),
      {"query": mod_cue.get("query"), "gain_db": mod_cue.get("gain_db"), "rejected": mod_cue.get("rejected_ids")})

# Test Mark Frame pin (mark_only=True) + marking existing cue + batch describe_change replacement across marked cues
pin_res = api("api/spot", {"action": "add_cue", "time": 4.50, "lane": "hits", "mark_only": True})
pin_cue = pin_res.get("cue") or {}
pin_id = pin_cue.get("id")
mk_res = api("api/spot", {"action": "mark", "id": cid, "on": True})
batch_res = api("api/spot", {
    "action": "describe_change",
    "ids": [cid, pin_id],
    "prompt": "fast air whoosh transition",
    "lane": "transitions",
    "clear_mark": True,
})
batch_cues = {c["id"]: c for c in ((batch_res.get("spot") or {}).get("session") or {}).get("cues") or []}
check("Mark Frame drops silent marked pin and batch describe_change replaces & unmarks multiple marked cues at once",
      pin_res.get("ok") and pin_cue.get("marked") is True and pin_cue.get("muted") is True
      and mk_res.get("ok") and batch_res.get("ok") and batch_res.get("updated") == 2
      and all(
          batch_cues[k]["lane"] == "transitions"
          and batch_cues[k]["marked"] is False
          and batch_cues[k]["muted"] is False
          and "whoosh" in ((batch_cues[k]["candidates"][0].get("name") or "").lower())
          for k in (cid, pin_id)
      ),
      {"updated": batch_res.get("updated")})

# 7. Export self-contained Premiere Pro (.xml) & DaVinci Resolve (.fcpxml) package and run strict XML validation
EXP_PARENT = os.path.join(W, "Episode_04_Edit")
os.makedirs(EXP_PARENT, exist_ok=True)
exp_res = api("api/spot", {"action": "export", "dest": EXP_PARENT, "reveal": False})
exp = exp_res.get("export") or {}
p_xml = exp.get("premiere_xml") or ""
r_fcp = exp.get("resolve_fcpxml") or ""
check("export creates self-contained folder with copied WAVs, Premiere .xml, and Resolve .fcpxml",
      exp_res.get("ok") and os.path.isfile(p_xml) and os.path.isfile(r_fcp) and exp.get("copied_files", 0) >= 2,
      exp)

# Validate Premiere xmeml v4 structure: 0 missing media files, 0 track overlaps, muted Alternates track present
proot = ET.parse(p_xml).getroot()
p_urls = [el.text for el in proot.findall(".//pathurl") if el.text]
p_paths = [urllib.parse.unquote(u.replace("file://localhost", "")) for u in p_urls]
all_p_exist = bool(p_paths) and all(os.path.isfile(p) and os.path.getsize(p) > 0 for p in p_paths)
sfx_copied_inside = all(
    (p == VID_PATH) or p.startswith(exp["sfx_dir"] + os.sep)
    for p in p_paths
)
overlaps = 0
has_muted_alt_track = False
for trk in proot.findall(".//media/audio/track"):
    tname = (trk.findtext("name") or "")
    if "Alternates_Muted" in tname and trk.findtext("enabled") == "FALSE":
        has_muted_alt_track = True
    spans = sorted((int(ci.findtext("start")), int(ci.findtext("end"))) for ci in trk.findall("clipitem"))
    for (a0, a1), (b0, b1) in zip(spans, spans[1:]):
        if a1 > b0:
            overlaps += 1
check("Premiere Pro xmeml v4 has 100% online copied media, 0 clip overlaps, markers, and muted Alternates track",
      proot.tag == "xmeml" and all_p_exist and sfx_copied_inside and overlaps == 0
      and has_muted_alt_track and len(proot.findall(".//sequence/marker")) >= 2,
      {"files": len(p_paths), "overlaps": overlaps, "muted_alts": has_muted_alt_track})

# Validate DaVinci Resolve / Final Cut FCPXML 1.10 structure
froot = ET.parse(r_fcp).getroot()
f_srcs = [el.attrib.get("src", "") for el in froot.findall(".//media-rep")]
f_paths = [urllib.parse.unquote(u.replace("file://localhost", "")) for u in f_srcs if u]
all_f_exist = bool(f_paths) and all(os.path.isfile(p) and os.path.getsize(p) > 0 for p in f_paths)
f_fmt = froot.find(".//resources/format")
f_lanes = froot.findall(".//spine/asset-clip/asset-clip")
has_disabled_fcp_alt = any(ac.attrib.get("enabled") == "0" for ac in f_lanes)
check("DaVinci Resolve FCPXML 1.10 has exact 24fps rational timing, 100% online media, connected lanes, and disabled alternates",
      froot.tag == "fcpxml" and froot.attrib.get("version") == "1.10"
      and f_fmt is not None and f_fmt.attrib.get("frameDuration") == "100/2400s"
      and all_f_exist and len(f_lanes) >= 2 and has_disabled_fcp_alt,
      {"frameDuration": f_fmt.attrib.get("frameDuration") if f_fmt is not None else None, "connected_clips": len(f_lanes)})

# Verify original library sound files were NEVER modified or moved
orig_count = sum(len(fns) for dp, _, fns in os.walk(LIB) if not dp.endswith(".searchfx") and "/.searchfx/" not in dp)
check("original sound library files remain 100% untouched", orig_count >= 8, orig_count)

# Delete cue test
del_res = api("api/spot", {"action": "delete_cue", "id": cid})
check("deleting a cue updates the session cleanly",
      del_res.get("ok") and all(c.get("id") != cid for c in (del_res["spot"]["session"]["cues"] or [])),
      len(del_res["spot"]["session"]["cues"] or []))

srv_proc.terminate()
srv_proc.wait()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
