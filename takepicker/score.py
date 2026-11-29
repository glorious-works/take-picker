"""Per-line measurements and the 0-100 score shown in the picker."""
from __future__ import annotations

import numpy as np

SR = 16000
PITCH_HOP = 320            # 20 ms
FRAME_T = PITCH_HOP / SR

WEIGHTS = {"tune": 0.35, "melody": 0.20, "voice": 0.15, "words": 0.15, "sharp": 0.15}


def pitch_track(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    import librosa
    f0, _, prob = librosa.pyin(y, fmin=80, fmax=1100, sr=SR, frame_length=1024,
                               hop_length=PITCH_HOP)
    return f0.astype(np.float32), prob.astype(np.float32)


def to_midi(f0: np.ndarray, prob: np.ndarray, thresh: float = 0.5) -> np.ndarray:
    midi = np.full(len(f0), np.nan, dtype=np.float64)
    ok = np.isfinite(f0) & (prob >= thresh) & (f0 > 0)
    midi[ok] = 69 + 12 * np.log2(f0[ok] / 440.0)
    return midi


def smooth(midi: np.ndarray, win: int = 9) -> np.ndarray:
    """Moving average over ~180 ms, which flattens vibrato but keeps the note."""
    valid = np.isfinite(midi)
    k = np.ones(win)
    num = np.convolve(np.where(valid, midi, 0.0), k, "same")
    den = np.convolve(valid.astype(float), k, "same")
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(valid & (den > win // 2), num / den, np.nan)


def tuning_offset(midi: np.ndarray) -> float:
    """The take's own tuning reference, as a fraction of a semitone."""
    m = midi[np.isfinite(midi)]
    if len(m) < 10:
        return 0.0
    return float(np.angle(np.mean(np.exp(2j * np.pi * m))) / (2 * np.pi))


def lap_sharpness(frames: np.ndarray) -> np.ndarray:
    f = frames.astype(np.float32)
    lap = (-4 * f[:, 1:-1, 1:-1] + f[:, :-2, 1:-1] + f[:, 2:, 1:-1]
           + f[:, 1:-1, :-2] + f[:, 1:-1, 2:])
    return lap.reshape(len(f), -1).var(axis=1)


def line_metrics(y, midi_raw, midi_s, tune, sharp, sharp_fps, start, end, match):
    """Measurements for one take singing one line (start/end are the sung words)."""
    i0, i1 = int(start / FRAME_T), max(int(start / FRAME_T) + 1, int(end / FRAME_T))
    raw, sm = midi_raw[i0:i1], midi_s[i0:i1]
    voiced = float(np.mean(np.isfinite(raw))) if len(raw) else 0.0
    vals = sm[np.isfinite(sm)]
    cents = None
    if len(vals) >= 5:
        d = vals - tune
        cents = float(np.median(np.abs(d - np.round(d))) * 100)
    seg = y[int(start * SR): int(end * SR)]
    level = float(20 * np.log10(np.sqrt(np.mean(seg.astype(np.float64) ** 2)) + 1e-9)) if len(seg) else -120.0
    clip = float(np.mean(np.abs(seg) >= 0.98)) if len(seg) else 0.0
    s0, s1 = int(start * sharp_fps), int(np.ceil(end * sharp_fps))
    sh = sharp[s0:max(s1, s0 + 1)]
    return {
        "tune": None if cents is None else round(cents, 1),
        "voice": round(voiced, 3),
        "words": match,
        "sharp_raw": float(np.median(sh)) if len(sh) else None,
        "level": round(level, 2),
        "clip": round(clip, 5),
        "pitch": float(np.median(vals)) if len(vals) >= 5 else None,
        "contour": (vals - np.median(vals)) if len(vals) >= 5 else None,
    }


def contour_distance(a: np.ndarray | None, b: np.ndarray | None) -> float | None:
    """Mean semitone gap between two melodic shapes after time-warping them together."""
    import librosa
    if a is None or b is None or len(a) < 5 or len(b) < 5:
        return None

    def shrink(x, n=120):
        return x if len(x) <= n else np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)

    a, b = shrink(a), shrink(b)
    cost = np.minimum(np.abs(a[:, None] - b[None, :]), 3.0)
    D, wp = librosa.sequence.dtw(C=cost, backtrack=True)
    return float(D[-1, -1] / len(wp))


def clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def combine(m: dict, best_sharp: float | None) -> int:
    parts = []
    if m["tune"] is not None:
        parts.append((WEIGHTS["tune"], clamp(1 - m["tune"] / 35)))
    if m.get("melody") is not None:
        parts.append((WEIGHTS["melody"], clamp(1 - m["melody"] / 1.2)))
    parts.append((WEIGHTS["voice"], clamp(m["voice"] / 0.6)))
    parts.append((WEIGHTS["words"], clamp(m["words"])))
    if m["sharp_raw"] is not None and best_sharp:
        m["sharp"] = round(m["sharp_raw"] / best_sharp, 3)
        parts.append((WEIGHTS["sharp"], clamp(m["sharp"])))
    total = sum(w * v for w, v in parts) / sum(w for w, _ in parts)
    total -= min(0.15, m["clip"] * 50)
    return int(round(100 * max(0.0, total)))
