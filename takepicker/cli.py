"""take-picker: comp the best line of each take into one video."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from . import analyse, media, render, server

DEFAULT_HOME = Path.home() / "Movies" / "Take Picker"


def _safe_name(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", re.sub(r'[\\/:"*?<>|]+', " ", raw)).strip().lstrip(".")
    return cleaned or "Takes"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(
        prog="take-picker",
        description="Line up several takes of the same song, score every line, pick the best "
                    "in a browser page and render one video from the picks.")
    ap.add_argument("inputs", nargs="*", default=["."],
                    help="a folder of videos, several video files, or a project folder made earlier "
                         "(default: the current folder)")
    ap.add_argument("--lyrics", type=Path, help="text file with the lyrics, one sung line per line")
    ap.add_argument("--name", help="project name (default: the folder's name)")
    ap.add_argument("--model", default="large-v3-turbo",
                    help="Whisper model: large-v3-turbo (default), medium, small, ...")
    ap.add_argument("--language", help="language code such as en or fr (default: detect)")
    ap.add_argument("--render", action="store_true", help="render the saved picks and exit")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="do not open the picker page")
    ap.add_argument("--home", type=Path, default=DEFAULT_HOME,
                    help=f"where projects are kept (default: {DEFAULT_HOME})")
    args = ap.parse_args(argv)
    media.require_ffmpeg()

    first = Path(args.inputs[0]).expanduser().resolve()   # resolve, or "." has no name
    if len(args.inputs) == 1 and (first / "project.json").is_file():
        project_dir = first.resolve()
        if args.lyrics:
            proj = json.loads((project_dir / "project.json").read_text())
            files = [Path(t["file"]) for t in proj["takes"]]
            analyse.analyse(files, project_dir, proj["name"],
                            args.lyrics.expanduser().read_text(), args.model, args.language)
    else:
        files = analyse.collect_videos(args.inputs)
        if not files:
            raise SystemExit(f"No videos found in {first}")
        raw_name = args.name or (first.name if first.is_dir() else files[0].parent.name if files else "Takes")
        name = _safe_name(raw_name)
        project_dir = (args.home.expanduser() / name).resolve()
        lyrics = args.lyrics.expanduser().read_text() if args.lyrics else None
        print(f"Project: {project_dir}")
        analyse.analyse(files, project_dir, name, lyrics, args.model, args.language)

    if args.render:
        proj = json.loads((project_dir / "project.json").read_text())
        picks = json.loads((project_dir / "picks.json").read_text())["picks"]
        out = render.render(project_dir, proj, picks,
                            lambda f, m: print(f"  {int(f * 100):3d}%  {m}", flush=True))
        print(f"Saved {out}")
        return
    server.serve(project_dir, args.port, not args.no_browser)


if __name__ == "__main__":
    main()
