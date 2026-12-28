#!/usr/bin/env python3
"""Automated Verification Suite for Search FX v2.3.4 Premiere Pro Default Keyboard Shortcuts,
Interactive Menu Sheet, & Pre-Existing NLE Shortcut Importer (.kys, .txt, .commandset, .json).

Verifies:
1. All 59 `SHORTCUT_DEFS` in `engine/ui/index.html` have zero duplicate default bindings across overlapping
   scopes (`global` vs `search`, `global` vs `studio`) in all 4 built-in presets (`premiere`, `resolve`, `fcp`, `classic`),
   and every action mapped by `PREMIERE_CMD_MAP`, `RESOLVE_CMD_MAP`, and `FCP_CMD_MAP` exists in `SHORTCUT_DEFS`.
2. Adobe Premiere Pro `.kys` XML parser (both macOS `<platform>macintosh</platform>` `0x80000000 + ASCII` + special VKs
   and Windows `<platform>windows</platform>` `<modifier.ctrl>` / Win32 VK codes).
3. DaVinci Resolve `.txt` (`command := KeyCombo`), Apple Final Cut Pro `.commandset` (XML & binary plist with NSEvent
   function-key Unicode), and Search FX `.json` shortcut profile importers.
4. Auto-discovery (`SC.discover_nle_profiles()`) in isolated mock home directory (`Documents/Adobe/Premiere Pro/*/Profile-*/Mac/*.kys`
   and `DaVinci Resolve/Preferences/Keyboard/*.txt`) without modifying any user files.
5. Live `/api/shortcuts` server API (`status`, `discover`, `set` merge + `__DEFAULT__` single-action reset,
   `import_upload` base64 `.kys` & `.txt`, `reset`, and settings persistence across reload).
"""

import atexit
import base64
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ENGINE = os.path.join(REPO, "engine")
sys.path.insert(0, ENGINE)

import shortcuts as SC  # noqa: E402

W = os.path.realpath(tempfile.mkdtemp(prefix="sfx-test-shortcuts-"))
atexit.register(lambda: shutil.rmtree(W, ignore_errors=True))

ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, ("— " + str(extra)) if extra != "" else "")


# ------------------------------------------------------------------ 1. UI SHORTCUT_DEFS Integrity & Zero Scope Collisions
ui_html = open(os.path.join(ENGINE, "ui", "index.html"), "r", encoding="utf-8").read()
m_defs = re.search(r"const SHORTCUT_DEFS\s*=\s*\[(.*?)\n\];", ui_html, re.S)
check("SHORTCUT_DEFS table is present in engine/ui/index.html", bool(m_defs))

ui_defs = []
if m_defs:
    for line in m_defs.group(1).splitlines():
        s = line.strip()
        if not s.startswith("{id:"):
            continue
        aid = re.search(r"id:\s*'([^']+)'", s).group(1)
        grp = re.search(r"group:\s*'([^']+)'", s).group(1)
        scp = re.search(r"scope:\s*'([^']+)'", s).group(1)
        row = {"id": aid, "group": grp, "scope": scp}
        for preset in ("premiere", "resolve", "fcp", "classic"):
            pm = re.search(preset + r":\s*(?:'([^']*)'|\"([^\"]*)\")", s)
            assert pm, "Missing %s binding on %s: %s" % (preset, aid, s)
            val = pm.group(1) if pm.group(1) is not None else pm.group(2)
            row[preset] = val.replace("\\\\", "\\")
        ui_defs.append(row)

ui_ids = {d["id"] for d in ui_defs}
check("89 shortcut actions defined across global, search, and studio scopes (including Clean & Split, Copy/Paste Clip, Reverse Clip & Mono Check)",
      len(ui_defs) == 89 and len(ui_ids) == len(ui_defs)
      and {"global.create_sfx", "global.clean_split", "studio.mark_in", "studio.mark_out", "studio.tool_razor",
           "studio.lift_range", "studio.extract_range", "studio.ai_range_sfx",
           "studio.copy_clip", "studio.paste_clip", "studio.reverse_clip", "studio.mono_check"}.issubset(ui_ids)
      and {"global", "search", "studio"}.issubset({d["scope"] for d in ui_defs}),
      "count=%d" % len(ui_defs))

# Check zero collisions within overlapping scopes for every built-in preset
collisions = []
for preset in ("premiere", "resolve", "fcp", "classic"):
    for i, a in enumerate(ui_defs):
        ba = a[preset].lower()
        if not ba:
            continue
        for b in ui_defs[i + 1:]:
            bb = b[preset].lower()
            if not bb or ba != bb:
                continue
            overlaps = (a["scope"] == b["scope"]) or (a["scope"] == "global") or (b["scope"] == "global")
            if overlaps:
                collisions.append((preset, ba, a["id"], b["id"]))

check("Zero duplicate default key bindings within overlapping scopes across all 4 presets",
      len(collisions) == 0, collisions)

# Verify every target action ID in PREMIERE_CMD_MAP, RESOLVE_CMD_MAP, and FCP_CMD_MAP exists in UI SHORTCUT_DEFS
missing_targets = []
for map_name, cmap in (("premiere", SC.PREMIERE_CMD_MAP), ("resolve", SC.RESOLVE_CMD_MAP), ("fcp", SC.FCP_CMD_MAP)):
    for nle_cmd, targets in cmap:
        for tid in targets:
            if tid not in ui_ids:
                missing_targets.append((map_name, nle_cmd, tid))
check("Every Premiere / Resolve / FCP importer command maps to valid UI SHORTCUT_DEFS IDs",
      len(missing_targets) == 0, missing_targets)

# Verify Premiere Pro default key signatures match official Premiere Pro defaults
by_id = {d["id"]: d for d in ui_defs}
check("Premiere Pro default bindings match Premiere Pro muscle memory (Space, J/K/L, I/O/Alt+x, ./,, Mod+k, Shift+5/6, Alt+Mod+k)",
      by_id["global.shortcuts"]["premiere"] == "Alt+Mod+k"
      and by_id["search.play_pause"]["premiere"] == "Space"
      and by_id["search.shuttle_left"]["premiere"] == "j"
      and by_id["search.shuttle_stop"]["premiere"] == "k"
      and by_id["search.shuttle_right"]["premiere"] == "l"
      and by_id["search.trim_in"]["premiere"] == "i"
      and by_id["search.trim_out"]["premiere"] == "o"
      and by_id["search.trim_clear"]["premiere"] == "Alt+x"
      and by_id["search.nle_drop"]["premiere"] == "."
      and by_id["search.nle_insert"]["premiere"] == ","
      and by_id["studio.split"]["premiere"] == "Mod+k"
      and by_id["studio.add_marker"]["premiere"] == "m"
      and by_id["studio.next_marker"]["premiere"] == "Shift+m"
      and by_id["studio.fx_inspector"]["premiere"] == "Shift+5"
      and by_id["studio.mix_console"]["premiere"] == "Shift+6"
      and by_id["studio.zoom_fit"]["premiere"] == "\\")

check("Topbar #shortcutsBtn, #shortcutsModal, and macOS Menu Bar hook (window.openShortcutsSheet) are wired",
      'id="shortcutsBtn"' in ui_html
      and 'id="shortcutsModal"' in ui_html
      and "window.openShortcutsSheet = openShortcutsSheet" in ui_html)


# ------------------------------------------------------------------ 2. Premiere Pro (.kys), Resolve (.txt), FCP (.commandset) & JSON Parsers
def vk_ascii(ch):
    return 0x80000000 + ord(ch.upper())


sample_mac_kys = f"""<?xml version="1.0" encoding="UTF-8"?>
<PremiereData Version="3">
  <shortcuts Version="1">
    <platform>macintosh</platform>
    <context.global Version="1">
      <item.0 Version="1">
        <virtualkey>{vk_ascii('K')}</virtualkey>
        <modifier.ctrl>false</modifier.ctrl>
        <modifier.alt>true</modifier.alt>
        <modifier.shift>false</modifier.shift>
        <modifier.command>true</modifier.command>
        <commandname>cmd.edit.keyboardshortcuts</commandname>
      </item.0>
      <item.1 Version="1">
        <virtualkey>1</virtualkey>
        <modifier.ctrl>false</modifier.ctrl>
        <modifier.alt>false</modifier.alt>
        <modifier.shift>false</modifier.shift>
        <modifier.command>false</modifier.command>
        <commandname>cmd.transport.toggleplay</commandname>
      </item.1>
      <item.2 Version="1">
        <virtualkey>{vk_ascii('B')}</virtualkey>
        <modifier.ctrl>false</modifier.ctrl>
        <modifier.alt>false</modifier.alt>
        <modifier.shift>false</modifier.shift>
        <modifier.command>false</modifier.command>
        <commandname>cmd.sequence.razorateditline</commandname>
      </item.2>
      <item.3 Version="1">
        <virtualkey>42</virtualkey>
        <modifier.ctrl>false</modifier.ctrl>
        <modifier.alt>false</modifier.alt>
        <modifier.shift>true</modifier.shift>
        <modifier.command>false</modifier.command>
        <commandname>cmd.transport.step.back.five</commandname>
      </item.3>
      <item.4 Version="1">
        <virtualkey>{vk_ascii('D')}</virtualkey>
        <modifier.ctrl>false</modifier.ctrl>
        <modifier.alt>false</modifier.alt>
        <modifier.shift>false</modifier.shift>
        <modifier.command>false</modifier.command>
        <commandname>cmd.clip.overlay</commandname>
      </item.4>
    </context.global>
  </shortcuts>
</PremiereData>
"""

res_mac_kys = SC.parse_shortcut_file("Editor_Custom_Mac.kys", sample_mac_kys)
check("Premiere Pro macOS .kys parser decodes 0x80000000+ASCII, special VKs (Space, Arrows), and modifiers",
      res_mac_kys["format"] == "premiere_kys"
      and res_mac_kys["platform"] == "macOS"
      and res_mac_kys["overrides"]["global.shortcuts"] == "Alt+Mod+k"
      and res_mac_kys["overrides"]["studio.play_pause"] == "Space"
      and res_mac_kys["overrides"]["studio.split"] == "b"
      and res_mac_kys["overrides"]["studio.frame_back_many"] == "Shift+ArrowLeft"
      and res_mac_kys["overrides"]["search.nle_drop"] == "d",
      res_mac_kys["overrides"])

sample_win_kys = f"""<?xml version="1.0" encoding="UTF-8"?>
<PremiereData Version="3">
  <shortcuts Version="1">
    <platform>windows</platform>
    <context.global Version="1">
      <item.0 Version="1">
        <virtualkey>{vk_ascii('K')}</virtualkey>
        <modifier.ctrl>true</modifier.ctrl>
        <modifier.alt>false</modifier.alt>
        <modifier.shift>false</modifier.shift>
        <modifier.command>false</modifier.command>
        <commandname>cmd.sequence.razorateditline</commandname>
      </item.0>
      <item.1 Version="1">
        <virtualkey>{vk_ascii('Z')}</virtualkey>
        <modifier.ctrl>true</modifier.ctrl>
        <modifier.alt>false</modifier.alt>
        <modifier.shift>true</modifier.shift>
        <modifier.command>false</modifier.command>
        <commandname>cmd.edit.redo</commandname>
      </item.1>
    </context.global>
  </shortcuts>
</PremiereData>
"""
res_win_kys = SC.parse_shortcut_file("Editor_Win.kys", sample_win_kys)
check("Premiere Pro Windows .kys parser maps modifier.ctrl to cross-platform Mod+",
      res_win_kys["platform"] == "Windows"
      and res_win_kys["overrides"]["studio.split"] == "Mod+k"
      and res_win_kys["overrides"]["studio.redo"] == "Shift+Mod+z",
      res_win_kys["overrides"])

sample_resolve_txt = """# DaVinci Resolve Custom Keyboard Preset
controlPlayToggle := Space
editBlade := Ctrl+B
editOverwrite := F10
markResetInOut := Alt+X
controlStepReverse := Left
editRedo := Ctrl+Shift+Z | Ctrl+Y
"""
res_resolve = SC.parse_shortcut_file("MyResolveLayout.txt", sample_resolve_txt)
check("DaVinci Resolve .txt parser decodes := bindings, primary pipe alternatives, and arrow aliases",
      res_resolve["format"] == "resolve_txt"
      and res_resolve["overrides"]["studio.split"] == "Mod+b"
      and res_resolve["overrides"]["search.nle_drop"] == "F10"
      and res_resolve["overrides"]["search.trim_clear"] == "Alt+x"
      and res_resolve["overrides"]["studio.frame_back"] == "ArrowLeft"
      and res_resolve["overrides"]["studio.redo"] == "Shift+Mod+z",
      res_resolve["overrides"])

fcp_plist_bytes = plistlib.dumps({
    "PlayPause": [{"characterString": " ", "modifiers": ""}],
    "Blade": [{"characterString": "b", "modifiers": "command"}],
    "StepBackward": [{"characterString": chr(0xF702), "modifiers": ""}],
    "AppendToPrimaryStoryline": [{"characterString": "e", "modifiers": ""}],
}, fmt=plistlib.FMT_BINARY)
res_fcp = SC.parse_shortcut_file("StudioFCP.commandset", fcp_plist_bytes)
check("Final Cut Pro binary .commandset plist parser decodes NSEvent 0xF702 arrows and modifiers",
      res_fcp["format"] == "fcp_commandset"
      and res_fcp["overrides"]["studio.play_pause"] == "Space"
      and res_fcp["overrides"]["studio.split"] == "Mod+b"
      and res_fcp["overrides"]["studio.frame_back"] == "ArrowLeft"
      and res_fcp["overrides"]["search.nle_drop"] == "e",
      res_fcp["overrides"])

json_bytes = json.dumps({
    "name": "Trailer Editor Rig",
    "preset": "premiere",
    "overrides": {"studio.split": "c", "search.nle_drop": "d"},
}).encode("utf-8")
res_json = SC.parse_shortcut_file("Trailer_Editor.json", json_bytes)
check("Search FX .json profile parser preserves preset, name, and overrides",
      res_json["format"] == "searchfx_json"
      and res_json["preset"] == "premiere"
      and res_json["overrides"] == {"studio.split": "c", "search.nle_drop": "d"})


# ------------------------------------------------------------------ 3. Auto-Discovery in Isolated Mock Home Directory
mock_home = os.path.join(W, "mock_home")
prem_dir = os.path.join(mock_home, "Documents", "Adobe", "Premiere Pro", "27.0", "Profile-editor", "Mac")
os.makedirs(prem_dir, exist_ok=True)
mock_kys_path = os.path.join(prem_dir, "FastCut_Profile.kys")
with open(mock_kys_path, "w", encoding="utf-8") as f:
    f.write(sample_mac_kys)

try:
    os.environ["SFX_DISCOVER_HOME"] = mock_home
    disc = SC.discover_nle_profiles()
finally:
    os.environ.pop("SFX_DISCOVER_HOME", None)

check("discover_nle_profiles finds user custom Premiere Pro .kys profiles in ~/Documents/Adobe/Premiere Pro",
      any(d["name"] == "FastCut_Profile" and d["custom"] is True for d in disc),
      [d["name"] for d in disc])


# ------------------------------------------------------------------ 4. Live Server /api/shortcuts Integration & Persistence
import socket
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
PORT = sock.getsockname()[1]
sock.close()

support_dir = os.path.join(W, "app_support")
os.makedirs(support_dir, exist_ok=True)
env = dict(
    os.environ,
    SFX_APP="1",
    SFX_DATA=support_dir,
    SFX_PORT=str(PORT),
    SFX_MODELS=os.path.join(HERE, "fixtures", "models", "clap"),
    SFX_NO_AUTO_CHECK="1",
    SFX_DISCOVER_HOME=mock_home,
)

base_url = "http://127.0.0.1:%d" % PORT
srv_log = open(os.path.join(W, "shortcuts-server.log"), "w")
proc = subprocess.Popen(
    [sys.executable, os.path.join(ENGINE, "server.py"), "--no-browser"],
    cwd=ENGINE,
    env=env,
    stdout=srv_log,
    stderr=subprocess.STDOUT,
)
atexit.register(lambda: proc.terminate() if proc.poll() is None else None)

st0 = None
deadline = time.time() + 15.0
while time.time() < deadline:
    try:
        st0 = json.loads(urllib.request.urlopen(base_url + "/api/status", timeout=2).read().decode("utf-8"))
        if st0:
            break
    except Exception:
        time.sleep(0.15)
check("Test engine server started cleanly", bool(st0), base_url)


def api_post(path, payload):
    req = urllib.request.Request(
        base_url + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"X-SFX": "1", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read().decode("utf-8"))


check("/api/status defaults to Adobe Premiere Pro shortcut preset ('premiere') with empty overrides",
      st0.get("shortcuts", {}).get("preset") == "premiere"
      and st0.get("shortcuts", {}).get("overrides") == {},
      st0.get("shortcuts"))

d_disc = api_post("/api/shortcuts", {"action": "discover"})
idx_fast = next((i for i, p in enumerate(d_disc.get("discovered") or []) if p["name"] == "FastCut_Profile"), -1)
check("/api/shortcuts discover lists FastCut_Profile.kys", d_disc.get("ok") and idx_fast >= 0)

d_imp = api_post("/api/shortcuts", {"action": "import_discovered", "index": idx_fast})
check("/api/shortcuts import_discovered imports FastCut_Profile.kys overrides",
      d_imp.get("ok")
      and d_imp["shortcuts"]["preset"] == "premiere"
      and "FastCut_Profile" in d_imp["shortcuts"]["source"]
      and d_imp["shortcuts"]["overrides"].get("studio.split") == "b",
      d_imp.get("shortcuts"))

# Merge single custom key override and reset another single key via __DEFAULT__
d_set = api_post("/api/shortcuts", {
    "action": "set",
    "merge": True,
    "overrides": {"studio.add_marker": "g", "studio.split": "__DEFAULT__"},
})
check("/api/shortcuts set (merge=True) updates custom key and deletes __DEFAULT__ override cleanly",
      d_set.get("ok")
      and d_set["shortcuts"]["overrides"].get("studio.add_marker") == "g"
      and "studio.split" not in d_set["shortcuts"]["overrides"],
      d_set.get("shortcuts"))

# Upload DaVinci Resolve .txt via base64
d_up = api_post("/api/shortcuts", {
    "action": "import_upload",
    "filename": "MyResolveLayout.txt",
    "content_base64": base64.b64encode(sample_resolve_txt.encode("utf-8")).decode("ascii"),
})
check("/api/shortcuts import_upload switches base preset to resolve and applies .txt mappings",
      d_up.get("ok")
      and d_up["shortcuts"]["preset"] == "resolve"
      and d_up["shortcuts"]["overrides"].get("search.nle_drop") == "F10",
      d_up.get("shortcuts"))

# Verify settings.json persisted on disk
saved_cfg = json.loads(open(os.path.join(support_dir, "settings.json"), "r", encoding="utf-8").read())
check("Shortcut preset, source, and overrides persist in settings.json",
      saved_cfg.get("shortcut_preset") == "resolve"
      and saved_cfg.get("shortcuts", {}).get("search.nle_drop") == "F10")

# Full reset back to Premiere Pro defaults
d_rst = api_post("/api/shortcuts", {"action": "reset", "preset": "premiere"})
check("/api/shortcuts reset restores clean Premiere Pro defaults",
      d_rst.get("ok")
      and d_rst["shortcuts"]["preset"] == "premiere"
      and d_rst["shortcuts"]["overrides"] == {}
      and d_rst["shortcuts"]["source"] == "")

proc.terminate()
print("ALL PASS" if ok else "FAILED")
sys.exit(0 if ok else 1)
