#!/usr/bin/env python3
"""Search FX for Mac.

The app's entry point. Starts the Search FX engine on a private port and shows
it in a native window (WebKit, through pywebview). Everything stays on this Mac.

    python3 app/main.py              run from source (pip install -r tools/requirements-mac.txt)
    python3 app/main.py --browser    the same, in the default browser instead of a window
    python3 app/main.py --selftest   check a build: libraries, engine, an update, a search (JSON out)

The built app (tools/build_mac.sh) is this file, frozen by PyInstaller. Updates
run in a second copy of the app started as
    Search FX --sfx-run build_index sync ...
(worker mode), so the Mac needs no Python of its own. The same works for the
command line: Search FX --sfx-run sfx search "door creak".
"""

import json
import os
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
    """Find the enclosing Search FX.app bundle when running packaged."""
    for start in (os.path.abspath(__file__), os.path.abspath(sys.executable)):
        cur = os.path.realpath(start)
        while cur and cur != os.path.dirname(cur):
            if cur.endswith(".app") and os.path.isdir(os.path.join(cur, "Contents")):
                return cur
            cur = os.path.dirname(cur)
    return None


def prepare_env():
    """App mode for the engine, and the listening model built into the app when there is one."""
    os.environ["SFX_APP"] = "1"
    os.environ.setdefault("SFX_VERSION", version())
    b = app_bundle_path()
    if b:
        os.environ.setdefault("SFX_BUNDLE_APP", b)
    if engine_dir() not in sys.path:
        sys.path.insert(0, engine_dir())
    built_in = os.path.join(bundle_root(), "models", "clap")
    if "SFX_MODELS" not in os.environ and os.path.isfile(os.path.join(built_in, "onnx", "audio_model.onnx")):
        os.environ["SFX_MODELS"] = built_in


def setup_logging():
    """The built app has no Terminal: everything the engine prints goes to ~/Library/Logs/Search FX."""
    import appdata as A
    path = os.path.join(A.logs_dir(), "Search FX.log")
    try:
        if os.path.exists(path) and os.path.getsize(path) > 5 * 1024 * 1024:
            os.replace(path, path + ".1")
    except OSError:
        pass
    if is_bundled() or not sys.stdout or not sys.stdout.isatty():
        f = open(path, "a", buffering=1, encoding="utf-8", errors="replace")
        sys.stdout = sys.stderr = f
    print("\n=== %s %s started %s (Python %s) ===" % (APP_NAME, version(), time.strftime("%Y-%m-%d %H:%M:%S"),
                                                     sys.version.split()[0]), flush=True)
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
        """The Mac's file picker for selecting a Voice-Over or ADR audio file (.wav, .mp3, .m4a, .aiff, .flac)."""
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

    def copy_file(self, path):
        """Put the actual audio file on the Mac clipboard (Cmd+V pastes into Premiere, Resolve or Finder)."""
        p = str(path or "")
        if not os.path.isfile(p) or sys.platform != "darwin":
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
        if sys.platform != "darwin" or self.window is None:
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
        if sys.platform == "darwin" and self.window is not None:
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
    win = webview.create_window(APP_NAME, url, width=1440, height=900, min_size=(1080, 680), js_api=bridge,
                                background_color="#09090B", text_select=True)
    bridge.window = win

    def _quit_for_ota():
        try:
            win.destroy()
        except Exception:
            pass

    server.QUIT_HOOK = _quit_for_ota
    try:
        webview.start(private_mode=False, storage_path=os.path.join(A.data_dir(), "webview"))
    finally:
        print("Window closed: stopping.", flush=True)
        server.shutdown()


if __name__ == "__main__":
    main()
