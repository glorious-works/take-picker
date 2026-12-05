"""Check the soundfile and soxr going into the Mac app are the ones SOURCES.txt names, and fetch
the sources of the LGPL code their wheels carry, to attach to each release. build-app.sh runs it
with the app venv's Python, after they are installed:

    build/app-venv/bin/python packaging/audio_sources.py

soundfile's wheel carries _soundfile_data/libsndfile_arm64.dylib: libsndfile (LGPL) with mpg123
and LAME (LGPL) and the BSD-licensed libogg, libvorbis, FLAC and opus linked in statically. The
dylib is the one at commit LIBSNDFILE_BINARIES of the libsndfile-binaries repository (soundfile's
_soundfile_data submodule at its tag), built by that commit's mac_build.sh with darwin.cmake. The
script names each library's version and download URL but no checksum, so the sha256s here are
checked against Xiph's SHA256SUMS (libogg, libvorbis, opus) and Homebrew's formulae for the same
versions (FLAC, mpg123, LAME, libsndfile). Since the library links them all into one binary, all
seven archives and the two build files are attached, and the libraries' own licence texts go to
build/libsndfile-licences.

soxr's wheel compiles libsoxr (LGPL) into soxr_ext.abi3.so, from python-soxr's own copy of
libsoxr, a submodule pinned at its tag. Its sdist on PyPI carries that copy whole, with
python-soxr's own source (also LGPL) and build files; the wheel already has their licence texts.

Any other soundfile, libsndfile binary or soxr fails the build until the pins here and in
SOURCES.txt are brought up to date (see AGENTS.md).
"""
import hashlib
import importlib.metadata
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

SOUNDFILE = "0.14.0"
LIBSNDFILE_BINARIES = "a3e6f9769d0c7e91d2d036cf0fdbe5b4bbf18b87"   # soundfile 0.14.0's submodule
DYLIB_BLOB = "6312ba719c68a76b43beb369dceada056dd17bf9"   # libsndfile_arm64.dylib's git blob there
SOXR = "1.2.0"

ROOT = Path(__file__).resolve().parent.parent
SOURCES_TXT = ROOT / "packaging" / "SOURCES.txt"
RELEASE_DIR = ROOT / "build" / "audio-sources"          # attach to each release
LICENCE_DIR = ROOT / "build" / "libsndfile-licences"    # ships as licences/soundfile/libsndfile


def by_id(path):
    """A file of libsndfile-binaries at LIBSNDFILE_BINARIES, by the repository's id, because it
    is under a person's account and this public repository names no one."""
    return f"https://api.github.com/repositories/32977008/contents/{path}?ref={LIBSNDFILE_BINARIES}"


RECIPE = f"libsndfile-binaries-{LIBSNDFILE_BINARIES[:7]}-mac_build.sh"

# (file name, url, sha256, {path in the archive: name in licences/soundfile/libsndfile}).
# The first is the build recipe: the archives after it, up to soxr's, must be exactly the ones it
# downloads.
ARCHIVES = [
    (RECIPE, by_id("mac_build.sh"),
     "8074171e8dc00433e69d78f2191f28ae4f1815a2e7f1a5cff4d71ce4f09b4172", {}),
    (f"libsndfile-binaries-{LIBSNDFILE_BINARIES[:7]}-darwin.cmake", by_id("darwin.cmake"),
     "cfd44bf9311ec70076638eb08c4ca95fcfa11e1821ec1ed2db91707cc6270c89", {}),
    ("libsndfile-1.2.2.tar.xz",
     "https://github.com/libsndfile/libsndfile/releases/download/1.2.2/libsndfile-1.2.2.tar.xz",
     "3799ca9924d3125038880367bf1468e53a1b7e3686a934f098b7e1d286cdb80e",
     {"libsndfile-1.2.2/COPYING": "libsndfile-COPYING"}),
    ("mpg123-1.32.3.tar.bz2", "https://www.mpg123.de/download/mpg123-1.32.3.tar.bz2",
     "2d9913a57d4ee8f497a182c6e82582602409782a4fb481e989feebf4435867b4",
     {"mpg123-1.32.3/COPYING": "mpg123-COPYING"}),
    ("lame-3.100.tar.gz", "https://downloads.sourceforge.net/project/lame/lame/3.100/lame-3.100.tar.gz",
     "ddfe36cab873794038ae2c1210557ad34857a4b6bdc515785d1da9e175b1da1e",
     {"lame-3.100/COPYING": "LAME-COPYING", "lame-3.100/LICENSE": "LAME-LICENSE"}),
    ("libogg-1.3.5.tar.gz", "https://downloads.xiph.org/releases/ogg/libogg-1.3.5.tar.gz",
     "0eb4b4b9420a0f51db142ba3f9c64b333f826532dc0f48c6410ae51f4799b664",
     {"libogg-1.3.5/COPYING": "libogg-COPYING"}),
    ("libvorbis-1.3.7.tar.gz", "https://downloads.xiph.org/releases/vorbis/libvorbis-1.3.7.tar.gz",
     "0e982409a9c3fc82ee06e08205b1355e5c6aa4c36bca58146ef399621b0ce5ab",
     {"libvorbis-1.3.7/COPYING": "libvorbis-COPYING"}),
    ("flac-1.4.3.tar.xz", "https://downloads.xiph.org/releases/flac/flac-1.4.3.tar.xz",
     "6c58e69cd22348f441b861092b825e591d0b822e106de6eb0ee4d05d27205b70",
     {"flac-1.4.3/COPYING.Xiph": "FLAC-COPYING.Xiph"}),   # libFLAC's licence; only libFLAC is used
    ("opus-1.4.tar.gz", "https://downloads.xiph.org/releases/opus/opus-1.4.tar.gz",
     "c9b32b4253be5ae63d1ff16eea06b94b5f0f2951b7a02aceef58e3a3ce49c51f",
     {"opus-1.4/COPYING": "opus-COPYING"}),
    # The sha256 is PyPI's own for this file
    (f"soxr-{SOXR}.tar.gz",
     "https://files.pythonhosted.org/packages/e4/a7/"
     "cd99c520343c2e080704912d1cf3c94afcbc4ff1e7c6f3360b9a0d272641/soxr-1.2.0.tar.gz",
     "e48aa895fe907029c83b0c3b3e711514d99fc70caf5cb30e85f932b797fefeef", {}),
]


def fail(message):
    sys.exit(f"audio_sources: {message}")


def git_blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def check_versions():
    for name, pinned in (("soundfile", SOUNDFILE), ("soxr", SOXR)):
        installed = importlib.metadata.version(name)
        if installed != pinned:
            fail(f"the app venv has {name} {installed}, but the sources of its LGPL code are pinned "
                 f"to {name} {pinned}. Update packaging/audio_sources.py and SOURCES.txt "
                 f"(see AGENTS.md).")
    dylib = importlib.metadata.distribution("soundfile").locate_file(
        "_soundfile_data/libsndfile_arm64.dylib")
    if git_blob(Path(dylib).read_bytes()) != DYLIB_BLOB:
        fail(f"{dylib} is not the libsndfile_arm64.dylib at libsndfile-binaries commit "
             f"{LIBSNDFILE_BINARIES}")
    text = SOURCES_TXT.read_text()
    for name, pinned in (("soundfile", SOUNDFILE), ("soxr", SOXR)):
        named = set(re.findall(rf"\b{name}\s+(\d+(?:\.\d+)+)", text))
        if named != {pinned}:
            fail(f"SOURCES.txt names {name} {sorted(named)}; expected {name} {pinned}")
    if LIBSNDFILE_BINARIES not in text:
        fail(f"SOURCES.txt does not name libsndfile-binaries commit {LIBSNDFILE_BINARIES}")


def fetch(name, url, sha256):
    path = RELEASE_DIR / name
    if not path.exists():
        RELEASE_DIR.mkdir(parents=True, exist_ok=True)
        part = path.with_name(name + ".part")
        raw_file = ["-H", "Accept: application/vnd.github.raw"] if "api.github.com" in url else []
        subprocess.run(["curl", "-sSfL", *raw_file, "-o", str(part), url], check=True)
        part.rename(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != sha256:
        fail(f"{path} has sha256 {digest}, expected {sha256}")
    return path


def recipe_archives(script):
    """The file names of the archives mac_build.sh downloads, with its version variables filled in."""
    values = dict(re.findall(r"(?m)^(\w+)=(\S+)$", script))
    urls = re.findall(r"(?m)^curl -LO (\S+)$", script)
    return {re.sub(r"\$(\w+)", lambda m: values[m.group(1)], url).rsplit("/", 1)[1] for url in urls}


def main():
    check_versions()
    if LICENCE_DIR.exists():
        shutil.rmtree(LICENCE_DIR)
    LICENCE_DIR.mkdir(parents=True)
    paths = [fetch(name, url, sha256) for name, url, sha256, _ in ARCHIVES]
    libraries = {name for name, *_ in ARCHIVES[2:-1]}
    if recipe_archives(paths[0].read_text()) != libraries:
        fail(f"{RECIPE} downloads {sorted(recipe_archives(paths[0].read_text()))}, "
             f"not {sorted(libraries)}")
    for path, (_, _, _, licences) in zip(paths, ARCHIVES):
        if licences:
            with tarfile.open(path) as tar:
                for member, licence in licences.items():
                    (LICENCE_DIR / licence).write_bytes(tar.extractfile(member).read())
    print(f"soundfile {SOUNDFILE} and soxr {SOXR}: sources in {RELEASE_DIR}, "
          f"libsndfile's licences in {LICENCE_DIR}")


if __name__ == "__main__":
    main()
