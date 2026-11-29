"""Whisper transcription with word timings (faster-whisper; Apple GPU, CPU as fallback)."""
from __future__ import annotations

import logging
import os
import platform

import numpy as np

_models: dict = {}


def _model(name: str, device: str):
    from faster_whisper import WhisperModel

    key = (name, device)
    if key not in _models:
        if device == "mps":
            _models[key] = WhisperModel(name, device="mps", compute_type="float16")
        else:
            _models[key] = WhisperModel(name, device="cpu", compute_type="int8",
                                        cpu_threads=os.cpu_count() or 4)
    return _models[key]


def _run(model, audio, language, prompt) -> tuple[list[dict], str]:
    segments, info = model.transcribe(
        audio,
        language=language,
        word_timestamps=True,
        initial_prompt=prompt,
        condition_on_previous_text=False,   # stops runaway repeats over music
        hallucination_silence_threshold=2.0,
        beam_size=5,
    )
    words = []
    for n, seg in enumerate(segments):
        for w in seg.words or []:
            words.append({"w": w.word.strip(), "start": round(w.start, 3),
                          "end": round(w.end, 3), "p": round(w.probability, 3), "seg": n})
    return words, info.language


_gpu_ok = platform.system() == "Darwin" and platform.machine() == "arm64"   # Apple Silicon only


def transcribe(audio: np.ndarray, model_name: str, language: str | None = None,
               prompt: str | None = None) -> tuple[list[dict], str]:
    # The Apple GPU backend (ctranslate2 4.9, experimental) is about twice as fast on an M2
    # with the same words, but it intermittently raises "IndexError: vector" inside
    # generate(). Investigated 29 Nov 2026: the same take and settings failed twice and then
    # passed five times, so it is not tied to the audio, and once it fails the next call in
    # the same process fails too. Hence: after one failure the rest of the run uses the CPU.
    global _gpu_ok
    import ctranslate2
    ctranslate2.set_log_level(logging.ERROR)   # hides its "try the MPS backend" tip on CPU
    if _gpu_ok:
        try:
            return _run(_model(model_name, "mps"), audio, language, prompt)
        except Exception as e:  # noqa: BLE001 - any GPU failure falls back to the CPU
            _gpu_ok = False
            _models.pop((model_name, "mps"), None)
            print(f"    GPU transcription failed ({type(e).__name__}: {e}); "
                  "using the CPU for the rest of this run", flush=True)
    return _run(_model(model_name, "cpu"), audio, language, prompt)
