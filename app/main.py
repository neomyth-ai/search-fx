#!/usr/bin/env python3
"""Search FX for macOS & Windows 10/11.

The app's entry point. Starts the Search FX engine on a private localhost port and
shows it in a native hardware-accelerated window (macOS WebKit or Windows Edge WebView2
via pywebview). Everything runs 100% locally on this computer.

    python3 app/main.py              run from source
    python3 app/main.py --browser    the same, in the default browser instead of a window
    python3 app/main.py --selftest   check a build: libraries, engine, an update, a search (JSON out)
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import webbrowser

APP_NAME = "Search FX"


# ------------------------------------------------------------------ where things are
def is_bundled():
    return bool(getattr(sys, "frozen", False) or os.environ.get("SFX_BUNDLED") == "1")


def bundle_root():
    """Source: the 'Search FX' folder of the repo. Built app: Contents/Resources."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def engine_dir():
    d = os.path.join(bundle_root(), "engine")
    return d if os.path.isdir(d) else bundle_root()  # built app: the engine is frozen into the bundle


def version():
    for p in (os.path.join(bundle_root(), "VERSION"), os.path.join(os.path.dirname(engine_dir()), "VERSION")):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            continue
    return "dev"


def app_bundle_path():
    """Find the enclosing Search FX.app bundle on macOS or Search FX install directory on Windows when packaged."""
    for start in (os.path.abspath(__file__), os.path.abspath(sys.executable)):
        cur = os.path.realpath(start)
        while cur and cur != os.path.dirname(cur):
            if cur.endswith(".app") and os.path.isdir(os.path.join(cur, "Contents")):
                return cur
            if sys.platform == "win32" and os.path.isfile(os.path.join(cur, "Search FX.exe")) and os.path.isdir(os.path.join(cur, "Resources")):
                return cur
            cur = os.path.dirname(cur)
    return None


def prepare_env():
    """App mode for the engine, channel detection, and shared AI models so interactive tests never redownload models."""
    os.environ["SFX_APP"] = "1"
    os.environ.setdefault("SFX_VERSION", version())
    b = app_bundle_path()
    if b:
        os.environ.setdefault("SFX_BUNDLE_APP", b)
        if os.path.basename(b.rstrip("\\/")).lower() in ("search fx test.app", "search fx test"):
            os.environ.setdefault("SFX_CHANNEL", "test")
    ch_file = os.path.join(bundle_root(), "CHANNEL")
    if os.path.isfile(ch_file):
        try:
            ch_val = open(ch_file, "r", encoding="utf-8").read().strip().lower()
            if ch_val in ("test", "prod"):
                os.environ.setdefault("SFX_CHANNEL", ch_val)
        except OSError:
            pass
    if "--browser" in sys.argv and "--selftest" not in sys.argv:
        os.environ.setdefault("SFX_SHARE_MODELS", "1")
    if engine_dir() not in sys.path:
        sys.path.insert(0, engine_dir())
    built_in = os.path.join(bundle_root(), "models", "clap")
    if "SFX_MODELS" not in os.environ and os.path.isfile(os.path.join(built_in, "onnx", "audio_model.onnx")):
        os.environ["SFX_MODELS"] = built_in


def setup_logging():
    """The built app has no Terminal: everything the engine prints goes to Logs/<App Name>.log."""
    import appdata as A
    disp = A.app_display_name()
    path = os.path.join(A.logs_dir(), "%s.log" % disp)
    try:
        if os.path.exists(path) and os.path.getsize(path) > 5 * 1024 * 1024:
            os.replace(path, path + ".1")
    except OSError:
        pass
    is_tty = bool(sys.stdout is not None and getattr(sys.stdout, "isatty", lambda: False)())
    if is_bundled() or not is_tty:
        f = open(path, "a", buffering=1, encoding="utf-8", errors="replace")
        sys.stdout = sys.stderr = f
    print("\n=== %s %s [%s] started %s (%s · Python %s) ===" % (
        disp, version(), A.app_channel(), time.strftime("%Y-%m-%d %H:%M:%S"), sys.platform, sys.version.split()[0]
    ), flush=True)
    return path


# ------------------------------------------------------------------ worker mode
def run_worker(argv):
    """Search FX --sfx-run <script> args...: one of the engine's scripts, inside the built app."""
    prepare_env()
    name, args = argv[0], argv[1:]
    if name == "build_index":
        import build_index
        build_index.main(args)
    elif name == "sfx":
        import sfx
        sys.argv = ["sfx"] + list(args)
        sfx.main()
    elif name == "spotter":
        import spotter
        spotter.main(args)
    elif name in ("sfx_forge", "sfxgen"):
        import sfx_forge
        sfx_forge.main(args)
    elif name in ("audio_clean", "clean_split"):
        import audio_clean
        audio_clean.main(args)
    elif name == "conductor":
        import conductor
        conductor.main(args)
    elif name == "mcp":
        import mcp_server
        mcp_server.main(args)
    else:
        sys.stderr.write("unknown worker: %s\n" % name)
        sys.exit(2)
    sys.exit(0)


# ------------------------------------------------------------------ what the page can ask of the Mac
class Bridge(object):
    """Exposed to the page as window.pywebview.api."""

    def __init__(self):
        self.window = None
        self._drag_source = None
        self._mini = False
        self._float_top = True
        self._saved_frame = None

    def choose_folders(self, multiple=True):
        """The Mac's folder picker, as a sheet on the app's window. Returns the chosen folders ([] if cancelled)."""
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        if kind is None:
            kind = webview.FOLDER_DIALOG
        res = self.window.create_file_dialog(kind, allow_multiple=bool(multiple))
        if isinstance(res, str):
            res = [res]
        return [str(p) for p in (res or [])]

    def choose_video(self):
        """The Mac's file picker for selecting an edit or scene video (.mp4, .mov, .m4v, .webm)."""
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if kind is None:
            kind = webview.OPEN_DIALOG
        res = self.window.create_file_dialog(
            kind,
            allow_multiple=False,
            file_types=("Video Files (*.mp4;*.mov;*.m4v;*.webm;*.mkv;*.avi)", "All files (*.*)"),
        )
        if isinstance(res, str):
            return res
        return str(res[0]) if res else ""

    def choose_audio(self):
        """The OS file picker for selecting a Voice-Over or ADR audio file (.wav, .mp3, .m4a, .aiff, .flac)."""
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if kind is None:
            kind = webview.OPEN_DIALOG
        res = self.window.create_file_dialog(
            kind,
            allow_multiple=False,
            file_types=("Audio Files (*.wav;*.mp3;*.m4a;*.aac;*.aiff;*.aif;*.flac;*.ogg)", "All files (*.*)"),
        )
        if isinstance(res, str):
            return res
        return str(res[0]) if res else ""

    def choose_media(self):
        """The OS file picker for selecting any audio or video file to clean or split into stems."""
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if kind is None:
            kind = webview.OPEN_DIALOG
        res = self.window.create_file_dialog(
            kind,
            allow_multiple=False,
            file_types=(
                "Audio & Video Files (*.wav;*.mp3;*.m4a;*.aac;*.aiff;*.aif;*.flac;*.ogg;*.mp4;*.mov;*.m4v;*.webm;*.mkv;*.avi)",
                "Audio Files (*.wav;*.mp3;*.m4a;*.aac;*.aiff;*.aif;*.flac;*.ogg)",
                "Video Files (*.mp4;*.mov;*.m4v;*.webm;*.mkv;*.avi)",
                "All files (*.*)",
            ),
        )
        if isinstance(res, str):
            return res
        return str(res[0]) if res else ""

    def choose_shortcut_file(self):
        """The OS file picker for importing Premiere Pro (.kys), Resolve (.txt), FCP (.commandset), or Search FX (.json) shortcuts."""
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if kind is None:
            kind = webview.OPEN_DIALOG
        res = self.window.create_file_dialog(
            kind,
            allow_multiple=False,
            file_types=(
                "NLE Shortcut Profiles (*.kys;*.txt;*.commandset;*.json)",
                "Premiere Pro Shortcuts (*.kys)",
                "DaVinci Resolve Shortcuts (*.txt)",
                "Final Cut Pro Command Set (*.commandset)",
                "Search FX Profile (*.json)",
                "All files (*.*)",
            ),
        )
        if isinstance(res, str):
            return res
        return str(res[0]) if res else ""

    def copy_file(self, path):
        """Put the actual audio file on the OS clipboard (Cmd+V / Ctrl+V pastes into Premiere, Resolve, Finder or Explorer)."""
        p = str(path or "")
        if not os.path.isfile(p):
            return False
        if sys.platform == "win32":
            import sfxlib as L
            return bool(L.copy_file_to_clipboard(p))
        if sys.platform != "darwin":
            return False
        try:
            import AppKit
            import Foundation
            from PyObjCTools import AppHelper

            def _do():
                pb = AppKit.NSPasteboard.generalPasteboard()
                pb.clearContents()
                pb.writeObjects_([Foundation.NSURL.fileURLWithPath_(p)])

            AppHelper.callAfter(_do)
            return True
        except Exception:
            return False

    def drag_file(self, path):
        """Start a native macOS file-copy drag straight out of the window into Premiere, Resolve or Finder."""
        p = str(path or "")
        if not os.path.isfile(p) or sys.platform != "darwin" or self.window is None:
            return False
        try:
            import AppKit
            import Foundation
            from PyObjCTools import AppHelper
            from webview.platforms import cocoa as wcocoa

            if self._drag_source is None:
                class _SFXDragSource(AppKit.NSObject):
                    def draggingSession_sourceOperationMaskForDraggingContext_(self, session, ctx):
                        return AppKit.NSDragOperationCopy

                self._drag_source = _SFXDragSource.alloc().init()

            src = self._drag_source
            uid = self.window.uid

            def _start():
                inst = wcocoa.BrowserView.instances.get(uid)
                if not inst or not getattr(inst, "window", None) or not getattr(inst, "webview", None):
                    return
                nswin, view = inst.window, inst.webview
                pt_win = nswin.mouseLocationOutsideOfEventStream()
                pt_view = view.convertPoint_fromView_(pt_win, None)
                url = Foundation.NSURL.fileURLWithPath_(p)
                item = AppKit.NSDraggingItem.alloc().initWithPasteboardWriter_(url)
                icon = AppKit.NSWorkspace.sharedWorkspace().iconForFile_(p)
                icon.setSize_(Foundation.NSMakeSize(32, 32))
                rect = Foundation.NSMakeRect(pt_view.x - 16, pt_view.y - 16, 32, 32)
                item.setDraggingFrame_contents_(rect, icon)
                ev = AppKit.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
                    AppKit.NSEventTypeLeftMouseDragged,
                    pt_win,
                    0,
                    Foundation.NSProcessInfo.processInfo().systemUptime(),
                    nswin.windowNumber(),
                    None,
                    0,
                    1,
                    1.0,
                )
                view.beginDraggingSessionWithItems_event_source_([item], ev, src)

            AppHelper.callAfter(_start)
            return True
        except Exception:
            return False

    def app_version(self):
        return version()

    def set_mini_mode(self, on=True, float_on_top=True):
        """Toggle the compact always-on-top NLE Companion floating strip alongside Premiere Pro or DaVinci Resolve."""
        want = bool(on)
        want_float = bool(float_on_top)
        self._mini = want
        self._float_top = want_float
        if self.window is None:
            return {"ok": True, "mini": self._mini, "float_on_top": self._float_top}
        if sys.platform == "win32":
            try:
                import ctypes

                class _RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

                rc = _RECT(0, 0, 1920, 1040)
                ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0)
                vx, vy = int(rc.left), int(rc.top)
                vw, vh = max(1024, int(rc.right - rc.left)), max(680, int(rc.bottom - rc.top))
                if want:
                    if int(getattr(self.window, "width", 1440)) >= 640:
                        self._saved_frame = (
                            int(getattr(self.window, "x", vx + 40)),
                            int(getattr(self.window, "y", vy + 40)),
                            int(getattr(self.window, "width", 1440)),
                            int(getattr(self.window, "height", 900)),
                        )
                    self.window.min_size = (370, 480)
                    w = 436
                    h = min(840, max(540, vh - 24))
                    x = vx + vw - w - 12
                    y = vy + (vh - h) // 2
                    self.window.on_top = bool(want_float)
                    self.window.resize(w, h)
                    self.window.move(x, y)
                else:
                    self.window.on_top = False
                    self.window.min_size = (980, 640)
                    if self._saved_frame:
                        sx, sy, sw, sh = [int(v) for v in self._saved_frame]
                    else:
                        sw, sh = min(1440, vw - 40), min(900, vh - 40)
                        sx, sy = vx + (vw - sw) // 2, vy + (vh - sh) // 2
                    self.window.resize(sw, sh)
                    self.window.move(sx, sy)
                return {"ok": True, "mini": self._mini, "float_on_top": self._float_top}
            except Exception as e:
                return {"ok": False, "error": str(e), "mini": self._mini}
        if sys.platform != "darwin":
            return {"ok": True, "mini": self._mini, "float_on_top": self._float_top}
        try:
            import AppKit
            import Foundation
            from PyObjCTools import AppHelper
            from webview.platforms import cocoa as wcocoa

            uid = self.window.uid

            def _apply():
                inst = wcocoa.BrowserView.instances.get(uid)
                if not inst or not getattr(inst, "window", None):
                    return
                nswin = inst.window
                scr = nswin.screen() or AppKit.NSScreen.mainScreen()
                vf = scr.visibleFrame() if scr else Foundation.NSMakeRect(0, 0, 1440, 900)
                if want:
                    cur = nswin.frame()
                    if cur.size.width >= 640:
                        self._saved_frame = (
                            float(cur.origin.x), float(cur.origin.y),
                            float(cur.size.width), float(cur.size.height),
                        )
                    nswin.setContentMinSize_(Foundation.NSMakeSize(370, 480))
                    w = 436.0
                    h = min(840.0, max(540.0, float(vf.size.height) - 24.0))
                    x = float(vf.origin.x + vf.size.width) - w - 12.0
                    y = float(vf.origin.y) + (float(vf.size.height) - h) * 0.5
                    nswin.setLevel_(AppKit.NSFloatingWindowLevel if want_float else AppKit.NSNormalWindowLevel)
                    nswin.setFrame_display_animate_(Foundation.NSMakeRect(x, y, w, h), True, True)
                else:
                    nswin.setLevel_(AppKit.NSNormalWindowLevel)
                    nswin.setContentMinSize_(Foundation.NSMakeSize(980, 640))
                    if self._saved_frame:
                        sx, sy, sw, sh = self._saved_frame
                    else:
                        sw = min(1440.0, float(vf.size.width) - 40.0)
                        sh = min(900.0, float(vf.size.height) - 40.0)
                        sx = float(vf.origin.x) + (float(vf.size.width) - sw) * 0.5
                        sy = float(vf.origin.y) + (float(vf.size.height) - sh) * 0.5
                    nswin.setFrame_display_animate_(Foundation.NSMakeRect(sx, sy, sw, sh), True, True)

            AppHelper.callAfter(_apply)
            return {"ok": True, "mini": self._mini, "float_on_top": self._float_top}
        except Exception as e:
            return {"ok": False, "error": str(e), "mini": self._mini}

    def set_float_on_top(self, on=True):
        """Pin or unpin the Search FX window above NLE windows while in Mini-Dock mode."""
        self._float_top = bool(on)
        if sys.platform == "win32" and self.window is not None:
            try:
                self.window.on_top = bool(self._mini and self._float_top)
            except Exception:
                pass
        elif sys.platform == "darwin" and self.window is not None:
            try:
                import AppKit
                from PyObjCTools import AppHelper
                from webview.platforms import cocoa as wcocoa
                uid = self.window.uid

                def _pin():
                    inst = wcocoa.BrowserView.instances.get(uid)
                    if inst and getattr(inst, "window", None):
                        lvl = AppKit.NSFloatingWindowLevel if (self._mini and self._float_top) else AppKit.NSNormalWindowLevel
                        inst.window.setLevel_(lvl)

                AppHelper.callAfter(_pin)
            except Exception:
                pass
        return {"ok": True, "float_on_top": self._float_top}

    def open_external(self, url):
        u = str(url or "").strip()
        if u.startswith("https://") or u.startswith("http://127.0.0.1:"):
            webbrowser.open(u)
            return True
        return False

    def reload_window(self):
        if self.window is not None:
            try:
                base = str(self.window.get_current_url() or "").split("?")[0]
                if base.startswith("http://127.0.0.1:"):
                    self.window.load_url("%s?_r=%d" % (base, int(time.time() * 1000)))
                    return True
            except Exception:
                pass
        return False


# ------------------------------------------------------------------ self test (used by the build)
def _tone_wav(path, freq, secs=2.0, sr=44100):
    import math
    import struct
    import wave
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * freq * i / sr)))
                               for i in range(int(sr * secs))))


def _get(url, data=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json", "X-SFX": "1"} if data is not None else {})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


def selftest():
    """Checks a build end to end without touching the person's settings: a throwaway data folder and library,
    one update through worker mode, one search. Prints JSON; exit code 0 when it all worked."""
    tmp = tempfile.mkdtemp(prefix="searchfx-selftest-")
    os.environ["SFX_DATA"] = os.path.join(tmp, "data")
    prepare_env()
    out = {"version": version(), "python": sys.version.split()[0], "frozen": is_bundled(),
           "ok": False}
    try:
        import numpy
        import onnxruntime
        import soundfile
        import tokenizers
        out["libs"] = {"numpy": numpy.__version__, "onnxruntime": onnxruntime.__version__,
                       "tokenizers": tokenizers.__version__, "soundfile": soundfile.__version__,
                       "libsndfile": soundfile.__libsndfile_version__}
    except Exception as e:
        out["libs_error"] = repr(e)
    try:
        import webview
        out["webview"] = getattr(webview, "__version__", "ok")
    except Exception as e:
        out["webview_error"] = repr(e)
    try:
        lib = os.path.join(tmp, "Sounds")
        _tone_wav(os.path.join(lib, "Tones", "high tone beep.wav"), 1760)
        _tone_wav(os.path.join(lib, "Tones", "low hum drone.wav"), 110, secs=3)
        import server
        srv, url = server.start_app(0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        for _ in range(100):
            try:
                _get(url + "api/status")
                break
            except Exception:
                time.sleep(0.2)
        added = _get(url + "api/locations", {"action": "add", "path": lib})
        out["added"] = bool(added.get("ok"))
        st = {}
        for _ in range(600):
            st = _get(url + "api/status")
            locs = st.get("locations") or []
            if locs and locs[0]["files"] == 2 and not st["sync"]["running"] and not st["sync"].get("queue"):
                break
            time.sleep(0.25)
        out["indexed"] = (st.get("locations") or [{}])[0].get("files")
        out["index_how"] = (st.get("locations") or [{}])[0].get("index_how")
        out["model"] = st.get("model")
        res = _get(url + "api/search?q=beep&mode=sfx")["results"]
        out["search"] = [r["name"] for r in res][:3]
        out["ok"] = bool(out["added"] and out["indexed"] == 2 and res and "libs" in out)
        server.shutdown()
    except Exception:
        out["error"] = traceback.format_exc()[-1500:]
    sys.stdout.write(json.dumps(out, indent=1) + "\n")
    sys.stdout.flush()
    shutil.rmtree(tmp, ignore_errors=True)
    os._exit(0 if out["ok"] else 1)


# ------------------------------------------------------------------ the app
def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--sfx-run":
        return run_worker(sys.argv[2:])
    if "--selftest" in sys.argv:
        return selftest()
    prepare_env()
    log = setup_logging()
    import appdata as A
    import server
    srv, url = server.start_app(int(os.environ.get("SFX_PORT", "0")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("Engine at %s (log: %s)" % (url, log), flush=True)
    use_browser = "--browser" in sys.argv
    webview = None
    if not use_browser:
        try:
            import webview
        except Exception:
            print("No native window available (pywebview missing): using the browser.\n%s" % traceback.format_exc(),
                  flush=True)
            use_browser = True
    if use_browser:
        webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        server.shutdown()
        return
    bridge = Bridge()
    server.DIALOG_BRIDGE = bridge
    wb = A.window_bounds_public()
    win_kwargs = {
        "width": wb.get("width", 1440),
        "height": wb.get("height", 900),
        "min_size": (1080, 680),
        "js_api": bridge,
        "background_color": "#09090B",
        "text_select": True,
    }
    if "x" in wb and "y" in wb:
        win_kwargs["x"] = wb["x"]
        win_kwargs["y"] = wb["y"]
    win = webview.create_window(A.app_display_name(), url, **win_kwargs)
    bridge.window = win

    _wb_timer = [None]

    def _persist_win_bounds_now():
        if getattr(bridge, "_mini", False):
            return
        try:
            w = getattr(win, "width", None)
            h = getattr(win, "height", None)
            x = getattr(win, "x", None)
            y = getattr(win, "y", None)
            A.set_window_bounds(width=w, height=h, x=x, y=y)
        except Exception:
            pass

    def _schedule_win_bounds(*_args):
        if getattr(bridge, "_mini", False):
            return
        try:
            if _wb_timer[0] is not None:
                _wb_timer[0].cancel()
        except Exception:
            pass
        t = threading.Timer(0.45, _persist_win_bounds_now)
        t.daemon = True
        _wb_timer[0] = t
        t.start()

    try:
        win.events.resized += _schedule_win_bounds
        win.events.moved += _schedule_win_bounds
        win.events.closing += lambda *_a: _persist_win_bounds_now()
    except Exception:
        pass

    def _quit_for_ota():
        try:
            win.destroy()
        except Exception:
            pass

    server.QUIT_HOOK = _quit_for_ota

    def _on_gui_ready():
        if sys.platform != "darwin":
            return
        try:
            import AppKit
            from PyObjCTools import AppHelper

            class _SFXMenuTarget(AppKit.NSObject):
                def openShortcuts_(self, _sender):
                    try:
                        win.evaluate_js("window.openShortcutsSheet && window.openShortcutsSheet()")
                    except Exception:
                        pass

            handler = _SFXMenuTarget.alloc().init()
            bridge._menu_handler = handler

            def _attach_menu():
                main_menu = AppKit.NSApplication.sharedApplication().mainMenu()
                if not main_menu or main_menu.numberOfItems() < 1:
                    return
                # 1. Insert "Keyboard Shortcuts… (⌥⌘K)" into the Search FX app menu (matches Premiere Pro!)
                app_sub = main_menu.itemAtIndex_(0).submenu()
                if app_sub and app_sub.indexOfItemWithTitle_("Keyboard Shortcuts…") < 0:
                    idx_ins = min(2, app_sub.numberOfItems())
                    app_sub.insertItem_atIndex_(AppKit.NSMenuItem.separatorItem(), idx_ins)
                    item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                        "Keyboard Shortcuts…", "openShortcuts:", "k"
                    )
                    item.setKeyEquivalentModifierMask_(
                        AppKit.NSEventModifierFlagCommand | AppKit.NSEventModifierFlagOption
                    )
                    item.setTarget_(handler)
                    app_sub.insertItem_atIndex_(item, idx_ins + 1)
                # 2. Also add "Keyboard Shortcuts Reference… (⌘/)" to Help menu (creating Help menu if needed)
                help_sub = None
                for i in range(main_menu.numberOfItems()):
                    mi = main_menu.itemAtIndex_(i)
                    if mi and str(mi.title() or "").lower() == "help":
                        help_sub = mi.submenu()
                        break
                if help_sub is None:
                    help_top = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Help", None, "")
                    help_sub = AppKit.NSMenu.alloc().initWithTitle_("Help")
                    help_top.setSubmenu_(help_sub)
                    main_menu.addItem_(help_top)
                if help_sub.indexOfItemWithTitle_("Keyboard Shortcuts Reference…") < 0:
                    h_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                        "Keyboard Shortcuts Reference…", "openShortcuts:", "/"
                    )
                    h_item.setKeyEquivalentModifierMask_(AppKit.NSEventModifierFlagCommand)
                    h_item.setTarget_(handler)
                    help_sub.addItem_(h_item)

            AppHelper.callAfter(_attach_menu)
        except Exception:
            pass

    try:
        webview.start(_on_gui_ready, private_mode=False, storage_path=os.path.join(A.data_dir(), "webview"))
    except Exception:
        print("Native webview runtime unavailable; falling back to default browser:\n%s" % traceback.format_exc(),
              flush=True)
        server.DIALOG_BRIDGE = None
        webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    finally:
        print("Window closed: stopping.", flush=True)
        server.shutdown()


if __name__ == "__main__":
    main()
