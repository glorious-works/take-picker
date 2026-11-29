"""ffmpeg / ffprobe helpers."""
from __future__ import annotations

import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np

VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".mkv", ".webm", ".avi", ".3gp"}
STANDARD_FPS = ["24000/1001", "24", "25", "30000/1001", "30", "50", "60000/1001", "60"]


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} not found. Install it with: brew install ffmpeg")


def run(cmd: list) -> str:
    p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed:\n{p.stderr[-3000:]}")
    return p.stdout


def even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def nearest_fps(value: float) -> str:
    return min(STANDARD_FPS, key=lambda f: abs(float(Fraction(f)) - value))


def probe(path: Path) -> dict:
    info = json.loads(run(["ffprobe", "-v", "error", "-print_format", "json",
                           "-show_streams", "-show_format", path]))
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if v is None or a is None:
        raise ValueError(f"{path.name} needs both a video and an audio track")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"])))
    rot = rot or int(round(float(v.get("tags", {}).get("rotate", 0) or 0)))
    if rot % 180:
        w, h = h, w
    fps = 0.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = v.get(key)
        if not raw:
            continue
        try:
            val = float(Fraction(raw))
        except (ZeroDivisionError, ValueError):
            continue
        if val > 0:
            fps = val
            break
    dur = info.get("format", {}).get("duration") or v.get("duration") or a.get("duration")
    if dur is None:
        raise ValueError(f"could not read duration of {path.name}")
    trc = v.get("color_transfer", "")
    return {
        "duration": float(dur),
        "width": w,
        "height": h,
        "fps": nearest_fps(fps if fps > 0 else 30.0),
        "hdr": trc in ("arib-std-b67", "smpte2084"),
        "color_transfer": trc,
        "color_primaries": v.get("color_primaries", ""),
        "color_space": v.get("color_space", ""),
        "vcodec": v.get("codec_name", ""),
    }


def load_audio(path: Path, sr: int = 16000) -> np.ndarray:
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"could not read audio from {path.name}:\n{p.stderr.decode()[-2000:]}")
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def gray_frames(path: Path, width: int, height: int, fps: float = 2.0) -> np.ndarray:
    """Small greyscale frames, fps per second, for the sharpness measure."""
    w = 360
    h = even(w * height / width)
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-an", "-vf",
                        f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"could not read frames from {path.name}:\n{p.stderr.decode()[-2000:]}")
    data = np.frombuffer(p.stdout, dtype=np.uint8)
    return data[: (len(data) // (w * h)) * w * h].reshape(-1, h, w)


def make_proxy(src: Path, dst: Path, info: dict) -> None:
    """Small H.264 copy with frequent keyframes, so the picker can seek instantly."""
    long_side = 640
    if info["width"] >= info["height"]:
        w, h = long_side, even(long_side * info["height"] / info["width"])
    else:
        w, h = even(long_side * info["width"] / info["height"]), long_side
    tmp = dst.with_suffix(".part.mp4")
    run(["ffmpeg", "-v", "error", "-y", "-i", src, "-map", "0:v:0", "-map", "0:a:0",
         "-vf", f"scale={w}:{h},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "26", "-g", "15", "-c:a", "aac", "-b:a", "128k", "-ac", "2",
         "-movflags", "+faststart", tmp])
    tmp.replace(dst)
