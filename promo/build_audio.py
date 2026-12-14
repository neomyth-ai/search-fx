#!/usr/bin/env python3
"""Build the 43.500s 48 kHz 24-bit stereo audio master for the Search FX v1.1.0 Launch Film.

- 6-act beat-sculpted music score at 107.0 BPM using 22 ms pre-downbeat equal-power crossfades.
- Tactile UI, audition, and motion foley pulled via Search FX, with gentle pocket ducking on dense cues.
- Two-pass EBU R128 loudness mastering to -16.0 LUFS integrated and <= -1.0 dBTP true peak.
"""
import json
import math
import os
import re
import subprocess
import tempfile
import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
SFX = os.path.join(HERE, "sfx_used")
OUT_WAV = os.path.join(HERE, "audio_master.wav")
SR = 48000
DUR = 43.500
N = int(round(DUR * SR))


def load_stereo_48k(path):
    """Decode any WAV/MP3 to float64 stereo at 48 kHz using ffmpeg."""
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", path, "-ar", str(SR), "-ac", "2", "-c:a", "pcm_f32le", tmp.name],
            check=True,
        )
        x, _ = sf.read(tmp.name, dtype="float64", always_2d=True)
        return x
    finally:
        if os.path.exists(tmp.name):
            os.remove(tmp.name)


def fade_env(x, fade_in_s=0.005, fade_out_s=0.025):
    y = x.copy()
    fi = min(len(y), int(round(fade_in_s * SR)))
    fo = min(len(y), int(round(fade_out_s * SR)))
    if fi > 1:
        w = np.sin(np.linspace(0, math.pi / 2, fi)) ** 2
        y[:fi] *= w[:, None]
    if fo > 1:
        w = np.cos(np.linspace(0, math.pi / 2, fo)) ** 2
        y[-fo:] *= w[:, None]
    return y


def slice_s(x, t0, t1, fi=0.004, fo=0.020):
    s0 = max(0, int(round(t0 * SR)))
    s1 = min(len(x), int(round(t1 * SR)))
    if s1 <= s0:
        return np.zeros((0, 2), dtype=np.float64)
    return fade_env(x[s0:s1], fi, fo)


def join_equal_power(segs, xfade_s=0.022):
    """Join segments with a 22 ms equal-power crossfade."""
    xf = int(round(xfade_s * SR))
    out = segs[0].copy()
    for nxt in segs[1:]:
        if len(out) < xf or len(nxt) < xf:
            out = np.vstack([out, nxt])
            continue
        theta = np.linspace(0.0, math.pi / 2.0, xf)
        w_out = (np.cos(theta) ** 2)[:, None]
        w_in = (np.sin(theta) ** 2)[:, None]
        overlap = out[-xf:] * w_out + nxt[:xf] * w_in
        out = np.vstack([out[:-xf], overlap, nxt[xf:]])
    return out


def place(bus, clip, t_s, gain_db=0.0, pan=0.0):
    if len(clip) == 0:
        return
    g = 10.0 ** (gain_db / 20.0)
    gl = g * math.sqrt(max(0.0, min(1.0, 0.5 * (1.0 - pan))) * 2.0) if pan != 0 else g
    gr = g * math.sqrt(max(0.0, min(1.0, 0.5 * (1.0 + pan))) * 2.0) if pan != 0 else g
    s0 = int(round(t_s * SR))
    if s0 >= len(bus):
        return
    if s0 < 0:
        clip = clip[-s0:]
        s0 = 0
    n = min(len(clip), len(bus) - s0)
    if n <= 0:
        return
    bus[s0:s0 + n, 0] += clip[:n, 0] * gl
    bus[s0:s0 + n, 1] += clip[:n, 1] * gr


def duck_window(env, t0, t1, depth_db=-2.5, attack_s=0.06, release_s=0.14):
    s0 = max(0, int(round(t0 * SR)))
    s1 = min(len(env), int(round(t1 * SR)))
    if s1 <= s0:
        return
    target = 10.0 ** (depth_db / 20.0)
    att = max(1, int(round(attack_s * SR)))
    rel = max(1, int(round(release_s * SR)))
    w = np.ones(len(env), dtype=np.float64)
    w[s0:s1] = target
    a0 = max(0, s0 - att)
    if s0 > a0:
        w[a0:s0] = np.linspace(1.0, target, s0 - a0)
    r1 = min(len(env), s1 + rel)
    if r1 > s1:
        w[s1:r1] = np.linspace(target, 1.0, r1 - s1)
    np.minimum(env, w, out=env)


def measure_ebur128(wav_path):
    r = subprocess.run(
        ["ffmpeg", "-nostats", "-i", wav_path, "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    txt = r.stderr
    m_i = re.findall(r"I:\s*([-\d.]+)\s*LUFS", txt)
    m_tp = re.findall(r"Peak:\s*([-\d.]+)\s*dBFS", txt)
    return float(m_i[-1]), float(m_tp[-1])


def main():
    mus = load_stereo_48k(os.path.join(SFX, "music_107bpm.mp3"))
    XF = 0.022  # 22 ms pre-downbeat equal-power splice offset

    # 6 musical acts cut 22 ms before each target downbeat so downbeat transients hit cleanly:
    # 1. Act 1 (0.000 -> 4.385s): Atmospheric Hook Intro (src 0.000 -> 4.385)
    s_act1 = mus[0:int(round((4.385 + XF) * SR))].copy()
    s_act1 = fade_env(s_act1, 0.015, 0.001)

    # 2. Act 2a (4.385 -> 11.115s, 6.730s): Drop 1 Groove (src 9.015 - XF -> 15.745 + XF)
    s_act2a = mus[int(round((9.015 - XF) * SR)):int(round((15.745 + XF) * SR))].copy()

    # 3. Act 2b (11.115 -> 13.365s, 2.250s): Pre-Chorus Breath-Silence Coil (src 20.225 - XF -> 22.475 + XF)
    s_act2b = mus[int(round((20.225 - XF) * SR)):int(round((22.475 + XF) * SR))].copy()
    # Sculpt a genuine pre-drop breath-silence dip in the final 0.52s before the Big Chorus Drop!
    coil_n = int(round(0.54 * SR))
    if len(s_act2b) > coil_n:
        coil_curve = np.linspace(1.0, 0.16, coil_n) ** 1.5
        s_act2b[-coil_n:] *= coil_curve[:, None]

    # 4. Act 3 (13.365 -> 22.345s, 8.980s): Big Anthemic Chorus Drop (src 29.205 - XF -> 38.185 + XF)
    s_act3 = mus[int(round((29.205 - XF) * SR)):int(round((38.185 + XF) * SR))].copy()

    # 5. Act 4 (22.345 -> 29.085s, 6.740s): Whisper Breakdown (src 56.115 - XF -> 62.855 + XF)
    s_act4 = mus[int(round((56.115 - XF) * SR)):int(round((62.855 + XF) * SR))].copy() * (10 ** (-1.5 / 20.0))

    # 6. Act 5 (29.085 -> 38.045s, 8.960s): Final Climax Drop (src 65.095 - XF -> 74.055 + XF)
    s_act5 = mus[int(round((65.095 - XF) * SR)):int(round((74.055 + XF) * SR))].copy() * (10 ** (0.8 / 20.0))

    # 7. Act 6 (38.045 -> 43.500s, 5.455s): End-Slate Cadence + Hard-Stop Button Hit (src 96.485 - XF -> end)
    s_act6 = mus[int(round((96.485 - XF) * SR)):].copy()

    music_bed = join_equal_power([s_act1, s_act2a, s_act2b, s_act3, s_act4, s_act5, s_act6], xfade_s=XF)
    if len(music_bed) < N:
        music_bed = np.vstack([music_bed, np.zeros((N - len(music_bed), 2), dtype=np.float64)])
    else:
        music_bed = music_bed[:N]
    # Clean 0.40s tail fade at the very end of the natural reverb tail (43.10 -> 43.50s)
    tail_fo = int(round(0.40 * SR))
    music_bed[-tail_fo:] *= (np.cos(np.linspace(0, math.pi / 2, tail_fo)) ** 2)[:, None]

    # Subtle pocket ducking during typing coil, real wooden-door audition, and timeline drop confirmation
    duck = np.ones(N, dtype=np.float64)
    duck_window(duck, 11.40, 13.30, depth_db=-2.4)   # search query keystroke burst
    duck_window(duck, 17.85, 20.65, depth_db=-4.2)   # live wooden-door creak waveform audition!
    duck_window(duck, 35.15, 36.10, depth_db=-2.2)   # drag-to-timeline drop confirmation chime
    music_bed *= duck[:, None]

    # Load foley clips
    ui_click = slice_s(load_stereo_48k(os.path.join(SFX, "ui_click.wav")), 0.0, 0.35, 0.002, 0.04)
    ui_pop = slice_s(load_stereo_48k(os.path.join(SFX, "ui_pop.wav")), 0.0, 0.45, 0.002, 0.04)
    ui_tick = slice_s(load_stereo_48k(os.path.join(SFX, "ui_tick.wav")), 0.0, 0.28, 0.002, 0.03)
    key_space = slice_s(load_stereo_48k(os.path.join(SFX, "key_space.wav")), 0.0, 0.45, 0.002, 0.05)
    typing = slice_s(load_stereo_48k(os.path.join(SFX, "typing_burst.wav")), 0.8, 2.35, 0.015, 0.06)
    paper = slice_s(load_stereo_48k(os.path.join(SFX, "paper_slap.mp3")), 0.0, 0.42, 0.002, 0.05)
    whoosh = slice_s(load_stereo_48k(os.path.join(SFX, "whoosh_smooth.wav")), 0.0, 1.15, 0.01, 0.12)
    sub = slice_s(load_stereo_48k(os.path.join(SFX, "sub_drop.wav")), 0.0, 2.60, 0.005, 0.35)
    riser = slice_s(load_stereo_48k(os.path.join(SFX, "riser_build.mp3")), 4.60, 8.08, 0.25, 0.04)
    chime = slice_s(load_stereo_48k(os.path.join(SFX, "chime_confirm.wav")), 0.0, 0.88, 0.004, 0.10)
    door_creak = slice_s(load_stereo_48k(os.path.join(SFX, "demo_door_creak.wav")), 0.25, 2.85, 0.02, 0.22)

    sfx_bus = np.zeros((N, 2), dtype=np.float64)

    # --- ACT 1: WHAT IT IS (0.000 - 4.385s) ---
    place(sfx_bus, sub, 0.035, gain_db=-10.5)
    place(sfx_bus, chime, 0.060, gain_db=-11.0)
    place(sfx_bus, ui_tick, 1.025, gain_db=-10.0)
    place(sfx_bus, paper, 2.145, gain_db=-8.5)
    place(sfx_bus, ui_pop, 3.265, gain_db=-9.5)

    # --- ACT 2: WHY YOU NEED IT (4.385 - 13.365s) ---
    place(sfx_bus, whoosh, 4.240, gain_db=-9.0)
    place(sfx_bus, paper, 4.385, gain_db=-8.5)
    for idx, bt in enumerate((4.945, 5.505, 6.065, 6.625)):
        place(sfx_bus, ui_tick, bt, gain_db=-9.5, pan=-0.25 + 0.12 * idx)
    place(sfx_bus, whoosh, 8.720, gain_db=-10.5, pan=0.15)
    place(sfx_bus, chime, 8.865, gain_db=-9.5, pan=0.15)
    for bt in (9.425, 9.985, 10.545):
        place(sfx_bus, ui_pop, bt, gain_db=-10.0)
    # Pre-Chorus Breath-Silence Coil: typing "old wooden door creak in a stone hall"
    place(sfx_bus, ui_click, 11.150, gain_db=-9.5)
    place(sfx_bus, typing, 11.420, gain_db=-7.0)
    place(sfx_bus, key_space, 12.980, gain_db=-7.5)

    # --- ACT 3: BIG CHORUS DROP — SEARCH BY EAR & LIVE WAVEFORM AUDITION (13.365 - 22.345s) ---
    place(sfx_bus, sub, 13.365, gain_db=-7.5)
    place(sfx_bus, paper, 13.365, gain_db=-8.0)
    for bt in (13.925, 14.485, 15.045, 15.605):
        place(sfx_bus, ui_pop, bt, gain_db=-9.5)
    # 17.855s: Click Play on row #1 -> hear the actual wooden door creak while waveform plays!
    place(sfx_bus, ui_click, 17.855, gain_db=-8.0)
    place(sfx_bus, door_creak, 17.930, gain_db=-3.5)

    # --- ACT 4: BREAKDOWN & RISER — MUSIC SWITCH, FILTERS & MORE LIKE THIS (22.345 - 29.085s) ---
    place(sfx_bus, whoosh, 22.200, gain_db=-9.5)
    place(sfx_bus, ui_click, 22.345, gain_db=-8.5)
    place(sfx_bus, ui_pop, 24.585, gain_db=-9.5)
    place(sfx_bus, ui_pop, 25.145, gain_db=-10.0)
    place(sfx_bus, ui_click, 26.825, gain_db=-8.5)
    place(sfx_bus, riser, 25.605, gain_db=-7.5)

    # --- ACT 5: FINAL CLIMAX DROP — STARRED PULLS ★ & DRAG STRAIGHT TO TIMELINE (29.085 - 38.045s) ---
    place(sfx_bus, sub, 29.085, gain_db=-7.5)
    place(sfx_bus, paper, 29.085, gain_db=-8.0)
    for bt in (29.645, 30.205, 30.765):
        place(sfx_bus, ui_pop, bt, gain_db=-8.5)
    place(sfx_bus, chime, 31.325, gain_db=-10.0)
    # 33.565s: Grab ⤢ Drag -> sweep across -> drop onto Premiere/Resolve Track A3 at 35.245s!
    place(sfx_bus, ui_click, 33.565, gain_db=-8.0, pan=-0.3)
    place(sfx_bus, whoosh, 33.850, gain_db=-9.0)
    place(sfx_bus, paper, 35.245, gain_db=-7.5, pan=0.25)
    place(sfx_bus, chime, 35.265, gain_db=-8.0, pan=0.25)

    # --- ACT 6: END SLATE (38.045s) & HARD-STOP BUTTON HIT (40.215s) -> 43.500s ---
    place(sfx_bus, whoosh, 37.900, gain_db=-9.0)
    place(sfx_bus, paper, 38.045, gain_db=-8.5)
    place(sfx_bus, ui_pop, 39.125, gain_db=-10.0)
    # 40.215s: Track's natural Bar-44 Hard-Stop Button Hit!
    place(sfx_bus, sub, 40.215, gain_db=-7.0)
    place(sfx_bus, chime, 40.225, gain_db=-8.5)

    mix = music_bed * (10.0 ** (-2.0 / 20.0)) + sfx_bus
    pre_wav = os.path.join(HERE, "_pre_master.wav")
    sf.write(pre_wav, mix, SR, subtype="PCM_24")

    # Pass 1: measure integrated LUFS, then apply exact gain + true-peak brickwall limiter (-1.2 dBTP)
    i_lufs, _ = measure_ebur128(pre_wav)
    gain_db = -16.0 - i_lufs
    mid_wav = os.path.join(HERE, "_mid_master.wav")
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", pre_wav,
            "-af", f"volume={gain_db:.3f}dB,alimiter=limit=-1.2dB:level=false:attack=3:release=50",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s24le", mid_wav,
        ],
        check=True,
    )
    i_lufs2, tp2 = measure_ebur128(mid_wav)
    trim_db = -16.0 - i_lufs2
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", mid_wav,
            "-af", f"volume={trim_db:.3f}dB,alimiter=limit=-1.2dB:level=false:attack=3:release=50",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s24le", OUT_WAV,
        ],
        check=True,
    )
    for tmpf in (pre_wav, mid_wav):
        if os.path.exists(tmpf):
            os.remove(tmpf)
    final_i, final_tp = measure_ebur128(OUT_WAV)
    print(json.dumps({"out": OUT_WAV, "duration_s": DUR, "integrated_lufs": final_i, "true_peak_dbtp": final_tp}, indent=2))


if __name__ == "__main__":
    main()
