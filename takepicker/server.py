"""Local web server for the picker: the page, the preview videos, picks and rendering."""
from __future__ import annotations

import json
import mimetypes
import os
import platform
import re
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import render

STATIC = Path(__file__).parent / "static"
MAX_POST_BYTES = 1 << 20


def reveal(path: Path) -> None:
    """Show a file in Finder, Explorer or the file manager."""
    system = platform.system()
    if system == "Darwin":
        subprocess.run(["open", "-R", str(path)])
    elif system == "Windows":
        subprocess.run(["explorer", f"/select,{path}"])
    else:
        subprocess.run(["xdg-open", str(path.parent)])


def open_file(path: Path) -> None:
    """Open a file in its default app (QuickTime Player for a video on a Mac)."""
    system = platform.system()
    if system == "Darwin":
        subprocess.run(["open", str(path)])
    elif system == "Windows":
        os.startfile(path)  # noqa: S606 - a local file this server wrote
    else:
        subprocess.run(["xdg-open", str(path)])


def output_path(raw) -> Path | None:
    """Where the page asked the render to go (the Mac app's Save dialog), or None for the
    project folder. Only an .mp4 in a folder that exists."""
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        raise ValueError("out must be a file path")
    p = Path(raw).expanduser()
    if not p.is_absolute() or p.suffix.lower() != ".mp4" or not p.parent.is_dir() or p.is_dir():
        raise ValueError("The video has to be saved as an .mp4 file in a folder that exists")
    return p


class State:
    def __init__(self, project_dir: Path):
        self.dir = project_dir.resolve()
        self.lock = threading.Lock()
        self.status = {"state": "idle"}

    def get_status(self) -> dict:
        with self.lock:
            return dict(self.status)

    def project(self) -> dict:
        return json.loads((self.dir / "project.json").read_text())

    def picks(self) -> list:
        with self.lock:
            return json.loads((self.dir / "picks.json").read_text())["picks"]

    def save_picks(self, picks: list) -> None:
        if not isinstance(picks, list):
            raise ValueError("picks must be a list")
        proj = self.project()
        if len(picks) != len(proj["segments"]):
            raise ValueError("wrong number of picks")
        for p, seg in zip(picks, proj["segments"]):
            if p is not None and (isinstance(p, bool) or not isinstance(p, int)
                                  or not 0 <= p < len(seg["cells"]) or seg["cells"][p] is None):
                raise ValueError("pick refers to a take that cannot be used there")
        with self.lock:
            tmp = self.dir / "picks.json.tmp"
            tmp.write_text(json.dumps({"signature": proj["signature"], "picks": picks}))
            tmp.replace(self.dir / "picks.json")

    def start_render(self, out: Path | None = None) -> bool:
        with self.lock:
            if self.status.get("state") == "rendering":
                return False
            self.status = {"state": "rendering", "progress": 0.0, "message": "Starting"}

        def progress(frac, msg):
            with self.lock:
                self.status = {"state": "rendering", "progress": round(frac, 3), "message": msg}

        def work():
            t0 = time.time()
            try:
                done = render.render(self.dir, self.project(), self.picks(), progress, out)
                with self.lock:
                    self.status = {"state": "done", "output": done.name, "path": str(done),
                                   "seconds": round(time.time() - t0)}
            except Exception as e:  # report to the page rather than die silently
                with self.lock:
                    self.status = {"state": "error", "message": str(e)[-1500:]}

        threading.Thread(target=work, daemon=True).start()
        return True


def make_handler(state: State, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "TakePicker"

        def log_message(self, *args):
            pass

        def _host_ok(self) -> bool:
            if self.headers.get("Host") not in allowed_hosts:
                self.send_error(403)
                return False
            return True

        def _json(self, obj, status=200):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._host_ok():
                return
            path = unquote(urlparse(self.path).path)
            if path == "/":
                return self._file(STATIC / "index.html", "text/html; charset=utf-8")
            if path == "/api/project":
                return self._json({"project": state.project(), "picks": state.picks(),
                                   "platform": platform.system()})
            if path == "/api/status":
                return self._json(state.get_status())
            if path.startswith("/media/"):
                f = (state.dir / path[len("/media/"):]).resolve()
                allowed_dirs = (state.dir, state.dir / "proxies")
                if f.parent in allowed_dirs and f.suffix.lower() == ".mp4" and f.is_file():
                    return self._file(f)
            self.send_error(404)

        def do_POST(self):
            if not self._host_ok():
                return
            if self.headers.get("X-Take-Picker") != "1":
                return self.send_error(403)
            path = urlparse(self.path).path
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length < 0 or length > MAX_POST_BYTES:
                    raise ValueError("request body too large")
                data = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(data, dict):
                    raise ValueError("request body must be a JSON object")
                if path == "/api/picks":
                    state.save_picks(data["picks"])
                    return self._json({"ok": True})
                if path == "/api/render":
                    out = output_path(data.get("out"))
                    if "picks" in data:
                        state.save_picks(data["picks"])
                    started = state.start_render(out)
                    if not started:   # the page shows this text, not just the status code
                        return self._json({"ok": False, "error": "A render is already running"}, 409)
                    return self._json({"ok": True})
                if path in ("/api/reveal", "/api/open"):
                    done = state.get_status().get("path")   # set by the server, never the page
                    if done and Path(done).is_file():
                        (reveal if path == "/api/reveal" else open_file)(Path(done))
                    return self._json({"ok": True})
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            self.send_error(404)

        def _file(self, f: Path, ctype: str | None = None):
            size = f.stat().st_size
            ctype = ctype or mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            start, end, status = 0, size - 1, 200
            rng = self.headers.get("Range")
            m = re.match(r"bytes=(\d*)-(\d*)$", rng or "")
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            try:
                with open(f, "rb") as fh:
                    fh.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = fh.read(min(1 << 16, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except OSError:
                # The browser cancelled a range request, which is normal for video, or macOS ran
                # out of socket buffer (errno 55, seen with WebKit's parallel range requests).
                # Either way the player asks again.
                pass

    return Handler


def start(project_dir: Path, port: int) -> tuple[ThreadingHTTPServer, str]:
    """Bind the picker's server without serving yet. Port 0 takes any free port; otherwise
    the first free port from `port` up is used. The caller runs serve_forever()."""
    state = State(project_dir)
    httpd = None
    for p in ([0] if port == 0 else range(port, port + 20)):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", p), make_handler(state, p))
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit("No free port found for the picker.")
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = make_handler(state, port)   # Host check needs the real port
    httpd.state = state
    return httpd, f"http://127.0.0.1:{port}/"


def serve(project_dir: Path, port: int, open_browser: bool) -> None:
    httpd, url = start(project_dir, port)
    print(f"Picker running at {url}  (Ctrl-C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
