"""Search FX: listening fixes. Decoding on a Mac (afconvert) with three listening threads, ADPCM WAVs,
windows that land in digital silence, and silence never stored as listening data."""
import os as _os, sys as _sys, tempfile as _tempfile
_HERE = _os.path.dirname(_os.path.abspath(__file__))
REPO = _os.path.dirname(_HERE)                                   # the "Search FX" folder
SRC_ENGINE = _os.path.join(REPO, "engine")
MODELS = _os.path.join(_HERE, "fixtures", "models")
CONFIG = _os.path.join(REPO, "drive", "config.json")
_WORK = _tempfile.mkdtemp(prefix="sfx-%s-" % _os.path.basename(__file__)[:-3])

import subprocess, time, json, os, sys, shutil, struct, types, threading, re
import numpy as np, soundfile as sf

BASE = _WORK; ROOT = BASE + "/StudioDrive/Sound Effects"; APP = ROOT + "/_SFX Search"; ENG = APP + "/engine"
FFMPEG = shutil.which("ffmpeg")
shutil.rmtree(BASE, ignore_errors=True)
os.makedirs(BASE)
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, extra if extra != "" else "")


def pcm16(p, x, sr):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    sf.write(p, x.astype(np.float32), sr, subtype="PCM_16")


def tone(f, dur, sr, amp=0.3):
    return amp * np.sin(2 * np.pi * f * np.arange(int(sr * dur)) / sr)


def m4a(p, f, dur):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=%d:duration=%s:sample_rate=44100" % (f, dur),
                    "-c:a", "aac", "-b:a", "96k", p], check=True)


def dominant(x, sr):
    n = min(len(x), sr * 2)
    return float(np.argmax(np.abs(np.fft.rfft(x[:n])))) * sr / n if n else 0


def run(*args, env=None):
    e = dict(os.environ, **(env or {})); e.pop("SFX_LIBRARY", None)
    return subprocess.run([sys.executable] + list(args), cwd=ENG, capture_output=True, text=True, env=e)


# ============================================== unit: decoding on a Mac with three listening threads
sys.path.insert(0, SRC_ENGINE)
import sfxlib as L

FAKEBIN = BASE + "/bin"; os.makedirs(FAKEBIN)
open(FAKEBIN + "/afconvert", "w").write('#!/bin/sh\n# afconvert -f WAVE -d LEI16 in out (fake: ffmpeg, slow on purpose)\n'
                                       'sleep 0.4\nexec %s -v error -y -nostdin -i "$5" -c:a pcm_s16le "$6"\n' % FFMPEG)
os.chmod(FAKEBIN + "/afconvert", 0o755)
os.environ["PATH"] = FAKEBIN + os.pathsep + os.environ["PATH"]
freqs = [300, 520, 760, 980, 1240, 1500]
files = []
for k, f in enumerate(freqs):
    p = BASE + "/m4a/BSO %02d.m4a" % k
    m4a(p, f, 6)
    files.append((p, f))


def mac_like(mod):
    real_which = shutil.which
    mod.sys = types.SimpleNamespace(platform="darwin")
    mod.shutil = types.SimpleNamespace(which=lambda n: None if n == "ffmpeg" else real_which(n, path=FAKEBIN + os.pathsep + os.environ["PATH"]),
                                       rmtree=shutil.rmtree)


def decode_all(mod, fn):
    got = {}
    def work(p, f):
        try:
            x, sr = fn(p)
            got[p] = (round(dominant(x, sr)), len(x) / float(sr))
        except Exception as e:
            got[p] = ("error", str(e)[:60])
    ths = [threading.Thread(target=work, args=pf) for pf in files]
    [t.start() for t in ths]; [t.join() for t in ths]
    return got


mac_like(L)
got = decode_all(L, L._decode_full)
good = all(isinstance(got[p][0], int) and abs(got[p][0] - f) < 15 and got[p][1] > 5.5 for p, f in files)
check("six m4a decoded at once through afconvert: each gets its own sound", good, got)
left = [n for n in os.listdir("/tmp") if n.startswith("sfx-decode-")]
check("no temp files left behind", not left, left)

# ============================================== unit: ADPCM and other WAV encodings go through the decoder
adp = BASE + "/adpcm shot.wav"
sf.write(adp, tone(700, 1.5, 22050).astype(np.float32), 22050, subtype="IMA_ADPCM")
rec, _ = L.probe_audio(adp)
check("ADPCM WAV: true length from the header, not 0s", abs(rec["dur"] - 1.5) < 0.05, rec["dur"])
check("ADPCM WAV: routed to the decoder", L._needs_decoder(rec))
x = L.read_window(dict(rec), adp, 0.0, 1.5)
check("ADPCM WAV: decodes to its tone", abs(dominant(x, 22050) - 700) < 15 and len(x) > 30000, (round(dominant(x, 22050)), len(x)))
pcm = BASE + "/plain.wav"; pcm16(pcm, tone(440, 1.0, 48000), 48000)
check("plain 16-bit WAV keeps our own fast reader", not L._needs_decoder(L.probe_audio(pcm)[0]))

# ============================================== unit: windows move onto the sound
sr = 48000
sparse = np.zeros(sr * 120, np.float32)
sparse[60 * sr:72 * sr] = tone(440, 12, sr)
sparse[105 * sr:109 * sr] = (np.random.RandomState(1).randn(4 * sr) * 0.2)
sp = BASE + "/pass by sparse.wav"; pcm16(sp, sparse, sr)
rec = L.probe_audio(sp)[0]
planned = L.plan_windows(rec["dur"])
plan, xs = L.listen_windows(dict(rec), sp)
quiet_before = [round(s) for (s, d) in planned if np.max(np.abs(sparse[int(s * sr):int((s + d) * sr)])) < L.QUIET_PEAK]
check("planned windows of a sparse pass-by land in silence (the old problem)", len(quiet_before) == 3, quiet_before)
check("listening windows moved onto the sound", all(np.max(np.abs(x)) > L.QUIET_PEAK for x in xs) and len(xs) >= 2,
      [(round(s, 1), round(float(np.max(np.abs(x))), 3)) for (s, d), x in zip(plan, xs)])
check("... covering both events (the tone at 60-72s and the burst at 105-109s)",
      any(52 <= s <= 72 for s, d in plan) and any(97 <= s <= 109 for s, d in plan), [round(s, 1) for s, d in plan])
steady = BASE + "/steady.wav"; pcm16(steady, tone(220, 60, 16000), 16000)
rec = L.probe_audio(steady)[0]
check("a file with sound everywhere keeps the planned windows", L.listen_windows(dict(rec), steady)[0] == L.plan_windows(rec["dur"]))
dead = BASE + "/dead.wav"; pcm16(dead, np.zeros(16000 * 60), 16000)
rec = L.probe_audio(dead)[0]
plan, xs = L.listen_windows(dict(rec), dead)
check("a silent file: nothing to move to", plan == L.plan_windows(rec["dur"]) and all(np.max(np.abs(x)) == 0 for x in xs))

# ============================================== end to end: build the index with the test model
os.makedirs(APP); shutil.copytree(SRC_ENGINE, ENG, ignore=shutil.ignore_patterns("__pycache__"))
shutil.copytree(MODELS, APP + "/models")
pcm16(ROOT + "/SFX/Vehicles/tone.wav", tone(500, 2, 48000), 48000)
pcm16(ROOT + "/SFX/Vehicles/pass by sparse.wav", sparse[:, None].repeat(1, 1)[:, 0], 48000)
pcm16(ROOT + "/SFX/Vehicles/silent.wav", np.zeros(48000 * 5), 48000)
pcm16(ROOT + "/SFX/Vehicles/tone two.wav", tone(1800, 3, 48000), 48000)
os.makedirs(ROOT + "/SFX/Guns"); shutil.copy(adp, ROOT + "/SFX/Guns/SteyrSSG Shot.wav")
os.makedirs(ROOT + "/MUSIC/Matrix"); shutil.copy(files[0][0], ROOT + "/MUSIC/Matrix/01 BSO - Rock Is Dead.m4a")
r = run("build_index.py", "sync", env={"SFX_HOST": "EditMac1"})
check("sync runs", r.returncode == 0, (r.stdout + r.stderr)[-600:] if r.returncode else "")
check("the model's picture of silence is saved next to the model", os.path.exists(APP + "/models/clap/silence.npy"))
probe = """import sfxlib as L, json, numpy as np
ix = L.Index()
by = {r['rel']: i for i, r in enumerate(ix.recs)}
ch = L.find_changes(ix)
fps = {r['rel']: r.get('fp') for r in ix.recs}
meas = {}
for row in L.read_jsonl(L.os.path.join(L.index_dir(), 'hosts', 'EditMac1', 'work', 'measures.jsonl')):
    meas[row['fp']] = row
print(json.dumps({'has': {rel: bool(ix.has_audio[i]) for rel, i in by.items()}, 'unl': ch['unlistened'],
  'dur': {rel: ix.recs[i].get('dur') for rel, i in by.items()}, 'pk': {rel: ix.recs[i].get('peak_db') for rel, i in by.items()},
  'meas': {rel: meas.get(fp) for rel, fp in fps.items()}, 'fps': fps}))"""
d = json.loads(run("-c", probe).stdout.strip().splitlines()[-1])
has, meas = d["has"], d["meas"]
check("silence is never stored as listening data", has["SFX/Vehicles/silent.wav"] is False, has)
check("... it's recorded as heard-nothing for this listening version", meas["SFX/Vehicles/silent.wav"].get("error", "").startswith("Silent")
      and meas["SFX/Vehicles/silent.wav"].get("lv") == L.LISTEN_VERSION, meas["SFX/Vehicles/silent.wav"])
check("... and it doesn't count as waiting to be listened to (no endless updates)", d["unl"] == 0, d["unl"])
check("the sparse pass-by was listened to on its sound (first window not silent)", has["SFX/Vehicles/pass by sparse.wav"] and (d["pk"]["SFX/Vehicles/pass by sparse.wav"] or -999) > -40,
      d["pk"]["SFX/Vehicles/pass by sparse.wav"])
check("the ADPCM shot has listening data and its real length", has["SFX/Guns/SteyrSSG Shot.wav"] and abs((d["dur"]["SFX/Guns/SteyrSSG Shot.wav"] or 0) - 1.5) < 0.05,
      (has["SFX/Guns/SteyrSSG Shot.wav"], d["dur"]["SFX/Guns/SteyrSSG Shot.wav"]))
check("the m4a track has listening data", has["MUSIC/Matrix/01 BSO - Rock Is Dead.m4a"], meas["MUSIC/Matrix/01 BSO - Rock Is Dead.m4a"])
r = run("build_index.py", "sync", env={"SFX_HOST": "EditMac1"})
m = re.search(r"audio: (\d+) unique sounds to analyse", r.stdout + r.stderr)
check("next update doesn't retry the silent file", (m is None) or m.group(1) == "0", m.group(0) if m else "(no listening stage)")

# ---- data from the old code: a sound stored as silence gets one more listen, then is fine
fp = d["fps"]["SFX/Vehicles/tone.wav"]
out = run("-c", """import sfxlib as L, numpy as np, os, json
h = os.path.join(L.index_dir(), 'hosts', 'EditMac1'); w = os.path.join(h, 'work')
s = L.silence_vector()
for fn in sorted(os.listdir(w)):  # as if the old code had heard silence: every stored listen of it is silence
    if fn.startswith('audio-') and fn.endswith('.npz'):
        with np.load(os.path.join(w, fn)) as z:
            ks, E = list(z['keys']), z['emb'].copy()
        if {fp!r} in ks:
            E[ks.index({fp!r})] = s.astype(E.dtype)
            np.savez(os.path.join(w, 'tmp.npz'), keys=np.array(ks), emb=E); os.replace(os.path.join(w, 'tmp.npz'), os.path.join(w, fn))
k = L.read_json(os.path.join(h, 'audio_keys.json')); m = L.load_matrix(os.path.join(h, 'audio.npy')).copy()
m[k.index({fp!r})] = s.astype(m.dtype); np.save(os.path.join(h, 'audio.npy'), m)
ix = L.Index(); i = [j for j, r in enumerate(ix.recs) if r['fp'] == {fp!r}][0]
print(json.dumps({{'has': bool(ix.has_audio[i]), 'unl': L.find_changes(ix)['unlistened']}}))""".format(fp=fp)).stdout.strip().splitlines()[-1]
d2 = json.loads(out)
check("old silence for a real sound: not used, and the sound waits for a listen", d2 == {"has": False, "unl": 1}, d2)
r = run("build_index.py", "sync", env={"SFX_HOST": "EditMac1"})
m = re.search(r"audio: (\d+) unique sounds to analyse", r.stdout + r.stderr)
check("... the next update listens to it again", m and m.group(1) == "1", m.group(0) if m else (r.stdout + r.stderr)[-300:])
d3 = json.loads(run("-c", probe).stdout.strip().splitlines()[-1])
check("... and then it has real listening data, nothing waiting", d3["has"]["SFX/Vehicles/tone.wav"] and d3["unl"] == 0, (d3["has"]["SFX/Vehicles/tone.wav"], d3["unl"]))
r = run("build_index.py", "sync", env={"SFX_HOST": "EditMac1"})
m = re.search(r"audio: (\d+) unique sounds to analyse", r.stdout + r.stderr)
check("... and stays fixed (no repeat listening)", (m is None) or m.group(1) == "0", m.group(0) if m else "")

# ---- failures under older code get one more try; failures under this code don't
out = run("-c", """import sfxlib as L, os, json
w = os.path.join(L.index_dir(), 'hosts', 'EditMac1', 'work', 'measures.jsonl')
with open(w, 'a') as f:
    f.write(json.dumps({'fp': 'old-fail', 'error': 'DamagedFile: x'}) + '\\n')
    f.write(json.dumps({'fp': 'new-fail', 'error': 'DamagedFile: x', 'lv': L.LISTEN_VERSION}) + '\\n')
    f.write(json.dumps({'fp': 'io-fail', 'error': 'OSError: drive gone'}) + '\\n')
fl = L.failed_listens()
print(json.dumps(sorted(x for x in fl if x.endswith('-fail'))))""").stdout.strip().splitlines()[-1]
check("only failures under this listening version are final", json.loads(out) == ["new-fail"], out)

print("ALL PASS" if ok else "SOME FAILED")
