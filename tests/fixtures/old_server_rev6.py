#!/usr/bin/env python3
"""NeoMyth SFX Search: the local app.

Serves the search page on http://127.0.0.1:8765 (this Mac only). Started by
'SFX Search.command'; can also be run directly with python3 server.py.
"""

import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sfxlib as L  # noqa: E402

PORT = int(os.environ.get("SFX_PORT", "8765"))
UI = os.path.join(HERE, "ui", "index.html")
CACHE = os.path.join(os.path.expanduser("~/Library/Caches") if sys.platform == "darwin"
                     else os.path.expanduser("~/.cache"), "NeoMyth SFX Search")

STATE = {"ix": None, "rescan": {"running": False, "log": [], "started": None, "finished": None, "code": None}}
LOCK = threading.Lock()


def ix():
    with LOCK:
        return STATE["ix"]


def load_index():
    t = time.time()
    new = L.Index()
    with LOCK:
        STATE["ix"] = new
    print("Index loaded: %d sounds (%.1fs)%s" % (len(new.recs), time.time() - t,
                                                  "" if new.clap else " - keyword mode, listening model not found"), flush=True)


def item(index, h):
    r = index.recs[h["i"]]
    pr = L.public_record(r, index.path(r))
    pr["i"] = h["i"]
    for k in ("kw", "sound", "label"):
        if k in h:
            pr[k] = h[k]
    return pr


def parse_filters(q):
    f = {}
    for k in ("dur_min", "dur_max"):
        if q.get(k) and q[k][0] != "":
            try:
                f[k] = float(q[k][0])
            except ValueError:
                pass
    for k in ("ch", "bundle", "kind"):
        if q.get(k) and q[k][0]:
            f[k] = q[k][0]
    return f


def run_rescan():
    st = STATE["rescan"]
    st.update(running=True, log=[], started=time.time(), finished=None, code=None)
    cmd = [sys.executable, os.path.join(HERE, "build_index.py"), "update"]
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in p.stdout:
            st["log"] = (st["log"] + [line.rstrip()])[-40:]
        st["code"] = p.wait()
        load_index()
    except Exception as e:
        st["log"].append("Rescan failed: %s" % e)
        st["code"] = -1
    st.update(running=False, finished=time.time())


def preview_path(index, r):
    """16-bit 48 kHz stereo copy for files a browser can't play (made with macOS afconvert)."""
    os.makedirs(CACHE, exist_ok=True)
    out = os.path.join(CACHE, "%s.wav" % (r.get("fp") or re.sub(r"\W+", "_", r["rel"])[-80:]))
    if os.path.exists(out) and os.path.getsize(out) > 44:
        return out
    src = index.path(r)
    tmp = out + ".part.wav"
    cmds = [["afconvert", "-f", "WAVE", "-d", "LEI16@48000", "-c", "2", "--mix", src, tmp],
            ["afconvert", "-f", "WAVE", "-d", "LEI16@48000", src, tmp],
            ["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-ac", "2", "-ar", "48000", "-sample_fmt", "s16", tmp]]
    for c in cmds:
        try:
            if subprocess.run(c, capture_output=True, timeout=120).returncode == 0 and os.path.exists(tmp):
                os.replace(tmp, out)
                return out
        except Exception:
            continue
    return None


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "SFXSearch/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _file(self, path, ctype):
        size = os.path.getsize(path)
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _rec(self, q):
        index = ix()
        try:
            i = int(q.get("i", ["-1"])[0])
            return index, i, index.recs[i]
        except Exception:
            return index, None, None

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        index = ix()
        if u.path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        if u.path == "/":
            with open(UI, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if index is None:
            return self._send(503, {"error": "loading"})
        if u.path == "/api/status":
            s = index.stats()
            s["rescan"] = {k: v for k, v in STATE["rescan"].items()}
            s["report"] = os.path.exists(os.path.join(L.app_dir(), "reports", "library-check.html"))
            sample = index.recs[::max(1, len(index.recs) // 60)][:60]
            s["paths_ok"] = (sum(1 for r in sample if os.path.exists(index.path(r))) / float(len(sample))) if sample else 1.0
            return self._send(200, s)
        if u.path == "/api/facets":
            b = {}
            for r in index.recs:
                b[r.get("bundle", "")] = b.get(r.get("bundle", ""), 0) + 1
            return self._send(200, {"bundles": sorted(([k, v] for k, v in b.items() if k), key=lambda x: x[0])})
        if u.path == "/api/search":
            qq = q.get("q", [""])[0]
            k = min(200, int(q.get("k", ["60"])[0]))
            hits = index.search(qq, k, parse_filters(q), explain=True) if qq.strip() else []
            return self._send(200, {"q": qq, "results": [item(index, h) for h in hits]})
        if u.path == "/api/similar":
            index, i, r = self._rec(q)
            if r is None:
                return self._send(404, {"error": "not found"})
            hits = index.similar(i, 60, parse_filters(q))
            return self._send(200, {"like": item(index, {"i": i}), "results": [item(index, h) for h in hits]})
        if u.path == "/audio":
            index, i, r = self._rec(q)
            if r is None or not os.path.exists(index.path(r)):
                return self._send(404, {"error": "file not found"})
            ext = r.get("ext", "wav")
            return self._file(index.path(r), "audio/aiff" if ext.startswith("aif") else "audio/wav")
        if u.path == "/preview":
            index, i, r = self._rec(q)
            if r is None:
                return self._send(404, {"error": "not found"})
            p = preview_path(index, r)
            if not p:
                return self._send(500, {"error": "could not convert"})
            return self._file(p, "audio/wav")
        if u.path == "/report":
            p = os.path.join(L.app_dir(), "reports", "library-check.html")
            if os.path.exists(p):
                with open(p, "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            return self._send(404, "No report yet", "text/plain")
        return self._send(404, {"error": "unknown"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        index = ix()
        if index is None:
            return self._send(503, {"error": "loading"})
        if u.path == "/api/reveal":
            try:
                r = index.recs[int(body.get("i"))]
            except Exception:
                return self._send(404, {"error": "not found"})
            p = index.path(r)
            if sys.platform == "darwin":
                subprocess.Popen(["open", "-R", p])
            return self._send(200, {"ok": True, "path": p})
        if u.path == "/api/tag":
            try:
                r = index.recs[int(body.get("i"))]
            except Exception:
                return self._send(404, {"error": "not found"})
            tag = re.sub(r"\s+", " ", str(body.get("tag", ""))).strip()[:60]
            if not tag:
                return self._send(400, {"error": "empty tag"})
            d = os.path.join(L.index_dir(), "hosts", L.host_id())
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "notes.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"fp": r.get("fp"), "rel": r["rel"], "tag": tag, "at": time.time(),
                                    "by": L.host_id()}) + "\n")
            st = os.path.join(d, "state.json")
            s = L.read_json(st, {}) or {}
            s.update(updated_at=time.time(), host=L.host_id())
            L.write_json(st, s)
            if tag not in r.setdefault("tags", []):
                r["tags"].append(tag)
            return self._send(200, {"ok": True, "tags": r["tags"]})
        if u.path == "/api/rescan":
            if not STATE["rescan"]["running"]:
                threading.Thread(target=run_rescan, daemon=True).start()
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "unknown"})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    url = "http://127.0.0.1:%d/" % PORT
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        print("SFX Search is already running at %s" % url)
        webbrowser.open(url)
        return
    threading.Thread(target=load_index, daemon=True).start()
    print("SFX Search: %s  (close this window to quit)" % url, flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
