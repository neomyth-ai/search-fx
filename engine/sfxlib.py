#!/usr/bin/env python3
"""Search FX by NeoMyth.AI: core library.

Shared by the indexer (build_index.py), the command line (sfx.py), the local
server (server.py) and the Mac app (app/main.py). Runs on Python 3.8+ with the standard library alone;
numpy, onnxruntime and tokenizers switch on the listening layer (CLAP
audio-text embeddings) when they are installed.

Layout. The tool lives in a folder called _SFX Search, normally next to the sounds:

    Sound Effects/                 <- library (everything here is indexed) ...
      _SFX Search/                 <- this tool
        engine/                    <- code
        models/clap/               <- CLAP model (ONNX + tokenizer)
        index/base/                <- the shared index
        index/hosts/<machine>/     <- changes written by each machine
        reports/                   <- label check, tracklist audit, damaged files
        library.json               <- ... unless a folder was chosen in the app
      SFX Library/                 <- ... or a folder beside it that matches the index

The library folder is resolved by resolve_library(): SFX_LIBRARY, then the
folder chosen in the app, then the folder the index recognises, then the
folder that holds _SFX Search. Paths in the index are relative to it, so the
whole thing can move between drives and Macs.

The Mac app (app/main.py) runs the same engine with environment variables in
place of that layout: SFX_LIBRARY (one location's folder), SFX_INDEX (its
index), SFX_MODELS (the listening model), SFX_REPORTS. It searches several
locations at once by giving Index a list of sources; see appdata.py.
"""

import array
import bisect
import csv
import gc
import hashlib
import html
import importlib.util
import io
import json
import math
import os
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
import xml.etree.ElementTree as ET

try:
    import numpy as np
except Exception:  # keyword search still works without numpy
    np = None

APP_DIRNAME = "_SFX Search"
PCM_EXT = {".wav", ".wave", ".bwf", ".aif", ".aiff", ".aifc"}
COMPRESSED_EXT = {".mp3", ".flac", ".ogg", ".oga", ".m4a", ".aac", ".caf"}
AUDIO_EXT = PCM_EXT | COMPRESSED_EXT
MIME = {"wav": "audio/wav", "wave": "audio/wav", "bwf": "audio/wav", "aif": "audio/aiff", "aiff": "audio/aiff",
        "aifc": "audio/aiff", "mp3": "audio/mpeg", "flac": "audio/flac", "ogg": "audio/ogg", "oga": "audio/ogg",
        "m4a": "audio/mp4", "aac": "audio/aac", "caf": "audio/x-caf"}
DOC_EXT = {".csv", ".xls", ".xlsx", ".pdf", ".txt"}
INDEX_VERSION = 1

# ------------------------------------------------------------------ Cross-platform process, EcoQoS & media helpers
WIN_NO_WINDOW = 0x08000000
WIN_BELOW_NORMAL = 0x00004000
WIN_DETACHED = 0x00000008
_MEDIA_TOOLS = {"ffmpeg": None, "ffprobe": None, "checked_ffmpeg": False, "checked_ffprobe": False}


def subproc_kw(background=False, detached=False, plat=None):
    """Subprocess kwargs that prevent console window flashes and apply low-priority EcoQoS on Windows."""
    if plat is None:
        if sys.platform != "win32" or os.name != "nt":
            return {}
    elif plat != "win32":
        return {}
    flags = WIN_NO_WINDOW
    if background:
        flags |= WIN_BELOW_NORMAL
    if detached:
        flags |= WIN_DETACHED
    return {"creationflags": flags}


def enable_background_qos():
    """Put the current worker process into low-priority Efficiency Mode (Windows 11 EcoQoS E-cores / BELOW_NORMAL)."""
    if sys.platform != "win32":
        return False
    ok = False
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        hproc = k32.GetCurrentProcess()
        if k32.SetPriorityClass(ctypes.c_void_p(hproc), WIN_BELOW_NORMAL):
            ok = True

        # Windows 10 1709+ / Windows 11 EcoQoS (ProcessPowerThrottling = 4, EXECUTION_SPEED = 0x1)
        class _POWER_THROTTLING_STATE(ctypes.Structure):
            _fields_ = [
                ("Version", ctypes.c_uint32),
                ("ControlMask", ctypes.c_uint32),
                ("StateMask", ctypes.c_uint32),
            ]

        state = _POWER_THROTTLING_STATE(1, 0x1, 0x1)
        if hasattr(k32, "SetProcessInformation"):
            if k32.SetProcessInformation(ctypes.c_void_p(hproc), 4, ctypes.byref(state), ctypes.sizeof(state)):
                ok = True
    except Exception:
        pass
    return ok


def reset_media_tool_cache():
    _MEDIA_TOOLS.update(ffmpeg=None, ffprobe=None, checked_ffmpeg=False, checked_ffprobe=False)


def find_ffmpeg():
    """Locate ffmpeg across env override, PATH, Homebrew/WinGet, bundled bin/, or bundled imageio_ffmpeg."""
    ov = (os.environ.get("SFX_FFMPEG") or "").strip()
    if ov and os.path.isfile(ov):
        return ov
    if _MEDIA_TOOLS["checked_ffmpeg"]:
        return _MEDIA_TOOLS["ffmpeg"]
    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    cands = []
    w = shutil.which("ffmpeg")
    if w:
        cands.append(w)
    here_root = app_dir()
    cands.extend([
        os.path.join(here_root, "bin", exe_name),
        os.path.join(os.path.dirname(here_root), "bin", exe_name),
    ])
    if sys.platform == "darwin":
        cands.extend(["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"])
    elif sys.platform == "win32":
        lad = os.environ.get("LOCALAPPDATA") or ""
        pf = os.environ.get("ProgramFiles") or r"C:\Program Files"
        if lad:
            cands.append(os.path.join(lad, "Microsoft", "WinGet", "Links", "ffmpeg.exe"))
        cands.extend([os.path.join(pf, "ffmpeg", "bin", "ffmpeg.exe"), r"C:\ffmpeg\bin\ffmpeg.exe"])
    found = next((c for c in cands if c and os.path.isfile(c)), None)
    if not found:
        try:
            import imageio_ffmpeg
            cand_iio = imageio_ffmpeg.get_ffmpeg_exe()
            if cand_iio and os.path.isfile(cand_iio):
                found = cand_iio
        except Exception:
            found = None
    _MEDIA_TOOLS["ffmpeg"] = found
    _MEDIA_TOOLS["checked_ffmpeg"] = True
    return found


def find_ffprobe():
    """Locate ffprobe across env override, PATH, Homebrew/WinGet, or next to find_ffmpeg()."""
    ov = (os.environ.get("SFX_FFPROBE") or "").strip()
    if ov and os.path.isfile(ov):
        return ov
    if _MEDIA_TOOLS["checked_ffprobe"]:
        return _MEDIA_TOOLS["ffprobe"]
    exe_name = "ffprobe.exe" if sys.platform == "win32" else "ffprobe"
    cands = []
    w = shutil.which("ffprobe")
    if w:
        cands.append(w)
    ff = find_ffmpeg()
    if ff:
        cands.append(os.path.join(os.path.dirname(ff), exe_name))
    if sys.platform == "darwin":
        cands.extend(["/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe"])
    elif sys.platform == "win32":
        lad = os.environ.get("LOCALAPPDATA") or ""
        pf = os.environ.get("ProgramFiles") or r"C:\Program Files"
        if lad:
            cands.append(os.path.join(lad, "Microsoft", "WinGet", "Links", "ffprobe.exe"))
        cands.extend([os.path.join(pf, "ffmpeg", "bin", "ffprobe.exe"), r"C:\ffmpeg\bin\ffprobe.exe"])
    found = next((c for c in cands if c and os.path.isfile(c)), None)
    _MEDIA_TOOLS["ffprobe"] = found
    _MEDIA_TOOLS["checked_ffprobe"] = True
    return found


def probe_media_via_ffmpeg(path):
    """Parse duration, video dimensions/fps, and audio sample_rate/channels using `ffmpeg -i` alone
    (works on clean Windows systems using bundled `imageio_ffmpeg` without needing a separate `ffprobe.exe`)."""
    ff = find_ffmpeg()
    if not ff or not os.path.isfile(path):
        return None
    try:
        r = subprocess.run(
            [ff, "-hide_banner", "-nostdin", "-i", path],
            capture_output=True, text=True, errors="replace", timeout=25,
            **subproc_kw(),
        )
        txt = (r.stderr or "") + "\n" + (r.stdout or "")
    except Exception:
        return None
    dur = 0.0
    md = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
    if md:
        dur = int(md.group(1)) * 3600.0 + int(md.group(2)) * 60.0 + float(md.group(3))
    has_video = False
    width, height, fps = 1920, 1080, 24.0
    for line in txt.splitlines():
        if "Stream #" in line and "Video:" in line:
            has_video = True
            msz = re.search(r"(?<![0-9x])(\d{2,5})x(\d{2,5})(?![0-9x])", line)
            if msz:
                width, height = int(msz.group(1)), int(msz.group(2))
            mfps = re.search(r"(\d+(?:\.\d+)?)\s*fps", line) or re.search(r"(\d+(?:\.\d+)?)\s*tbr", line)
            if mfps:
                fv = float(mfps.group(1))
                if 1.0 < fv <= 240.0:
                    fps = fv
            break
    has_audio = False
    sr, ch = None, None
    for line in txt.splitlines():
        if "Stream #" in line and "Audio:" in line:
            has_audio = True
            msr = re.search(r"(\d{3,6})\s*Hz", line)
            if msr:
                sr = int(msr.group(1))
            if re.search(r"\bmono\b|\b1 channels\b|\b1\.0\b", line, re.I):
                ch = 1
            elif re.search(r"\bstereo\b|\b2 channels\b|\b2\.0\b", line, re.I):
                ch = 2
            else:
                mch = re.search(r"(\d+)\s*channels", line)
                if mch:
                    ch = int(mch.group(1))
                elif re.search(r"\b5\.1\b", line):
                    ch = 6
                elif re.search(r"\b7\.1\b", line):
                    ch = 8
                else:
                    ch = 2
            break
    if dur <= 0 and not has_video and not has_audio:
        return None
    return {
        "duration": round(dur, 4),
        "has_video": has_video,
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "has_audio": has_audio,
        "sr": sr,
        "ch": ch,
    }


def ssl_urlopen(req, timeout=20):
    """urlopen wrapper that transparently falls back to certifi's Mozilla CA bundle on machines without system certs."""
    import ssl
    import urllib.error
    import urllib.request
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except Exception as e:
        is_cert_err = isinstance(e, ssl.SSLCertVerificationError) or (
            isinstance(e, urllib.error.URLError) and isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError)
        )
        if is_cert_err:
            try:
                import certifi
                ctx = ssl.create_default_context(cafile=certifi.where())
                return urllib.request.urlopen(req, timeout=timeout, context=ctx)
            except Exception:
                pass
        raise


def open_folder(path):
    """Open a folder in macOS Finder or Windows File Explorer without flashing a console window."""
    p = str(path or "").strip()
    if not p or not os.path.isdir(p):
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", p])
            return True
        if sys.platform == "win32":
            np_ = os.path.normpath(p)
            if hasattr(os, "startfile"):
                os.startfile(np_)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["explorer.exe", np_], **subproc_kw())
            return True
    except Exception:
        pass
    return False


def reveal_in_file_manager(path):
    """Reveal and highlight a file (or open a folder) in Finder on macOS or File Explorer on Windows."""
    p = str(path or "").strip()
    if not p or not os.path.exists(p):
        return False
    if os.path.isdir(p) and not p.endswith(".app"):
        return open_folder(p)
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", p])
            return True
        if sys.platform == "win32":
            subprocess.Popen(["explorer.exe", "/select," + os.path.normpath(p)], **subproc_kw())
            return True
    except Exception:
        pass
    return False


def copy_file_to_clipboard(path):
    """Put an actual file reference onto the OS clipboard (macOS NSPasteboard/AppleScript or Win32 CF_HDROP)
    so Cmd+V / Ctrl+V pastes the audio WAV straight into Premiere Pro, DaVinci Resolve, Finder, or Explorer."""
    p = str(path or "").strip()
    if not p or not os.path.isfile(p):
        return False
    if sys.platform == "darwin":
        try:
            rc = subprocess.run(
                ["osascript", "-e", "on run argv", "-e", "set the clipboard to (POSIX file (item 1 of argv))",
                 "-e", "end run", os.path.abspath(p)],
                capture_output=True, text=True, timeout=8,
            )
            return rc.returncode == 0
        except Exception:
            return False
    if sys.platform == "win32":
        try:
            import ctypes
            norm = os.path.normpath(os.path.abspath(p))
            # DROPFILES struct: DWORD pFiles=20, POINT pt={0,0}, BOOL fNC=0, BOOL fWide=1 (20 bytes)
            header = struct.pack("<IIiii", 20, 0, 0, 0, 1)
            payload = header + norm.encode("utf-16le") + b"\x00\x00\x00\x00"
            GMEM_MOVEABLE = 0x0002
            CF_HDROP = 15
            k32 = ctypes.windll.kernel32
            u32 = ctypes.windll.user32
            k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
            k32.GlobalAlloc.restype = ctypes.c_void_p
            k32.GlobalLock.argtypes = [ctypes.c_void_p]
            k32.GlobalLock.restype = ctypes.c_void_p
            k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            k32.GlobalFree.argtypes = [ctypes.c_void_p]
            u32.OpenClipboard.argtypes = [ctypes.c_void_p]
            u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            u32.SetClipboardData.restype = ctypes.c_void_p

            hmem = k32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
            if not hmem:
                return False
            ptr = k32.GlobalLock(hmem)
            if not ptr:
                k32.GlobalFree(hmem)
                return False
            ctypes.memmove(ptr, payload, len(payload))
            k32.GlobalUnlock(hmem)
            opened = False
            for _ in range(5):
                if u32.OpenClipboard(None):
                    opened = True
                    break
                time.sleep(0.02)
            if not opened:
                k32.GlobalFree(hmem)
                return False
            try:
                u32.EmptyClipboard()
                if not u32.SetClipboardData(CF_HDROP, hmem):
                    k32.GlobalFree(hmem)
                    return False
                return True
            finally:
                u32.CloseClipboard()
        except Exception:
            return False
    return False


# --------------------------------------------------------------------- paths
def app_dir():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


LIBRARY_FILE = "library.json"
_LIB = None


def _library_file():
    return os.path.join(app_dir(), LIBRARY_FILE)


def _subfolders(d):
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return []
    return [os.path.join(d, n) for n in names
            if not n.startswith(".") and n != APP_DIRNAME and os.path.isdir(os.path.join(d, n))]


def _indexed_sample(per_layer=60):
    """Paths the index already knows, spread through each layer."""
    out = []
    for layer in layer_dirs():
        try:
            with open(os.path.join(layer, "files.jsonl"), "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            continue
        for line in lines[::max(1, len(lines) // per_layer)][:per_layer]:
            try:
                out.append(json.loads(line)["rel"])
            except Exception:
                pass
    return out


def _share_found(folder, rels):
    if not rels:
        return 0.0
    return sum(1 for r in rels if os.path.exists(os.path.join(folder, *r.split("/")))) / float(len(rels))


def find_library():
    """Where the sounds are when nobody has chosen a folder. The folder that holds _SFX Search, unless the
    index recognises the one folder beside it instead (the app copied next to 'SFX Library' on another drive).
    When other folders sit beside it too (MUSIC next to SFX), they are all part of the library."""
    parent = os.path.dirname(app_dir())
    rels = _indexed_sample()
    if rels:
        subs = _subfolders(parent)
        best, score = parent, _share_found(parent, rels)
        if score < 0.9:
            for d in subs:
                sc = _share_found(d, rels)
                if sc > score:
                    best, score = d, sc
        if score >= 0.5 and (best == parent or len(subs) == 1):
            return best
    return parent


def resolve_library(refresh=False):
    """The library folder and how it was found.
    how: 'env' (SFX_LIBRARY), 'saved' (chosen in the app, kept in _SFX Search/library.json) or 'auto'.
    missing: the chosen folder when it isn't there right now (drive not connected, renamed). It stays the
    library anyway, so the app treats it like an unplugged drive instead of indexing somewhere else."""
    global _LIB
    if _LIB is not None and not refresh:
        return _LIB
    info = {"root": None, "how": "auto", "saved": None, "missing": None}
    env = os.environ.get("SFX_LIBRARY")
    if env and os.path.isdir(env):
        info.update(root=os.path.abspath(env), how="env")
    else:
        saved = (read_json(_library_file(), {}) or {}).get("path")
        if saved:
            # a chosen folder that isn't connected behaves like an unplugged drive: nothing is re-indexed
            p = saved if os.path.isabs(saved) else os.path.normpath(os.path.join(app_dir(), saved))
            info.update(root=p, how="saved", saved=p, missing=None if os.path.isdir(p) else p)
        else:
            info["root"] = find_library()
    _LIB = info
    return info


def library_root():
    return resolve_library()["root"]


# ------------------------------------------------------------------ music and sound effects
_TOK = re.compile(r"[a-z0-9]+")
TYPE_WORDS = {"sfx", "fx", "foley", "music", "musics", "soundtrack", "soundtracks", "ost", "bgm", "sound", "sounds",
              "effect", "effects", "library", "libraries", "audio", "songs", "tracks", "and"}
MUSIC_WORDS = {"music", "musics", "soundtrack", "soundtracks", "ost", "bgm"}
SFX_WORDS = {"sfx", "fx", "foley"}


def _tok(s):
    return set(_TOK.findall((s or "").lower()))


def is_type_folder(name):
    """A folder whose name only says what kind of audio is inside: SFX, MUSIC, Sound Effects, SFX Library."""
    w = _tok(name)
    return bool(w) and w <= TYPE_WORDS


def content_parts(rel):
    """rel split into parts, without leading folders that only name the type, so 'SFX/Sonnis/GDC 2024/...'
    describes itself the same way as 'Sonnis/GDC 2024/...'."""
    parts = rel.split("/")
    while len(parts) > 2 and is_type_folder(parts[0]):
        parts = parts[1:]
    return parts


def _folder_says(folders):
    """(music, sfx): whether any folder on the way names music, or sound effects."""
    music = sfx = False
    for f in folders:
        w = _tok(f)
        music = music or bool(w & MUSIC_WORDS)
        sfx = sfx or bool(w & SFX_WORDS) or (bool(w & {"sound", "sounds"}) and bool(w & {"effect", "effects"}))
    return music, sfx


MUSIC_PROMPTS = ["music", "a piece of instrumental music", "a song with vocals singing", "background music track",
                 "orchestral film score", "electronic music with a beat", "piano music", "ambient music pad",
                 "rock music with drums and guitar", "hip hop beat", "cinematic trailer music"]
SFX_PROMPTS = ["a sound effect", "foley", "room tone ambience", "an explosion", "footsteps", "a door", "a car engine",
               "a whoosh", "an impact hit", "nature ambience with birds", "a crowd of people talking", "machine noise",
               "wind blowing", "rain", "a gunshot", "glass breaking", "a riser sound effect", "a drone sound",
               "a car driving by", "a vehicle passing by", "an engine revving", "a motorcycle", "a truck engine idling",
               "a boat engine", "traffic noise", "an airplane flying overhead", "a helicopter", "a train passing",
               "a city street ambience", "an underwater ambience", "a dark ambient soundscape texture",
               "a sci-fi atmosphere", "white noise hiss", "room tone", "an eerie drone texture"]
MUSIC_TAGS = ["orchestral", "strings", "piano", "acoustic guitar", "electric guitar", "rock", "electronic", "synthwave",
              "hip hop", "lo-fi", "ambient", "choir", "percussion", "drums", "jazz", "classical", "cinematic",
              "trailer", "epic", "dark", "tense", "sad", "happy", "uplifting", "calm", "romantic", "action", "horror",
              "playful", "mysterious", "dramatic", "flute", "brass", "bass", "techno", "funk", "folk",
              "indian classical", "sitar", "tabla", "retro", "suspense", "emotional", "meditative"]
# By ear: music prompts must beat the sound-effect prompts by this much, on anything MUSIC_MIN_SECS or longer.
# Inside an SFX folder the bar is higher: long vehicle passes and ambiences otherwise sneak into music.
MUSIC_BY_EAR = 0.05
MUSIC_BY_EAR_IN_SFX = 0.09
MUSIC_MIN_SECS = 20
MUSIC_ONLY_SECS = 90     # long and musical, outside any SFX folder: a music track, not a sound effect

# Listening. Bump LISTEN_VERSION when decoding or window placement changes: files that failed under older
# code get one more try.
LISTEN_VERSION = 2
SILENCE_COS = 0.999      # this close to the model's picture of silence = nothing was heard
QUIET_PEAK = 1e-3        # a listening window peaking below -60 dBFS moves onto the sound
SILENT_PEAK = 1e-6
_PROMPT_CACHE = {}


def _prompt_sig(mdir):
    h = hashlib.sha1()
    for grp in (MUSIC_PROMPTS, SFX_PROMPTS, MUSIC_TAGS):
        h.update("\n".join(grp).encode("utf-8"))
    try:
        st = os.stat(os.path.join(mdir, Clap.TEXT))
        h.update(("%d:%d" % (st.st_size, int(st.st_mtime))).encode("utf-8"))
    except OSError:
        pass
    return h.hexdigest()[:16]


def _prompt_vectors(clap):
    mdir = getattr(clap, "mdir", "")
    if mdir in _PROMPT_CACHE:
        return _PROMPT_CACHE[mdir]
    sig = _prompt_sig(mdir) if mdir else ""
    cache_path = os.path.join(mdir, "prompt_vectors.npz") if mdir else ""
    if cache_path and os.path.isfile(cache_path) and np is not None:
        try:
            with np.load(cache_path) as z:
                if str(z["sig"][0]) == sig:
                    _PROMPT_CACHE[mdir] = {
                        "music": z["music"].astype(np.float32),
                        "sfx": z["sfx"].astype(np.float32),
                        "tags": z["tags"].astype(np.float32),
                    }
                    return _PROMPT_CACHE[mdir]
        except Exception:
            pass
    had_text = getattr(clap, "_text", None) is not None
    vecs = {
        "music": clap.embed_text(MUSIC_PROMPTS),
        "sfx": clap.embed_text(SFX_PROMPTS),
        "tags": clap.embed_text([t + " music" for t in MUSIC_TAGS]),
    }
    _PROMPT_CACHE[mdir] = vecs
    if cache_path and np is not None:
        tmp = "%s.%d.tmp.npz" % (cache_path, os.getpid())
        try:
            np.savez(
                tmp,
                sig=np.array([sig]),
                music=vecs["music"].astype(np.float16),
                sfx=vecs["sfx"].astype(np.float16),
                tags=vecs["tags"].astype(np.float16),
            )
            os.replace(tmp, cache_path)
        except OSError:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
    if not had_text and hasattr(clap, "release_text"):
        clap.release_text()
    return _PROMPT_CACHE[mdir]


def _mount_of(p):
    p = os.path.realpath(p)
    while not os.path.ismount(p):
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    return p


def save_library(path):
    """Remember the folder the sounds are in. Stored relative to _SFX Search when both are on the same drive,
    so it keeps working when the drive is renamed or another Mac mounts it under a different name."""
    path = os.path.expanduser(str(path).strip())
    if not os.path.isabs(path):  # relative paths are relative to _SFX Search, as in library.json
        path = os.path.join(app_dir(), path)
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        raise ValueError("That folder isn't there: %s" % path)
    if os.path.realpath(path) == os.path.realpath(app_dir()) or os.path.realpath(path).startswith(os.path.realpath(app_dir()) + os.sep):
        raise ValueError("That's the app's own folder. Pick the folder that holds your sounds.")
    rp, ra = os.path.realpath(path), os.path.realpath(app_dir())
    keep = os.path.relpath(rp, ra) if _mount_of(rp) == _mount_of(ra) else path
    write_json(_library_file(), {"path": keep.replace(os.sep, "/"), "set_at": time.time(), "by": host_id()})
    return resolve_library(refresh=True)


def forget_library():
    """Back to finding the library by itself."""
    write_json(_library_file(), {"path": None, "set_at": time.time(), "by": host_id()})
    return resolve_library(refresh=True)


def display_root():
    """The library folder as the Mac shows it in Finder. On a Mac that's library_root(). Tools running
    elsewhere (Claude's sandbox mounts the folder under another path) translate through index/where.json,
    which the app writes when it starts on a Mac."""
    root = library_root()
    if sys.platform == "darwin":
        return root
    w = read_json(os.path.join(index_dir(), "where.json"), {}) or {}
    if w.get("app_dir"):
        rel = os.path.relpath(root, app_dir())
        if not rel.startswith(os.path.join(os.pardir, os.pardir, os.pardir)):
            return os.path.normpath(os.path.join(w["app_dir"], rel))
        if w.get("library_root"):
            return w["library_root"]
    return (load_config().get("mac_library_root") or root).rstrip("/")


def note_where():
    """On a Mac, record where this Mac sees the app and the library (read by display_root elsewhere)."""
    if sys.platform != "darwin":
        return
    p = os.path.join(index_dir(), "where.json")
    now = {"app_dir": app_dir(), "library_root": library_root(), "host": host_id()}
    old = read_json(p, {}) or {}
    if any(old.get(k) != v for k, v in now.items()):
        now["at"] = time.time()
        try:
            write_json(p, now)
        except OSError:
            pass


def index_dir():
    return os.environ.get("SFX_INDEX") or os.path.join(app_dir(), "index")


def model_dir():
    return os.environ.get("SFX_MODELS") or os.path.join(app_dir(), "models", "clap")


def reports_dir():
    return os.environ.get("SFX_REPORTS") or os.path.join(app_dir(), "reports")


def host_id():
    h = os.environ.get("SFX_HOST") or (socket.gethostname() or "host").split(".")[0]
    h = re.sub(r"[^A-Za-z0-9_-]+", "-", h).strip("-")
    return (h or "host")[:40]


def dir_has_ghosts(d):
    """True when a directory contains corrupted filesystem entries (such as APFS orphan directory records left
    by an unplugged drive) that appear in listdir() yet fail lstat() with ENOENT and block creating that filename."""
    try:
        if not os.path.isdir(d):
            return False
        names = os.listdir(d)
    except OSError:
        return True
    for fn in names:
        try:
            os.stat(os.path.join(d, fn))
        except OSError:
            return True
    return False


def host_dir_healthy(d):
    if dir_has_ghosts(d):
        return False
    w = os.path.join(d, "work")
    if os.path.lexists(w) and (not os.path.isdir(w) or dir_has_ghosts(w)):
        return False
    return True


def host_family_dirs(idx=None, host=None):
    """All existing host folders for this machine (<host>, <host>_2, ...) in generation order."""
    hosts_root = os.path.join(idx or index_dir(), "hosts")
    h = host or host_id()
    if not os.path.isdir(hosts_root):
        return []
    pat = re.compile(r"^%s(?:_(\d+))?$" % re.escape(h))
    found = []
    try:
        names = os.listdir(hosts_root)
    except OSError:
        return []
    for name in names:
        m = pat.match(name)
        if not m:
            continue
        p = os.path.join(hosts_root, name)
        try:
            if os.path.isdir(p):
                found.append((int(m.group(1) or 1), p))
        except OSError:
            continue
    return [p for _, p in sorted(found)]


def active_host_dir(idx=None, host=None):
    """Writable host layer folder for this machine. Uses hosts/<host> normally, and automatically steps past
    any damaged folder with APFS ghost entries to hosts/<host>_2 so updates never get stuck."""
    idx = idx or index_dir()
    h = host or host_id()
    existing = host_family_dirs(idx, h)
    for p in reversed(existing):
        if host_dir_healthy(p):
            return p
    for n in range(1, 32):
        name = h if n == 1 else "%s_%d" % (h, n)
        p = os.path.join(idx, "hosts", name)
        if not os.path.exists(p) and not os.path.lexists(p):
            return p
        if host_dir_healthy(p):
            return p
    return os.path.join(idx, "hosts", "%s_%d" % (h, int(time.time())))


def healthy_reports_dir(preferred=None):
    """Writable reports folder, stepping to reports_2 if reports/ has corrupted ghost entries."""
    base = preferred or reports_dir()
    if not os.path.lexists(base) or (os.path.isdir(base) and not dir_has_ghosts(base)):
        return base
    for n in range(2, 16):
        cand = "%s_%d" % (base, n)
        if not os.path.lexists(cand) or (os.path.isdir(cand) and not dir_has_ghosts(cand)):
            return cand
    return "%s_%d" % (base, int(time.time()))


def load_config():
    try:
        with open(os.path.join(app_dir(), "config.json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def write_text(path, text):
    """Write a file via temp + rename so readers never see half a file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.tmp-%s-%d-%d" % (path, host_id(), os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    try:
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


def write_json(path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def read_jsonl(path):
    out = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except FileNotFoundError:
        pass
    return out


def write_jsonl(path, rows):
    write_text(path, "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows))


def save_matrix(path, mat):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.tmp-%s-%d-%d.npy" % (path, host_id(), os.getpid(), threading.get_ident())
    np.save(tmp, mat.astype(np.float16))
    try:
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        np.save(path, mat.astype(np.float16))


def load_matrix(path, dtype=None):
    if np is None or not os.path.exists(path):
        return None
    try:
        arr = np.load(path)
        want = np.float32 if dtype is None else dtype
        return arr if arr.dtype == want else arr.astype(want)
    except Exception:
        return None


def _dot_fp16(mat, rhs):
    """Tiled float32 dot product over a compact float16 embedding matrix: keeps resident RAM at 50%
    without allocating a full float32 copy of `mat` during search or classification."""
    if mat.dtype == np.float32:
        return mat @ rhs
    n = len(mat)
    tile = 4096
    rhs32 = rhs.astype(np.float32, copy=False)
    if rhs32.ndim == 1:
        out = np.empty(n, dtype=np.float32)
    else:
        out = np.empty((n, rhs32.shape[1]), dtype=np.float32)
    for s in range(0, n, tile):
        e = min(n, s + tile)
        out[s:e] = mat[s:e].astype(np.float32) @ rhs32
    return out


# ---------------------------------------------------------------------- text
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
STOP = set("""a an and or of in on at to for with by from into onto over under
up is are was were be been this that these those it its as the some any""".split())


def fold(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode("ascii")


def words(s):
    s = _CAMEL.sub(" ", fold(s))
    out = []
    for t in re.split(r"[^A-Za-z0-9]+", s):
        if len(t) < 2 or t.isdigit():
            continue
        out.append(t.lower())
    return out


def stem(t):
    if len(t) <= 3:
        return t
    if t.endswith("ies") and len(t) > 4:
        t = t[:-3] + "y"
    elif t.endswith(("ches", "shes", "sses", "xes", "zes")):
        t = t[:-2]
    elif t.endswith("ing") and len(t) > 5:
        t = t[:-3]
        if len(t) > 2 and t[-1] == t[-2] and t[-1] not in "lsz":
            t = t[:-1]
    elif t.endswith("ed") and len(t) > 4:
        t = t[:-2]
        if len(t) > 2 and t[-1] == t[-2] and t[-1] not in "lsz":
            t = t[:-1]
    elif t.endswith("s") and not t.endswith(("ss", "us", "is")) and len(t) > 3:
        t = t[:-1]
    if t.endswith("e") and len(t) > 4:
        t = t[:-1]
    return t


def terms(s):
    return [stem(w) for w in words(s) if w not in STOP]


def clean_label(name):
    """Readable label from a filename stem: 'DOORMetl_Woodstove, Door_02' -> 'DOOR Metl Woodstove, Door'."""
    s = fold(name)
    s = re.sub(r"[_]+", " ", s)
    s = _CAMEL.sub(" ", s)
    s = re.sub(r"(?<=\D)\.(?=\D)", " ", s)
    s = re.sub(r"\s+-\s+", ", ", s)
    s = re.sub(r"\b[0-9][0-9.]*\b", " ", s)
    s = re.sub(r"[#()\[\]{}]", " ", s)
    s = re.sub(r"\s*,\s*", ", ", s)
    s = re.sub(r"(,\s*){2,}", ", ", s)
    s = re.sub(r"\s+", " ", s).strip(" ,-.")
    return s


def norm_filename(s):
    s = fold(s).lower().strip()
    s = re.sub(r"\s+", " ", s)
    return s


# ------------------------------------------------------------ audio headers
def _txt(b):
    if not b:
        return ""
    b = b.replace(b"\x00", b" ")
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            s = b.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    s = "".join(ch for ch in s if ch.isprintable() or ch in "\n\t")
    return re.sub(r"[ \t]+", " ", s).strip()


def _add(meta, key, val):
    if not key or not val:
        return
    val = val.strip()
    if not val or len(val) > 2000:
        return
    lst = meta.setdefault(key, [])
    if val not in lst:
        lst.append(val)


IXML_KEYS = {
    "BWF_DESCRIPTION": "desc", "DESCRIPTION": "desc", "NOTE": "desc", "NOTES": "desc",
    "FXNAME": "title", "TRACKTITLE": "title", "TITLE": "title",
    "CATEGORY": "cat", "SUBCATEGORY": "cat", "CATEGORYFULL": "cat", "CATID": "catid",
    "KEYWORDS": "kw", "LIBRARY": "lib", "MANUFACTURER": "maker", "DESIGNER": "maker",
    "MICROPHONE": "mic", "MICPERSPECTIVE": "mic", "RECMEDIUM": "mic",
}
INFO_KEYS = {
    b"INAM": "title", b"ICMT": "desc", b"ISBJ": "desc", b"IKEY": "kw", b"IGNR": "cat",
    b"IPRD": "lib", b"IART": "maker", b"IENG": "maker", b"ISRC": "src",
}


def _parse_bext(d, meta):
    _add(meta, "desc", _txt(d[:256]))


def _xml_text(d):
    s = d.rstrip(b"\x00").replace(b"\x00", b"").decode("utf-8", "replace")
    return s


def _parse_ixml(d, meta):
    s = _xml_text(d)
    try:
        root = ET.fromstring(s)
        for el in root.iter():
            tag = el.tag.split("}")[-1].upper()
            txt = (el.text or "").strip()
            if not txt:
                continue
            if tag == "USER" and ("=" in txt or ":" in txt):
                for line in re.split(r"[\r\n]+", txt):
                    m = re.match(r"\s*([A-Za-z_ ]+?)\s*[:=]\s*(.+)$", line)
                    if m:
                        _add(meta, IXML_KEYS.get(m.group(1).upper().replace(" ", "")), m.group(2))
                continue
            _add(meta, IXML_KEYS.get(tag), txt)
    except ET.ParseError:
        for tag, key in IXML_KEYS.items():
            for m in re.finditer(r"<%s>(.*?)</%s>" % (tag, tag), s, re.S | re.I):
                _add(meta, key, html.unescape(m.group(1)))


def _parse_info(d, meta):
    if d[:4] != b"INFO":
        return
    pos = 4
    while pos + 8 <= len(d):
        sid = d[pos:pos + 4]
        ss = struct.unpack("<I", d[pos + 4:pos + 8])[0]
        _add(meta, INFO_KEYS.get(sid), _txt(d[pos + 8:pos + 8 + ss]))
        pos += 8 + ss + (ss & 1)


def _syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _id3_text(body):
    if not body:
        return ""
    enc, b = body[0], body[1:]
    try:
        if enc == 0:
            s = b.decode("latin-1")
        elif enc == 1:
            s = b.decode("utf-16")
        elif enc == 2:
            s = b.decode("utf-16-be")
        else:
            s = b.decode("utf-8")
    except Exception:
        return ""
    return s.replace("\x00", " ").strip()


def _parse_id3(d, meta):
    if d[:3] != b"ID3" or len(d) < 10:
        return
    ver = d[3]
    end = min(len(d), 10 + _syncsafe(d[6:10]))
    pos = 10
    while pos + 10 <= end:
        fid = d[pos:pos + 4]
        if not re.match(rb"[A-Z0-9]{4}", fid):
            break
        fs = _syncsafe(d[pos + 4:pos + 8]) if ver == 4 else struct.unpack(">I", d[pos + 4:pos + 8])[0]
        body = d[pos + 10:pos + 10 + fs]
        pos += 10 + fs
        if fid in (b"TIT2", b"TIT3", b"TIT1"):
            _add(meta, "title", _id3_text(body))
        elif fid == b"TALB":
            _add(meta, "lib", _id3_text(body))
        elif fid == b"TCON":
            _add(meta, "cat", _id3_text(body))
        elif fid in (b"COMM", b"USLT") and len(body) > 4:
            parts = _id3_text(body[:1] + body[4:])
            _add(meta, "desc", parts)
        elif fid == b"TXXX":
            _add(meta, "desc", _id3_text(body))


def _parse_xmp(d, meta):
    s = _xml_text(d)
    for tag, key in (("dc:description", "desc"), ("dc:title", "title"), ("dc:subject", "kw")):
        m = re.search(r"<%s>(.*?)</%s>" % (tag, tag), s, re.S)
        if m:
            for li in re.findall(r"<rdf:li[^>]*>(.*?)</rdf:li>", m.group(1), re.S):
                _add(meta, key, html.unescape(li))


def _parse_wav(f, size):
    info = {"container": "wav"}
    meta = {}
    ds64_data = None
    pos = 12
    guard = 0
    while pos + 8 <= size and guard < 512:
        guard += 1
        f.seek(pos)
        hd = f.read(8)
        if len(hd) < 8:
            break
        cid = hd[:4]
        cs = struct.unpack("<I", hd[4:8])[0]
        if not re.match(rb"[ -~]{4}", cid):
            # some writers skip the pad byte; step back one and retry once
            if pos > 12:
                f.seek(pos - 1)
                hd = f.read(8)
                if re.match(rb"[ -~]{4}", hd[:4]):
                    pos -= 1
                    continue
            break
        body = pos + 8
        if cid == b"ds64":
            d = f.read(min(cs, 64))
            if len(d) >= 16:
                ds64_data = struct.unpack("<Q", d[8:16])[0]
        elif cid == b"fmt ":
            d = f.read(min(cs, 64))
            tag, ch, sr, _br, ba, bits = struct.unpack("<HHIIHH", d[:16])
            if tag == 0xFFFE and len(d) >= 26:
                tag = struct.unpack("<H", d[24:26])[0]
                if len(d) >= 20:
                    valid = struct.unpack("<H", d[18:20])[0]
                    if valid:
                        info["valid_bits"] = valid
            info.update(tag=tag, ch=ch, sr=sr, ba=ba, bits=bits)
        elif cid == b"fact":
            d = f.read(min(cs, 8))
            if len(d) >= 4:
                info["fact"] = struct.unpack("<I", d[:4])[0]
        elif cid == b"data":
            dsz = ds64_data if (cs == 0xFFFFFFFF and ds64_data) else cs
            dsz = min(dsz, max(0, size - body))
            info["data_off"], info["data_size"] = body, dsz
            cs = dsz
        elif cid in (b"bext", b"iXML", b"LIST", b"ID3 ", b"id3 ", b"_PMX"):
            d = f.read(min(cs, 4000000))
            try:
                if cid == b"bext":
                    _parse_bext(d, meta)
                elif cid == b"iXML":
                    _parse_ixml(d, meta)
                elif cid == b"LIST":
                    _parse_info(d, meta)
                elif cid in (b"ID3 ", b"id3 "):
                    _parse_id3(d, meta)
                else:
                    _parse_xmp(d, meta)
            except Exception:
                pass
        pos = body + cs + (cs & 1)
    return info, meta


def _ext80(b):
    exp = ((b[0] & 0x7F) << 8) | b[1]
    mant = int.from_bytes(b[2:10], "big")
    if exp == 0 and mant == 0:
        return 0.0
    v = mant * 2.0 ** (exp - 16383 - 63)
    return -v if b[0] & 0x80 else v


def _parse_aiff(f, size, form):
    info = {"container": "aiff"}
    meta = {}
    pos = 12
    guard = 0
    while pos + 8 <= size and guard < 256:
        guard += 1
        f.seek(pos)
        hd = f.read(8)
        if len(hd) < 8:
            break
        cid = hd[:4]
        cs = struct.unpack(">I", hd[4:8])[0]
        if cid == b"COMM":
            d = f.read(min(cs, 64))
            ch, frames, bits = struct.unpack(">hIh", d[:8])
            sr = int(round(_ext80(d[8:18])))
            comp = d[18:22] if form == b"AIFC" and len(d) >= 22 else b"NONE"
            info.update(ch=ch, sr=sr, bits=bits, frames=frames, comp=comp.decode("latin-1"),
                        tag=1 if comp in (b"NONE", b"twos", b"sowt") else (3 if comp in (b"fl32", b"FL32") else 0))
            info["ba"] = ch * ((bits + 7) // 8)
        elif cid == b"SSND":
            off = struct.unpack(">I", f.read(4))[0]
            info["data_off"] = pos + 16 + off
            info["data_size"] = min(cs - 8 - off, max(0, size - pos - 16 - off))
        elif cid in (b"NAME", b"ANNO", b"AUTH"):
            _add(meta, "title" if cid == b"NAME" else "desc", _txt(f.read(min(cs, 4000))))
        elif cid in (b"ID3 ", b"id3 "):
            _parse_id3(f.read(min(cs, 4000000)), meta)
        pos += 8 + cs + (cs & 1)
    return info, meta


class DamagedFile(Exception):
    pass


def fingerprint(f, off, size):
    h = hashlib.sha1(str(size).encode())
    f.seek(off)
    h.update(f.read(min(131072, size)))
    if size > 262144:
        f.seek(off + size - 131072)
        h.update(f.read(131072))
    return h.hexdigest()[:20]


def _soundfile():
    try:
        import soundfile
        return soundfile
    except Exception:
        return None


FLAC_KEYS = {"TITLE": "title", "DESCRIPTION": "desc", "COMMENT": "desc", "GENRE": "cat", "ALBUM": "lib",
             "ARTIST": "maker", "KEYWORDS": "kw"}


def _parse_flac(f, meta):
    f.seek(4)
    for _ in range(64):
        h = f.read(4)
        if len(h) < 4:
            break
        last, typ, ln = h[0] & 0x80, h[0] & 0x7F, int.from_bytes(h[1:4], "big")
        if typ == 4 and ln < 4000000:
            d = f.read(ln)
            vl = struct.unpack("<I", d[0:4])[0]
            pos = 4 + vl
            n = struct.unpack("<I", d[pos:pos + 4])[0]
            pos += 4
            for _ in range(min(n, 500)):
                cl = struct.unpack("<I", d[pos:pos + 4])[0]
                kv = d[pos + 4:pos + 4 + cl].decode("utf-8", "replace")
                pos += 4 + cl
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    _add(meta, FLAC_KEYS.get(k.upper()), v)
        else:
            f.seek(ln, 1)
        if last:
            break


def probe_compressed(path):
    """MP3, FLAC, OGG, M4A, CAF: format via soundfile, ffprobe or macOS afinfo; tags from ID3/FLAC."""
    size = os.path.getsize(path)
    if size == 0:
        raise DamagedFile("file is empty")
    sr = ch = frames = dur = None
    sf = _soundfile()
    if sf is not None:
        try:
            i = sf.info(path)
            sr, ch, frames, dur = i.samplerate, i.channels, i.frames, i.duration
        except Exception:
            pass
    ffprobe = find_ffprobe()
    if not sr and ffprobe:
        try:
            out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                                  "stream=sample_rate,channels:format=duration", "-of", "json", path],
                                 capture_output=True, timeout=60, **subproc_kw())
            j = json.loads(out.stdout or b"{}")
            st = (j.get("streams") or [{}])[0]
            sr, ch = int(st.get("sample_rate") or 0) or None, st.get("channels")
            dur = float((j.get("format") or {}).get("duration") or 0) or None
        except Exception:
            pass
    if not sr:
        fp_info = probe_media_via_ffmpeg(path)
        if fp_info and fp_info.get("sr") and fp_info.get("duration"):
            sr, ch, dur = fp_info["sr"], fp_info.get("ch") or 1, fp_info["duration"]
    if not sr and sys.platform == "darwin" and shutil.which("afinfo"):
        try:
            out = subprocess.run(["afinfo", path], capture_output=True, timeout=60, text=True).stdout
            m = re.search(r"Data format:\s+(\d+) ch,\s+(\d+) Hz", out)
            d = re.search(r"estimated duration:\s+([\d.]+)", out)
            if m:
                ch, sr = int(m.group(1)), int(m.group(2))
            if d:
                dur = float(d.group(1))
        except Exception:
            pass
    if not sr or not dur:
        raise DamagedFile("can't be decoded")
    info = {"container": "compressed", "sr": int(sr), "ch": int(ch or 1), "bits": None}
    meta = {}
    with open(path, "rb") as f:
        head = f.read(10)
        try:
            if head[:3] == b"ID3":
                f.seek(0)
                _parse_id3(f.read(min(10 + _syncsafe(head[6:10]), 4000000)), meta)
            elif head[:4] == b"fLaC":
                _parse_flac(f, meta)
        except Exception:
            pass
        info["fp"] = fingerprint(f, 0, size)
    info["frames"] = int(frames or round(dur * sr))
    info["dur"] = round(float(dur), 3)
    return info, meta


_DECODED = threading.local()


def forget_decoded():
    """Drop this thread's cached decode (call when done with a file)."""
    _DECODED.last = None


def _mono(a):
    return a[:, 0] if a.shape[1] == 1 else (a[:, :2].mean(axis=1) if a.shape[1] != 4 else a[:, 0])


def _decode_full(path, max_s=600.0):
    """Whole file (up to 10 min) as (mono float32, rate), through soundfile, ffmpeg or (on a Mac) afconvert.
    Each listening thread keeps its last file, so the windows of one sound decode once."""
    hit = getattr(_DECODED, "last", None)
    if hit and hit[0] == path:
        return hit[1]
    x, sr = None, None
    sf = _soundfile()
    if sf is not None:
        try:
            info = sf.info(path)
            a, sr = sf.read(path, frames=int(max_s * info.samplerate), dtype="float32", always_2d=True)
            x = _mono(a)
        except Exception:
            x = None
    ffmpeg = find_ffmpeg()
    if (x is None or not len(x)) and ffmpeg:
        try:
            out = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-t", str(max_s), "-i", path, "-f", "f32le",
                                  "-ac", "1", "-ar", "48000", "-"], capture_output=True, timeout=300, **subproc_kw())
            if out.returncode == 0 and out.stdout:
                x, sr = np.frombuffer(out.stdout, "<f4").copy(), 48000
        except Exception:
            x = None
    if (x is None or not len(x)) and sys.platform == "darwin" and shutil.which("afconvert"):
        # A private temp folder per call. Listening runs three threads, and a shared temp name once let one
        # sound read another's half-written file: that's how the m4a tracks were "heard" as silence.
        tmpd = tempfile.mkdtemp(prefix="sfx-decode-")
        tmp = os.path.join(tmpd, "a.wav")
        try:
            if subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16", path, tmp], capture_output=True,
                              timeout=300).returncode == 0:
                if sf is not None:
                    a, sr = sf.read(tmp, frames=int(max_s * sf.info(tmp).samplerate), dtype="float32",
                                    always_2d=True)
                    x = _mono(a)
                else:
                    rec, _ = probe_audio(tmp)
                    x, sr = read_window(rec, tmp, 0.0, max_s), rec["sr"]
        except Exception:
            x = None
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)
    if x is None or not len(x):
        raise DamagedFile("no sound came out of the decoder (this format needs soundfile, ffmpeg or afconvert)")
    out = (np.ascontiguousarray(x, dtype=np.float32), int(sr))
    _DECODED.last = (path, out)
    return out


def _needs_decoder(rec):
    """Formats our own reader doesn't do: compressed files, and WAV/AIFF holding ADPCM, mu-law and the like."""
    if rec.get("container") == "compressed":
        return True
    tag = rec.get("tag")
    tag = 1 if tag is None else tag
    ch = rec.get("ch") or 0
    bps = (rec.get("ba") or 0) // ch if ch > 0 else 0
    if tag == 1:
        return bps not in (1, 2, 3, 4)
    if tag == 3:
        return bps not in (4, 8)
    return True


def probe_audio(path):
    """Read header, embedded metadata and fingerprint. Raises DamagedFile."""
    if os.path.splitext(path)[1].lower() in COMPRESSED_EXT:
        return probe_compressed(path)
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] in (b"RIFF", b"RF64", b"BW64") and head[8:12] == b"WAVE":
            info, meta = _parse_wav(f, size)
        elif head[:4] == b"FORM" and head[8:12] in (b"AIFF", b"AIFC"):
            info, meta = _parse_aiff(f, size, head[8:12])
        elif head.count(0) == len(head):
            f.seek(size // 2)
            mid = f.read(4096)
            raise DamagedFile("file is blank (all zeros)" if mid.count(0) == len(mid) else "header is blank")
        elif size > 0:
            return probe_compressed(path)   # e.g. an MP3 saved with a .wav name
        else:
            raise DamagedFile("file is empty")
        if not info.get("sr") or info.get("data_off") is None or not info.get("ba"):
            raise DamagedFile("no audio data")
        info["fp"] = fingerprint(f, info["data_off"], info["data_size"])
    info["frames"] = info["data_size"] // info["ba"] if info["ba"] else 0
    fact = info.pop("fact", 0)
    if _needs_decoder(info):  # ADPCM and friends: blocks aren't samples
        n = fact
        sf = _soundfile()
        if sf is not None:
            try:
                n = sf.info(path).frames or n
            except Exception:
                pass
        info["frames"] = int(n or 0)
    info["dur"] = round(info["frames"] / float(info["sr"]), 3) if info["sr"] else 0.0
    return info, meta


# ----------------------------------------------------------------- tracklists
_XNS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _col_index(ref):
    letters = re.match(r"[A-Z]+", ref or "A").group(0)
    n = 0
    for c in letters:
        n = n * 26 + (ord(c) - 64)
    return n - 1


def _read_xlsx(path):
    rows = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.iter(_XNS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(_XNS + "t")))
        sheets = sorted((n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                        key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
        for sh in sheets:
            root = ET.fromstring(z.read(sh))
            for row in root.iter(_XNS + "row"):
                vals = {}
                for c in row.findall(_XNS + "c"):
                    t = c.get("t")
                    v = c.find(_XNS + "v")
                    if t == "s" and v is not None and v.text is not None:
                        val = shared[int(v.text)] if int(v.text) < len(shared) else ""
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter(_XNS + "t"))
                    else:
                        val = v.text if v is not None and v.text is not None else ""
                    vals[_col_index(c.get("r"))] = val
                if vals:
                    rows.append([vals.get(i, "") for i in range(max(vals) + 1)])
            rows.append([])
    return rows


def _pdf_text(path):
    try:
        out = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, timeout=60, **subproc_kw())
        if out.returncode == 0:
            return out.stdout.decode("utf-8", "replace")
    except Exception:
        pass
    try:
        import pypdf
        return "\n".join((p.extract_text() or "") for p in pypdf.PdfReader(path).pages)
    except Exception:
        return ""


def _entries_from_rows(rows):
    out = []
    cols = None
    for r in rows:
        cells = [(str(c) if c is not None else "").strip() for c in r]
        up = [c.upper() for c in cells]
        if "FILENAME" in up or "FILE NAME" in up:
            cols = {}
            for i, c in enumerate(up):
                if c in ("FILENAME", "FILE NAME"):
                    cols["filename"] = i
                elif c.startswith("LIBRARY"):
                    cols["library"] = i
                elif c.startswith("SUPPLIER") or c in ("VENDOR", "PUBLISHER"):
                    cols["supplier"] = i
                elif c in ("URL", "LINK", "PURCHASE LINK"):
                    cols["url"] = i
                elif c.startswith("DESCRIPTION") or c in ("SUMMARY",):
                    cols["desc"] = i
            continue
        if not cols or not any(cells):
            continue
        get = lambda k: cells[cols[k]] if k in cols and cols[k] < len(cells) else ""
        fn = re.split(r"[\\/]", get("filename"))[-1].strip()
        if re.search(r"\.(wav|wave|bwf|aiff?|aifc)$", fn, re.I):
            out.append({"filename": fn, "library": get("library"), "supplier": get("supplier"),
                        "url": get("url"), "desc": get("desc")})
    return out


def _entries_from_text(text):
    out = []
    sup = lib = url = ""
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.match(r"https?://", s):
            url = s
            continue
        if re.search(r"\.(wav|wave|bwf|aiff?|aifc)$", s, re.I):
            out.append({"filename": s, "library": lib, "supplier": sup, "url": url, "desc": ""})
            continue
        if s.endswith(":") and len(s) < 160:
            h = s[:-1].strip()
            parts = h.split(" - ", 1)
            sup, lib = (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else ("", h)
            url = ""
    return out


def read_tracklist(path):
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".csv", ".xls"):
            with open(path, "rb") as fh:
                raw = fh.read()
            if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
                try:
                    import xlrd
                    book = xlrd.open_workbook(path)
                    rows = []
                    for sh in book.sheets():
                        rows += [sh.row_values(i) for i in range(sh.nrows)] + [[]]
                    return _entries_from_rows(rows)
                except Exception:
                    return []
            text = raw.decode("utf-8-sig", "replace")
            return _entries_from_rows(list(csv.reader(io.StringIO(text))))
        if ext == ".xlsx":
            return _entries_from_rows(_read_xlsx(path))
        if ext == ".pdf":
            return _entries_from_text(_pdf_text(path))
        if ext == ".txt":
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return _entries_from_text(fh.read())
    except Exception:
        return []
    return []


def library_summaries(path):
    """Library-level descriptions from catalog sheets (e.g. 'The Complete Sonniss Catalog')."""
    out = {}
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            return out
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig", "replace"))))
    except Exception:
        return out
    if not rows:
        return out
    head = [c.strip().upper() for c in rows[0]]
    if "LIBRARY" not in head or "SUMMARY" not in head:
        return out
    li, si = head.index("LIBRARY"), head.index("SUMMARY")
    for r in rows[1:]:
        if len(r) > max(li, si) and r[li].strip():
            summ = re.sub(r"^[\d.,]+\s*[MG]B\s*/\s*[\d,]+\s*(WAV\s*)?files\.?\s*", "", r[si].strip(), flags=re.I)
            summ = re.sub(r"\s*\d+\s*k(Hz)?\s*/\s*\d+\s*bit\.?\s*$", "", summ, flags=re.I).strip()
            if summ:
                out[norm_filename(r[li])] = summ
    return out


# ------------------------------------------------------------ library walk
def walk_library(root):
    audio, docs = [], []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != APP_DIRNAME)
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            ext = os.path.splitext(fn)[1].lower()
            full = os.path.join(dirpath, fn)
            if ext in AUDIO_EXT:
                audio.append(full)
            elif ext in DOC_EXT:
                docs.append(full)
    return audio, docs


def rel_of(path, root):
    return os.path.relpath(path, root).replace(os.sep, "/")


def split_pack(folder):
    """'3maze - European Ambiances_' -> ('3maze', 'European Ambiances')."""
    f = re.sub(r"[_\s]+$", "", folder).strip()
    parts = re.split(r"\s+[-–—]\s+", f, maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return "", f


# ---------------------------------------------------------- audio decoding
def read_window(rec, path, start_s, dur_s):
    """Mono float32 samples at native rate for [start_s, start_s + dur_s)."""
    if _needs_decoder(rec):
        x, sr = _decode_full(path)
        if sr != rec.get("sr"):
            rec["sr"] = sr
        return x[int(start_s * sr):int((start_s + dur_s) * sr)]
    sr, ch, ba = rec["sr"], rec["ch"], rec["ba"]
    frames = rec["frames"]
    s0 = max(0, min(frames, int(start_s * sr)))
    n = max(0, min(frames - s0, int(dur_s * sr)))
    if n == 0 or ch <= 0:
        return np.zeros(0, np.float32)
    with open(path, "rb") as f:
        f.seek(rec["data_off"] + s0 * ba)
        raw = f.read(n * ba)
    n = len(raw) // ba
    raw = raw[:n * ba]
    bps = ba // ch
    big = rec.get("container") == "aiff" and rec.get("comp", "NONE") != "sowt"
    tag = rec.get("tag", 1)
    if bps == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        if big:
            v = (b[:, 0] << 16) | (b[:, 1] << 8) | b[:, 2]
        else:
            v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v & 0x800000, v - 0x1000000, v)
        a = v.astype(np.float32) / 8388608.0
    elif bps == 2:
        a = np.frombuffer(raw, ">i2" if big else "<i2").astype(np.float32) / 32768.0
    elif bps == 4:
        if tag == 3:
            a = np.frombuffer(raw, ">f4" if big else "<f4").astype(np.float32)
        else:
            a = np.frombuffer(raw, ">i4" if big else "<i4").astype(np.float32) / 2147483648.0
    elif bps == 8 and tag == 3:
        a = np.frombuffer(raw, ">f8" if big else "<f8").astype(np.float32)
    elif bps == 1:
        if rec.get("container") == "aiff":
            a = np.frombuffer(raw, np.int8).astype(np.float32) / 128.0
        else:
            a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        return np.zeros(0, np.float32)
    a = a.reshape(-1, ch)
    if ch == 1:
        m = a[:, 0]
    elif ch == 2:
        m = a.mean(axis=1)
    elif ch == 4:
        m = a[:, 0]          # ambisonic W / quad front-left
    else:
        m = a[:, :2].mean(axis=1)
    m = np.nan_to_num(m, copy=False)
    return np.ascontiguousarray(m, dtype=np.float32)


def resample(x, sr, target=48000):
    if sr == target or len(x) == 0:
        return x.astype(np.float32)
    n_in = len(x)
    n_out = int(round(n_in * target / float(sr)))
    pad = (-n_in) % 4096
    xp = np.pad(x, (0, pad)) if pad else x
    n_in_p = len(xp)
    n_out_p = int(round(n_in_p * target / float(sr)))
    X = np.fft.rfft(xp)
    nb = n_out_p // 2 + 1
    if nb <= len(X):
        Y = X[:nb]
    else:
        Y = np.zeros(nb, dtype=X.dtype)
        Y[:len(X)] = X
    y = np.fft.irfft(Y, n=n_out_p) * (n_out_p / float(n_in_p))
    return y[:n_out].astype(np.float32)


def plan_windows(dur):
    if dur <= 10.5:
        return [(0.0, min(dur, 10.0))]
    if dur <= 40.0:
        return [(0.0, 10.0), (max(0.0, dur / 2.0 - 5.0), 10.0)]
    return [(min(2.0, dur * 0.02), 10.0), (dur * 0.45 - 5.0, 10.0), (dur * 0.8 - 5.0, 10.0)]


def _peak(x):
    return float(np.max(np.abs(x))) if len(x) else 0.0


def listen_windows(rec, path):
    """Where to listen: up to three 10-second windows -> (plan, samples). Planned spots that land in silence
    (long takes edited with digital silence between pass-bys, gunshots with gaps) move onto the loudest
    stretches of the file, found by a quick scan."""
    dur = float(rec.get("dur") or 0)
    if dur <= 0 and _needs_decoder(rec):
        x, sr = _decode_full(path)
        dur = len(x) / float(sr)
        rec["dur"] = round(dur, 3)
    plan = plan_windows(dur)
    xs = [read_window(rec, path, s, d) for (s, d) in plan]
    if dur <= 10.5 or all(_peak(x) >= QUIET_PEAK for x in xs):
        return plan, xs
    n = int(min(400, max(24, dur * 2)))
    step = dur / n
    probe = min(0.25, step)
    lv = np.zeros(n, np.float64)
    for j in range(n):
        x = read_window(rec, path, j * step, probe)
        if len(x):
            lv[j] = float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
    span = max(1, int(round(10.0 / step)))
    cs = np.concatenate([[0.0], np.cumsum(lv)])
    starts = np.arange(n)
    ends = np.minimum(n, starts + span)
    score = (cs[ends] - cs[starts]) / np.maximum(1, ends - starts)
    chosen = []
    for j in np.argsort(-score, kind="stable"):
        if score[j] <= SILENT_PEAK or len(chosen) >= len(plan):
            break
        s = min(j * step, max(0.0, dur - 10.0))
        if all(abs(s - c) >= 10.0 for c in chosen):
            chosen.append(s)
    if not chosen:
        return plan, xs
    plan = [(s, min(10.0, dur - s)) for s in sorted(chosen)]
    return plan, [read_window(rec, path, s, d) for (s, d) in plan]


def measure(x, sr, dur):
    if x is None or len(x) == 0:
        return {}
    peak = float(np.max(np.abs(x))) + 1e-12
    rms = float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) + 1e-12
    out = {"peak_db": round(20 * np.log10(peak), 1), "rms_db": round(20 * np.log10(rms), 1)}
    hop = max(1, int(sr * 0.05))
    n = len(x) // hop
    if dur < 1.5 or n < 8:
        out["kind"] = "short"
        return out
    env = 20 * np.log10(np.sqrt(np.mean(np.square(x[:n * hop].reshape(n, hop), dtype=np.float64), axis=1)) + 1e-9)
    p10, p90 = np.percentile(env, 10), np.percentile(env, 90)
    q = max(1, n // 4)
    if p90 - p10 < 14:
        out["kind"] = "steady"
    elif env[-q:].mean() < env.max() - 30 and env[:q].max() >= env.max() - 3:
        out["kind"] = "one-shot"
    else:
        out["kind"] = "evolving"
    return out


def waveform_peaks(rec, path, bins=160):
    """Normalized [0..1] display peaks across a sound file, for the player's waveform scrubber."""
    if np is None or bins <= 0 or not os.path.isfile(path):
        return []
    r = dict(rec)
    r.update(rec.get("_a") or {})
    dur = float(r.get("dur") or 0)
    try:
        if not _needs_decoder(r) and r.get("data_off") is not None and r.get("ba") and r.get("frames") and r.get("sr"):
            if dur <= 24.0:
                x = read_window(r, path, 0.0, max(0.1, dur + 0.5))
                if not len(x):
                    return []
                edges = np.linspace(0, len(x), bins + 1, dtype=np.int64)
                pks = np.array([float(np.max(np.abs(x[edges[j]:max(edges[j] + 1, edges[j + 1])]))) for j in range(bins)])
            else:
                step = dur / float(bins)
                probe = min(0.12, step)
                pks = np.zeros(bins, np.float64)
                for j in range(bins):
                    w = read_window(r, path, j * step, probe)
                    if len(w):
                        pks[j] = float(np.max(np.abs(w)))
        else:
            x, _ = _decode_full(path)
            if not len(x):
                return []
            edges = np.linspace(0, len(x), bins + 1, dtype=np.int64)
            pks = np.array([float(np.max(np.abs(x[edges[j]:max(edges[j] + 1, edges[j + 1])]))) for j in range(bins)])
        mx = float(np.max(pks)) if len(pks) else 0.0
        if mx <= 1e-9:
            return [0.04] * bins
        norm = np.power(np.clip(pks / mx, 0.0, 1.0), 0.65)
        return [round(max(0.04, float(v)), 3) for v in norm]
    except Exception:
        return []
    finally:
        forget_decoded()


# --------------------------------------------------------- CLAP features
def _hz_to_mel(f, scale):
    f = np.asarray(f, dtype=np.float64)
    if scale == "htk":
        return 2595.0 * np.log10(1.0 + f / 700.0)
    mels = 3.0 * f / 200.0
    logstep = 27.0 / np.log(6.4)
    return np.where(f >= 1000.0, 15.0 + np.log(np.maximum(f, 1e-10) / 1000.0) * logstep, mels)


def _mel_to_hz(m, scale):
    m = np.asarray(m, dtype=np.float64)
    if scale == "htk":
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)
    freq = 200.0 * m / 3.0
    return np.where(m >= 15.0, 1000.0 * np.exp(np.log(6.4) / 27.0 * (m - 15.0)), freq)


def mel_filter_bank(n_freq, n_mels, fmin, fmax, sr, norm=None, scale="htk"):
    mel_freqs = np.linspace(_hz_to_mel(fmin, scale), _hz_to_mel(fmax, scale), n_mels + 2)
    filt = _mel_to_hz(mel_freqs, scale)
    fft_freqs = np.linspace(0, sr // 2, n_freq)
    diff = np.diff(filt)
    slopes = filt[None, :] - fft_freqs[:, None]
    down = -slopes[:, :-2] / diff[:-1]
    up = slopes[:, 2:] / diff[1:]
    fb = np.maximum(np.zeros(1), np.minimum(down, up))
    if norm == "slaney":
        fb *= (2.0 / (filt[2:n_mels + 2] - filt[:n_mels]))[None, :]
    return fb


def log_mel(wave, fb, n_fft=1024, hop=480):
    win = np.hanning(n_fft + 1)[:-1]
    x = np.pad(wave.astype(np.float64), (n_fft // 2, n_fft // 2), mode="reflect")
    n_frames = 1 + (len(x) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(n_frames)[:, None]
    spec = np.abs(np.fft.rfft(x[idx] * win, n=n_fft, axis=1)) ** 2
    mel = np.maximum(1e-10, spec @ fb)
    return (10.0 * np.log10(mel)).astype(np.float32)


FE_DEFAULTS = {"feature_size": 64, "sampling_rate": 48000, "hop_length": 480, "fft_window_size": 1024,
               "frequency_min": 50, "frequency_max": 14000, "max_length_s": 10,
               "truncation": "rand_trunc", "padding": "repeatpad"}


class Clap:
    """LAION CLAP (larger_clap_general) running on ONNX Runtime."""

    TEXT = "onnx/text_model.onnx"
    AUDIO = "onnx/audio_model.onnx"

    def __init__(self, mdir=None, threads=0, mel_mode=None):
        self.ort = None
        self.mdir = mdir or model_dir()
        self.threads = threads
        self._text = self._audio = None
        self._tok = None
        self.pad_id = 1
        self.cfg = dict(FE_DEFAULTS)
        self.cfg.update(read_json(os.path.join(self.mdir, "preprocessor_config.json"), {}) or {})
        cal = read_json(os.path.join(self.mdir, "calibration.json"), {}) or {}
        self.mel_mode = mel_mode or cal.get("mel_mode") or ("htk" if self.cfg.get("truncation") == "fusion" else "slaney")
        self._fb = {}
        self._qcache = {}
        self._qorder = []
        self._last_text_at = 0.0
        self._sess_lock = threading.RLock()

    @property
    def tok(self):
        with self._sess_lock:
            if self._tok is None:
                from tokenizers import Tokenizer
                t = Tokenizer.from_file(os.path.join(self.mdir, "tokenizer.json"))
                t.no_padding()
                t.enable_truncation(max_length=77)
                pid = t.token_to_id("<pad>")
                self.pad_id = 1 if pid is None else pid
                self._tok = t
            return self._tok

    @staticmethod
    def available(mdir=None):
        mdir = mdir or model_dir()
        if np is None:
            return False
        for p in ("tokenizer.json", Clap.TEXT):
            if not os.path.exists(os.path.join(mdir, p)):
                return False
        try:
            return (importlib.util.find_spec("onnxruntime") is not None
                    and importlib.util.find_spec("tokenizers") is not None)
        except Exception:
            return False

    @staticmethod
    def audio_available(mdir=None):
        return Clap.available(mdir) and os.path.exists(os.path.join(mdir or model_dir(), Clap.AUDIO))

    def _session(self, rel):
        if self.ort is None:
            import onnxruntime as ort
            self.ort = ort
        so = self.ort.SessionOptions()
        so.intra_op_num_threads = self.threads if self.threads else min(2, os.cpu_count() or 2)
        so.inter_op_num_threads = 1
        so.enable_cpu_mem_arena = False
        so.enable_mem_pattern = False
        so.graph_optimization_level = self.ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        return self.ort.InferenceSession(os.path.join(self.mdir, rel), so, providers=["CPUExecutionProvider"])

    @property
    def text_sess(self):
        with self._sess_lock:
            if self._text is None:
                self._text = self._session(self.TEXT)
            self._last_text_at = time.time()
            return self._text

    def release_text(self):
        with self._sess_lock:
            if self._text is not None or self._tok is not None:
                self._text = None
                self._tok = None
                gc.collect()

    def release_idle(self, max_idle=90.0):
        with self._sess_lock:
            if (self._text is not None or self._tok is not None) and self._last_text_at and (time.time() - self._last_text_at) >= max_idle:
                self._text = None
                self._tok = None
                gc.collect()
                return True
        return False

    @property
    def audio_sess(self):
        if self._audio is None:
            self._audio = self._session(self.AUDIO)
        return self._audio

    @staticmethod
    def _pick(sess, outs, want):
        names = [o.name for o in sess.get_outputs()]
        for i, n in enumerate(names):
            if n == want:
                return outs[i]
        for o in outs:
            if o.ndim == 2:
                return o
        return outs[0]

    def embed_text(self, texts, batch=32):
        if len(texts) == 1:
            q0 = texts[0] or ""
            with self._sess_lock:
                hit = self._qcache.get(q0)
                if hit is not None:
                    self._last_text_at = time.time()
                    return hit
        res = []
        with self._sess_lock:
            sess = self.text_sess
            inputs = {i.name for i in sess.get_inputs()}
            for i in range(0, len(texts), batch):
                encs = self.tok.encode_batch([t or "" for t in texts[i:i + batch]])
                L = max(1, max(len(e.ids) for e in encs))
                ids = np.full((len(encs), L), self.pad_id, np.int64)
                mask = np.zeros((len(encs), L), np.int64)
                for j, e in enumerate(encs):
                    ids[j, :len(e.ids)] = e.ids
                    mask[j, :len(e.ids)] = 1
                feeds = {"input_ids": ids, "attention_mask": mask}
                feeds = {k: v for k, v in feeds.items() if k in inputs}
                outs = sess.run(None, feeds)
                res.append(self._pick(sess, outs, "text_embeds"))
        E = np.concatenate(res).astype(np.float32)
        E = E / (np.linalg.norm(E, axis=1, keepdims=True) + 1e-9)
        if len(texts) == 1:
            q0 = texts[0] or ""
            with self._sess_lock:
                if q0 not in self._qcache:
                    self._qcache[q0] = E
                    self._qorder.append(q0)
                    if len(self._qorder) > 128:
                        old = self._qorder.pop(0)
                        self._qcache.pop(old, None)
        return E

    def audio_channels(self):
        if getattr(self, "_chans", None):
            return self._chans
        shp = self.audio_sess.get_inputs()[0].shape
        try:
            self._chans = int(shp[1])
        except Exception:
            self._chans = 4 if self.cfg.get("truncation") == "fusion" else 1
        return self._chans

    def filter_bank(self):
        if self.mel_mode not in self._fb:
            c = self.cfg
            n_freq = c.get("fft_window_size", 1024) // 2 + 1
            if self.mel_mode == "htk":
                fb = mel_filter_bank(n_freq, c["feature_size"], c["frequency_min"], c["frequency_max"],
                                     c["sampling_rate"], None, "htk")
            else:
                fb = mel_filter_bank(n_freq, c["feature_size"], c["frequency_min"], c["frequency_max"],
                                     c["sampling_rate"], "slaney", "slaney")
            self._fb[self.mel_mode] = fb
        return self._fb[self.mel_mode]

    def features(self, w48):
        max_len = int(self.cfg.get("max_length_s", 10) * self.cfg.get("sampling_rate", 48000))
        w = w48 if len(w48) else np.zeros(4800, np.float32)
        if len(w) < max_len:
            w = np.tile(w, int(max_len / len(w)))
            w = np.pad(w, (0, max_len - len(w)))
        else:
            w = w[:max_len]
        mel = log_mel(w, self.filter_bank(), self.cfg.get("fft_window_size", 1024), self.cfg.get("hop_length", 480))
        return mel

    def _run_audio(self, m1):
        sess = self.audio_sess
        inp = sess.get_inputs()
        m = np.repeat(m1, 4, axis=1) if self.audio_channels() == 4 else m1
        feeds = {inp[0].name: m.astype(np.float32)}
        for extra in inp[1:]:
            if "longer" in extra.name:
                feeds[extra.name] = np.zeros((m.shape[0], 1), dtype=bool)
        return self._pick(sess, sess.run(None, feeds), "audio_embeds")

    def embed_mels(self, mels, batch=8):
        res = []
        for i in range(0, len(mels), batch):
            m1 = np.stack(mels[i:i + batch])[:, None]
            try:
                res.append(self._run_audio(m1))
            except Exception:
                if getattr(self, "_chans_checked", False):
                    raise
                self._chans = 1 if self.audio_channels() == 4 else 4
                res.append(self._run_audio(m1))
            self._chans_checked = True
        E = np.concatenate(res).astype(np.float32)
        return E / (np.linalg.norm(E, axis=1, keepdims=True) + 1e-9)


# ----------------------------------------------------------------- the index
def label_text(r):
    """What the file claims to be: used for text embeddings and the label check."""
    parts = [clean_label(r.get("label_name") or r.get("name", ""))]
    for d in (r.get("desc") or [])[:2] + (r.get("title") or [])[:1]:
        d2 = clean_label(d) if len(d) < 200 else d[:200]
        if d2 and d2.lower() not in " ".join(parts).lower():
            parts.append(d2)
    if r.get("library"):
        parts.append(r["library"])
    s = ". ".join(p for p in parts if p)
    return s[:300]


def label_key(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def doc_terms(r):
    toks = []

    def add(text, w):
        t = terms(text)
        toks.extend(t * w)

    add(r.get("name", ""), 3)
    add(" ".join(r.get("desc") or []), 2)
    add(" ".join(r.get("title") or []), 2)
    add(" ".join(r.get("kw") or []), 2)
    add(" ".join(r.get("cat") or []), 2)
    add(r.get("library", ""), 1)
    add(r.get("supplier", ""), 1)
    add(r.get("pack", ""), 1)
    add(r.get("libdesc", ""), 1)
    add(" ".join(r.get("heard") or []), 1)
    add(" ".join(r.get("tags") or []), 3)
    add(r.get("kind", ""), 1)
    return toks


_INTERN_STR_FIELDS = ("ext", "container", "collection", "bundle", "pack", "supplier", "library", "libdesc", "url", "kind", "loc")


def _intern_record(r):
    """Deduplicate repeated dict keys and vendor/pack/tag strings across tens of thousands of sound records."""
    out = {}
    for k, v in r.items():
        ik = sys.intern(k) if isinstance(k, str) else k
        if ik in _INTERN_STR_FIELDS and isinstance(v, str):
            out[ik] = sys.intern(v)
        elif ik in ("heard", "tags", "mus") and isinstance(v, list):
            out[ik] = [sys.intern(x) if isinstance(x, str) else x for x in v]
        elif ik == "_a" and isinstance(v, dict):
            out[ik] = {sys.intern(ak) if isinstance(ak, str) else ak: (sys.intern(av) if isinstance(av, str) else av) for ak, av in v.items()}
        else:
            out[ik] = v
    return out


class BM25(object):
    def __init__(self, docs, k1=1.3, b=0.55):
        self.k1, self.b = k1, b
        self.N = len(docs)
        raw_post = {}
        self.dl = array.array("I", (len(d) for d in docs))
        self.avgdl = (sum(self.dl) / float(self.N)) if self.N else 1.0
        for i, d in enumerate(docs):
            tf = {}
            for t in d:
                tf[t] = tf.get(t, 0) + 1
            hi = i << 8
            for t, c in tf.items():
                it = sys.intern(t)
                lst = raw_post.get(it)
                if lst is None:
                    lst = array.array("I")
                    raw_post[it] = lst
                lst.append(hi | (c if c < 255 else 255))
        self.post = raw_post
        self.idf = {t: max(0.05, math.log(1 + (self.N - len(p) + 0.5) / (len(p) + 0.5)))
                    for t, p in self.post.items()}
        self.vocab = sorted(self.post)

    def expand(self, t):
        if t in self.post:
            return [t]
        if len(t) < 3:
            return []
        i = bisect.bisect_left(self.vocab, t)
        out = []
        while i < len(self.vocab) and self.vocab[i].startswith(t) and len(out) < 12:
            out.append(self.vocab[i])
            i += 1
        return out

    def score(self, qterms):
        sc = {}
        k1, b, avgdl, dl = self.k1, self.b, self.avgdl, self.dl
        k1_p1 = k1 + 1.0
        one_m_b = 1.0 - b
        b_inv = b / avgdl
        for qt in qterms:
            for t in self.expand(qt):
                idf = self.idf[t] * (1.0 if t == qt else 0.6)
                for packed in self.post[t]:
                    i = packed >> 8
                    c = packed & 255
                    den = c + k1 * (one_m_b + dl[i] * b_inv)
                    sc[i] = sc.get(i, 0.0) + idf * c * k1_p1 / den
        return sc


def lrel(r):
    """A record's path inside its own location (what's stored on disk)."""
    return r.get("lrel") or r["rel"]


class Index(object):
    """Loads base + per-machine changes, answers searches.

    sources: the locations to search together, each {"key", "root", "idx"}. With more than one location (or any
    named one), each record's rel becomes "<key>/<path in its location>", with the original kept as lrel and the
    key as loc, so paths stay unique and the folder filter works across drives. The files on disk never change."""

    def __init__(self, idx=None, root=None, with_clap=True, sources=None):
        if sources is None:
            sources = [{"key": "", "root": root or library_root(), "idx": idx or index_dir()}]
        self.sources = [dict(s, key=s.get("key") or "") for s in sources]
        self.by_key = {s["key"]: s for s in self.sources}
        self.multi = any(s["key"] for s in self.sources)
        self.idx = self.sources[0]["idx"] if self.sources else (idx or "")
        self.root = self.sources[0]["root"] if self.sources else (root or "")
        self.clap = None
        self.load()
        if with_clap and Clap.available():
            try:
                self.clap = Clap()
            except Exception:
                self.clap = None
        self.classify()

    # --- loading
    def _layers(self):
        return layer_dirs(self.idx)

    def current_signature(self):
        """Changes whenever any machine writes to any of the indexes this search covers."""
        if len(self.sources) == 1 and not self.multi:
            return index_signature(self.sources[0]["idx"])
        h = hashlib.sha1()
        for src in self.sources:
            h.update(("%s|%s|%s\n" % (src["key"], src["idx"], index_signature(src["idx"]))).encode("utf-8", "replace"))
        return h.hexdigest()

    def load(self):
        self.signature = self.current_signature()
        self.updated_at = 0.0
        self.meta = {}
        recs = {}
        akeys, amats, tkeys, tmats = [], [], [], []
        notes = {}
        kinds = []
        for src in self.sources:
            key, idx = src["key"], src["idx"]
            for layer in layer_dirs(idx):
                st = read_json(os.path.join(layer, "state.json"), {}) or {}
                self.updated_at = max(self.updated_at, float(st.get("updated_at") or 0))
            try:
                self.updated_at = max(self.updated_at, os.path.getmtime(os.path.join(idx, "base", "files.jsonl")))
            except OSError:
                pass
            if not self.meta:
                self.meta = read_json(os.path.join(idx, "base", "meta.json"), {}) or {}
            srecs = {}
            for layer in layer_dirs(idx):
                for r in read_jsonl(os.path.join(layer, "files.jsonl")):
                    srecs[r["rel"]] = _intern_record(r)
                for rel in read_json(os.path.join(layer, "removed.json"), []) or []:
                    srecs.pop(rel, None)
                for n in read_jsonl(os.path.join(layer, "notes.jsonl")):
                    if key and n.get("rel"):
                        n = dict(n, rel=key + "/" + n["rel"])
                    if n.get("kind"):
                        kinds.append(n)
                    else:
                        notes.setdefault(n.get("fp") or n.get("rel"), []).append(n)
                if np is not None:
                    k = read_json(os.path.join(layer, "audio_keys.json"))
                    m = load_matrix(os.path.join(layer, "audio.npy"), dtype=np.float16)
                    if k and m is not None and len(k) == len(m):
                        bad = not_heard(k, m)
                        if bad:
                            keep = [j for j, x in enumerate(k) if x not in bad]
                            k, m = [k[j] for j in keep], m[keep]
                        akeys.append(k)
                        amats.append(m)
                    k = read_json(os.path.join(layer, "text_keys.json"))
                    m = load_matrix(os.path.join(layer, "text.npy"), dtype=np.float16)
                    if k and m is not None and len(k) == len(m):
                        tkeys.append(k)
                        tmats.append(m)
            for rel, r in srecs.items():
                if key:
                    r[sys.intern("lrel")], r[sys.intern("loc")], r[sys.intern("rel")] = rel, sys.intern(key), key + "/" + rel
                recs[r["rel"]] = r
        self.recs = sorted(recs.values(), key=lambda r: r["rel"].lower())
        recs.clear()
        # "show in music / sound effects / both", set by hand; the latest word on a sound wins
        self.kind_set = {}
        for n in sorted(kinds, key=lambda n: n.get("at") or 0):
            for key in (n.get("fp"), n.get("rel")):
                if key:
                    self.kind_set[key] = n["kind"]
        for r in self.recs:
            ns = sorted(notes.get(r.get("fp"), []) + notes.get(r.get("rel"), []), key=lambda n: n.get("at") or 0)
            for n in ns:
                if n.get("untag"):
                    if n["untag"] in r.get("tags", []):
                        r["tags"].remove(n["untag"])
                elif n.get("tag") and n["tag"] not in r.setdefault("tags", []):
                    r["tags"].append(n["tag"])
        self.by_rel = {r["rel"]: i for i, r in enumerate(self.recs)}
        self.rows_of = {}
        for i, r in enumerate(self.recs):
            self.rows_of.setdefault(r.get("loc") or "", []).append(i)
        self.bm25 = BM25([doc_terms(r) for r in self.recs])
        self.A = self.T = None
        self.has_audio = None
        if np is not None and self.recs:
            n_recs = len(self.recs)
            if amats:
                fp_rows = {}
                for i, r in enumerate(self.recs):
                    fp = r.get("fp")
                    if fp:
                        fp_rows.setdefault(fp, []).append(i)
                dim = amats[0].shape[1]
                A = np.zeros((n_recs, dim), np.float16)
                has = np.zeros(n_recs, bool)
                for ks, m in zip(akeys, amats):
                    for j, k in enumerate(ks):
                        idxs = fp_rows.get(k)
                        if idxs:
                            row_v = m[j]
                            for idx_r in idxs:
                                A[idx_r] = row_v
                                has[idx_r] = True
                if has.any():
                    self.A, self.has_audio = A, has
                del fp_rows
            if tmats:
                lk_rows = {}
                for i, r in enumerate(self.recs):
                    lk = r.get("lk")
                    if lk:
                        lk_rows.setdefault(lk, []).append(i)
                dim = tmats[0].shape[1]
                T = np.zeros((n_recs, dim), np.float16)
                any_t = False
                for ks, m in zip(tkeys, tmats):
                    for j, k in enumerate(ks):
                        idxs = lk_rows.get(k)
                        if idxs:
                            any_t = True
                            row_v = m[j]
                            for idx_r in idxs:
                                T[idx_r] = row_v
                if any_t:
                    self.T = T
                del lk_rows
            akeys.clear(); amats.clear(); tkeys.clear(); tmats.clear()
        gc.collect()

    # --- helpers
    def path(self, r):
        if self.multi:
            src = self.by_key.get(r.get("loc") or "")
            if src is not None:
                return os.path.join(src["root"], *lrel(r).split("/"))
        return os.path.join(self.root, *r["rel"].split("/"))

    def source_of(self, r):
        return self.by_key.get(r.get("loc") or "") or (self.sources[0] if self.sources else None)

    def classify(self):
        """Sort every sound into 'sfx', 'music' or 'both' (shows in both modes), and note how:
        'set' by hand, 'folder' (a MUSIC / soundtrack folder, or music words inside an SFX folder),
        'name' (song / music in the file name) or 'ear' (it sounds like music to the listening model)."""
        n = len(self.recs)
        margin = tagsim = None
        if n and np is not None and self.clap is not None and self.A is not None:
            try:
                P = _prompt_vectors(self.clap)
                margin = _dot_fp16(self.A, P["music"].T).max(1) - _dot_fp16(self.A, P["sfx"].T).max(1)
                tagsim = _dot_fp16(self.A, P["tags"].T)
            except Exception:
                margin = tagsim = None
        for i, r in enumerate(self.recs):
            for k in ("type", "type_how", "mus"):
                r.pop(k, None)
            parts = lrel(r).split("/")  # a location's own folder name says nothing about its sounds
            f_music, f_sfx = _folder_says(parts[:-1])
            heard = margin is not None and bool(self.has_audio[i])
            dur = r.get("dur") or 0
            o = self.kind_set.get(r.get("fp")) or self.kind_set.get(r["rel"])
            if o in ("music", "sfx", "both"):
                t, how = o, "set"
            elif f_music:
                t, how = ("both" if f_sfx else "music"), "folder"
            elif _tok(r.get("name")) & (MUSIC_WORDS | {"song"}):
                t, how = "both", "name"
            elif heard and dur >= MUSIC_MIN_SECS and margin[i] > (MUSIC_BY_EAR_IN_SFX if f_sfx else MUSIC_BY_EAR):
                t, how = ("music" if dur >= MUSIC_ONLY_SECS and not f_sfx else "both"), "ear"
            else:
                t, how = "sfx", "auto"
            r["type"], r["type_how"] = t, how
        if tagsim is not None:
            mi = [i for i, r in enumerate(self.recs) if r["type"] != "sfx" and self.has_audio[i]]
            if len(mi) >= 3:
                sub = tagsim[mi]
                z = (sub - sub.mean(0)) / (sub.std(0) + 1e-6)
                for row, i in enumerate(mi):
                    top = np.argsort(-z[row])[:3]
                    self.recs[i]["mus"] = [MUSIC_TAGS[j] for j in top if z[row, j] > 0.8] or [MUSIC_TAGS[top[0]]]
        self.n_music = sum(1 for r in self.recs if r["type"] != "sfx")
        self.n_sfx = sum(1 for r in self.recs if r["type"] != "music")

    def _filter(self, r, f):
        if not f:
            return True
        m = f.get("mode")
        if m == "music" and r.get("type", "sfx") == "sfx":
            return False
        if m == "sfx" and r.get("type") == "music":
            return False
        d = r.get("dur", 0) or 0
        if f.get("dur_min") is not None and d < f["dur_min"]:
            return False
        if f.get("dur_max") is not None and d > f["dur_max"]:
            return False
        ch = f.get("ch")
        if ch == "mono" and r.get("ch") != 1:
            return False
        if ch == "stereo" and r.get("ch") != 2:
            return False
        if ch == "multi" and (r.get("ch") or 0) < 3:
            return False
        if f.get("bundle") and r.get("bundle") != f["bundle"]:
            return False
        if f.get("loc") and (r.get("loc") or "") != f["loc"]:
            return False
        if f.get("folder") and not r["rel"].startswith(f["folder"].rstrip("/") + "/"):
            return False
        if f.get("kind") and r.get("kind") != f["kind"]:
            return False
        return True

    def search(self, q, k=40, filters=None, explain=False):
        q = (q or "").strip()
        n = len(self.recs)
        if not n:
            return []
        rankings = []
        elig = None
        if filters and np is not None:
            elig = np.array([self._filter(r, filters) for r in self.recs], bool)
        bm = self.bm25.score(terms(q)) if q else {}
        if bm and elig is not None:
            bm = {i: v for i, v in bm.items() if elig[i]}
        if bm:
            rankings.append((1.0, sorted(bm, key=bm.get, reverse=True)[:400]))
        sims_a = sims_t = None
        if q and self.clap is not None and (self.A is not None or self.T is not None):
            qtext = q
            if (filters or {}).get("mode") == "music" and not _tok(q) & {"music", "song", "songs", "track", "score", "soundtrack"}:
                qtext = q + " music"
            try:
                qv = self.clap.embed_text([qtext])[0]
                if self.A is not None:
                    sims_a = _dot_fp16(self.A, qv)
                    sims_a[~self.has_audio] = -1.0
                    if elig is not None:
                        sims_a[~elig] = -2.0
                    rankings.append((1.15, list(np.argsort(-sims_a)[:400])))
                if self.T is not None:
                    sims_t = _dot_fp16(self.T, qv)
                    if elig is not None:
                        sims_t[~elig] = -2.0
                    rankings.append((0.55, list(np.argsort(-sims_t)[:400])))
            except Exception:
                pass
        if not rankings:
            if q:
                return []
            order = list(range(n))
        else:
            fused = {}
            for w, rk in rankings:
                for pos, i in enumerate(rk):
                    fused[int(i)] = fused.get(int(i), 0.0) + w / (50.0 + pos)
            order = sorted(fused, key=fused.get, reverse=True)
        out = []
        for i in order:
            r = self.recs[i]
            if not self._filter(r, filters):
                continue
            item = {"i": int(i)}
            if explain:
                item["kw"] = round(bm.get(i, 0.0), 3)
                if sims_a is not None:
                    item["sound"] = round(float(sims_a[i]), 3)
                if sims_t is not None:
                    item["label"] = round(float(sims_t[i]), 3)
            out.append(item)
            if len(out) >= k:
                break
        return out

    def similar(self, i, k=30, filters=None):
        if self.A is None or not self.has_audio[i]:
            return []
        s = _dot_fp16(self.A, self.A[i].astype(np.float32))
        s[~self.has_audio] = -1
        s[i] = -2
        out = []
        for j in np.argsort(-s):
            if not self._filter(self.recs[j], filters):
                continue
            out.append({"i": int(j), "sound": round(float(s[j]), 3)})
            if len(out) >= k:
                break
        return out

    def stats(self):
        return {
            "files": len(self.recs),
            "with_audio": int(self.has_audio.sum()) if self.has_audio is not None else 0,
            "semantic": self.clap is not None,
            "kinds": {"sfx": getattr(self, "n_sfx", len(self.recs)), "music": getattr(self, "n_music", 0)},
            "built_at": self.meta.get("built_at"),
            "updated_at": self.updated_at,
            "library_root": self.root,
            "locations": len(self.sources),
        }


def folder_tree(recs, mode=None, loc=None):
    """Folders and their subfolders, with sound counts, for the folder filter. A leading SFX / MUSIC folder is
    looked through, so the list starts at the vendors. Paths stay real, so filtering still works. With several
    locations, each folder knows its location (loc), and loc limits the list to one."""
    top = {}
    for r in recs:
        if mode == "music" and r.get("type", "sfx") == "sfx":
            continue
        if mode == "sfx" and r.get("type") == "music":
            continue
        if loc and (r.get("loc") or "") != loc:
            continue
        lr = lrel(r)
        pre = (r["loc"] + "/") if r.get("loc") else ""
        parts = lr.split("/")
        cut = len(parts) - len(content_parts(lr))
        if len(parts) - cut < 2:
            continue
        key = pre + "/".join(parts[:cut + 1])
        t = top.setdefault(key, {"name": parts[cut], "n": 0, "kids": {}, "loc": r.get("loc") or ""})
        t["n"] += 1
        if len(parts) - cut >= 3:
            t["kids"][parts[cut + 1]] = t["kids"].get(parts[cut + 1], 0) + 1
    out = []
    for key in sorted(top, key=lambda x: (top[x]["name"].lower(), top[x]["loc"].lower())):
        t = top[key]
        kids = [{"path": key + "/" + k, "name": k.strip(), "n": n} for k, n in sorted(t["kids"].items(), key=lambda kv: kv[0].lower())]
        out.append({"path": key, "name": t["name"], "n": t["n"], "loc": t["loc"],
                    "kids": kids if len(kids) > 1 or (kids and kids[0]["n"] != t["n"]) else kids})
    return out


def index_signature(idx=None):
    """Changes whenever any machine (or Claude) writes to the index."""
    parts = []
    for layer in layer_dirs(idx):
        for name in ("files.jsonl", "removed.json", "notes.jsonl", "audio_keys.json", "text_keys.json", "state.json"):
            p = os.path.join(layer, name)
            try:
                st = os.stat(p)
                parts.append((p, st.st_size, int(st.st_mtime)))
            except OSError:
                pass
    return hashlib.sha1(repr(parts).encode("utf-8", "replace")).hexdigest()


def _synced_at(layer):
    """When this layer was last brought fully up to date by an update. Tags and music/sfx fixes don't count, so a
    machine that only tagged something doesn't jump ahead of a newer update from another machine."""
    st = read_json(os.path.join(layer, "state.json"), {}) or {}
    if st.get("synced_at"):
        return float(st["synced_at"])
    try:
        return os.path.getmtime(os.path.join(layer, "files.jsonl"))
    except OSError:
        return float(st.get("updated_at") or 0)


_SILENCE = {}


def silence_vector():
    """What the listening model hears in pure silence (saved next to the model the first time it listens)."""
    if np is None:
        return None
    p = os.path.join(model_dir(), "silence.npy")
    try:
        key = (p, os.path.getmtime(p))
    except OSError:
        return None
    hit = _SILENCE.get("v")
    if hit and hit[0] == key:
        return hit[1]
    try:
        v = np.load(p).astype(np.float32).ravel()
        v = v / (np.linalg.norm(v) + 1e-9)
    except Exception:
        return None
    _SILENCE["v"] = (key, v)
    return v


def ensure_silence_vector(clap):
    v = silence_vector()
    if v is not None:
        return v
    v = clap.embed_mels([clap.features(np.zeros(480000, np.float32))])[0].astype(np.float32)
    try:
        tmp = os.path.join(model_dir(), "silence-%s.part.npy" % host_id())
        np.save(tmp, v)
        os.replace(tmp, os.path.join(model_dir(), "silence.npy"))
        return silence_vector()
    except OSError:
        return v / (np.linalg.norm(v) + 1e-9)


def sounds_silent(v, s=None):
    """True when an embedding is non-finite or is the model's picture of silence."""
    if not np.all(np.isfinite(v)):
        return True
    s = silence_vector() if s is None else s
    return s is not None and float(np.dot(v, s)) > SILENCE_COS


def not_heard(keys, M):
    """Listening data that isn't real listening: non-finite, or silence (what an empty or failed decode made).
    Files with only this count as not listened to, so they get another go."""
    bad = set()
    if np is None or M is None or not len(keys):
        return bad
    M = np.asarray(M, np.float32)
    ok = np.all(np.isfinite(M), axis=1)
    s = silence_vector()
    sil = (np.where(ok[:, None], M, 0) @ s > SILENCE_COS) if s is not None else np.zeros(len(M), bool)
    for k, good, z in zip(keys, ok, sil):
        if not good or z:
            bad.add(k)
    return bad


_FAILED = {}


def failed_listens(idx=None):
    """Files the current listening code tried and couldn't hear, on any machine (fingerprints). Failures
    under older code don't count: those files get one more try."""
    out = set()
    for layer in layer_dirs(idx):
        p = os.path.join(layer, "work", "measures.jsonl")
        try:
            st = os.stat(p)
        except OSError:
            continue
        key = (st.st_mtime, st.st_size)
        hit = _FAILED.get(p)
        if not hit or hit[0] != key:
            fps = {row["fp"] for row in read_jsonl(p)
                   if row.get("error") and row.get("fp") and row.get("lv") == LISTEN_VERSION}
            hit = _FAILED[p] = (key, fps)
        out |= hit[1]
    return out


def layer_dirs(idx=None):
    """base first, then each machine's changes, oldest update first (later layers win)."""
    idx = idx or index_dir()
    out = [os.path.join(idx, "base")]
    hosts = os.path.join(idx, "hosts")
    if os.path.isdir(hosts):
        hs = [os.path.join(hosts, h) for h in os.listdir(hosts) if os.path.isdir(os.path.join(hosts, h))]
        out += sorted(hs, key=lambda d: (_synced_at(d), d))
    return out


def damaged_signatures(idx=None):
    out = {}
    for layer in layer_dirs(idx):
        for d in read_jsonl(os.path.join(layer, "work", "damaged.jsonl")):
            if "FileNotFound" in (d.get("reason") or ""):
                continue
            out[d["rel"]] = (d.get("fsize"), d.get("mtime"))
    return out


def find_changes(ix, key=None):
    """Compare the folders on disk with the index. Cheap: names, sizes and dates only. key: which location
    (the only one when the index covers a single folder)."""
    src = ix.by_key.get(key or "") if key is not None else (ix.sources[0] if ix.sources else None)
    if src is None:
        return {"ok": False, "error": "unknown location", "new": 0, "changed": 0, "removed": 0,
                "unlistened": 0, "on_disk": 0, "sig": ""}
    root, idx = src["root"], src["idx"]
    rows = ix.rows_of.get(src["key"], []) if ix.multi else range(len(ix.recs))
    known = {lrel(ix.recs[i]): (ix.recs[i].get("fsize"), ix.recs[i].get("mtime")) for i in rows}
    dmg = damaged_signatures(idx)
    if not os.path.isdir(root):
        return {"ok": False, "error": "library folder not found", "new": 0, "changed": 0, "removed": 0,
                "unlistened": 0, "on_disk": 0, "sig": ""}
    audio, _ = walk_library(root)
    new, changed, seen = [], [], set()
    sig = hashlib.sha1()
    for a in audio:
        rel = rel_of(a, root)
        seen.add(rel)
        try:
            st = os.stat(a)
        except OSError:
            continue
        cur = (st.st_size, int(st.st_mtime))
        k = known.get(rel)
        if k is None:
            if dmg.get(rel) == cur:
                continue
            new.append(rel)
        elif tuple(k) != cur:
            changed.append(rel)
        else:
            continue
        sig.update(("%s|%d|%d\n" % (rel, cur[0], cur[1])).encode("utf-8", "replace"))
    removed = [rel for rel in known if rel not in seen]
    sig.update(("removed:%d" % len(removed)).encode())
    where = {}
    for rel in new:
        top = content_parts(rel)[0] if "/" in rel else "(top level)"
        where[top] = where.get(top, 0) + 1
    if ix.has_audio is not None:
        failed = failed_listens(idx)
        unl = sum(1 for i in rows if not ix.has_audio[i] and ix.recs[i].get("fp") not in failed)
    else:
        unl = len(known)
    return {"ok": True, "new": len(new), "changed": len(changed), "removed": len(removed), "unlistened": unl,
            "on_disk": len(audio), "indexed": len(known), "where": sorted(where.items(), key=lambda kv: -kv[1])[:6],
            "sample": new[:6], "sig": sig.hexdigest()}


LOCK_STALE = 300


def _lock_path(idx=None):
    d = idx or index_dir()
    base = os.path.join(d, "sync.lock")
    try:
        if os.path.isdir(d) and "sync.lock" in os.listdir(d):
            os.lstat(base)
    except OSError:
        return os.path.join(d, "sync_2.lock")
    return base


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def lock_holder(idx=None):
    """Who is updating the index right now (None if nobody)."""
    cur = read_json(_lock_path(idx))
    if not cur or not cur.get("host") or time.time() - cur.get("beat", 0) > LOCK_STALE:
        return None
    if cur.get("host") == host_id() and (cur.get("pid") == os.getpid() or not _pid_alive(cur.get("pid"))):
        return None
    return cur


def acquire_lock():
    held = lock_holder()
    if held:
        return held
    write_json(_lock_path(), {"host": host_id(), "pid": os.getpid(), "started": time.time(), "beat": time.time()})
    return None


def beat_lock():
    cur = read_json(_lock_path()) or {}
    if cur.get("host") == host_id() and cur.get("pid") == os.getpid():
        cur["beat"] = time.time()
        write_json(_lock_path(), cur)


def release_lock():
    cur = read_json(_lock_path()) or {}
    if cur.get("host") == host_id() and cur.get("pid") == os.getpid():
        try:
            os.remove(_lock_path())
        except OSError:
            write_json(_lock_path(), {"released": True, "beat": 0})


def public_record(r, path=None):
    keep = ("rel", "name", "ext", "library", "supplier", "bundle", "pack", "dur", "sr", "ch", "bits",
            "kind", "heard", "tags", "check", "peak_db", "libdesc", "url", "type", "type_how", "mus", "loc")
    out = {k: r.get(k) for k in keep if r.get(k) not in (None, "", [])}
    d = (r.get("desc") or []) + (r.get("title") or [])
    if d:
        out["desc"] = d[0]
    if path:
        out["path"] = path
    return out


# ------------------------------------------------------------------ Editor's Cut: waveform hit isolation & sub-clip / pitch rendering (v1.4)
def auto_isolate_hit(peaks, total_dur, around_sec=None):
    """Isolate a single sound variation or impact hit around `around_sec` from 160 normalized waveform bars.
    Returns (start_sec, end_sec) with a crisp pre-roll and natural decay tail so multi-take WAVs trim in 1 click."""
    dur = max(0.05, float(total_dur or 0.0))
    if not peaks or len(peaks) < 6 or dur <= 0.35:
        return (0.0, round(dur, 3))
    n = len(peaks)
    dt = dur / float(n)
    arr = [max(0.0, float(x)) for x in peaks]
    if around_sec is None:
        center = max(range(n), key=lambda k: arr[k])
    else:
        c0 = max(0, min(n - 1, int(round((float(around_sec) / dur) * n))))
        rad = max(3, int(round(0.10 * n)))
        lo, hi = max(0, c0 - rad), min(n, c0 + rad + 1)
        center = max(range(lo, hi), key=lambda k: arr[k])

    pk = max(0.05, arr[center])
    atk_floor = max(0.045, pk * 0.11)
    tail_floor = max(0.035, pk * 0.075)

    i0 = center
    quiet = 0
    while i0 > 0:
        if arr[i0 - 1] < atk_floor:
            quiet += 1
            if quiet >= 2:
                break
        else:
            quiet = 0
        i0 -= 1

    i1 = center + 1
    quiet = 0
    max_bars = max(8, int(round(min(8.0, dur) / max(0.005, dt))))
    while i1 < n and (i1 - i0) < max_bars:
        if arr[i1] < tail_floor:
            quiet += 1
            if quiet >= 3:
                break
        else:
            quiet = 0
        i1 += 1

    t_in = max(0.0, i0 * dt - 0.04)
    t_out = min(dur, i1 * dt + 0.10)
    if t_out - t_in < min(dur, 0.24):
        mid = (t_in + t_out) * 0.5
        t_in = max(0.0, mid - 0.14)
        t_out = min(dur, t_in + 0.28)
    return (round(t_in, 3), round(t_out, 3))


def _safe_clip_stem(name):
    s = re.sub(r"[^\w\-\. ]+", "_", str(name or "Sound")).strip(" ._")
    s = re.sub(r"\s+", "_", s)
    return (s[:72] or "Sound")


def render_subclip(rec, src_path, out_dir, start_s=None, end_s=None, semitones=0.0):
    """Render a stereo/multichannel-preserving sub-clip and/or varispeed pitch variation into `out_dir` as a
    click-free 24-bit/16-bit PCM WAV. Never modifies `src_path`."""
    if np is None:
        raise RuntimeError("NumPy is required to render trimmed or pitched sub-clips.")
    try:
        import soundfile as sf
    except Exception as e:
        raise RuntimeError("soundfile is required to render sub-clips (%s)." % e)
    if not src_path or not os.path.isfile(src_path):
        raise FileNotFoundError("Source sound file not found: %s" % src_path)

    os.makedirs(out_dir, exist_ok=True)
    semi = round(max(-12.0, min(12.0, float(semitones or 0.0))), 2)

    tmp_decoded = None
    read_path = src_path
    try:
        try:
            info = sf.info(read_path)
        except Exception:
            # Compressed m4a/aac fallback via macOS built-in afconvert or ffmpeg
            tmp_decoded = os.path.join(tempfile.gettempdir(), "sfx-subdec-%d-%d.wav" % (os.getpid(), threading.get_ident()))
            converted = False
            if os.path.exists("/usr/bin/afconvert"):
                rc = subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI24", src_path, tmp_decoded],
                                    capture_output=True, timeout=45)
                converted = (rc.returncode == 0 and os.path.isfile(tmp_decoded))
            ffmpeg_bin = find_ffmpeg()
            if not converted and ffmpeg_bin:
                rc = subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-i", src_path, "-c:a", "pcm_s24le", tmp_decoded],
                                    capture_output=True, timeout=45, **subproc_kw())
                converted = (rc.returncode == 0 and os.path.isfile(tmp_decoded))
            if not converted:
                raise RuntimeError("Couldn't decode audio container for sub-clip rendering.")
            read_path = tmp_decoded
            info = sf.info(read_path)

        sr = int(info.samplerate)
        total_frames = int(info.frames)
        total_dur = total_frames / float(max(1, sr))

        t0 = 0.0 if start_s is None else max(0.0, min(total_dur, float(start_s)))
        t1 = total_dur if end_s is None else max(t0, min(total_dur, float(end_s)))
        if t1 - t0 < 0.03:
            t1 = min(total_dur, t0 + 0.08)

        is_trimmed = (t0 > 0.005) or (t1 < total_dur - 0.005)
        is_pitched = abs(semi) >= 0.05

        stem = _safe_clip_stem((rec or {}).get("name") or os.path.splitext(os.path.basename(src_path))[0])
        tags = []
        if is_trimmed:
            tags.append("%.2f-%.2fs" % (t0, t1))
        if is_pitched:
            tags.append("%s%gst" % ("+" if semi > 0 else "", semi))
        out_name = ("%s__%s.wav" % (stem, "_".join(tags))) if tags else ("%s.wav" % stem)
        out_path = os.path.join(out_dir, out_name)

        if os.path.isfile(out_path) and os.path.getsize(out_path) > 64:
            out_info = sf.info(out_path)
            return {
                "path": out_path,
                "name": out_name,
                "dur": round(out_info.frames / float(max(1, out_info.samplerate)), 3),
                "sr": int(out_info.samplerate),
                "ch": int(out_info.channels),
                "trimmed": is_trimmed,
                "semitones": semi,
            }

        f0 = max(0, min(total_frames - 1, int(round(t0 * sr))))
        f1 = max(f0 + 1, min(total_frames, int(round(t1 * sr))))
        pcm, _ = sf.read(read_path, start=f0, stop=f1, dtype="float32", always_2d=True)
        if len(pcm) == 0:
            raise RuntimeError("Selected waveform region is empty.")

        if is_pitched:
            rate = 2.0 ** (semi / 12.0)
            n_in = pcm.shape[0]
            grid = np.arange(0.0, max(1.0, n_in - 1.0), rate, dtype=np.float64)
            xp = np.arange(n_in, dtype=np.float64)
            chans = [np.interp(grid, xp, pcm[:, c]).astype(np.float32) for c in range(pcm.shape[1])]
            pcm = np.stack(chans, axis=1)

        # Click-free cosine micro-fades (4 ms in, 8 ms out) whenever sliced inside a file
        n_out = pcm.shape[0]
        fi = min(n_out // 3, max(1, int(round(0.004 * sr)))) if t0 > 0.005 else 0
        fo = min(n_out // 3, max(1, int(round(0.008 * sr)))) if t1 < total_dur - 0.005 else 0
        if fi > 1:
            w_in = (0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fi, dtype=np.float32)))).reshape(-1, 1)
            pcm[:fi] *= w_in
        if fo > 1:
            w_out = (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fo, dtype=np.float32)))).reshape(-1, 1)
            pcm[-fo:] *= w_out

        bits = int((rec or {}).get("bits") or 24)
        subtype = "PCM_24" if bits >= 24 else "PCM_16"
        tmp_out = "%s.tmp-%d-%d.wav" % (out_path, os.getpid(), threading.get_ident())
        sf.write(tmp_out, np.clip(pcm, -1.0, 1.0), sr, subtype=subtype)
        os.replace(tmp_out, out_path)
        return {
            "path": out_path,
            "name": out_name,
            "dur": round(n_out / float(sr), 3),
            "sr": sr,
            "ch": int(pcm.shape[1]),
            "trimmed": is_trimmed,
            "semitones": semi,
        }
    finally:
        if tmp_decoded and os.path.exists(tmp_decoded):
            try:
                os.remove(tmp_decoded)
            except OSError:
                pass
