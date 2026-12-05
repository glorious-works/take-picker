"""Check the PyAV going into the Mac app is the one SOURCES.txt names, fetch the sources behind
its libraries and collect their licence texts. build-app.sh runs it with the app venv's Python,
after PyAV is installed:

    build/app-venv/bin/python packaging/pyav_sources.py

The PyAV wheel carries FFmpeg and other libraries in av/.dylibs, built by pyav-ffmpeg: the
release named in PyAV's scripts/ffmpeg-latest.json at PyAV's own tag. That release's
scripts/pkg.py lists the source archives and their sha256s. Any other PyAV fails the build
until the pins here and in SOURCES.txt are brought up to date (see AGENTS.md).
"""
import hashlib
import importlib.metadata
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

PYAV = "19.0.2"
PYAV_FFMPEG = "9.0.2-1"   # the pyav-ffmpeg release that PyAV PYAV was built with

ROOT = Path(__file__).resolve().parent.parent
SOURCES_TXT = ROOT / "packaging" / "SOURCES.txt"
RELEASE_DIR = ROOT / "build" / "pyav-sources"    # GPL and LGPL sources: attach to each release
ARCHIVE_DIR = ROOT / "build" / "pyav-archives"   # read only for their licence texts
LICENCE_DIR = ROOT / "build" / "pyav-licences"   # ships as Contents/Resources/licences/PyAV

X264 = "b35605ace3ddf7c1a5d67a2eb553f034aef41d55"   # the same commit as the static ffmpeg's
GITHUB = "https://github.com"

# (file, url, sha256, attach to the release?, {path in the archive: name in licences/PyAV})
# The sha256s are pyav-ffmpeg's own, from its scripts/pkg.py, except for the two GitHub tag
# archives marked below: pyav-ffmpeg itself, and LAME, whose repository was renamed from lamer
# to bwlame after pkg.py pinned it (so GitHub's archive has a new top folder and checksum).
ARCHIVES = [
    (f"pyav-ffmpeg-{PYAV_FFMPEG}.tar.gz",   # not in pkg.py
     f"{GITHUB}/PyAV-Org/pyav-ffmpeg/archive/refs/tags/{PYAV_FFMPEG}.tar.gz",
     "f1d1cce5b20eba71675c1c5efdd90105f79223d40abcad2cd12a0735a0379c2e", True, {}),
    ("ffmpeg-9.0.2.tar.xz", "https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz",
     "8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e", True,
     {"ffmpeg-9.0.2/LICENSE.md": "FFmpeg-LICENSE.md",
      "ffmpeg-9.0.2/COPYING.LGPLv3": "FFmpeg-COPYING.LGPLv3",
      "ffmpeg-9.0.2/COPYING.GPLv3": "FFmpeg-COPYING.GPLv3"}),
    ("x265_4.3.tar.gz", f"{GITHUB}/Multicorewareinc/x265/releases/download/4.3/x265_4.3.tar.gz",
     "83c53e4c8bbb8f1e33ed59e10a7d621d1d7801ca853910c3eb41f038b8ffb121", True,
     {"x265_4.3/COPYING": "x265-COPYING"}),
    ("bwlame-3.101.0.tar.gz",   # not in pkg.py
     f"{GITHUB}/basswood-io/bwlame/archive/refs/tags/v3.101.0.tar.gz",
     "506d8a6e855f59151a5407d848557f9ac10acad6ff61718c7b0b3441221bfe72", True,
     {"bwlame-3.101.0/LICENSE": "LAME-LICENSE"}),
    # x264's source is attached already, from build/ffmpeg/sources
    (f"x264-{X264}.tar.bz2",
     f"https://code.videolan.org/videolan/x264/-/archive/{X264}/x264-{X264}.tar.bz2",
     "6eeb82934e69fd51e043bd8c5b0d152839638d1ce7aa4eea65a3fedcf83ff224", False,
     {f"x264-{X264}/COPYING": "x264-COPYING"}),
    ("dav1d-1.5.4.tar.bz2", "https://code.videolan.org/videolan/dav1d/-/archive/1.5.4/dav1d-1.5.4.tar.bz2",
     "2abfb0c89212e6e4733a54e0ae509ec00a5b845a6360946f918806e14aedb011", False,
     {"dav1d-1.5.4/COPYING": "dav1d-COPYING"}),
    ("opus-1.6.1.tar.gz", "https://ftp.osuosl.org/pub/xiph/releases/opus/opus-1.6.1.tar.gz",
     "6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1", False,
     {"opus-1.6.1/COPYING": "opus-COPYING"}),
    ("SVT-AV1-v4.2.0.tar.bz2", "https://gitlab.com/AOMediaCodec/SVT-AV1/-/archive/v4.2.0/SVT-AV1-v4.2.0.tar.bz2",
     "512f2ea5649e3e76c2dddcc25c2556fb67a9582baaab207c9c96161c94659dad", False,
     {"SVT-AV1-v4.2.0/LICENSE.md": "SVT-AV1-LICENSE.md",
      "SVT-AV1-v4.2.0/LICENSE-BSD2.md": "SVT-AV1-LICENSE-BSD2.md",   # its third_party/aom_dsp
      "SVT-AV1-v4.2.0/PATENTS.md": "SVT-AV1-PATENTS.md",
      "SVT-AV1-v4.2.0/third_party/fastfeat/LICENSE": "SVT-AV1-fastfeat-LICENSE",
      "SVT-AV1-v4.2.0/third_party/safestringlib/LICENSE": "SVT-AV1-safestringlib-LICENSE"}),
    ("vpx-1.17.0.tar.gz", f"{GITHUB}/webmproject/libvpx/archive/refs/tags/v1.17.0.tar.gz",
     "1020f184046187baa2985dbde38e0691f49c44088bca7a1842b0236c6081dc0a", False,
     {"libvpx-1.17.0/LICENSE": "libvpx-LICENSE", "libvpx-1.17.0/PATENTS": "libvpx-PATENTS"}),
    ("webp-1.6.0.tar.gz", f"{GITHUB}/webmproject/libwebp/archive/refs/tags/v1.6.0.tar.gz",
     "93a852c2b3efafee3723efd4636de855b46f9fe1efddd607e1f42f60fc8f2136", False,
     {"libwebp-1.6.0/COPYING": "libwebp-COPYING", "libwebp-1.6.0/PATENTS": "libwebp-PATENTS"}),
    ("vmaf-3.2.1.tar.gz", f"{GITHUB}/Netflix/vmaf/archive/refs/tags/v3.2.1.tar.gz",
     "5df7386911bc15fd1ca783132528748d219768ae4fc5f8e0b61184f041648092", False,
     {"vmaf-3.2.1/LICENSE": "libvmaf-LICENSE",
      # libsvm, built into libvmaf; its notice is only in this header's opening comment
      "vmaf-3.2.1/libvmaf/src/svm.h": "libvmaf-libsvm-COPYRIGHT"}),
]


def fail(message):
    sys.exit(f"pyav_sources: {message}")


def check_versions():
    installed = importlib.metadata.version("av")
    if installed != PYAV:
        fail(f"the app venv has PyAV {installed}, but its licences and sources are pinned to "
             f"PyAV {PYAV}. Update packaging/pyav_sources.py and SOURCES.txt (see AGENTS.md).")
    text = SOURCES_TXT.read_text()
    named = set(re.findall(r"\bPyAV\s+(\d+(?:\.\d+)+)", text))
    released = set(re.findall(r"\bpyav-ffmpeg\s+release\s+(\d[\w.-]*\w)", text))
    if named != {PYAV} or released != {PYAV_FFMPEG}:
        fail(f"SOURCES.txt names PyAV {sorted(named)} and pyav-ffmpeg release {sorted(released)}; "
             f"expected PyAV {PYAV} and pyav-ffmpeg release {PYAV_FFMPEG}")
    url = f"https://raw.githubusercontent.com/PyAV-Org/PyAV/v{PYAV}/scripts/ffmpeg-latest.json"
    latest = subprocess.run(["curl", "-sSfL", url], check=True, stdout=subprocess.PIPE, text=True).stdout
    match = re.search(r"/releases/download/([^/]+)/", latest)
    if not match or match.group(1) != PYAV_FFMPEG:
        fail(f"PyAV {PYAV}'s scripts/ffmpeg-latest.json names pyav-ffmpeg "
             f"{match.group(1) if match else '(none)'}, not {PYAV_FFMPEG}")


def fetch(name, url, sha256, folder):
    path = folder / name
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        part = path.with_name(name + ".part")
        subprocess.run(["curl", "-sSfL", "-o", str(part), url], check=True)
        part.rename(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != sha256:
        fail(f"{path} has sha256 {digest}, expected {sha256}")
    return path


def member(archive, path):
    """A file's bytes from a source archive, without unpacking anything to disk. For a C header,
    only its opening comment."""
    with tarfile.open(archive) as tar:
        data = tar.extractfile(path).read()
    if path.endswith(".h"):
        text = data.decode()
        data = (text[text.index("/*"):text.index("*/")].lstrip("/*").strip() + "\n").encode()
    return data


def main():
    check_versions()
    pkg_py = None
    if LICENCE_DIR.exists():
        shutil.rmtree(LICENCE_DIR)
    LICENCE_DIR.mkdir(parents=True)
    for name, url, sha256, release, licences in ARCHIVES:
        archive = fetch(name, url, sha256, RELEASE_DIR if release else ARCHIVE_DIR)
        if pkg_py is None:   # the first archive is pyav-ffmpeg's own
            pkg_py = member(archive, f"pyav-ffmpeg-{PYAV_FFMPEG}/scripts/pkg.py").decode()
        elif sha256 not in pkg_py and name != "bwlame-3.101.0.tar.gz":
            fail(f"{name}'s sha256 is not in pyav-ffmpeg {PYAV_FFMPEG}'s scripts/pkg.py")
        for path, licence in licences.items():
            (LICENCE_DIR / licence).write_bytes(member(archive, path))
    pyav_licence = importlib.metadata.distribution("av").read_text("licenses/LICENSE.txt")
    if not pyav_licence:
        fail("the PyAV wheel has no licenses/LICENSE.txt")
    (LICENCE_DIR / "PyAV-LICENSE.txt").write_text(pyav_licence)
    print(f"PyAV {PYAV} (pyav-ffmpeg {PYAV_FFMPEG}): sources in {RELEASE_DIR}, "
          f"licences in {LICENCE_DIR}")


if __name__ == "__main__":
    main()
