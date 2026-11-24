#!/usr/bin/env bash
# Regenerates the synthetic Hindi ASR test fixture from its expected transcript.
#
#   backend/tests/fixtures/asr/hi_synthetic_complaint.txt  (input: the text spoken)
#   backend/tests/fixtures/asr/hi_synthetic_complaint.wav  (output: 16 kHz mono PCM16)
#
# Synthetic test data made with the macOS "Lekha" (hi_IN) voice. It is NOT
# evaluation evidence and contains no real speaker. The audio depends on the
# macOS speech engine version, so a regenerated file may differ byte-for-byte
# from the committed one; backend/tests/fixtures/asr/README.md records the
# macOS version and SHA-256 of the committed file.
#
# Requires: macOS `say` with the Lekha voice, and ffmpeg.
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
fixture_dir="$repo_root/backend/tests/fixtures/asr"
text="$fixture_dir/hi_synthetic_complaint.txt"
out="$fixture_dir/hi_synthetic_complaint.wav"

say -v '?' | grep -q '^Lekha ' || { echo "The macOS voice Lekha (hi_IN) is not installed." >&2; exit 1; }
command -v ffmpeg >/dev/null || { echo "ffmpeg not found on PATH." >&2; exit 1; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# Default Lekha speaking rate; the text is sized for about two minutes.
say -v Lekha -f "$text" -o "$tmp/speech.aiff"

# The same target format as the CaseSync pipeline (services/audio.py):
# 16 kHz, mono, signed 16-bit PCM. Metadata dropped and bitexact for a
# stable file for a given macOS speech engine.
ffmpeg -hide_banner -loglevel error -y -i "$tmp/speech.aiff" \
  -ac 1 -ar 16000 -c:a pcm_s16le -map_metadata -1 -fflags +bitexact -flags:a +bitexact \
  "$out"

duration="$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$out")"
echo "Wrote $out"
echo "duration_seconds=$duration"
echo "sha256=$(shasum -a 256 "$out" | cut -d' ' -f1)"
echo "macos=$(sw_vers -productVersion) ($(sw_vers -buildVersion))"
