#!/usr/bin/env python3
"""Search the sound library from a terminal (or from Claude).

    python3 sfx.py search "slow wooden door creak, big stone room" --top 10
    python3 sfx.py search "metal impact" --dur-max 3 --ch mono
    python3 sfx.py layers "storm wind" "distant thunder" "horse gallop on stone"
    python3 sfx.py similar "Sonnis/GDC 2018 - Game Audio Bundle/.../file.wav"
    python3 sfx.py stats

Add --json for machine-readable output. Paths are printed as Finder paths.

With the Mac app installed, the same commands search every location the app has:
    "/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx search "door creak"
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sfxlib as L  # noqa: E402


def finder_root():
    return L.display_root().rstrip("/")


def fmt_dur(d):
    d = d or 0
    if d < 60:
        return "%.1fs" % d
    return "%d:%02d" % (int(d // 60), int(d % 60))


def open_index():
    """The app's locations when run as the app (SFX_APP=1), else the drive edition's library."""
    if os.environ.get("SFX_APP") == "1":
        import appdata as A
        os.environ.setdefault("SFX_MODELS", A.model_dir())
        return L.Index(sources=A.sources())
    return L.Index()


def record_path(ix, r):
    return ix.path(r) if ix.multi else finder_root() + "/" + r["rel"]


def show(ix, hits, as_json, title=None):
    rows = []
    for h in hits:
        r = ix.recs[h["i"]]
        pr = L.public_record(r, record_path(ix, r))
        pr.update({k: v for k, v in h.items() if k != "i"})
        rows.append(pr)
    if as_json:
        return rows
    if title:
        print("\n## %s" % title)
    if not rows:
        print("  (nothing found)")
    for n, r in enumerate(rows, 1):
        ch = {1: "mono", 2: "stereo"}.get(r.get("ch"), "%sch" % r.get("ch"))
        bits = [fmt_dur(r.get("dur")), ch]
        if r.get("kind"):
            bits.append(r["kind"])
        print("%2d. %s   [%s]" % (n, r["name"], ", ".join(bits)))
        lib = " · ".join(x for x in (r.get("supplier"), r.get("library")) if x)
        if lib:
            print("    %s" % lib)
        if r.get("type") in ("music", "both") and r.get("mus"):
            print("    music%s: %s" % (" (also a sound effect)" if r["type"] == "both" else "", ", ".join(r["mus"])))
        elif r.get("heard"):
            print("    hears: %s" % ", ".join(r["heard"]))
        print("    %s" % r["path"])
    return rows


def filters_from(a):
    f = {}
    if a.dur_min is not None:
        f["dur_min"] = a.dur_min
    if a.dur_max is not None:
        f["dur_max"] = a.dur_max
    if a.ch:
        f["ch"] = a.ch
    if a.kind:
        f["kind"] = a.kind
    if a.mode:
        f["mode"] = a.mode
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["search", "layers", "similar", "stats"])
    ap.add_argument("query", nargs="*")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--dur-min", type=float)
    ap.add_argument("--dur-max", type=float)
    ap.add_argument("--ch", choices=["mono", "stereo", "multi"])
    ap.add_argument("--kind", choices=["short", "one-shot", "steady", "evolving"])
    ap.add_argument("--mode", choices=["sfx", "music"], help="search sound effects or music (default: everything)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--explain", action="store_true")
    a = ap.parse_args()
    ix = open_index()
    out = None
    if a.cmd == "stats":
        out = ix.stats()
        out["finder_root"] = finder_root() if not ix.multi else None
        if ix.multi:
            out["locations"] = {x["key"]: x["root"] for x in ix.sources}
        if not a.json:
            for k, v in out.items():
                print("%-14s %s" % (k, v))
    elif a.cmd == "search":
        q = " ".join(a.query)
        out = show(ix, ix.search(q, a.top, filters_from(a), explain=a.explain or a.json), a.json)
    elif a.cmd == "layers":
        out = {}
        for q in a.query:
            out[q] = show(ix, ix.search(q, a.top, filters_from(a), explain=a.json), a.json, title=q)
    elif a.cmd == "similar":
        key = " ".join(a.query)
        i = None
        cands = [key]
        if ix.multi:
            for src in ix.sources:  # a full path inside a location -> that location's rel
                if key.startswith(src["root"].rstrip("/") + "/"):
                    cands.append(src["key"] + "/" + key[len(src["root"].rstrip("/")) + 1:])
        else:
            root = finder_root()
            cands += [key.replace(root + "/", ""), key.replace(L.library_root() + "/", "")]
        for cand in cands:
            if cand in ix.by_rel:
                i = ix.by_rel[cand]
                break
        if i is None:
            low = key.lower()
            for j, r in enumerate(ix.recs):
                if r["name"].lower() == low or r["rel"].lower().endswith(low):
                    i = j
                    break
        if i is None:
            print("No file matches %r" % key)
            sys.exit(1)
        if not a.json:
            print("Like: %s" % ix.recs[i]["name"])
        out = show(ix, ix.similar(i, a.top, filters_from(a)), a.json)
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
