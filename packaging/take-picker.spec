# PyInstaller spec for Take Picker.app. Run it through packaging/build-app.sh, which builds
# ffmpeg first and uses a clean venv from the python.org Python.
import os
import sys
import tomllib

from PyInstaller.utils.hooks import collect_data_files

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
FF = os.path.join(ROOT, "build", "ffmpeg")
PYAV_LICENCES = os.path.join(ROOT, "build", "pyav-licences")   # from packaging/pyav_sources.py
LIBSNDFILE_LICENCES = os.path.join(ROOT, "build", "libsndfile-licences")   # from audio_sources.py
SOURCES = os.path.join(ROOT, "packaging", "SOURCES.txt")
with open(os.path.join(ROOT, "pyproject.toml"), "rb") as fh:
    VERSION = tomllib.load(fh)["project"]["version"]

licences = [(os.path.join(ROOT, "LICENSE"), "licences/Take Picker")] + [
    (os.path.join(FF, name), "licences/ffmpeg")
    for name in ("FFmpeg-COPYING.GPLv2", "FFmpeg-LICENSE.md", "x264-COPYING", "ffmpeg-buildconf.txt")
] + [(SOURCES, "licences/ffmpeg"), (PYAV_LICENCES, "licences/PyAV"), (SOURCES, "licences/PyAV"),
      (LIBSNDFILE_LICENCES, "licences/soundfile/libsndfile"), (SOURCES, "licences/soundfile"),
      (SOURCES, "licences/soxr")]

a = Analysis(
    [os.path.join(ROOT, "packaging", "launch.py")],
    pathex=[ROOT],
    binaries=[(os.path.join(FF, "bin", "ffmpeg"), "bin"), (os.path.join(FF, "bin", "ffprobe"), "bin")],
    datas=[(os.path.join(ROOT, "takepicker", "static"), "takepicker/static")]
          + collect_data_files("faster_whisper") + licences,
    # onnxruntime is only for faster-whisper's voice-activity filter, which Take Picker does
    # not use; matplotlib only for librosa.display.
    excludes=["onnxruntime", "tkinter", "matplotlib", "pytest", "IPython"],
    noarchive=False,
)
# Licence notices for everything else the Analysis bundles: the Python packages, the native code
# they carry, and Python itself (packaging/bundle_licences.py). It fails on anything it can't place.
sys.path.insert(0, SPECPATH)
from bundle_licences import collect
sys.path.pop(0)
a.datas += collect(a)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Take Picker",
    console=False,
    target_arch="arm64",
    codesign_identity=None,   # ad hoc: no Apple Developer ID (see AGENTS.md)
)
coll = COLLECT(exe, a.binaries, a.datas, name="Take Picker")
app = BUNDLE(
    coll,
    name="Take Picker.app",
    icon=os.path.join(ROOT, "build", "TakePicker.icns"),   # made from icon.svg by build-app.sh
    bundle_identifier="works.glorious.take-picker",
    version=VERSION,
    info_plist={
        "CFBundleName": "Take Picker",
        "CFBundleDisplayName": "Take Picker",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "14.0",
        "LSApplicationCategoryType": "public.app-category.video",
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "Glorious Works. MIT licence; ffmpeg, x264 and x265 under the GPL.",
        "NSDocumentsFolderUsageDescription": "Take Picker reads the videos and lyrics you choose.",
        "NSDesktopFolderUsageDescription": "Take Picker reads the videos and lyrics you choose.",
        "NSDownloadsFolderUsageDescription": "Take Picker reads the videos and lyrics you choose.",
        "NSRemovableVolumesUsageDescription": "Take Picker reads the videos and lyrics you choose.",
        "NSNetworkVolumesUsageDescription": "Take Picker reads the videos and lyrics you choose.",
    },
)
