import numpy as np

from takepicker import align, render, transcribe


def words(spec):
    """spec: list of (word, start, end)."""
    return [{"w": w, "start": s, "end": e} for w, s, e in spec]


def test_norm_strips_punctuation_and_apostrophes():
    assert align.norm("Don't,") == "dont"
    assert align.norm("’Cause") == "cause"
    assert align.norm("...") == ""


def test_lyrics_skip_labels_and_blank_lines():
    lines = align.lines_from_lyrics("[Verse 1]\nHello there\n\n(ooh)\nGood night, moon\n")
    assert [l["tokens"] for l in lines] == [["hello", "there"], ["good", "night", "moon"]]


def test_lines_split_at_breaths_and_merge_fragments():
    w = words([("twinkle", 0.0, 0.4), ("twinkle", 0.45, 0.9), ("little", 0.95, 1.3), ("star", 1.35, 2.0),
               ("how", 2.6, 2.9), ("I", 2.95, 3.1), ("wonder", 3.15, 3.6), ("what", 3.65, 3.9),
               ("you", 3.95, 4.1), ("are", 4.15, 4.8), ("oh", 6.0, 6.2)])
    lines = align.lines_from_words(w)
    assert [l["tokens"][0] for l in lines] == ["twinkle", "how"]
    assert lines[-1]["tokens"][-1] == "oh"   # lone fragment merged, not lost


def test_capitalised_word_starts_a_line_even_without_a_gap():
    w = words([("the", 0.0, 0.5), ("morning", 0.5, 1.0), ("light", 1.0, 1.4), ("hill", 1.4, 1.9),
               ("The", 1.9, 2.4), ("kettle", 2.4, 2.9), ("sings", 2.9, 3.6)])
    assert [l["tokens"][0] for l in align.lines_from_words(w)] == ["the", "the"]


def test_i_contractions_do_not_split_a_line_midway():
    w = words([("and", 0.0, 0.4), ("now", 0.4, 0.9), ("you", 0.9, 1.3), ("know", 1.3, 1.7),
               ("I'm", 1.72, 2.0), ("never", 2.02, 2.4), ("going", 2.42, 2.8), ("back", 2.82, 3.2)])
    assert len(align.lines_from_words(w)) == 1


def test_long_interruption_mid_line_is_not_absorbed():
    lines = align.lines_from_lyrics("hello world today")
    tokens, line_of = align.flatten(lines)
    take = words([("hello", 0.0, 0.4), ("wait", 5.0, 5.4), ("sorry", 5.5, 5.9), ("world", 10.0, 10.4),
                  ("today", 10.5, 10.9)])
    lo, _ = align.assign_words(tokens, line_of, take)
    assert lo == [0, None, None, 0, 0]


def test_refine_words_trims_leading_silence_into_a_visible_gap():
    sr = 16000
    y = np.concatenate([np.ones(sr) * .5, np.zeros(sr // 2), np.ones(sr) * .5]).astype(np.float32)
    env = align.rms_envelope(y, sr)
    w = words([("hill", 0.2, 1.0), ("The", 1.0, 2.2)])   # Whisper glued the silence onto "The"
    r = align.refine_words(w, env, 0.01)
    assert r[1]["start"] >= 1.45 and r[0]["end"] <= 1.05


def test_assign_and_spans_tolerate_misheard_words():
    lines = align.lines_from_lyrics("twinkle twinkle little star\nhow I wonder what you are")
    tokens, line_of = align.flatten(lines)
    take = words([("twinkle", 1.0, 1.4), ("tinkle", 1.45, 1.9), ("little", 1.95, 2.3), ("star", 2.35, 3.0),
                  ("how", 3.6, 3.9), ("eye", 3.95, 4.1), ("wander", 4.15, 4.6), ("what", 4.65, 4.9),
                  ("you", 4.95, 5.1), ("are", 5.15, 5.8), ("thanks", 12.0, 12.5)])
    lo, match = align.assign_words(tokens, line_of, take)
    spans = align.line_spans(lines, line_of, take, lo, match)
    assert spans[0]["start"] == 1.0 and spans[0]["end"] == 3.0
    assert spans[0]["match"] == 0.75 and spans[0]["available"]
    assert spans[1]["start"] == 3.6 and spans[1]["end"] == 5.8   # the stray "thanks" is dropped


def test_missing_line_is_unavailable():
    lines = align.lines_from_lyrics("one two three\nfour five six")
    tokens, line_of = align.flatten(lines)
    take = words([("one", 0, .3), ("two", .4, .6), ("three", .7, 1.0)])
    lo, match = align.assign_words(tokens, line_of, take)
    spans = align.line_spans(lines, line_of, take, lo, match)
    assert spans[0]["available"] and spans[1] is None


def test_shared_cut_lands_in_the_gap_and_is_reused():
    sr = 16000
    y = np.concatenate([np.ones(sr) * .5, np.zeros(sr // 2), np.ones(sr) * .5]).astype(np.float32)
    env = align.rms_envelope(y, sr)
    spans = [{"start": 0.1, "end": 0.9, "available": True}, {"start": 1.6, "end": 2.4, "available": True}]
    cuts = align.segment_cuts(spans, env, 0.01, 2.5)
    assert cuts[0][1] == cuts[1][0]
    assert 1.0 <= cuts[0][1] <= 1.5


def test_best_path_avoids_needless_switches():
    em = [[50, 52], [80, 30], [60, 61]]
    assert align.best_path(em, lambda u, t: 5) == [0, 0, 0]
    assert align.best_path(em, lambda u, t: 0) == [1, 0, 1]
    assert align.best_path([[None, 10], [None, None], [3, None]], lambda u, t: 5) == [1, None, 0]


def test_plan_merges_back_to_back_pieces_of_one_take():
    proj = {"segments": [
        {"cells": [{"start": 0, "end": 1}, {"start": 0, "end": 1.2}]},
        {"cells": [{"start": 1, "end": 2}, {"start": 1.2, "end": 2.5}]},
        {"cells": [{"start": 2, "end": 3}, None]},
    ]}
    assert render.plan(proj, [0, 0, 0]) == [{"take": 0, "start": 0, "end": 3}]
    assert len(render.plan(proj, [0, 1, 0])) == 3
    assert render.plan(proj, [None, 1, 0])[0] == {"take": 1, "start": 1.2, "end": 2.5}


def test_join_audio_keeps_total_length():
    xf = 2880
    pieces = [np.full((10000 + xf, 2), .5, np.float32), np.full((8000 + xf, 2), .5, np.float32),
              np.full((5000, 2), .5, np.float32)]
    out = render.join_audio(pieces, xf)
    assert len(out) == 23000
    assert np.all(out[2000:-2000] >= 0.49)   # no dip at either join


def test_gpu_failure_falls_back_to_cpu_for_the_rest_of_the_run(monkeypatch):
    tried = []

    def fake_run(model, audio, language, prompt):
        tried.append(model)
        if model == "mps":
            raise IndexError("vector")
        return [{"w": "hi", "start": 0, "end": 1}], "en"

    monkeypatch.setattr(transcribe, "_model", lambda name, device: device)
    monkeypatch.setattr(transcribe, "_run", fake_run)
    monkeypatch.setattr(transcribe, "_gpu_ok", True)
    assert transcribe.transcribe(None, "m")[1] == "en"
    assert transcribe.transcribe(None, "m")[1] == "en"
    assert tried == ["mps", "cpu", "cpu"]
