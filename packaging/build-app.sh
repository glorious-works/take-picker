#!/bin/bash
# Build dist/Take Picker.app and dist/Take Picker <version>.dmg (Apple Silicon, macOS 14+).
#
# Ad-hoc signed, not notarised (there is no Apple Developer ID): on another Mac the first open
# is blocked, and System Settings > Privacy & Security > Open Anyway lets it run.
#
#   packaging/build-app.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# The python.org build, not Homebrew's: Homebrew's Python only runs on the macOS it was built for.
PY=/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
VENV="$ROOT/build/app-venv"
DIST="$ROOT/dist"
[[ -x "$PY" ]] || { echo "Needs Python 3.13 from python.org at $PY" >&2; exit 1; }

"$ROOT/packaging/build-ffmpeg.sh"

# Icon, from packaging/icon.svg
ICNS="$ROOT/build/TakePicker.icns"
if [[ ! -f "$ICNS" || "$ROOT/packaging/icon.svg" -nt "$ICNS" ]]; then
  tmp="$(mktemp -d -t tp-icon)"
  qlmanage -t -s 1024 -o "$tmp" "$ROOT/packaging/icon.svg" >/dev/null
  mkdir "$tmp/icon.iconset"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$tmp/icon.svg.png" --out "$tmp/icon.iconset/icon_${s}x${s}.png" >/dev/null
    sips -z $((s * 2)) $((s * 2)) "$tmp/icon.svg.png" --out "$tmp/icon.iconset/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns -o "$ICNS" "$tmp/icon.iconset"
  rm -rf "$tmp"
fi

# A clean venv with only what the app needs
rm -rf "$VENV"
"$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q "$ROOT[app]" "pyinstaller>=6.10"
# Fails if PyAV is not the version SOURCES.txt names; fetches its sources and licence texts
"$VENV/bin/python" "$ROOT/packaging/pyav_sources.py"
# Fails if soundfile, its libsndfile or soxr is not what SOURCES.txt names; fetches the sources
# of their LGPL code to build/audio-sources, and libsndfile's licence texts
"$VENV/bin/python" "$ROOT/packaging/audio_sources.py"

rm -rf "$DIST/Take Picker" "$DIST/Take Picker.app"
"$VENV/bin/pyinstaller" --noconfirm --clean --log-level WARN \
  --distpath "$DIST" --workpath "$ROOT/build/pyinstaller" "$ROOT/packaging/take-picker.spec"
rm -rf "$DIST/Take Picker"   # the unbundled copy; the .app has everything

APP="$DIST/Take Picker.app"
codesign --verify --deep --strict "$APP"

VERSION="$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$APP/Contents/Info.plist")"
DMG="$DIST/Take Picker $VERSION.dmg"
stage="$(mktemp -d -t tp-dmg)"
cp -R "$APP" "$stage/"
ln -s /Applications "$stage/Applications"
rm -f "$DMG"
hdiutil create -quiet -volname "Take Picker" -srcfolder "$stage" -format UDZO -fs HFS+ "$DMG"
rm -rf "$stage"

du -sh "$APP" "$DMG"
echo "Built $APP and $DMG"
