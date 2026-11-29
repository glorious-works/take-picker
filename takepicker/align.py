"""Pure alignment logic: lyric lines, matching each take's words to them, and cut points.

Nothing here touches ffmpeg or models, so it is what the unit tests cover.
"""
from __future__ import annotations

import bisect
import difflib
import math
import re

import numpy as np

AVAILABLE_MATCH = 0.3   # share of a line's words a take must match to be offered for it
ORPHAN_GAP = 2.0        # unmatched words further than this from any matched word are dropped
ENV_WIN = 0.03          # seconds; default window for rms_envelope
HALF_WIN = ENV_WIN / 2
I_CONTRACTIONS = {"i", "im", "ill", "ive", "id"}


def norm(word: str) -> str:
    w = word.lower().replace("’", "'")
    w = re.sub(r"[^\w]+", "", w)
    return w.replace("_", "")


def lines_from_lyrics(text: str) -> list[dict]:
    lines = []
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        if (s[0], s[-1]) in {("[", "]"), ("(", ")")}:
            continue  # section labels and backing-vocal asides
        toks = [t for t in (norm(x) for x in s.split()) if t]
        if toks:
            lines.append({"text": s, "tokens": toks})
    return lines


def refine_words(words: list[dict], env: np.ndarray, hop: float, rel: float = 0.12) -> list[dict]:
    """Trim each word to where the audio is actually loud.

    Whisper tends to stretch a line's first word back over the silence before it,
    which hides the breath between lines. Words are only ever shortened, never moved
    outside Whisper's own span, and over a backing track (no real silence) nothing changes.
    """
    if len(env) < 2:
        return words
    thr = float(np.percentile(env, 90)) * rel
    carry, gap = 8, 12          # frames: a blip this short, then a silence this long
    out = []
    for w in words:
        w = dict(w)
        i0 = max(0, int(w["start"] / hop))
        i1 = max(i0, int(math.ceil(w["end"] / hop)))
        runs: list[list] = []   # [loud?, first frame, length]
        for k, v in enumerate(env[i0:i1 + 1] > thr):
            if runs and runs[-1][0] == v:
                runs[-1][2] += 1
            else:
                runs.append([bool(v), k, 1])
        # ignore the previous sound's tail at the start, or the next one's onset at the end
        if len(runs) >= 3 and runs[0][0] and runs[0][2] <= carry and runs[1][2] >= gap:
            runs = runs[2:]
        if len(runs) >= 3 and runs[-1][0] and runs[-1][2] <= carry and runs[-2][2] >= gap:
            runs = runs[:-2]
        loud = [r for r in runs if r[0]]
        if loud:
            ns = (i0 + loud[0][1]) * hop + HALF_WIN - 0.02
            ne = (i0 + loud[-1][1] + loud[-1][2] - 1) * hop + HALF_WIN + 0.02
            if ne - ns >= 0.08:
                w["start"] = round(max(w["start"], ns), 3)
                w["end"] = round(min(w["end"], ne), 3)
        out.append(w)
    return out


def lines_from_words(words: list[dict], gap: float = 0.35, max_len: float = 7.0,
                     min_len: float = 1.0) -> list[dict]:
    """Split one take's transcript into sung lines.

    Splits at breaths, at sentence punctuation, at a capitalised word mid-line (Whisper
    capitalises the start of a sung line) and at Whisper's own segment breaks.
    """
    words = [w for w in words if norm(w["w"])]
    groups: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        if cur:
            prev = cur[-1]
            g = w["start"] - prev["end"]
            dur = prev["end"] - cur[0]["start"]
            mark = prev["w"].rstrip()[-1:]
            capital = w["w"][:1].isupper() and norm(w["w"]) not in I_CONTRACTIONS
            new_seg = w.get("seg") != prev.get("seg")
            if (g >= gap or dur >= max_len
                    or (dur >= 1.5 and (mark in ".!?;:" or capital or new_seg))
                    or (dur >= 4.0 and mark == ",")):
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)

    changed = True
    while changed and len(groups) > 1:
        changed = False
        for i, grp in enumerate(groups):
            dur = grp[-1]["end"] - grp[0]["start"]
            if dur >= min_len and len(grp) >= 2:
                continue
            gl = grp[0]["start"] - groups[i - 1][-1]["end"] if i > 0 else math.inf
            gr = groups[i + 1][0]["start"] - grp[-1]["end"] if i < len(groups) - 1 else math.inf
            if gl <= gr:
                groups[i - 1] = groups[i - 1] + grp
            else:
                groups[i + 1] = grp + groups[i + 1]
            del groups[i]
            changed = True
            break
    return [{"text": " ".join(w["w"].strip() for w in g), "tokens": [norm(w["w"]) for w in g]}
            for g in groups]


def flatten(lines: list[dict]) -> tuple[list[str], list[int]]:
    tokens, line_of = [], []
    for i, ln in enumerate(lines):
        tokens += ln["tokens"]
        line_of += [i] * len(ln["tokens"])
    return tokens, line_of


def assign_words(ref_tokens: list[str], ref_line_of: list[int], words: list[dict]):
    """Map each of a take's words to a lyric line.

    Returns (line_of_word, ref_index_of_word); either entry may be None.
    """
    toks = [norm(w["w"]) for w in words]
    sm = difflib.SequenceMatcher(None, ref_tokens, toks, autojunk=False)
    match: list[int | None] = [None] * len(toks)
    for a, b, n in sm.get_matching_blocks():
        for k in range(n):
            match[b + k] = a + k
    line: list[int | None] = [ref_line_of[m] if m is not None else None for m in match]
    matched = [j for j, m in enumerate(match) if m is not None]
    for j in range(len(toks)):
        if line[j] is not None or not toks[j]:
            continue
        pos = bisect.bisect_left(matched, j)
        prv = matched[pos - 1] if pos > 0 else None
        nxt = matched[pos] if pos < len(matched) else None
        gp = words[j]["start"] - words[prv]["end"] if prv is not None else math.inf
        gn = words[nxt]["start"] - words[j]["end"] if nxt is not None else math.inf
        if prv is not None and nxt is not None and line[prv] == line[nxt] and min(gp, gn) <= ORPHAN_GAP:
            line[j] = line[prv]
        elif min(gp, gn) <= ORPHAN_GAP:
            line[j] = line[prv] if gp <= gn else line[nxt]
    return line, match


def line_spans(lines: list[dict], ref_line_of: list[int], words: list[dict],
               line_of: list, match: list) -> list[dict | None]:
    """Where each lyric line was sung in one take, with how many of its words matched."""
    spans: list[dict | None] = [None] * len(lines)
    for i, ln in enumerate(lines):
        idx = [j for j, li in enumerate(line_of) if li == i]
        if not idx:
            continue
        hit = {match[j] for j in idx if match[j] is not None and ref_line_of[match[j]] == i}
        share = len(hit) / len(ln["tokens"])
        spans[i] = {
            "start": min(words[j]["start"] for j in idx),
            "end": max(words[j]["end"] for j in idx),
            "match": round(share, 3),
            "heard": " ".join(words[j]["w"].strip() for j in idx),
            "available": share >= AVAILABLE_MATCH,
        }
    return spans


def rms_envelope(y: np.ndarray, sr: int, hop: float = 0.01, win: float = ENV_WIN) -> np.ndarray:
    h, n = int(sr * hop), int(sr * win)
    if len(y) < n:
        return np.zeros(1)
    frames = np.lib.stride_tricks.sliding_window_view(y, n)[::h]
    env = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
    return np.convolve(env, np.ones(3) / 3, mode="same")


def quietest(env: np.ndarray, hop: float, t0: float, t1: float) -> float:
    """Time of the quietest moment between t0 and t1 (centre of a 30 ms window)."""
    i0 = max(0, int(t0 / hop))
    i1 = min(len(env), int(math.ceil(t1 / hop)) + 1)
    if i1 - i0 < 2:
        return round(max(0.0, (t0 + t1) / 2), 3)
    k = i0 + int(np.argmin(env[i0:i1]))
    return round(k * hop + HALF_WIN, 3)


def boundary(env, hop, end_a: float, start_b: float) -> float:
    lo, hi = min(end_a, start_b) - 0.05, max(end_a, start_b) + 0.05
    if hi - lo < 0.12:
        mid = (lo + hi) / 2
        lo, hi = mid - 0.06, mid + 0.06
    return quietest(env, hop, max(0.0, lo), hi)


def segment_cuts(spans: list[dict | None], env: np.ndarray, hop: float, duration: float):
    """Cut-in and cut-out for each available line of one take.

    A boundary shared by two consecutive available lines is computed once, so
    consecutive lines from the same take join with no seam.
    """
    n = len(spans)
    ok = [bool(s and s["available"]) for s in spans]
    shared = {}
    for i in range(n - 1):
        if ok[i] and ok[i + 1]:
            shared[i] = boundary(env, hop, spans[i]["end"], spans[i + 1]["start"])
    cuts: list[tuple[float, float] | None] = [None] * n
    for i, s in enumerate(spans):
        if not ok[i]:
            continue
        a = shared.get(i - 1)
        if a is None:
            a = quietest(env, hop, max(0.0, s["start"] - 0.5), max(0.0, s["start"] - 0.02))
        b = shared.get(i)
        if b is None:
            b = quietest(env, hop, min(duration, s["end"] + 0.02), min(duration, s["end"] + 0.6))
        if b <= a:
            a, b = s["start"], s["end"]
        cuts[i] = (round(a, 3), round(b, 3))
    return cuts


def best_path(emissions: list[list[float | None]], switch_cost) -> list[int | None]:
    """Choose one take per segment, maximising score minus a cost per change of take.

    emissions[i][t] is take t's score for segment i, or None if it cannot be used.
    Segments no take can serve get None.
    """
    rows = [(i, e) for i, e in enumerate(emissions) if any(v is not None for v in e)]
    out: list[int | None] = [None] * len(emissions)
    if not rows:
        return out
    T = len(rows[0][1])
    neg = -math.inf
    prev = [e if e is not None else neg for e in rows[0][1]]
    back = []
    for _, e in rows[1:]:
        cur, arg = [neg] * T, [0] * T
        for t in range(T):
            if e[t] is None:
                continue
            best, who = neg, 0
            for u in range(T):
                if prev[u] == neg:
                    continue
                v = prev[u] - (0.0 if u == t else switch_cost(u, t))
                if v > best:
                    best, who = v, u
            cur[t], arg[t] = best + e[t], who
        back.append(arg)
        prev = cur
    t = int(np.argmax(prev))
    path = [t]
    for arg in reversed(back):
        t = arg[t]
        path.append(t)
    path.reverse()
    for (i, _), t in zip(rows, path):
        out[i] = t
    return out
