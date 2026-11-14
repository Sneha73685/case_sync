"""
Audio handling for the CaseSync ASR evaluation dataset intake.

Everything that touches audio lives here: locating FFmpeg, probing a source
recording, converting it to the standardized derivative defined in
dataset_specification.md section 3, and verifying the result. Nothing in this
module reads or writes the manifest; see intake_manifest.py for that.

All processing is local. FFmpeg and ffprobe are run as subprocesses on local
files only; nothing is downloaded or sent anywhere.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import intake_fs as fs

# Standardized benchmark derivative: WAV, PCM signed 16-bit LE, 16 kHz, mono.
STANDARD_SAMPLE_RATE = 16000
STANDARD_CHANNELS = 1
STANDARD_SAMPLE_WIDTH_BYTES = 2

COPY_CHUNK_BYTES = 1024 * 1024
PROBE_TIMEOUT_SECONDS = 60
CONVERT_TIMEOUT_SECONDS = 600


class AudioToolsUnavailable(Exception):
    """FFmpeg or ffprobe is not installed or cannot be run."""


class AudioError(Exception):
    """A recording could not be read, converted or verified.

    `code` is a short stable identifier used in intake reports.
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class AudioTools:
    ffmpeg: str
    ffprobe: str
    version: str


@dataclass(frozen=True)
class SourceInfo:
    """Properties of an original recording, as reported by ffprobe."""

    codec: str
    container: str
    sample_rate: int
    channels: int
    duration_seconds: Optional[float]  # None if the container does not state it


def find_tools() -> AudioTools:
    """Locate ffmpeg and ffprobe on PATH and confirm that ffmpeg runs."""
    located: Dict[str, str] = {}
    for name in ("ffmpeg", "ffprobe"):
        path = shutil.which(name)
        if path is None:
            raise AudioToolsUnavailable(
                f"{name} was not found on PATH; install FFmpeg "
                "(for example 'brew install ffmpeg' or 'apt install ffmpeg')")
        located[name] = path
    try:
        done = subprocess.run([located["ffmpeg"], "-version"], capture_output=True,
                              text=True, timeout=PROBE_TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AudioToolsUnavailable(f"ffmpeg could not be run ({exc})") from exc
    if done.returncode != 0 or not done.stdout.strip():
        raise AudioToolsUnavailable("ffmpeg is installed but 'ffmpeg -version' failed")
    words = done.stdout.splitlines()[0].split()
    version = words[2] if len(words) >= 3 and words[:2] == ["ffmpeg", "version"] else "unknown"
    return AudioTools(located["ffmpeg"], located["ffprobe"], version)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(COPY_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_with_sha256(source: Path, dest: Path) -> str:
    """Copy `source` to the new file `dest` and return the SHA-256 of the bytes
    read. `dest` must not exist; it is created readable by the owner only and
    is flushed to disk before return."""
    digest = hashlib.sha256()
    with source.open("rb") as reader, os.fdopen(fs.create_private_file(dest), "wb") as writer:
        for chunk in iter(lambda: reader.read(COPY_CHUNK_BYTES), b""):
            digest.update(chunk)
            writer.write(chunk)
        writer.flush()
        fs.sync_fd(writer.fileno())
    return digest.hexdigest()


def _positive_int(value: Any) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _positive_float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def probe(tools: AudioTools, path: Path) -> SourceInfo:
    """Read codec, container, sample rate, channels and duration of the first
    audio stream. Raises AudioError("UNREADABLE_AUDIO") if there is none."""
    command = [
        tools.ffprobe, "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,sample_rate,channels,duration"
                         ":format=format_name,duration",
        "-of", "json", str(path),
    ]
    try:
        done = subprocess.run(command, capture_output=True, text=True,
                              timeout=PROBE_TIMEOUT_SECONDS, check=False)
    except subprocess.TimeoutExpired as exc:
        raise AudioError("UNREADABLE_AUDIO", "ffprobe timed out reading the file") from exc
    except OSError as exc:
        raise AudioError("UNREADABLE_AUDIO", f"ffprobe could not be run ({exc})") from exc
    if done.returncode != 0:
        raise AudioError("UNREADABLE_AUDIO",
                         "not a readable audio file (ffprobe could not parse it)")
    try:
        data = json.loads(done.stdout)
    except ValueError as exc:
        raise AudioError("UNREADABLE_AUDIO", "ffprobe returned unparseable output") from exc

    streams: List[Dict[str, Any]] = data.get("streams") or []
    if not streams:
        raise AudioError("UNREADABLE_AUDIO", "the file contains no audio stream")
    stream = streams[0]
    container = data.get("format") or {}
    sample_rate = _positive_int(stream.get("sample_rate"))
    channels = _positive_int(stream.get("channels"))
    if sample_rate is None or channels is None:
        raise AudioError("UNREADABLE_AUDIO",
                         "the audio stream does not declare a sample rate and channel count")
    duration = (_positive_float(container.get("duration"))
                or _positive_float(stream.get("duration")))
    return SourceInfo(
        codec=str(stream.get("codec_name") or "unknown"),
        container=str(container.get("format_name") or "unknown"),
        sample_rate=sample_rate,
        channels=channels,
        duration_seconds=duration,
    )


def convert_to_standard(tools: AudioTools, source: Path, dest: Path) -> None:
    """Convert `source` to the standardized WAV at the new path `dest`.

    This is the reference command of dataset_specification.md section 3: no
    gain change, noise reduction, trimming or other filtering. `dest` should
    be a temporary path; the caller publishes it only after verification, so
    an interrupted conversion never leaves a partial file among the accepted
    recordings. FFmpeg is run with -n and never overwrites, and with a umask
    that makes its output readable by the owner only.
    """
    command = [
        tools.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-n",
        "-i", str(source), "-map", "0:a:0",
        "-ac", str(STANDARD_CHANNELS), "-ar", str(STANDARD_SAMPLE_RATE),
        "-c:a", "pcm_s16le", "-map_metadata", "-1",
        "-fflags", "+bitexact", "-flags:a", "+bitexact",
        "-f", "wav", str(dest),
    ]
    try:
        done = subprocess.run(command, capture_output=True, text=True,
                              timeout=CONVERT_TIMEOUT_SECONDS, check=False, umask=0o077)
    except subprocess.TimeoutExpired as exc:
        raise AudioError("CONVERSION_FAILED", "ffmpeg timed out during conversion") from exc
    except OSError as exc:
        raise AudioError("CONVERSION_FAILED", f"ffmpeg could not be run ({exc})") from exc
    if done.returncode != 0:
        raise AudioError("CONVERSION_FAILED",
                         f"ffmpeg could not decode the recording (exit code {done.returncode})")


def inspect_standard_wav(path: Path) -> float:
    """Verify that `path` is WAV, PCM 16-bit, 16 kHz, mono with audio in it,
    and return its duration in seconds."""
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.getnframes()
            compression = handle.getcomptype()
    except Exception as exc:  # noqa: BLE001 - any parser failure means "not a valid WAV"
        raise AudioError("CONVERSION_FAILED",
                         "the converted file is not a readable PCM WAV") from exc
    problems = []
    if compression != "NONE":
        problems.append(f"compression {compression}")
    if width != STANDARD_SAMPLE_WIDTH_BYTES:
        problems.append(f"{width * 8}-bit samples")
    if rate != STANDARD_SAMPLE_RATE:
        problems.append(f"{rate} Hz")
    if channels != STANDARD_CHANNELS:
        problems.append(f"{channels} channels")
    if frames <= 0:
        problems.append("no audio frames")
    elif frames * width * channels > path.stat().st_size:
        problems.append("a header that declares more audio than the file contains")
    if problems:
        raise AudioError("CONVERSION_FAILED",
                         "the converted file is not 16 kHz mono PCM16: " + "; ".join(problems))
    return frames / float(rate)
