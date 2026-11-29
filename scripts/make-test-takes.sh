#!/bin/zsh
# Make three synthetic "takes" of the same four-line song with macOS text-to-speech,
# for an end-to-end test without real footage. Take 2 sings the wrong words on line 3
# and is out of focus; take 3 stops before the last line.
#   scripts/make-test-takes.sh OUTDIR
set -euo pipefail
out=${1:?usage: make-test-takes.sh OUTDIR}
mkdir -p "$out"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

lines=(
  "The morning light is on the hill"
  "The kettle sings, the house is still"
  "I pack my bag and close the door"
  "And walk the road I walked before"
)

make_take() {
  local n=$1 voice=$2 rate=$3 hue=$4 blur=$5
  shift 5
  local -a parts=("$@")
  local inputs=() filter="" i=0
  for text in "${parts[@]}"; do
    say -v "$voice" -r "$rate" -o "$tmp/t${n}_$i.aiff" "$text"
    inputs+=(-i "$tmp/t${n}_$i.aiff")
    local gap=$(( 50 + (RANDOM % 40) ))
    filter+="[${i}:a]aresample=48000,apad=pad_dur=0.${gap}[a${i}];"   # braces: zsh reads $i:a as a path modifier
    i=$((i + 1))
  done
  local cat="" j
  for ((j = 0; j < i; j++)); do cat+="[a$j]"; done
  filter+="${cat}concat=n=$i:v=0:a=1,adelay=1500|1500,apad=pad_dur=1.2[out]"
  ffmpeg -v error -y "${inputs[@]}" -filter_complex "$filter" -map "[out]" -ac 1 "$tmp/take$n.wav"
  local dur
  dur=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$tmp/take$n.wav")
  ffmpeg -v error -y -f lavfi -i "testsrc2=size=720x1280:rate=30:duration=$dur,hue=h=$hue,gblur=sigma=$blur" \
    -i "$tmp/take$n.wav" -c:v libx264 -preset veryfast -crf 23 -pix_fmt yuv420p -c:a aac -shortest \
    "$out/Take $n.mp4"
  echo "made $out/Take $n.mp4 (${dur}s)"
}

make_take 1 "Daniel" 165 0 0.01 "${lines[@]}"
make_take 2 "Flo (English (UK))" 175 120 6 "${lines[1]}" "${lines[2]}" "I lost my coat behind the door" "${lines[4]}"
make_take 3 "Eddy (English (UK))" 155 240 0.01 "${lines[1]}" "${lines[2]}" "${lines[3]}"
printf '%s\n' "${lines[@]}" > "$out/lyrics.txt"
