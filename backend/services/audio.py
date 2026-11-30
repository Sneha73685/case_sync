"""
Audio Intake Service (C7)
Stores an uploaded recording and checks that it is real, playable audio of an
acceptable length, before any case is created for it.

Two steps, used in this order by the upload routes:

1. ``save_upload_stream`` copies the upload in chunks into a private temporary
   file inside the upload directory, computing its SHA-256 as it goes and
   stopping as soon as the size limit is passed. The file is never held in
   memory as a whole.
2. ``probe_audio`` runs ffprobe on that file and returns an ``AudioProbe``
   (duration, codec, sample rate, channels), or raises a typed error.

Every refusal is an ``AudioIntakeError`` carrying a stable ``code``, the HTTP
status the API answers with, and a message that is safe to show to an officer.
Messages never contain file names, paths or ffprobe output.

A third step runs later, in the background pipeline (never in a request):
``convert_to_wav`` writes a validated 16 kHz mono WAV copy of an accepted
original for transcription, leaving the original untouched.

This module does not create cases or name files after them; the routes, the
pipeline and services/case_files.py do that.

Hardening of the ffprobe call:
- Only the ``file`` protocol is allowed, and only the demuxers of the
  accepted audio containers. Without the demuxer allow-list a file named
  ``.mp3`` can be read as a concat or HLS playlist that makes ffprobe open
  other local files or network addresses.
- The path is passed as ``file:<absolute path>``, so it can never be taken
  as an option or another protocol, and no shell is used.
- The duration is measured from the packets actually present, not only taken
  from the header: a truncated file keeps the full duration in its header.
"""

import asyncio
import hashlib
import json
import logging
import os
import secrets
import shutil
import subprocess
import wave
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from core.config import settings

logger = logging.getLogger(__name__)

# Longest accepted recording (blueprint C7: duration > 0 and <= 10 minutes)
MAX_AUDIO_DURATION_SECONDS = 600.0

# Size of each read from the upload and each write to disk
UPLOAD_CHUNK_BYTES = 1024 * 1024

# Upper bound on one ffprobe run. A packet scan of a 10-minute recording
# takes well under a second; this only stops a pathological file.
PROBE_TIMEOUT_SECONDS = 30.0

# Temporary file an upload is written to before it is accepted. The name
# never matches a stored recording (<case_id><ext>) or a generated PDF, so
# case deletion never attributes it to a case (services/case_files.py).
INCOMING_PREFIX = ".incoming-"
INCOMING_SUFFIX = ".tmp"

# ffprobe demuxers of the accepted containers (.wav .mp3 .m4a .mp4 .webm
# .ogg .flac). "mov,mp4,m4a,3gp,3g2,mj2" and "matroska,webm" are each one
# demuxer with a multi-part name, so every part is listed.
ALLOWED_DEMUXERS = (
    "wav", "mp3", "mov", "mp4", "m4a", "3gp", "3g2", "mj2",
    "matroska", "webm", "ogg", "flac",
)

# The ffprobe container (format_name) each accepted extension must contain.
# .m4a and .mp4 are both read by the one "mov,mp4,..." demuxer, so either
# extension accepts that container.
_MOV = "mov,mp4,m4a,3gp,3g2,mj2"
EXTENSION_FORMATS = {
    ".wav": "wav",
    ".mp3": "mp3",
    ".m4a": _MOV,
    ".mp4": _MOV,
    ".webm": "matroska,webm",
    ".ogg": "ogg",
    ".flac": "flac",
}

# A recording whose packets end this much earlier than its header states is
# treated as truncated: the larger of an absolute and a relative margin, so
# that container rounding (a few milliseconds) is never a refusal.
TRUNCATION_MARGIN_SECONDS = 0.5
TRUNCATION_MARGIN_FRACTION = 0.05


# ── Errors ──────────────────────────────────────────────────────────────────

class AudioIntakeError(Exception):
    """Base of every refusal raised by this module."""

    code = "audio_intake_error"
    status_code = 422
    default_message = "The recording could not be accepted."

    def __init__(self, message: Optional[str] = None):
        self.message = message or self.default_message
        super().__init__(self.message)


class AudioToolsUnavailableError(AudioIntakeError):
    """ffprobe is not installed or cannot be run: a server problem, not the file's."""

    code = "audio_tools_unavailable"
    status_code = 503
    default_message = (
        "The server cannot check audio files at the moment, so the recording was not accepted."
    )


class AudioValidationError(AudioIntakeError):
    """The uploaded file itself is not acceptable."""


class UploadTooLargeError(AudioValidationError):
    code = "upload_too_large"
    status_code = 413

    def __init__(self, max_bytes: int):
        self.max_bytes = max_bytes
        super().__init__(
            f"File too large. Maximum size: {_format_size(max_bytes)}. Nothing was stored."
        )


class EmptyUploadError(AudioValidationError):
    code = "empty_upload"
    default_message = "The file is empty. Nothing was stored."


class NotAudioError(AudioValidationError):
    code = "not_audio"
    default_message = (
        "The file is not a recording in a supported audio format. Nothing was stored."
    )


class UnreadableAudioError(AudioValidationError):
    code = "unreadable_audio"
    default_message = "The recording is damaged or cannot be read. Nothing was stored."


class TruncatedAudioError(UnreadableAudioError):
    code = "truncated_audio"
    default_message = (
        "The recording is incomplete: it ends earlier than the file states, which usually "
        "means the upload or the recording was cut off. Nothing was stored."
    )


class AudioProbeTimeoutError(AudioIntakeError):
    """ffprobe did not finish in time: treated as a server problem (503), not
    as a fault of the file, so the officer is told to try again."""

    code = "audio_probe_timeout"
    status_code = 503
    default_message = (
        "The server could not finish checking the recording in time, so it was not "
        "accepted. Nothing was stored. Try again."
    )


class FormatMismatchError(AudioValidationError):
    code = "format_mismatch"

    def __init__(self, extension: str):
        self.extension = extension
        super().__init__(
            f"The file's content is not the format its name states ({extension}). Save or "
            "export the recording in that format, or give it the matching extension. "
            "Nothing was stored."
        )


class InvalidDurationError(AudioValidationError):
    code = "invalid_duration"
    default_message = "The recording contains no audio. Nothing was stored."


class AudioTooLongError(AudioValidationError):
    code = "audio_too_long"

    def __init__(self, duration_seconds: float, max_seconds: float):
        self.duration_seconds = duration_seconds
        self.max_seconds = max_seconds
        super().__init__(
            f"The recording is {_format_duration(duration_seconds)} long; the maximum is "
            f"{_format_duration(max_seconds)}. Nothing was stored."
        )


# ── Results ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class StoredUpload:
    """An upload written to a private temporary file, not yet accepted."""

    path: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class AudioProbe:
    """Properties of the first audio stream of an accepted recording."""

    duration_seconds: float   # measured from the packets present
    codec: str
    sample_rate: int
    channels: int
    format_name: str          # ffprobe demuxer name, e.g. "wav", "matroska,webm"


# ── Step 1: streamed storage ────────────────────────────────────────────────

def _incoming_path(dest_dir: str) -> str:
    return os.path.join(dest_dir, f"{INCOMING_PREFIX}{secrets.token_hex(16)}{INCOMING_SUFFIX}")


def discard(path: Optional[str]) -> None:
    """Remove a temporary upload if it is still there. Never raises."""
    if not path:
        return
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("A temporary upload file could not be removed")


async def save_upload_stream(
    upload: Any,
    dest_dir: str,
    *,
    max_bytes: Optional[int] = None,
    chunk_size: int = UPLOAD_CHUNK_BYTES,
) -> StoredUpload:
    """
    Copy ``upload`` (anything with ``async read(size)``, such as FastAPI's
    UploadFile) into a new private file in ``dest_dir``, in chunks.

    The SHA-256 is computed over exactly the bytes written. Reading stops as
    soon as more than ``max_bytes`` (default: settings.MAX_UPLOAD_SIZE) have
    arrived. On any refusal or error the partial file is removed before the
    exception propagates; on success the caller owns the file and must move
    it into place or ``discard`` it.

    Raises UploadTooLargeError (413) or EmptyUploadError (422).
    """
    limit = settings.MAX_UPLOAD_SIZE if max_bytes is None else max_bytes
    if limit <= 0:
        raise ValueError("max_bytes must be positive")
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    os.makedirs(dest_dir, exist_ok=True)
    path = _incoming_path(dest_dir)
    # O_EXCL: never write into an existing file; 0600: owner only
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = await upload.read(chunk_size)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise UploadTooLargeError(limit)
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if size == 0:
            raise EmptyUploadError()
    except BaseException:
        discard(path)
        raise

    return StoredUpload(path=path, size_bytes=size, sha256=digest.hexdigest())


# ── Step 2: ffprobe validation ──────────────────────────────────────────────

def find_ffprobe() -> str:
    """Path of the ffprobe executable, or AudioToolsUnavailableError."""
    path = shutil.which("ffprobe")
    if path is None:
        raise AudioToolsUnavailableError()
    return path


def build_probe_command(ffprobe: str, path: str) -> List[str]:
    """The ffprobe command for ``path``: metadata of the first audio stream,
    the container, and the timing of every packet of that stream."""
    return [
        ffprobe,
        # (ffprobe has no -nostdin; _run gives it /dev/null as stdin)
        "-v", "error",
        "-protocol_whitelist", "file",
        "-format_whitelist", ",".join(ALLOWED_DEMUXERS),
        "-select_streams", "a:0",
        "-show_entries",
        "stream=codec_type,codec_name,sample_rate,channels,duration"
        ":format=format_name,duration"
        ":packet=pts_time,duration_time",
        "-of", "json",
        f"file:{os.path.abspath(path)}",
    ]


def _run(command: Sequence[str], timeout: float) -> subprocess.CompletedProcess:
    """Run ffprobe without a shell. Separate so tests can replace it."""
    return subprocess.run(
        list(command), capture_output=True, text=True, timeout=timeout,
        check=False, stdin=subprocess.DEVNULL,
    )


def _number(value: Any) -> Optional[float]:
    """A finite float from ffprobe output, or None ("N/A", missing, malformed)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _positive_int(value: Any) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _measured_duration(packets: List[Dict[str, Any]]) -> Optional[float]:
    """End of the last packet (pts + duration), or None without timed packets."""
    end: Optional[float] = None
    for packet in packets:
        pts = _number(packet.get("pts_time"))
        if pts is None:
            continue
        stop = pts + max(_number(packet.get("duration_time")) or 0.0, 0.0)
        end = stop if end is None else max(end, stop)
    return end


def probe_audio(
    path: str,
    *,
    max_duration_seconds: float = MAX_AUDIO_DURATION_SECONDS,
    ffprobe_path: Optional[str] = None,
    timeout_seconds: float = PROBE_TIMEOUT_SECONDS,
    extension: Optional[str] = None,
) -> AudioProbe:
    """
    Check that ``path`` is a playable recording in an accepted container,
    with 0 < duration <= ``max_duration_seconds``. With ``extension`` (the
    lower-case extension of the uploaded name), the container must also be
    the one that extension states (EXTENSION_FORMATS).

    Raises:
        FormatMismatchError (422): the content is not the stated format.
        AudioToolsUnavailableError (503): ffprobe missing or not runnable.
        AudioProbeTimeoutError (503): ffprobe did not finish in time.
        NotAudioError (422): not an accepted container, or no audio stream.
        UnreadableAudioError (422): damaged or unreadable;
            TruncatedAudioError is a subtype.
        InvalidDurationError (422): no audio content (duration 0 or unknown).
        AudioTooLongError (422): longer than the limit.
    """
    ffprobe = ffprobe_path or find_ffprobe()
    command = build_probe_command(ffprobe, path)

    try:
        done = _run(command, timeout_seconds)
    except subprocess.TimeoutExpired:
        logger.warning("Audio check refused: ffprobe exceeded %.0f s", timeout_seconds)
        raise AudioProbeTimeoutError()
    except OSError as error:
        # Missing or not executable: the server's problem. The path stays out of the log.
        logger.error("Audio check unavailable: ffprobe could not be run (%s)", type(error).__name__)
        raise AudioToolsUnavailableError()

    if done.returncode != 0:
        stderr = done.stderr or ""
        # A container outside the allow-list (for example a playlist) is
        # not audio. Anything else - a damaged file, or one that is not
        # audio at all - looks the same to ffprobe ("Invalid data") and is
        # reported as unreadable.
        if "not on whitelist" in stderr:
            raise NotAudioError()
        # Only the exit status is logged: ffprobe's messages quote the path
        logger.info("Audio check refused: ffprobe exit status %s", done.returncode)
        raise UnreadableAudioError()

    try:
        report = json.loads(done.stdout or "")
    except ValueError:
        raise UnreadableAudioError()
    if not isinstance(report, dict):
        raise UnreadableAudioError()

    streams = [s for s in report.get("streams") or [] if s.get("codec_type", "audio") == "audio"]
    if not streams:
        raise NotAudioError()
    stream = streams[0]
    container = report.get("format") or {}

    codec = stream.get("codec_name")
    sample_rate = _positive_int(stream.get("sample_rate"))
    channels = _positive_int(stream.get("channels"))
    if not codec or sample_rate is None or channels is None:
        raise UnreadableAudioError()

    format_name = str(container.get("format_name") or "")
    if extension is not None and EXTENSION_FORMATS.get(extension) != format_name:
        raise FormatMismatchError(extension)

    measured = _measured_duration(report.get("packets") or [])
    if measured is None or measured <= 0:
        raise InvalidDurationError()

    declared = _number(stream.get("duration"))
    if declared is None:
        declared = _number(container.get("duration"))
    if declared is not None and declared > 0:
        margin = max(TRUNCATION_MARGIN_SECONDS, TRUNCATION_MARGIN_FRACTION * declared)
        if measured < declared - margin:
            raise TruncatedAudioError()

    if measured > max_duration_seconds:
        raise AudioTooLongError(measured, max_duration_seconds)

    return AudioProbe(
        duration_seconds=measured,
        codec=str(codec),
        sample_rate=sample_rate,
        channels=channels,
        format_name=format_name,
    )


# ── Step 3: conversion to 16 kHz mono WAV (background pipeline) ─────────────
#
# Used by services/pipeline.py before transcription, never by a request. The
# accepted original is only read; the converted copy is written to a private
# temporary file in the same folder, validated, and only then moved into
# place with os.replace (atomic on one filesystem). A failure, a timeout or a
# cancellation kills ffmpeg if it still runs and removes the temporary file.

CONVERTED_SAMPLE_RATE = 16000
CONVERTED_CHANNELS = 1
CONVERTED_SAMPLE_WIDTH = 2  # bytes: PCM signed 16-bit little-endian

# Temporary output of a conversion in progress. Never a case file name.
CONVERTING_PREFIX = ".converting-"
CONVERTING_SUFFIX = ".tmp"

# Upper bound on one conversion. Converting 10 minutes of audio takes a few
# seconds; this only stops a stuck or pathological run.
CONVERSION_TIMEOUT_SECONDS = 300.0


class AudioConversionError(Exception):
    """The recording could not be converted. ``code`` is the stable
    processing error code the pipeline stores; no message carries ffmpeg
    output, a path or exception text."""

    code = "audio_conversion_failed"


class AudioConversionTimeoutError(AudioConversionError):
    code = "audio_conversion_timeout"


class ConversionToolsUnavailableError(AudioConversionError):
    """ffmpeg is not installed or cannot be run: a server problem, not the recording's."""

    code = "audio_tools_unavailable"


def find_ffmpeg(configured: Optional[str] = None) -> str:
    """``configured`` (FFMPEG_PATH) or ffmpeg found on PATH; else
    ConversionToolsUnavailableError. Looked up per conversion, never at startup."""
    path = configured or shutil.which("ffmpeg")
    if not path:
        raise ConversionToolsUnavailableError()
    return path


def build_convert_command(ffmpeg: str, source: str, output: str) -> List[str]:
    """
    The ffmpeg command converting the first audio stream of ``source`` to a
    16 kHz mono PCM WAV at ``output``. Input is limited to local files and
    the accepted containers, as for ffprobe; metadata (which may carry the
    complainant's details from the recording device) is not copied, and the
    output is bit-exact (no encoder tag).
    """
    return [
        ffmpeg,
        "-nostdin", "-hide_banner",
        "-v", "error",
        "-protocol_whitelist", "file",
        "-format_whitelist", ",".join(ALLOWED_DEMUXERS),
        "-i", f"file:{os.path.abspath(source)}",
        "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-map_metadata", "-1",
        "-fflags", "+bitexact", "-flags:a", "+bitexact",
        "-ac", str(CONVERTED_CHANNELS),
        "-ar", str(CONVERTED_SAMPLE_RATE),
        "-c:a", "pcm_s16le",
        "-f", "wav",
        # -y: the output is this conversion's own, just reserved, temporary file
        "-y", f"file:{os.path.abspath(output)}",
    ]


def is_valid_converted(path: str) -> bool:
    """
    True when ``path`` is a complete 16 kHz mono 16-bit PCM WAV with at
    least one frame: the header is read and every frame it declares must be
    present (a truncated file is not valid). Never raises.
    """
    try:
        with wave.open(path, "rb") as reader:
            frames = reader.getnframes()
            if (reader.getframerate(), reader.getnchannels(), reader.getsampwidth(),
                    reader.getcomptype()) != (CONVERTED_SAMPLE_RATE, CONVERTED_CHANNELS,
                                              CONVERTED_SAMPLE_WIDTH, "NONE"):
                return False
            if frames <= 0:
                return False
            return len(reader.readframes(frames)) == frames * CONVERTED_SAMPLE_WIDTH * CONVERTED_CHANNELS
    except (OSError, EOFError, wave.Error):
        return False


async def _stop(process) -> None:
    """Kill ffmpeg if it still runs and reap it."""
    if process is None or process.returncode is not None:
        return
    try:
        process.kill()
    except ProcessLookupError:
        pass
    await process.wait()


async def convert_to_wav(
    source: str,
    output: str,
    *,
    ffmpeg_path: Optional[str] = None,
    timeout_seconds: float = CONVERSION_TIMEOUT_SECONDS,
) -> str:
    """
    Convert ``source`` to a validated 16 kHz mono WAV at ``output`` and
    return ``output``. ``source`` is never written. ``output`` is replaced
    only by a complete, validated file; until then it is left as it was.

    Runs ffmpeg as an asyncio subprocess (no shell, stdin closed, output
    discarded), so the event loop is never blocked.

    Raises:
        ConversionToolsUnavailableError: ffmpeg missing or not runnable.
        AudioConversionTimeoutError: ffmpeg did not finish in time (killed).
        AudioConversionError: ffmpeg failed, or its output is not a valid WAV.
        FileNotFoundError: ``source`` does not exist.
    """
    if not os.path.isfile(source):
        raise FileNotFoundError("recording not found")
    ffmpeg = find_ffmpeg(ffmpeg_path)

    folder = os.path.dirname(os.path.abspath(output))
    temporary = os.path.join(folder, f"{CONVERTING_PREFIX}{secrets.token_hex(16)}{CONVERTING_SUFFIX}")
    # O_EXCL: this conversion's own file; 0600: owner only
    os.close(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))

    process = None
    placed = False
    try:
        try:
            process = await asyncio.create_subprocess_exec(
                *build_convert_command(ffmpeg, source, temporary),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError:
            logger.error("Audio conversion unavailable: ffmpeg could not be started")
            raise ConversionToolsUnavailableError() from None

        try:
            await asyncio.wait_for(process.wait(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            logger.warning("Audio conversion stopped: ffmpeg exceeded %.0f s", timeout_seconds)
            raise AudioConversionTimeoutError() from None

        if process.returncode != 0:
            # Only the exit status is logged: ffmpeg's messages quote the path
            logger.info("Audio conversion failed: ffmpeg exit status %s", process.returncode)
            raise AudioConversionError()

        if not await asyncio.to_thread(is_valid_converted, temporary):
            logger.info("Audio conversion failed: the output is not a valid 16 kHz mono WAV")
            raise AudioConversionError()

        os.replace(temporary, output)
        placed = True
        return output
    finally:
        # Every path that did not place the file, including cancellation and
        # timeout: stop ffmpeg if it still runs, then remove its output. The
        # removal happens even if this task is cancelled again meanwhile.
        try:
            if process is not None and process.returncode is None:
                await asyncio.shield(_stop(process))
        finally:
            if not placed:
                discard(temporary)


# ── Formatting ──────────────────────────────────────────────────────────────

def _format_size(size_bytes: int) -> str:
    mib = size_bytes / (1024 * 1024)
    return f"{mib:g} MB" if mib >= 1 else f"{size_bytes} bytes"


def _format_duration(seconds: float) -> str:
    total = int(round(seconds))
    minutes, secs = divmod(total, 60)
    return f"{minutes} min {secs:02d} s" if minutes else f"{secs} s"
