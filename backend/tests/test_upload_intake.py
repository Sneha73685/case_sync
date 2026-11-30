"""
Hardened upload intake (C7) wired into both upload routes:
POST /api/upload/audio (audio-first) and POST /api/upload/audio/{case_id}
(attach to a registered case).

Speech-to-text is faked and, unless a test is marked ``real_audio_check``,
so is the ffprobe step (conftest._stub_audio_check). Real-audio tests
generate synthetic tones with ffmpeg and are skipped without it. Everything
runs on the isolated test database and upload folder.
"""

import hashlib
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from conftest import INTAKE_FORM, STUB_PROBE_DURATION, TEST_OFFICER_LABEL
from core.config import settings
from core.timeutils import utc_now
from models.models import Case, Transcript
from services.audio import (
    AudioProbeTimeoutError, AudioToolsUnavailableError, AudioTooLongError, InvalidDurationError,
    NotAudioError, TruncatedAudioError, UnreadableAudioError,
)

AUDIO = b"synthetic audio bytes for intake"
ROUTES = ["audio_first", "attach"]
INTAKE_COLUMNS = ("declared_language", "recording_consent_at", "recording_consent_by",
                  "audio_sha256", "audio_duration_seconds")


# ── Fixtures and helpers ────────────────────────────────────────────────────

@pytest.fixture()
def speech(monkeypatch):
    """A configured, fake speech service; returns the transcribed file names."""
    from asr_fakes import install_fake_asr

    calls = []

    async def fake_transcribe(path, language=None):
        calls.append(Path(path).name)
        return {"text": "Synthetic intake statement.", "language": "en", "confidence": 0.9,
                "duration": 3.0, "word_count": 3, "service": "deepgram", "model": "nova-2",
                "reported_language": "en", "requested_language": None}
    install_fake_asr(monkeypatch, fake_transcribe)
    return calls


@pytest.fixture()
def scheduled(monkeypatch):
    """Record what the upload routes schedule, without running it."""
    import routes.upload as upload_routes

    runs = []

    async def record(case_id, audio_filename=None):
        runs.append((case_id, audio_filename))

    monkeypatch.setattr(upload_routes, "process_case", record)
    return runs


def stored(db, case_id):
    db.expire_all()
    return db.query(Case).filter(Case.id == uuid.UUID(str(case_id))).one_or_none()


def register(client):
    response = client.post("/api/review/cases", json={
        "police_station": "Synthetic P.S.", "complainant_name": "Synthetic Person"})
    assert response.status_code == 201
    return response.json()["id"]


def upload_entries():
    """Every name in the upload folder, temporary uploads included."""
    folder = Path(settings.UPLOAD_DIR)
    return set(os.listdir(folder)) if folder.is_dir() else set()


def temporary_uploads():
    return {name for name in upload_entries() if name.startswith(".incoming-")}


def send(client, route, case_id=None, *, form=INTAKE_FORM, filename="statement.wav",
         content=AUDIO):
    url = "/api/upload/audio" if route == "audio_first" else f"/api/upload/audio/{case_id}"
    files = {"file": (filename, content, "audio/wav")}
    return client.post(url, data=form, files=files) if form is not None else client.post(url, files=files)


def remove_case(client, db, case_id):
    case = stored(db, case_id)
    if case is not None:
        case.processing_status = None  # a recorded run never ran
        db.commit()
        assert client.delete(f"/api/review/case/{case_id}").status_code == 200


@pytest.fixture()
def target(client, db):
    """``target(route)`` -> case id for the attach route (a registered case), or None."""
    created = []

    def _target(route):
        if route == "audio_first":
            return None
        case_id = register(client)
        created.append(case_id)
        return case_id

    yield _target
    for case_id in created:
        remove_case(client, db, case_id)


class Snapshot:
    """Cases, the target case's intake columns and the upload folder, before a refused upload."""

    def __init__(self, db, case_id):
        self.db, self.case_id = db, case_id
        self.value = self._take()

    def _take(self):
        case = stored(self.db, self.case_id) if self.case_id else None
        return (self.db.query(Case).count(),
                tuple(getattr(case, c) for c in INTAKE_COLUMNS) if case else None,
                case.processing_status if case else None,
                upload_entries())

    def unchanged(self):
        return self._take() == self.value


# ── Accepted uploads: 202, intake facts, no ASR in the request ─────────────

@pytest.mark.parametrize("route", ROUTES)
def test_an_accepted_upload_answers_202_and_stores_the_intake_facts(
        client, db, speech, scheduled, target, test_officer_id, route):
    case_id = target(route)
    before = utc_now()

    response = send(client, route, case_id, form={"consent": "true", "declared_language": "mixed"})

    after = utc_now()
    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"success", "message", "case_id", "processing_status"}
    assert body["processing_status"] == "queued"
    case_id = body["case_id"]

    # Nothing was transcribed in the request: it is only scheduled, by case id alone
    assert speech == []
    assert scheduled == [(uuid.UUID(case_id), None)]

    case = stored(db, case_id)
    assert case.processing_status == "queued"
    assert case.declared_language == "mixed"
    assert case.recording_consent_by == test_officer_id
    assert before <= case.recording_consent_at <= after
    assert case.audio_sha256 == hashlib.sha256(AUDIO).hexdigest()
    assert case.audio_duration_seconds == STUB_PROBE_DURATION
    assert case.language.value == "en"  # the detected-language column is not the declaration

    final = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
    assert final.read_bytes() == AUDIO
    assert temporary_uploads() == set()

    detail = client.get(f"/api/review/case/{case_id}").json()["case"]
    assert {c: detail[c] for c in INTAKE_COLUMNS} == {
        "declared_language": "mixed",
        "recording_consent_at": detail["recording_consent_at"],
        "recording_consent_by": str(test_officer_id),
        "audio_sha256": hashlib.sha256(AUDIO).hexdigest(),
        "audio_duration_seconds": STUB_PROBE_DURATION,
    }
    assert detail["recording_consent_at"].endswith("Z")
    remove_case(client, db, case_id)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("language", ["hi", "en", "mixed"])
def test_every_declared_language_is_accepted(client, db, speech, scheduled, target, route, language):
    response = send(client, route, target(route),
                    form={"consent": "true", "declared_language": language})
    assert response.status_code == 202
    assert stored(db, response.json()["case_id"]).declared_language == language
    remove_case(client, db, response.json()["case_id"])


@pytest.mark.parametrize("route", ROUTES)
def test_the_consenting_officer_comes_from_the_session_never_the_request(
        client, db, speech, scheduled, target, officer_client, test_officer_id, route):
    other = officer_client("INTAKE-2")
    case_id = target(route)
    forged = str(uuid.uuid4())

    # A client-supplied officer is ignored: the signed-in officer is recorded
    response = send(client, route, case_id, form={**INTAKE_FORM, "recording_consent_by": forged,
                                                  "officer_id": forged})
    assert response.status_code == 202
    assert stored(db, response.json()["case_id"]).recording_consent_by == test_officer_id
    remove_case(client, db, response.json()["case_id"])

    # Another signed-in officer is recorded as themselves
    response = send(other, "audio_first")
    assert response.status_code == 202
    recorded = stored(db, response.json()["case_id"]).recording_consent_by
    assert recorded is not None and recorded != test_officer_id
    # The case is the other officer's (services/case_access.py): only they can delete it
    assert client.delete(f"/api/review/case/{response.json()['case_id']}").status_code == 404
    remove_case(other, db, response.json()["case_id"])


def test_an_upload_without_a_session_is_refused(anon_client, db):
    before = Snapshot(db, None)
    assert send(anon_client, "audio_first").status_code == 401
    assert before.unchanged()


# ── Declarations: consent and declared language (422, nothing stored) ──────

@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("consent", [None, "", "false", "0", "no", "on", "yes", "1"])
def test_consent_must_be_explicitly_true(client, db, speech, scheduled, target, route, consent):
    case_id = target(route)
    form = {"declared_language": "en"} if consent is None else {"consent": consent,
                                                                  "declared_language": "en"}
    before = Snapshot(db, case_id)

    response = send(client, route, case_id, form=form)

    assert response.status_code == 422
    assert response.json()["detail"].startswith("Confirm that the complainant consented")
    assert before.unchanged() and scheduled == []


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("language", [None, "", "HI", "Hi", "hindi", "english", "en-IN", "MIXED",
                                      "auto", " en", "hinglish"])
def test_the_declared_language_must_be_hi_en_or_mixed(
        client, db, speech, scheduled, target, route, language):
    case_id = target(route)
    form = {"consent": "true"} if language is None else {"consent": "true",
                                                         "declared_language": language}
    before = Snapshot(db, case_id)

    response = send(client, route, case_id, form=form)

    assert response.status_code == 422
    assert response.json()["detail"].startswith("Declare the language of the recording")
    assert before.unchanged() and scheduled == []


def test_declarations_are_checked_before_the_file_name(client, db, speech, scheduled):
    before = Snapshot(db, None)
    response = send(client, "audio_first", form={}, filename="notes.txt")
    assert response.status_code == 422
    assert before.unchanged()


def test_attach_keeps_its_case_checks_before_the_declarations(client, db, speech, scheduled):
    # Unknown or malformed case: 404 / 400 come first, even without declarations
    assert send(client, "attach", uuid.uuid4(), form={}).status_code == 404
    assert send(client, "attach", "not-a-uuid", form={}).status_code == 400

    # A case that already has a recording: 409 comes first
    case_id = register(client)
    existing = Path(settings.UPLOAD_DIR) / f"{case_id}.mp3"
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    existing.write_bytes(b"pre-existing audio")
    try:
        assert send(client, "attach", case_id, form={}).status_code == 409
        assert existing.read_bytes() == b"pre-existing audio"
    finally:
        existing.unlink()
        client.delete(f"/api/review/case/{case_id}")


# ── File refusals: size, content, tools ────────────────────────────────────

@pytest.mark.parametrize("route", ROUTES)
def test_an_oversized_upload_is_refused_with_413(client, db, speech, scheduled, target,
                                                 monkeypatch, route):
    case_id = target(route)
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE", 10)
    before = Snapshot(db, case_id)

    response = send(client, route, case_id, content=b"x" * 11)

    assert response.status_code == 413
    assert response.json()["detail"].startswith("File too large. Maximum size: 10 bytes")
    assert before.unchanged() and scheduled == []


@pytest.mark.parametrize("route", ROUTES)
def test_an_empty_upload_is_refused_with_422(client, db, speech, scheduled, target, route):
    case_id = target(route)
    before = Snapshot(db, case_id)

    response = send(client, route, case_id, content=b"")

    assert response.status_code == 422
    assert response.json()["detail"].startswith("The file is empty")
    assert before.unchanged() and scheduled == []


PROBE_REFUSALS = [
    (NotAudioError(), 422),
    (UnreadableAudioError(), 422),
    (TruncatedAudioError(), 422),
    (InvalidDurationError(), 422),
    (AudioTooLongError(660.0, 600.0), 422),
    (AudioProbeTimeoutError(), 503),
    (AudioToolsUnavailableError(), 503),
]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("error, status", PROBE_REFUSALS, ids=lambda v: getattr(v, "code", str(v)))
def test_a_refused_audio_check_stores_nothing_and_discloses_nothing(
        client, db, speech, scheduled, target, monkeypatch, caplog, route, error, status):
    import routes.upload as upload_routes

    case_id = target(route)
    seen = []

    def refuse(path, **kwargs):
        seen.append((path, kwargs))
        assert os.path.exists(path)  # checked while still a temporary file
        raise error

    monkeypatch.setattr(upload_routes, "probe_audio", refuse)
    before = Snapshot(db, case_id)

    response = send(client, route, case_id, filename="Private Name.wav")

    assert response.status_code == status
    assert response.json() == {"detail": error.message}
    assert before.unchanged() and scheduled == []
    # The check ran on the temporary upload, with the configured limit
    (path, kwargs), = seen
    assert Path(path).name.startswith(".incoming-")
    assert kwargs["max_duration_seconds"] == settings.MAX_AUDIO_DURATION_SECONDS
    # Neither the answer nor the log names a path or the client's file name
    for text in (response.text, caplog.text):
        assert settings.UPLOAD_DIR not in text
        assert "Private Name" not in text


def test_the_duration_limit_comes_from_the_configuration(client, db, speech, scheduled, monkeypatch):
    import routes.upload as upload_routes

    limits = []
    monkeypatch.setattr(settings, "MAX_AUDIO_DURATION_SECONDS", 90.0)
    monkeypatch.setattr(upload_routes, "probe_audio",
                        lambda path, **kwargs: limits.append(kwargs["max_duration_seconds"])
                        or (_ for _ in ()).throw(AudioTooLongError(120.0, 90.0)))

    response = send(client, "audio_first")

    assert (response.status_code, limits) == (422, [90.0])
    assert "the maximum is 1 min 30 s" in response.json()["detail"]


@pytest.mark.real_audio_check
@pytest.mark.parametrize("route", ROUTES)
def test_a_missing_ffprobe_is_a_clear_503_before_anything_is_read(
        client, db, speech, scheduled, target, monkeypatch, route):
    import routes.upload as upload_routes
    import services.audio as audio

    case_id = target(route)
    monkeypatch.setattr(settings, "FFPROBE_PATH", "")
    monkeypatch.setattr(audio.shutil, "which", lambda name: None)
    streamed = []
    monkeypatch.setattr(upload_routes, "save_upload_stream",
                        lambda *args, **kwargs: streamed.append(args))
    before = Snapshot(db, case_id)

    response = send(client, route, case_id)

    assert response.status_code == 503
    assert response.json() == {"detail": AudioToolsUnavailableError().message}
    assert streamed == []  # refused before the upload was read
    assert before.unchanged() and scheduled == []


@pytest.mark.real_audio_check
def test_an_ffprobe_path_that_cannot_run_is_a_503(client, db, speech, scheduled, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "FFPROBE_PATH", str(tmp_path / "no-such-ffprobe"))
    before = Snapshot(db, None)

    response = send(client, "audio_first")

    assert response.status_code == 503
    assert str(tmp_path) not in response.text
    assert before.unchanged() and scheduled == []


@pytest.mark.real_audio_check
def test_the_application_runs_without_ffprobe(client, monkeypatch, tmp_path):
    """Nothing checks for ffprobe at startup or outside uploads."""
    monkeypatch.setattr(settings, "FFPROBE_PATH", str(tmp_path / "no-such-ffprobe"))
    assert client.get("/health").status_code == 200
    assert client.get("/api/review/cases").status_code == 200


# ── Cleanup and race safety ────────────────────────────────────────────────

def test_a_failed_case_creation_removes_the_placed_recording(client, db, speech, scheduled, monkeypatch):
    import routes.upload as upload_routes

    def fail(case):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(upload_routes, "mark_queued", fail)
    before = Snapshot(db, None)

    response = send(client, "audio_first")

    assert response.status_code == 500
    assert "synthetic failure" not in response.text
    assert before.unchanged() and scheduled == []


def test_a_failed_attach_claim_removes_the_placed_recording(client, db, speech, scheduled, monkeypatch):
    import routes.upload as upload_routes

    case_id = register(client)

    def fail(db, case_uuid):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(upload_routes, "claim_for_new_recording", fail)
    before = Snapshot(db, case_id)

    response = send(client, "attach", case_id)

    assert response.status_code == 500
    assert before.unchanged() and scheduled == []
    client.delete(f"/api/review/case/{case_id}")


def test_a_lost_attach_race_writes_no_intake_facts_and_removes_only_its_file(
        client, db, speech, scheduled, monkeypatch):
    import routes.upload as upload_routes

    case_id = register(client)
    monkeypatch.setattr(upload_routes, "claim_for_new_recording", lambda db, case_uuid: False)
    before = Snapshot(db, case_id)

    response = send(client, "attach", case_id)

    assert response.status_code == 409
    assert response.json() == {"detail": upload_routes.CASE_HAS_RECORDING_MESSAGE}
    assert before.unchanged() and scheduled == []
    client.delete(f"/api/review/case/{case_id}")


def test_a_recording_placed_concurrently_is_never_replaced(client, db, speech, scheduled, monkeypatch):
    import routes.upload as upload_routes

    case_id = register(client)
    final = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
    original = upload_routes._accepted_upload

    async def accept_then_race(file, ffprobe):
        result = await original(file, ffprobe)
        final.write_bytes(b"concurrent upload")  # another request placed its file meanwhile
        return result

    monkeypatch.setattr(upload_routes, "_accepted_upload", accept_then_race)
    response = send(client, "attach", case_id)

    assert response.status_code == 409
    assert final.read_bytes() == b"concurrent upload"
    assert temporary_uploads() == set()
    assert all(getattr(stored(db, case_id), c) is None for c in INTAKE_COLUMNS)
    final.unlink()
    client.delete(f"/api/review/case/{case_id}")


# ── Filename handling ──────────────────────────────────────────────────────

@pytest.mark.parametrize("route", ROUTES)
def test_the_client_file_name_is_never_stored_or_returned(client, db, speech, target, route):
    secret = "Complainant Secret-Name 2026"
    case_id = target(route)

    response = send(client, route, case_id, filename=f"{secret}.WAV")

    assert response.status_code == 202  # the test client returns after processing
    case_id = response.json()["case_id"]
    assert secret not in response.text
    assert stored(db, case_id).processing_status == "ready"
    transcript = db.query(Transcript).filter(Transcript.case_id == uuid.UUID(case_id)).one()
    # The server's own name, derived from the case id
    assert transcript.audio_filename == f"{case_id}.wav"
    assert speech == [f"{case_id}.16k.wav"]  # transcribed from the converted copy

    for url in (f"/api/review/case/{case_id}", f"/api/upload/transcript/{case_id}",
                f"/api/upload/transcript/{case_id}/versions", f"/api/cases/{case_id}/processing"):
        answer = client.get(url)
        assert answer.status_code == 200, url
        assert secret not in answer.text, url
    assert not any(secret in name for name in upload_entries())
    client.delete(f"/api/review/case/{case_id}")


def test_historical_transcript_file_names_are_kept(make_case, db, client):
    """Transcripts stored before C7 keep their recorded file name: nothing is rewritten."""
    case = make_case()
    transcript = db.query(Transcript).filter(Transcript.case_id == case.id).one()
    assert transcript.audio_filename == "synthetic.wav"  # as stored by the earlier code
    body = client.get(f"/api/upload/transcript/{case.id}").json()
    assert body["audio_filename"] == "synthetic.wav"


# ── Real ffprobe (synthetic tones; skipped without ffmpeg) ─────────────────

FFMPEG, FFPROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg/ffprobe not installed")


@pytest.fixture(scope="module")
def real_audio(tmp_path_factory):
    if not (FFMPEG and FFPROBE):
        pytest.skip("ffmpeg/ffprobe not installed")
    root = tmp_path_factory.mktemp("intake-audio")

    def tone(name, seconds=2, extra=(), sample_rate=None):
        source = f"sine=frequency=440:duration={seconds}"
        if sample_rate:
            source += f":sample_rate={sample_rate}"
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", source,
                        *extra, str(root / name)], check=True, timeout=120)
        return (root / name).read_bytes()

    files = {
        "tone.wav": tone("tone.wav"),
        "tone.m4a": tone("tone.m4a", extra=("-c:a", "aac")),
        "long.ogg": tone("long.ogg", seconds=660, sample_rate=8000,
                         extra=("-c:a", "libopus", "-b:a", "6k")),
    }
    mp3 = tone("tone.mp3")
    files["tone.mp3"] = mp3
    files["truncated.mp3"] = mp3[: len(mp3) // 2]
    files["text.mp3"] = b"not audio at all\n"
    files["playlist.mp3"] = b"ffconcat version 1.0\nfile 'tone.wav'\n"
    return files


@needs_ffmpeg
@pytest.mark.real_audio_check
@pytest.mark.parametrize("name", ["tone.wav", "tone.m4a"])
def test_real_audio_is_accepted_with_its_measured_duration(client, db, speech, scheduled,
                                                           real_audio, name):
    response = send(client, "audio_first", filename=name, content=real_audio[name])

    assert response.status_code == 202
    case = stored(db, response.json()["case_id"])
    assert 1.9 <= case.audio_duration_seconds <= 2.1
    assert case.audio_sha256 == hashlib.sha256(real_audio[name]).hexdigest()
    remove_case(client, db, response.json()["case_id"])


@needs_ffmpeg
@pytest.mark.real_audio_check
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("name, detail", [
    ("truncated.mp3", "The recording is incomplete"),
    ("text.mp3", "The recording is damaged or cannot be read"),
    ("playlist.mp3", "The file is not a recording in a supported audio format"),
    ("long.ogg", "The recording is 11 min 00 s long; the maximum is 10 min 00 s"),
])
def test_real_invalid_audio_is_refused_with_422(client, db, speech, scheduled, target, real_audio,
                                                route, name, detail):
    case_id = target(route)
    before = Snapshot(db, case_id)

    response = send(client, route, case_id, filename=name, content=real_audio[name])

    assert response.status_code == 422
    assert response.json()["detail"].startswith(detail)
    assert before.unchanged() and scheduled == []


@needs_ffmpeg
@pytest.mark.real_audio_check
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("content, filename", [
    ("tone.wav", "statement.mp3"),   # WAV content named .mp3
    ("tone.mp3", "statement.wav"),   # MP3 content named .wav
    ("tone.m4a", "statement.webm"),  # MP4 container named .webm
    ("tone.wav", "statement.flac"),
])
def test_content_that_is_not_its_stated_format_is_refused_with_422(
        client, db, speech, scheduled, target, real_audio, route, content, filename):
    case_id = target(route)
    before = Snapshot(db, case_id)

    response = send(client, route, case_id, filename=filename, content=real_audio[content])

    assert response.status_code == 422
    extension = filename[filename.rindex("."):]
    assert response.json()["detail"].startswith(
        f"The file's content is not the format its name states ({extension})")
    assert before.unchanged() and scheduled == []


@needs_ffmpeg
@pytest.mark.real_audio_check
@pytest.mark.parametrize("content, filename", [
    ("tone.m4a", "statement.mp4"),  # .m4a and .mp4 share the MP4 container
    ("tone.mp3", "STATEMENT.MP3"),  # the extension is compared case-insensitively
])
def test_matching_content_and_extension_is_accepted(client, db, speech, scheduled, real_audio,
                                                    content, filename):
    response = send(client, "audio_first", filename=filename, content=real_audio[content])
    assert response.status_code == 202
    remove_case(client, db, response.json()["case_id"])
