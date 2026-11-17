"""
Phase 2.1: registering a case without audio, editing its registration, and
adding the recording to the registered case afterwards.

Everything is synthetic and runs on the isolated test database and upload
folder (conftest.py). The speech service is replaced by a fake: no network.
"""

import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from core.config import settings
from models.models import Case, CaseStatusEnum, Entity, FIRDraft, LanguageEnum, Transcript

REGISTER = "/api/review/cases"
MINIMAL = {"complainant_name": "Asha Verma", "police_station": "Lakeview P.S."}
FULL = {
    **MINIMAL,
    "language": "hi",
    "official_fir_number": "0123/2026",
    "district": "Synthetic District",
    "complainant_address": "12 Synthetic Lane",
    "complainant_phone": "+91 98765-43210",
    "incident_date": "2026-03-12",
    "incident_time": "21:30",
    "incident_location": "Lakeview Market",
    "incident_description": "Synthetic description of the incident.",
    "registering_officer_label": "Synthetic Officer",
}
REGISTRATION_FIELDS = [name for name in FULL if name != "language"] + ["registered_at"]
SYNTHETIC_AUDIO = b"synthetic audio bytes"
APPROVED_DETAIL = {"detail": "This case is approved and can no longer be changed."}


def register(client, **fields):
    return client.post(REGISTER, json={**MINIMAL, **fields})


def stored_case(db, case_id):
    db.expire_all()
    return db.query(Case).filter(Case.id == UUID(str(case_id))).one()


def case_state(db, case_id):
    """Everything stored for a case, to prove a refused request changed nothing."""
    case = stored_case(db, case_id)
    case_uuid = UUID(str(case_id))
    return (
        case.status, case.language, case.created_at, case.updated_at,
        tuple(getattr(case, name) for name in REGISTRATION_FIELDS),
        db.query(Transcript.id).filter(Transcript.case_id == case_uuid).count(),
        db.query(Entity.id).filter(Entity.case_id == case_uuid).count(),
        db.query(FIRDraft.id).filter(FIRDraft.case_id == case_uuid).count(),
    )


def upload_files():
    return set(os.listdir(settings.UPLOAD_DIR)) if os.path.isdir(settings.UPLOAD_DIR) else set()


@pytest.fixture()
def registered(client):
    """A registered case with every field; deleted again afterwards (with any audio)."""
    response = client.post(REGISTER, json=FULL)
    assert response.status_code == 201
    body = response.json()
    yield body
    client.delete(f"/api/review/case/{body['id']}")


@pytest.fixture()
def asr(monkeypatch):
    """Configure a fake speech service. Returns the dict it will answer with."""
    from services.whisper_service import whisper_service

    result = {
        "text": "Synthetic recorded statement.", "language": "en", "confidence": 0.9,
        "duration": 3.5, "word_count": 3, "service": "deepgram", "model": "nova-2",
        "reported_language": "en-IN", "requested_language": None,
    }

    async def fake_transcribe(path, language=None):
        assert Path(path).exists()
        return dict(result)

    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(whisper_service, "transcribe", fake_transcribe)
    return result


def upload_to(client, case_id, filename="statement.wav", content=SYNTHETIC_AUDIO):
    return client.post(
        f"/api/upload/audio/{case_id}", files={"file": (filename, content, "audio/wav")})


def complete_and_approve(client, case_id):
    assert client.post(f"/api/ner/extract/{case_id}").status_code == 200
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    for status in ("REVIEWED", "APPROVED"):
        response = client.put(f"/api/review/status/{case_id}",
                              json={"status": status, "officer_name": "Synthetic Officer"})
        assert response.status_code == 200


# ============================================================ registration

def test_registration_creates_a_case_without_audio(client, db):
    files_before = upload_files()
    start = datetime.utcnow()

    response = register(client)

    end = datetime.utcnow()
    assert response.status_code == 201
    body = response.json()
    case_id = UUID(body["id"])
    assert body["status"] == "DRAFT"
    assert body["language"] == "en"
    assert (body["complainant_name"], body["police_station"]) == ("Asha Verma", "Lakeview P.S.")

    case = stored_case(db, case_id)
    assert case.status == CaseStatusEnum.DRAFT
    assert start <= case.registered_at <= end
    assert case.created_at == case.registered_at == case.updated_at
    # Nothing but the case: no transcript, entities, draft or file
    assert db.query(Transcript.id).filter(Transcript.case_id == case_id).count() == 0
    assert db.query(Entity.id).filter(Entity.case_id == case_id).count() == 0
    assert db.query(FIRDraft.id).filter(FIRDraft.case_id == case_id).count() == 0
    assert upload_files() == files_before
    client.delete(f"/api/review/case/{case_id}")


def test_all_fields_are_stored_and_returned(client, db, registered):
    case = stored_case(db, registered["id"])

    assert case.language == LanguageEnum.HINDI
    assert case.official_fir_number == "0123/2026"
    assert case.incident_date.isoformat() == "2026-03-12"
    assert case.incident_time.isoformat() == "21:30:00"
    assert case.complainant_phone == "+91 98765-43210"
    assert registered["incident_time"] == "21:30:00"

    detail = client.get(f"/api/review/case/{registered['id']}").json()
    for name, value in FULL.items():
        expected = "21:30:00" if name == "incident_time" else value
        assert detail["case"][name] == expected, name
    assert detail["transcript"] is None and detail["entities"] is None and detail["fir_draft"] is None


def test_language_defaults_to_english_and_accepts_hindi(client):
    english = register(client).json()
    hindi = register(client, language="hi").json()

    assert (english["language"], hindi["language"]) == ("en", "hi")
    assert register(client, language="fr").status_code == 422
    for case in (english, hindi):
        client.delete(f"/api/review/case/{case['id']}")


def test_optional_fields_may_be_omitted(client):
    body = register(client).json()

    for name in FULL:
        if name not in MINIMAL and name != "language":
            assert body[name] is None, name
    # Never generated: the official FIR number is only what an officer enters
    assert body["official_fir_number"] is None
    client.delete(f"/api/review/case/{body['id']}")


def test_whitespace_is_trimmed_and_blank_optional_values_are_not_stored(client):
    body = register(client, complainant_name="  Asha Verma  ", district="   ",
                    incident_description="\n Statement. \n").json()

    assert body["complainant_name"] == "Asha Verma"
    assert body["district"] is None
    assert body["incident_description"] == "Statement."
    client.delete(f"/api/review/case/{body['id']}")


@pytest.mark.parametrize("field", ["complainant_name", "police_station"])
@pytest.mark.parametrize("value", ["missing", None, "", "   ", 42])
def test_required_fields_are_enforced(client, db, field, value):
    cases_before = db.query(Case).count()
    payload = dict(MINIMAL)
    if value == "missing":
        del payload[field]
    else:
        payload[field] = value

    response = client.post(REGISTER, json=payload)

    assert response.status_code == 422
    assert db.query(Case).count() == cases_before


@pytest.mark.parametrize("extra", [
    {"status": "APPROVED"}, {"id": str(uuid4())}, {"registered_at": "2020-01-01T00:00:00"},
    {"created_at": "2020-01-01T00:00:00"}, {"updated_at": "2020-01-01T00:00:00"},
    {"fir_number": "1/2026"}, {"unknown_field": "x"},
])
def test_unknown_and_server_controlled_fields_are_rejected(client, db, extra):
    cases_before = db.query(Case).count()

    response = register(client, **extra)

    assert response.status_code == 422
    assert db.query(Case).count() == cases_before


@pytest.mark.parametrize("phone", ["9876543210", "+91 98765 43210", "+91-98765-43210", "011 2345-6789", "7"])
def test_valid_phone_numbers_are_accepted(client, phone):
    response = register(client, complainant_phone=phone)

    assert response.status_code == 201
    assert response.json()["complainant_phone"] == phone
    client.delete(f"/api/review/case/{response.json()['id']}")


@pytest.mark.parametrize("phone", [
    "phone", "98765x43210", "+", "++91 98765", "91+98765", "-98765", "98765-", "(011) 2345",
    "9" * 21, 9876543210,
])
def test_invalid_phone_numbers_are_rejected(client, phone):
    assert register(client, complainant_phone=phone).status_code == 422


@pytest.mark.parametrize("field,limit", [
    ("complainant_name", 255), ("police_station", 255), ("district", 255),
    ("official_fir_number", 64), ("registering_officer_label", 255),
    ("complainant_address", 1000), ("incident_location", 1000), ("incident_description", 10000),
])
def test_maximum_lengths(client, field, limit):
    accepted = register(client, **{field: "a" * limit})
    assert accepted.status_code == 201
    client.delete(f"/api/review/case/{accepted.json()['id']}")

    assert register(client, **{field: "a" * (limit + 1)}).status_code == 422


@pytest.mark.parametrize("field,value", [
    ("incident_date", "2026-02-30"), ("incident_date", "12/03/2026"), ("incident_date", "yesterday"),
    ("incident_date", 20260312), ("incident_date", "2026-03-12T10:00:00"),
    ("incident_time", "25:00"), ("incident_time", "9 pm"), ("incident_time", 2130),
    ("incident_time", "21:30+05:30"),
    # Numeric strings are never read as Unix timestamps or seconds
    ("incident_date", "1773273600"), ("incident_date", "20260312"),
    ("incident_time", "2130"), ("incident_time", "77400"), ("incident_time", "1773273600"),
    # Invalid calendar dates and clock times still fail after the format check
    ("incident_date", "2025-02-29"), ("incident_date", "2026-13-01"),
    ("incident_time", "21:60"), ("incident_time", "21:30:61"),
    # Other shapes outside YYYY-MM-DD and HH:MM[:SS[.ffffff]]
    ("incident_date", "2026-3-12"), ("incident_date", "2026-03-12\n"),
    ("incident_date", "٢٠٢٦-03-12"),
    ("incident_time", "9:30"), ("incident_time", "21:30:15.1234567"), ("incident_time", "21:30\n"),
])
def test_invalid_dates_and_times_are_rejected(client, field, value):
    assert register(client, **{field: value}).status_code == 422


@pytest.mark.parametrize("field,value,stored", [
    ("incident_date", "2026-03-12", "2026-03-12"), ("incident_date", "2024-02-29", "2024-02-29"),
    ("incident_time", "21:30", "21:30:00"), ("incident_time", "21:30:15", "21:30:15"),
    ("incident_time", "21:30:15.5", "21:30:15.500000"),
    ("incident_time", "21:30:15.123456", "21:30:15.123456"),
])
def test_supported_date_and_time_formats_are_accepted(client, db, field, value, stored):
    response = register(client, **{field: value})

    assert response.status_code == 201
    assert getattr(stored_case(db, response.json()["id"]), field).isoformat() == stored
    client.delete(f"/api/review/case/{response.json()['id']}")


def test_a_future_incident_date_is_not_restricted(client):
    """No product requirement restricts it; the officer's entry is stored as given."""
    response = register(client, incident_date="2099-01-01")

    assert response.status_code == 201
    client.delete(f"/api/review/case/{response.json()['id']}")


def test_registered_case_appears_in_list_and_stats(client):
    stats_before = client.get("/api/review/stats").json()

    body = register(client).json()

    stats_after = client.get("/api/review/stats").json()
    assert stats_after["total_cases"] == stats_before["total_cases"] + 1
    assert stats_after["draft_cases"] == stats_before["draft_cases"] + 1
    assert stats_after["english_cases"] == stats_before["english_cases"] + 1
    for key in ("reviewed_cases", "approved_cases", "rejected_cases", "hindi_cases"):
        assert stats_after[key] == stats_before[key], key

    listed = {c["id"]: c for c in client.get("/api/review/cases", params={"limit": 100}).json()["cases"]}
    item = listed[body["id"]]
    assert (item["has_transcript"], item["has_fir_draft"]) == (False, False)
    assert item["complainant_name"] == "Asha Verma"
    drafts = client.get("/api/review/cases", params={"status": "DRAFT", "limit": 100}).json()["cases"]
    assert body["id"] in {c["id"] for c in drafts}
    client.delete(f"/api/review/case/{body['id']}")


def test_list_flags_follow_what_is_stored(client, make_case):
    transcript_only = make_case()
    with_draft = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{with_draft.id}").status_code == 200

    listed = {c["id"]: c for c in client.get("/api/review/cases", params={"limit": 100}).json()["cases"]}

    assert (listed[str(transcript_only.id)]["has_transcript"],
            listed[str(transcript_only.id)]["has_fir_draft"]) == (True, False)
    assert (listed[str(with_draft.id)]["has_transcript"],
            listed[str(with_draft.id)]["has_fir_draft"]) == (True, True)
    # A legacy case has no registration data and is listed as before
    assert listed[str(transcript_only.id)]["registered_at"] is None
    assert listed[str(transcript_only.id)]["complainant_name"] is None


def test_case_list_uses_a_fixed_number_of_queries(client, make_case):
    """The flags come from the listing query itself, not one query per case."""
    from sqlalchemy import event
    from database import engine

    statements = []

    def count(*args, **kwargs):
        statements.append(1)

    def listing_queries():
        statements.clear()
        event.listen(engine, "before_cursor_execute", count)
        try:
            assert client.get("/api/review/cases", params={"limit": 100}).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(statements)

    few = listing_queries()
    assert few >= 2  # the counter really sees the listing's statements
    for _ in range(5):
        make_case()
    assert listing_queries() == few


# ============================================================ registration update

def test_update_changes_only_the_fields_sent(client, db, registered):
    before = stored_case(db, registered["id"])
    before_values = {name: getattr(before, name) for name in REGISTRATION_FIELDS}
    before_updated = before.updated_at

    response = client.patch(f"/api/review/case/{registered['id']}",
                            json={"district": "  New District ", "incident_time": "08:15:00"})

    assert response.status_code == 200
    after = stored_case(db, registered["id"])
    assert after.district == "New District"
    assert after.incident_time.isoformat() == "08:15:00"
    for name, value in before_values.items():
        if name not in ("district", "incident_time"):
            assert getattr(after, name) == value, name
    assert after.updated_at > before_updated
    assert after.registered_at == before.registered_at
    assert (after.status, after.language) == (CaseStatusEnum.DRAFT, LanguageEnum.HINDI)
    assert response.json()["district"] == "New District"


def test_explicit_null_clears_an_optional_field(client, db, registered):
    response = client.patch(f"/api/review/case/{registered['id']}",
                            json={"official_fir_number": None, "incident_date": None, "district": ""})

    assert response.status_code == 200
    case = stored_case(db, registered["id"])
    assert (case.official_fir_number, case.incident_date, case.district) == (None, None, None)
    assert case.complainant_name == "Asha Verma"


def test_empty_update_changes_nothing(client, db, registered):
    before = case_state(db, registered["id"])

    assert client.patch(f"/api/review/case/{registered['id']}", json={}).status_code == 200
    assert case_state(db, registered["id"]) == before


@pytest.mark.parametrize("payload", [
    {"complainant_name": None}, {"police_station": None}, {"complainant_name": "  "},
    {"complainant_phone": "not a phone"}, {"incident_date": "2026-13-01"},
    {"incident_date": "1773273600"}, {"incident_time": "77400"},
    {"district": "a" * 256}, {"status": "APPROVED"}, {"language": "en"}, {"id": str(uuid4())},
    {"registered_at": None}, {"created_at": "2020-01-01T00:00:00"}, {"unknown_field": 1},
])
def test_invalid_updates_are_rejected_and_change_nothing(client, db, registered, payload):
    before = case_state(db, registered["id"])

    response = client.patch(f"/api/review/case/{registered['id']}", json=payload)

    assert response.status_code == 422
    assert case_state(db, registered["id"]) == before


def test_update_of_an_unknown_or_invalid_case(client):
    assert client.patch(f"/api/review/case/{uuid4()}", json={"district": "x"}).status_code == 404
    response = client.patch("/api/review/case/not-a-uuid", json={"district": "x"})
    assert (response.status_code, response.json()) == (400, {"detail": "Invalid case ID format"})


def test_update_is_refused_once_a_draft_exists(client, db, registered, asr):
    case_id = registered["id"]
    assert upload_to(client, case_id).status_code == 200
    assert client.post(f"/api/ner/extract/{case_id}").status_code == 200
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    before = case_state(db, case_id)
    draft_before = db.query(FIRDraft.content).filter(FIRDraft.case_id == UUID(case_id)).scalar()

    response = client.patch(f"/api/review/case/{case_id}", json={"district": "Changed"})

    assert response.status_code == 409
    assert "FIR draft already exists" in response.json()["detail"]
    assert case_state(db, case_id) == before
    db.expire_all()
    assert db.query(FIRDraft.content).filter(FIRDraft.case_id == UUID(case_id)).scalar() == draft_before


def test_approved_registered_case_rejects_update_and_upload(client, db, registered, asr):
    case_id = registered["id"]
    assert upload_to(client, case_id).status_code == 200
    complete_and_approve(client, case_id)
    before = case_state(db, case_id)
    files_before = upload_files()

    patch = client.patch(f"/api/review/case/{case_id}", json={"district": "Changed"})
    upload = upload_to(client, case_id, filename="second.mp3")

    assert (patch.status_code, patch.json()) == (400, APPROVED_DETAIL)
    assert (upload.status_code, upload.json()) == (400, APPROVED_DETAIL)
    assert case_state(db, case_id) == before
    assert upload_files() == files_before


def test_a_case_created_from_audio_can_receive_registration_before_a_draft(client, db, make_case):
    """Legacy cases stay valid; their registered_at stays NULL (they were not registered)."""
    case = make_case()

    response = client.patch(f"/api/review/case/{case.id}", json={"police_station": "Lakeview P.S."})

    assert response.status_code == 200
    stored = stored_case(db, case.id)
    assert stored.police_station == "Lakeview P.S."
    assert stored.registered_at is None


# ============================================================ audio for a registered case

def test_upload_attaches_the_original_transcript_to_the_registered_case(client, db, registered, asr):
    case_id = registered["id"]
    asr["language"] = "en"  # registered as Hindi, detected as English
    cases_before = db.query(Case).count()

    response = upload_to(client, case_id, filename="complaint recording.WAV")

    assert response.status_code == 200
    body = response.json()
    assert body["case_id"] == case_id
    assert body["transcript"] == "Synthetic recorded statement."
    assert body["detected_language"] == "en"
    assert body["audio_filename"] == "complaint recording.WAV"
    assert body["transcript_version"] == 1
    assert {"success", "message", "case_id", "transcript", "detected_language",
            "audio_filename", "transcript_id", "transcript_version"} <= set(body)

    db.expire_all()
    assert db.query(Case).count() == cases_before  # no new case
    (transcript,) = db.query(Transcript).filter(Transcript.case_id == UUID(case_id)).all()
    assert str(transcript.id) == body["transcript_id"]
    assert (transcript.version_number, transcript.origin, transcript.parent_version_id) == (
        1, "ASR_ORIGINAL", None)
    assert (transcript.author_label, transcript.identity_assurance) == (None, None)
    assert transcript.audio_filename == "complaint recording.WAV"
    assert transcript.asr_metadata == {
        "engine": "deepgram", "model": "nova-2", "requested_language": None,
        "reported_language": "en-IN", "confidence": 0.9, "duration_seconds": 3.5,
        "word_count": 3, "detected_language": "en",
    }

    case = stored_case(db, case_id)
    assert case.language == LanguageEnum.ENGLISH
    assert case.status == CaseStatusEnum.DRAFT
    # Registration is untouched by the upload
    for name, value in FULL.items():
        if name in ("language", "incident_date", "incident_time"):
            continue
        assert getattr(case, name) == value, name

    assert (Path(settings.UPLOAD_DIR) / f"{case_id}.wav").read_bytes() == SYNTHETIC_AUDIO
    listed = {c["id"]: c for c in client.get("/api/review/cases", params={"limit": 100}).json()["cases"]}
    assert (listed[case_id]["has_transcript"], listed[case_id]["has_fir_draft"]) == (True, False)


def test_detected_hindi_replaces_the_provisional_language(client, db, asr):
    case_id = register(client).json()["id"]  # English by default
    asr["language"] = "hi"

    assert upload_to(client, case_id).json()["detected_language"] == "hi"

    assert stored_case(db, case_id).language == LanguageEnum.HINDI
    client.delete(f"/api/review/case/{case_id}")


def test_upload_without_speech_configuration_leaves_the_case_intact(client, db, registered):
    """DEEPGRAM_API_KEY is empty in the test environment."""
    before = case_state(db, registered["id"])
    files_before = upload_files()

    response = upload_to(client, registered["id"])

    assert response.status_code == 503
    assert case_state(db, registered["id"]) == before
    assert upload_files() == files_before


def test_failed_transcription_keeps_the_case_and_removes_only_its_own_file(
        client, db, registered, asr, monkeypatch):
    from services.whisper_service import whisper_service

    async def failing_transcribe(path, language=None):
        raise Exception("synthetic transcription failure for Asha Verma")

    monkeypatch.setattr(whisper_service, "transcribe", failing_transcribe)
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    unrelated = Path(settings.UPLOAD_DIR) / f"{uuid4()}.wav"
    unrelated.write_bytes(b"another case's audio")
    before = case_state(db, registered["id"])
    files_before = upload_files()

    response = upload_to(client, registered["id"])

    assert response.status_code == 500
    assert response.json() == {"detail": "Audio processing failed due to an internal error."}
    assert case_state(db, registered["id"]) == before
    assert upload_files() == files_before
    assert unrelated.read_bytes() == b"another case's audio"
    unrelated.unlink()

    # The case can still receive its recording afterwards
    monkeypatch.undo()
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(whisper_service, "transcribe", _fake(asr))
    assert upload_to(client, registered["id"]).status_code == 200


def _fake(result):
    async def fake_transcribe(path, language=None):
        return dict(result)
    return fake_transcribe


def test_failure_while_storing_the_transcript_keeps_the_case_and_its_language(
        client, db, registered, asr, monkeypatch):
    import routes.upload as upload_routes

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic storage failure")

    asr["language"] = "en"
    monkeypatch.setattr(upload_routes, "Transcript", boom)
    before = case_state(db, registered["id"])
    files_before = upload_files()

    response = upload_to(client, registered["id"])

    assert response.status_code == 500
    assert case_state(db, registered["id"]) == before
    assert stored_case(db, registered["id"]).language == LanguageEnum.HINDI
    assert upload_files() == files_before


def test_failure_at_commit_keeps_the_case(client, db, registered, asr, monkeypatch):
    from sqlalchemy.orm import Session

    original_commit = Session.commit

    def failing_commit(self):
        if any(isinstance(obj, Transcript) for obj in self.new):
            raise RuntimeError("synthetic commit failure")
        return original_commit(self)

    monkeypatch.setattr(Session, "commit", failing_commit)
    before = case_state(db, registered["id"])
    files_before = upload_files()

    response = upload_to(client, registered["id"])

    monkeypatch.undo()
    assert response.status_code == 500
    assert case_state(db, registered["id"]) == before
    assert upload_files() == files_before


def _fail_refreshing_transcripts(monkeypatch):
    """Make the first step after a successful commit fail."""
    from sqlalchemy.orm import Session

    original_refresh = Session.refresh

    def failing_refresh(self, instance, *args, **kwargs):
        if isinstance(instance, Transcript):
            raise RuntimeError("synthetic failure after commit")
        return original_refresh(self, instance, *args, **kwargs)

    monkeypatch.setattr(Session, "refresh", failing_refresh)


def test_failure_after_commit_keeps_the_committed_recording(client, db, registered, asr, monkeypatch):
    case_id = registered["id"]
    files_before = upload_files()
    _fail_refreshing_transcripts(monkeypatch)

    response = upload_to(client, case_id)

    monkeypatch.undo()
    assert response.status_code == 500
    assert response.json() == {"detail": "Audio processing failed due to an internal error."}
    # The transcript was committed, so the file it refers to is kept
    stored_file = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
    assert stored_file.read_bytes() == SYNTHETIC_AUDIO
    assert upload_files() == files_before | {stored_file.name}
    transcript = db.query(Transcript).filter(Transcript.case_id == UUID(case_id)).one()
    assert transcript.version_number == 1
    assert stored_case(db, case_id).language == LanguageEnum.ENGLISH


def test_legacy_failure_after_commit_keeps_the_committed_recording(client, db, asr, monkeypatch):
    case_ids_before = {case_id for (case_id,) in db.query(Case.id)}
    files_before = upload_files()
    _fail_refreshing_transcripts(monkeypatch)

    response = client.post("/api/upload/audio",
                           files={"file": ("synthetic.wav", SYNTHETIC_AUDIO, "audio/wav")})

    monkeypatch.undo()
    assert response.status_code == 500
    assert response.json() == {"detail": "Audio processing failed due to an internal error."}
    db.expire_all()
    (new_case_id,) = {case_id for (case_id,) in db.query(Case.id)} - case_ids_before
    stored_file = Path(settings.UPLOAD_DIR) / f"{new_case_id}.wav"
    assert stored_file.read_bytes() == SYNTHETIC_AUDIO
    assert upload_files() == files_before | {stored_file.name}
    assert db.query(Transcript).filter(Transcript.case_id == new_case_id).count() == 1
    client.delete(f"/api/review/case/{new_case_id}")


def test_a_second_recording_is_refused(client, db, registered, asr):
    case_id = registered["id"]
    assert upload_to(client, case_id).status_code == 200
    stored_file = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
    before = case_state(db, case_id)

    for filename in ("statement.wav", "other.mp3"):
        response = upload_to(client, case_id, filename=filename, content=b"different audio")
        assert response.status_code == 409
        assert "already has a recording" in response.json()["detail"]

    assert case_state(db, case_id) == before
    assert stored_file.read_bytes() == SYNTHETIC_AUDIO
    assert not (Path(settings.UPLOAD_DIR) / f"{case_id}.mp3").exists()


@pytest.mark.parametrize("existing_ext", [".wav", ".mp3"])
def test_an_existing_audio_file_without_a_transcript_is_never_replaced(
        client, db, registered, asr, existing_ext):
    case_id = registered["id"]
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    existing = Path(settings.UPLOAD_DIR) / f"{case_id}{existing_ext}"
    existing.write_bytes(b"pre-existing audio")
    before = case_state(db, case_id)

    response = upload_to(client, case_id)

    assert response.status_code == 409
    assert existing.read_bytes() == b"pre-existing audio"
    assert case_state(db, case_id) == before


def test_a_file_created_concurrently_is_not_overwritten(client, db, registered, asr, monkeypatch):
    """The file is created exclusively: if it appears after the checks, this upload stops."""
    import routes.upload as upload_routes

    case_id = registered["id"]
    target = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
    original_validate = upload_routes._validated_audio

    async def validate_then_race(file):
        result = await original_validate(file)
        os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
        target.write_bytes(b"concurrent upload")
        return result

    monkeypatch.setattr(upload_routes, "_validated_audio", validate_then_race)
    before = case_state(db, case_id)

    response = upload_to(client, case_id)

    assert response.status_code == 409
    assert target.read_bytes() == b"concurrent upload"
    assert case_state(db, case_id) == before


def test_concurrent_uploads_with_different_extensions_store_exactly_one(
        client, db, registered, asr, monkeypatch):
    """
    Two uploads for the same case, .wav and .mp3, both pass the checks before
    either stores anything; their files do not collide. The .wav upload
    commits version 1 first; the .mp3 upload then fails on the unique version
    number and must answer 409 (not 500), leaving the winner untouched.
    """
    import asyncio

    import httpx

    import routes.upload as upload_routes
    from main import app
    from services.whisper_service import whisper_service

    case_id = registered["id"]  # registered with the provisional language "hi"
    upload_dir = Path(settings.UPLOAD_DIR)
    winner_file, loser_file = upload_dir / f"{case_id}.wav", upload_dir / f"{case_id}.mp3"
    os.makedirs(upload_dir, exist_ok=True)
    unrelated = upload_dir / f"{uuid4()}.wav"
    unrelated.write_bytes(b"another case's audio")
    files_before = upload_files()
    original_validate = upload_routes._validated_audio
    answers = {
        ".wav": {**asr, "text": "Synthetic winning statement.", "language": "en"},
        ".mp3": {**asr, "text": "Synthetic losing statement.", "language": "hi"},
    }

    async def scenario():
        validated, checks_passed = [], asyncio.Event()
        loser_transcribing, release_loser = asyncio.Event(), asyncio.Event()

        async def validate_together(file):
            # Both requests have passed the transcript and file checks here
            result = await original_validate(file)
            validated.append(result[0])
            if len(validated) == 2:
                checks_passed.set()
            await checks_passed.wait()
            return result

        async def transcribe_in_order(path, language=None):
            suffix = Path(path).suffix
            if suffix == ".mp3":
                loser_transcribing.set()
                await release_loser.wait()
            else:
                await loser_transcribing.wait()  # both files exist by now
            return dict(answers[suffix])

        monkeypatch.setattr(upload_routes, "_validated_audio", validate_together)
        monkeypatch.setattr(whisper_service, "transcribe", transcribe_in_order)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as async_client:
            def post(filename):
                return async_client.post(
                    f"/api/upload/audio/{case_id}",
                    files={"file": (filename, b"audio from " + filename.encode(), "audio/wav")})

            winner_task = asyncio.create_task(post("statement.wav"))
            loser_task = asyncio.create_task(post("statement.mp3"))
            winner = await asyncio.wait_for(winner_task, timeout=10)
            assert loser_file.exists()  # the loser has stored its file and is waiting
            state_after_winner = case_state(db, case_id)
            release_loser.set()
            loser = await asyncio.wait_for(loser_task, timeout=10)
        return winner, loser, state_after_winner, sorted(validated)

    winner, loser, state_after_winner, validated = asyncio.run(scenario())

    assert validated == [".mp3", ".wav"]
    assert winner.status_code == 200
    assert winner.json()["transcript_version"] == 1
    assert (loser.status_code, loser.json()) == (409, {"detail": upload_routes.CASE_HAS_RECORDING_MESSAGE})

    # Exactly one version 1: the winner's
    transcripts = db.query(Transcript).filter(Transcript.case_id == UUID(case_id)).all()
    assert [(t.version_number, t.text, t.audio_filename) for t in transcripts] == [
        (1, "Synthetic winning statement.", "statement.wav")]
    assert transcripts[0].asr_metadata["detected_language"] == "en"
    # The case (language, registration fields, timestamps) is as the winner left it
    assert case_state(db, case_id) == state_after_winner
    assert stored_case(db, case_id).language == LanguageEnum.ENGLISH
    # The winner's file stays, the loser's is removed, nothing else changed
    assert winner_file.read_bytes() == b"audio from statement.wav"
    assert not loser_file.exists()
    assert upload_files() == files_before | {winner_file.name}
    assert unrelated.read_bytes() == b"another case's audio"
    unrelated.unlink()


def test_upload_to_an_unknown_or_invalid_case(client, db, asr):
    files_before = upload_files()
    cases_before = db.query(Case).count()

    assert upload_to(client, uuid4()).status_code == 404
    invalid = upload_to(client, "not-a-uuid")
    assert (invalid.status_code, invalid.json()) == (400, {"detail": "Invalid case ID format"})

    assert upload_files() == files_before
    assert db.query(Case).count() == cases_before


@pytest.mark.parametrize("filename,content,status", [
    ("notes.txt", b"x", 400), ("noext", b"x", 400),
])
def test_invalid_files_are_refused_with_the_existing_messages(
        client, db, registered, asr, filename, content, status):
    before = case_state(db, registered["id"])

    response = upload_to(client, registered["id"], filename=filename, content=content)

    assert response.status_code == status
    assert response.json()["detail"].startswith("Unsupported file format")
    assert case_state(db, registered["id"]) == before


def test_oversized_file_is_refused(client, db, registered, asr, monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE", 4)
    before = case_state(db, registered["id"])
    files_before = upload_files()

    response = upload_to(client, registered["id"])

    assert response.status_code == 400
    assert response.json()["detail"].startswith("File too large")
    assert case_state(db, registered["id"]) == before
    assert upload_files() == files_before


def test_legacy_upload_still_creates_a_new_unregistered_case(client, db, asr):
    cases_before = db.query(Case).count()

    response = client.post("/api/upload/audio",
                           files={"file": ("synthetic.wav", SYNTHETIC_AUDIO, "audio/wav")})

    assert response.status_code == 200
    case = stored_case(db, response.json()["case_id"])
    assert db.query(Case).count() == cases_before + 1
    assert all(getattr(case, name) is None for name in REGISTRATION_FIELDS)
    transcript = db.query(Transcript).filter(Transcript.case_id == case.id).one()
    # The legacy route's metadata is unchanged (no detected_language key)
    assert "detected_language" not in (transcript.asr_metadata or {})
    client.delete(f"/api/review/case/{case.id}")


# ============================================================ workflow without audio

def test_a_registered_case_without_audio_gets_the_existing_not_found_answers(client, registered):
    case_id = registered["id"]

    expected = {
        ("get", f"/api/upload/transcript/{case_id}"): "Transcript not found",
        ("get", f"/api/upload/transcript/{case_id}/versions"): "Transcript not found",
        ("post", f"/api/ner/extract/{case_id}"): "Transcript not found for this case",
        ("get", f"/api/ner/entities/{case_id}"): "Entities not found. Please run entity extraction first.",
        ("post", f"/api/fir/generate/{case_id}"): "Entities not found. Please run entity extraction first.",
        ("get", f"/api/fir/draft/{case_id}"): "FIR draft not found. Please generate FIR first.",
        ("get", f"/api/pdf/generate/{case_id}"): "FIR draft not found. Please generate FIR first.",
        ("get", f"/api/pdf/preview/{case_id}"): "FIR draft not found. Please generate FIR first.",
    }
    for (method, url), detail in expected.items():
        response = client.request(method, url)
        assert (response.status_code, response.json()) == (404, {"detail": detail}), url

    status = client.put(f"/api/review/status/{case_id}", json={"status": "REVIEWED"})
    assert status.status_code == 404


@pytest.mark.parametrize("route", ["/api/review/case/{id}", "/api/upload/audio/{id}"])
def test_a_registered_case_without_audio_can_be_deleted(client, db, route):
    case_id = register(client).json()["id"]
    files_before = upload_files()

    response = client.delete(route.format(id=case_id))

    assert response.status_code == 200
    db.expire_all()
    assert db.query(Case).filter(Case.id == UUID(case_id)).first() is None
    assert upload_files() == files_before


def test_full_workflow_from_registration_to_pdf(client, db, asr):
    case_id = register(client).json()["id"]

    assert upload_to(client, case_id).status_code == 200
    complete_and_approve(client, case_id)
    pdf = client.get(f"/api/pdf/generate/{case_id}")

    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    listed = {c["id"]: c for c in client.get("/api/review/cases", params={"limit": 100}).json()["cases"]}
    assert listed[case_id]["status"] == "APPROVED"
    assert (listed[case_id]["has_transcript"], listed[case_id]["has_fir_draft"]) == (True, True)
    # An approved case is final: it cannot be deleted. Remove its files here.
    for path in Path(settings.PDF_OUTPUT_DIR).glob(f"FIR_{case_id}_*.pdf"):
        path.unlink()
    (Path(settings.UPLOAD_DIR) / f"{case_id}.wav").unlink()


# ============================================================ privacy

def test_registration_values_never_reach_the_logs(client, caplog, asr, monkeypatch):
    monkeypatch.setattr(settings, "DEBUG", True)
    values = {
        **FULL, "complainant_name": "Zubeida Marfatia", "complainant_address": "77 Unique Synthetic Road",
        "complainant_phone": "+91 91234 56789", "incident_description": "Unmistakable synthetic account.",
        "official_fir_number": "FIR-UNIQUE-4471", "registering_officer_label": "Officer Ximena",
    }

    with caplog.at_level(logging.DEBUG):
        case_id = client.post(REGISTER, json=values).json()["id"]
        client.patch(f"/api/review/case/{case_id}", json={"district": "Distinct Synthetic District"})
        client.get("/api/review/cases")
        client.get(f"/api/review/case/{case_id}")
        upload_to(client, case_id)
        client.post(REGISTER, json={**values, "complainant_phone": "invalid phone Zubeida"})

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert caplog.records  # the capture really sees application logging
    for value in (*values.values(), "Distinct Synthetic District", "Zubeida", "Ximena"):
        if value not in ("hi",):
            assert str(value) not in logged, value
    client.delete(f"/api/review/case/{case_id}")
