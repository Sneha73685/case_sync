"""
Conversion of accepted recordings to 16 kHz mono WAV in the background
pipeline (C7 step 4): before transcription, reuse on retry, failure codes,
the original left untouched, and case deletion of both files.

Speech-to-text and extraction are fakes. The conversion is the conftest stub
(a valid WAV of silence) unless a test is marked ``real_audio_conversion``;
real conversions use synthetic tones made with ffmpeg and are skipped
without it. Everything is synthetic, in the isolated test database and
upload folder.
"""

import asyncio
import hashlib
import os
import shutil
import subprocess
import time
import uuid
import wave
from pathlib import Path

import pytest

from conftest import INTAKE_FORM, write_converted_wav
from core.config import settings
from database import SessionLocal
from models.models import Case, LanguageEnum, Transcript
from services import pipeline
from services.audio import (
    AudioConversionError, AudioConversionTimeoutError, ConversionToolsUnavailableError,
    is_valid_converted,
)
from services.case_files import STAGED_SUFFIX, converted_audio_path, find_case_files
from services.ner_service import ner_service
from services.pipeline import (
    AUDIO_CONVERSION_FAILED, AUDIO_CONVERSION_TIMEOUT, AUDIO_MISSING, AUDIO_TOOLS_UNAVAILABLE,
    PROCESSING_ERROR_MESSAGES, mark_queued, process_case, stored_audio_path,
)
from services.whisper_service import AsrTimeoutError, whisper_service

ORIGINAL = b"synthetic original recording bytes"
STATEMENT = "My name is Asha Verma. It happened near Lakeview Market."


# ── Fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def fresh_lock(monkeypatch):
    monkeypatch.setattr(pipeline, "PROCESSING_LOCK", asyncio.Lock())


@pytest.fixture()
def new_case():
    """``new_case(extension=".wav", content=ORIGINAL)``: a queued case with its original recording."""
    created = []

    def make(extension=".wav", content=ORIGINAL):
        with SessionLocal() as session:
            case = Case(language=LanguageEnum.ENGLISH)
            session.add(case)
            session.flush()
            mark_queued(case)
            session.commit()
            case_id = case.id
        path = Path(settings.UPLOAD_DIR) / f"{case_id}{extension}"
        path.parent.mkdir(parents=True, exist_ok=True)
        if content is not None:
            path.write_bytes(content)
        created.append(case_id)
        return case_id

    yield make
    # Files only, as in test_pipeline.py: the synthetic rows stay in the test database
    for case_id in created:
        for name in os.listdir(settings.UPLOAD_DIR):
            if name.startswith(str(case_id)):
                os.remove(os.path.join(settings.UPLOAD_DIR, name))


@pytest.fixture()
def fakes(monkeypatch):
    """Fake speech-to-text and extraction. Records what transcription was given."""
    seen = {"transcribed": [], "converted_at_transcription": [], "status_at_transcription": [],
            "fail_transcription": None}

    async def transcribe(path, language=None):
        seen["transcribed"].append(Path(path).name)
        seen["converted_at_transcription"].append(is_valid_converted(path))
        case_id = uuid.UUID(Path(path).name.split(".")[0])
        with SessionLocal() as session:
            seen["status_at_transcription"].append(session.get(Case, case_id).processing_status)
        if seen["fail_transcription"] is not None:
            raise seen["fail_transcription"]
        return {"text": STATEMENT, "language": "en", "confidence": 0.9, "duration": 2.0,
                "word_count": 9, "service": "deepgram", "model": "nova-2",
                "reported_language": "en", "requested_language": None}

    async def extract(text, language="en"):
        return {"person_names": [], "locations": [], "dates": [], "incident": text,
                "raw_entities": []}

    monkeypatch.setattr(whisper_service, "transcribe", transcribe)
    monkeypatch.setattr(ner_service, "extract_entities", extract)
    return seen


def run(case_id):
    return asyncio.run(process_case(case_id))


def requeue(case_id):
    """What a retry does before scheduling process_case (routes/cases.py)."""
    with SessionLocal() as session:
        mark_queued(session.get(Case, case_id))
        session.commit()


def state(case_id):
    with SessionLocal() as session:
        case = session.get(Case, case_id)
        transcripts = session.query(Transcript).filter(Transcript.case_id == case_id).count()
        return case.processing_status, case.processing_error_code, case.processing_attempts, transcripts


def original_path(case_id, extension=".wav"):
    return Path(settings.UPLOAD_DIR) / f"{case_id}{extension}"


def converting_leftovers():
    return [n for n in os.listdir(settings.UPLOAD_DIR) if n.startswith(".converting-")]


# ── Before transcription, from the original, which stays untouched ─────────

def test_the_recording_is_converted_before_transcription_which_uses_the_copy(
        new_case, fakes, conversions):
    case_id = new_case(extension=".m4a")

    assert run(case_id) == "ready"

    converted = converted_audio_path(case_id)
    assert conversions == [(str(original_path(case_id, ".m4a")), converted)]
    assert fakes["transcribed"] == [f"{case_id}.16k.wav"]
    assert fakes["converted_at_transcription"] == [True]  # complete before ASR started
    assert fakes["status_at_transcription"] == ["transcribing"]  # no new processing state
    assert is_valid_converted(converted)
    # The original is byte-for-byte unchanged, and the transcript names it
    assert original_path(case_id, ".m4a").read_bytes() == ORIGINAL
    with SessionLocal() as session:
        v1 = session.query(Transcript).filter(Transcript.case_id == case_id).one()
        assert v1.audio_filename == f"{case_id}.m4a"


def test_the_converted_copy_is_never_taken_for_the_original(new_case, fakes, conversions):
    case_id = new_case(content=None)  # no original recording ...
    write_converted_wav(converted_audio_path(case_id))  # ... only a converted copy

    assert stored_audio_path(case_id) is None
    assert run(case_id) == "failed"
    assert state(case_id)[:2] == ("failed", AUDIO_MISSING)
    assert conversions == [] and fakes["transcribed"] == []


def test_a_case_that_already_has_its_transcript_is_not_converted(new_case, fakes, conversions):
    case_id = new_case()
    run(case_id)
    assert len(conversions) == 1

    # An extraction-only resume (version 1 exists) needs no audio
    os.remove(converted_audio_path(case_id))
    requeue(case_id)
    assert run(case_id) == "ready"
    assert len(conversions) == 1
    assert not os.path.exists(converted_audio_path(case_id))


# ── Retry: reuse a valid copy, regenerate a missing, invalid or stale one ──

def _fail_once_then_retry(case_id, fakes, between=None):
    fakes["fail_transcription"] = AsrTimeoutError()
    assert run(case_id) == "failed"
    assert state(case_id)[:2] == ("failed", "asr_timeout")
    fakes["fail_transcription"] = None
    if between is not None:
        between()
    requeue(case_id)
    return run(case_id)


def test_a_retry_reuses_a_valid_converted_copy(new_case, fakes, conversions):
    case_id = new_case()
    converted = converted_audio_path(case_id)

    def remember():
        remember.bytes = Path(converted).read_bytes()
        remember.mtime = os.stat(converted).st_mtime_ns

    assert _fail_once_then_retry(case_id, fakes, between=remember) == "ready"

    assert len(conversions) == 1  # not converted again
    assert Path(converted).read_bytes() == remember.bytes
    assert os.stat(converted).st_mtime_ns == remember.mtime  # not rewritten
    assert fakes["transcribed"] == [f"{case_id}.16k.wav"] * 2
    assert state(case_id) == ("ready", None, 2, 1)


@pytest.mark.parametrize("damage", ["missing", "invalid", "truncated", "older_than_original"])
def test_a_retry_regenerates_a_missing_invalid_or_stale_copy(new_case, fakes, conversions, damage):
    case_id = new_case()
    converted = Path(converted_audio_path(case_id))

    def spoil():
        if damage == "missing":
            converted.unlink()
        elif damage == "invalid":
            converted.write_bytes(b"not a wav")
        elif damage == "truncated":
            converted.write_bytes(converted.read_bytes()[:-100])
        else:  # left from an earlier recording: older than the current original
            old = time.time() - 3600
            os.utime(converted, (old, old))

    assert _fail_once_then_retry(case_id, fakes, between=spoil) == "ready"

    assert len(conversions) == 2
    assert is_valid_converted(str(converted))
    assert original_path(case_id).read_bytes() == ORIGINAL


def test_retries_never_repeat_the_upload_checks(new_case, fakes, conversions, monkeypatch):
    import routes.upload as upload_routes
    import services.audio as audio

    def forbidden(*args, **kwargs):
        raise AssertionError("upload checks must not run in the pipeline")

    for name in ("probe_audio", "save_upload_stream"):
        monkeypatch.setattr(audio, name, forbidden)
        monkeypatch.setattr(upload_routes, name, forbidden)
    case_id = new_case()
    assert _fail_once_then_retry(case_id, fakes) == "ready"


# ── Failures: stable codes, original kept, nothing partial left ────────────

@pytest.mark.parametrize("error, code", [
    (AudioConversionError(), AUDIO_CONVERSION_FAILED),
    (AudioConversionTimeoutError(), AUDIO_CONVERSION_TIMEOUT),
    (ConversionToolsUnavailableError(), AUDIO_TOOLS_UNAVAILABLE),
    (FileNotFoundError("recording not found"), AUDIO_MISSING),
])
def test_a_failed_conversion_fails_the_case_with_its_code(new_case, fakes, monkeypatch, client,
                                                         error, code):
    async def failing(source, output, **kwargs):
        raise error

    monkeypatch.setattr(pipeline, "convert_to_wav", failing)
    case_id = new_case()

    assert run(case_id) == "failed"

    assert state(case_id) == ("failed", code, 1, 0)
    assert fakes["transcribed"] == []  # never transcribed without its converted copy
    assert original_path(case_id).read_bytes() == ORIGINAL
    assert not os.path.exists(converted_audio_path(case_id))
    body = client.get(f"/api/cases/{case_id}/processing").json()
    assert body["processing_error_code"] == code
    assert body["processing_error_message"] == PROCESSING_ERROR_MESSAGES[code]
    assert settings.UPLOAD_DIR not in str(body)


def test_every_conversion_code_has_a_fixed_message():
    for code in (AUDIO_CONVERSION_FAILED, AUDIO_CONVERSION_TIMEOUT, AUDIO_TOOLS_UNAVAILABLE):
        assert code in pipeline.PIPELINE_ERROR_CODES
        message = PROCESSING_ERROR_MESSAGES[code]
        assert message and "ffmpeg " not in message.lower()
    assert "original recording is kept" in PROCESSING_ERROR_MESSAGES[AUDIO_CONVERSION_FAILED]


def test_a_retry_after_a_conversion_failure_converts_and_transcribes(
        new_case, fakes, monkeypatch, conversions):
    stub = pipeline.convert_to_wav

    async def failing(source, output, **kwargs):
        raise AudioConversionTimeoutError()

    monkeypatch.setattr(pipeline, "convert_to_wav", failing)
    case_id = new_case()
    assert run(case_id) == "failed"

    monkeypatch.setattr(pipeline, "convert_to_wav", stub)
    requeue(case_id)
    assert run(case_id) == "ready"
    assert state(case_id) == ("ready", None, 2, 1)


def test_conversion_uses_the_configured_tool_and_timeout(new_case, fakes, monkeypatch):
    seen = []

    async def record(source, output, **kwargs):
        seen.append(kwargs)
        write_converted_wav(output)
        return output

    monkeypatch.setattr(pipeline, "convert_to_wav", record)
    monkeypatch.setattr(settings, "FFMPEG_PATH", "/opt/synthetic/ffmpeg")
    monkeypatch.setattr(settings, "AUDIO_CONVERSION_TIMEOUT_SECONDS", 42.0)
    run(new_case())
    assert seen == [{"ffmpeg_path": "/opt/synthetic/ffmpeg", "timeout_seconds": 42.0}]


# ── Real ffmpeg (synthetic tones; skipped without it) ──────────────────────

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg not installed")


@pytest.fixture(scope="module")
def tone_m4a(tmp_path_factory):
    if not FFMPEG:
        pytest.skip("ffmpeg not installed")
    path = tmp_path_factory.mktemp("tones") / "tone.m4a"
    subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=2", "-ac", "2", "-c:a", "aac", str(path)],
                   check=True, timeout=60)
    return path.read_bytes()


@needs_ffmpeg
@pytest.mark.real_audio_conversion
def test_real_conversion_in_the_pipeline(new_case, fakes, conversions, tone_m4a):
    case_id = new_case(extension=".m4a", content=tone_m4a)
    digest = hashlib.sha256(tone_m4a).hexdigest()

    assert run(case_id) == "ready"

    converted = converted_audio_path(case_id)
    with wave.open(converted) as reader:
        assert (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) == (16000, 1, 2)
        assert 1.9 <= reader.getnframes() / 16000 <= 2.1
    assert hashlib.sha256(original_path(case_id, ".m4a").read_bytes()).hexdigest() == digest
    assert fakes["transcribed"] == [f"{case_id}.16k.wav"]
    assert converting_leftovers() == []


@needs_ffmpeg
@pytest.mark.real_audio_conversion
def test_real_malformed_original_fails_conversion_and_is_kept(new_case, fakes):
    case_id = new_case(extension=".mp3", content=b"not audio at all")

    assert run(case_id) == "failed"

    assert state(case_id)[:2] == ("failed", AUDIO_CONVERSION_FAILED)
    assert original_path(case_id, ".mp3").read_bytes() == b"not audio at all"
    assert not os.path.exists(converted_audio_path(case_id))
    assert converting_leftovers() == []
    assert fakes["transcribed"] == []


@pytest.mark.real_audio_conversion
def test_a_missing_ffmpeg_fails_processing_but_not_the_application(
        new_case, fakes, monkeypatch, tmp_path, client):
    monkeypatch.setattr(settings, "FFMPEG_PATH", str(tmp_path / "no-such-ffmpeg"))
    case_id = new_case()

    assert run(case_id) == "failed"

    assert state(case_id)[:2] == ("failed", AUDIO_TOOLS_UNAVAILABLE)
    assert original_path(case_id).read_bytes() == ORIGINAL
    assert client.get("/health").status_code == 200


# ── Case deletion and attach ───────────────────────────────────────────────

def test_deleting_a_case_removes_the_original_and_the_converted_copy_only(client, db, speech_ready):
    response = client.post("/api/upload/audio", data=INTAKE_FORM,
                           files={"file": ("statement.wav", ORIGINAL, "audio/wav")})
    case_id = response.json()["case_id"]
    original, converted = original_path(case_id), Path(converted_audio_path(case_id))
    assert original.exists() and converted.exists()

    # Another case's files, and a converted-looking name of no case, are untouched
    other = uuid.uuid4()
    unrelated = [Path(settings.UPLOAD_DIR) / f"{other}.16k.wav",
                 Path(settings.UPLOAD_DIR) / f"{other}.wav",
                 Path(settings.UPLOAD_DIR) / f"{case_id}.16k.wav.bak"]
    for path in unrelated:
        path.write_bytes(b"unrelated")
    # A leftover of an interrupted earlier deletion of this case is removed too
    stale = Path(str(converted) + STAGED_SUFFIX)
    stale.write_bytes(b"staged")

    assert find_case_files(case_id) == [str(original), str(converted)]
    assert client.delete(f"/api/review/case/{case_id}").status_code == 200

    assert not original.exists() and not converted.exists() and not stale.exists()
    for path in unrelated:
        assert path.read_bytes() == b"unrelated"
        path.unlink()


def test_attaching_a_new_recording_discards_a_copy_left_from_a_lost_one(client, db, speech_ready):
    created = client.post("/api/review/cases", json={
        "police_station": "Synthetic P.S.", "complainant_name": "Synthetic Person"})
    case_id = created.json()["id"]
    with SessionLocal() as session:
        case = session.get(Case, uuid.UUID(case_id))
        case.processing_status, case.processing_error_code = "failed", AUDIO_MISSING
        case.processing_attempts = 1
        session.commit()
    stale = Path(converted_audio_path(case_id))
    write_converted_wav(stale, frames=8000)
    stale_bytes = stale.read_bytes()

    response = client.post(f"/api/upload/audio/{case_id}", data=INTAKE_FORM,
                           files={"file": ("statement.wav", ORIGINAL, "audio/wav")})

    assert response.status_code == 202  # the test client runs the processing too
    assert state(uuid.UUID(case_id))[:2] == ("ready", None)
    # The copy transcribed is the new recording's, not the one left behind
    assert stale.read_bytes() != stale_bytes
    client.delete(f"/api/review/case/{case_id}")


@pytest.fixture()
def speech_ready(monkeypatch, fakes):
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    return fakes
