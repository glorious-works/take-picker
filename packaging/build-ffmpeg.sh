#!/bin/bash
# Build the ffmpeg and ffprobe that go inside the Mac app: static (only macOS's own libraries),
# arm64, macOS 14 or later, with libx264 for SDR renders and VideoToolbox for HDR ones.
#
# Sources are pinned: FFmpeg by the release tarball's sha256 (the same one Homebrew pins),
# x264 by commit. The exact sources are kept in build/ffmpeg/sources/ so they can be attached
# to a release, as the GPL asks. Needs: Xcode Command Line Tools, pkgconf (brew install pkgconf).
#
#   packaging/build-ffmpeg.sh        # builds once into build/ffmpeg/bin, then reuses it
set -euo pipefail

FFMPEG_VERSION=9.1
FFMPEG_SHA256=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
X264_REPO=https://code.videolan.org/videolan/x264.git
X264_COMMIT=b35605ace3ddf7c1a5d67a2eb553f034aef41d55   # the stable branch, 5 Dec 2026

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$ROOT/build/ffmpeg"
SOURCES="$WORK/sources"   # pristine source archives, for the GPL source offer
OUT="$WORK/bin"
JOBS="$(sysctl -n hw.ncpu)"
export MACOSX_DEPLOYMENT_TARGET=14.0

if [[ -x "$OUT/ffmpeg" && -x "$OUT/ffprobe" ]]; then
  echo "ffmpeg already built in $OUT"
  exit 0
fi
command -v pkg-config >/dev/null || { echo "pkg-config not found: brew install pkgconf" >&2; exit 1; }
# Compile somewhere without spaces: x264's and FFmpeg's build systems break on paths like
# "Coding 2026". Only the results come back into build/ffmpeg.
TMP="$(mktemp -d -t tp-ffmpeg)"
trap 'rm -rf "$TMP"' EXIT
PREFIX="$TMP/prefix"
mkdir -p "$SOURCES" "$TMP/src" "$PREFIX" "$OUT"

# --- sources ---
ff_tar="$SOURCES/ffmpeg-$FFMPEG_VERSION.tar.xz"
if [[ ! -f "$ff_tar" ]]; then
  curl -sSfL -o "$ff_tar.part" "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz"
  mv "$ff_tar.part" "$ff_tar"
fi
echo "$FFMPEG_SHA256  $ff_tar" | shasum -a 256 -c -

x264_tar="$SOURCES/x264-$X264_COMMIT.tar.gz"
if [[ ! -f "$x264_tar" ]]; then
  git init -q "$TMP/x264-git"
  git -C "$TMP/x264-git" fetch -q --depth 1 "$X264_REPO" "$X264_COMMIT"
  [[ "$(git -C "$TMP/x264-git" rev-parse FETCH_HEAD)" == "$X264_COMMIT" ]]
  git -C "$TMP/x264-git" archive --format=tar.gz --prefix="x264-$X264_COMMIT/" -o "$x264_tar" FETCH_HEAD
  rm -rf "$TMP/x264-git"
fi

tar -xJf "$ff_tar" -C "$TMP/src"
tar -xzf "$x264_tar" -C "$TMP/src"

# --- x264 (static library only) ---
cd "$TMP/src/x264-$X264_COMMIT"
./configure --prefix="$PREFIX" --enable-static --disable-cli --enable-pic \
  --extra-cflags="-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET"
make -j"$JOBS"
make install

# --- ffmpeg ---
# --disable-autodetect keeps out anything Homebrew happens to have installed; what is needed is
# switched on by name. Everything else (decoders, demuxers, filters) is FFmpeg's own code.
cd "$TMP/src/ffmpeg-$FFMPEG_VERSION"
PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig" ./configure \
  --prefix="$PREFIX" \
  --pkg-config-flags=--static \
  --disable-autodetect \
  --enable-gpl --enable-libx264 \
  --enable-videotoolbox --enable-audiotoolbox --enable-zlib \
  --disable-ffplay --disable-doc --disable-network --disable-debug \
  --extra-cflags="-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
  --extra-ldflags="-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET"
make -j"$JOBS"
cp ffmpeg ffprobe "$OUT/"
cp COPYING.GPLv2 "$WORK/FFmpeg-COPYING.GPLv2"
cp LICENSE.md "$WORK/FFmpeg-LICENSE.md"
cp "$TMP/src/x264-$X264_COMMIT/COPYING" "$WORK/x264-COPYING"
"$OUT/ffmpeg" -hide_banner -buildconf > "$WORK/ffmpeg-buildconf.txt"

# --- checks: everything Take Picker asks of ffmpeg, and nothing linked from outside macOS ---
encoders="$("$OUT/ffmpeg" -hide_banner -encoders)"
filters="$("$OUT/ffmpeg" -hide_banner -filters)"
demuxers="$("$OUT/ffmpeg" -hide_banner -demuxers)"
for enc in libx264 hevc_videotoolbox aac; do
  grep -q " $enc " <<<"$encoders" || { echo "missing encoder $enc" >&2; exit 1; }
done
for flt in setparams scale fps format aresample volume apad; do
  grep -q " $flt " <<<"$filters" || { echo "missing filter $flt" >&2; exit 1; }
done
grep -q " concat " <<<"$demuxers" || { echo "missing concat demuxer" >&2; exit 1; }
for bin in ffmpeg ffprobe; do
  if otool -L "$OUT/$bin" | tail -n +2 | grep -v -e '^\s*/usr/lib/' -e '^\s*/System/Library/'; then
    echo "$bin links a library outside macOS (above)" >&2; exit 1
  fi
done
echo "Built $OUT/ffmpeg and $OUT/ffprobe"
