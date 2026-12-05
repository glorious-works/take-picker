"""Render the picked comp from the original files, frame-accurate, with short audio crossfades."""
from __future__ import annotations

import re
import shutil
import subprocess
import time
from fractions import Fraction
from pathlib import Path

import numpy as np

from .media import even, run

AUDIO_SR = 48000
XFADE = 0.06          # seconds of crossfade at each join, inside the breath gap
MAX_LONG_SIDE = 1920


def plan(project: dict, picks: list) -> list[dict]:
    """Picked cells in order, with back-to-back pieces of one take merged into one."""
    items: list[dict] = []
    for seg, t in zip(project["segments"], picks):
        if t is None or seg["cells"][t] is None:
            continue
        c = seg["cells"][t]
        if items and items[-1]["take"] == t and abs(items[-1]["end"] - c["start"]) < 0.02:
            items[-1]["end"] = c["end"]
        else:
            items.append({"take": t, "start": c["start"], "end": c["end"]})
    return items


def default_name(project: dict) -> str:
    """The rendered video's file name: '<project> comp <date time>.mp4'."""
    safe = re.sub(r"\s+", " ", re.sub(r'[\\/:"*?<>|]+', " ", project["name"])).strip().lstrip(".") or "Takes"
    return f"{safe} comp {time.strftime('%Y-%m-%d %H%M')}.mp4"


def output_size(ref: dict) -> tuple[int, int]:
    w, h = ref["width"], ref["height"]
    scale = min(1.0, MAX_LONG_SIDE / max(w, h))
    return even(w * scale), even(h * scale)


def read_audio(path: str, start: float, n: int, gain_db: float) -> np.ndarray:
    """Exactly n stereo samples from start, padded with silence if the file ends first."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.4f}", "-i", path, "-map", "0:a:0",
                        "-af", f"aresample={AUDIO_SR},volume={gain_db:.2f}dB,apad",
                        "-ac", "2", "-t", f"{n / AUDIO_SR + 0.05:.4f}", "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode()[-2000:])
    a = np.frombuffer(p.stdout, dtype=np.float32).reshape(-1, 2)
    if len(a) < n:
        a = np.vstack([a, np.zeros((n - len(a), 2), np.float32)])
    return a[:n]


def join_audio(pieces: list[np.ndarray], xfade: int) -> np.ndarray:
    """Each piece but the last carries xfade extra samples, which overlap the next piece."""
    th = np.linspace(0, np.pi / 2, xfade, dtype=np.float32)[:, None]
    fade_out, fade_in = np.cos(th), np.sin(th)
    out = [pieces[0][:-xfade] if len(pieces) > 1 else pieces[0]]
    for k in range(1, len(pieces)):
        tail = pieces[k - 1][-xfade:]
        cur = pieces[k]
        out.append(tail * fade_out + cur[:xfade] * fade_in)
        out.append(cur[xfade:-xfade] if k < len(pieces) - 1 else cur[xfade:])
    a = np.vstack(out)
    edge = min(len(a) // 2, int(0.02 * AUDIO_SR))
    if edge:
        ramp = np.linspace(0, 1, edge, dtype=np.float32)[:, None]
        a[:edge] *= ramp
        a[-edge:] *= ramp[::-1]
    return np.clip(a, -1.0, 1.0)


def render(project_dir: Path, project: dict, picks: list, progress=lambda f, m: None,
           out: Path | None = None) -> Path:
    """Render to `out` (replacing it), or by default to a new file in the project folder."""
    items = plan(project, picks)
    if not items:
        raise ValueError("Nothing is picked, so there is nothing to render.")
    takes = project["takes"]
    ref = takes[project["reference"]]
    fps = Fraction(ref["fps"])
    W, H = output_size(ref)
    hdr = bool(ref["hdr"])

    work = project_dir / "render-tmp"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()

    try:
        if hdr:  # keep iPhone HDR as HDR rather than washing it out
            # the encoder ignores -color_* output options, so the tags are set in the filter chain
            pix = (f"p010le,setparams=color_primaries={ref['color_primaries'] or 'bt2020'}"
                   f":color_trc={ref['color_transfer']}:colorspace={ref['color_space'] or 'bt2020nc'}")
            vcodec = ["-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-q:v", "70", "-tag:v", "hvc1"]
        else:
            pix = "yuv420p"
            vcodec = ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-profile:v", "high"]

        xf = int(round(XFADE * AUDIO_SR))
        audio, listing = [], []
        for k, it in enumerate(items):
            take = takes[it["take"]]
            n = max(1, round((it["end"] - it["start"]) * fps))
            dur = float(n / fps)
            progress(0.9 * k / len(items), f"piece {k + 1} of {len(items)} (Take {it['take'] + 1})")
            piece = work / f"v{k:03d}.mp4"
            vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},"
                  f"setsar=1,tpad=stop_mode=clone:stop_duration=2,fps={ref['fps']},format={pix}")
            run(["ffmpeg", "-v", "error", "-y", "-ss", f"{it['start']:.4f}", "-i", take["file"],
                 "-map", "0:v:0", "-vf", vf, "-frames:v", str(n), "-an", *vcodec, piece])
            samples = int(round(dur * AUDIO_SR)) + (xf if k < len(items) - 1 else 0)
            audio.append(read_audio(take["file"], it["start"], samples, take["gain_db"]))
            listing.append("file '" + str(piece).replace("'", "'\\''") + "'")

        progress(0.92, "joining")
        if len(audio) > 1 and min(len(a) for a in audio) <= 2 * xf:
            raise ValueError("A picked piece is too short to join cleanly.")
        mixed = join_audio(audio, xf)
        raw = work / "audio.f32"
        mixed.astype(np.float32).tofile(raw)
        (work / "list.txt").write_text("\n".join(listing) + "\n")

        if out is None:
            out = project_dir / default_name(project)
            if out.exists():
                out = out.with_name(out.stem + time.strftime("%S") + ".mp4")
        done = work / "comp.mp4"   # moved into place only once complete
        run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", work / "list.txt",
             "-f", "f32le", "-ar", str(AUDIO_SR), "-ac", "2", "-i", raw,
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", *(["-tag:v", "hvc1"] if hdr else []),
             "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", done])
        shutil.move(done, out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    progress(1.0, "done")
    return out
