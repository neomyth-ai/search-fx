#!/usr/bin/env python3
"""End-to-end tests for v2.3.1 Studio instant-open, Refresh button, 4ms Agentic CLI/API, and STDIO MCP server."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import numpy as np
import soundfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))


def _http_json(url, body=None, token=""):
    hdrs = {"X-SFX": "1"}
    data = None
    if token:
        hdrs["X-SFX-Token"] = token
    if body is not None:
        hdrs["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, json.loads(r.read() or b"{}")


def main():
    tmp = tempfile.mkdtemp(prefix="sfx-test_agentic-")
    data_dir = os.path.join(tmp, "data")
    lib_dir = os.path.join(tmp, "lib")
    pull_dir = os.path.join(tmp, "pulled")
    os.makedirs(os.path.join(lib_dir, "Impacts"), exist_ok=True)
    os.makedirs(os.path.join(lib_dir, "Ambience"), exist_ok=True)
    os.makedirs(data_dir, exist_ok=True)

    sr = 48000
    t = np.arange(int(sr * 1.8), dtype=np.float32) / sr
    # Sound with a distinct transient peak at ~0.45s so peak_offset_s is verifiable
    env = np.exp(-((t - 0.45) ** 2) / (2 * 0.04 ** 2))
    wav_hit = os.path.join(lib_dir, "Impacts", "iron sword blade clang 01.wav")
    sf.write(wav_hit, (0.8 * np.sin(2 * np.pi * 420.0 * t) * env).astype(np.float32), sr, subtype="PCM_24")

    wav_amb = os.path.join(lib_dir, "Ambience", "stone temple wind drone.wav")
    sf.write(wav_amb, (0.25 * np.sin(2 * np.pi * 130.0 * t)).astype(np.float32), sr, subtype="PCM_24")

    os.environ["SFX_APP"] = "1"
    os.environ["SFX_DATA"] = data_dir
    os.environ["SFX_MODELS"] = os.path.join(ROOT, "tests", "fixtures", "models", "clap")

    import server
    import appdata as A

    # 1. Verify UI serves #refreshAppBtn, refreshWorkspace, Cmd+R shortcut, hydrateStudioBoot, and /api/peaks_batch
    ui_txt = open(os.path.join(ROOT, "engine", "ui", "index.html"), encoding="utf-8").read()
    for must in ('id="refreshAppBtn"', "async function refreshWorkspace(", "async function hydrateStudioBoot(", "/api/peaks_batch"):
        assert must in ui_txt, f"Missing {must} in index.html"
    print("PASS UI includes Refresh button, Cmd+R workspace refresh, instant Studio boot hydration, and batched peaks")

    # 2. Start server WITHOUT booting index yet (simulates 0.0s cold external drive spin-up!)
    srv = server.Server(("127.0.0.1", 0), server.Handler)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    rt_path = os.path.join(data_dir, "runtime_server.json")
    server.NX.write_runtime_discovery(data_dir, port, server.EXT_TOKEN)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        # While STATE["ix"] is still None, Studio & Agent schema MUST respond 200 immediately (zero 503 lockout!)
        assert server.ix() is None
        code_sp, sp0 = _http_json(base + "/api/spot")
        assert code_sp == 200 and "studio" in sp0
        code_st, st0 = _http_json(base + "/api/studio", {"action": "create_project", "name": "Agentic Film"})
        assert code_st == 200 and st0.get("ok") is True
        code_ag, ag0 = _http_json(base + "/api/agent")
        assert code_ag == 200 and ag0.get("ok") is True and ag0.get("daemon_live") is True
        print("PASS Studio & Agent schema respond 200 at 0.0s even before sound library index finishes loading", ag0["version"])

        # 3. Add library & index sounds
        A.add_location(lib_dir, "Vault")
        subprocess.run([sys.executable, os.path.join(ROOT, "engine", "build_index.py"), "sync"],
                       env=dict(os.environ, SFX_LIBRARY=lib_dir, SFX_INDEX=os.path.join(lib_dir, ".searchfx")),
                       check=True, stdout=subprocess.DEVNULL)
        server.load_index()
        assert len(server.ix().recs) == 2

        # 4. Test POST /api/peaks_batch
        code_pb, pb = _http_json(base + "/api/peaks_batch", {"indices": [0, 1]})
        assert code_pb == 200 and pb.get("ok") and "0" in pb["peaks"] and "1" in pb["peaks"]
        print("PASS /api/peaks_batch hydrates multiple waveform peaks in 1 round-trip", len(pb["peaks"]))

        # 5. Test _slim_session_for_wire payload slimming
        fat_cand = {
            "i": 0, "name": "iron sword blade clang 01", "path": wav_hit, "dur": 1.8,
            "desc": "x" * 600, "heard": ["sword", "metal", "impact"], "supplier": "Vendor", "bundle": "Pack", "url": "https://example.com",
        }
        fat_sess = {
            "ok": True,
            "video": {"path": "", "name": "Seq", "stem": "Seq", "duration": 10.0, "fps": 24.0},
            "cues": [{"id": "c1", "lane": "hits", "hit": 1.0, "timeline_in": 0.6, "timeline_out": 2.4,
                      "label": "Sword Clash", "selected": 0, "candidates": [dict(fat_cand) for _ in range(24)]}],
        }
        server._save_spot_session(fat_sess, push_history=False)
        _, sp1 = _http_json(base + "/api/spot")
        raw_fat = len(json.dumps(fat_sess))
        raw_slim = len(json.dumps(sp1["session"]))
        assert raw_slim < raw_fat * 0.35 and len(sp1["session"]["cues"][0]["candidates"]) == 24
        print("PASS _slim_session_for_wire cuts Studio wire JSON by >65% while keeping all 24 candidates",
              {"fat_bytes": raw_fat, "slim_bytes": raw_slim})

        # 6. Test 4ms Live Daemon Agentic CLI (`sfx.py --compact`, `schema`, `pull --preset temple_echo`, `studio`)
        env_cli = dict(os.environ, SFX_APP="1", SFX_DATA=data_dir, SFX_RUNTIME_JSON=rt_path)
        t0 = time.time()
        out_search = subprocess.check_output(
            [sys.executable, os.path.join(ROOT, "engine", "sfx.py"), "search", "iron sword", "--top", "2", "--compact"],
            env=env_cli, text=True,
        ).strip()
        dt_ms = (time.time() - t0) * 1000.0
        rows = json.loads(out_search)
        assert isinstance(rows, list) and len(rows) >= 1
        assert "peak_offset_s" in rows[0] and 0.25 <= rows[0]["peak_offset_s"] <= 0.65
        print(f"PASS Agentic CLI `sfx search --compact` returned transient peak_offset_s={rows[0]['peak_offset_s']}s in {dt_ms:.1f}ms")

        out_pull = subprocess.check_output(
            [sys.executable, os.path.join(ROOT, "engine", "sfx.py"), "pull", "iron sword",
             "--dest", pull_dir, "--out", "Shot02_Temple_Clash", "--preset", "temple_echo", "--compact"],
            env=env_cli, text=True,
        ).strip()
        pulled = json.loads(out_pull)
        assert pulled.get("ok") and os.path.isfile(pulled["path"]) and pulled["dur"] > 1.85 and len(pulled["fx_applied"]) >= 1
        print("PASS Agentic CLI `sfx pull --preset temple_echo` rendered 48kHz Wet-FX WAV with reverb tail",
              {"dur": pulled["dur"], "fx": pulled["fx_applied"]})

        out_st = subprocess.check_output(
            [sys.executable, os.path.join(ROOT, "engine", "sfx.py"), "studio", "set-fx", "c1", "--preset", "sub_impact", "--compact"],
            env=env_cli, text=True,
        ).strip()
        st_cues = json.loads(out_st)
        assert st_cues.get("ok") and st_cues["cues"][0].get("fx")
        print("PASS Agentic CLI `sfx studio set-fx --preset sub_impact` updated live Studio timeline", st_cues["cues"][0]["fx"])

        # 7. Test Built-in Zero-Dependency STDIO MCP Server (`engine/mcp_server.py`)
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "sfx_search", "arguments": {"query": "stone temple wind", "top": 2}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "sfx_studio_cues", "arguments": {"op": "list"}}}),
        ]) + "\n"
        mcp_out = subprocess.check_output(
            [sys.executable, os.path.join(ROOT, "engine", "mcp_server.py")],
            input=mcp_reqs, env=env_cli, text=True, timeout=20,
        ).strip().splitlines()
        msgs = [json.loads(line) for line in mcp_out if line.strip()]
        assert len(msgs) == 4
        assert msgs[0]["result"]["serverInfo"]["name"] == "search-fx"
        tool_names = [t["name"] for t in msgs[1]["result"]["tools"]]
        assert "sfx_search" in tool_names and "sfx_pull_fx" in tool_names and "sfx_studio_deliver" in tool_names
        res_search = json.loads(msgs[2]["result"]["content"][0]["text"])
        assert res_search["ok"] and len(res_search["results"]) >= 1
        res_cues = json.loads(msgs[3]["result"]["content"][0]["text"])
        assert res_cues["ok"] and res_cues["cue_count"] == 1
        print("PASS Built-in STDIO MCP server (`--sfx-run mcp`) passed initialize, tools/list, sfx_search, and sfx_studio_cues", tool_names)

        print("ALL PASS")
    finally:
        srv.shutdown()


if __name__ == "__main__":
    main()
