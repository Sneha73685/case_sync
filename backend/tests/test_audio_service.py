"""
Tests for services/audio.py (C7 hardened upload intake, step 1).

Unit tests run everywhere: storage is exercised with an in-memory fake
upload, and ffprobe is replaced by canned results. Integration tests probe
real files generated with ffmpeg from synthetic tones and are skipped when
ffmpeg or ffprobe is not installed. No real recording is used.
"""

import asyncio
import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from services import audio
from services.audio import (
    ALLOWED_DEMUXERS, AudioProbe, AudioProbeTimeoutError, AudioToolsUnavailableError,
    AudioTooLongError, AudioValidationError, EmptyUploadError, INCOMING_PREFIX, INCOMING_SUFFIX,
    InvalidDurationError, NotAudioError, TruncatedAudioError, UnreadableAudioError,
    UploadTooLargeError, build_probe_command, discard, probe_audio, save_upload_stream,
)


# ── Helpers ─────────────────────────────────────────────────────────────────

class FakeUpload:
    """Minimal stand-in for UploadFile: async read(size) over given bytes."""

    def __init__(self, data: bytes, fail_after: int = None):
        self.data = data
        self.pos = 0
        self.reads = []
        self.fail_after = fail_after

    async def read(self, size: int = -1) -> bytes:
        if self.fail_after is not None and self.pos >= self.fail_after:
            raise ConnectionResetError("client went away")
        self.reads.append(size)
        chunk = self.data[self.pos:self.pos + size]
        self.pos += len(chunk)
        return chunk


def save(data, dest, **kwargs):
    return asyncio.run(save_upload_stream(FakeUpload(data), str(dest), **kwargs))


def leftovers(directory):
    return sorted(os.listdir(directory)) if os.path.isdir(directory) else []


def fake_run(monkeypatch, *, stdout="", stderr="", returncode=0, raises=None):
    seen = []

    def run(command, timeout):
        seen.append((list(command), timeout))
        if raises is not None:
            raise raises
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(audio, "_run", run)
    return seen


def report(*, codec="pcm_s16le", sample_rate="16000", channels=1, stream_duration="2.000000",
           format_duration="2.000000", format_name="wav", packets=None, streams=None):
    if packets is None:
        packets = [{"pts_time": f"{i * 0.5:.6f}", "duration_time": "0.500000"} for i in range(4)]
    if streams is None:
        streams = [{"codec_type": "audio", "codec_name": codec, "sample_rate": sample_rate,
                    "channels": channels, "duration": stream_duration}]
    return json.dumps({"packets": packets, "streams": streams,
                       "format": {"format_name": format_name, "duration": format_duration}})


def probe_with(monkeypatch, stdout, **kwargs):
    fake_run(monkeypatch, stdout=stdout)
    return probe_audio("/x/rec.wav", ffprobe_path="/usr/bin/ffprobe", **kwargs)


# ── save_upload_stream ──────────────────────────────────────────────────────

def test_stores_exact_bytes_and_sha256_in_chunks(tmp_path):
    data = os.urandom(10_000)
    upload = FakeUpload(data)
    stored = asyncio.run(save_upload_stream(upload, str(tmp_path), max_bytes=20_000, chunk_size=4096))

    with open(stored.path, "rb") as handle:
        assert handle.read() == data
    assert stored.size_bytes == len(data)
    assert stored.sha256 == hashlib.sha256(data).hexdigest()
    # Streamed: never one read of the whole body
    assert upload.reads and all(size == 4096 for size in upload.reads)


def test_temporary_file_is_private_and_never_named_like_a_case_file(tmp_path):
    stored = save(b"abc", tmp_path, max_bytes=10)
    name = os.path.basename(stored.path)

    assert os.path.dirname(stored.path) == str(tmp_path)
    assert name.startswith(INCOMING_PREFIX) and name.endswith(INCOMING_SUFFIX)
    assert stat.S_IMODE(os.stat(stored.path).st_mode) == 0o600


def test_each_upload_gets_its_own_file(tmp_path):
    first = save(b"one", tmp_path, max_bytes=10)
    second = save(b"two", tmp_path, max_bytes=10)
    assert first.path != second.path


def test_file_of_exactly_the_limit_is_accepted(tmp_path):
    stored = save(b"x" * 100, tmp_path, max_bytes=100, chunk_size=7)
    assert stored.size_bytes == 100


def test_over_the_limit_is_refused_with_413_and_nothing_is_left(tmp_path):
    upload = FakeUpload(b"x" * 1000)
    with pytest.raises(UploadTooLargeError) as caught:
        asyncio.run(save_upload_stream(upload, str(tmp_path), max_bytes=100, chunk_size=64))

    assert caught.value.status_code == 413
    assert caught.value.code == "upload_too_large"
    assert leftovers(tmp_path) == []
    # Reading stopped at the chunk that crossed the limit
    assert upload.pos <= 100 + 64


def test_default_limit_is_the_configured_max_upload_size(tmp_path, monkeypatch):
    monkeypatch.setattr(audio.settings, "MAX_UPLOAD_SIZE", 5)
    with pytest.raises(UploadTooLargeError) as caught:
        save(b"123456", tmp_path)
    assert caught.value.max_bytes == 5


def test_size_message_names_the_limit_and_nothing_else(tmp_path):
    with pytest.raises(UploadTooLargeError) as caught:
        save(b"x" * 11, tmp_path, max_bytes=10)
    assert "10 bytes" in caught.value.message
    assert str(tmp_path) not in caught.value.message

    assert "50 MB" in UploadTooLargeError(50 * 1024 * 1024).message


def test_empty_upload_is_refused_with_422_and_nothing_is_left(tmp_path):
    with pytest.raises(EmptyUploadError) as caught:
        save(b"", tmp_path, max_bytes=10)
    assert caught.value.status_code == 422
    assert leftovers(tmp_path) == []


def test_a_failing_read_leaves_nothing_and_propagates(tmp_path):
    upload = FakeUpload(b"x" * 100, fail_after=10)
    with pytest.raises(ConnectionResetError):
        asyncio.run(save_upload_stream(upload, str(tmp_path), max_bytes=1000, chunk_size=10))
    assert leftovers(tmp_path) == []


def test_destination_directory_is_created(tmp_path):
    stored = save(b"abc", tmp_path / "new" / "dir", max_bytes=10)
    assert os.path.exists(stored.path)


@pytest.mark.parametrize("kwargs", [{"max_bytes": 0}, {"max_bytes": 10, "chunk_size": 0}])
def test_invalid_settings_are_programming_errors(tmp_path, kwargs):
    with pytest.raises(ValueError):
        save(b"abc", tmp_path, **kwargs)
    assert leftovers(tmp_path) == []


def test_discard_removes_and_tolerates_missing_files(tmp_path):
    stored = save(b"abc", tmp_path, max_bytes=10)
    discard(stored.path)
    assert leftovers(tmp_path) == []
    discard(stored.path)   # already gone: no error
    discard(None)


# ── probe_audio: command ────────────────────────────────────────────────────

def test_probe_command_is_hardened(tmp_path):
    command = build_probe_command("/usr/bin/ffprobe", "rec.wav")

    assert command[0] == "/usr/bin/ffprobe"
    assert "-nostdin" not in command   # an ffmpeg option; ffprobe refuses it
    assert command[command.index("-protocol_whitelist") + 1] == "file"
    assert command[command.index("-format_whitelist") + 1] == ",".join(ALLOWED_DEMUXERS)
    for unsafe in ("concat", "hls", "applehttp", "image2", "lavfi", "tee"):
        assert unsafe not in ALLOWED_DEMUXERS
    # The path is the last argument, absolute, behind the file: protocol
    assert command[-1] == f"file:{os.path.abspath('rec.wav')}"


def test_probe_runs_without_a_shell_and_with_the_timeout(monkeypatch):
    seen = fake_run(monkeypatch, stdout=report())
    probe_audio("/x/rec.wav", ffprobe_path="/usr/bin/ffprobe", timeout_seconds=7)
    assert seen[0][1] == 7
    assert isinstance(seen[0][0], list)


# ── probe_audio: results and refusals (canned ffprobe output) ───────────────

def test_valid_recording_returns_its_properties(monkeypatch):
    probe = probe_with(monkeypatch, report(codec="mp3", sample_rate="44100", channels=2,
                                           format_name="mp3"))
    assert probe == AudioProbe(duration_seconds=2.0, codec="mp3", sample_rate=44100,
                               channels=2, format_name="mp3")


def test_duration_comes_from_packets_when_the_header_has_none(monkeypatch):
    probe = probe_with(monkeypatch, report(stream_duration="N/A", format_duration="N/A"))
    assert probe.duration_seconds == 2.0


def test_container_duration_is_used_when_the_stream_has_none(monkeypatch):
    # WebM: the stream states no duration; a container stating 4 s while
    # the packets end at 2 s is a truncated file
    with pytest.raises(TruncatedAudioError):
        probe_with(monkeypatch, report(stream_duration="N/A", format_duration="4.0"))


def test_small_container_rounding_is_not_truncation(monkeypatch):
    probe = probe_with(monkeypatch, report(stream_duration="2.3"))
    assert probe.duration_seconds == 2.0


def test_truncated_recording_is_refused(monkeypatch):
    with pytest.raises(TruncatedAudioError) as caught:
        probe_with(monkeypatch, report(stream_duration="60.0"))
    assert caught.value.status_code == 422
    assert isinstance(caught.value, UnreadableAudioError)


def test_exactly_the_maximum_duration_is_accepted(monkeypatch):
    packets = [{"pts_time": "0", "duration_time": "600.0"}]
    probe = probe_with(monkeypatch, report(stream_duration="600.0", packets=packets))
    assert probe.duration_seconds == 600.0


def test_over_the_maximum_duration_is_refused(monkeypatch):
    packets = [{"pts_time": "0", "duration_time": "660.0"}]
    with pytest.raises(AudioTooLongError) as caught:
        probe_with(monkeypatch, report(stream_duration="660.0", packets=packets))
    assert caught.value.status_code == 422
    assert caught.value.message.startswith("The recording is 11 min 00 s long; the maximum is 10 min 00 s")


def test_maximum_duration_is_configurable(monkeypatch):
    with pytest.raises(AudioTooLongError):
        probe_with(monkeypatch, report(), max_duration_seconds=1.5)


@pytest.mark.parametrize("packets", [
    [],
    [{"pts_time": "N/A", "duration_time": "N/A"}],
    [{"pts_time": "0.000000", "duration_time": "0.000000"}],
])
def test_no_audio_content_is_refused(monkeypatch, packets):
    with pytest.raises(InvalidDurationError) as caught:
        probe_with(monkeypatch, report(packets=packets, stream_duration="0", format_duration="0"))
    assert caught.value.status_code == 422


def test_no_audio_stream_is_not_audio(monkeypatch):
    with pytest.raises(NotAudioError):
        probe_with(monkeypatch, report(streams=[], packets=[]))


def test_a_video_stream_is_not_audio(monkeypatch):
    streams = [{"codec_type": "video", "codec_name": "h264"}]
    with pytest.raises(NotAudioError):
        probe_with(monkeypatch, report(streams=streams))


@pytest.mark.parametrize("field,value", [
    ("codec", ""), ("sample_rate", "N/A"), ("sample_rate", "0"), ("channels", 0),
])
def test_incomplete_stream_metadata_is_unreadable(monkeypatch, field, value):
    with pytest.raises(UnreadableAudioError):
        probe_with(monkeypatch, report(**{field: value}))


@pytest.mark.parametrize("stdout", ["", "not json", "[]", "null"])
def test_malformed_ffprobe_output_is_unreadable(monkeypatch, stdout):
    with pytest.raises(UnreadableAudioError):
        probe_with(monkeypatch, stdout)


def test_container_outside_the_allow_list_is_not_audio(monkeypatch):
    fake_run(monkeypatch, returncode=1,
             stderr="[concat @ 0x1] Format not on whitelist 'wav,mp3'\nfile:/x: Invalid argument")
    with pytest.raises(NotAudioError):
        probe_audio("/x/rec.mp3", ffprobe_path="/usr/bin/ffprobe")


def test_ffprobe_failure_is_unreadable_and_never_quotes_ffprobe(monkeypatch, caplog):
    fake_run(monkeypatch, returncode=1,
             stderr="file:/secret/case/path.m4a: Invalid data found when processing input")
    with pytest.raises(UnreadableAudioError) as caught:
        probe_audio("/secret/case/path.m4a", ffprobe_path="/usr/bin/ffprobe")
    assert "/secret" not in caught.value.message
    assert "/secret" not in caplog.text


def test_timeout_is_a_server_error(monkeypatch):
    fake_run(monkeypatch, raises=subprocess.TimeoutExpired(cmd="ffprobe", timeout=1))
    with pytest.raises(AudioProbeTimeoutError) as caught:
        probe_audio("/x/rec.wav", ffprobe_path="/usr/bin/ffprobe")
    assert caught.value.status_code == 503
    # Not a verdict on the file: never reported as invalid audio
    assert not isinstance(caught.value, AudioValidationError)


def test_ffprobe_that_cannot_run_is_a_server_error(monkeypatch):
    fake_run(monkeypatch, raises=FileNotFoundError("/usr/bin/ffprobe"))
    with pytest.raises(AudioToolsUnavailableError) as caught:
        probe_audio("/x/rec.wav", ffprobe_path="/usr/bin/ffprobe")
    assert caught.value.status_code == 503
    assert not isinstance(caught.value, AudioValidationError)


def test_missing_ffprobe_is_a_server_error(monkeypatch):
    monkeypatch.setattr(audio.shutil, "which", lambda name: None)
    with pytest.raises(AudioToolsUnavailableError):
        probe_audio("/x/rec.wav")


def test_every_refusal_has_a_stable_code_and_api_status():
    for error in (AudioToolsUnavailableError(), EmptyUploadError(), NotAudioError(),
                  UnreadableAudioError(), TruncatedAudioError(), AudioProbeTimeoutError(),
                  InvalidDurationError(), UploadTooLargeError(10), AudioTooLongError(700, 600)):
        assert error.code and error.message
        assert error.status_code in (413, 422, 503)


# ── Integration: real files from ffmpeg (skipped without ffmpeg) ────────────

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg/ffprobe not installed")


def _ffmpeg(*args):
    subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", *args], check=True, timeout=120)


def _tone(path, seconds=2, extra=(), sample_rate=None):
    source = f"sine=frequency=440:duration={seconds}"
    if sample_rate:
        source += f":sample_rate={sample_rate}"
    _ffmpeg("-f", "lavfi", "-i", source, *extra, str(path))
    return str(path)


@pytest.fixture(scope="module")
def fixtures(tmp_path_factory):
    if not (FFMPEG and FFPROBE):
        pytest.skip("ffmpeg/ffprobe not installed")
    root = tmp_path_factory.mktemp("audio-fixtures")
    files = {
        "wav": _tone(root / "tone.wav"),
        "mp3": _tone(root / "tone.mp3"),
        "m4a": _tone(root / "tone.m4a", extra=("-c:a", "aac")),
        "webm": _tone(root / "tone.webm", extra=("-c:a", "libopus")),
        "ogg": _tone(root / "tone.ogg", extra=("-c:a", "libopus")),
        "flac": _tone(root / "tone.flac"),
        # 11 minutes, kept small with a low sample rate and bit rate
        "long": _tone(root / "long.ogg", seconds=660, sample_rate=8000,
                      extra=("-c:a", "libopus", "-b:a", "6k")),
    }
    for name, source in (("trunc.mp3", files["mp3"]), ("trunc.m4a", files["m4a"])):
        with open(source, "rb") as handle:
            data = handle.read()
        target = root / name
        target.write_bytes(data[: len(data) // 2])
        files[name] = str(target)
    (root / "text.mp3").write_text("not audio at all\n")
    files["text"] = str(root / "text.mp3")
    (root / "concat.mp3").write_text("ffconcat version 1.0\nfile 'tone.wav'\n")
    files["concat"] = str(root / "concat.mp3")
    (root / "playlist.mp3").write_text("#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1:9/x.mp3\n")
    files["playlist"] = str(root / "playlist.mp3")
    return files


@needs_ffmpeg
@pytest.mark.parametrize("name,codec", [
    ("wav", "pcm_s16le"), ("mp3", "mp3"), ("m4a", "aac"),
    ("webm", "opus"), ("ogg", "opus"), ("flac", "flac"),
])
def test_real_recordings_are_accepted(fixtures, name, codec):
    probe = probe_audio(fixtures[name])
    assert probe.codec == codec
    assert probe.channels == 1
    assert probe.sample_rate > 0
    assert 1.9 <= probe.duration_seconds <= 2.1


@needs_ffmpeg
def test_real_truncated_mp3_is_refused(fixtures):
    with pytest.raises(TruncatedAudioError):
        probe_audio(fixtures["trunc.mp3"])


@needs_ffmpeg
def test_real_truncated_m4a_is_refused(fixtures):
    with pytest.raises(UnreadableAudioError):
        probe_audio(fixtures["trunc.m4a"])


@needs_ffmpeg
def test_real_text_file_named_mp3_is_refused(fixtures):
    with pytest.raises(UnreadableAudioError):
        probe_audio(fixtures["text"])


@needs_ffmpeg
def test_real_concat_playlist_is_not_audio(fixtures):
    with pytest.raises(NotAudioError):
        probe_audio(fixtures["concat"])


@needs_ffmpeg
def test_real_hls_playlist_is_refused_without_network(fixtures):
    with pytest.raises(AudioValidationError):
        probe_audio(fixtures["playlist"])


@needs_ffmpeg
def test_real_eleven_minute_recording_is_refused(fixtures):
    with pytest.raises(AudioTooLongError) as caught:
        probe_audio(fixtures["long"])
    assert 659 <= caught.value.duration_seconds <= 661


@needs_ffmpeg
def test_stored_upload_can_be_probed(fixtures, tmp_path):
    with open(fixtures["wav"], "rb") as handle:
        data = handle.read()
    stored = save(data, tmp_path, max_bytes=len(data))
    try:
        assert probe_audio(stored.path).codec == "pcm_s16le"
        assert stored.sha256 == hashlib.sha256(data).hexdigest()
    finally:
        discard(stored.path)


# ── Extension and content must agree (C7 step 4 follow-up) ──────────────────

def test_every_accepted_extension_states_a_container():
    from services.case_files import AUDIO_EXTENSIONS

    assert set(audio.EXTENSION_FORMATS) == set(AUDIO_EXTENSIONS)
    assert all(fmt.split(",")[0] in ALLOWED_DEMUXERS for fmt in audio.EXTENSION_FORMATS.values())


@pytest.mark.parametrize("extension, format_name", [
    (".wav", "wav"), (".mp3", "mp3"), (".m4a", "mov,mp4,m4a,3gp,3g2,mj2"),
    (".mp4", "mov,mp4,m4a,3gp,3g2,mj2"), (".webm", "matroska,webm"), (".ogg", "ogg"),
    (".flac", "flac"),
])
def test_content_in_the_stated_format_is_accepted(monkeypatch, extension, format_name):
    probe = probe_with(monkeypatch, report(format_name=format_name), extension=extension)
    assert probe.format_name == format_name


@pytest.mark.parametrize("extension, format_name", [
    (".mp3", "wav"), (".wav", "mp3"), (".webm", "mov,mp4,m4a,3gp,3g2,mj2"), (".m4a", "ogg"),
    (".ogg", "matroska,webm"), (".flac", "wav"), (".exe", "wav"),
])
def test_content_in_another_format_is_refused(monkeypatch, extension, format_name):
    with pytest.raises(audio.FormatMismatchError) as caught:
        probe_with(monkeypatch, report(format_name=format_name), extension=extension)
    assert caught.value.status_code == 422
    assert extension in caught.value.message
    assert isinstance(caught.value, AudioValidationError)


def test_without_an_extension_the_format_is_not_compared(monkeypatch):
    assert probe_with(monkeypatch, report(format_name="ogg")).format_name == "ogg"


@needs_ffmpeg
@pytest.mark.parametrize("name, extension", [
    ("wav", ".mp3"), ("mp3", ".wav"), ("m4a", ".webm"), ("ogg", ".flac"), ("flac", ".ogg"),
])
def test_real_content_under_another_extension_is_refused(fixtures, name, extension):
    with pytest.raises(audio.FormatMismatchError):
        probe_audio(fixtures[name], extension=extension)


@needs_ffmpeg
@pytest.mark.parametrize("name, extension", [
    ("wav", ".wav"), ("mp3", ".mp3"), ("m4a", ".m4a"), ("m4a", ".mp4"), ("webm", ".webm"),
    ("ogg", ".ogg"), ("flac", ".flac"),
])
def test_real_content_under_its_own_extension_is_accepted(fixtures, name, extension):
    assert probe_audio(fixtures[name], extension=extension).duration_seconds > 0


# ── Conversion to 16 kHz mono WAV ───────────────────────────────────────────

from services.audio import (  # noqa: E402
    AudioConversionError, AudioConversionTimeoutError, ConversionToolsUnavailableError,
    build_convert_command, convert_to_wav, is_valid_converted,
)


def _wav(path, rate=16000, channels=1, width=2, frames=1600):
    import wave

    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(width)
        writer.setframerate(rate)
        writer.writeframes(b"\x01" * (frames * channels * width))
    return str(path)


def _script(tmp_path, name, body):
    """A stand-in "ffmpeg" executable (a POSIX shell script) for failure tests."""
    path = tmp_path / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o700)
    return str(path)


def converting_leftovers(folder):
    return [n for n in os.listdir(folder) if n.startswith(audio.CONVERTING_PREFIX)]


def convert(source, output, **kwargs):
    return asyncio.run(convert_to_wav(str(source), str(output), **kwargs))


def test_a_complete_16k_mono_wav_is_valid(tmp_path):
    assert is_valid_converted(_wav(tmp_path / "ok.wav"))


@pytest.mark.parametrize("kwargs", [
    {"rate": 8000}, {"rate": 44100}, {"channels": 2}, {"width": 1}, {"frames": 0},
])
def test_other_wavs_are_not_valid_conversions(tmp_path, kwargs):
    assert not is_valid_converted(_wav(tmp_path / "other.wav", **kwargs))


def test_truncated_empty_missing_or_non_wav_files_are_not_valid(tmp_path):
    data = (tmp_path / "ok.wav")
    _wav(data, frames=16000)
    truncated = tmp_path / "truncated.wav"
    truncated.write_bytes(data.read_bytes()[:-1000])
    (tmp_path / "empty.wav").write_bytes(b"")
    (tmp_path / "text.wav").write_text("not a wav")

    for name in ("truncated.wav", "empty.wav", "text.wav", "missing.wav"):
        assert not is_valid_converted(str(tmp_path / name)), name


def test_the_convert_command_is_hardened():
    command = build_convert_command("/usr/bin/ffmpeg", "orig.m4a", "out.tmp")

    assert command[0] == "/usr/bin/ffmpeg"
    assert "-nostdin" in command
    assert command[command.index("-protocol_whitelist") + 1] == "file"
    assert command[command.index("-format_whitelist") + 1] == ",".join(ALLOWED_DEMUXERS)
    assert command[command.index("-i") + 1] == f"file:{os.path.abspath('orig.m4a')}"
    assert command[command.index("-map_metadata") + 1] == "-1"  # device metadata is not copied
    assert (command[command.index("-ar") + 1], command[command.index("-ac") + 1]) == ("16000", "1")
    assert command[command.index("-c:a") + 1] == "pcm_s16le"
    assert command[-1] == f"file:{os.path.abspath('out.tmp')}"


def test_a_missing_ffmpeg_is_tools_unavailable(tmp_path, monkeypatch):
    source = _wav(tmp_path / "orig.wav")
    monkeypatch.setattr(audio.shutil, "which", lambda name: None)
    with pytest.raises(ConversionToolsUnavailableError) as caught:
        convert(source, tmp_path / "out.16k.wav")
    assert caught.value.code == "audio_tools_unavailable"

    with pytest.raises(ConversionToolsUnavailableError):
        convert(source, tmp_path / "out.16k.wav", ffmpeg_path=str(tmp_path / "no-such-ffmpeg"))
    assert not (tmp_path / "out.16k.wav").exists()
    assert converting_leftovers(tmp_path) == []


def test_a_missing_source_is_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        convert(tmp_path / "gone.wav", tmp_path / "out.16k.wav", ffmpeg_path="/unused")
    assert converting_leftovers(tmp_path) == []


def test_a_timeout_kills_ffmpeg_and_removes_its_output(tmp_path):
    pid_file = tmp_path / "pid"
    fake = _script(tmp_path, "slow-ffmpeg", f"echo $$ > {pid_file}\nexec sleep 30\n")
    source = _wav(tmp_path / "orig.wav")
    before = Path(source).read_bytes()

    with pytest.raises(AudioConversionTimeoutError) as caught:
        # Long enough for the stand-in to start and record its process id
        convert(source, tmp_path / "out.16k.wav", ffmpeg_path=fake, timeout_seconds=2.0)

    assert caught.value.code == "audio_conversion_timeout"
    assert not (tmp_path / "out.16k.wav").exists()
    assert converting_leftovers(tmp_path) == []
    assert Path(source).read_bytes() == before
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)  # the process was killed and reaped


def test_cancellation_kills_ffmpeg_and_removes_its_output(tmp_path):
    pid_file = tmp_path / "pid"
    fake = _script(tmp_path, "slow-ffmpeg", f"echo $$ > {pid_file}\nexec sleep 30\n")
    source = _wav(tmp_path / "orig.wav")

    async def scenario():
        task = asyncio.create_task(convert_to_wav(source, str(tmp_path / "out.16k.wav"),
                                                  ffmpeg_path=fake, timeout_seconds=60))
        for _ in range(200):
            if pid_file.exists() and pid_file.read_text().strip():
                break
            await asyncio.sleep(0.01)
        assert converting_leftovers(tmp_path)  # in progress: its temporary output exists
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    assert not (tmp_path / "out.16k.wav").exists()
    assert converting_leftovers(tmp_path) == []
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_a_failing_ffmpeg_leaves_no_output(tmp_path):
    fake = _script(tmp_path, "failing-ffmpeg", "exit 1\n")
    with pytest.raises(AudioConversionError) as caught:
        convert(_wav(tmp_path / "orig.wav"), tmp_path / "out.16k.wav", ffmpeg_path=fake)
    assert caught.value.code == "audio_conversion_failed"
    assert not (tmp_path / "out.16k.wav").exists()
    assert converting_leftovers(tmp_path) == []


def test_partial_output_is_removed_and_never_placed(tmp_path):
    # Exits 0 but writes only the start of a WAV into its output argument
    fake = _script(tmp_path, "partial-ffmpeg",
                   'for a; do last="$a"; done\nprintf "RIFF\\044\\000\\000\\000WAVEfmt " > "${last#file:}"\n')
    with pytest.raises(AudioConversionError):
        convert(_wav(tmp_path / "orig.wav"), tmp_path / "out.16k.wav", ffmpeg_path=fake)
    assert not (tmp_path / "out.16k.wav").exists()
    assert converting_leftovers(tmp_path) == []


def test_a_failed_conversion_never_touches_an_existing_output(tmp_path):
    existing = _wav(tmp_path / "out.16k.wav", frames=800)
    before = Path(existing).read_bytes()
    fake = _script(tmp_path, "failing-ffmpeg", "exit 1\n")

    with pytest.raises(AudioConversionError):
        convert(_wav(tmp_path / "orig.wav"), existing, ffmpeg_path=fake)

    assert Path(existing).read_bytes() == before


def test_conversion_errors_carry_no_detail():
    for error in (AudioConversionError(), AudioConversionTimeoutError(),
                  ConversionToolsUnavailableError()):
        assert str(error) == ""
        assert not isinstance(error, audio.AudioIntakeError)  # never an upload answer


@needs_ffmpeg
@pytest.mark.parametrize("name", ["wav", "mp3", "m4a", "webm", "ogg", "flac"])
def test_real_conversion_makes_a_16k_mono_wav_and_keeps_the_original(fixtures, tmp_path, name):
    import wave

    original = fixtures[name]
    before = hashlib.sha256(Path(original).read_bytes()).hexdigest()
    output = tmp_path / "case.16k.wav"

    assert convert(original, output) == str(output)

    assert is_valid_converted(str(output))
    with wave.open(str(output)) as reader:
        assert (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) == (16000, 1, 2)
        assert 1.9 <= reader.getnframes() / 16000 <= 2.1
    assert hashlib.sha256(Path(original).read_bytes()).hexdigest() == before
    assert converting_leftovers(tmp_path) == []


@needs_ffmpeg
def test_real_conversion_replaces_an_invalid_output(fixtures, tmp_path):
    output = tmp_path / "case.16k.wav"
    output.write_bytes(b"left from an interrupted run")
    convert(fixtures["wav"], output)
    assert is_valid_converted(str(output))


@needs_ffmpeg
@pytest.mark.parametrize("name", ["text", "concat", "trunc.m4a"])
def test_real_malformed_sources_fail_without_output(fixtures, tmp_path, name):
    output = tmp_path / "case.16k.wav"
    with pytest.raises(AudioConversionError) as caught:
        convert(fixtures[name], output)
    assert type(caught.value) is AudioConversionError
    assert not output.exists()
    assert converting_leftovers(tmp_path) == []
