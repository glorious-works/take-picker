"""Turn a set of takes into project.json: lines, cut points, scores and a suggested comp."""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import time
from pathlib import Path
from statistics import median

import numpy as np

from . import align, media, score
from .transcribe import transcribe

ENV_HOP = 0.01
SHARP_FPS = 2.0
# Progress: the takes share the first 92%, lining up and scoring the rest. Within a take,
# how far through it is once each stage is done (transcription is the bulk of the time).
TAKES_SHARE = 0.92
STAGE_DONE = {"start": 0.0, "proxy": 0.10, "words": 0.75, "pitch": 0.92}


def natural_key(p: Path):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", p.name.lower())]


def collect_videos(inputs: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in inputs:
        p = Path(raw).expanduser()
        if p.is_dir():
            files += sorted((f for f in p.iterdir()
                             if f.suffix.lower() in media.VIDEO_EXTS and not f.name.startswith(".")),
                            key=natural_key)
        elif p.is_file() and p.suffix.lower() in media.VIDEO_EXTS:
            files.append(p)
        else:
            raise SystemExit(f"Not a video file or a folder of videos: {p}")
    seen, out = set(), []
    for f in files:
        r = f.resolve()
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def file_key(f: Path) -> str:
    st = f.stat()
    return hashlib.sha1(f"{f}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:12]


def _json_load(p: Path):
    return json.loads(p.read_text()) if p.exists() else None


def analyse(files: list[Path], project_dir: Path, name: str, lyrics: str | None,
            model: str, language: str | None, log=print, progress=None) -> dict:
    """progress, if given, is called as progress(fraction, message), like render.render's."""
    if len(files) < 2:
        raise SystemExit("Need at least two takes to compare.")
    if len(files) > 8:
        raise SystemExit("Up to 8 takes at a time, please.")
    lyric_lines = align.lines_from_lyrics(lyrics) if lyrics else None
    if lyrics and not lyric_lines:
        raise SystemExit("The lyrics file has no lines in it.")

    cache = project_dir / "cache"
    proxies = project_dir / "proxies"
    cache.mkdir(parents=True, exist_ok=True)
    proxies.mkdir(exist_ok=True)

    prompt = re.sub(r"\s+", " ", " ".join(ln["text"] for ln in lyric_lines))[:600] if lyric_lines else None
    prompt_key = hashlib.sha1((prompt or "").encode()).hexdigest()[:8]
    model_key = re.sub(r"[^A-Za-z0-9._-]+", "_", model)

    def report(frac: float, msg: str) -> None:
        if progress:
            progress(round(frac, 3), msg)

    def at(k: int, stage: str, doing: str) -> None:
        report(TAKES_SHARE * (k + STAGE_DONE[stage]) / len(files),
               f"Take {k + 1} of {len(files)}: {doing}")

    takes = []
    for k, f in enumerate(files):
        key = file_key(f)
        log(f"[{k + 1}/{len(files)}] {f.name}")
        at(k, "start", f.name)
        try:
            info = media.probe(f)
        except ValueError as e:
            log(f"    skipping ({e})")
            continue
        proxy = proxies / f"{key}.mp4"
        if not proxy.exists():
            log("    making a preview copy")
            at(k, "start", "making a preview copy")
            media.make_proxy(f, proxy, info)
        y = media.load_audio(f, score.SR)

        tfile = cache / f"{key}-words2-{model_key}-{language or 'auto'}-{prompt_key}.json"
        cached = _json_load(tfile)
        if cached is None:
            log(f"    transcribing ({model})")
            at(k, "proxy", "listening for the words")
            t0 = time.time()
            words, lang = transcribe(y, model, language, prompt, log=log)
            cached = {"words": words, "language": lang}
            tfile.write_text(json.dumps(cached))
            log(f"    {len(words)} words, {time.time() - t0:.0f}s")

        pfile = cache / f"{key}-pitch.npz"
        if not pfile.exists():
            log("    tracking pitch")
            at(k, "words", "following the pitch")
            f0, prob = score.pitch_track(y)
            np.savez_compressed(pfile, f0=f0, prob=prob)
        pz = np.load(pfile)

        sfile = cache / f"{key}-sharp.npy"
        if not sfile.exists():
            log("    measuring sharpness")
            at(k, "pitch", "checking the picture is sharp")
            frames = media.gray_frames(f, info["width"], info["height"], SHARP_FPS)
            np.save(sfile, score.lap_sharpness(frames))

        midi_raw = score.to_midi(pz["f0"], pz["prob"])
        midi_s = score.smooth(midi_raw)
        env = align.rms_envelope(y, score.SR, ENV_HOP)
        takes.append({
            "file": str(f), "name": f.name, "key": key, "info": info,
            "proxy": f"proxies/{proxy.name}", "y": y,
            "words": align.refine_words(cached["words"], env, ENV_HOP),
            "midi_raw": midi_raw, "midi_s": midi_s,
            "tune": score.tuning_offset(midi_s),
            "sharp": np.load(sfile), "env": env,
        })

    if len(takes) < 2:
        raise SystemExit("Need at least two takes with both video and audio to compare.")
    if len({tk["info"]["hdr"] for tk in takes}) > 1:
        log("Note: mixing HDR and SDR takes; colours may not match across cuts")

    log("Lining up the takes")
    report(TAKES_SHARE, "Lining up the takes")
    toks = [[align.norm(w["w"]) for w in t["words"] if align.norm(w["w"])] for t in takes]
    if lyric_lines is not None:
        lines = [dict(ln) for ln in lyric_lines]
        reference = None
    else:
        def closeness(i):
            return sum(difflib.SequenceMatcher(None, toks[i], toks[j], autojunk=False).ratio()
                       for j in range(len(takes)) if j != i)
        reference = max(range(len(takes)), key=lambda i: (closeness(i), len(toks[i])))
        lines = align.lines_from_words(takes[reference]["words"])
        if not lines:
            raise SystemExit("Whisper heard no words in any take. Try --lyrics or --language.")

    while True:
        ref_tokens, ref_line_of = align.flatten(lines)
        spans = []
        for t in takes:
            line_of, match = align.assign_words(ref_tokens, ref_line_of, t["words"])
            spans.append(align.line_spans(lines, ref_line_of, t["words"], line_of, match))
        dead = [i for i in range(len(lines)) if not any(s[i] and s[i]["available"] for s in spans)]
        if not dead or len(lines) == 1:
            break
        i = dead[0]
        j = i - 1 if i > 0 else i + 1
        a, b = (lines[j], lines[i]) if j < i else (lines[i], lines[j])
        lines[min(i, j)] = {"text": f"{a['text']} / {b['text']}", "tokens": a["tokens"] + b["tokens"]}
        del lines[max(i, j)]

    if not any(any(s and s["available"] for s in sp) for sp in spans):
        raise SystemExit("None of the takes matched the lyrics. Check the lyrics file or try without --lyrics.")

    if reference is None:
        reference = max(range(len(takes)),
                        key=lambda t: sum(s["match"] for s in spans[t] if s) / len(lines))

    cuts = [align.segment_cuts(spans[t], tk["env"], ENV_HOP, tk["info"]["duration"])
            for t, tk in enumerate(takes)]

    log("Scoring every line")
    report(0.96, "Scoring every line")
    metrics = [[None] * len(takes) for _ in lines]
    for i in range(len(lines)):
        for t, tk in enumerate(takes):
            s = spans[t][i]
            if not (s and s["available"]):
                continue
            metrics[i][t] = score.line_metrics(tk["y"], tk["midi_raw"], tk["midi_s"], tk["tune"],
                                               tk["sharp"], SHARP_FPS, s["start"], s["end"], s["match"])
        avail = [t for t in range(len(takes)) if metrics[i][t]]
        for t in avail:
            m = metrics[i][t]
            m["melody"] = None
            if len(avail) >= 3:
                d = [score.contour_distance(m["contour"], metrics[i][u]["contour"])
                     for u in avail if u != t]
                d = [x for x in d if x is not None]
                if len(d) >= 2:
                    m["melody"] = round(float(median(d)), 3)

    for t, tk in enumerate(takes):
        diffs = [metrics[i][t]["pitch"] - metrics[i][reference]["pitch"] for i in range(len(lines))
                 if metrics[i][t] and metrics[i][reference]
                 and metrics[i][t]["pitch"] is not None and metrics[i][reference]["pitch"] is not None]
        tk["key_offset"] = round(float(median(diffs)), 2) if diffs else 0.0
        levels = [metrics[i][t]["level"] for i in range(len(lines)) if metrics[i][t]]
        tk["level"] = float(median(levels)) if levels else -30.0
    ref_level = takes[reference]["level"]
    for tk in takes:
        tk["gain_db"] = round(max(-12.0, min(12.0, ref_level - tk["level"])), 2)

    segments = []

    def cell(t, a, b, extra=None):
        c = {"take": t, "start": a, "end": b}
        c.update(extra or {})
        return c

    intro = [None] * len(takes)
    for t, tk in enumerate(takes):
        if cuts[t][0] and cuts[t][0][0] > 0.3:
            intro[t] = cell(t, 0.0, cuts[t][0][0])
    if any(intro):
        segments.append({"kind": "intro", "text": "Before the singing", "cells": intro})

    for i, ln in enumerate(lines):
        best_sharp = max((metrics[i][t]["sharp_raw"] or 0) for t in range(len(takes)) if metrics[i][t]) \
            if any(metrics[i]) else None
        row = [None] * len(takes)
        for t in range(len(takes)):
            m = metrics[i][t]
            if not m:
                continue
            sc = score.combine(m, best_sharp)
            row[t] = cell(t, cuts[t][i][0], cuts[t][i][1], {
                "sung": [spans[t][i]["start"], spans[t][i]["end"]],
                "heard": spans[t][i]["heard"],
                "score": sc,
                "metrics": {k: m.get(k) for k in ("tune", "melody", "voice", "words", "sharp", "clip")},
            })
        segments.append({"kind": "line", "text": ln["text"], "cells": row})

    outro = [None] * len(takes)
    for t, tk in enumerate(takes):
        last = cuts[t][-1]
        if last and tk["info"]["duration"] - last[1] > 0.3:
            outro[t] = cell(t, last[1], round(tk["info"]["duration"], 3))
    if any(outro):
        segments.append({"kind": "outro", "text": "After the singing", "cells": outro})

    def switch_cost(u, t):
        return min(25.0, 4.0 + 10.0 * abs(takes[u]["key_offset"] - takes[t]["key_offset"]))

    emissions = [[(c["score"] if seg["kind"] == "line" else 0.0) if c else None for c in seg["cells"]]
                 for seg in segments]
    suggested = align.best_path(emissions, switch_cost)

    sig = hashlib.sha1(json.dumps([[(c["start"], c["end"]) if c else None for c in s["cells"]]
                                   for s in segments] + [t["file"] for t in takes]).encode()).hexdigest()[:16]
    project = {
        "version": 1,
        "name": name,
        "analysed_at": time.strftime("%Y-%m-%d %H:%M"),
        "model": model,
        "lyrics": bool(lyrics),
        "reference": reference,
        "signature": sig,
        "takes": [{
            "label": f"Take {t + 1}", "name": tk["name"], "file": tk["file"], "proxy": tk["proxy"],
            "gain_db": tk["gain_db"], "key_offset": tk["key_offset"], **tk["info"],
        } for t, tk in enumerate(takes)],
        "segments": segments,
        "suggested": suggested,
    }
    (project_dir / "project.json").write_text(json.dumps(project, indent=1))
    picks_file = project_dir / "picks.json"
    old = _json_load(picks_file)
    if not old or old.get("signature") != sig:
        picks_file.write_text(json.dumps({"signature": sig, "picks": suggested}))
    log(f"{len(lines)} lines across {len(takes)} takes")
    report(1.0, f"{len(lines)} lines across {len(takes)} takes")
    return project
