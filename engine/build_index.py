#!/usr/bin/env python3
"""Search FX by NeoMyth.AI: build or update the index.

    python3 build_index.py scan      [--budget S]   read headers, metadata, tracklists
    python3 build_index.py audio     [--budget S]   listen: CLAP embeddings + measurements
    python3 build_index.py finalize  [--budget S]   label embeddings, tags, label check, reports
    python3 build_index.py all                      run every stage to completion
    python3 build_index.py update                   (any Mac) index only new/changed files

The first full build writes index/base. `update` writes only this machine's
changes to index/hosts/<machine>/, so two Macs never write the same file.
Every stage is resumable: stop it at any time and run it again.
"""

import argparse
import hashlib
import json
import os
import random
import re
import signal
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sfxlib as L  # noqa: E402
from sfxlib import np  # noqa: E402

ROOT = L.library_root()
IDX = L.index_dir()
REPORTS = L.healthy_reports_dir(L.reports_dir())


def log(*a):
    print(*a, flush=True)


def progress(phase, done=None, total=None, **kw):
    """Machine-readable progress for the app ('@@' lines), and keeps the sync lock fresh."""
    d = {"phase": phase}
    if done is not None:
        d["done"] = done
    if total is not None:
        d["total"] = total
    d.update(kw)
    print("@@" + json.dumps(d), flush=True)
    try:
        L.beat_lock()
    except Exception:
        pass


def _real_damage(rows):
    """Files that vanished mid-scan (being moved or copied) are not damaged."""
    return [d for d in rows if "FileNotFound" not in (d.get("reason") or "")]


class Target(object):
    def __init__(self, mode):
        self.mode = mode
        self.dir = os.path.join(IDX, "base") if mode == "base" else L.active_host_dir(IDX)
        self.work = os.path.join(self.dir, "work")
        os.makedirs(self.work, exist_ok=True)
        self.rescue_works = []
        if mode == "update":
            for hdir in L.host_family_dirs(IDX):
                if os.path.abspath(hdir) != os.path.abspath(self.dir):
                    hw = os.path.join(hdir, "work")
                    if os.path.isdir(hw):
                        self.rescue_works.append(hw)
        self.known = {}
        self.known_fps = set()
        self.known_lks = set()
        self.known_aemb = {}
        self.known_temb = {}
        self.known_by_fp = {}
        if mode == "update":
            ix = L.Index(with_clap=False)
            for i, r in enumerate(ix.recs):
                r = dict(r)
                r.update(r.pop("_a", {}) or {})
                self.known[r["rel"]] = r
                if r.get("fp"):
                    self.known_by_fp[r["fp"]] = r
                if ix.has_audio is not None and ix.has_audio[i]:
                    self.known_fps.add(r.get("fp"))
                    self.known_aemb[r.get("fp")] = ix.A[i]
                if ix.T is not None and ix.T[i].any():
                    self.known_lks.add(r.get("lk"))
                    self.known_temb[r.get("lk")] = ix.T[i]
            for layer in L.layer_dirs(IDX):
                tk = L.read_json(os.path.join(layer, "tags_keys.json"))
                tm = L.load_matrix(os.path.join(layer, "tags.npy"))
                if tk and tm is not None and len(tk) == len(tm):
                    for k, v in zip(tk, tm):
                        self.known_temb[k] = v

    def p(self, name):
        return os.path.join(self.work, name)


# ------------------------------------------------------------------ tracklists
def load_tracklists(docs):
    """Map (scope dir, normalized filename) -> entry; plus library summaries and audit groups."""
    groups = {}
    summaries = {}
    for d in docs:
        rel_dir = os.path.dirname(L.rel_of(d, ROOT))
        summaries.update(L.library_summaries(d))
        ents = L.read_tracklist(d)
        if not ents:
            continue
        with open(d, "rb") as fh:
            h = hashlib.md5(fh.read()).hexdigest()
        g = groups.setdefault(h, {"docs": [], "entries": ents})
        g["docs"].append(L.rel_of(d, ROOT))
        g.setdefault("dirs", []).append(rel_dir)
    for g in groups.values():
        dirs = [x.split("/") for x in g["dirs"]]
        common = []
        for parts in zip(*dirs):
            if all(p == parts[0] for p in parts):
                common.append(parts[0])
            else:
                break
        g["scope"] = "/".join(common)
    return list(groups.values()), summaries


def tracklist_lookup(groups):
    look = {}
    for g in groups:
        for e in g["entries"]:
            look.setdefault((g["scope"], L.norm_filename(e["filename"])), e)
    scopes = sorted({g["scope"] for g in groups}, key=len, reverse=True)
    return look, scopes


# ------------------------------------------------------------------------ scan
# what a moved file doesn't carry over: worked out again from its new place, or applied when the index loads
MOVE_FORGETS = {"collection", "bundle", "pack", "supplier", "library", "libdesc", "listed", "url", "lt", "lk",
                "tags", "type", "type_how", "vox", "mus"}


def stage_scan(t, budget):
    t0 = time.time()
    audio, docs = L.walk_library(ROOT)
    done = {r["rel"]: r for r in L.read_jsonl(t.p("scan.jsonl"))}
    damaged = {r["rel"]: r for r in _real_damage(L.read_jsonl(t.p("damaged.jsonl")))}
    other_damage = L.damaged_signatures(IDX) if t.mode == "update" else {}
    if not audio and (t.known or done):
        log("The library folder looks empty or disconnected. Nothing was changed.")
        progress("missing")
        return "missing"
    # Files that were only moved or renamed (same folder name, file name, size and date as an indexed file whose old
    # path is gone) keep what the index knows about them, so reorganising the drive relinks in seconds.
    moved_from = {}
    if t.mode == "update" and t.known:
        on_disk = set(L.rel_of(a, ROOT) for a in audio)
        gone = {}
        for rel, r in t.known.items():
            if rel not in on_disk:
                parts = rel.split("/")
                key = (parts[-2] if len(parts) > 1 else "", parts[-1], r.get("fsize"), r.get("mtime"))
                gone[key] = None if key in gone else rel  # two candidates: read it properly instead
        moved_from = {k: v for k, v in gone.items() if v}
    pending, reused = [], []
    for a in audio:
        rel = L.rel_of(a, ROOT)
        try:
            st = os.stat(a)
        except OSError:
            continue
        sig = (st.st_size, int(st.st_mtime))
        prev = done.get(rel) or damaged.get(rel) or t.known.get(rel)
        if prev and (prev.get("fsize"), prev.get("mtime")) == sig:
            continue
        if other_damage.get(rel) == sig:
            continue
        parts = rel.split("/")
        old = moved_from.pop((parts[-2] if len(parts) > 1 else "", parts[-1], sig[0], sig[1]), None)
        if old:
            rec = {k: v for k, v in t.known[old].items() if k not in MOVE_FORGETS}
            rec["rel"] = rel
            reused.append(rec)
            continue
        pending.append((a, rel, sig))
    if reused:
        with open(t.p("scan.jsonl"), "a", encoding="utf-8") as fo:
            for rec in reused:
                fo.write(json.dumps(rec, ensure_ascii=False) + "\n")
    log("scan: %d audio files, %d docs, %d moved or renamed, %d to read" % (len(audio), len(docs), len(reused), len(pending)))

    def work(item):
        a, rel, sig = item
        name, ext = os.path.splitext(os.path.basename(a))
        rec = {"rel": rel, "name": name, "ext": ext.lower().lstrip("."), "fsize": sig[0], "mtime": sig[1]}
        try:
            info, meta = L.probe_audio(a)
        except FileNotFoundError:
            return "gone", rec
        except L.DamagedFile as e:
            rec["reason"] = str(e)
            return "damaged", rec
        except Exception as e:
            rec["reason"] = "unreadable: %s" % e.__class__.__name__
            return "damaged", rec
        rec.update({k: info[k] for k in ("container", "tag", "ch", "sr", "bits", "ba", "data_off", "data_size",
                                         "frames", "dur", "fp") if k in info})
        if info.get("comp"):
            rec["comp"] = info["comp"]
        for k, v in meta.items():
            rec[k] = v
        return "ok", rec

    n_ok = n_bad = n_gone = 0
    progress("read", 0, len(pending))
    with open(t.p("scan.jsonl"), "a", encoding="utf-8") as fo, open(t.p("damaged.jsonl"), "a", encoding="utf-8") as fd:
        with ThreadPoolExecutor(8) as ex:
            for i in range(0, len(pending), 64):
                if budget and time.time() - t0 > budget:
                    break
                for kind, rec in ex.map(work, pending[i:i + 64]):
                    line = json.dumps(rec, ensure_ascii=False) + "\n"
                    if kind == "ok":
                        fo.write(line)
                        n_ok += 1
                    elif kind == "gone":
                        n_gone += 1
                    else:
                        fd.write(line)
                        n_bad += 1
                fo.flush()
                fd.flush()
                progress("read", n_ok + n_bad + n_gone, len(pending))
                if n_gone > max(5, 0.05 * (n_ok + n_bad + n_gone)):
                    log("Files are being moved or copied right now. Stopped; run again when that finishes.")
                    progress("moving")
                    return "moving"
    remaining = len(pending) - n_ok - n_bad - n_gone
    if remaining == 0:
        present = set(L.rel_of(x, ROOT) for x in audio)
        keep = {}
        for r in L.read_jsonl(t.p("scan.jsonl")):
            if r["rel"] in present:
                keep[r["rel"]] = r
        L.write_jsonl(t.p("scan.jsonl"), list(keep.values()))
        keepd = {}
        for r in _real_damage(L.read_jsonl(t.p("damaged.jsonl"))):
            if r["rel"] in present:
                keepd[r["rel"]] = r
        L.write_jsonl(t.p("damaged.jsonl"), list(keepd.values()))
    L.write_json(t.p("scan_state.json"), {"files": len(audio), "remaining": remaining, "at": time.time()})
    log(json.dumps({"stage": "scan", "read": n_ok, "damaged": n_bad, "remaining": remaining,
                    "secs": round(time.time() - t0, 1)}))
    return remaining == 0


def scanned_records(t):
    recs = {}
    for r in L.read_jsonl(t.p("scan.jsonl")):
        recs[r["rel"]] = r
    damaged = {}
    for r in _real_damage(L.read_jsonl(t.p("damaged.jsonl"))):
        damaged[r["rel"]] = r
    # a file that was damaged and later fixed is no longer damaged (and vice versa)
    for rel in list(damaged):
        if rel in recs and recs[rel].get("mtime", 0) >= damaged[rel].get("mtime", 0):
            damaged.pop(rel)
        elif rel in recs:
            recs.pop(rel)
    present = set(L.rel_of(a, ROOT) for a in L.walk_library(ROOT)[0])
    recs = {k: v for k, v in recs.items() if k in present}
    damaged = {k: v for k, v in damaged.items() if k in present}
    return recs, damaged


# ----------------------------------------------------------------------- audio
def audio_done(t):
    """Fingerprints this machine has heard, or couldn't hear with the current listening code (not retried
    every update). Silence stored by older code doesn't count as heard. Also rescues readable shards from any
    earlier damaged sibling host folder so listening work is never redone after an unplugged drive."""
    keys = set()
    for wdir in list(getattr(t, "rescue_works", ())) + [t.work]:
        keys.update(row["fp"] for row in L.read_jsonl(os.path.join(wdir, "measures.jsonl"))
                    if row.get("error") and row.get("fp") and row.get("lv") == L.LISTEN_VERSION)
        try:
            fns = sorted(os.listdir(wdir))
        except OSError:
            continue
        for fn in fns:
            if fn.startswith("audio-") and fn.endswith(".npz"):
                fp = os.path.join(wdir, fn)
                try:
                    os.lstat(fp)
                    with np.load(fp) as z:
                        ks = [str(k) for k in z["keys"]]
                        bad = L.not_heard(ks, z["emb"])
                        keys.update(k for k in ks if k not in bad)
                except Exception:
                    pass
    return keys


def analyse(rec, path):
    """Up to three 10-second windows at 48 kHz (moved onto the sound when they land in silence), and measures."""
    try:
        plan, xs = L.listen_windows(rec, path)
        if not xs or not any(len(x) for x in xs):
            raise L.DamagedFile("no sound came out of the decoder")
        waves = [L.resample(x, rec["sr"], 48000) for x in xs]
        return waves, L.measure(xs[0], rec["sr"], rec.get("dur", 0))
    finally:
        L.forget_decoded()


def calibrate(clap, recs, n=80):
    """Pick the mel front end that makes sounds match their own names; sanity-check the model."""
    rng = random.Random(5)
    pool = [r for r in recs if r.get("dur", 0) <= 20 and informative(r, set())]
    rng.shuffle(pool)
    picked, packs = [], set()
    for r in pool:
        pk = r["rel"].rsplit("/", 1)[0]
        if pk in packs:
            continue
        packs.add(pk)
        picked.append(r)
        if len(picked) >= n:
            break
    for r in pool:
        if len(picked) >= n:
            break
        if r not in picked:
            picked.append(r)
    if len(picked) < 12:
        return
    waves = []
    for r in picked:
        path = os.path.join(ROOT, *r["rel"].split("/"))
        try:
            x = L.read_window(r, path, 0.0, min(10.0, r.get("dur", 10)))
            waves.append(L.resample(x, r["sr"], 48000))
        except Exception:
            waves.append(np.zeros(4800, np.float32))
    T = clap.embed_text([L.label_text(r) for r in picked])
    scores = {}
    for mode in ("slaney", "htk"):
        clap.mel_mode = mode
        A = clap.embed_mels([clap.features(w) for w in waves])
        S = A @ T.T
        own = np.diag(S)
        scores[mode] = float(np.mean([(S[i] < own[i]).mean() for i in range(len(picked))]))
    best = max(scores, key=scores.get)
    clap.mel_mode = best
    res = {"mel_mode": best, "scores": scores, "files": len(picked), "channels": clap.audio_channels(),
           "ok": scores[best] >= 0.65}
    try:
        L.write_json(os.path.join(L.model_dir(), "calibration.json"), res)
    except OSError:  # a model built into the app is read-only: it ships with its calibration
        pass
    log("calibration: %s" % json.dumps(res))
    if not res["ok"]:
        log("WARNING: the model is barely matching sounds to their names. Check the model files.")


def stage_audio(t, budget, threads=4):
    t0 = time.time()
    if not L.Clap.audio_available():
        log(json.dumps({"stage": "audio", "error": "CLAP model not found in %s" % L.model_dir()}))
        return False
    recs, _ = scanned_records(t)
    if t.mode == "update":
        for rel, r in t.known.items():
            recs.setdefault(rel, r)
    done = audio_done(t) | t.known_fps
    todo, seen = [], set()
    for r in sorted(recs.values(), key=lambda r: r["rel"]):
        fp = r.get("fp")
        if not fp or fp in done or fp in seen:
            continue
        seen.add(fp)
        todo.append(r)
    log("audio: %d unique sounds to analyse (%d already done)" % (len(todo), len(done)))
    if not todo:
        log(json.dumps({"stage": "audio", "analysed": 0, "remaining": 0}))
        return True
    progress("listen", 0, len(todo))
    clap = L.Clap(threads=threads)
    silent_v = L.ensure_silence_vector(clap)
    if not os.path.exists(os.path.join(L.model_dir(), "calibration.json")):
        calibrate(clap, list(recs.values()))
    seq = len([f for f in os.listdir(t.work) if f.startswith("audio-")])
    keys, embs, meas_rows = [], [], []
    n_done = 0

    def flush():
        nonlocal seq, keys, embs, meas_rows
        if not keys:
            return
        np.savez(t.p("audio-%s-%05d.npz" % (L.host_id(), seq)), keys=np.array(keys), emb=np.stack(embs).astype(np.float16))
        with open(t.p("measures.jsonl"), "a", encoding="utf-8") as fm:
            for row in meas_rows:
                fm.write(json.dumps(row) + "\n")
        seq += 1
        keys, embs, meas_rows = [], [], []

    def prep(r):
        path = os.path.join(ROOT, *r["rel"].split("/"))
        try:
            waves, meas = analyse(r, path)
            mels = [clap.features(w) for w in waves]
            return r, mels, meas
        except OSError as e:  # the drive hiccuped: try again next time
            return r, None, {"error": "%s: %s" % (e.__class__.__name__, e)}
        except Exception as e:  # the file itself: not retried until the listening code changes
            return r, None, {"error": "%s: %s" % (e.__class__.__name__, e), "lv": L.LISTEN_VERSION}

    batch = 12
    with ThreadPoolExecutor(3) as ex:
        it = iter(todo)
        futures = []
        exhausted = False
        while True:
            while not exhausted and len(futures) < batch * 2:
                try:
                    futures.append(ex.submit(prep, next(it)))
                except StopIteration:
                    exhausted = True
            if not futures:
                break
            group, futures = futures[:batch], futures[batch:]
            items = [f.result() for f in group]
            flat, owners = [], []
            for k, (r, mels, meas) in enumerate(items):
                if mels:
                    flat += mels
                    owners += [k] * len(mels)
            E = clap.embed_mels(flat) if flat else None
            for k, (r, mels, meas) in enumerate(items):
                row = {"fp": r["fp"]}
                row.update(meas or {})
                if mels and E is not None:
                    idx = [j for j, o in enumerate(owners) if o == k]
                    v = E[idx].mean(axis=0)
                    v = v / (np.linalg.norm(v) + 1e-9)
                    if L.sounds_silent(v, silent_v):  # never store silence as listening data
                        row.update(error="Silent: nothing the listening model can hear", lv=L.LISTEN_VERSION)
                    else:
                        keys.append(r["fp"])
                        embs.append(v)
                        row["windows"] = len(idx)
                meas_rows.append(row)
                n_done += 1
            if len(keys) >= 96:
                flush()
            progress("listen", n_done, len(todo))
            if n_done and n_done % 120 < batch:
                el = time.time() - t0
                left = (len(todo) - n_done) * el / n_done
                log("  listened to %d of %d sounds (about %d min left)" % (n_done, len(todo), left // 60 + 1))
            if budget and time.time() - t0 > budget:
                for f in futures:
                    f.cancel()
                break
    flush()
    t.listened_now = getattr(t, "listened_now", 0) + n_done
    remaining = len(todo) - n_done
    secs = time.time() - t0
    log(json.dumps({"stage": "audio", "analysed": n_done, "remaining": remaining, "secs": round(secs, 1),
                    "per_file": round(secs / max(1, n_done), 3)}))
    return remaining == 0


# -------------------------------------------------------------------- finalize
def load_audio_parts(t):
    emb = {}
    meas = {}
    for wdir in list(getattr(t, "rescue_works", ())) + [t.work]:
        try:
            fns = sorted(os.listdir(wdir))
        except OSError:
            fns = []
        for fn in fns:
            if fn.startswith("audio-") and fn.endswith(".npz"):
                fp = os.path.join(wdir, fn)
                try:
                    os.lstat(fp)
                    with np.load(fp) as z:
                        ks = [str(k) for k in z["keys"]]
                        bad = L.not_heard(ks, z["emb"])  # silence from older code never overrides a real listen
                        for k, v in zip(ks, z["emb"]):
                            if k not in bad:
                                emb[k] = v.astype(np.float32)
                except Exception:
                    pass
        for row in L.read_jsonl(os.path.join(wdir, "measures.jsonl")):
            if row.get("fp"):
                meas[row["fp"]] = row
    return emb, meas


def load_text_parts(t):
    emb = {}
    for wdir in list(getattr(t, "rescue_works", ())) + [t.work]:
        try:
            fns = sorted(os.listdir(wdir))
        except OSError:
            continue
        for fn in fns:
            if fn.startswith("text-") and fn.endswith(".npz"):
                fp = os.path.join(wdir, fn)
                try:
                    os.lstat(fp)
                    with np.load(fp) as z:
                        for k, v in zip(z["keys"], z["emb"]):
                            emb[str(k)] = v.astype(np.float32)
                except Exception:
                    pass
    return emb


def read_tags():
    out = []
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tags.txt")
    with open(p, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                out.append(line)
    return out


def enrich(recs, groups, summaries):
    look, scopes = tracklist_lookup(groups)
    for r in recs.values():
        parts = L.content_parts(r["rel"])  # 'SFX/Sonnis/GDC 2024/...' reads like 'Sonnis/GDC 2024/...'
        r["collection"] = parts[0] if len(parts) > 1 else ""
        r["bundle"] = parts[1].strip() if len(parts) >= 3 else (parts[0] if len(parts) > 1 else "")
        r["pack"] = parts[-2].strip() if len(parts) >= 2 else ""
        sup, lib = L.split_pack(r["pack"])
        e = None
        fname = L.norm_filename(parts[-1])
        for sc in scopes:
            if r["rel"].startswith(sc + "/") or sc == "":
                e = look.get((sc, fname))
                if e:
                    break
        if e:
            r["listed"] = True
            sup = e.get("supplier") or sup
            lib = e.get("library") or lib
            if e.get("url"):
                r["url"] = e["url"]
        m = re.match(r"^([a-z0-9_]+)-(.+?)-(\d{5,})$", r.get("name", ""))
        if m and not e and r.get("ext") == "mp3":
            # Pixabay-style download: uploader-title-id
            sup = m.group(1).replace("_", " ")
            r["label_name"] = m.group(2).replace("-", " ")
        r["supplier"] = (sup or "").strip()
        r["library"] = (lib or "").strip()
        sm = summaries.get(L.norm_filename(r["library"]))
        if sm:
            r["libdesc"] = sm
        r["lt"] = L.label_text(r)
        r["lk"] = L.label_key(r["lt"])


def pack_words(recs):
    by_pack = {}
    for r in recs.values():
        by_pack.setdefault(r.get("pack", ""), []).append(r)
    out = {}
    for pk, rs in by_pack.items():
        if len(rs) < 4:
            out[pk] = set()
            continue
        df = {}
        for r in rs:
            for w in set(L.words(L.clean_label(r["name"]))):
                df[w] = df.get(w, 0) + 1
        out[pk] = {w for w, c in df.items() if c >= 0.8 * len(rs)}
    return out


def informative(r, pw):
    ws = [w for w in L.words(L.clean_label(r["name"]) + " " + " ".join((r.get("desc") or [])[:1]))
          if w not in L.STOP and w not in pw and len(w) >= 3 and any(c in "aeiouy" for c in w)]
    return len(ws) > 0


def stage_finalize(t, budget):
    t0 = time.time()
    recs, damaged = scanned_records(t)
    if t.mode == "update":
        base = dict(t.known)
        base.update(recs)
        recs_all = base
    else:
        recs_all = recs
    audio, docs = L.walk_library(ROOT)
    groups, summaries = load_tracklists(docs)
    enrich(recs_all, groups, summaries)
    aemb_new, meas = load_audio_parts(t)
    aemb = dict(t.known_aemb)
    aemb.update(aemb_new)
    have_model = L.Clap.available()
    temb_new = load_text_parts(t) if have_model else {}
    temb = dict(t.known_temb)
    temb.update(temb_new)
    if t.mode == "update":
        targets = set(recs) | {rel for rel, r in recs_all.items() if r.get("fp") in aemb_new}
    else:
        targets = set(recs_all)
    progress("finish")
    # ---- text embeddings for labels (resumable)
    if have_model:
        clap = L.Clap(threads=4)
        need = {}
        for r in recs_all.values():
            if r["lk"] not in temb and r["lk"] not in t.known_lks:
                need[r["lk"]] = r["lt"]
        tags = read_tags()
        tag_keys = ["tag:" + L.label_key("the sound of " + x) for x in tags]
        for x, k in zip(tags, tag_keys):
            if k not in temb:
                need[k] = "the sound of " + x
        items = sorted(need.items())
        log("finalize: %d label texts to embed" % len(items))
        seq = len([f for f in os.listdir(t.work) if f.startswith("text-")])
        for i in range(0, len(items), 256):
            if budget and time.time() - t0 > budget:
                log(json.dumps({"stage": "finalize", "remaining_text": len(items) - i}))
                return False
            chunk = items[i:i + 256]
            E = clap.embed_text([v for _, v in chunk])
            np.savez(t.p("text-%s-%05d.npz" % (L.host_id(), seq)), keys=np.array([k for k, _ in chunk]),
                     emb=E.astype(np.float16))
            seq += 1
            for (k, _), v in zip(chunk, E):
                temb[k] = v
                temb_new[k] = v
    # ---- per-file analysis fields
    rows = sorted(recs_all.values(), key=lambda r: r["rel"].lower())
    for r in rows:
        m = meas.get(r.get("fp")) or t.known_by_fp.get(r.get("fp")) or {}
        for k in ("peak_db", "rms_db", "kind"):
            if k in m:
                r[k] = m[k]
    if have_model and aemb:
        tags = read_tags()
        P = np.stack([temb["tag:" + L.label_key("the sound of " + x)] for x in tags])
        idx = [i for i, r in enumerate(rows) if r.get("fp") in aemb]
        if idx:
            A = np.stack([aemb[rows[i]["fp"]] for i in idx])
            S = A @ P.T
            mu, sd = S.mean(axis=0), S.std(axis=0) + 1e-6
            Z = (S - mu) / sd
            for row_i, z, s in zip(idx, Z, S):
                if rows[row_i]["rel"] not in targets:
                    continue
                top = np.argsort(-z)[:6]
                heard = [tags[j] for j in top if z[j] > 1.6][:4]
                if not heard:
                    heard = [tags[top[0]]]
                rows[row_i]["heard"] = heard
            # ---- label check: does the audio sound like its own label?
            pw = pack_words(recs_all)
            T = np.stack([temb.get(rows[i]["lk"], np.zeros(A.shape[1], np.float32)) for i in idx])
            packs = [rows[i].get("pack", "") for i in idx]
            rng = random.Random(11)
            n = len(idx)
            negs_all = list(range(n))
            pct = np.zeros(n, np.float32)
            for a in range(n):
                if rows[idx[a]]["rel"] not in targets:
                    pct[a] = (rows[idx[a]].get("check") or {}).get("pct", -1)
                    continue
                cand = rng.sample(negs_all, min(n, 340))
                neg = [c for c in cand if packs[c] != packs[a]][:300]
                if not neg or not T[a].any():
                    pct[a] = -1
                    continue
                own = float(A[a] @ T[a])
                pct[a] = float(np.mean((T[neg] @ A[a]) < own))
            for a, i in enumerate(idx):
                r = rows[i]
                if pct[a] < 0 or r["rel"] not in targets:
                    continue
                if not informative(r, pw.get(r.get("pack", ""), set())):
                    status = "unlabeled"
                elif pct[a] >= 0.80:
                    status = "match"
                elif pct[a] >= 0.50:
                    status = "weak"
                else:
                    status = "mismatch"
                r["check"] = {"status": status, "pct": round(float(pct[a]), 2)}
            # ---- packs whose labels look shifted by one file
            shifted = []
            by_pack = {}
            for a, i in enumerate(idx):
                by_pack.setdefault(packs[a], []).append(a)
            for pk, members in by_pack.items():
                if len(members) < 6:
                    continue
                members.sort(key=lambda a: rows[idx[a]]["name"].lower())
                own = np.mean([pct[a] for a in members if pct[a] >= 0])
                sh = []
                for x, y in zip(members[:-1], members[1:]):
                    neg = rng.sample(negs_all, min(n, 200))
                    sh.append(float(np.mean((T[neg] @ A[x]) < float(A[x] @ T[y]))))
                if sh and np.mean(sh) > own + 0.15 and np.mean(sh) > 0.75:
                    shifted.append({"pack": pk, "own": round(float(own), 2), "shifted": round(float(np.mean(sh)), 2)})
            L.write_json(t.p("shifted_packs.json"), shifted)
    # ---- write the index layer
    keep_out = ("data_off", "data_size", "ba", "frames", "tag", "comp", "lt")
    files = []
    for r in rows:
        if r["rel"] not in targets:
            continue
        rr = {k: v for k, v in r.items() if k not in keep_out}
        for k in ("data_off", "data_size", "ba", "frames", "tag", "comp", "container"):
            if k in r:
                rr.setdefault("_a", {})[k] = r[k]
        files.append(rr)
    L.write_jsonl(os.path.join(t.dir, "files.jsonl"), files)
    if t.mode == "update":
        fps = sorted(aemb_new)
        a_src = aemb_new
    else:
        a_src = aemb
        fps = sorted({r.get("fp") for r in files if r.get("fp") in a_src})
    if fps:
        L.save_matrix(os.path.join(t.dir, "audio.npy"), np.stack([a_src[k] for k in fps]))
        L.write_json(os.path.join(t.dir, "audio_keys.json"), fps)
    if have_model:
        tks = ["tag:" + L.label_key("the sound of " + x) for x in read_tags()]
        tks = [k for k in tks if k in (temb if t.mode == "base" else temb_new)]
        if tks:
            L.save_matrix(os.path.join(t.dir, "tags.npy"), np.stack([temb[k] for k in tks]))
            L.write_json(os.path.join(t.dir, "tags_keys.json"), tks)
    if t.mode == "update":
        lks = sorted(k for k in temb_new if not k.startswith("tag:"))
        t_src = temb_new
    else:
        t_src = temb
        lks = sorted({r["lk"] for r in files if r.get("lk") in t_src})
    if lks:
        L.save_matrix(os.path.join(t.dir, "text.npy"), np.stack([t_src[k] for k in lks]))
        L.write_json(os.path.join(t.dir, "text_keys.json"), lks)
    if t.mode == "update":
        present = set(L.rel_of(a, ROOT) for a in audio)
        # Every path any layer still lists that isn't on disk. Not just what the merged index knows: a path this
        # machine removed last time is already gone from that view, and would come back from the layers below.
        ever = set(t.known)
        for layer in L.layer_dirs(IDX):
            for r in L.read_jsonl(os.path.join(layer, "files.jsonl")):
                if r.get("rel"):
                    ever.add(r["rel"])
        removed = sorted(rel for rel in ever if rel not in present)
        newly_removed = [rel for rel in removed if rel in t.known]
        L.write_json(os.path.join(t.dir, "removed.json"), removed)
        now = time.time()
        L.write_json(os.path.join(t.dir, "state.json"), {"updated_at": now, "synced_at": now, "host": L.host_id()})
    if t.mode == "update":
        L.write_json(os.path.join(t.dir, "meta.json"), {"host": L.host_id(), "files": len(files)})
        present = set(L.rel_of(a, ROOT) for a in audio)
        dmg_all = {}
        for layer in L.layer_dirs(IDX):
            for d in _real_damage(L.read_jsonl(os.path.join(layer, "work", "damaged.jsonl"))):
                if d["rel"] in present and d["rel"] not in recs:
                    dmg_all[d["rel"]] = d
        try:
            write_reports(t, [r for r in rows if r["rel"] in present], dmg_all, groups, audio)
        except Exception as e:
            log("report not updated: %s" % e)
        new_rels = [rel for rel in recs if rel not in t.known]
        gone_fps = {}
        for rel in newly_removed:
            fp = t.known[rel].get("fp")
            if fp:
                gone_fps[fp] = gone_fps.get(fp, 0) + 1
        moved = 0
        for rel in new_rels:
            fp = recs[rel].get("fp")
            if gone_fps.get(fp):
                gone_fps[fp] -= 1
                moved += 1
        added, n_removed = len(new_rels) - moved, len(newly_removed) - moved
        log(json.dumps({"stage": "finalize", "updated": len(files), "added": added, "moved": moved,
                        "removed": n_removed, "secs": round(time.time() - t0, 1)}))
        progress("done", added=added, moved=moved, removed=n_removed, listened=getattr(t, "listened_now", 0),
                 where=sorted({L.content_parts(rel)[0] for rel in new_rels})[:5])
        return True
    meta = {"version": L.INDEX_VERSION, "built_at": time.strftime("%Y-%m-%d %H:%M"), "files": len(files),
            "with_audio": sum(1 for r in files if r.get("fp") in aemb), "damaged": len(damaged),
            "model": "laion/larger_clap_general (ONNX)" if have_model else None}
    L.write_json(os.path.join(t.dir, "meta.json"), meta)
    write_reports(t, rows, damaged, groups, audio)
    log(json.dumps({"stage": "finalize", "files": len(files), "with_audio": meta["with_audio"],
                    "secs": round(time.time() - t0, 1)}))
    return True


# --------------------------------------------------------------------- reports
def esc(s):
    import html
    return html.escape(str(s if s is not None else ""))


def write_reports(t, rows, damaged, groups, audio):
    os.makedirs(REPORTS, exist_ok=True)
    rel_set = set(L.rel_of(a, ROOT) for a in audio)
    by_name = {}
    for rel in rel_set:
        by_name.setdefault(L.norm_filename(rel.rsplit("/", 1)[-1]), []).append(rel)
    # tracklist audit: exact name, then punctuation-blind, then near-identical spelling
    import difflib
    import re as _re

    def loose(x):
        return _re.sub(r"[^a-z0-9]", "", L.norm_filename(x))

    audit = []
    seen_sets = {}
    loose_all = {}
    for rel in rel_set:
        loose_all.setdefault(loose(rel.rsplit("/", 1)[-1]), rel)
    reported_missing = set()
    for g in sorted(groups, key=lambda g: g["scope"]):
        sc = g["scope"]
        sig = (sc, frozenset(L.norm_filename(e["filename"]) for e in g["entries"]))
        if sig in seen_sets:
            seen_sets[sig]["also"].append(g["docs"][0])
            continue
        under = [rel for rel in rel_set if rel.startswith(sc + "/")]
        exact = {L.norm_filename(x.rsplit("/", 1)[-1]): x for x in under}
        loose_under = {loose(x.rsplit("/", 1)[-1]): x for x in under}
        used = set()
        missing, renamed, elsewhere = [], [], 0
        for e in g["entries"]:
            n1 = L.norm_filename(e["filename"])
            if n1 in exact:
                used.add(exact[n1])
                continue
            if n1 in by_name or n1 in reported_missing or (loose(e["filename"]) in loose_all and loose(e["filename"]) not in loose_under):
                elsewhere += 1
                continue
            hit = loose_under.get(loose(e["filename"]))
            if hit and hit not in used:
                used.add(hit)
                renamed.append([e["filename"], hit.rsplit("/", 1)[-1]])
                continue
            missing.append(e)
        rest = [x for x in under if x not in used]
        for e in list(missing):
            best, score = None, 0.0
            for x in rest:
                r = difflib.SequenceMatcher(None, L.norm_filename(e["filename"]), L.norm_filename(x.rsplit("/", 1)[-1])).ratio()
                if r > score:
                    best, score = x, r
            lm = loose(e["filename"]).replace("wav", "")
            if not (best and score >= 0.9) and len(lm) >= 8:
                for x in rest:
                    lx = loose(x.rsplit("/", 1)[-1]).replace("wav", "")
                    if lm in lx or lx in lm:
                        best, score = x, 1.0
                        break
            if best and score >= 0.9:
                missing.remove(e)
                rest.remove(best)
                renamed.append([e["filename"], best.rsplit("/", 1)[-1]])
        # whole packs renamed after the list was made: same pack, same count on both sides
        by_lib = {}
        for e in missing:
            by_lib.setdefault(L.norm_filename(e.get("library") or ""), []).append(e)
        for lib, es in by_lib.items():
            lw = set(L.words(lib)) - {"sound", "sounds", "sfx", "pack", "library"}
            if not lw:
                continue
            cand = [x for x in rest if lw & set(L.words(x.rsplit("/", 2)[-2]))]
            if cand and len(cand) == len(es):
                for e, x in zip(sorted(es, key=lambda e: e["filename"]), sorted(cand)):
                    missing.remove(e)
                    rest.remove(x)
                    renamed.append([e["filename"], x.rsplit("/", 1)[-1]])
        reported_missing.update(L.norm_filename(e["filename"]) for e in missing)
        libs_missing = {}
        for e in missing:
            libs_missing.setdefault((e.get("supplier") or "").strip() + " - " + (e.get("library") or "").strip(), []).append(e["filename"])
        row = {"tracklist": g["docs"][0], "also": [], "scope": sc, "entries": len(g["entries"]),
               "files_in_scope": len(under), "missing": sorted(e["filename"] for e in missing),
               "missing_by_library": libs_missing, "renamed": renamed, "found_elsewhere": elsewhere,
               "unlisted": sorted(rest)}
        seen_sets[sig] = row
        audit.append(row)
    L.write_json(os.path.join(REPORTS, "tracklist-audit.json"), audit)
    shifted = L.read_json(t.p("shifted_packs.json"), []) or []
    checks = {}
    for r in rows:
        st = (r.get("check") or {}).get("status")
        if st:
            checks.setdefault(st, []).append(r)
    mac_root = L.display_root().rstrip("/")

    def mp(rel):
        return mac_root + "/" + rel

    # CSV for spreadsheets
    import csv
    with open(os.path.join(REPORTS, "label-check.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["status", "match_percentile", "file", "label", "heard", "path"])
        for st in ("mismatch", "weak", "unlabeled"):
            for r in sorted(checks.get(st, []), key=lambda r: r["check"]["pct"]):
                w.writerow([st, r["check"]["pct"], r["name"], L.label_text(r), "; ".join(r.get("heard") or []), mp(r["rel"])])
    with open(os.path.join(REPORTS, "damaged-files.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["reason", "size_mb", "damaged_file", "healthy_copy"])
        hz = {}
        for r in rows:
            hz.setdefault(L.norm_filename(r["rel"].rsplit("/", 1)[-1]), r["rel"])
        for rel, d in sorted(damaged.items()):
            tw = hz.get(L.norm_filename(rel.rsplit("/", 1)[-1]))
            w.writerow([d.get("reason"), round((d.get("fsize") or 0) / 1e6, 1), mp(rel), mp(tw) if tw else ""])

    def table(rs, cols, limit=400):
        out = ["<table><tr>%s</tr>" % "".join("<th>%s</th>" % esc(c[0]) for c in cols)]
        for r in rs[:limit]:
            out.append("<tr>%s</tr>" % "".join("<td>%s</td>" % c[1](r) for c in cols))
        out.append("</table>")
        if len(rs) > limit:
            out.append("<p class=m>…and %d more in label-check.csv</p>" % (len(rs) - limit))
        return "".join(out)

    total = len(rows)
    n = {k: len(v) for k, v in checks.items()}
    body = ["<h1>Library check</h1><p class=m>Built %s · %d sounds indexed · %d damaged</p>" %
            (time.strftime("%d %b %Y, %H:%M"), total, len(damaged))]
    listened = any(r.get("check") for r in rows)
    if not listened:
        body.append("<p class=box>The label check (does each sound match its name?) "
                    "needs the listening pass. Double-click <b>Set up listening</b> in <code>_SFX Search</code>. "
                    "This report fills in when it finishes.</p>")
    else:
        body.append("<div class=cards>%s</div>" % "".join(
        "<div class=card><b>%d</b><span>%s</span></div>" % (n.get(k, 0), lbl) for k, lbl in
        (("match", "labels match the audio"), ("weak", "loose match"), ("mismatch", "label and audio disagree"),
         ("unlabeled", "names say nothing; described by ear"))))
    healthy = {}
    for r in rows:
        healthy.setdefault(L.norm_filename(r["rel"].rsplit("/", 1)[-1]), r["rel"])
    for d in damaged.values():
        d["twin"] = healthy.get(L.norm_filename(d["rel"].rsplit("/", 1)[-1]))
    if damaged:
        n_tw = sum(1 for d in damaged.values() if d.get("twin"))
        body.append("<h2>Damaged files</h2><p>These can't be played. They're blank, most likely from a failed copy. "
                    "%d of %d have a healthy copy elsewhere on the drive, so the damaged one can be deleted. "
                    "The rest need re-downloading from the publisher.</p>" % (n_tw, len(damaged)))
        body.append(table(sorted(damaged.values(), key=lambda d: (bool(d.get("twin")), d["rel"])),
                          [("File", lambda d: esc(d["rel"].rsplit("/", 1)[-1])), ("Problem", lambda d: esc(d.get("reason"))),
                           ("Damaged copy", lambda d: "<code>%s</code>" % esc(mp(d["rel"].rsplit("/", 1)[0]))),
                           ("Healthy copy", lambda d: "<code>%s</code>" % esc(mp(d["twin"].rsplit("/", 1)[0])) if d.get("twin") else "<b>none, re-download</b>")]))
    if shifted:
        body.append("<h2>Packs whose names look shifted by one file</h2>")
        body.append(table(shifted, [("Pack", lambda s: esc(s["pack"])), ("Own-label fit", lambda s: esc(s["own"])),
                                    ("Fit when shifted", lambda s: esc(s["shifted"]))]))
    cols = [("Fit", lambda r: "%d%%" % int(100 * r["check"]["pct"])), ("File", lambda r: esc(r["name"])),
            ("What it hears", lambda r: esc(", ".join(r.get("heard") or []))),
            ("Path", lambda r: "<code>%s</code>" % esc(mp(r["rel"])))]
    if listened:
        body.append("<h2>Label and audio disagree</h2><p>The audio sounds less like its own name than like most other names in the library. Worth a listen. Some are fine (abstract design, odd naming), some are mislabeled.</p>")
        body.append(table(sorted(checks.get("mismatch", []), key=lambda r: r["check"]["pct"]), cols))
        body.append("<h2>Names that say nothing, described by ear</h2>")
        body.append(table(sorted(checks.get("unlabeled", []), key=lambda r: r["rel"]), cols[1:]))
    body.append("<h2>Tracklists vs. files on the drive</h2>")
    body.append("<p>Each bundle's tracklist compared with what's actually on the drive. <i>Renamed</i> means the file is there under a slightly different name. <i>In another bundle</i> means the list repeats entries from an older year.</p>")
    body.append(table(audit, [("Tracklist", lambda a: esc(a["tracklist"].split("/")[1] if "/" in a["tracklist"] else a["tracklist"])),
                              ("Listed", lambda a: esc(a["entries"])), ("On drive", lambda a: esc(a["files_in_scope"])),
                              ("Missing", lambda a: "<b>%d</b>" % len(a["missing"]) if a["missing"] else "0"),
                              ("Renamed", lambda a: esc(len(a["renamed"]))), ("In another bundle", lambda a: esc(a["found_elsewhere"])),
                              ("Not in list", lambda a: esc(len(a["unlisted"])))]))
    miss = [(a["tracklist"].split("/")[1], lib, fs) for a in audit for lib, fs in a["missing_by_library"].items()]
    if miss:
        body.append("<h3>Listed but not on the drive</h3>")
        body.append("".join("<p><b>%s</b> <span class=m>(%s, %d files)</span><br><span class=m>%s</span></p>" %
                            (esc(lib.strip(" -")), esc(b), len(fs), esc(", ".join(fs[:12]) + (" ..." if len(fs) > 12 else ""))) for b, lib, fs in miss))
    L.write_text(os.path.join(REPORTS, "library-check.html"), report_page("".join(body)))


REPORT_CSS = (
    '@font-face{font-family:Anton;src:url(/fonts/anton-latin-400-normal.woff2) format("woff2")}'
    '@font-face{font-family:Archivo;src:url(/fonts/archivo-latin-900-italic.woff2) format("woff2");font-weight:900;font-style:italic}'
    '@font-face{font-family:Inter;src:url(/fonts/inter-latin-400-normal.woff2) format("woff2");font-weight:400}'
    '@font-face{font-family:Inter;src:url(/fonts/inter-latin-600-normal.woff2) format("woff2");font-weight:600}'
    '@font-face{font-family:Inter;src:url(/fonts/inter-latin-800-normal.woff2) format("woff2");font-weight:800}'
    '@font-face{font-family:"Space Mono";src:url(/fonts/space-mono-latin-400-normal.woff2) format("woff2")}'
    'body{margin:0;background:#F3EDE1;color:#111;font:15px/1.6 Inter,-apple-system,Helvetica,Arial,sans-serif;-webkit-font-smoothing:antialiased}'
    '.page{max-width:1180px;margin:0 auto;padding:26px 28px 90px}'
    '.brand{display:flex;align-items:center;gap:14px;background:#111;color:#fff;border:2.5px solid #111;border-radius:18px;box-shadow:7px 7px 0 #111;padding:16px 22px}'
    '.brand .w{font:400 36px/0.95 Anton,Impact,sans-serif;letter-spacing:.01em;text-transform:uppercase}.brand .w span{color:#FFD23F}'
    '.brand .by{font:600 12.5px/1 Inter,sans-serif;color:#cfc9bd;margin-top:6px}'
    '.brand .by b{color:#fff;font-weight:800;background:#3B7BFF;padding:2px 7px;border-radius:5px}'
    'h1{font:900 italic 44px/1.05 Archivo,"Arial Black",sans-serif;margin:34px 0 2px;letter-spacing:-.01em}'
    'h2{display:inline-block;font:900 italic 23px/1.15 Archivo,"Arial Black",sans-serif;margin:46px 0 12px;background:#FFD23F;'
    'border:2.5px solid #111;border-radius:10px;box-shadow:4px 4px 0 #111;padding:6px 13px}'
    'h3{font:800 16px/1.3 Inter,sans-serif;margin:28px 0 8px}p{max-width:860px}b{font-weight:800}.m{color:#6C665B}'
    'table{border-collapse:separate;border-spacing:0;width:100%;font-size:13px;background:#FFFCF5;border:2.5px solid #111;'
    'border-radius:14px;box-shadow:5px 5px 0 #111;overflow:hidden;margin:8px 0 6px}'
    'th{background:#111;color:#fff;text-align:left;font:800 10.5px/1.2 Inter,sans-serif;letter-spacing:.08em;text-transform:uppercase;padding:11px 12px}'
    'td{text-align:left;padding:9px 12px;border-top:2px solid #111;vertical-align:top;overflow-wrap:anywhere}tr:nth-child(odd) td{background:#fff}'
    'code{font:12px/1.5 "Space Mono",Menlo,monospace;color:#4b463e;word-break:break-all}'
    '.cards{display:flex;flex-wrap:wrap;gap:16px;margin:26px 0 8px}'
    '.card{flex:1 1 200px;border:2.5px solid #111;border-radius:14px;box-shadow:5px 5px 0 #111;padding:13px 16px 15px}'
    '.card b{display:block;font:400 42px/1.05 Anton,Impact,sans-serif}.card span{font:800 13px/1.3 Inter,sans-serif}'
    '.card:nth-child(1){background:#22C07A}.card:nth-child(2){background:#FFD23F}'
    '.card:nth-child(3){background:#F2483B;color:#fff}.card:nth-child(4){background:#8B6CF7;color:#fff}'
    '.box{background:#DCE7FF;border:2.5px solid #111;border-radius:12px;box-shadow:3px 3px 0 #111;padding:14px 16px;font-weight:600;margin-top:22px}'
)


def report_page(body):
    return ('<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1">'
            '<title>Library check · Search FX</title><style>%s</style><div class=page><div class=brand><div>'
            '<div class=w>Search <span>FX</span></div><div class=by>Created by <b>NeoMyth.AI</b></div></div></div>%s</div>'
            % (REPORT_CSS, body))


# ------------------------------------------------------------------------ main
def main(argv=None):
    L.enable_background_qos()
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["scan", "audio", "finalize", "all", "update", "sync"])
    ap.add_argument("--budget", type=float, default=0, help="stop after this many seconds (resumable)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--no-listen", action="store_true", help="sync: names and details only, listen later")
    a = ap.parse_args(argv)
    # quitting the app stops an update with SIGTERM: unwind properly so the lock is released (it resumes later)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    if np is None and a.stage in ("audio", "finalize", "all", "update", "sync"):
        log("numpy is required for this stage")
        sys.exit(2)
    if a.stage in ("update", "sync"):
        sys.exit(run_sync(a))
    mode = "base"
    t = Target(mode)
    if a.stage == "scan":
        ok = stage_scan(t, a.budget)
    elif a.stage == "audio":
        ok = stage_audio(t, a.budget, a.threads)
    elif a.stage == "finalize":
        ok = stage_finalize(t, a.budget)
    else:
        ok = stage_scan(t, 0)
        if L.Clap.audio_available():
            ok = stage_audio(t, 0, a.threads) and ok
        ok = stage_finalize(t, 0) and ok
    sys.exit(0 if ok else 3)


def run_sync(a):
    """Bring the index in line with the folders: new, changed, moved and deleted files, and
    listening for anything not yet listened to. Exit codes: 0 done, 3 out of time (run again),
    4 files are moving, 5 another Mac is updating, 6 library folder missing."""
    held = L.acquire_lock()
    if held:
        log("Another Mac (%s) is updating the library. Try again in a few minutes." % held.get("host"))
        progress("blocked", host=held.get("host"))
        return 5
    t0 = time.time()

    def left():
        return max(1.0, a.budget - (time.time() - t0)) if a.budget else 0

    try:
        t = Target("update")
        r = stage_scan(t, left())
        if r == "moving":
            return 4
        if r == "missing":
            return 6
        if not r:
            return 3
        if L.Clap.audio_available() and not a.no_listen:
            if not stage_audio(t, left(), a.threads):
                # out of time: publish what's done (every name searchable, part of it listened to), resume later
                stage_finalize(t, 0)
                return 3
        if not stage_finalize(t, left()):
            return 3
        return 0
    finally:
        L.release_lock()


if __name__ == "__main__":
    main()
