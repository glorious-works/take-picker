"""Take Picker in its own window: choose the takes, watch the analysis, then pick and render.

A pywebview window around the same picker page the command line opens in a browser. The
start page (static/start.html) talks to Api below; the picker page talks to its own server.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

from . import analyse, cli, render, server, transcribe

STATIC = Path(__file__).parent / "static"
MODEL = "large-v3-turbo"


def recent_projects(home: Path, limit: int = 12) -> list[dict]:
    """Projects made earlier, newest first, for the start page."""
    out = []
    for pj in home.glob("*/project.json") if home.is_dir() else []:
        try:
            proj = json.loads(pj.read_text())
        except (OSError, ValueError):
            continue
        out.append({
            "dir": str(pj.parent),
            "name": proj.get("name") or pj.parent.name,
            "takes": len(proj.get("takes", [])),
            "lines": sum(1 for s in proj.get("segments", []) if s.get("kind") == "line"),
            "when": pj.stat().st_mtime,
        })
    out.sort(key=lambda p: p["when"], reverse=True)
    return out[:limit]


def describe_folder(folder: str) -> dict:
    """What the start page shows once a folder is chosen or dropped."""
    p = Path(folder).expanduser()
    if (p / "project.json").is_file():
        return {"folder": str(p), "name": p.name, "project": True, "videos": []}
    if not p.is_dir():
        return {"folder": str(p), "name": p.name, "error": "That is not a folder."}
    files = analyse.collect_videos([str(p)])
    out = {"folder": str(p), "name": p.name, "project": False, "videos": [f.name for f in files]}
    if len(files) < 2:
        out["error"] = "This folder needs at least two videos of the song."
    elif len(files) > 8:
        out["error"] = "Up to eight takes at a time, please."
    return out


class Api:
    """Called from start.html as window.pywebview.api.<name>(). pywebview exposes every public
    attribute, so the state lives in underscore names."""

    def __init__(self, home: Path):
        self._home = home
        self._window = None
        self._httpd = None
        self._states = []
        self._out_dir = None
        self._busy = False
        self._lock = threading.Lock()
        self._last_push = 0.0

    # --- called from the page ---

    def recent_projects(self):
        return recent_projects(self._home)

    def choose_folder(self):
        import webview
        r = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return describe_folder(r[0]) if r else None

    def choose_lyrics(self):
        import webview
        r = self._window.create_file_dialog(
            webview.FileDialog.OPEN, file_types=("Text files (*.txt)", "All files (*.*)"))
        return r[0] if r else None

    def start(self, folder, lyrics=None):
        with self._lock:
            if self._busy:
                return False
            self._busy = True
        threading.Thread(target=self._analyse, args=(folder, lyrics), daemon=True).start()
        return True

    def choose_output(self):
        """Save dialog for the rendered video; the picker page asks before it renders."""
        import webview
        if not self._httpd:
            return None
        state = self._httpd.state
        r = self._window.create_file_dialog(
            webview.FileDialog.SAVE, directory=str(self._out_dir or state.dir),
            save_filename=render.default_name(state.project()))
        if not r:
            return None
        path = Path(r if isinstance(r, str) else r[0])
        if path.suffix.lower() != ".mp4":
            path = path.with_name(path.name + ".mp4")
        self._out_dir = path.parent   # the next render in this session offers the same folder
        return str(path)

    # These two leave the page that called them. pywebview hands the return value back to
    # that page, so navigate a moment later, once it has (otherwise it logs a JS error).

    def open_project(self, project_dir):
        threading.Timer(0.15, self._show_picker, (Path(project_dir),)).start()

    def back_to_projects(self):
        st = self._httpd.state.get_status() if self._httpd else {}
        if st.get("state") == "rendering" and not self._window.create_confirmation_dialog(
                "Still rendering", "The video will carry on rendering into the project folder. "
                                   "Go back to your projects?"):
            return
        threading.Timer(0.15, self._show_start).start()

    def _show_start(self):
        self._stop_server()
        self._window.set_title("Take Picker")
        self._window.load_url(str(STATIC / "start.html"))

    # --- window events ---

    def _on_loaded(self):
        import webview
        if not self._window.get_current_url().endswith("start.html"):
            return
        drop = self._window.dom.get_element("#drop")
        if drop:
            drop.on("drop", webview.dom.DOMEventHandler(self._on_drop, True, True))

    def _on_drop(self, event):
        files = event.get("dataTransfer", {}).get("files", [])
        paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if paths:
            self._call("TP.chosen", describe_folder(paths[0]))

    def _on_closing(self):
        # A render keeps going after Projects, so check every project opened this session.
        rendering = any(s.get_status().get("state") == "rendering" for s in self._states)
        self._window.confirm_close = rendering   # pywebview reads this after the handler returns

    def _on_closed(self):
        self._stop_server()

    # --- work ---

    def _call(self, fn: str, payload) -> None:
        self._window.run_js(f"{fn}({json.dumps(payload)})")

    def _progress(self, phase: str, frac: float, msg: str = "", force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last_push > 0.1:
            self._last_push = now
            self._call("TP.progress", {"phase": phase, "frac": frac, "msg": msg})

    def _analyse(self, folder: str, lyrics: str | None) -> None:
        try:
            p = Path(folder).expanduser()
            if (p / "project.json").is_file():
                return self._show_picker(p)
            if not transcribe.model_cached(MODEL):
                self._progress("model", 0.0, "Fetching the listening model (about 1.6 GB, once)", True)
                transcribe.ensure_model(MODEL, lambda f: self._progress(
                    "model", f, "Fetching the listening model (about 1.6 GB, once)"))
            files = analyse.collect_videos([str(p)])
            name = cli._safe_name(p.name)
            project_dir = (self._home / name).resolve()
            text = Path(lyrics).expanduser().read_text() if lyrics else None
            self._progress("analyse", 0.0, "Starting", True)
            analyse.analyse(files, project_dir, name, text, MODEL, None,
                            log=lambda m: self._call("TP.log", m),
                            progress=lambda f, m: self._progress("analyse", f, m, True))
            self._show_picker(project_dir)
        except SystemExit as e:   # analyse reports the user's mistakes this way
            self._call("TP.failed", str(e))
        except Exception as e:  # noqa: BLE001 - show it rather than die silently
            self._call("TP.failed", f"{type(e).__name__}: {e}"[-1500:])
        finally:
            with self._lock:
                self._busy = False

    def _show_picker(self, project_dir: Path) -> None:
        self._stop_server()
        httpd, url = server.start(project_dir, 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self._httpd = httpd
        self._states.append(httpd.state)
        self._window.set_title(f"Take Picker: {project_dir.name}")
        self._window.load_url(url)

    def _stop_server(self) -> None:
        httpd, self._httpd = self._httpd, None
        if httpd:
            httpd.shutdown()
            httpd.server_close()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="take-picker-app", description="Take Picker in its own window.")
    ap.add_argument("--home", type=Path, default=cli.DEFAULT_HOME,
                    help=f"where projects are kept (default: {cli.DEFAULT_HOME})")
    args = ap.parse_args(argv)
    # librosa compiles its pitch code with numba and caches it beside its own source, which is
    # read-only inside an app bundle; this keeps the cache somewhere writable.
    os.environ.setdefault("NUMBA_CACHE_DIR",
                          str(Path.home() / "Library" / "Caches" / "Take Picker" / "numba"))
    if getattr(sys, "frozen", False):   # inside Take Picker.app: use the ffmpeg it carries
        os.environ["PATH"] = os.pathsep.join([str(Path(sys._MEIPASS) / "bin"), os.environ.get("PATH", "")])
    import webview

    cli.media.require_ffmpeg()
    api = Api(args.home.expanduser())
    window = webview.create_window(
        "Take Picker", str(STATIC / "start.html"), js_api=api,
        width=1280, height=860, min_size=(900, 600), background_color="#14151a",
        localization={"global.quitConfirmation": "A video is still rendering. Quit and stop it?",
                      "global.saveFile": "Save the video"})
    api._window = window
    window.events.loaded += api._on_loaded
    window.events.closing += api._on_closing
    window.events.closed += api._on_closed
    webview.start()


if __name__ == "__main__":
    main()
