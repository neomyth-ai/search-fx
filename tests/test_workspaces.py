#!/usr/bin/env python3
"""Tests for custom workspace creation, disk persistence across restarts/ports, and window bounds."""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))

PASS = 0
FAIL = 0


def check(cond, label, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % label)
    else:
        FAIL += 1
        print("FAIL  %s %s" % (label, ("— " + str(detail)) if detail else ""))


def http_json(url, data=None):
    headers = {}
    raw = None
    if data is not None:
        raw = json.dumps(data).encode("utf-8")
        headers = {"Content-Type": "application/json", "X-SFX": "1"}
    req = urllib.request.Request(url, data=raw, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    tmp = tempfile.mkdtemp(prefix="sfx-test-workspaces-")
    try:
        os.environ["SFX_APP"] = "1"
        os.environ["SFX_DATA"] = os.path.join(tmp, "data")
        import appdata as A
        import server

        # 1. Window bounds persistence on disk
        wb0 = A.window_bounds_public()
        check(wb0 == {}, "Initial window bounds empty before first resize", wb0)
        A.set_window_bounds(width=1680, height=980, x=72, y=48)
        wb1 = A.window_bounds_public()
        check(wb1 == {"width": 1680, "height": 980, "x": 72, "y": 48}, "Window bounds persisted to settings.json", wb1)
        # Reject absurd / sub-min window sizes
        A.set_window_bounds(width=320, height=200)
        check(A.window_bounds_public()["width"] == 1680, "Sub-minimum window width ignored safely")

        # 2. Boot server #1 on ephemeral port A
        srv1, url1 = server.start_app(0)
        threading.Thread(target=srv1.serve_forever, daemon=True).start()
        for _ in range(50):
            try:
                http_json(url1 + "api/workspace")
                break
            except Exception:
                time.sleep(0.1)

        init_ws = http_json(url1 + "api/workspace")["workspace"]
        check(init_ws["state"]["has_saved"] is False, "Fresh workspace reports has_saved=False")
        check(init_ws["custom_workspaces"] == [], "Fresh custom_workspaces list is empty")

        # 3. User arranges custom panel dock tree + opens Mix & FX + widens right sidebar in Studio mode
        custom_tree = {
            "type": "row",
            "sizes": [0.28, 0.72],
            "children": [
                {"type": "panel", "id": "monitor"},
                {
                    "type": "col",
                    "sizes": [0.54, 0.24, 0.22],
                    "children": [
                        {"type": "panel", "id": "timeline"},
                        {"type": "panel", "id": "cues"},
                        {
                            "type": "row",
                            "sizes": [0.6, 0.4],
                            "children": [
                                {"type": "panel", "id": "mixer"},
                                {"type": "panel", "id": "fx"},
                            ],
                        },
                    ],
                },
            ],
        }
        state_payload = {
            "view": "video",
            "kind": "sfx",
            "preset": "custom",
            "tree": custom_tree,
            "max_id": "",
            "console_open": True,
            "fx_open": True,
            "side_width": 316,
            "side_right": True,
            "side_collapsed": False,
        }
        r_save = http_json(url1 + "api/workspace", {"action": "save_state", "state": state_payload})
        check(r_save["ok"] is True, "save_state succeeded")

        # 4. Save named custom workspaces
        r_c1 = http_json(url1 + "api/workspace", {
            "action": "save_custom",
            "name": "Director 9:16 Edit",
            "state": state_payload,
        })
        check(r_c1["ok"] is True and bool(r_c1.get("id")), "Saved custom workspace 'Director 9:16 Edit'")
        ws_id_1 = r_c1["id"]

        alt_state = dict(state_payload, console_open=False, fx_open=False, side_collapsed=True, side_width=240)
        r_c2 = http_json(url1 + "api/workspace", {
            "action": "save_custom",
            "name": "Dialogue Spotting",
            "state": alt_state,
        })
        check(r_c2["ok"] is True and len(r_c2["workspace"]["custom_workspaces"]) == 2, "Saved second custom workspace")
        ws_id_2 = r_c2["id"]

        # 5. Update & rename custom workspace
        upd_state = dict(state_payload, side_width=344)
        r_upd = http_json(url1 + "api/workspace", {
            "action": "update_custom",
            "id": ws_id_1,
            "state": upd_state,
        })
        w1 = next(c for c in r_upd["workspace"]["custom_workspaces"] if c["id"] == ws_id_1)
        check(w1["layout"]["side_width"] == 344, "update_custom overwrote saved workspace layout", w1)

        r_ren = http_json(url1 + "api/workspace", {
            "action": "rename_custom",
            "id": ws_id_1,
            "name": "Director 9:16 Master",
        })
        w1_ren = next(c for c in r_ren["workspace"]["custom_workspaces"] if c["id"] == ws_id_1)
        check(w1_ren["name"] == "Director 9:16 Master", "rename_custom updated workspace name", w1_ren)

        # Shut down server #1 and boot server #2 on a DIFFERENT random port (simulates quitting & reopening Search FX.app!)
        srv1.shutdown()
        srv1.server_close()

        srv2, url2 = server.start_app(0)
        threading.Thread(target=srv2.serve_forever, daemon=True).start()
        for _ in range(50):
            try:
                http_json(url2 + "api/workspace")
                break
            except Exception:
                time.sleep(0.1)

        check(url1 != url2, "Restarted app bound a fresh localhost port", "%s vs %s" % (url1, url2))
        reopened = http_json(url2 + "api/workspace")["workspace"]
        st2 = reopened["state"]
        check(st2["has_saved"] is True and st2["view"] == "video", "Reopened app remembers Studio mode on disk", st2)
        check(st2["active_custom_id"] == ws_id_1, "Reopened app remembers active custom workspace ID", st2)
        check(st2["console_open"] is True and st2["fx_open"] is True, "Reopened app remembers open Mix & FX drawers", st2)
        check(st2["side_width"] == 344 and st2["side_right"] is True, "Reopened app remembers sidebar width & right-dock", st2)
        check(st2["tree"]["sizes"] == [0.28, 0.72], "Reopened app restores exact custom dock splitter ratios", st2["tree"])
        check(len(reopened["custom_workspaces"]) == 2, "Reopened app restores all named custom workspaces")

        # Verify /api/status also exposes workspace snapshot
        st_api = http_json(url2 + "api/status")
        check("workspace" in st_api and len(st_api["workspace"]["custom_workspaces"]) == 2, "/api/status includes workspace payload")

        # 6. Delete second custom workspace & verify malformed tree resilience
        r_del = http_json(url2 + "api/workspace", {"action": "delete_custom", "id": ws_id_2})
        check(len(r_del["workspace"]["custom_workspaces"]) == 1, "delete_custom removed second workspace")

        r_bad = http_json(url2 + "api/workspace", {
            "action": "save_state",
            "state": {"tree": {"type": "panel", "id": "nonexistent_panel"}, "side_width": 99999},
        })
        check(r_bad["workspace"]["state"]["tree"] is None and r_bad["workspace"]["state"]["side_width"] == 500,
              "Malformed panel IDs and out-of-range widths sanitized safely")

        srv2.shutdown()
        srv2.server_close()
        server.shutdown()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if FAIL:
        print("\n%d FAILED (%d passed)" % (FAIL, PASS))
        sys.exit(1)
    print("\nALL PASS (%d checks)" % PASS)


if __name__ == "__main__":
    main()
