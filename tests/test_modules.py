import http.client
import json
import os
import threading

import numpy as np
import pytest

from takepicker import analyse, app, cli, media, render, score, server


# --- score.py ---

def test_to_midi_smooth_and_tuning_offset():
    # A4 = 440 Hz -> MIDI 69.0; +20 cents sharp -> 69.2
    f0 = np.full(20, 440.0 * (2 ** (0.2 / 12)), dtype=np.float32)
    prob = np.full(20, 0.9, dtype=np.float32)
    prob[0] = 0.2  # below threshold -> NaN
    midi = score.to_midi(f0, prob)
    assert np.isnan(midi[0])
    assert abs(midi[1] - 69.2) < 1e-3
    sm = score.smooth(midi)
    assert abs(score.tuning_offset(sm) - 0.2) < 1e-2


def test_lap_sharpness_ranks_sharp_above_flat():
    rng = np.random.default_rng(0)
    flat = np.full((3, 32, 32), 128, dtype=np.uint8)
    sharp = rng.integers(0, 255, size=(3, 32, 32), dtype=np.uint8)
    assert float(score.lap_sharpness(sharp).mean()) > float(score.lap_sharpness(flat).mean()) == 0.0


def test_line_metrics_and_combine_penalise_clipping():
    sr = score.SR
    t = np.arange(sr * 2) / sr
    y = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    n_frames = int(2.0 / score.FRAME_T) + 1
    midi = np.full(n_frames, 69.0)
    sharp = np.full(6, 100.0)

    clean = score.line_metrics(y, midi, midi, 0.0, sharp, 2.0, 0.1, 1.9, 1.0)
    assert clean["tune"] == 0.0
    assert clean["voice"] == 1.0
    assert clean["clip"] == 0.0
    clean_score = score.combine(clean, best_sharp=100.0)
    assert clean_score == 100

    clipped_y = np.clip(y * 10.0, -1.0, 1.0)
    clipped = score.line_metrics(clipped_y, midi, midi, 0.0, sharp, 2.0, 0.1, 1.9, 1.0)
    assert clipped["clip"] > 0.01
    assert score.combine(clipped, best_sharp=100.0) < clean_score


# --- media.py ---

def test_even_and_nearest_fps():
    assert media.even(1) == 2
    assert media.even(641) == 640
    assert media.nearest_fps(29.97) == "30000/1001"
    assert media.nearest_fps(23.98) == "24000/1001"
    assert media.nearest_fps(60.0) == "60"


def test_probe_handles_rotation_tag_and_zero_avg_fps(monkeypatch, tmp_path):
    payload = {
        "streams": [
            {
                "codec_type": "video",
                "width": 1920,
                "height": 1080,
                "tags": {"rotate": "-90.0"},
                "avg_frame_rate": "0/0",
                "r_frame_rate": "25/1",
                "color_transfer": "arib-std-b67",
                "color_primaries": "bt2020",
                "color_space": "bt2020nc",
                "codec_name": "hevc",
            },
            {"codec_type": "audio"},
        ],
        "format": {"duration": "12.5"},
    }
    monkeypatch.setattr(media, "run", lambda cmd: json.dumps(payload))
    info = media.probe(tmp_path / "take.mov")
    assert (info["width"], info["height"]) == (1080, 1920)
    assert info["fps"] == "25"
    assert info["hdr"] is True
    assert info["duration"] == 12.5


# --- cli.py & render.py ---

def test_safe_name_strips_path_separators_and_leading_dots():
    assert cli._safe_name("Song 1/2: final") == "Song 1 2 final"
    assert cli._safe_name("..hidden") == "hidden"
    assert cli._safe_name("///") == "Takes"


def test_render_cleans_up_temp_dir_on_failure(monkeypatch, tmp_path):
    proj = {
        "name": "Demo",
        "reference": 0,
        "takes": [{"file": str(tmp_path / "t1.mp4"), "width": 640, "height": 360,
                   "fps": "30", "hdr": False, "gain_db": 0.0}],
        "segments": [{"kind": "line", "cells": [{"start": 0.0, "end": 1.0}]}],
    }

    def boom(cmd):
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(render, "run", boom)
    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        render.render(tmp_path, proj, [0])
    assert not (tmp_path / "render-tmp").exists()


def test_render_goes_to_the_chosen_path_or_the_project_folder(monkeypatch, tmp_path):
    proj = {
        "name": "Demo: take/2",
        "reference": 0,
        "takes": [{"file": str(tmp_path / "t1.mp4"), "width": 640, "height": 360,
                   "fps": "30", "hdr": False, "gain_db": 0.0}],
        "segments": [{"kind": "line", "cells": [{"start": 0.0, "end": 1.0}]}],
    }
    monkeypatch.setattr(render, "run", lambda cmd: open(cmd[-1], "wb").write(b"mp4"))
    monkeypatch.setattr(render, "read_audio", lambda p, s, n, g: np.zeros((n, 2), np.float32))

    chosen = tmp_path / "elsewhere" / "Mine.mp4"
    chosen.parent.mkdir()
    chosen.write_bytes(b"old")   # the Save dialog has already confirmed replacing it
    assert render.render(tmp_path, proj, [0], out=chosen) == chosen
    assert chosen.read_bytes() == b"mp4" and not (tmp_path / "render-tmp").exists()

    default = render.render(tmp_path, proj, [0])
    assert default.parent == tmp_path and default.name.startswith("Demo take 2 comp ")
    assert render.default_name(proj) in (default.name, default.name[:-6] + ".mp4")


# --- analyse.py ---

def test_collect_videos_natural_order_and_dedup(tmp_path):
    for name in ("take10.mp4", "take2.mp4", ".hidden.mp4", "notes.txt"):
        (tmp_path / name).write_bytes(b"x")
    found = analyse.collect_videos([str(tmp_path), str(tmp_path / "take2.mp4")])
    assert [p.name for p in found] == ["take2.mp4", "take10.mp4"]


def test_analyse_skips_no_audio_and_strips_section_tags_from_prompt(monkeypatch, tmp_path):
    t1 = tmp_path / "t1.mp4"
    t2 = tmp_path / "t2.mp4"
    silent = tmp_path / "silent.mp4"
    for p in (t1, t2, silent):
        p.write_bytes(b"video")

    def fake_probe(p):
        if p.name == "silent.mp4":
            raise ValueError("silent.mp4 needs both a video and an audio track")
        return {"duration": 4.0, "width": 640, "height": 360, "fps": "30", "hdr": False,
                "color_transfer": "", "color_primaries": "", "color_space": "", "vcodec": "h264"}

    prompts_seen = []

    def fake_transcribe(y, model, language, prompt, log=print):
        prompts_seen.append(prompt)
        return [
            {"w": "hello", "start": 0.5, "end": 0.9, "p": 0.9, "seg": 0},
            {"w": "world", "start": 1.0, "end": 1.4, "p": 0.9, "seg": 0},
        ], "en"

    monkeypatch.setattr(media, "probe", fake_probe)
    monkeypatch.setattr(media, "make_proxy", lambda src, dst, info: dst.write_bytes(b"mp4"))
    monkeypatch.setattr(media, "load_audio", lambda p, sr: np.ones(sr * 4, dtype=np.float32) * 0.2)
    monkeypatch.setattr(media, "gray_frames", lambda p, w, h, fps: np.full((8, 16, 16), 100, dtype=np.uint8))
    monkeypatch.setattr(score, "pitch_track",
                        lambda y: (np.full(200, 440.0, dtype=np.float32), np.full(200, 0.9, dtype=np.float32)))
    monkeypatch.setattr(analyse, "transcribe", fake_transcribe)

    proj_dir = tmp_path / "proj"
    fracs = []
    proj = analyse.analyse([t1, silent, t2], proj_dir, "Test",
                           "[Verse 1]\nHello world\n", "org/custom-model", "en", log=lambda *a: None,
                           progress=lambda f, m: fracs.append(f))
    assert len(proj["takes"]) == 2
    assert prompts_seen == ["Hello world", "Hello world"]
    assert any(p.name.endswith(".json") for p in (proj_dir / "cache").iterdir())
    # Progress only moves forward, stays in range and finishes at 1, skipped take included.
    assert fracs and fracs == sorted(fracs) and 0 <= fracs[0] and fracs[-1] == 1.0


def test_analyse_errors_when_no_take_matches_lyrics(monkeypatch, tmp_path):
    t1, t2 = tmp_path / "t1.mp4", tmp_path / "t2.mp4"
    t1.write_bytes(b"a")
    t2.write_bytes(b"b")

    monkeypatch.setattr(media, "probe", lambda p: {
        "duration": 4.0, "width": 640, "height": 360, "fps": "30", "hdr": False,
        "color_transfer": "", "color_primaries": "", "color_space": "", "vcodec": "h264",
    })
    monkeypatch.setattr(media, "make_proxy", lambda src, dst, info: dst.write_bytes(b"mp4"))
    monkeypatch.setattr(media, "load_audio", lambda p, sr: np.ones(sr * 4, dtype=np.float32) * 0.2)
    monkeypatch.setattr(media, "gray_frames", lambda p, w, h, fps: np.full((8, 16, 16), 100, dtype=np.uint8))
    monkeypatch.setattr(score, "pitch_track",
                        lambda y: (np.full(200, 440.0, dtype=np.float32), np.full(200, 0.9, dtype=np.float32)))
    monkeypatch.setattr(analyse, "transcribe",
                        lambda y, m, l, pr, log=print: ([{"w": "banana", "start": 0.5, "end": 1.0, "p": 0.9, "seg": 0}], "en"))

    with pytest.raises(SystemExit, match="None of the takes matched the lyrics"):
        analyse.analyse([t1, t2], tmp_path / "proj", "Test", "totally different words\nanother line\n",
                        "small", "en", log=lambda *a: None)


# --- server.py ---

def _make_project(tmp_path):
    (tmp_path / "proxies").mkdir()
    (tmp_path / "cache").mkdir()
    (tmp_path / "proxies" / "a.mp4").write_bytes(b"0123456789")
    (tmp_path / "cache" / "secret.json").write_text('{"secret": 1}')
    proj = {
        "name": "Demo",
        "signature": "abc123",
        "reference": 0,
        "takes": [{"label": "Take 1", "name": "t1.mp4", "proxy": "proxies/a.mp4",
                   "width": 640, "height": 360, "gain_db": 0.0, "key_offset": 0.0}],
        "segments": [{"kind": "line", "text": "hello", "cells": [{"take": 0, "start": 0.0, "end": 1.0}]}],
        "suggested": [0],
    }
    (tmp_path / "project.json").write_text(json.dumps(proj))
    (tmp_path / "picks.json").write_text(json.dumps({"signature": "abc123", "picks": [0]}))


@pytest.fixture
def live_httpd(tmp_path):
    _make_project(tmp_path)
    httpd, url = server.start(tmp_path, 0)
    assert url == f"http://127.0.0.1:{httpd.server_address[1]}/"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def live_server(live_httpd):
    return live_httpd.server_address[1], live_httpd.state.dir


def _req(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    hdrs = dict(headers or {})
    if body is not None and "Content-Length" not in hdrs:
        hdrs["Content-Length"] = str(len(body))
    conn.request(method, path, body=body, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    status = resp.status
    resp_headers = dict(resp.getheaders())
    conn.close()
    return status, resp_headers, data


def test_server_security_guards(live_server):
    port, _ = live_server
    # Bad Host rejected
    st, _, _ = _req(port, "GET", "/api/project", headers={"Host": "evil.example:8765"})
    assert st == 403
    # POST without X-Take-Picker rejected
    st, _, _ = _req(port, "POST", "/api/picks", body=b'{"picks":[0]}')
    assert st == 403
    # Non-mp4 and traversal blocked on /media/
    for bad in ("/media/project.json", "/media/cache/secret.json", "/media/../project.json"):
        st, _, _ = _req(port, "GET", bad)
        assert st == 404, bad


def test_server_picks_validation_and_range_requests(live_server):
    port, proj_dir = live_server
    hdr = {"X-Take-Picker": "1"}

    # Malformed JSON -> 400
    st, _, _ = _req(port, "POST", "/api/picks", body=b"{not-json", headers=hdr)
    assert st == 400
    # Boolean pick rejected (bool is a subclass of int in Python)
    st, _, _ = _req(port, "POST", "/api/picks", body=b'{"picks":[false]}', headers=hdr)
    assert st == 400
    # Out-of-range take rejected
    st, _, _ = _req(port, "POST", "/api/picks", body=b'{"picks":[2]}', headers=hdr)
    assert st == 400
    # Valid pick saved
    st, _, data = _req(port, "POST", "/api/picks", body=b'{"picks":[0]}', headers=hdr)
    assert st == 200 and json.loads(data)["ok"] is True
    assert json.loads((proj_dir / "picks.json").read_text())["picks"] == [0]

    # HTTP Range 206 and 416 on proxy mp4
    st, resp_hdrs, data = _req(port, "GET", "/media/proxies/a.mp4", headers={"Range": "bytes=2-5"})
    assert st == 206 and data == b"2345"
    assert resp_hdrs["Content-Range"] == "bytes 2-5/10"
    st, _, _ = _req(port, "GET", "/media/proxies/a.mp4", headers={"Range": "bytes=50-60"})
    assert st == 416


def test_open_and_reveal_only_touch_the_rendered_output(live_httpd, monkeypatch):
    port, state = live_httpd.server_address[1], live_httpd.state
    opened, revealed = [], []
    monkeypatch.setattr(server, "open_file", opened.append)
    monkeypatch.setattr(server, "reveal", revealed.append)
    hdr = {"X-Take-Picker": "1"}

    st, _, _ = _req(port, "POST", "/api/open", body=b"{}")   # no header
    assert st == 403
    st, _, _ = _req(port, "POST", "/api/open", body=b"{}", headers=hdr)   # nothing rendered yet
    assert st == 200 and opened == []

    out = state.dir.parent / "saved elsewhere.mp4"   # anywhere the Save dialog put it
    out.write_bytes(b"mp4")
    state.status = {"state": "done", "output": out.name, "path": str(out)}
    _req(port, "POST", "/api/open", body=b"{}", headers=hdr)
    _req(port, "POST", "/api/reveal", body=b"{}", headers=hdr)
    assert opened == [out] and revealed == [out]


def test_render_output_path_rules(tmp_path):
    assert server.output_path(None) is None
    ok = tmp_path / "comp.mp4"
    assert server.output_path(str(ok)) == ok
    for bad in ("", 7, "relative.mp4", str(tmp_path / "comp.mov"), str(tmp_path / "missing" / "c.mp4")):
        with pytest.raises(ValueError):
            server.output_path(bad)


def test_render_request_passes_the_chosen_path(live_httpd, monkeypatch, tmp_path):
    port = live_httpd.server_address[1]
    seen = []
    monkeypatch.setattr(live_httpd.state, "start_render", lambda out=None: seen.append(out) or True)
    hdr = {"X-Take-Picker": "1"}
    out = tmp_path / "chosen.mp4"
    st, _, _ = _req(port, "POST", "/api/render", body=json.dumps({"out": str(out)}).encode(), headers=hdr)
    assert st == 200 and seen == [out]
    st, _, _ = _req(port, "POST", "/api/render", body=b'{"out": "/nowhere/x.mp4"}', headers=hdr)
    assert st == 400 and seen == [out]


def test_second_render_while_one_runs_says_why(live_server, monkeypatch):
    port, _ = live_server
    hdr = {"X-Take-Picker": "1"}
    release = threading.Event()

    def slow_render(*args, **kwargs):
        release.wait(5)
        raise RuntimeError("stopped by the test")

    monkeypatch.setattr(server.render, "render", slow_render)
    try:
        st, _, _ = _req(port, "POST", "/api/render", body=b"{}", headers=hdr)
        assert st == 200
        st, _, data = _req(port, "POST", "/api/render", body=b"{}", headers=hdr)
        assert st == 409
        assert json.loads(data) == {"ok": False, "error": "A render is already running"}
    finally:
        release.set()


# --- app.py (the parts that need no window) ---

def test_recent_projects_newest_first_and_skips_broken(tmp_path):
    assert app.recent_projects(tmp_path / "missing") == []
    for i, name in enumerate(["Old", "New"]):
        d = tmp_path / name
        d.mkdir()
        (d / "project.json").write_text(json.dumps({
            "name": name, "takes": [{}, {}],
            "segments": [{"kind": "intro"}, {"kind": "line"}, {"kind": "line"}]}))
        os.utime(d / "project.json", (1000 + i, 1000 + i))
    (tmp_path / "Broken").mkdir()
    (tmp_path / "Broken" / "project.json").write_text("{not json")
    got = app.recent_projects(tmp_path)
    assert [p["name"] for p in got] == ["New", "Old"]
    assert got[0]["takes"] == 2 and got[0]["lines"] == 2


def test_describe_folder(tmp_path):
    (tmp_path / "b.mov").write_bytes(b"x")
    (tmp_path / "a.mp4").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("x")
    d = app.describe_folder(str(tmp_path))
    assert d["videos"] == ["a.mp4", "b.mov"] and not d["project"] and "error" not in d

    one = tmp_path / "one"
    one.mkdir()
    (one / "a.mp4").write_bytes(b"x")
    assert "at least two" in app.describe_folder(str(one))["error"]

    (tmp_path / "project.json").write_text("{}")
    assert app.describe_folder(str(tmp_path))["project"] is True
    assert "error" in app.describe_folder(str(tmp_path / "a.mp4"))
