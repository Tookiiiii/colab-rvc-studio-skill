#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 4 ]; then
  echo "Usage: $0 <lead_vocal> <instrumental> <harmony> <output.wav>" >&2
  exit 1
fi

LEAD="$1"
INST="$2"
HARM="$3"
OUT="$4"

mkdir -p "$(dirname "$OUT")"

ffmpeg -y -hide_banner \
  -i "$LEAD" \
  -i "$INST" \
  -i "$HARM" \
  -filter_complex "[0:a]aresample=44100,pan=stereo|c0=c0|c1=c0[v];[1:a]aresample=44100[i];[2:a]aresample=44100[h];[v][i][h]amix=inputs=3:duration=longest:normalize=0" \
  -ar 44100 -ac 2 -c:a pcm_f32le "$OUT"

ffprobe -v error -show_entries format=duration,size:stream=codec_name,sample_rate,channels -of default=nw=1 "$OUT"
