# take-picker

A local command-line tool that takes several videos of the same song, lines up each sung line across the takes, scores every line of every take, lets you pick the best one per line in a browser page, and renders one video from the picks. A Glorious Works tool, listed in Works at https://glorious.works/works/take-picker/. What matters most: cuts land in breaths, nothing is lost or doubled at a join, nothing in the output is generated, and the picker is quick and pleasant to use.

**Stack:** Python 3.13 (venv in `.venv`), faster-whisper `large-v3-turbo` for word timings (Apple GPU via ctranslate2's experimental `mps` device, about twice the CPU's speed on the M2; it intermittently raises `IndexError: vector` inside `generate()`, not tied to the audio, and a process that has hit it keeps failing, so after one failure the run stays on CPU int8; unreported upstream as of 29 Nov 2026), librosa pYIN for pitch, numpy for sharpness and audio joins, Homebrew ffmpeg 9 for all media work. The picker is one static HTML page served by a stdlib `http.server` on 127.0.0.1.

## Key files
- `takepicker/cli.py`: entry point (`take-picker`), argument handling, analyse then serve or render.
- `takepicker/analyse.py`: per-take caching (preview copy, transcript, pitch, sharpness), line building, alignment, scoring, suggested comp; writes `project.json` and `picks.json`.
- `takepicker/align.py`: pure logic (lyric lines, word-to-line matching, cut points at the quietest moment of each gap, the switch-penalised best path). Unit-tested.
- `takepicker/score.py`: per-line measurements and the 0-100 score; weights in `WEIGHTS`.
- `takepicker/render.py`: frame-snapped pieces from the originals, equal-power 60 ms audio crossfades in numpy, concat and mux.
- `takepicker/server.py` and `takepicker/static/index.html`: the picker (range-request video serving, picks autosave, render with progress). `server.start()` binds without serving, for the app.
- `takepicker/app.py` and `takepicker/static/start.html`: the Mac app (`take-picker-app`, optional `[app]` extra, pywebview). A start page to choose or drop the takes, add lyrics and reopen recent projects; it runs the analysis with progress (and the first-run model download, `transcribe.ensure_model`), then loads the same picker page from `server.start()` in the window. `index.html` changes only when `window.pywebview` exists: a Projects button, and Watch opens the video in the default player via `/api/open`. `app.py` imports `webview` only inside functions, so CI (no extra) can import and test it.
- `scripts/make-test-takes.sh`: three synthetic text-to-speech takes plus `lyrics.txt` for an end-to-end run.
- `packaging/`: the self-contained `Take Picker.app` and DMG. `build-app.sh` runs it all; `build-ffmpeg.sh` builds a static ffmpeg and ffprobe; `pyav_sources.py` pins PyAV and gathers its libraries' sources and licences; `take-picker.spec` is the PyInstaller spec; `launch.py` its entry point; `icon.svg` the icon source; `SOURCES.txt` the GPL and LGPL source note that ships in the app.

## Conventions and gotchas
- Projects live outside the repo, in `~/Movies/Take Picker/<name>/` (override with `--home`). Each holds `project.json`, `picks.json`, `proxies/`, `cache/` and the rendered `<name> comp <timestamp>.mp4`.
- Caches are keyed on file path, size and mtime (plus model, language and lyrics for transcripts), so re-running on the same folder is fast and keeps picks if the analysis comes out the same.
- Do not install OpenCV into the venv: its bundled libavdevice clashes with PyAV's (used by faster-whisper) and macOS warns of crashes. Sharpness is a numpy Laplacian for that reason; there is no face detection.
- Homebrew's plain `ffmpeg` has no `zscale` or `libplacebo`, so there is no HDR tone-mapping. HDR (HLG/PQ) sources render as 10-bit HEVC with the reference take's colour tags, set with a `setparams` filter because `hevc_videotoolbox` ignores `-color_*` output options; preview copies are 8-bit H.264 and look a little flat. That encoder is macOS-only, so an HDR render elsewhere fails (untested; SDR uses libx264).
- Made and tested on macOS with Apple Silicon only. Browser, file-reveal and GPU choices are guarded by platform so other systems should work, but none has been tried.
- Timing comes from the reference take (most like the others, or best-matching the lyrics): its frame rate and size set the output, capped at 1920 on the long side.
- The POST endpoints need the `X-Take-Picker: 1` header and a 127.0.0.1/localhost Host header, so other web pages cannot drive the picker.
- `.env.example` exists for the convention only: the tool reads no environment variables.
- **This is a public Glorious Works repo.** Commits are authored as `Glorious Works <hello@glorious.works>`, set in this repo's git config; keep it. Merge PRs locally (`git merge --ff-only` on `main`, then push), never with GitHub's merge button or `gh pr merge`, which author the commit as whoever merges, and never enable auto-merge. `main` has a ruleset: the `check` job must pass on a commit before it can reach `main`, and force-pushes and deletion are blocked. Work on a branch, open a PR so CI runs, then fast-forward `main` to it locally and push. Nothing personal goes in code, docs, fixtures or history: no real people's names beyond the maintainer's, no real recordings, no song lyrics (the test takes are synthetic and their lyrics were written for them).
- The README ends "Made with AI: colophon", and the site's colophon names Take Picker in its disclosure. Keep both.

## Packaging the Mac app
- **Ad-hoc signed, never notarised.** Decided 5 Dec 2026: no Apple Developer Program. The README tells people how to get past Gatekeeper (Privacy & Security → Open Anyway); don't add Developer ID signing, hardened-runtime entitlements or notarisation unless that decision changes.
- **Build from the python.org Python** (`/Library/Frameworks/Python.framework/Versions/3.13`), not Homebrew's, whose binaries only run on the macOS they were built for. `build-app.sh` makes a fresh `build/app-venv` from it every time.
- **macOS 14 is the floor**, set by the newest wheels (numpy, scipy and av are tagged `macosx_14_0_arm64`). ffmpeg is built with the same deployment target. arm64 only.
- **ffmpeg is built, not copied.** Homebrew's ffmpeg links some 40 Homebrew dylibs. `build-ffmpeg.sh` builds static `ffmpeg`/`ffprobe` from FFmpeg 9.1 (sha256 pinned, matching Homebrew's) and x264 (pinned commit) with `--disable-autodetect`, then checks every encoder, filter and demuxer Take Picker uses, and that `otool -L` shows only macOS libraries. It compiles in a temporary folder because both build systems break on the space in "Coding 2026". When you change what Take Picker asks of ffmpeg, add it to those checks. Bumping FFmpeg or x264: update the pins there and in `SOURCES.txt`.
- **GPL and LGPL:** `Contents/Resources/licences` has two folders, each with a copy of `SOURCES.txt`. `ffmpeg/` covers the static ffmpeg and ffprobe: the FFmpeg and x264 licences and the build configuration. `PyAV/` covers the libraries the PyAV wheel brings in `av/.dylibs`: FFmpeg 9.0.2 (LGPL v3 or later, as pyav-ffmpeg configures it), x264 and x265 (GPL), LAME (LGPL 2.1, inside libavcodec), the BSD-style dav1d, opus, SVT-AV1, libvpx, libwebp and libvmaf, and PyAV itself. Every GitHub release with a DMG must also attach the exact source archives: `build/ffmpeg/sources/*`, and `build/pyav-sources/*` (`ffmpeg-9.0.2.tar.xz`, `x265_4.3.tar.gz`, `bwlame-3.101.0.tar.gz`, `pyav-ffmpeg-9.0.2-1.tar.gz`; PyAV's x264 is the static one's commit). `build-app.sh` fills both folders.
- **PyAV is pinned for its licences.** `packaging/pyav_sources.py`, run by `build-app.sh`, fails the build unless the installed PyAV, the pyav-ffmpeg release in PyAV's `scripts/ffmpeg-latest.json` at that version's tag, its own pins and `SOURCES.txt` all agree. It downloads the pinned archives, checks each sha256 (and that pyav-ffmpeg's `scripts/pkg.py` lists it), and copies the licence texts out of them into `build/pyav-licences` without unpacking anything else; the permissive archives it only reads go in `build/pyav-archives`. The texts are not committed because they name their authors. For a new PyAV: its `scripts/ffmpeg-latest.json` at tag `v<version>` names the pyav-ffmpeg release; that release's `scripts/pkg.py` has each library's source URL and sha256 (GitHub tag archives of renamed repositories, like LAME's lamer to bwlame, get a new checksum), `scripts/build-ffmpeg.py` the FFmpeg configuration (`--enable-version3` is what makes it LGPL v3) and `patches/` the changes, applied by package name. Then check what the macOS arm64 wheel really links with `otool -L av/.dylibs/*`: pyav-ffmpeg builds more than it ships (libpng 1.6.58 is built but nothing links it, so it has no licence here), and look in each new library for bundled third-party code with its own licence (SVT-AV1's `third_party`, libvmaf's libsvm). Update `PYAV`, `PYAV_FFMPEG` and `ARCHIVES` in `pyav_sources.py`, `SOURCES.txt`, and the file list above.
- **In the bundle**, `app.main()` puts `sys._MEIPASS/bin` (the bundled ffmpeg) first on `PATH`, so `media.py` and `render.py` need no changes, and sets `NUMBA_CACHE_DIR` under `~/Library/Caches/Take Picker`, because librosa caches compiled numba code beside its own (read-only) source.
- **Excluded from the bundle:** `onnxruntime` (only for faster-whisper's voice-activity filter, unused) and `matplotlib` (only for `librosa.display`). If either is ever imported for real, take it out of `excludes` in the spec.
- The Whisper model is not bundled: the start page downloads it on the first run, into the shared Hugging Face cache.

## Verify
Run these before committing; CI (`.github/workflows/ci.yml`, job `check`, on Ubuntu) runs the same tests plus an installed-package check, and they must pass on `main`.
```bash
.venv/bin/python -m pytest -q
```
End to end, on synthetic takes (needs ffmpeg; the first run downloads the Whisper model, about 1.6 GB):
```bash
scripts/make-test-takes.sh /tmp/tp-takes
.venv/bin/take-picker /tmp/tp-takes --home /tmp/tp-projects --render
```
The Mac app, from the venv (it keeps projects in `~/Movies/Take Picker/`, like the command):
```bash
.venv/bin/pip install -e '.[app]'
.venv/bin/take-picker-app
```

## Session sync (local and cloud)
Work on this repo happens both on Stephan's laptop and in Claude Code cloud sessions, and each side only sees what is pushed to GitHub. Cloud sessions start from the default branch, so unmerged PR branches and unpushed local commits are invisible to them.
- **At the start of a session:** run `git fetch`, then check whether the current branch is behind or ahead of its remote, whether the working tree has uncommitted changes, and whether there are open PRs (`gh pr list`) from other sessions. Report anything out of line before changing code. (Local sessions get this from a SessionStart hook; cloud sessions must do it themselves.)
- **Before ending a session:** commit and push the work, or open a PR, so the other side can see it. If anything is left uncommitted or unpushed, say so.
