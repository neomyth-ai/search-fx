#!/usr/bin/env python3
"""SearchFX Studio — Premiere Pro CEP Panel & DaVinci Resolve Script Installer.
Copyright (c) 2026 NeoMyth.ai. Governed by STUDIO-LICENSE.txt (Free Beta / Proprietary Commercial Rights Reserved).

Installs zero-cost, local-only native integrations for:
1. Adobe Premiere Pro (2020–2027+): CEP HTML5 + ExtendScript dockable panel
   (`Window -> Extensions -> SearchFX Studio`) at
   `~/Library/Application Support/Adobe/CEP/extensions/com.neomyth.searchfx.studio`
2. DaVinci Resolve (Free & Studio): Utility script
   (`Workspace -> Scripts -> Utility -> SearchFX_Studio`) at
   `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/SearchFX_Studio.py`
"""

import json
import os
import subprocess
import sys
import time

import sfxlib as L

CEP_BUNDLE_ID = "com.neomyth.searchfx.studio"
CEP_BUNDLE_VERSION = "2.6.0"
# Note: Adobe PlugPlug.framework implements ExtensionManifest schema parsers 2.0..7.0 ONLY (even in CEP 11 & CEP 12).
# Setting ExtensionManifest Version > 7.0 causes PlugPlug to drop the panel before building Window -> Extensions.
VALID_CEP_MANIFEST_VERSIONS = ("5.0", "6.0", "7.0")
CSXS_VERSIONS = tuple(range(7, 25))  # CSXS 7 through 24 (Premiere Pro CC 2017 -> 2027+ and future releases)


def _default_support_dir(plat=None, env=None):
    p = sys.platform if plat is None else plat
    e = os.environ if env is None else env
    if e.get("SFX_DATA"):
        return e["SFX_DATA"]
    if p == "darwin":
        return os.path.join(os.path.expanduser("~/Library/Application Support"), "Search FX")
    if p == "win32":
        lad = e.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(lad, "Search FX")
    return os.path.join(os.path.expanduser("~/.local/share"), "Search FX")


def runtime_discovery_path(support_dir=None, plat=None, env=None):
    base = support_dir or _default_support_dir(plat=plat, env=env)
    return os.path.join(base, "runtime_server.json")


def write_runtime_discovery(support_dir, port, token):
    """Write local port + auth token (0600 permissions) so Premiere CEP & Resolve scripts connect automatically."""
    os.makedirs(support_dir, exist_ok=True)
    payload = {
        "url": "http://127.0.0.1:%d/" % int(port),
        "port": int(port),
        "token": str(token),
        "pid": os.getpid(),
        "updated_at": time.time(),
    }
    p = runtime_discovery_path(support_dir)
    L.write_json(p, payload)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def extension_paths(base_root=None, plat=None, env=None):
    p = sys.platform if plat is None else plat
    e = os.environ if env is None else env
    home = os.path.realpath(os.path.abspath(os.path.expanduser(base_root or "~")))
    if p == "win32":
        appdata = os.path.join(home, "AppData", "Roaming") if base_root else (
            e.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        )
        prem_dir = os.path.join(appdata, "Adobe", "CEP", "extensions", CEP_BUNDLE_ID)
        res_script = os.path.join(
            appdata, "Blackmagic Design", "DaVinci Resolve", "Support",
            "Fusion", "Scripts", "Utility", "SearchFX_Studio.py",
        )
    elif p == "darwin" or base_root:
        prem_dir = os.path.join(home, "Library", "Application Support", "Adobe", "CEP", "extensions", CEP_BUNDLE_ID)
        res_script = os.path.join(
            home, "Library", "Application Support", "Blackmagic Design",
            "DaVinci Resolve", "Fusion", "Scripts", "Utility", "SearchFX_Studio.py",
        )
    else:
        prem_dir = os.path.join(home, ".local", "share", "Adobe", "CEP", "extensions", CEP_BUNDLE_ID)
        res_script = os.path.join(home, ".local", "share", "DaVinciResolve", "Scripts", "Utility", "SearchFX_Studio.py")
    return {
        "home": home,
        "premiere_dir": prem_dir,
        "premiere_manifest": os.path.join(prem_dir, "CSXS", "manifest.xml"),
        "premiere_jsx": os.path.join(prem_dir, "jsx", "host.jsx"),
        "premiere_html": os.path.join(prem_dir, "index.html"),
        "premiere_js": os.path.join(prem_dir, "client.js"),
        "resolve_script": res_script,
    }


def _read_text_safe(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _csxs_debug_is_ready(home_dir=None, plat=None):
    p = sys.platform if plat is None else plat
    if p == "darwin":
        base = home_dir or os.path.expanduser("~")
        # Premiere Pro 2023-2027 uses CSXS.11 / CSXS.12; require CSXS.11 and CSXS.12 plist files to exist
        p11 = os.path.join(base, "Library", "Preferences", "com.adobe.CSXS.11.plist")
        p12 = os.path.join(base, "Library", "Preferences", "com.adobe.CSXS.12.plist")
        return os.path.isfile(p11) and os.path.isfile(p12)
    if p == "win32":
        try:
            import winreg  # type: ignore[import-not-found]
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Adobe\CSXS.12") as k:
                val, _ = winreg.QueryValueEx(k, "PlayerDebugMode")
                return str(val) == "1"
        except Exception:
            return False
    return True


def extensions_status(base_root=None):
    paths = extension_paths(base_root)
    manifest_txt = _read_text_safe(paths["premiere_manifest"])
    prem_files_ok = (
        bool(manifest_txt)
        and os.path.isfile(paths["premiere_jsx"])
        and os.path.isfile(paths["premiere_html"])
        and os.path.isfile(paths["premiere_js"])
    )
    manifest_current = bool(
        prem_files_ok
        and manifest_txt == MANIFEST_XML
        and _read_text_safe(paths["premiere_jsx"]) == HOST_JSX
        and _read_text_safe(paths["premiere_html"]) == PANEL_HTML
        and _read_text_safe(paths["premiere_js"]) == PANEL_JS
    )
    res_txt = _read_text_safe(paths["resolve_script"])
    res_ok = bool(res_txt)
    res_current = (res_txt == RESOLVE_SCRIPT_PY)
    csxs_ready = True if base_root else _csxs_debug_is_ready(paths["home"])
    return {
        "bundle_id": CEP_BUNDLE_ID,
        "bundle_version": CEP_BUNDLE_VERSION,
        "premiere_installed": prem_files_ok,
        "premiere_current": manifest_current,
        "csxs_debug_ready": csxs_ready,
        "premiere_dir": paths["premiere_dir"],
        "premiere_menu": "Window → Extensions → SearchFX Studio",
        "resolve_installed": res_ok,
        "resolve_current": res_current,
        "resolve_script": paths["resolve_script"],
        "resolve_menu": "Workspace → Scripts → Utility → SearchFX_Studio",
        "all_installed": bool(prem_files_ok and res_ok),
        "all_current": bool(manifest_current and res_current and csxs_ready),
    }


MANIFEST_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ExtensionManifest Version="7.0" ExtensionBundleId="com.neomyth.searchfx.studio" ExtensionBundleVersion="2.6.0"
                   ExtensionBundleName="SearchFX Studio" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <ExtensionList>
    <Extension Id="com.neomyth.searchfx.studio.panel" Version="2.6.0"/>
  </ExtensionList>
  <ExecutionEnvironment>
    <HostList>
      <Host Name="PPRO" Version="[9.0,99.9]"/>
    </HostList>
    <LocaleList>
      <Locale Code="All"/>
    </LocaleList>
    <RequiredRuntimeList>
      <RequiredRuntime Name="CSXS" Version="6.0"/>
    </RequiredRuntimeList>
  </ExecutionEnvironment>
  <DispatchInfoList>
    <Extension Id="com.neomyth.searchfx.studio.panel">
      <DispatchInfo>
        <Resources>
          <MainPath>./index.html</MainPath>
          <ScriptPath>./jsx/host.jsx</ScriptPath>
          <CEFCommandLine>
            <Parameter>--high-dpi-support=1</Parameter>
            <Parameter>--enable-nodejs</Parameter>
            <Parameter>--mixed-context</Parameter>
            <Parameter>--allow-file-access</Parameter>
            <Parameter>--allow-file-access-from-files</Parameter>
          </CEFCommandLine>
        </Resources>
        <Lifecycle>
          <AutoVisible>true</AutoVisible>
        </Lifecycle>
        <UI>
          <Type>Panel</Type>
          <Menu>SearchFX Studio</Menu>
          <Geometry>
            <Size>
              <Height>680</Height>
              <Width>420</Width>
            </Size>
            <MinSize>
              <Height>420</Height>
              <Width>320</Width>
            </MinSize>
            <MaxSize>
              <Height>4096</Height>
              <Width>4096</Width>
            </MaxSize>
          </Geometry>
        </UI>
      </DispatchInfo>
    </Extension>
  </DispatchInfoList>
</ExtensionManifest>
"""

HOST_JSX = r"""/* SearchFX Studio — Adobe Premiere Pro ExtendScript Bridge
 * Copyright (c) 2026 NeoMyth.ai. Governed by STUDIO-LICENSE.txt.
 */

function _sfxJson(obj) {
    var parts = [];
    for (var k in obj) {
        if (!obj.hasOwnProperty(k)) continue;
        var v = obj[k];
        var valStr = "null";
        if (typeof v === "string") {
            valStr = '"' + v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n") + '"';
        } else if (typeof v === "number" || typeof v === "boolean") {
            valStr = String(v);
        }
        parts.push('"' + k + '":' + valStr);
    }
    return "{" + parts.join(",") + "}";
}

function _sfxBinType() {
    return (typeof ProjectItemType !== "undefined" && typeof ProjectItemType.BIN !== "undefined")
        ? ProjectItemType.BIN
        : 2;
}

function _sfxFindOrCreateBin(rootItem, binName) {
    var bType = _sfxBinType();
    for (var i = 0; i < rootItem.children.numItems; i++) {
        var ch = rootItem.children[i];
        if (ch && ch.type === bType && ch.name === binName) {
            return ch;
        }
    }
    return rootItem.createBin(binName);
}

function _sfxFindImportedItem(binItem, mediaPath) {
    for (var i = 0; i < binItem.children.numItems; i++) {
        var ch = binItem.children[i];
        if (ch && ch.getMediaPath && ch.getMediaPath() === mediaPath) {
            return ch;
        }
    }
    return null;
}

function sfxPingSequence() {
    try {
        if (!app || !app.project) {
            return _sfxJson({ok: false, error: "Open a Premiere Pro project first."});
        }
        var seq = app.project.activeSequence;
        if (!seq) {
            return _sfxJson({ok: true, has_sequence: false, project: app.project.name || "Project", audio_tracks: 0});
        }
        var pos = seq.getPlayerPosition();
        var sec = (pos && typeof pos.seconds === "number") ? pos.seconds : 0;
        var nTracks = (seq.audioTracks && seq.audioTracks.numTracks) ? seq.audioTracks.numTracks : 0;
        return _sfxJson({
            ok: true,
            has_sequence: true,
            project: app.project.name || "Project",
            sequence: seq.name || "Sequence",
            playhead_sec: Math.round(sec * 1000) / 1000,
            audio_tracks: nTracks
        });
    } catch (e) {
        return _sfxJson({ok: false, error: String(e)});
    }
}

function sfxSpotAudioAtPlayhead(wavPath, preferredTrackIdx) {
    try {
        if (!app || !app.project || !app.project.activeSequence) {
            return _sfxJson({ok: false, error: "Open an active sequence in Premiere Pro first."});
        }
        var seq = app.project.activeSequence;
        var root = app.project.rootItem;
        var bin = _sfxFindOrCreateBin(root, "SearchFX Studio");
        var item = _sfxFindImportedItem(bin, wavPath);
        if (!item) {
            app.project.importFiles([wavPath], true, bin, false);
            item = _sfxFindImportedItem(bin, wavPath);
            if (!item && bin.children.numItems > 0) {
                item = bin.children[bin.children.numItems - 1];
            }
        }
        if (!item) {
            return _sfxJson({ok: false, error: "Could not import audio file into Premiere Pro."});
        }
        var tracks = seq.audioTracks;
        if (!tracks || tracks.numTracks < 1) {
            return _sfxJson({ok: false, error: "Active sequence has no audio tracks."});
        }
        var tIdx = parseInt(preferredTrackIdx, 10);
        if (isNaN(tIdx) || tIdx < 0 || tIdx >= tracks.numTracks) {
            tIdx = Math.min(1, tracks.numTracks - 1);
        }
        var trk = tracks[tIdx];
        if (trk.isLocked && trk.isLocked()) {
            for (var k = 0; k < tracks.numTracks; k++) {
                if (!tracks[k].isLocked || !tracks[k].isLocked()) {
                    trk = tracks[k];
                    tIdx = k;
                    break;
                }
            }
        }
        var pos = seq.getPlayerPosition();
        var placeTime = (pos && typeof pos.seconds === "number") ? pos.seconds : 0;
        var placed = false;
        if (trk.overwriteClip) {
            try {
                trk.overwriteClip(item, pos || placeTime);
                placed = true;
            } catch (_e1) {
                trk.overwriteClip(item, placeTime);
                placed = true;
            }
        } else if (trk.insertClip) {
            trk.insertClip(item, placeTime);
            placed = true;
        }
        if (!placed) {
            return _sfxJson({ok: false, error: "Audio track placement API unavailable."});
        }
        return _sfxJson({
            ok: true,
            sequence: seq.name,
            track: "A" + String(tIdx + 1),
            time_sec: Math.round(placeTime * 1000) / 1000
        });
    } catch (e) {
        return _sfxJson({ok: false, error: String(e)});
    }
}

function sfxImportStudioXml(xmlPath) {
    try {
        if (!app || !app.project) {
            return _sfxJson({ok: false, error: "Open a Premiere Pro project first."});
        }
        var bin = _sfxFindOrCreateBin(app.project.rootItem, "SearchFX Studio Timelines");
        var ok = app.project.importFiles([xmlPath], true, bin, false);
        return _sfxJson({ok: Boolean(ok !== false), bin: "SearchFX Studio Timelines", xml: xmlPath});
    } catch (e) {
        return _sfxJson({ok: false, error: String(e)});
    }
}
"""

PANEL_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>SearchFX Studio</title>
<style>
  :root {
    --bg: #14161a;
    --panel: #1b1e24;
    --card: #22262e;
    --ink: #f2f4f8;
    --mute: #9aa2b1;
    --accent: #0066db;
    --accent-hi: #2997ff;
    --green: #22c55e;
    --line: rgba(242, 244, 248, 0.13);
  }
  * { box-sizing: border-box; font-weight: 400 !important; font-synthesis-weight: none; }
  b, strong, h1, h2, h3, h4 { font-weight: 400 !important; }
  body {
    margin: 0; padding: 10px;
    background: var(--bg); color: var(--ink);
    font: 400 12px/1.45 -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    user-select: none;
  }
  .hdr { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
  .brand { font-weight: 400; font-size: 13px; letter-spacing: 0.01em; display: flex; align-items: center; gap: 7px; }
  .brand svg { width: 16px; height: 16px; color: var(--accent-hi); flex-shrink: 0; }
  .badge { font-size: 10px; padding: 2px 7px; border-radius: 99px; background: rgba(41,151,255,0.16); color: var(--accent-hi); border: 1px solid rgba(41,151,255,0.28); font-weight: 400; }
  .conn { font-size: 11px; padding: 6px 8px; border-radius: 8px; background: var(--panel); border: 1px solid var(--line); margin-bottom: 8px; display: flex; align-items: center; justify-content: space-between; gap: 6px; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: #ef4444; display: inline-block; margin-right: 6px; }
  .dot.on { background: var(--green); }
  .bar { display: flex; gap: 6px; margin-bottom: 8px; }
  input[type="text"], select {
    background: var(--panel); color: var(--ink); border: 1px solid var(--line);
    border-radius: 7px; padding: 6px 9px; font-size: 12px; outline: none;
  }
  input[type="text"] { flex: 1; }
  input[type="text"]:focus { border-color: var(--accent-hi); }
  button {
    background: var(--card); color: var(--ink); border: 1px solid var(--line);
    border-radius: 7px; padding: 5px 10px; font-size: 11px; font-weight: 400; cursor: pointer;
    transition: border-color 0.16s ease, background-color 0.16s ease;
  }
  button:hover { border-color: var(--accent-hi); }
  button.pri { background: var(--accent); color: #ffffff; border-color: rgba(255,255,255,0.16); font-weight: 400; }
  button.pri:hover { background: #0074f5; }
  .tabs { display: flex; gap: 5px; margin-bottom: 8px; }
  .tab { flex: 1; text-align: center; padding: 5px 6px; border-radius: 7px; background: var(--panel); border: 1px solid var(--line); cursor: pointer; font-weight: 400; font-size: 11px; }
  .tab.on { background: var(--accent); color: #ffffff; border-color: rgba(255,255,255,0.18); }
  .list { display: flex; flex-direction: column; gap: 6px; max-height: calc(100vh - 215px); overflow-y: auto; padding-right: 2px; }
  .row { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 7px 9px; display: flex; flex-direction: column; gap: 5px; }
  .row:hover { border-color: rgba(41,151,255,0.5); }
  .rtop { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
  .rname { font-weight: 400; font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .rmeta { font-size: 10px; color: var(--mute); }
  .ract { display: flex; gap: 5px; align-items: center; }
  .toast { position: fixed; left: 10px; right: 10px; bottom: 8px; background: #181c23; color: #f9fafb; border: 1px solid var(--accent-hi); padding: 6px 10px; border-radius: 8px; font-size: 11px; display: none; }
</style>
</head>
<body>
  <div class="hdr">
    <div class="brand">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 10v4"/></svg>
      <span>SearchFX Studio</span>
      <span class="badge">Premiere Link</span>
    </div>
    <button id="refreshBtn" title="Reconnect to SearchFX Studio">Sync</button>
  </div>
  <div class="conn">
    <div><span class="dot" id="connDot"></span><span id="connTxt">Connecting to Search FX…</span></div>
    <select id="trkSel" title="Target Premiere Audio Track">
      <option value="0">Track A1</option>
      <option value="1" selected>Track A2</option>
      <option value="2">Track A3</option>
      <option value="3">Track A4</option>
      <option value="4">Track A5</option>
      <option value="5">Track A6</option>
      <option value="6">Track A7</option>
      <option value="7">Track A8</option>
    </select>
  </div>
  <div class="tabs">
    <div class="tab on" data-mode="sfx">Sound Effects</div>
    <div class="tab" data-mode="music">Music &amp; Score</div>
    <button id="importXmlBtn" title="Import active spotted SearchFX Studio timeline (.xml) into Premiere">Import Studio Cut</button>
  </div>
  <div class="bar">
    <input type="text" id="qBox" placeholder="Describe sound or music by ear (e.g. heavy sword clang)…">
    <button class="pri" id="goBtn">Search</button>
  </div>
  <div class="list" id="resList"></div>
  <audio id="aud" preload="none"></audio>
  <div class="toast" id="toast"></div>
  <script src="./client.js"></script>
</body>
</html>
"""

PANEL_JS = """/* SearchFX Studio — Premiere Pro CEP Client (CEP 7–12 / Premiere Pro 2020–2027+)
 * Connects directly to the running Search FX app via runtime_server.json.
 */
(function () {
  var SERVER = { url: "", token: "" };
  var MODE = "sfx";
  var aud = document.getElementById("aud");

  function escHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toast(msg) {
    var el = document.getElementById("toast");
    el.textContent = msg;
    el.style.display = "block";
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.style.display = "none"; }, 3600);
  }

  function evalJsx(script, cb) {
    if (window.__adobe_cep__ && window.__adobe_cep__.evalScript) {
      window.__adobe_cep__.evalScript(script, function (res) {
        try { cb(JSON.parse(res || "{}")); } catch (e) { cb({ ok: false, raw: res }); }
      });
    } else {
      cb({ ok: false, error: "Adobe CEP host bridge not active." });
    }
  }

  function _applyConfigObj(d) {
    if (d && d.url && d.token) {
      SERVER.url = String(d.url).replace(/\\/+$/, "");
      SERVER.token = String(d.token);
      return true;
    }
    return false;
  }

  function readRuntimeConfig() {
    // Path 1: Node.js context inside CEP (--enable-nodejs + --mixed-context)
    try {
      var req = window.cep_node ? window.cep_node.require : (typeof require === "function" ? require : null);
      if (req) {
        var fs = req("fs");
        var os = req("os");
        var path = req("path");
        var isWin = (typeof process !== "undefined" && process.platform === "win32") || os.platform() === "win32";
        var candidates = [];
        if (isWin) {
          var lad = (typeof process !== "undefined" && process.env && process.env.LOCALAPPDATA)
            ? process.env.LOCALAPPDATA
            : path.join(os.homedir(), "AppData", "Local");
          candidates.push(path.join(lad, "Search FX", "runtime_server.json"));
          candidates.push(path.join(lad, "NeoMyth SFX Search", "runtime_server.json"));
        } else {
          var sup = path.join(os.homedir(), "Library", "Application Support");
          candidates.push(path.join(sup, "Search FX", "runtime_server.json"));
          candidates.push(path.join(sup, "NeoMyth SFX Search", "runtime_server.json"));
        }
        for (var i = 0; i < candidates.length; i++) {
          if (fs.existsSync(candidates[i])) {
            var d = JSON.parse(fs.readFileSync(candidates[i], "utf8"));
            if (_applyConfigObj(d)) return true;
          }
        }
      }
    } catch (e) {}

    // Path 2: Pure Adobe CEP file API fallback (works even if Node context is restricted)
    try {
      if (window.cep && window.cep.fs && window.__adobe_cep__ && window.__adobe_cep__.getSystemPath) {
        var userData = String(window.__adobe_cep__.getSystemPath("userData") || "").replace(/^file:\\/\\//, "");
        if (userData) {
          var sep = userData.indexOf("\\\\") >= 0 ? "\\\\" : "/";
          var base = userData;
          if (sep === "\\\\" && base.toLowerCase().indexOf("\\\\roaming") >= 0) {
            base = base.replace(/\\\\Roaming$/i, "\\\\Local");
          }
          var p1 = base.replace(/[\\\\/]+$/, "") + sep + "Search FX" + sep + "runtime_server.json";
          var r1 = window.cep.fs.readFile(p1);
          if (r1 && r1.err === 0 && r1.data) {
            if (_applyConfigObj(JSON.parse(r1.data))) return true;
          }
        }
      }
    } catch (e2) {}
    return false;
  }

  function api(endpoint, body) {
    var headers = { "X-SFX": "1", "X-SFX-Token": SERVER.token, "Content-Type": "application/json" };
    var opts = { method: body ? "POST" : "GET", headers: headers };
    if (body) opts.body = JSON.stringify(body);
    return fetch(SERVER.url + endpoint, opts).then(function (r) { return r.json(); }).catch(function (err) {
      // Fallback via Node http on 127.0.0.1 if Chromium CEF blocks file:// -> loopback PNA
      var req = window.cep_node ? window.cep_node.require : (typeof require === "function" ? require : null);
      if (!req) throw err;
      return new Promise(function (resolve, reject) {
        try {
          var http = req("http");
          var u = new URL(SERVER.url + endpoint);
          var payload = body ? JSON.stringify(body) : "";
          var reqHeaders = { "X-SFX": "1", "X-SFX-Token": SERVER.token, "Content-Type": "application/json" };
          if (body) reqHeaders["Content-Length"] = Buffer.byteLength(payload, "utf8");
          var hreq = http.request({
            hostname: u.hostname,
            port: u.port,
            path: u.pathname + u.search,
            method: body ? "POST" : "GET",
            headers: reqHeaders
          }, function (res) {
            var chunks = "";
            res.setEncoding("utf8");
            res.on("data", function (c) { chunks += c; });
            res.on("end", function () {
              try { resolve(JSON.parse(chunks || "{}")); } catch (pe) { reject(pe); }
            });
          });
          hreq.on("error", reject);
          if (body) hreq.write(payload);
          hreq.end();
        } catch (ne) {
          reject(ne);
        }
      });
    });
  }

  function connect() {
    var dot = document.getElementById("connDot");
    var txt = document.getElementById("connTxt");
    if (!readRuntimeConfig()) {
      dot.className = "dot";
      txt.textContent = "Open Search FX to connect";
      return;
    }
    api("/api/status").then(function (st) {
      dot.className = "dot on";
      evalJsx("sfxPingSequence()", function (seqInfo) {
        var seqLbl = (seqInfo && seqInfo.has_sequence) ? (" · " + seqInfo.sequence) : "";
        txt.textContent = (st.files || 0).toLocaleString() + " sounds" + seqLbl;
      });
    }).catch(function () {
      dot.className = "dot";
      txt.textContent = "Search FX offline — launch Search FX";
    });
  }

  function escJsx(s) {
    return String(s || "").replace(/\\\\/g, "\\\\\\\\").replace(/"/g, '\\\\"');
  }

  function runSearch() {
    var q = document.getElementById("qBox").value.trim();
    if (!q) return;
    if (!SERVER.url && !readRuntimeConfig()) {
      toast("Launch Search FX first.");
      return;
    }
    var list = document.getElementById("resList");
    list.innerHTML = '<div class="rmeta">Searching library…</div>';
    api("/api/search?q=" + encodeURIComponent(q) + "&mode=" + encodeURIComponent(MODE) + "&k=35").then(function (d) {
      var rows = d.results || [];
      if (!rows.length) {
        list.innerHTML = '<div class="rmeta">No matches found. Try a broader sound description.</div>';
        return;
      }
      list.innerHTML = "";
      rows.forEach(function (r) {
        var card = document.createElement("div");
        card.className = "row";
        var dur = (typeof r.dur === "number") ? r.dur.toFixed(1) + "s" : "";
        var nm = escHtml(r.name || "Sound");
        var fl = escHtml(r.folder || "");
        card.innerHTML =
          '<div class="rtop"><div class="rname" title="' + nm + '">' + nm + '</div>' +
          '<div class="rmeta">' + dur + '</div></div>' +
          '<div class="rmeta">' + fl + '</div>' +
          '<div class="ract">' +
            '<button data-act="play">Preview</button>' +
            '<button class="pri" data-act="spot">Insert at Playhead</button>' +
          '</div>';
        card.querySelector('[data-act="play"]').onclick = function () {
          aud.src = SERVER.url + "/preview?i=" + r.i;
          aud.play();
        };
        card.querySelector('[data-act="spot"]').onclick = function () {
          var trk = document.getElementById("trkSel").value;
          api("/api/nle_drop", { i: r.i, stage_only: true }).then(function (stRes) {
            if (!stRes.ok || !stRes.path) {
              toast(stRes.error || "Could not stage WAV.");
              return;
            }
            evalJsx('sfxSpotAudioAtPlayhead("' + escJsx(stRes.path) + '", ' + trk + ')', function (jr) {
              if (jr && jr.ok) {
                toast("Placed on " + jr.track + " at " + jr.time_sec + "s (" + jr.sequence + ")");
              } else {
                toast((jr && jr.error) || "Premiere placement failed.");
              }
            });
          });
        };
        list.appendChild(card);
      });
    }).catch(function (e) {
      list.innerHTML = '<div class="rmeta">Connection error: ' + escHtml(String(e)) + '</div>';
    });
  }

  document.getElementById("goBtn").onclick = runSearch;
  document.getElementById("qBox").addEventListener("keydown", function (e) {
    if (e.key === "Enter") runSearch();
  });
  document.getElementById("refreshBtn").onclick = connect;
  document.querySelectorAll(".tab").forEach(function (el) {
    el.onclick = function () {
      document.querySelectorAll(".tab").forEach(function (t) { t.className = "tab"; });
      el.className = "tab on";
      MODE = el.getAttribute("data-mode") || "sfx";
      if (document.getElementById("qBox").value.trim()) runSearch();
    };
  });
  document.getElementById("importXmlBtn").onclick = function () {
    if (!SERVER.url && !readRuntimeConfig()) {
      toast("Launch Search FX first.");
      return;
    }
    toast("Exporting active SearchFX Studio timeline…");
    api("/api/spot", { action: "export", reveal: false }).then(function (d) {
      if (!d.ok || !d.export || !d.export.premiere_xml) {
        toast(d.error || "Open & spot a video cut in SearchFX Studio first.");
        return;
      }
      evalJsx('sfxImportStudioXml("' + escJsx(d.export.premiere_xml) + '")', function (jr) {
        if (jr && jr.ok) {
          toast("Imported SearchFX Studio timeline into bin '" + jr.bin + "'!");
        } else {
          toast((jr && jr.error) || "Could not import XML into Premiere.");
        }
      });
    });
  };

  connect();
})();
"""

RESOLVE_SCRIPT_PY = r'''#!/usr/bin/env python3
"""SearchFX Studio — DaVinci Resolve 1-Click Timeline Importer
Menu location in DaVinci Resolve: Workspace -> Scripts -> Utility -> SearchFX_Studio
Copyright (c) 2026 NeoMyth.ai. Governed by STUDIO-LICENSE.txt.
"""
import json
import os
import sys
import urllib.request


def _connect_studio():
    if sys.platform == "win32":
        lad = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        cfg_path = os.path.join(lad, "Search FX", "runtime_server.json")
    else:
        cfg_path = os.path.expanduser("~/Library/Application Support/Search FX/runtime_server.json")
    if not os.path.isfile(cfg_path):
        raise RuntimeError("Search FX is not running. Launch Search FX first.")
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    url = str(cfg["url"]).rstrip("/") + "/api/spot"
    req = urllib.request.Request(
        url,
        data=json.dumps({"action": "export", "reveal": False}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-SFX": "1", "X-SFX-Token": str(cfg.get("token") or "")},
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        res = json.loads(resp.read().decode("utf-8", "replace"))
    if not res.get("ok") or not (res.get("export") or {}).get("resolve_fcpxml"):
        raise RuntimeError(res.get("error") or "Open an active episode cut in SearchFX Studio first.")
    return res["export"]


def _get_resolve():
    if "bmd" in globals():
        try:
            r = globals()["bmd"].scriptapp("Resolve")
            if r:
                return r
        except Exception:
            pass
    if sys.platform == "win32":
        pdata = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
        mod_dir = os.path.join(pdata, "Blackmagic Design", "DaVinci Resolve", "Support", "Developer", "Scripting", "Modules")
    else:
        mod_dir = "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules"
    if os.path.isdir(mod_dir) and mod_dir not in sys.path:
        sys.path.append(mod_dir)
    import DaVinciResolveScript as dvr  # type: ignore
    return dvr.scriptapp("Resolve")


def main():
    exp = _connect_studio()
    fcpxml = exp["resolve_fcpxml"]
    resolve = _get_resolve()
    if not resolve:
        raise RuntimeError("Could not attach to DaVinci Resolve scripting engine.")
    pm = resolve.GetProjectManager()
    proj = pm.GetCurrentProject() if pm else None
    mp = proj.GetMediaPool() if proj else None
    if not proj or not mp:
        raise RuntimeError("Open a DaVinci Resolve project before running SearchFX Studio.")
    tl = mp.ImportTimelineFromFile(fcpxml, {"importSourceClips": True})
    print("SearchFX Studio imported timeline into DaVinci Resolve:", fcpxml, bool(tl))


if __name__ == "__main__":
    main()
'''


def _enable_csxs_player_debug_mode():
    csxs_enabled = False
    if sys.platform == "darwin" and os.path.exists("/usr/bin/defaults"):
        for ver in CSXS_VERSIONS:
            try:
                subprocess.run(
                    ["/usr/bin/defaults", "write", "com.adobe.CSXS.%d" % ver, "PlayerDebugMode", "-string", "1"],
                    capture_output=True, timeout=5,
                )
                csxs_enabled = True
            except Exception:
                pass
    elif sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]
            for ver in CSXS_VERSIONS:
                try:
                    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Adobe\CSXS.%d" % ver) as k:
                        winreg.SetValueEx(k, "PlayerDebugMode", 0, winreg.REG_SZ, "1")
                    csxs_enabled = True
                except OSError:
                    pass
        except Exception:
            pass
    return csxs_enabled


def _write_premiere_files(paths, clear_quarantine=False):
    prem_dir = paths["premiere_dir"]
    csxs_dir = os.path.join(prem_dir, "CSXS")
    jsx_dir = os.path.join(prem_dir, "jsx")
    os.makedirs(csxs_dir, exist_ok=True)
    os.makedirs(jsx_dir, exist_ok=True)
    L.write_text(paths["premiere_manifest"], MANIFEST_XML)
    L.write_text(paths["premiere_jsx"], HOST_JSX)
    L.write_text(paths["premiere_html"], PANEL_HTML)
    L.write_text(paths["premiere_js"], PANEL_JS)
    for d in (prem_dir, csxs_dir, jsx_dir):
        try:
            os.chmod(d, 0o755)
        except OSError:
            pass
    for fp in (paths["premiere_manifest"], paths["premiere_jsx"], paths["premiere_html"], paths["premiere_js"]):
        try:
            os.chmod(fp, 0o644)
        except OSError:
            pass
    if clear_quarantine and sys.platform == "darwin" and os.path.exists("/usr/bin/xattr"):
        try:
            subprocess.run(["/usr/bin/xattr", "-cr", prem_dir], capture_output=True, timeout=5)
        except Exception:
            pass


def _write_resolve_file(paths):
    res_p = paths["resolve_script"]
    os.makedirs(os.path.dirname(res_p), exist_ok=True)
    L.write_text(res_p, RESOLVE_SCRIPT_PY)
    try:
        os.chmod(res_p, 0o755)
    except OSError:
        pass


def install_extensions(base_root=None, enable_csxs_debug=True):
    """Install both the Premiere Pro CEP panel and the DaVinci Resolve Utility script cleanly ($0, no sudo)."""
    paths = extension_paths(base_root)
    _write_premiere_files(paths, clear_quarantine=(base_root is None))
    csxs_enabled = _enable_csxs_player_debug_mode() if (enable_csxs_debug and base_root is None) else False
    _write_resolve_file(paths)
    st = extensions_status(base_root)
    st["csxs_debug_enabled"] = csxs_enabled
    return st


def ensure_installed_extensions_current(base_root=None, enable_csxs_debug=True):
    """Auto-heal any previously installed Premiere CEP panel or Resolve script on Search FX startup.
    If the user never installed the plugins, nothing is written unprompted; if they already installed
    an older version (such as the old Version='9.0' manifest), it upgrades seamlessly in place."""
    paths = extension_paths(base_root)
    st_before = extensions_status(base_root)
    upgraded = False
    if os.path.exists(paths["premiere_manifest"]) or os.path.isdir(paths["premiere_dir"]):
        if not st_before["premiere_current"]:
            _write_premiere_files(paths, clear_quarantine=(base_root is None))
            upgraded = True
        if enable_csxs_debug and base_root is None and (upgraded or not st_before["csxs_debug_ready"]):
            _enable_csxs_player_debug_mode()
    if os.path.isfile(paths["resolve_script"]) and not st_before["resolve_current"]:
        _write_resolve_file(paths)
        upgraded = True
    st_after = extensions_status(base_root)
    st_after["auto_upgraded"] = upgraded
    return st_after
