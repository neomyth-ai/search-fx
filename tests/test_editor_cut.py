"""Search FX v1.4.0 Editor's Cut automated test suite:
- Floating Mini-Dock UI, Track Solo/Mute, Shot Grouping & Rapid Pass controls
- Multi-take stereo WAV auto-isolate hit (/api/isolate_hit)
- Stereo-preserving sub-clip trimming, click-free cosine micro-fades & varispeed pitch (/api/subclip)
- Pinned Project SFX folder (rejecting library-vault overlap) & 1-click NLE Drop deduplication (/api/nle_drop)
- Strict verification that original sound library files remain 100% untouched."""
import atexit
import json
import os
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
CLAP_FIXTURE = os.path.join(HERE, "fixtures", "models", "clap")
W = os.path.realpath(tempfile.mkdtemp(prefix="sfx-test_editor-"))
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, extra if extra != "" else "")


# Create a 10.0s 48kHz 24-bit STEREO multi-variation WAV with 3 distinct hits at 1.2s, 4.8s, and 8.1s
LIB = os.path.join(W, "Editor Sound Vault")
os.makedirs(os.path.join(LIB, "Weapons"), exist_ok=True)
MULTI_WAV = os.path.join(LIB, "Weapons", "Multi Sword Clash Pack 01.wav")
SR = 48000
DUR = 10.0
n_tot = int(SR * DUR)
t = np.arange(n_tot, dtype=np.float32) / SR
left = np.zeros(n_tot, dtype=np.float32)
right = np.zeros(n_tot, dtype=np.float32)
for hit_t, freq in ((1.20, 290.0), (4.80, 440.0), (8.10, 610.0)):
    mask = (t >= hit_t) & (t <= hit_t + 0.65)
    local_t = t[mask] - hit_t
    env = np.exp(-5.5 * local_t)
    left[mask] = (0.85 * np.sin(2 * np.pi * freq * local_t) * env).astype(np.float32)
    right[mask] = (0.72 * np.cos(2 * np.pi * (freq * 1.01) * local_t) * env).astype(np.float32)
sf.write(MULTI_WAV, np.stack([left, right], axis=1), SR, subtype="PCM_24")
orig_stat = (os.path.getsize(MULTI_WAV), int(os.stat(MULTI_WAV).st_mtime_ns))

PROJ_SFX = os.path.join(W, "Episode_03_Edit", "04_Audio", "SFX")
os.makedirs(PROJ_SFX, exist_ok=True)

DATA_DIR = os.path.join(W, "appdata")
PORT = 8948
SRV_URL = "http://127.0.0.1:%d/" % PORT
srv_env = dict(
    os.environ,
    SFX_APP="1",
    SFX_DATA=DATA_DIR,
    SFX_PORT=str(PORT),
    SFX_MODELS=CLAP_FIXTURE,
    SFX_NLE_DRY_RUN="1",
    SFX_NO_AUTO_CHECK="1",
    SFX_CHECK_EVERY="30",
    SFX_FIRST_GAP="1.0",
    SFX_HOST="EditorTestMac",
)
srv_log = open(os.path.join(W, "editor-server.log"), "w")
srv_proc = subprocess.Popen([sys.executable, os.path.join(ENGINE, "server.py"), "--no-browser"],
                            env=srv_env, stdout=srv_log, stderr=subprocess.STDOUT)


@atexit.register
def _cleanup():
    if srv_proc.poll() is None:
        srv_proc.terminate()


def api(path, data=None):
    req = urllib.request.Request(
        SRV_URL + path,
        data=json.dumps(data).encode("utf-8") if data is not None else None,
        headers={"X-SFX": "1", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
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

# 1. Verify Editor's Cut UI elements (Mini-Dock, Waveform Sub-Clip Trimmer, Pitch, Project Pin, Rapid Pass, Track Solo/Mute)
ui_html = urllib.request.urlopen(SRV_URL, timeout=10).read().decode("utf-8", "replace")
check("UI serves Mini-Dock, Project SFX Pin, Waveform Sub-Clip Trimmer, Pitch stepper, Track Solo/Mute, and Rapid Pass",
      all(tok in ui_html for tok in (
          'id="projBtn"', 'id="miniBtn"', 'id="floatPinBtn"', 'body.minimode',
          'id="trimSel"', 'id="pIsolate"', 'id="pDropNle"', 'id="pitchBox"',
          'id="spotRapidBtn"', 'id="spotRapidBar"', 'data-lna="solo"',
      )),
      len(ui_html))

# 2. Index the multi-take stereo library
api("api/locations", {"action": "add", "path": LIB})
t0 = time.time()
while time.time() - t0 < 30:
    st = api("api/status")
    if st.get("files") == 1 and not st["sync"]["running"] and not st["sync"].get("queue"):
        break
    time.sleep(0.2)
check("stereo multi-variation WAV indexed cleanly", st.get("files") == 1, st.get("files"))

# 3. Test auto-isolate hit (/api/isolate_hit) around Hit #2 (4.80s) on the 10.0s WAV
iso = api("api/isolate_hit", {"i": 0, "around": 4.88})
check("auto-isolate hit locks onto Hit #2 (~4.8s) without swallowing Hit #1 (1.2s) or Hit #3 (8.1s)",
      iso.get("ok") and 4.55 <= iso["start"] <= 4.85 and 5.10 <= iso["end"] <= 6.20,
      iso)

# 4. Test sub-clip rendering (/api/subclip): stereo preservation, exact duration, click-free micro-fades & varispeed pitch
sub0 = api("api/subclip", {"i": 0, "start": 4.70, "end": 5.70, "semitones": 0})
sub0_pcm, sub0_sr = sf.read(sub0["path"], dtype="float32", always_2d=True)
# Verify stereo preserved (L != R), 48kHz, 1.00s, and cosine micro-fades zero out first/last sample
stereo_distinct = sub0_pcm.shape[1] == 2 and float(np.abs(sub0_pcm[:, 0] - sub0_pcm[:, 1]).max()) > 0.05
fade_clean = float(np.abs(sub0_pcm[0]).max()) < 1e-3 and float(np.abs(sub0_pcm[-1]).max()) < 1e-3
peak_strong = float(np.abs(sub0_pcm).max()) > 0.5
check("sub-clip trim preserves stereo 48kHz 24-bit audio, exact 1.00s length, and click-free micro-fades",
      sub0.get("ok") and sub0_sr == 48000 and abs(sub0["dur"] - 1.0) <= 0.02
      and stereo_distinct and fade_clean and peak_strong,
      {"dur": sub0.get("dur"), "sr": sub0_sr, "ch": sub0_pcm.shape[1], "fade_clean": fade_clean})

sub_lo = api("api/subclip", {"i": 0, "start": 4.70, "end": 5.70, "semitones": -12})
sub_hi = api("api/subclip", {"i": 0, "start": 4.70, "end": 5.70, "semitones": 12})
check("varispeed pitch rendering shifts -12st to 2.00s and +12st to 0.50s cleanly",
      sub_lo.get("ok") and abs(sub_lo["dur"] - 2.0) <= 0.03
      and sub_hi.get("ok") and abs(sub_hi["dur"] - 0.5) <= 0.03,
      {"minus_12st_dur": sub_lo.get("dur"), "plus_12st_dur": sub_hi.get("dur")})

# 5. Test Pinned Project SFX folder guardrails & pinning
bad_pin = api("api/editor", {"action": "set", "project_sfx_dir": os.path.join(LIB, "Weapons")})
check("Project SFX pin refuses folders inside the user's sound library vault",
      not bad_pin.get("ok") and "sound library" in (bad_pin.get("error") or ""),
      bad_pin)

pin_ok = api("api/editor", {"action": "set", "project_sfx_dir": PROJ_SFX, "nle_target": "premiere"})
ed_state = api("api/status").get("editor") or {}
check("pinning episode SFX folder updates live editor status",
      pin_ok.get("ok") and ed_state.get("project_pinned") is True
      and ed_state.get("project_online") is True and ed_state.get("project_sfx_name") == "SFX",
      ed_state)

# 6. Test 1-Click NLE Drop (/api/nle_drop): full file copy deduplication + trimmed/pitched sub-clip drop into Project SFX
drop_full_1 = api("api/nle_drop", {"i": 0})
drop_full_2 = api("api/nle_drop", {"i": 0})
check("1-click NLE drop copies WAV into pinned Project SFX folder and deduplicates repeat drops",
      drop_full_1.get("ok") and drop_full_1.get("project_pinned") is True
      and drop_full_1["path"].startswith(PROJ_SFX + os.sep)
      and os.path.isfile(drop_full_1["path"])
      and drop_full_1["path"] == drop_full_2["path"],
      drop_full_1)

drop_sub = api("api/nle_drop", {"i": 0, "start": 4.70, "end": 5.70, "semitones": -3})
check("1-click NLE drop on trimmed & pitched selection writes clean sub-clip directly into Project SFX folder",
      drop_sub.get("ok") and drop_sub["path"].startswith(PROJ_SFX + os.sep)
      and "4.70-5.70s_-3st.wav" in os.path.basename(drop_sub["path"])
      and os.path.isfile(drop_sub["path"]),
      drop_sub)

# 7. Test Starred Pulls 1-click export directly to pinned Project SFX folder
api("api/pulls", {"action": "toggle", "i": 0, "on": True})
pull_exp = api("api/pulls", {"action": "export", "use_project": True, "reveal": False})
check("starred pulls export directly to pinned Project SFX folder in 1 click",
      pull_exp.get("ok") and pull_exp.get("dest") == PROJ_SFX,
      pull_exp)

# 8. Verify original library file was NEVER modified, moved, or touched
after_stat = (os.path.getsize(MULTI_WAV), int(os.stat(MULTI_WAV).st_mtime_ns))
lib_wavs = [fn for _, _, fns in os.walk(LIB) for fn in fns if fn.endswith(".wav")]
check("original sound library file remains 100% untouched (identical size, mtime, and file count)",
      orig_stat == after_stat and lib_wavs == ["Multi Sword Clash Pack 01.wav"],
      {"orig": orig_stat, "after": after_stat, "files": lib_wavs})

srv_proc.terminate()
srv_proc.wait()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
