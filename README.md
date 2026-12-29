# Take Picker

A tool from [Glorious Works](https://glorious.works) for home music videos and family karaoke: give it several videos of the same song, sung more than once, and it makes one video from the best version of each line. It lines the takes up line by line, scores every line of every take, and lets you pick in a page in your browser. Then it cuts the picks together from the original files.

- Whisper listens for the words, so each line is found in every take even when the takes start at different points or run at different speeds.
- Each line of each take gets a score out of 100, and a suggested comp is picked for you. It avoids switching takes for a tiny gain, and avoids joining takes sung in different keys.
- You click a score to hear that take of that line, press Enter to hear the whole comp, and swap anything you disagree with.
- Cuts land in the breaths between lines, with a short audio crossfade at each join, and the takes are evened out in volume. Phone video shot sideways is turned upright, and iPhone HDR stays HDR.
- Everything runs on your own computer. The only thing it fetches is the Whisper model, once, on the first run.

It makes nothing up: every sound and frame in the result comes from your own takes. Its page in Try, [glorious.works/try/take-picker](https://glorious.works/try/take-picker/), says what it is for and where it goes wrong.

## Install

### The Mac app

For a Mac with Apple Silicon and macOS 14 (Sonoma) or later. Download [Take.Picker.0.1.0.dmg](https://github.com/glorious-works/take-picker/releases/download/v0.1.0/Take.Picker.0.1.0.dmg) (or view the [latest release](https://github.com/glorious-works/take-picker/releases/latest) for checksums and bundled source archives), open it and drag Take Picker into Applications. Everything it needs, ffmpeg included, is inside the app.

The app isn't notarised by Apple, so the first time you open it macOS says it can't check it and won't open it. Click **Done**, open **System Settings → Privacy & Security**, scroll down and click **Open Anyway** next to Take Picker, then confirm. After that it opens normally.

Drop a folder of takes on the window (or click **Choose folder**), add the lyrics if you have them, and click **Line them up**. The first run downloads Whisper's `large-v3-turbo` model, about 1.6 GB. Projects are kept in `~/Movies/Take Picker/`, and the app lists them under Recent.

### The command line

You need Python 3.11 or later and ffmpeg. On a Mac with [Homebrew](https://brew.sh):

```bash
brew install ffmpeg pipx
pipx ensurepath
```

Open a new terminal window so `take-picker` is on your `PATH`, then install it:

```bash
pipx install git+https://github.com/glorious-works/take-picker
```

The first run downloads Whisper's `large-v3-turbo` model, about 1.6 GB. Made and tested on macOS with Apple Silicon. It should run anywhere ffmpeg does, but nothing else has been tried.

## Use it

Put the takes of one song in a folder, `cd` into it, and run:

```bash
take-picker
```

or give the folder: `take-picker ~/Movies/"Song takes"`. It works through each take, then opens the picker. **Render video** saves the result to `~/Movies/Take Picker/<folder name>/` (change it with `--home`).

If you have the lyrics, they make the line-up much more reliable, especially over a backing track. Put one sung line per line in a text file (labels such as `[Chorus]`, lines wrapped in `(parentheses)` and blank lines are ignored) and add `--lyrics lyrics.txt`. To reopen a project later, run `take-picker` inside its folder in `~/Movies/Take Picker/`. `--render` renders the saved picks without opening the page, and `take-picker --help` lists the rest.

## What the score means

Each score is made of:
- **pitch**: how close the notes sit to the centre of the pitch, allowing for each take's own tuning;
- **melody**: how closely the tune's shape matches the other takes (with three or more takes);
- **voice**: how much of the line has a clear sung pitch;
- **words**: how many of the line's words Whisper recognised;
- **sharpness**: how sharp the picture is compared with the other takes.

A star marks each line's best score. Hover over a score to see what went into it. The score is a guide, not a verdict, which is why you pick.

## Develop

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q
scripts/make-test-takes.sh /tmp/tp-takes            # three synthetic takes (macOS text-to-speech)
.venv/bin/take-picker /tmp/tp-takes --home /tmp/tp-projects
.venv/bin/pip install -e '.[app]' && .venv/bin/take-picker-app   # the app window, from source
packaging/build-app.sh                                      # dist/Take Picker.app and its DMG
```

How it works, and the traps, are in [AGENTS.md](AGENTS.md).

Made with AI: [colophon](https://glorious.works/colophon/). Licensed under the [MIT licence](LICENSE). The Mac app also carries ffmpeg, x264 and x265, which are licensed under the GPL, FFmpeg's libraries, LAME, libsndfile, mpg123 and libsoxr, under the LGPL, through PyAV, soundfile and soxr, and Python, the Python packages it is built from and the Rust crates compiled into them, each under its own licence; see `Contents/Resources/licences` inside the app, and the source archives attached to each release.
