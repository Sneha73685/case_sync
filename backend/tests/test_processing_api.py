"""
Background processing wired into the application (C6): 202 uploads,
GET /api/cases/{id}/processing, POST /api/cases/{id}/retry, startup recovery
and the mutation guards while a case is being processed.

Speech-to-text and extraction are fakes; everything is synthetic and runs on
the isolated test database and upload folder.
"""

import logging
import uuid
from datetime import datetime
from pathlib import Path

import pytest

from conftest import TEST_ORIGIN
from conftest import INTAKE_FORM
from conftest import legacy_approve
from core.config import settings
from models.models import Case, CaseStatusEnum, Entity, FIRDraft, Transcript
from services.case_status import PROCESSING_IN_PROGRESS_MESSAGE
from services.pipeline import (
    PIPELINE_ERROR_CODES, PROCESSING_ERROR_MESSAGES, claim_for_retry, recover_interrupted,
)

STATEMENT = "My name is Asha Verma. It happened near Lakeview Market."
AUDIO = b"synthetic audio bytes"
ACTIVE = ["queued", "transcribing", "extracting"]


def asr_result(language="en"):
    return {"text": STATEMENT, "language": language, "confidence": 0.9, "duration": 3.0,
            "word_count": 9, "service": "deepgram", "model": "nova-2",
            "reported_language": language, "requested_language": None}


@pytest.fixture()
def speech(monkeypatch):
    """A configured, fake speech service. Returns the list of transcribed paths."""
    from asr_fakes import install_fake_asr

    calls = []

    async def fake_transcribe(path, language=None):
        calls.append(Path(path).name)
        return asr_result()
    install_fake_asr(monkeypatch, fake_transcribe)
    return calls


@pytest.fixture()
def scheduled(monkeypatch):
    """Record what the upload and retry routes schedule, without running it."""
    import routes.cases as case_routes
    import routes.upload as upload_routes

    runs = []

    async def record(case_id, audio_filename=None):
        runs.append((case_id, audio_filename))

    monkeypatch.setattr(upload_routes, "process_case", record)
    monkeypatch.setattr(case_routes, "process_case", record)
    return runs


def stored(db, case_id):
    db.expire_all()
    return db.query(Case).filter(Case.id == uuid.UUID(str(case_id))).one()


def set_processing(db, case_id, status, code=None, attempts=None):
    case = stored(db, case_id)
    case.processing_status, case.processing_error_code = status, code
    case.processing_attempts = attempts
    db.commit()


def register(client):
    response = client.post("/api/review/cases", json={
        "police_station": "Synthetic P.S.", "complainant_name": "Synthetic Person"})
    assert response.status_code == 201
    return response.json()["id"]


def audio_file(case_id, extension=".wav"):
    return Path(settings.UPLOAD_DIR) / f"{case_id}{extension}"


def status(client, case_id):
    response = client.get(f"/api/cases/{case_id}/processing")
    assert response.status_code == 200
    return response.json()


# ============================================================ uploads answer 202 and schedule

def test_the_audio_first_upload_answers_202_and_schedules_processing(client, db, speech, scheduled):
    response = client.post("/api/upload/audio",
                           data=INTAKE_FORM, files={"file": ("complaint recording.WAV", AUDIO, "audio/wav")})

    assert response.status_code == 202
    body = response.json()
    assert (body["success"], body["processing_status"]) == (True, "queued")
    case_id = body["case_id"]
    # Stored and queued before the answer; nothing transcribed in the request
    assert audio_file(case_id).read_bytes() == AUDIO
    case = stored(db, case_id)
    assert (case.processing_status, case.processing_error_code, case.processing_attempts) == (
        "queued", None, None)
    assert case.processing_updated_at is not None
    assert speech == []
    # Scheduled once, with the original file name
    assert scheduled == [(uuid.UUID(case_id), None)]  # no client file name is passed on
    set_processing(db, case_id, None)
    client.delete(f"/api/review/case/{case_id}")


def test_the_attach_upload_answers_202_and_schedules_processing(client, db, speech, scheduled):
    case_id = register(client)

    response = client.post(f"/api/upload/audio/{case_id}",
                           data=INTAKE_FORM, files={"file": ("statement.mp3", AUDIO, "audio/mpeg")})

    assert response.status_code == 202
    assert response.json()["case_id"] == case_id
    assert response.json()["processing_status"] == "queued"
    assert audio_file(case_id, ".mp3").read_bytes() == AUDIO
    assert stored(db, case_id).processing_status == "queued"
    assert speech == []
    assert scheduled == [(uuid.UUID(case_id), None)]
    set_processing(db, case_id, None)
    client.delete(f"/api/review/case/{case_id}")


@pytest.mark.parametrize("route", ["audio-first", "attach"])
def test_the_scheduled_run_takes_the_case_to_ready(client, db, speech, route):
    """The test client returns after the background task has run."""
    if route == "audio-first":
        case_id = client.post("/api/upload/audio",
                              data=INTAKE_FORM, files={"file": ("statement.wav", AUDIO, "audio/wav")}).json()["case_id"]
    else:
        case_id = register(client)
        assert client.post(f"/api/upload/audio/{case_id}",
                           data=INTAKE_FORM, files={"file": ("statement.wav", AUDIO, "audio/wav")}).status_code == 202

    body = status(client, case_id)
    assert (body["processing_status"], body["processing_error_code"], body["processing_attempts"]) == (
        "ready", None, 1)
    assert client.get(f"/api/upload/transcript/{case_id}").json()["text"] == STATEMENT
    assert client.get(f"/api/ner/entities/{case_id}").json()["is_stale"] is False
    client.delete(f"/api/review/case/{case_id}")


def test_upload_validation_stays_synchronous(client, db, speech, scheduled, monkeypatch):
    case_id = register(client)
    bad = client.post(f"/api/upload/audio/{case_id}", data=INTAKE_FORM, files={"file": ("notes.txt", b"x", "text/plain")})
    assert bad.status_code == 400
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE", 4)
    big = client.post("/api/upload/audio", data=INTAKE_FORM, files={"file": ("statement.wav", AUDIO, "audio/wav")})
    assert big.status_code == 413
    from asr_fakes import install_fake_asr
    install_fake_asr(monkeypatch, ready=False)  # the model is not installed
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE", 50 * 1024 * 1024)
    unconfigured = client.post(f"/api/upload/audio/{case_id}",
                               data=INTAKE_FORM, files={"file": ("statement.wav", AUDIO, "audio/wav")})
    assert unconfigured.status_code == 503
    assert scheduled == []
    assert stored(db, case_id).processing_status is None
    assert not audio_file(case_id).exists()
    client.delete(f"/api/review/case/{case_id}")


# ============================================================ status endpoint

def test_status_of_a_case_without_a_recording_is_all_null(client):
    case_id = register(client)
    assert status(client, case_id) == {
        "case_id": case_id, "processing_status": None, "processing_error_code": None,
        "processing_error_message": None, "processing_attempts": None,
        "processing_updated_at": None,
    }
    client.delete(f"/api/review/case/{case_id}")


@pytest.mark.parametrize("code", PIPELINE_ERROR_CODES)
def test_a_failed_status_carries_its_code_and_fixed_message(client, db, code):
    case_id = register(client)
    set_processing(db, case_id, "failed", code, attempts=2)

    body = status(client, case_id)

    assert (body["processing_status"], body["processing_error_code"], body["processing_attempts"]) == (
        "failed", code, 2)
    assert body["processing_error_message"] == PROCESSING_ERROR_MESSAGES[code]
    client.delete(f"/api/review/case/{case_id}")


def test_an_unknown_stored_code_gets_the_internal_message(client, db):
    case_id = register(client)
    set_processing(db, case_id, "failed", "something_unexpected")
    assert status(client, case_id)["processing_error_message"] == PROCESSING_ERROR_MESSAGES["internal"]
    client.delete(f"/api/review/case/{case_id}")


@pytest.mark.parametrize("state", ["queued", "transcribing", "extracting", "ready"])
def test_a_code_is_shown_only_while_failed(client, db, state):
    case_id = register(client)
    set_processing(db, case_id, state, "asr_timeout")
    body = status(client, case_id)
    assert (body["processing_status"], body["processing_error_code"], body["processing_error_message"]) == (
        state, None, None)
    set_processing(db, case_id, None)
    client.delete(f"/api/review/case/{case_id}")


def test_every_code_has_a_plain_fixed_message():
    assert set(PROCESSING_ERROR_MESSAGES) == set(PIPELINE_ERROR_CODES)
    for code, message in PROCESSING_ERROR_MESSAGES.items():
        assert message.strip() and "DEEPGRAM" not in message and "{" not in message, code


def test_status_of_an_unknown_or_invalid_case(client):
    assert client.get(f"/api/cases/{uuid.uuid4()}/processing").status_code == 404
    invalid = client.get("/api/cases/not-a-uuid/processing")
    assert (invalid.status_code, invalid.json()) == (400, {"detail": "Invalid case ID format"})


def test_case_detail_and_list_carry_the_same_processing_fields(client, db):
    case_id = register(client)
    set_processing(db, case_id, "failed", "asr_network", attempts=1)

    detail = client.get(f"/api/review/case/{case_id}").json()["case"]
    listed = {c["id"]: c for c in client.get("/api/review/cases", params={"limit": 100}).json()["cases"]}[case_id]
    own = status(client, case_id)

    for body in (detail, listed):
        assert (body["processing_status"], body["processing_error_code"], body["processing_attempts"],
                body["processing_updated_at"]) == (
            own["processing_status"], own["processing_error_code"], own["processing_attempts"],
            own["processing_updated_at"])
    client.delete(f"/api/review/case/{case_id}")


# ============================================================ retry

def test_retry_after_a_transcription_failure_transcribes_again(client, db, speech, monkeypatch):
    from asr_fakes import install_fake_asr
    from services.asr.errors import AsrEngineError

    case_id = register(client)

    async def failing(path, language=None):
        raise AsrEngineError()

    install_fake_asr(monkeypatch, failing)
    assert client.post(f"/api/upload/audio/{case_id}",
                       data=INTAKE_FORM, files={"file": ("statement.wav", AUDIO, "audio/wav")}).status_code == 202
    assert status(client, case_id)["processing_error_code"] == "asr_engine"

    async def working(path, language=None):
        speech.append(Path(path).name)
        return asr_result()

    install_fake_asr(monkeypatch, working)

    response = client.post(f"/api/cases/{case_id}/retry")

    assert response.status_code == 202
    assert (response.json()["case_id"], response.json()["processing_status"]) == (case_id, "queued")
    body = status(client, case_id)
    assert (body["processing_status"], body["processing_error_code"], body["processing_attempts"]) == (
        "ready", None, 2)
    assert speech == [f"{case_id}.16k.wav"]  # transcribed from the converted copy
    # The retry has no original file name: the stored file's name is recorded
    assert client.get(f"/api/upload/transcript/{case_id}").json()["audio_filename"] == f"{case_id}.wav"
    client.delete(f"/api/review/case/{case_id}")


def test_retry_after_an_extraction_failure_only_extracts(client, db, make_case, speech):
    case = make_case(text=STATEMENT)  # has version 1, no recording file
    set_processing(db, case.id, "failed", "extraction_failed", attempts=1)

    response = client.post(f"/api/cases/{case.id}/retry")

    assert response.status_code == 202
    assert speech == []  # never transcribed again
    body = status(client, case.id)
    assert (body["processing_status"], body["processing_attempts"]) == ("ready", 2)
    db.expire_all()
    v1 = db.query(Transcript).filter(Transcript.case_id == case.id).one()
    assert db.query(Entity).filter(Entity.case_id == case.id).one().source_transcript_id == v1.id


def test_retry_schedules_exactly_one_run(client, db, make_case, scheduled):
    case = make_case(text=STATEMENT)
    set_processing(db, case.id, "failed", "extraction_failed", attempts=1)

    assert client.post(f"/api/cases/{case.id}/retry").status_code == 202

    assert scheduled == [(case.id, None)]
    assert stored(db, case.id).processing_status == "queued"
    assert stored(db, case.id).processing_attempts == 1  # counted when the run starts
    set_processing(db, case.id, None)


@pytest.mark.parametrize("state", [None, "queued", "transcribing", "extracting", "ready"])
def test_only_a_failed_case_can_be_retried(client, db, make_case, scheduled, state):
    case = make_case(text=STATEMENT)
    set_processing(db, case.id, state)

    response = client.post(f"/api/cases/{case.id}/retry")

    assert response.status_code == 409
    assert "Only a case whose processing failed" in response.json()["detail"]
    assert scheduled == []
    assert stored(db, case.id).processing_status == state
    set_processing(db, case.id, None)


def test_an_approved_case_cannot_be_retried(client, db, make_case, scheduled):
    case = make_case(text=STATEMENT)
    set_processing(db, case.id, "failed", "internal")
    legacy_approve(case.id, draft=False)  # SQL: the models refuse it without a snapshot
    db.expire_all()

    response = client.post(f"/api/cases/{case.id}/retry")

    assert (response.status_code, response.json()) == (
        400, {"detail": "This case is approved and can no longer be changed."})
    assert scheduled == [] and stored(db, case.id).processing_status == "failed"


def test_retry_without_a_transcript_or_a_recording_is_audio_missing(client, db, scheduled):
    case_id = register(client)
    set_processing(db, case_id, "failed", "asr_timeout", attempts=1)

    response = client.post(f"/api/cases/{case_id}/retry")

    assert (response.status_code, response.json()) == (
        409, {"detail": PROCESSING_ERROR_MESSAGES["audio_missing"]})
    assert scheduled == []
    case = stored(db, case_id)
    assert (case.processing_status, case.processing_error_code, case.processing_attempts) == (
        "failed", "audio_missing", 1)
    # Its recording can now be attached again: the request passes every case
    # check and stops only at the speech-to-text configuration (unset in this test)
    assert client.post(f"/api/upload/audio/{case_id}",
                       data=INTAKE_FORM, files={"file": ("statement.wav", AUDIO, "audio/wav")}).status_code == 503
    client.delete(f"/api/review/case/{case_id}")


def test_a_case_whose_recording_went_missing_can_receive_it_again(client, db, speech, scheduled):
    case_id = register(client)
    set_processing(db, case_id, "failed", "audio_missing", attempts=1)

    response = client.post(f"/api/upload/audio/{case_id}",
                           data=INTAKE_FORM, files={"file": ("statement.wav", AUDIO, "audio/wav")})

    assert response.status_code == 202
    assert scheduled == [(uuid.UUID(case_id), None)]
    set_processing(db, case_id, None)
    client.delete(f"/api/review/case/{case_id}")


def test_a_failed_case_with_its_recording_cannot_receive_another(client, db, speech, scheduled):
    case_id = register(client)
    audio_file(case_id).parent.mkdir(parents=True, exist_ok=True)
    audio_file(case_id).write_bytes(AUDIO)
    set_processing(db, case_id, "failed", "asr_timeout", attempts=1)

    response = client.post(f"/api/upload/audio/{case_id}",
                           data=INTAKE_FORM, files={"file": ("other.mp3", AUDIO, "audio/mpeg")})

    assert response.status_code == 409 and "already has a recording" in response.json()["detail"]
    assert scheduled == [] and not audio_file(case_id, ".mp3").exists()
    client.delete(f"/api/review/case/{case_id}")


def test_of_two_retries_only_one_queues_the_case(db, make_case):
    from database import SessionLocal

    case = make_case(text=STATEMENT)
    set_processing(db, case.id, "failed", "internal")
    with SessionLocal() as first, SessionLocal() as second:
        assert claim_for_retry(first, case.id) is True
        first.commit()
        assert claim_for_retry(second, case.id) is False
        second.rollback()
    set_processing(db, case.id, None)


def test_retry_of_an_unknown_or_invalid_case(client):
    assert client.post(f"/api/cases/{uuid.uuid4()}/retry").status_code == 404
    assert client.post("/api/cases/not-a-uuid/retry").status_code == 400


# ============================================================ authentication and origin

def test_the_new_endpoints_require_a_signed_in_officer(anon_client, make_case):
    case = make_case()
    assert anon_client.get(f"/api/cases/{case.id}/processing").status_code == 401
    assert anon_client.post(f"/api/cases/{case.id}/retry").status_code == 401


@pytest.mark.parametrize("origin", [None, "http://evil.example"])
def test_retry_is_refused_from_another_origin(client, db, make_case, scheduled, origin):
    case = make_case(text=STATEMENT)
    set_processing(db, case.id, "failed", "internal")
    request = client.build_request("POST", f"/api/cases/{case.id}/retry")
    request.headers.pop("origin", None)
    if origin:
        request.headers["origin"] = origin

    response = client.send(request)

    assert response.status_code == 403
    assert scheduled == [] and stored(db, case.id).processing_status == "failed"


# ============================================================ startup recovery

def test_startup_marks_unfinished_runs_as_interrupted_and_nothing_else(client, db, caplog):
    from fastapi.testclient import TestClient
    from main import app

    states = {"queued": None, "transcribing": None, "extracting": None, "ready": None,
              "failed": "asr_timeout", None: None}
    cases = {}
    for state, code in states.items():
        case_id = register(client)
        set_processing(db, case_id, state, code, attempts=1)
        cases[state] = case_id
    before = {state: stored(db, case_id) for state, case_id in cases.items()}
    before = {state: (c.status, c.updated_at, c.processing_updated_at, c.police_station, c.language)
              for state, c in before.items()}

    with caplog.at_level(logging.WARNING):
        with TestClient(app, headers={"Origin": TEST_ORIGIN}):
            pass  # startup ran

    for state, case_id in cases.items():
        case = stored(db, case_id)
        review_status, updated_at, processing_updated_at, station, language = before[state]
        # Never anything but the processing fields
        assert (case.status, case.updated_at, case.police_station, case.language) == (
            review_status, updated_at, station, language), state
        assert case.processing_attempts == 1, state
        if state in ACTIVE:
            assert (case.processing_status, case.processing_error_code) == ("failed", "interrupted"), state
            assert case.processing_updated_at != processing_updated_at, state
        else:
            assert (case.processing_status, case.processing_error_code) == (state, states[state]), state
            assert case.processing_updated_at == processing_updated_at, state
    assert "marked failed (interrupted)" in caplog.text

    # An interrupted case shows the fixed message and can be retried
    assert status(client, cases["transcribing"])["processing_error_message"] == \
        PROCESSING_ERROR_MESSAGES["interrupted"]
    for case_id in cases.values():
        client.delete(f"/api/review/case/{case_id}")


def test_recovery_reports_how_many_cases_it_marked(client, db):
    recover_interrupted()  # anything left by other tests
    first, second = register(client), register(client)
    set_processing(db, first, "queued")
    set_processing(db, second, "extracting")

    assert recover_interrupted() == 2
    assert recover_interrupted() == 0
    for case_id in (first, second):
        client.delete(f"/api/review/case/{case_id}")


def test_a_failing_recovery_does_not_stop_startup(monkeypatch, caplog):
    from fastapi.testclient import TestClient

    import services.pipeline as pipeline
    from main import app

    def broken():
        raise RuntimeError("synthetic recovery failure")

    monkeypatch.setattr(pipeline, "recover_interrupted", broken)
    with caplog.at_level(logging.ERROR):
        with TestClient(app) as started:
            assert started.get("/health").status_code == 200
    assert "Recovering interrupted processing failed: RuntimeError" in caplog.text
    assert "synthetic recovery failure" not in caplog.text


# ============================================================ mutation guards

ENTITIES = {"person_names": ["Asha Verma"], "locations": ["Lakeview Market"], "dates": [],
            "incident": STATEMENT}

GUARDED = {
    "case deletion (review route)": lambda c, i: c.delete(f"/api/review/case/{i}"),
    "case deletion (upload route)": lambda c, i: c.delete(f"/api/upload/audio/{i}"),
    "transcript correction": lambda c, i: c.put(
        f"/api/upload/transcript/{i}", data={"text": "Changed transcript.", "base_version": "1"}),
    "manual extraction": lambda c, i: c.post(f"/api/ner/extract/{i}"),
    "entity edit": lambda c, i: c.put(f"/api/ner/entities/{i}", json={"person_names": ["Changed"]}),
    "entity deletion": lambda c, i: c.delete(f"/api/ner/entities/{i}"),
    "FIR generation": lambda c, i: c.post(f"/api/fir/generate/{i}"),
    "FIR regeneration": lambda c, i: c.post(f"/api/fir/regenerate/{i}"),
    "attaching another recording": lambda c, i: c.post(
        f"/api/upload/audio/{i}", data=INTAKE_FORM, files={"file": ("other.wav", AUDIO, "audio/wav")}),
}


def everything(db, case_id):
    db.expire_all()
    case = db.query(Case).filter(Case.id == case_id).first()
    return (
        None if case is None else (case.status, case.processing_status, case.updated_at, case.language),
        [(t.id, t.text) for t in db.query(Transcript).filter(Transcript.case_id == case_id)],
        [(e.person_names, e.source_transcript_id) for e in db.query(Entity).filter(Entity.case_id == case_id)],
        db.query(FIRDraft).filter(FIRDraft.case_id == case_id).count(),
    )


@pytest.mark.parametrize("state", ACTIVE)
@pytest.mark.parametrize("operation", sorted(GUARDED))
def test_nothing_is_changed_while_a_case_is_processed(client, db, make_case, speech, state, operation):
    case = make_case(entities=ENTITIES, text=STATEMENT)
    set_processing(db, case.id, state)
    before = everything(db, case.id)

    response = GUARDED[operation](client, case.id)

    assert (response.status_code, response.json()) == (409, {"detail": PROCESSING_IN_PROGRESS_MESSAGE})
    assert everything(db, case.id) == before
    assert not audio_file(case.id).exists()
    set_processing(db, case.id, None)


@pytest.mark.parametrize("state", [None, "ready", "failed"])
def test_the_guard_does_not_apply_once_processing_has_ended(client, db, make_case, state):
    case = make_case(entities=ENTITIES, text=STATEMENT)
    set_processing(db, case.id, state, "internal" if state == "failed" else None)

    assert client.post(f"/api/ner/extract/{case.id}").status_code == 200
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    assert client.delete(f"/api/review/case/{case.id}").status_code == 200


def test_the_guard_reads_the_persisted_status(client, make_case):
    """Queued by another session (as the upload does): the next request sees it."""
    from database import SessionLocal

    case = make_case(entities=ENTITIES, text=STATEMENT)
    with SessionLocal() as other:
        other.get(Case, case.id).processing_status = "queued"
        other.commit()

    assert client.delete(f"/api/review/case/{case.id}").status_code == 409

    with SessionLocal() as other:
        other.get(Case, case.id).processing_status = None
        other.commit()


def test_an_approved_case_answers_400_before_the_processing_guard(client, db, make_case):
    case = make_case(entities=ENTITIES, text=STATEMENT)
    set_processing(db, case.id, "queued")
    legacy_approve(case.id, draft=False)  # SQL: the models refuse it without a snapshot
    db.expire_all()

    assert client.post(f"/api/ner/extract/{case.id}").status_code == 400
    assert client.delete(f"/api/review/case/{case.id}").status_code == 400


def test_reading_stays_possible_while_a_case_is_processed(client, db, make_case):
    case = make_case(entities=ENTITIES, text=STATEMENT)
    set_processing(db, case.id, "transcribing")
    for url in (f"/api/review/case/{case.id}", f"/api/upload/transcript/{case.id}",
                f"/api/ner/entities/{case.id}", f"/api/cases/{case.id}/processing"):
        assert client.get(url).status_code == 200, url
    set_processing(db, case.id, None)
