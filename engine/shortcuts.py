#!/usr/bin/env python3
"""Search FX — Premiere Pro Default Keyboard Shortcuts & NLE Shortcut Importer (.kys, .txt, .commandset, .json).

Allows editors coming from Adobe Premiere Pro, DaVinci Resolve, Final Cut Pro, or Avid Media Composer
to either use Adobe Premiere Pro shortcuts out of the box, auto-import their pre-existing custom NLE
keyboard layout directly from disk, or upload any `.kys` / `.txt` / `.commandset` / `.json` shortcut file.
"""

import glob
import json
import os
import plistlib
import re
import sys
import xml.etree.ElementTree as ET

VALID_PRESETS = ("premiere", "resolve", "fcp", "classic")

# Adobe Premiere Pro .kys <virtualkey> special non-ASCII key table (verified against Premiere Pro 2020-2027 .kys XML)
PREMIERE_SPECIAL_VK = {
    1: "Space",
    2: "Backspace",
    3: "Tab",
    4: "Enter",
    5: "Escape",
    6: "F1",
    7: "F2",
    8: "F3",
    9: "F4",
    10: "F5",
    11: "F6",
    12: "F7",
    13: "F8",
    14: "F9",
    15: "F10",
    16: "F11",
    17: "F12",
    35: "Delete",
    38: "Home",
    39: "End",
    40: "PageUp",
    41: "PageDown",
    42: "ArrowLeft",
    43: "ArrowRight",
    44: "ArrowUp",
    45: "ArrowDown",
}

# Win32 virtual keycodes occasionally emitted in older Windows Premiere .kys profiles
WIN32_VK_FALLBACK = {
    8: "Backspace",
    9: "Tab",
    13: "Enter",
    27: "Escape",
    32: "Space",
    33: "PageUp",
    34: "PageDown",
    35: "End",
    36: "Home",
    37: "ArrowLeft",
    38: "ArrowUp",
    39: "ArrowRight",
    40: "ArrowDown",
    46: "Delete",
    186: ";",
    187: "=",
    188: ",",
    189: "-",
    190: ".",
    191: "/",
    192: "`",
    219: "[",
    220: "\\",
    221: "]",
    222: "'",
}

# Priority-ordered mapping from Adobe Premiere Pro <commandname> -> Search FX action IDs.
# Earlier command names win if multiple commands map to the same Search FX action.
PREMIERE_CMD_MAP = [
    ("cmd.edit.keyboardshortcuts", ["global.shortcuts"]),
    ("cmd.edit.find", ["global.focus_search"]),
    ("cmd.select.find.box", ["global.focus_search"]),
    ("cmd.transport.toggleplay", ["search.play_pause", "studio.play_pause"]),
    ("cmd.transport.shuttle.left", ["search.shuttle_left", "studio.shuttle_left"]),
    ("cmd.transport.shuttle.stop", ["search.shuttle_stop", "studio.shuttle_stop"]),
    ("cmd.transport.shuttle.right", ["search.shuttle_right", "studio.shuttle_right"]),
    ("cmd.transport.step.back", ["search.scrub_back", "studio.frame_back"]),
    ("cmd.transport.step.forward", ["search.scrub_fwd", "studio.frame_fwd"]),
    ("cmd.transport.step.back.five", ["studio.frame_back_many"]),
    ("cmd.transport.step.forward.five", ["studio.frame_fwd_many"]),
    ("cmd.tlnav.prev.edit", ["studio.prev_cue"]),
    ("cmd.tlnav.next.edit", ["studio.next_cue"]),
    ("cmd.common.setin", ["search.trim_in", "studio.mark_in"]),
    ("cmd.common.setout", ["search.trim_out", "studio.mark_out"]),
    ("cmd.clear.inandout", ["search.trim_clear", "studio.clear_inout"]),
    ("cmd.goto.in", ["search.goto_in", "studio.goto_in"]),
    ("cmd.goto.out", ["search.goto_out", "studio.goto_out"]),
    ("cmd.mark.clip", ["studio.mark_clip"]),
    ("cmd.clip.overlay", ["search.nle_drop"]),
    ("cmd.clip.insert", ["search.nle_insert"]),
    ("cmd.monitor.loop", ["search.loop", "studio.loop_inout"]),
    ("cmd.audiomixer.loop", ["search.loop", "studio.loop_inout"]),
    ("cmd.sequence.razorateditline", ["studio.split"]),
    ("cmd.tools.01", ["studio.tool_select"]),
    ("cmd.tools.05", ["studio.tool_razor"]),
    ("cmd.sequence.snap", ["studio.toggle_snap"]),
    ("cmd.edit.lift", ["studio.lift_range"]),
    ("cmd.edit.extract", ["studio.extract_range"]),
    ("cmd.set.marker", ["studio.add_marker"]),
    ("cmd.marker.gotomarker.next", ["studio.next_marker"]),
    ("cmd.sequence.decreaseclipvolume", ["studio.vol_down"]),
    ("cmd.sequence.increaseclipvolume", ["studio.vol_up"]),
    ("cmd.clip.enable", ["studio.toggle_mute_clip"]),
    ("cmd.edit.clear", ["studio.delete_clip"]),
    ("cmd.edit.duplicate", ["studio.duplicate_clip"]),
    ("cmd.edit.copy", ["studio.copy_clip"]),
    ("cmd.edit.paste", ["studio.paste_clip"]),
    ("cmd.edit.pasteattributes", ["studio.fx_paste"]),
    ("cmd.clip.speed.duration", ["studio.reverse_clip"]),
    ("cmd.edit.undo", ["studio.undo"]),
    ("cmd.edit.redo", ["studio.redo"]),
    ("cmd.zoom.in", ["studio.zoom_in"]),
    ("cmd.zoom.out", ["studio.zoom_out"]),
    ("cmd.tlnav.zoomto.sequence", ["studio.zoom_fit"]),
    ("cmd.toggle.maximize.frame", ["studio.maximize_monitor"]),
    ("cmd.file.import", ["studio.import_media"]),
    ("uif.window.Effect Controls", ["studio.fx_inspector"]),
    ("uif.window.Audio Mixers", ["studio.mix_console"]),
    ("uif.window.Audio Clip Mixer", ["studio.mix_console"]),
]

# DaVinci Resolve exported .txt command names -> Search FX action IDs
RESOLVE_CMD_MAP = [
    ("actKeyboardCustomization", ["global.shortcuts"]),
    ("EditFind", ["global.focus_search"]),
    ("controlPlayToggle", ["search.play_pause", "studio.play_pause"]),
    ("controlFastReverse", ["search.shuttle_left", "studio.shuttle_left"]),
    ("controlStop", ["search.shuttle_stop", "studio.shuttle_stop"]),
    ("controlFastForward", ["search.shuttle_right", "studio.shuttle_right"]),
    ("controlStepReverse", ["search.scrub_back", "studio.frame_back"]),
    ("controlStepForward", ["search.scrub_fwd", "studio.frame_fwd"]),
    ("controlJumpLeft", ["studio.frame_back_many"]),
    ("controlJumpRight", ["studio.frame_fwd_many"]),
    ("controlEditPrev", ["studio.prev_cue"]),
    ("controlEditNext", ["studio.next_cue"]),
    ("controlLoop", ["search.loop", "studio.loop_inout"]),
    ("markIn", ["search.trim_in", "studio.mark_in"]),
    ("markOut", ["search.trim_out", "studio.mark_out"]),
    ("markResetInOut", ["search.trim_clear", "studio.clear_inout"]),
    ("markClip", ["studio.mark_clip"]),
    ("controlGotoIn", ["search.goto_in", "studio.goto_in"]),
    ("controlGotoOut", ["search.goto_out", "studio.goto_out"]),
    ("editOverwrite", ["search.nle_drop"]),
    ("editInsert", ["search.nle_insert"]),
    ("editBlade", ["studio.split"]),
    ("editNormalEditMode", ["studio.tool_select"]),
    ("editBladeEditMode", ["studio.tool_razor"]),
    ("editSnapping", ["studio.toggle_snap"]),
    ("editRippleCut", ["studio.extract_range"]),
    ("markMarkerAdd", ["studio.add_marker"]),
    ("controlMarkersNext", ["studio.next_marker"]),
    ("fairlightClipVolumeDown", ["studio.vol_down"]),
    ("fairlightClipVolumeUp", ["studio.vol_up"]),
    ("clipEnableClip", ["studio.toggle_mute_clip"]),
    ("editDelete", ["studio.delete_clip"]),
    ("editBackspace", ["studio.delete_clip"]),
    ("editCopy", ["studio.copy_clip"]),
    ("editPaste", ["studio.paste_clip"]),
    ("editPasteAttributes", ["studio.fx_paste"]),
    ("clipChangeClipSpeed", ["studio.reverse_clip"]),
    ("editUndo", ["studio.undo"]),
    ("editRedo", ["studio.redo"]),
    ("viewZoomSubZoomIn", ["studio.zoom_in"]),
    ("viewZoomSubZoomOut", ["studio.zoom_out"]),
    ("viewZoomSubZoomToFit", ["studio.zoom_fit"]),
    ("viewViewerToggle", ["studio.maximize_monitor"]),
    ("fileImportMedia", ["studio.import_media"]),
    ("workspaceShowPanelInspector", ["studio.fx_inspector"]),
    ("workspaceShowPanelMixer", ["studio.mix_console"]),
]

# Apple Final Cut Pro .commandset plist command IDs -> Search FX action IDs
FCP_CMD_MAP = [
    ("OpenCommandEditor", ["global.shortcuts"]),
    ("PlayPause", ["search.play_pause", "studio.play_pause"]),
    ("PlayReverse", ["search.shuttle_left", "studio.shuttle_left"]),
    ("Pause", ["search.shuttle_stop", "studio.shuttle_stop"]),
    ("PlayForward", ["search.shuttle_right", "studio.shuttle_right"]),
    ("StepBackward", ["search.scrub_back", "studio.frame_back"]),
    ("StepForward", ["search.scrub_fwd", "studio.frame_fwd"]),
    ("PreviousEdit", ["studio.prev_cue"]),
    ("NextEdit", ["studio.next_cue"]),
    ("ToggleLoopPlayback", ["search.loop", "studio.loop_inout"]),
    ("SetIn", ["search.trim_in", "studio.mark_in"]),
    ("SetOut", ["search.trim_out", "studio.mark_out"]),
    ("ClearInAndOut", ["search.trim_clear", "studio.clear_inout"]),
    ("SelectClipRange", ["studio.mark_clip"]),
    ("SelectTool", ["studio.tool_select"]),
    ("BladeTool", ["studio.tool_razor"]),
    ("ToggleSnapping", ["studio.toggle_snap"]),
    ("AppendToPrimaryStoryline", ["search.nle_drop"]),
    ("InsertIntoPrimaryStoryline", ["search.nle_insert"]),
    ("Blade", ["studio.split"]),
    ("AddMarker", ["studio.add_marker"]),
    ("NextMarker", ["studio.next_marker"]),
    ("DecreaseVolume1dB", ["studio.vol_down"]),
    ("IncreaseVolume1dB", ["studio.vol_up"]),
    ("DisableClip", ["studio.toggle_mute_clip"]),
    ("Delete", ["studio.delete_clip"]),
    ("Copy", ["studio.copy_clip"]),
    ("Paste", ["studio.paste_clip"]),
    ("PasteEffects", ["studio.fx_paste"]),
    ("ReverseClip", ["studio.reverse_clip"]),
    ("UndoChanges", ["studio.undo"]),
    ("RedoChanges", ["studio.redo"]),
    ("ZoomIn", ["studio.zoom_in"]),
    ("ZoomOut", ["studio.zoom_out"]),
    ("ZoomToFit", ["studio.zoom_fit"]),
    ("ImportFiles", ["studio.import_media"]),
    ("ToggleInspector", ["studio.fx_inspector"]),
]

KEY_ALIASES = {
    " ": "Space",
    "space": "Space",
    "spacebar": "Space",
    "return": "Enter",
    "enter": "Enter",
    "esc": "Escape",
    "escape": "Escape",
    "backspace": "Backspace",
    "del": "Delete",
    "delete": "Delete",
    "tab": "Tab",
    "left": "ArrowLeft",
    "arrowleft": "ArrowLeft",
    "leftarrow": "ArrowLeft",
    "right": "ArrowRight",
    "arrowright": "ArrowRight",
    "rightarrow": "ArrowRight",
    "up": "ArrowUp",
    "arrowup": "ArrowUp",
    "uparrow": "ArrowUp",
    "down": "ArrowDown",
    "arrowdown": "ArrowDown",
    "downarrow": "ArrowDown",
    "home": "Home",
    "end": "End",
    "pgup": "PageUp",
    "pageup": "PageUp",
    "pgdn": "PageDown",
    "pagedown": "PageDown",
    "plus": "=",
    "equal": "=",
    "minus": "-",
    "backslash": "\\",
    "slash": "/",
    "period": ".",
    "comma": ",",
    "semicolon": ";",
    "quote": "'",
    "backquote": "`",
    "grave": "`",
    "bracketleft": "[",
    "bracketright": "]",
}


def normalize_key_token(tok):
    t = str(tok or "").strip()
    if not t:
        return ""
    low = t.lower()
    if low in KEY_ALIASES:
        return KEY_ALIASES[low]
    if re.match(r"^f([1-9]|1[0-2])$", low):
        return low.upper()
    if len(t) == 1:
        return t.lower() if t.isalpha() else t
    return t


def format_binding(mods, key):
    k = normalize_key_token(key)
    if not k:
        return ""
    ordered = []
    mset = {str(m) for m in (mods or ())}
    if "Alt" in mset:
        ordered.append("Alt")
    if "Shift" in mset and not (len(k) == 1 and k in '~!@#$%^&*()_+{}|:"<>?'):
        ordered.append("Shift")
    if "Mod" in mset:
        ordered.append("Mod")
    if "RawCtrl" in mset and "Mod" not in mset:
        ordered.append("Mod")
    return "+".join(ordered + [k])


def clean_overrides_dict(raw):
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        ks = re.sub(r"[^a-z0-9_.]", "", str(k or "").lower())[:64]
        if not ks:
            continue
        vs = str(v if v is not None else "").strip()[:48]
        out[ks] = vs
        if len(out) >= 120:
            break
    return out


def _decode_premiere_vk(vk_int, is_mac=True):
    if vk_int >= 0x80000000:
        code = vk_int - 0x80000000
        if 32 <= code <= 126:
            ch = chr(code)
            return "Space" if ch == " " else (ch.lower() if ch.isalpha() else ch)
    if vk_int in PREMIERE_SPECIAL_VK:
        return PREMIERE_SPECIAL_VK[vk_int]
    if not is_mac and vk_int in WIN32_VK_FALLBACK:
        return WIN32_VK_FALLBACK[vk_int]
    if not is_mac and 65 <= vk_int <= 90:
        return chr(vk_int).lower()
    if not is_mac and 48 <= vk_int <= 57:
        return chr(vk_int)
    if not is_mac and 112 <= vk_int <= 123:
        return "F%d" % (vk_int - 111)
    return ""


def parse_premiere_kys(xml_text):
    """Parse an Adobe Premiere Pro .kys XML file (Mac or Windows) into Search FX shortcut overrides."""
    root = ET.fromstring(xml_text)
    plat = (root.findtext(".//platform") or "macintosh").strip().lower()
    is_mac = "win" not in plat

    cmd_bindings = {}
    for el in root.iter():
        cn = (el.findtext("commandname") or "").strip()
        vk_txt = (el.findtext("virtualkey") or "").strip()
        if not cn or not vk_txt:
            continue
        try:
            vk_int = int(vk_txt)
        except ValueError:
            continue
        key = _decode_premiere_vk(vk_int, is_mac=is_mac)
        if not key:
            continue
        mods = set()
        has_cmd = el.findtext("modifier.command") == "true"
        has_ctrl = el.findtext("modifier.ctrl") == "true"
        has_opt = (el.findtext("modifier.opt") == "true") or (el.findtext("modifier.alt") == "true")
        has_shift = el.findtext("modifier.shift") == "true"
        if is_mac:
            if has_cmd or (has_ctrl and not has_cmd):
                mods.add("Mod")
        else:
            if has_ctrl or has_cmd:
                mods.add("Mod")
        if has_opt:
            mods.add("Alt")
        if has_shift:
            mods.add("Shift")
        b = format_binding(mods, key)
        if b and cn not in cmd_bindings:
            cmd_bindings[cn] = b

    overrides = {}
    matched_cmds = []
    for prem_cmd, sfx_actions in PREMIERE_CMD_MAP:
        b = cmd_bindings.get(prem_cmd)
        if not b:
            continue
        matched_cmds.append(prem_cmd)
        for aid in sfx_actions:
            if aid not in overrides:
                overrides[aid] = b
    return {
        "format": "premiere_kys",
        "format_label": "Adobe Premiere Pro (.kys)",
        "platform": "macOS" if is_mac else "Windows",
        "total_nle_commands": len(cmd_bindings),
        "mapped_count": len(overrides),
        "overrides": overrides,
    }


def _parse_combo_string(combo_str):
    """Parse Resolve / human key strings like 'Ctrl+Shift+Z', 'Cmd+B', 'Alt+X', 'Space', 'Left'."""
    raw = str(combo_str or "").strip()
    if not raw:
        return ""
    if "|" in raw:
        raw = raw.split("|", 1)[0].strip()
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        return ""
    mods = set()
    key_tok = ""
    for i, p in enumerate(parts):
        low = p.lower()
        if i < len(parts) - 1:
            if low in ("cmd", "command", "ctrl", "control", "meta", "mod", "⌘"):
                mods.add("Mod")
                continue
            if low in ("alt", "opt", "option", "⌥"):
                mods.add("Alt")
                continue
            if low in ("shift", "⇧"):
                mods.add("Shift")
                continue
        key_tok = p
    return format_binding(mods, key_tok)


def parse_resolve_txt(txt):
    """Parse a DaVinci Resolve exported keyboard preset (.txt) into Search FX shortcut overrides."""
    cmd_bindings = {}
    for line in txt.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or ":=" not in s:
            continue
        left, right = s.split(":=", 1)
        cmd = left.strip()
        b = _parse_combo_string(right.strip())
        if cmd and b and cmd not in cmd_bindings:
            cmd_bindings[cmd] = b

    overrides = {}
    for res_cmd, sfx_actions in RESOLVE_CMD_MAP:
        b = cmd_bindings.get(res_cmd)
        if not b:
            continue
        for aid in sfx_actions:
            if aid not in overrides:
                overrides[aid] = b
    return {
        "format": "resolve_txt",
        "format_label": "DaVinci Resolve (.txt)",
        "total_nle_commands": len(cmd_bindings),
        "mapped_count": len(overrides),
        "overrides": overrides,
    }


def parse_fcp_commandset(raw_bytes):
    """Parse an Apple Final Cut Pro .commandset plist into Search FX shortcut overrides."""
    pl = plistlib.loads(raw_bytes)
    if not isinstance(pl, dict):
        raise ValueError("Invalid Final Cut Pro .commandset file.")
    cmd_bindings = {}
    for cmd_name, entries in pl.items():
        if not isinstance(entries, list) or not entries:
            continue
        ent = entries[0] if isinstance(entries[0], dict) else None
        if not ent:
            continue
        raw_ch = str(ent.get("characterString") if ent.get("characterString") is not None else (ent.get("key") or ""))
        mod_str = str(ent.get("modifiers") or "").lower()
        if not raw_ch:
            continue
        # Map macOS NSEvent special private-use Unicode function keys and whitespace keys inside FCP plists
        if raw_ch == " ":
            ch = "Space"
        elif raw_ch in ("\r", "\n", "\x03"):
            ch = "Enter"
        elif raw_ch in ("\x7f", "\x08"):
            ch = "Backspace"
        elif raw_ch == "\t":
            ch = "Tab"
        elif raw_ch == "\x1b":
            ch = "Escape"
        elif len(raw_ch) == 1 and ord(raw_ch) >= 0xF700:
            fcp_special = {0xF700: "ArrowUp", 0xF701: "ArrowDown", 0xF702: "ArrowLeft", 0xF703: "ArrowRight",
                           0xF728: "Delete", 0xF729: "Home", 0xF72B: "End", 0xF72C: "PageUp", 0xF72D: "PageDown"}
            ch = fcp_special.get(ord(raw_ch), "")
        else:
            ch = raw_ch.strip()
        if not ch:
            continue
        mods = set()
        if "command" in mod_str or "cmd" in mod_str:
            mods.add("Mod")
        if "option" in mod_str or "alt" in mod_str:
            mods.add("Alt")
        if "shift" in mod_str:
            mods.add("Shift")
        b = format_binding(mods, ch)
        if b:
            cmd_bindings[str(cmd_name)] = b

    overrides = {}
    for fcp_cmd, sfx_actions in FCP_CMD_MAP:
        b = cmd_bindings.get(fcp_cmd)
        if not b:
            continue
        for aid in sfx_actions:
            if aid not in overrides:
                overrides[aid] = b
    return {
        "format": "fcp_commandset",
        "format_label": "Final Cut Pro (.commandset)",
        "total_nle_commands": len(cmd_bindings),
        "mapped_count": len(overrides),
        "overrides": overrides,
    }


def parse_shortcut_file(filename, content_bytes):
    """Auto-detect and parse Premiere Pro (.kys), DaVinci Resolve (.txt), Final Cut Pro (.commandset),
    or Search FX (.json) keyboard shortcut files."""
    if isinstance(content_bytes, str):
        raw_bytes = content_bytes.encode("utf-8", "replace")
    else:
        raw_bytes = bytes(content_bytes or b"")
    if not raw_bytes.strip():
        raise ValueError("The shortcut file is empty.")
    if len(raw_bytes) > 12 * 1024 * 1024:
        raise ValueError("Shortcut file is too large (>12 MB).")

    fn = os.path.basename(str(filename or "shortcuts")).strip()
    ext = os.path.splitext(fn)[1].lower()
    txt = raw_bytes.decode("utf-8-sig", "replace")

    # 1. Adobe Premiere Pro .kys XML
    if ext == ".kys" or "<PremiereData" in txt or "<commandname>" in txt:
        res = parse_premiere_kys(txt)
        if res["mapped_count"] == 0 and res["total_nle_commands"] == 0:
            raise ValueError("No Premiere Pro shortcuts were found in '%s'." % fn)
        res["source_name"] = os.path.splitext(fn)[0]
        return res

    # 2. Apple Final Cut Pro .commandset plist
    if ext == ".commandset" or (b"<!DOCTYPE plist" in raw_bytes[:512] and b"characterString" in raw_bytes) or raw_bytes[:6] == b"bplist":
        res = parse_fcp_commandset(raw_bytes)
        res["source_name"] = os.path.splitext(fn)[0]
        return res

    # 3. Search FX .json profile
    if ext == ".json" or txt.lstrip().startswith("{"):
        d = json.loads(txt)
        if not isinstance(d, dict):
            raise ValueError("Invalid JSON shortcut profile.")
        ov = clean_overrides_dict(d.get("overrides") if isinstance(d.get("overrides"), dict) else d)
        preset = d.get("preset") if d.get("preset") in VALID_PRESETS else None
        return {
            "format": "searchfx_json",
            "format_label": "Search FX Profile (.json)",
            "source_name": str(d.get("name") or os.path.splitext(fn)[0]),
            "preset": preset,
            "total_nle_commands": len(ov),
            "mapped_count": len(ov),
            "overrides": ov,
        }

    # 4. DaVinci Resolve .txt keymap
    if ":=" in txt:
        res = parse_resolve_txt(txt)
        if res["mapped_count"] == 0 and res["total_nle_commands"] == 0:
            raise ValueError("No DaVinci Resolve shortcuts were recognized in '%s'." % fn)
        res["source_name"] = os.path.splitext(fn)[0]
        return res

    raise ValueError(
        "Unrecognized shortcut file '%s'. Upload an Adobe Premiere Pro (.kys), DaVinci Resolve (.txt), "
        "Final Cut Pro (.commandset), or Search FX (.json) file." % fn
    )


def discover_nle_profiles():
    """Auto-discover user custom & installed NLE shortcut files on this Mac or Windows PC (read-only)."""
    home = os.environ.get("SFX_DISCOVER_HOME") or os.path.expanduser("~")
    found = []
    seen_paths = set()

    def _add(path, app_label, kind, is_user_custom=True):
        rp = os.path.realpath(path)
        if rp in seen_paths or not os.path.isfile(rp):
            return
        seen_paths.add(rp)
        stem = os.path.splitext(os.path.basename(path))[0]
        found.append({
            "name": stem,
            "app": app_label,
            "kind": kind,
            "custom": bool(is_user_custom),
            "path": path,
        })

    # 1. User Custom Adobe Premiere Pro .kys profiles (~/Documents/Adobe/Premiere Pro/*/Profile-*/Mac|Win/*.kys)
    prem_user_globs = [
        os.path.join(home, "Documents", "Adobe", "Premiere Pro", "*", "Profile-*", "Mac", "*.kys"),
        os.path.join(home, "Documents", "Adobe", "Premiere Pro", "*", "Profile-*", "Win", "*.kys"),
    ]
    for pat in prem_user_globs:
        for p in sorted(glob.glob(pat), reverse=True):
            parts = os.path.normpath(p).split(os.sep)
            ver_lbl = ""
            for idx_p, seg in enumerate(parts):
                if seg.lower() == "premiere pro" and idx_p + 1 < len(parts):
                    ver_lbl = " " + parts[idx_p + 1]
                    break
            _add(p, "Premiere Pro%s (Your Custom Profile)" % ver_lbl, "premiere_kys", is_user_custom=True)

    # 2. User Custom DaVinci Resolve Keyboard Presets
    res_dirs = []
    if sys.platform == "darwin":
        res_dirs.append(os.path.join(home, "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve", "Preferences", "Keyboard"))
        res_dirs.append(os.path.join(home, "Library", "Preferences", "Blackmagic Design", "DaVinci Resolve", "Keyboard"))
    elif sys.platform == "win32":
        apd = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        res_dirs.append(os.path.join(apd, "Blackmagic Design", "DaVinci Resolve", "Preferences", "Keyboard"))
    for d in res_dirs:
        if os.path.isdir(d):
            for p in sorted(glob.glob(os.path.join(d, "*.txt"))):
                _add(p, "DaVinci Resolve (Your Custom Preset)", "resolve_txt", is_user_custom=True)

    # 3. User Custom Final Cut Pro Command Sets (macOS)
    if sys.platform == "darwin":
        fcp_dir = os.path.join(home, "Library", "Preferences", "Final Cut Pro", "Command Sets")
        if os.path.isdir(fcp_dir):
            for p in sorted(glob.glob(os.path.join(fcp_dir, "*.commandset"))):
                _add(p, "Final Cut Pro (Your Command Set)", "fcp_commandset", is_user_custom=True)

    # 4. Bundled presets inside installed Adobe Premiere Pro app (e.g., Avid MC 5.kys, Final Cut Pro 7.0.kys, Defaults.kys)
    prem_app_roots = []
    if sys.platform == "darwin":
        prem_app_roots.extend(sorted(glob.glob("/Applications/Adobe Premiere Pro */Adobe Premiere Pro *.app/Contents/Keyboard Shortcuts"), reverse=True))
    elif sys.platform == "win32":
        pf = os.environ.get("ProgramFiles") or r"C:\Program Files"
        prem_app_roots.extend(sorted(glob.glob(os.path.join(pf, "Adobe", "Adobe Premiere Pro *", "Keyboard Shortcuts")), reverse=True))

    seen_bundled_names = set()
    for ks_root in prem_app_roots[:1]:
        # Prefer English folder first, then fall back to first available locale (commandnames are identical across locales)
        lang_dirs = []
        for pref_lang in ("en", "en_US", "de", "fr", "ja"):
            cand_l = os.path.join(ks_root, pref_lang)
            if os.path.isdir(cand_l):
                lang_dirs.append(cand_l)
        if not lang_dirs:
            try:
                lang_dirs = [os.path.join(ks_root, x) for x in sorted(os.listdir(ks_root)) if os.path.isdir(os.path.join(ks_root, x))]
            except OSError:
                lang_dirs = []
        for ldir in lang_dirs[:1]:
            for p in sorted(glob.glob(os.path.join(ldir, "*.kys"))):
                stem = os.path.splitext(os.path.basename(p))[0]
                if stem.lower() in seen_bundled_names:
                    continue
                seen_bundled_names.add(stem.lower())
                _add(p, "Premiere Pro Installed Preset", "premiere_kys", is_user_custom=False)

    return found[:16]
