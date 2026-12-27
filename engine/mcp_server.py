#!/usr/bin/env python3
"""Built-in zero-dependency STDIO MCP Server for Search FX & SearchFX Studio.

Launch from Claude Code, Claude Desktop, Cursor, or Antigravity MCP config:
    "/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run mcp

Automatically routes through the live running Search FX daemon (~4 ms, 0 MB extra RAM) when open,
or falls back cleanly to direct local index execution when Search FX.app is closed.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_api as AG  # noqa: E402
import sfxlib as L      # noqa: E402
import spotter as SP    # noqa: E402
import studio as ST     # noqa: E402

MCP_PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "sfx_schema",
        "description": "Inspect Search FX library stats, active Studio cut, Story FX presets, reverb spaces, worldizers, and loudness targets.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "sfx_search",
        "description": "Search local sound effects or music by acoustic sound (CLAP) + metadata. Returns compact paths and exact `peak_offset_s` hit timestamps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural sound description, e.g. 'heavy iron blade clash'"},
                "queries": {"type": "array", "items": {"type": "string"}, "description": "Optional multi-layer batch queries"},
                "mode": {"type": "string", "enum": ["sfx", "music"], "description": "Filter sfx or music"},
                "top": {"type": "integer", "default": 5},
                "dur_max": {"type": "number"},
            },
        },
    },
    {
        "name": "sfx_pull_fx",
        "description": "Stage a sound into a project folder with optional sub-clip trim, pitch shift, gain, and 8-module Story FX preset (48kHz 24-bit WAV; never alters originals).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dest_dir": {"type": "string", "description": "Destination folder for staged WAV"},
                "query": {"type": "string", "description": "Search query if `i` is omitted"},
                "i": {"type": "integer", "description": "Exact sound record index from sfx_search"},
                "out_name": {"type": "string", "description": "Optional output filename stem"},
                "start_s": {"type": "number"},
                "end_s": {"type": "number"},
                "semitones": {"type": "number", "default": 0},
                "gain_db": {"type": "number", "default": 0},
                "preset": {"type": "string", "description": "Story FX preset id (e.g. temple_echo, next_room, sub_impact, reverse_riser)"},
                "fx": {"type": "object", "description": "Optional custom FX parameter overrides"},
            },
            "required": ["dest_dir"],
        },
    },
    {
        "name": "sfx_studio_cues",
        "description": "Read or edit the active SearchFX Studio 7-track timeline (list compact cues, spot a video cut, swap cues, or apply clip/track FX).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["list", "spot", "set_fx", "set_track_fx", "next_alt", "describe_change"], "default": "list"},
                "video_path": {"type": "string", "description": "For op='spot': path to .mp4/.mov video cut"},
                "density": {"type": "string", "enum": ["sparse", "balanced", "rich"], "default": "balanced"},
                "id": {"type": "string", "description": "Cue id (or lane name for set_track_fx)"},
                "preset": {"type": "string"},
                "fx": {"type": "object"},
                "prompt": {"type": "string", "description": "For op='describe_change': plain-English replacement"},
            },
        },
    },
    {
        "name": "sfx_studio_deliver",
        "description": "Render final 48kHz 24-bit Broadcast Master WAV (-16/-15/-14/-24 LUFS, <=-1.0 dBTP) + M&E + lossless video mux and/or Wet-FX Premiere .xml & Resolve .fcpxml.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["master", "nle", "all"], "default": "all"},
                "target": {"type": "string", "enum": ["neomyth_ott", "ott_punch", "youtube_web", "cinema_dynamic"], "default": "neomyth_ott"},
                "out_dir": {"type": "string", "description": "Optional destination directory"},
            },
        },
    },
]

_FALLBACK_IX = None


def _get_fallback_index():
    global _FALLBACK_IX
    if _FALLBACK_IX is None:
        if os.environ.get("SFX_APP") == "1":
            import appdata as A
            os.environ.setdefault("SFX_MODELS", A.model_dir())
            _FALLBACK_IX = L.Index(sources=A.sources())
        else:
            _FALLBACK_IX = L.Index()
    return _FALLBACK_IX


def _dispatch_tool(name, args):
    args = args or {}
    if name == "sfx_schema":
        live = AG.call_live_daemon({"action": "schema"}, timeout=4.0)
        if live and live.get("ok"):
            return live
        ix = _get_fallback_index()
        return AG.build_schema(index=ix, daemon_live=False)

    if name == "sfx_search":
        qs = args.get("queries")
        payload = {
            "action": "layers" if qs else "search",
            "query": args.get("query") or "",
            "queries": qs or [],
            "top": int(args.get("top") or 5),
            "mode": args.get("mode") or "",
            "dur_max": args.get("dur_max"),
        }
        live = AG.call_live_daemon(payload, timeout=10.0)
        if live and live.get("ok"):
            return live
        ix = _get_fallback_index()
        flt = {}
        if args.get("mode"):
            flt["mode"] = args["mode"]
        if args.get("dur_max") is not None:
            flt["dur_max"] = float(args["dur_max"])
        top = max(1, min(50, int(args.get("top") or 5)))
        if qs:
            layers = {}
            for q in qs:
                hits = ix.search(q, top, flt, explain=True)
                layers[q] = [AG.compact_hit(ix, h, ix.path(ix.recs[h["i"]]), compute_peak_offset=(k < 3)) for k, h in enumerate(hits)]
            return {"ok": True, "layers": layers}
        q = str(args.get("query") or "").strip()
        hits = ix.search(q, top, flt, explain=True) if q else []
        return {"ok": True, "results": [AG.compact_hit(ix, h, ix.path(ix.recs[h["i"]]), compute_peak_offset=(k < 5)) for k, h in enumerate(hits)]}

    if name == "sfx_pull_fx":
        payload = dict(args, action="pull")
        live = AG.call_live_daemon(payload, timeout=30.0)
        if live and live.get("ok"):
            return live
        ix = _get_fallback_index()
        return AG.pull_sound_with_fx(
            ix,
            dest_dir=args.get("dest_dir"),
            query=args.get("query") or "",
            rec_idx=args.get("i"),
            out_name=args.get("out_name") or "",
            start_s=args.get("start_s"),
            end_s=args.get("end_s"),
            semitones=float(args.get("semitones") or 0.0),
            gain_db=float(args.get("gain_db") or 0.0),
            preset=args.get("preset") or "",
            fx_patch=args.get("fx"),
        )

    if name == "sfx_studio_cues":
        op = args.get("op") or "list"
        if op == "list":
            payload = {"action": "studio_cues"}
        elif op == "spot":
            payload = {"action": "studio_spot", "video_path": args.get("video_path") or "", "density": args.get("density") or "balanced", "wait": True}
        else:
            payload = dict(args, action="studio_edit", op=op)
        live = AG.call_live_daemon(payload, timeout=180.0)
        if live is not None:
            return live
        import appdata as A
        sm = ST.StudioManager(A.data_dir())
        spot_p = os.path.join(A.data_dir(), "spot_session.json")
        sess = sm.load_active_session(spot_p)
        if op == "list":
            return AG.compact_studio_cues(sess, sm.snapshot(spot_p, A.load_settings()))
        if op == "spot":
            ix = _get_fallback_index()
            vp = os.path.abspath(os.path.expanduser(str(args.get("video_path") or "")))
            sess = SP.spot_video(vp, ix, mode="local", density=args.get("density") or "balanced")
            sm.save_active_session(sess, push_history=True)
            L.write_json(spot_p, sess)
            return AG.compact_studio_cues(sess, sm.snapshot(spot_p, A.load_settings()))
        if not sess:
            return {"ok": False, "error": "No active Studio session."}
        ix = _get_fallback_index()
        if op in ("set_fx", "set_track_fx"):
            sub = "set_track_fx" if op == "set_track_fx" else "set_clip_fx"
            req = {"sub_action": sub, "id": args.get("id"), "lane": args.get("id"), "preset": args.get("preset"), "fx": args.get("fx")}
            res = sm.apply_timeline_action(sess, req, ix)
            L.write_json(spot_p, res["session"])
            return AG.compact_studio_cues(res["session"])
        return {"ok": False, "error": "Start Search FX.app or use set_fx / spot / list."}

    if name == "sfx_studio_deliver":
        payload = {"action": "studio_deliver", "format": args.get("format") or "all", "target": args.get("target") or "neomyth_ott", "out_dir": args.get("out_dir") or ""}
        live = AG.call_live_daemon(payload, timeout=240.0)
        if live is not None:
            return live
        import appdata as A
        sm = ST.StudioManager(A.data_dir())
        spot_p = os.path.join(A.data_dir(), "spot_session.json")
        sess = sm.load_active_session(spot_p)
        if not sess:
            return {"ok": False, "error": "No active Studio session to deliver."}
        ix = _get_fallback_index()
        fmt = args.get("format") or "all"
        base_out = args.get("out_dir") or os.path.join(A.cache_dir(), "agent_deliver")
        out = {"ok": True}
        if fmt in ("master", "all"):
            out["mixdown"] = ST.render_studio_mixdown(sess, ix, os.path.join(base_out, "Master"), loudness_target=args.get("target") or "neomyth_ott")
        if fmt in ("nle", "all"):
            out["nle_export"] = SP.export_spot_package(sess, ix, base_out, include_alternates=True)
        return out

    raise ValueError("Unknown MCP tool: %s" % name)


def _read_rpc_message(stream):
    """Support both newline-delimited JSON-RPC (MCP stdio standard) and Content-Length framed JSON-RPC."""
    line = stream.readline()
    if not line:
        return None, False
    stripped = line.strip()
    if not stripped:
        return {}, False
    if stripped.lower().startswith(b"content-length:"):
        length = int(stripped.split(b":", 1)[1].strip())
        while True:
            hdr = stream.readline()
            if not hdr or not hdr.strip():
                break
        body = stream.read(length)
        return json.loads(body.decode("utf-8")), True
    return json.loads(stripped.decode("utf-8")), False


def _write_rpc_message(stream, msg, framed=False):
    raw = json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framed:
        stream.write(("Content-Length: %d\r\n\r\n" % len(raw)).encode("ascii") + raw)
    else:
        stream.write(raw + b"\n")
    stream.flush()


def main(argv=None):
    # Redirect stray library prints to stderr so stdout stays 100% pure JSON-RPC
    proto_out = sys.stdout.buffer
    sys.stdout = sys.stderr
    stdin = sys.stdin.buffer
    while True:
        try:
            req, framed = _read_rpc_message(stdin)
        except Exception as e:
            _write_rpc_message(proto_out, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}})
            continue
        if req is None:
            break
        if not req:
            continue
        method = req.get("method") or ""
        rid = req.get("id")
        params = req.get("params") or {}
        if method.startswith("notifications/"):
            continue
        try:
            if method == "initialize":
                res = {
                    "protocolVersion": params.get("protocolVersion") or MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "search-fx", "version": ST.STUDIO_VERSION},
                }
            elif method == "ping":
                res = {}
            elif method == "tools/list":
                res = {"tools": TOOLS}
            elif method == "tools/call":
                t_name = params.get("name") or ""
                t_args = params.get("arguments") or {}
                data = _dispatch_tool(t_name, t_args)
                is_err = isinstance(data, dict) and data.get("ok") is False
                res = {
                    "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}],
                    "isError": bool(is_err),
                }
            else:
                _write_rpc_message(proto_out, {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found: %s" % method}}, framed)
                continue
            if rid is not None:
                _write_rpc_message(proto_out, {"jsonrpc": "2.0", "id": rid, "result": res}, framed)
        except Exception as e:
            if rid is not None:
                _write_rpc_message(proto_out, {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(e)})}],
                        "isError": True,
                    },
                }, framed)


if __name__ == "__main__":
    main(sys.argv[1:])
