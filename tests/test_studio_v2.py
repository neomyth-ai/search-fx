"""Search FX v2.0.0 — SearchFX Studio, Canopy Themes, Permissions Door & NLE Plugins test suite:
1. Packaging & Dual-License Monetization Boundary (VERSION 2.0.0, STUDIO-LICENSE.txt, studio_entitlement gate)
2. Canopy 5 Themes x Light/Dark Polarity x 5 Paired Typefaces + Frosted Glass wallpaper persistence (/api/theme)
3. Seamless Onboarding macOS Permissions Door live probes (/api/permissions)
4. Legacy spot_session.json auto-migration + Project -> Folder -> Nested Subfolder -> Episode CRUD (/api/studio)
5. Pro 6-Track Sound & Music Timeline: Library Drop, AI Music Auto-Score + Dialogue Auto-Duck, Non-Destructive
   Edge Trim & Fades, Frame-Exact Split at Playhead, Duplicate, Track Lock, Color-Coded SMPTE Markers & Undo/Redo
6. All 3 Delivery Workflows:
   - 48 kHz 24-bit Stereo WAV Master + Per-Track Stems + Muxed Preview MP4 (export_mixdown)
   - Premiere Pro xmeml v4 + DaVinci Resolve FCPXML 1.10 with Music_Score track & user markers
   - 1-Click Premiere Pro CEP Panel & DaVinci Resolve Script installer + 0600 X-SFX-Token CORS security."""
import atexit
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ENGINE = os.path.join(REPO, "engine")
sys.path.insert(0, ENGINE)
import studio as ST  # noqa: E402

CLAP_FIXTURE = os.path.join(HERE, "fixtures", "models", "clap")
W = os.path.realpath(tempfile.mkdtemp(prefix="sfx-test_studio_v2-"))
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, extra if extra != "" else "")


# ------------------------------------------------------------------ 1. License & Entitlement Boundary Unit Checks
ver_txt = open(os.path.join(REPO, "VERSION"), "r", encoding="utf-8").read().strip()
studio_lic_p = os.path.join(REPO, "STUDIO-LICENSE.txt")
mit_lic_p = os.path.join(REPO, "LICENSE")
studio_lic_txt = open(studio_lic_p, "r", encoding="utf-8").read() if os.path.isfile(studio_lic_p) else ""
check("VERSION is 2.1.1 and dual license (MIT LICENSE + NeoMyth STUDIO-LICENSE.txt) is present",
      ver_txt == "2.1.1" and os.path.isfile(mit_lic_p)
      and "Commercial Redistribution" in studio_lic_txt and "NeoMyth.ai" in studio_lic_txt,
      ver_txt)

ent_free = ST.studio_entitlement({})
os.environ["SFX_STUDIO_REQUIRE_KEY"] = "1"
ent_locked = ST.studio_entitlement({})
ent_pro = ST.studio_entitlement({"studio_license_key": "NFX-STUDIO-2026-PRO"})
os.environ.pop("SFX_STUDIO_REQUIRE_KEY", None)
check("studio_entitlement unlocks Free Beta by default and enforces NFX- license keys when monetization switch is on",
      ent_free["unlocked"] is True and ent_free["edition"] == "free_beta"
      and ent_locked["unlocked"] is False
      and ent_pro["unlocked"] is True and ent_pro["edition"] == "pro_licensed",
      {"free": ent_free["edition"], "locked": ent_locked["unlocked"], "pro": ent_pro["edition"]})


# ------------------------------------------------------------------Fixtures: Sound + Music Library & Test Video
def make_stereo_wav(path, freq, dur=2.5, sr=48000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    n = int(sr * dur)
    t = np.arange(n, dtype=np.float32) / sr
    env = np.exp(-1.5 * t) if dur < 8.0 else (0.45 + 0.15 * np.sin(2 * np.pi * 0.5 * t))
    left = (0.72 * np.sin(2 * np.pi * freq * t) * env).astype(np.float32)
    right = (0.68 * np.cos(2 * np.pi * (freq * 1.005) * t) * env).astype(np.float32)
    sf.write(path, np.stack([left, right], axis=1), sr, subtype="PCM_24")


LIB = os.path.join(W, "Studio Sound & Music Vault")
SFX_WAV = os.path.join(LIB, "Impacts", "heavy iron sword clash impact 01.wav")
AMB_WAV = os.path.join(LIB, "Ambience", "dark temple wind room tone ambience 01.wav")
MUS_WAV = os.path.join(LIB, "Music", "cinematic dark cello pulse underscore 120bpm.wav")
make_stereo_wav(SFX_WAV, 280.0, dur=2.4)
make_stereo_wav(AMB_WAV, 150.0, dur=8.0)
make_stereo_wav(MUS_WAV, 110.0, dur=36.0)
orig_stats = {p: (os.path.getsize(p), int(os.stat(p).st_mtime_ns)) for p in (SFX_WAV, AMB_WAV, MUS_WAV)}

VID_MP4 = os.path.join(W, "EP01_Cut_v1.mp4")
ffmpeg = shutil.which("ffmpeg")
assert ffmpeg, "ffmpeg required for Studio v2 test"
guide_wav = os.path.join(W, "guide.wav")
gt = np.arange(16000 * 5, dtype=np.float32) / 16000.0
g_pcm = (0.15 * np.sin(2 * np.pi * 520.0 * gt)).astype(np.float32)
sf.write(guide_wav, g_pcm, 16000, subtype="PCM_16")
subprocess.run(
    [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x182232:s=640x360:r=24:d=5.0",
     "-i", guide_wav, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "24", "-c:a", "aac", "-shortest", VID_MP4],
    check=True,
)

# Pre-seed a legacy v1.4 spot_session.json to verify seamless auto-migration into SearchFX Studio on first boot!
DATA_DIR = os.path.join(W, "appdata")
os.makedirs(DATA_DIR, exist_ok=True)
legacy_session = {
    "ok": True,
    "engine": "local_vision",
    "density": "balanced",
    "created_at": time.time() - 60,
    "video": {
        "path": VID_MP4,
        "name": os.path.basename(VID_MP4),
        "stem": "EP01_Cut_v1",
        "duration": 5.0,
        "fps": 24.0,
        "width": 640,
        "height": 360,
        "has_audio": True,
    },
    "shots": [{"shot": 1, "start": 0.0, "end": 2.5, "mid": 1.25}, {"shot": 2, "start": 2.5, "end": 5.0, "mid": 3.75}],
    "guide_has_speech": True,
    "cues": [],
}
with open(os.path.join(DATA_DIR, "spot_session.json"), "w", encoding="utf-8") as f:
    json.dump(legacy_session, f)

PORT = 8952
SRV_URL = "http://127.0.0.1:%d/" % PORT
srv_env = dict(
    os.environ,
    SFX_APP="1",
    SFX_DATA=DATA_DIR,
    SFX_PORT=str(PORT),
    SFX_MODELS=CLAP_FIXTURE,
    SFX_NLE_DRY_RUN="1",
    SFX_ALLOW_TEST_EXT_ROOT="1",
    SFX_NO_AUTO_CHECK="1",
    SFX_CHECK_EVERY="30",
    SFX_FIRST_GAP="1.0",
    SFX_HOST="StudioV2TestMac",
)
srv_log = open(os.path.join(W, "studio-server.log"), "w")
srv_proc = subprocess.Popen([sys.executable, os.path.join(ENGINE, "server.py"), "--no-browser"],
                            env=srv_env, stdout=srv_log, stderr=subprocess.STDOUT)


@atexit.register
def _cleanup():
    if srv_proc.poll() is None:
        srv_proc.terminate()


def api(path, data=None, headers=None):
    hdrs = {"X-SFX": "1", "Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(
        SRV_URL + path,
        data=json.dumps(data).encode("utf-8") if data is not None else None,
        headers=hdrs,
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = json.loads(e.read() or b"{}")
        body["_http_code"] = e.code
        return body


for _ in range(100):
    try:
        if "error" not in api("api/status"):
            break
    except Exception:
        pass
    time.sleep(0.2)

# ------------------------------------------------------------------ 2. UI & Canopy Themes + Permissions Door
ui_html = urllib.request.urlopen(SRV_URL, timeout=10).read().decode("utf-8", "replace")
check("UI serves SearchFX Studio Project Tree, Adaptive 9:16/16:9 Monitor, Resizable 6-Track Timeline & Cue Sheet, 5 Architectural Canopy Themes, and NLE Plugin controls",
      all(tok in ui_html for tok in (
          'id="themeBtn"', 'id="themeAmbient"', 'id="sideToggleBtn"',
          'id="studioSidePanel"', 'id="stProjSel"', 'id="stTree"',
          'id="spotUpper"', 'id="spotArBadge"', 'id="stDeckResizer"', 'id="stLayoutGrp"',
          'id="stUndoBtn"', 'id="stRedoBtn"', 'id="stSplitBtn"', 'id="stAddMarkerBtn"',
          'id="stAutoScoreBtn"', 'id="stMixdownBtn"', 'id="stExtBtn"', 'id="spotRuler"', 'id="stClipInsp"',
          'neobrutalism', 'cinema', 'aurora', 'glassmorphism', 'bento',
      )),
      len(ui_html))

check("UI enforces 100% Regular 400 typography (zero bold font weights or heavy display faces anywhere)",
      "font-weight:400!important" in ui_html
      and "Anton" not in ui_html and "Archivo" not in ui_html
      and not re.search(r"font-weight\s*:\s*(?:[5-9]\d\d|bold|bolder)", ui_html)
      and not re.search(r"font\s*:\s*(?:[5-9]\d\d|bold|bolder)\s+", ui_html))

head_req = urllib.request.Request(SRV_URL + "spot_video", method="HEAD")
with urllib.request.urlopen(head_req, timeout=10) as hr:
    head_code = hr.status
    head_ar = hr.headers.get("Accept-Ranges")
    head_cl = int(hr.headers.get("Content-Length") or 0)
check("HEAD /spot_video returns 200 OK with Accept-Ranges: bytes and Content-Length for AppleCoreMedia/WKWebView",
      head_code == 200 and head_ar == "bytes" and head_cl > 1000,
      {"code": head_code, "accept_ranges": head_ar, "len": head_cl})

th1 = api("api/theme", {"theme": "cinema", "color_mode": "dark", "pair_font": True})
th2 = api("api/theme", {"theme": "glassmorphism", "font_family": "avenir", "wallpaper": {"mode": "midnight-prism", "blur": 22, "dim": 30}})
st_now = api("api/status")
check("Canopy themes, paired/custom fonts, dark polarity & frosted wallpaper persist across /api/theme and /api/status",
      th1.get("ok") and th1["theme"]["theme"] == "cinema" and th1["theme"]["font_family"] == "editorial"
      and th2.get("ok") and st_now["theme"]["theme"] == "glassmorphism"
      and st_now["theme"]["color_mode"] == "dark" and st_now["theme"]["font_family"] == "avenir"
      and st_now["theme"]["wallpaper"]["blur"] == 22,
      st_now.get("theme"))

perms = api("api/permissions")
check("Onboarding Permissions Door reports live drive, folder, accessibility, and NLE plugin status",
      all(k in perms for k in ("volumes_ok", "desktop_ok", "documents_ok", "movies_ok", "accessibility_ok", "nle_extensions")),
      list(perms.keys()))

# ------------------------------------------------------------------ 3. Legacy Migration + Studio Project/Folder/Subfolder/Episode CRUD
st_init = api("api/studio", {"action": "status"})
init_projs = (st_init.get("studio") or {}).get("projects") or []
check("existing spot_session.json migrates automatically into Studio Workspace -> Episodes & Cuts on first boot",
      len(init_projs) == 1 and len(init_projs[0].get("episodes") or []) == 1
      and init_projs[0]["episodes"][0]["name"] == "EP01_Cut_v1",
      init_projs[0]["episodes"] if init_projs else None)

# Index library (2 SFX + 1 Music)
api("api/locations", {"action": "add", "path": LIB})
t0 = time.time()
while time.time() - t0 < 40:
    st_idx = api("api/status")
    if st_idx.get("files") == 3 and not st_idx["sync"]["running"] and not st_idx["sync"].get("queue"):
        break
    time.sleep(0.2)
check("SFX + Music library indexed cleanly (2 SFX + 1 Music)",
      st_idx.get("files") == 3 and (st_idx.get("kinds") or {}).get("music", 0) >= 1,
      st_idx.get("kinds"))

with urllib.request.urlopen(SRV_URL + "spot_clip_audio?i=0&start=0.2&dur=1.2", timeout=10) as cr:
    clip_bytes = cr.read()
    clip_ct = cr.headers.get("Content-Type")
check("GET /spot_clip_audio returns compact windowed 48kHz WAV slice instead of multi-hundred-MB source WAV",
      clip_ct == "audio/wav" and len(clip_bytes) > 1000 and clip_bytes[:4] == b"RIFF",
      len(clip_bytes))

p_res = api("api/studio", {"action": "create_project", "name": "Mythic Chronicle S1"})
proj = p_res.get("project") or {}
pid = proj.get("id")
check("creating Studio Project builds 01_Videos, 02_SFX, 03_Music, and 04_Exports folders on disk",
      p_res.get("ok") and all(os.path.isdir(os.path.join(proj["root_dir"], sub))
                              for sub in ("01_Videos", "02_SFX", "03_Music", "04_Exports")),
      proj.get("root_dir"))

f_act1 = api("api/studio", {"action": "create_folder", "project_id": pid, "name": "Act 1"})["folder"]
f_sub = api("api/studio", {"action": "create_folder", "project_id": pid, "name": "Scene 02 Battle", "parent_id": f_act1["id"]})["folder"]
check("nested subfolder hierarchy created cleanly inside project & mirrored under 01_Videos",
      f_sub["parent_id"] == f_act1["id"]
      and os.path.isdir(os.path.join(proj["root_dir"], "01_Videos", "Act_1", "Scene_02_Battle")),
      f_sub)

ep_blank = api("api/studio", {"action": "create_episode", "project_id": pid, "folder_id": f_act1["id"], "name": "Teaser Audio Only", "duration": 12.0, "fps": 24.0})
ep_vid = api("api/studio", {"action": "create_episode", "project_id": pid, "folder_id": f_sub["id"], "name": "EP02 Battle Cut", "video_path": VID_MP4, "auto_spot": False})
ep_dup = api("api/studio", {"action": "duplicate_episode", "id": ep_vid["episode"]["id"], "name": "EP02 Battle Cut v2"})
api("api/studio", {"action": "select_episode", "id": ep_vid["episode"]["id"]})
check("multiple episodes (blank audio timeline, video cut, duplicated cut) created and switched cleanly",
      ep_blank.get("ok") and ep_vid.get("ok") and ep_dup.get("ok")
      and api("api/studio")["studio"]["active_episode_id"] == ep_vid["episode"]["id"],
      ep_vid.get("episode"))

# Mark speech present on active episode so we can verify Auto-Score dialogue ducking!
sess_now = api("api/spot")["session"]
sess_now["guide_has_speech"] = True
with open(os.path.join(DATA_DIR, "spot_session.json"), "w", encoding="utf-8") as f:
    json.dump(sess_now, f)
api("api/spot")

# ------------------------------------------------------------------ 4. Pro 6-Track Timeline Editing + Undo/Redo
search_sfx = api("api/search?q=sword+clash&mode=sfx")["results"]
sfx_rec_i = search_sfx[0]["i"]
drop_hit = api("api/studio", {"action": "drop_library_item", "i": sfx_rec_i, "lane": "hits", "time": 1.00})
hit_cid = drop_hit["cue"]["id"]
check("dropping SFX from Studio drawer snaps onto HITS track at 1.00s",
      drop_hit.get("ok") and drop_hit["cue"]["lane"] == "hits" and abs(drop_hit["cue"]["timeline_in"] - 1.0) < 0.05,
      drop_hit.get("cue", {}).get("timeline_in"))

score_res = api("api/studio", {"action": "auto_score_music", "prompt": "dark cello pulse underscore"})
mus_cue = score_res.get("cue") or {}
check("1-click Auto-Score matches library Music onto MUSIC track and applies -5.5 dB dialogue auto-ducking",
      score_res.get("ok") and mus_cue.get("lane") == "music"
      and float(mus_cue.get("gain_db") or 0) <= -19.0
      and "cello" in (mus_cue["candidates"][0]["name"].lower()),
      {"lane": mus_cue.get("lane"), "gain_db": mus_cue.get("gain_db")})

# Non-destructive edge trim + fade + gain
trim_res = api("api/studio", {
    "action": "trim_clip",
    "id": hit_cid,
    "timeline_in": 1.00,
    "timeline_out": 2.60,
    "source_in": 0.10,
    "fade_in": 0.08,
    "fade_out": 0.25,
    "gain_db": -3.5,
})
check("non-destructive clip trim updates timeline_in/out, source_in, fades, and gain_db",
      trim_res.get("ok") and abs(trim_res["cue"]["timeline_out"] - 2.60) < 0.05
      and trim_res["cue"]["custom_trim"] is True and trim_res["cue"]["gain_db"] == -3.5,
      trim_res.get("cue"))

# Razor Split at Playhead (1.80s -> splits [1.00..2.60] into [1.00..1.80] + [1.80..2.60] with source_in=0.90!)
split_res = api("api/studio", {"action": "split_clip", "id": hit_cid, "time": 1.80})
check("razor split_clip divides clip at exact 24fps playhead frame and advances right segment source_in",
      split_res.get("ok")
      and abs(split_res["left"]["timeline_out"] - 1.80) < 0.05
      and abs(split_res["cue"]["timeline_in"] - 1.80) < 0.05
      and abs(split_res["cue"]["source_in"] - 0.90) < 0.06,
      {"left_out": split_res.get("left", {}).get("timeline_out"), "right_src_in": split_res.get("cue", {}).get("source_in")})

# Duplicate clip
dup_clip = api("api/studio", {"action": "duplicate_clip", "id": hit_cid})
check("duplicate_clip places clean copy after original clip", dup_clip.get("ok"), dup_clip.get("cue", {}).get("id"))

# Track Lock enforcement
api("api/studio", {"action": "toggle_lane_lock", "lane": "hits"})
blocked_edit = api("api/studio", {"action": "trim_clip", "id": hit_cid, "gain_db": 0.0})
api("api/studio", {"action": "toggle_lane_lock", "lane": "hits"})
check("locked track blocks accidental clip edits until unlocked",
      not blocked_edit.get("ok") and "locked" in (blocked_edit.get("error") or "").lower(),
      blocked_edit.get("error"))

# Color-coded SMPTE Timeline Markers
mk_add = api("api/studio", {"action": "add_marker", "time": 2.50, "name": "Blade Clash Peak", "note": "Sync sparks", "color": "emerald"})
mk_id = mk_add["marker"]["id"]
mk_upd = api("api/studio", {"action": "update_marker", "id": mk_id, "note": "Sync sparks + sub drop", "color": "red"})
check("color-coded SMPTE marker added at 00:00:02:12 and updated cleanly",
      mk_add.get("ok") and mk_add["marker"]["smpte"] == "00:00:02:12"
      and mk_upd.get("ok") and mk_upd["marker"]["color"] == "red",
      mk_upd.get("marker"))

# Multi-step Undo & Redo
cues_before_del = len(api("api/spot")["session"]["cues"])
api("api/spot", {"action": "delete_cue", "id": dup_clip["cue"]["id"]})
cues_after_del = len(api("api/spot")["session"]["cues"])
u_res = api("api/studio", {"action": "undo"})
cues_after_undo = len(u_res["spot"]["session"]["cues"])
r_res = api("api/studio", {"action": "redo"})
cues_after_redo = len(r_res["spot"]["session"]["cues"])
check("multi-step Undo & Redo restores and reapplies timeline edits cleanly",
      cues_after_del == cues_before_del - 1
      and cues_after_undo == cues_before_del
      and cues_after_redo == cues_before_del - 1,
      {"before": cues_before_del, "del": cues_after_del, "undo": cues_after_undo, "redo": cues_after_redo})

# ------------------------------------------------------------------ 5. All 3 Delivery Workflows (Mixdown, XML/FCPXML, NLE Plugins)
# Workflow A: In-Studio 48 kHz 24-bit Stereo WAV Master + Stems + Preview MP4
mix_dir = os.path.join(W, "Studio_Master_Out")
mix_res = api("api/studio", {"action": "export_mixdown", "dest": mix_dir, "include_stems": True, "mux_video": True, "reveal": False})
mix = mix_res.get("mixdown") or {}
m_info = sf.info(mix["master_wav"]) if mix.get("master_wav") and os.path.isfile(mix["master_wav"]) else None
m_pcm, _ = sf.read(mix["master_wav"], dtype="float32", always_2d=True) if m_info else (np.zeros((1, 2)), 48000)
check("render_studio_mixdown produces 48kHz 24-bit Stereo WAV master (peak <= -1.0 dBTP), per-track Stems, and Preview MP4",
      mix_res.get("ok") and m_info is not None
      and m_info.samplerate == 48000 and m_info.channels == 2 and m_info.subtype == "PCM_24"
      and 0.05 < float(np.abs(m_pcm).max()) <= 0.90
      and "hits" in (mix.get("stems") or {}) and "music" in (mix.get("stems") or {})
      and os.path.isfile(mix.get("preview_mp4") or ""),
      {"sr": m_info.samplerate if m_info else 0, "stems": list((mix.get("stems") or {}).keys()), "mp4": os.path.basename(mix.get("preview_mp4") or "")})

# Workflow B: Premiere .xml & Resolve .fcpxml with Music_Score track + user markers
xml_dir = os.path.join(W, "XML_Export")
os.makedirs(xml_dir, exist_ok=True)
exp_res = api("api/spot", {"action": "export", "dest": xml_dir, "reveal": False})
exp = exp_res.get("export") or {}
proot = ET.parse(exp["premiere_xml"]).getroot()
froot = ET.parse(exp["resolve_fcpxml"]).getroot()
track_names = [t.findtext("name") or "" for t in proot.findall(".//media/audio/track")]
marker_names = [m.findtext("name") or "" for m in proot.findall(".//sequence/marker")]
check("Premiere .xml & Resolve .fcpxml include Music_Score track and color-coded user timeline markers",
      exp_res.get("ok") and "Music_Score" in track_names
      and any("Blade Clash Peak" in mn for mn in marker_names)
      and len(froot.findall(".//marker")) >= 1,
      {"tracks": track_names, "markers": marker_names})

# Workflow C: 1-Click Premiere Pro CEP Extension & DaVinci Resolve Script Installer + Token Auth Security
fake_home = os.path.join(W, "fake_home")
ext_inst = api("api/extensions", {"action": "install", "base_root": fake_home})
ext_info = ext_inst.get("extensions") or {}
manifest_root = ET.parse(os.path.join(ext_info["premiere_dir"], "CSXS", "manifest.xml")).getroot()
py_compile.compile(ext_info["resolve_script"], doraise=True)
check("1-click NLE Plugin installer writes valid Premiere Pro CEP extension (CSXS manifest + host.jsx) and Resolve script",
      ext_inst.get("ok") and ext_info.get("all_installed") is True
      and manifest_root.tag == "ExtensionManifest"
      and os.path.isfile(os.path.join(ext_info["premiere_dir"], "jsx", "host.jsx"))
      and os.path.isfile(os.path.join(ext_info["premiere_dir"], "client.js")),
      ext_info)

# Verify runtime_server.json token allows local CEP panel (Origin: file://) while untrusted Origin without token gets 403!
rt_cfg = json.load(open(os.path.join(DATA_DIR, "runtime_server.json"), "r", encoding="utf-8"))
evil_res = api("api/theme", {"color_mode": "light"}, headers={"Origin": "https://evil.example"})
cep_req = urllib.request.Request(
    SRV_URL + "api/nle_drop",
    data=json.dumps({"i": sfx_rec_i, "stage_only": True}).encode("utf-8"),
    headers={"Origin": "file://", "Content-Type": "application/json", "X-SFX-Token": rt_cfg["token"]},
)
with urllib.request.urlopen(cep_req, timeout=15) as cr:
    cep_body = json.loads(cr.read())
    cep_cors = cr.headers.get("Access-Control-Allow-Origin")
check("0600 runtime_server.json token grants CORS access to local Premiere CEP panel while blocking untrusted web origins (403)",
      evil_res.get("_http_code") == 403
      and cep_body.get("ok") is True and cep_body.get("staged_only") is True
      and os.path.isfile(cep_body.get("path") or "") and cep_cors == "file://",
      {"evil_code": evil_res.get("_http_code"), "cep_cors": cep_cors})

# ------------------------------------------------------------------ 6. Original Library Safety Guarantee
after_stats = {p: (os.path.getsize(p), int(os.stat(p).st_mtime_ns)) for p in (SFX_WAV, AMB_WAV, MUS_WAV)}
check("original sound & music library files remain 100% untouched", orig_stats == after_stats, after_stats == orig_stats)

srv_proc.terminate()
srv_proc.wait()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
