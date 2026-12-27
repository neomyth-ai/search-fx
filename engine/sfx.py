#!/usr/bin/env python3
"""Search the sound library and drive SearchFX Studio from a terminal or AI agent.

    # Classic & Agentic Search (~4 ms via live daemon when Search FX.app is open; offline fallback otherwise)
    python3 sfx.py search "slow wooden door creak, big stone room" --top 5 --compact
    python3 sfx.py layers "storm wind" "distant thunder" "horse gallop on stone" --compact
    python3 sfx.py similar "Sonnis/GDC 2018 - Game Audio Bundle/.../file.wav" --compact
    python3 sfx.py stats --json
    python3 sfx.py schema --compact

    # Stage / Pull a Sound with Sub-Clip Trim, Pitch, or 8-Module Story FX (never touches originals)
    python3 sfx.py pull "heavy iron blade clash" --dest ./SFX --preset temple_echo --out Shot04_Clash --compact

    # Headless SearchFX Studio Post-Production & -16 LUFS / Premiere / Resolve Delivery
    python3 sfx.py studio cues --compact
    python3 sfx.py studio spot ./Scene04_Cut.mp4 --density balanced --compact
    python3 sfx.py studio set-fx cue_hit1 --preset sub_impact --compact
    python3 sfx.py studio deliver --format all --target neomyth_ott --out-dir ./Exports --compact

With the Mac app installed, every command searches all connected locations:
    "/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx search "door creak" --compact
    "/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run mcp
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_api as AG  # noqa: E402
import sfxlib as L      # noqa: E402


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


def print_human_rows(rows, title=None):
    if title:
        print("\n## %s" % title)
    if not rows:
        print("  (nothing found)")
    for n, r in enumerate(rows, 1):
        ch = {1: "mono", 2: "stereo"}.get(r.get("ch"), "%sch" % r.get("ch"))
        bits = [fmt_dur(r.get("dur")), ch]
        if r.get("kind"):
            bits.append(r["kind"])
        if r.get("peak_offset_s"):
            bits.append("hit@%.2fs" % float(r["peak_offset_s"]))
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


def show(ix, hits, as_json, title=None, compact=False):
    if compact:
        rows = [
            AG.compact_hit(ix, h, record_path(ix, ix.recs[h["i"]]), compute_peak_offset=(idx < 5))
            for idx, h in enumerate(hits)
        ]
        if as_json:
            return rows
        return print_human_rows(rows, title=title)
    rows = []
    for h in hits:
        r = ix.recs[h["i"]]
        pr = L.public_record(r, record_path(ix, r))
        pr.update({k: v for k, v in h.items() if k != "i"})
        rows.append(pr)
    if as_json:
        return rows
    return print_human_rows(rows, title=title)


def filters_from(a):
    f = {}
    if getattr(a, "dur_min", None) is not None:
        f["dur_min"] = a.dur_min
    if getattr(a, "dur_max", None) is not None:
        f["dur_max"] = a.dur_max
    if getattr(a, "ch", None):
        f["ch"] = a.ch
    if getattr(a, "kind", None):
        f["kind"] = a.kind
    if getattr(a, "mode", None):
        f["mode"] = a.mode
    return f


def emit_json(data, compact=False):
    if compact:
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(data, ensure_ascii=False, indent=1))


def _parse_trim(trim_str):
    if not trim_str:
        return None, None
    parts = str(trim_str).split(":", 1)
    s0 = float(parts[0]) if parts[0].strip() else None
    s1 = float(parts[1]) if len(parts) > 1 and parts[1].strip() else None
    return s0, s1


def main():
    ap = argparse.ArgumentParser(description="Search FX & SearchFX Studio CLI / Agent Interface")
    ap.add_argument("cmd", choices=["search", "layers", "similar", "stats", "schema", "pull", "studio"])
    ap.add_argument("query", nargs="*")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--dur-min", type=float)
    ap.add_argument("--dur-max", type=float)
    ap.add_argument("--ch", choices=["mono", "stereo", "multi"])
    ap.add_argument("--kind", choices=["short", "one-shot", "steady", "evolving"])
    ap.add_argument("--mode", choices=["sfx", "music"], help="search sound effects or music (default: everything)")
    ap.add_argument("--json", action="store_true", help="machine-readable JSON output")
    ap.add_argument("--compact", "--agent", dest="compact", action="store_true",
                    help="token-lean single-line JSON with exact peak_offset_s transient timestamps (~85%% fewer tokens)")
    ap.add_argument("--explain", action="store_true")
    ap.add_argument("--offline", action="store_true", help="bypass live Search FX daemon and open disk index directly")
    # Pull & FX flags
    ap.add_argument("--dest", default="", help="destination folder for `pull`")
    ap.add_argument("--id", dest="rec_id", type=int, default=None, help="exact sound index `i` for `pull`")
    ap.add_argument("--out", default="", help="output filename stem for `pull`")
    ap.add_argument("--trim", default="", help="sub-clip trim range START:END in seconds (e.g. 0.15:1.80)")
    ap.add_argument("--pitch", type=float, default=0.0, help="pitch shift in semitones (-12..+12)")
    ap.add_argument("--gain-db", type=float, default=0.0, help="gain adjustment in dB")
    ap.add_argument("--preset", default="", help="Story FX preset id (e.g. temple_echo, next_room, sub_impact, reverse_riser)")
    ap.add_argument("--fx", default="", help="JSON dict of custom FX overrides")
    # Studio flags
    ap.add_argument("--density", choices=["sparse", "balanced", "rich"], default="balanced")
    ap.add_argument("--format", dest="deliver_fmt", choices=["master", "nle", "all"], default="all")
    ap.add_argument("--target", default="neomyth_ott", help="loudness target (neomyth_ott, ott_punch, youtube_web, cinema_dynamic)")
    ap.add_argument("--out-dir", default="", help="destination folder for `studio deliver`")
    ap.add_argument("--prompt", default="", help="replacement description for `studio change`")
    a = ap.parse_args()

    as_json = bool(a.json or a.compact)
    use_daemon = bool(os.environ.get("SFX_APP") == "1" and not a.offline)

    # 1. Self-describing Agent Schema
    if a.cmd == "schema":
        if use_daemon:
            live = AG.call_live_daemon({"action": "schema"}, timeout=4.0)
            if live and live.get("ok"):
                emit_json(live, compact=a.compact or not a.json)
                return
        ix = open_index()
        emit_json(AG.build_schema(index=ix, daemon_live=False), compact=a.compact or not a.json)
        return

    # 2. Pull / Stage Sound with Optional Trim, Pitch & 8-Module Story FX
    if a.cmd == "pull":
        if not a.dest:
            sys.stderr.write("error: `pull` requires --dest <folder>\n")
            sys.exit(2)
        s0, s1 = _parse_trim(a.trim)
        fx_patch = json.loads(a.fx) if a.fx.strip() else None
        q_str = " ".join(a.query).strip()
        if use_daemon:
            live = AG.call_live_daemon({
                "action": "pull",
                "query": q_str,
                "i": a.rec_id,
                "dest_dir": os.path.abspath(os.path.expanduser(a.dest)),
                "out_name": a.out,
                "start_s": s0,
                "end_s": s1,
                "semitones": a.pitch,
                "gain_db": a.gain_db,
                "preset": a.preset,
                "fx": fx_patch,
                "filters": filters_from(a),
            }, timeout=30.0)
            if live and live.get("ok"):
                if as_json:
                    emit_json(live, compact=a.compact)
                else:
                    print("Staged: %s (%.2fs, hit@%.2fs)%s" % (
                        live["path"], live["dur"], live.get("peak_offset_s") or 0.0,
                        (" [" + ", ".join(live["fx_applied"]) + "]") if live.get("fx_applied") else "",
                    ))
                return
        ix = open_index()
        res = AG.pull_sound_with_fx(
            ix,
            dest_dir=a.dest,
            query=q_str,
            rec_idx=a.rec_id,
            filters=filters_from(a),
            out_name=a.out,
            start_s=s0,
            end_s=s1,
            semitones=a.pitch,
            gain_db=a.gain_db,
            preset=a.preset,
            fx_patch=fx_patch,
        )
        if as_json:
            emit_json(res, compact=a.compact)
        else:
            print("Staged: %s (%.2fs, hit@%.2fs)%s" % (
                res["path"], res["dur"], res.get("peak_offset_s") or 0.0,
                (" [" + ", ".join(res["fx_applied"]) + "]") if res.get("fx_applied") else "",
            ))
        return

    # 3. Headless SearchFX Studio Timeline & Final Delivery Commands
    if a.cmd == "studio":
        sub = (a.query[0] if a.query else "cues").lower()
        rest = a.query[1:]
        fx_patch = json.loads(a.fx) if a.fx.strip() else None
        if sub in ("status", "cues"):
            payload = {"action": "studio_cues"}
        elif sub == "spot":
            if not rest:
                sys.stderr.write("error: `studio spot` requires a video path\n")
                sys.exit(2)
            payload = {"action": "studio_spot", "video_path": os.path.abspath(os.path.expanduser(rest[0])), "density": a.density, "wait": True}
        elif sub in ("set-fx", "set-track-fx"):
            if not rest:
                sys.stderr.write("error: `studio %s` requires a cue id (or track lane)\n" % sub)
                sys.exit(2)
            op = "set_track_fx" if sub == "set-track-fx" else "set_fx"
            payload = {"action": "studio_edit", "op": op, "id": rest[0], "preset": a.preset, "fx": fx_patch}
        elif sub in ("next-alt", "swap"):
            if not rest:
                sys.stderr.write("error: `studio next-alt` requires a cue id\n")
                sys.exit(2)
            payload = {"action": "studio_edit", "op": "next_alt", "id": rest[0]}
        elif sub == "change":
            if not rest or not (a.prompt or len(rest) > 1):
                sys.stderr.write("error: `studio change <cue_id> --prompt \"...\"` required\n")
                sys.exit(2)
            prompt_txt = a.prompt or " ".join(rest[1:])
            payload = {"action": "studio_edit", "op": "describe_change", "id": rest[0], "prompt": prompt_txt}
        elif sub == "deliver":
            payload = {
                "action": "studio_deliver",
                "format": a.deliver_fmt,
                "target": a.target,
                "out_dir": os.path.abspath(os.path.expanduser(a.out_dir)) if a.out_dir else "",
            }
        else:
            sys.stderr.write("error: unknown studio subcommand %r (use cues, spot, set-fx, set-track-fx, next-alt, change, deliver)\n" % sub)
            sys.exit(2)

        live = AG.call_live_daemon(payload, timeout=240.0) if use_daemon else None
        if live is not None:
            emit_json(live, compact=a.compact or not a.json)
            if not live.get("ok", True):
                sys.exit(1)
            return

        # Offline Studio fallback when Search FX.app is closed
        os.environ["SFX_APP"] = "1"
        import appdata as A
        import spotter as SP
        import studio as ST
        sm = ST.StudioManager(A.data_dir())
        spot_p = os.path.join(A.data_dir(), "spot_session.json")
        sess = sm.load_active_session(spot_p)
        if sub in ("status", "cues"):
            emit_json(AG.compact_studio_cues(sess, sm.snapshot(spot_p, A.load_settings())), compact=a.compact or not a.json)
            return
        ix = open_index()
        if sub == "spot":
            sess = SP.spot_video(payload["video_path"], ix, mode="local", density=a.density)
            sm.save_active_session(sess, push_history=True)
            L.write_json(spot_p, sess)
            emit_json(AG.compact_studio_cues(sess, sm.snapshot(spot_p, A.load_settings())), compact=a.compact or not a.json)
            return
        if not sess:
            emit_json({"ok": False, "error": "No active Studio session."}, compact=True)
            sys.exit(1)
        if sub in ("set-fx", "set-track-fx"):
            sub_act = "set_track_fx" if sub == "set-track-fx" else "set_clip_fx"
            res = sm.apply_timeline_action(sess, {"sub_action": sub_act, "id": rest[0], "lane": rest[0], "preset": a.preset, "fx": fx_patch}, ix)
            L.write_json(spot_p, res["session"])
            emit_json(AG.compact_studio_cues(res["session"]), compact=a.compact or not a.json)
            return
        if sub == "deliver":
            base_out = payload["out_dir"] or os.path.join(A.cache_dir(), "agent_deliver")
            out = {"ok": True}
            if a.deliver_fmt in ("master", "all"):
                out["mixdown"] = ST.render_studio_mixdown(sess, ix, os.path.join(base_out, "Master"), loudness_target=a.target)
            if a.deliver_fmt in ("nle", "all"):
                out["nle_export"] = SP.export_spot_package(sess, ix, base_out, include_alternates=True)
            emit_json(out, compact=a.compact or not a.json)
            return
        emit_json({"ok": False, "error": "Start Search FX.app for live `%s`." % sub}, compact=True)
        sys.exit(1)

    # 4. Fast-path live daemon for `search` and `layers` (~4 ms, 0 MB extra RAM!)
    if use_daemon and a.cmd in ("search", "layers"):
        if a.cmd == "search":
            q_str = " ".join(a.query)
            live = AG.call_live_daemon({
                "action": "search",
                "query": q_str,
                "top": a.top,
                "filters": filters_from(a),
                "compact": bool(a.compact),
                "explain": bool(a.explain or as_json),
            }, timeout=8.0)
            if live and live.get("ok") and isinstance(live.get("results"), list):
                rows = live["results"]
                if as_json:
                    emit_json(rows, compact=a.compact)
                else:
                    print_human_rows(rows)
                return
        elif a.cmd == "layers":
            live = AG.call_live_daemon({
                "action": "layers",
                "queries": list(a.query),
                "top": a.top,
                "filters": filters_from(a),
                "compact": bool(a.compact),
                "explain": bool(as_json),
            }, timeout=12.0)
            if live and live.get("ok") and isinstance(live.get("layers"), dict):
                layers = live["layers"]
                if as_json:
                    emit_json(layers, compact=a.compact)
                else:
                    for q_item in a.query:
                        print_human_rows(layers.get(q_item) or [], title=q_item)
                return

    # 5. Direct Offline Disk Index Execution
    ix = open_index()
    out = None
    if a.cmd == "stats":
        out = ix.stats()
        out["finder_root"] = finder_root() if not ix.multi else None
        if ix.multi:
            out["locations"] = {x["key"]: x["root"] for x in ix.sources}
        if not as_json:
            for k, v in out.items():
                print("%-14s %s" % (k, v))
    elif a.cmd == "search":
        q = " ".join(a.query)
        out = show(ix, ix.search(q, a.top, filters_from(a), explain=a.explain or as_json), as_json, compact=a.compact)
    elif a.cmd == "layers":
        out = {}
        for q in a.query:
            out[q] = show(ix, ix.search(q, a.top, filters_from(a), explain=as_json), as_json, title=q, compact=a.compact)
    elif a.cmd == "similar":
        key = " ".join(a.query)
        i = None
        cands = [key]
        if ix.multi:
            for src in ix.sources:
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
        if not as_json:
            print("Like: %s" % ix.recs[i]["name"])
        out = show(ix, ix.similar(i, a.top, filters_from(a)), as_json, compact=a.compact)
    if as_json:
        emit_json(out, compact=a.compact)


if __name__ == "__main__":
    main()
