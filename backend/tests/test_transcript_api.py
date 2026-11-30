"""
Versioned transcript API (M1.3): original creation at upload, human
corrections as new versions, stale-version protection, current-version
selection and version history.

Synthetic data only, on the disposable test database. The speech service is
replaced by a fake; no audio is transcribed and no network is used.
"""

import logging
import threading
import unicodedata
from uuid import UUID, uuid4

import pytest
from conftest import INTAKE_FORM
from conftest import legacy_approve
from sqlalchemy.exc import IntegrityError

from core.config import settings

ORIGINAL = "My name is Asha Verma. My bag was taken in Delhi."
ORIGINAL_FIELDS = {"id", "case_id", "text", "audio_filename", "duration_seconds", "created_at"}
VERSION_FIELDS = {
    "version_number", "origin", "parent_version_id", "is_current", "author_label",
    "identity_assurance", "correction_reason", "asr_metadata", "version_created",
}


# --- helpers --------------------------------------------------------------------

def _url(case_id):
    return f"/api/upload/transcript/{case_id}"


DEFAULT_REASON = "Synthetic correction reason"


def _correct(client, case_id, text, base_version, **fields):
    """PUT a correction. A reason is required (C9): one is sent unless ``reason`` is
    given; ``reason=None`` leaves the field out of the request."""
    fields = {"reason": DEFAULT_REASON, **fields}
    data = {"text": text, "base_version": base_version,
            **{name: value for name, value in fields.items() if value is not None}}
    return client.put(_url(case_id), data=data)


def _history(client, case_id):
    response = client.get(f"{_url(case_id)}/versions")
    assert response.status_code == 200
    return response.json()


def _stored(db, case_id):
    """All stored versions of a case as plain tuples, oldest first."""
    from models.models import Transcript

    db.expire_all()
    case_id = UUID(str(case_id))
    rows = db.query(Transcript).filter(Transcript.case_id == case_id).order_by(Transcript.version_number).all()
    return [
        (str(r.id), r.version_number, r.origin, r.parent_version_id and str(r.parent_version_id),
         r.text, r.audio_filename, r.duration_seconds, r.asr_metadata, r.author_label,
         r.identity_assurance, r.correction_reason, r.created_at)
        for r in rows
    ]


@pytest.fixture()
def case(make_case):
    return make_case(text=ORIGINAL)


@pytest.fixture()
def legacy_case(db):
    """A case whose transcript predates versioning (as migration 0002 leaves it)."""
    from models.models import Case, LanguageEnum, Transcript, TranscriptOrigin

    legacy = Case(language=LanguageEnum.ENGLISH)
    legacy.transcripts.append(Transcript(
        version_number=1, origin=TranscriptOrigin.LEGACY_UNVERSIONED,
        text="Synthetic legacy transcript.", audio_filename="legacy.wav", duration_seconds="3.0",
    ))
    db.add(legacy)
    db.commit()
    return legacy


@pytest.fixture()
def upload(client, monkeypatch):
    """Upload synthetic audio through the real route with a fake speech service."""
    from asr_fakes import install_fake_asr

    created = []

    def _upload(result=None):
        async def fake_transcribe(path, language=None):
            return result or {
                "text": ORIGINAL, "language": "en", "confidence": 0.93, "duration": 4.2,
                "word_count": 11, "is_real": True, "service": "deepgram",
                "reported_language": "en-IN", "model": "nova-2", "requested_language": None,
                "request_options": {"model": "nova-2", "smart_format": "true", "punctuate": "true",
                                    "diarize": "false", "utterances": "true", "mip_opt_out": "true",
                                    "detect_language": "true"},
            }
        install_fake_asr(monkeypatch, fake_transcribe)
        response = client.post(
            "/api/upload/audio",
            data=INTAKE_FORM, files={"file": ("synthetic.wav", b"synthetic audio bytes", "audio/wav")},
        )
        if response.status_code == 202:
            created.append(response.json()["case_id"])
        return response

    yield _upload
    for case_id in created:  # removes the synthetic audio file again
        client.delete(f"/api/review/case/{case_id}")


# --- A. Original ASR transcript creation -------------------------------------------

def test_upload_creates_the_original_as_version_one(upload, client, db):
    """Created by the background processing, which the test client waits for."""
    response = upload()

    assert response.status_code == 202
    body = response.json()

    (row,) = _stored(db, body["case_id"])
    version_id, number, origin, parent = row[:4]
    assert version_id == client.get(_url(body["case_id"])).json()["id"]
    assert (number, origin, parent) == (1, "ASR_ORIGINAL", None)
    assert row[4] == ORIGINAL


def test_upload_answers_202_with_the_case_and_its_processing_status(upload, client, db):
    """The transcript is no longer in the answer: it is made in the background."""
    body = upload().json()

    assert set(body) == {"success", "message", "case_id", "processing_status"}
    assert (body["success"], body["processing_status"]) == (True, "queued")
    # What the answer used to carry is stored with the case and its transcript
    row = _stored(db, body["case_id"])[0]
    assert row[5] == f"{body['case_id']}.wav"  # the server's name; never the client's
    assert client.get(f"/api/review/case/{body['case_id']}").json()["case"]["language"] == "en"


def test_original_has_no_author_and_no_identity_assurance(upload, db):
    """Nobody wrote the ASR output: nothing is fabricated."""
    row = _stored(db, upload().json()["case_id"])[0]

    author_label, identity_assurance, correction_reason = row[8:11]
    assert (author_label, identity_assurance, correction_reason) == (None, None, None)


def test_upload_stores_the_allowlisted_asr_metadata(upload, db):
    from asr_fakes import FAKE_DECODING

    metadata = _stored(db, upload().json()["case_id"])[0][7]

    guards = metadata.pop("guards")
    assert metadata == {
        "engine": "fake", "model": "fake-asr", "model_revision": "fake-revision-1",
        "requested_language": "en", "duration_seconds": 4.2, "word_count": 11, "segment_count": 2,
        "decoding": FAKE_DECODING,
        # recorded by the processing pipeline for every upload
        "detected_language": "en", "declared_language": "en", "language_source": "declared",
    }
    assert set(guards) >= {"repetition_min_run", "segments_from_engine", "segments_flagged"}
    assert ORIGINAL not in str(metadata) and ORIGINAL not in str(guards)


def test_a_minimal_service_result_keeps_only_what_it_has():
    """Keys the service does not return are simply absent."""
    from services.transcript_versions import build_asr_metadata

    assert build_asr_metadata({"text": ORIGINAL, "language": "en", "duration": 1.0}) == {
        "duration_seconds": 1.0}


def test_asr_metadata_never_stores_anything_off_the_allowlist():
    from services.transcript_versions import build_asr_metadata

    secret = "dg-synthetic-secret-value"
    metadata = build_asr_metadata({
        "text": ORIGINAL, "language": "en", "duration": 2.0, "service": "deepgram",
        # everything below must be dropped
        "api_key": secret, "Authorization": f"Token {secret}", "headers": {"Authorization": secret},
        "api_url": f"https://example.invalid/?token={secret}", "raw_response": {"results": [ORIGINAL]},
        "words": [{"word": "Asha"}], "transcript": ORIGINAL, "request_id": "synthetic-request-id",
        "confidence": "0.9",                       # wrong type: dropped, not converted
        "word_count": True,                        # a bool is not a count
        "model": "m" * 101,                        # too long
        "request_options": {"punctuate": "true", "callback": f"https://example.invalid/{secret}",
                            "keywords": ORIGINAL, "language": "x" * 21, "diarize": 5},
        "segments": [{"text": ORIGINAL}],          # segments are rows, never metadata
        "duration": float("nan"),                  # not JSON
        "decoding": {"beam_size": 5, "initial_prompt": ORIGINAL, "hotwords": secret,
                     "temperature": [0.0, float("inf")], "vad_filter": True},
        "engine_versions": {"faster-whisper": "1.2.1", "secret-package": secret},
        "guards": {"segments_flagged": 1, "note": secret, "timestamps_adjusted": float("inf")},
    })

    assert metadata == {"engine": "deepgram", "request_options": {"punctuate": "true"},
                        "decoding": {"beam_size": 5, "vad_filter": True},
                        "engine_versions": {"faster-whisper": "1.2.1"},
                        "guards": {"segments_flagged": 1}}
    assert secret not in str(metadata) and "Asha" not in str(metadata)


def test_build_asr_metadata_returns_none_when_nothing_is_permitted():
    from services.transcript_versions import build_asr_metadata

    assert build_asr_metadata({"text": ORIGINAL, "api_key": "x"}) is None
    assert build_asr_metadata({}) is None


def test_speech_service_reports_execution_metadata_without_credentials(monkeypatch, tmp_path):
    """The additive keys of the real service result, with a fake HTTP session."""
    import asyncio
    import aiohttp
    from services.asr.deepgram import deepgram_service

    payload = {
        "metadata": {"duration": 4.2, "detected_language": "hi"},
        "results": {"channels": [{"alternatives": [{"transcript": "synthetic words here", "confidence": 0.9}]}]},
    }

    class FakeResponse:
        status = 200
        async def json(self): return payload
        async def text(self): return ""
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False

    class FakeSession:
        def __init__(self, *args, **kwargs): pass  # accepts timeout=...
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False
        def post(self, url, headers=None, params=None, data=None): return FakeResponse()

    key = "dg-synthetic-key-not-real"
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", key)
    monkeypatch.setattr(aiohttp, "ClientSession", FakeSession)
    audio = tmp_path / "synthetic.wav"
    audio.write_bytes(b"synthetic audio bytes")

    result = asyncio.run(deepgram_service.transcribe(str(audio), language="hi"))

    assert result["model"] == "nova-2"
    assert result["requested_language"] == "hi" and result["reported_language"] == "hi"
    assert result["request_options"]["mip_opt_out"] == "true"
    assert key not in str(result) and "Authorization" not in str(result)
    for existing in ("text", "language", "confidence", "duration", "word_count", "is_real", "service"):
        assert existing in result


def test_a_second_upload_never_touches_an_existing_transcript(upload, db):
    first = upload().json()["case_id"]
    before = _stored(db, first)

    second = upload().json()["case_id"]

    assert second != first
    assert _stored(db, first) == before
    assert len(_stored(db, second)) == 1


# --- B. Human correction -------------------------------------------------------------

def test_correction_creates_version_two(client, db, case):
    response = _correct(client, case.id, "Corrected text.", 1)

    assert response.status_code == 200
    body = response.json()
    assert (body["version_number"], body["origin"], body["text"]) == (2, "HUMAN_CORRECTION", "Corrected text.")
    assert body["version_created"] is True and body["is_current"] is True
    assert len(_stored(db, case.id)) == 2


def test_correction_is_linked_to_its_parent(client, db, case):
    original_id = _stored(db, case.id)[0][0]

    body = _correct(client, case.id, "Corrected text.", 1).json()

    assert body["parent_version_id"] == original_id
    assert body["case_id"] == str(case.id)
    stored = _stored(db, case.id)
    assert stored[1][3] == original_id and stored[1][0] == body["id"]


def test_correction_is_recorded_as_unauthenticated(client, db, case):
    body = _correct(client, case.id, "Corrected text.", 1,
                    author_label="typed label", reason="typed reason").json()

    assert body["identity_assurance"] == "UNAUTHENTICATED"
    assert (body["author_label"], body["correction_reason"]) == ("typed label", "typed reason")
    assert _stored(db, case.id)[1][8:11] == ("typed label", "UNAUTHENTICATED", "typed reason")


def test_author_label_is_optional_and_never_invented(client, db, case):
    body = _correct(client, case.id, "Corrected text.", 1, author_label="   ").json()

    assert body["author_label"] is None and body["correction_reason"] == DEFAULT_REASON
    assert body["identity_assurance"] == "UNAUTHENTICATED"
    assert _stored(db, case.id)[1][8:11] == (None, "UNAUTHENTICATED", DEFAULT_REASON)


@pytest.mark.parametrize("reason", [None, "", " ", "   \t\n  "],
                         ids=["missing", "empty", "space", "whitespace-only"])
def test_reason_is_required_and_nothing_is_stored_without_one(client, db, case, reason):
    before = _stored(db, case.id)

    response = _correct(client, case.id, "Corrected text.", 1, reason=reason)

    assert response.status_code == 422
    assert response.json() == {
        "detail": "A reason for the correction is required. Nothing was stored."}
    assert _stored(db, case.id) == before
    assert len(before) == 1


def test_reason_is_stored_exactly_as_submitted(client, db, case):
    reason = "  Misheard: 'Delhi' -> 'Dilli'  "
    body = _correct(client, case.id, "Corrected text.", 1, reason=reason).json()

    assert body["correction_reason"] == reason
    assert _stored(db, case.id)[1][10] == reason


def test_missing_reason_is_refused_before_the_version_check(client, db, case):
    """Even a correction based on a stale version cannot be stored without a reason."""
    assert _correct(client, case.id, "Second.", 1).status_code == 200
    before = _stored(db, case.id)
    assert _correct(client, case.id, "Third.", 2, reason="").status_code == 422
    assert _correct(client, case.id, "Third.", 1, reason=None).status_code == 422
    assert _stored(db, case.id) == before


def test_legacy_put_cannot_bypass_immutability_or_the_audit_fields(client, db, case):
    """
    The legacy PUT only ever adds a version through create_correction: revision 1
    stays byte-identical, the new version names its parent and its reason, and the
    identity assurance is set by the server.
    """
    from sqlalchemy import text as sql

    def raw_rows():
        db.expire_all()
        return [tuple(r) for r in db.execute(sql(
            "SELECT * FROM transcripts WHERE case_id = :c ORDER BY version_number"),
            {"c": UUID(str(case.id)).hex}).fetchall()]

    first = raw_rows()[0]
    body = _correct(client, case.id, "Corrected text.", 1, reason="Audit reason",
                    identity_assurance="VERIFIED", origin="ASR_ORIGINAL", version_number=1,
                    parent_version_id=str(uuid4())).json()

    rows = raw_rows()
    assert rows[0] == first and len(rows) == 2
    assert body["version_number"] == 2 and body["origin"] == "HUMAN_CORRECTION"
    assert body["parent_version_id"] == str(_stored(db, case.id)[0][0])
    assert (body["correction_reason"], body["identity_assurance"]) == (
        "Audit reason", "UNAUTHENTICATED")
    assert client.get(f"{_url(case.id)}?version=1").json()["text"] == ORIGINAL


def test_legacy_put_and_workspace_post_build_one_version_chain(client, db, case):
    """Both endpoints store versions the same way; the POST keeps working."""
    assert _correct(client, case.id, "Second.", 1, reason="via PUT").status_code == 200
    posted = client.post(f"{_url(case.id)}/revisions",
                         json={"base_version": 2, "reason": "via POST", "text": "Third."})
    assert posted.status_code == 201
    assert posted.json()["parent_version_id"] == str(_stored(db, case.id)[1][0])
    refused = client.post(f"{_url(case.id)}/revisions",
                          json={"base_version": 3, "reason": "  ", "text": "Fourth."})
    assert refused.status_code == 422
    stored = _stored(db, case.id)
    assert [(v[1], v[4], v[10]) for v in stored] == [
        (1, ORIGINAL, None), (2, "Second.", "via PUT"), (3, "Third.", "via POST")]


def test_client_cannot_supply_identity_origin_or_version_claims(client, db, case):
    """Extra form fields are not accepted as claims; the server decides."""
    body = _correct(
        client, case.id, "Corrected text.", 1,
        identity_assurance="AUTHENTICATED_OFFICER", origin="ASR_ORIGINAL", version_number=7,
        parent_version_id=str(uuid4()), verified="true", officer_id="X-1", asr_metadata='{"engine": "x"}',
    ).json()

    assert body["identity_assurance"] == "UNAUTHENTICATED"
    assert (body["origin"], body["version_number"], body["asr_metadata"]) == ("HUMAN_CORRECTION", 2, None)
    stored = _stored(db, case.id)[1]
    assert stored[1:3] == (2, "HUMAN_CORRECTION") and stored[9] == "UNAUTHENTICATED"
    assert "AUTHENTICATED_OFFICER" not in str(stored) and "X-1" not in str(stored)


def test_no_response_field_claims_verification(client, case):
    body = _correct(client, case.id, "Corrected text.", 1, author_label="typed label").json()

    assert not [name for name in body if "verif" in name.lower() or "officer" in name.lower()]


def test_original_is_unchanged_by_corrections(client, db, case):
    original = _stored(db, case.id)[0]

    _correct(client, case.id, "Second.", 1)
    _correct(client, case.id, "Third.", 2)

    assert _stored(db, case.id)[0] == original


def test_an_earlier_correction_is_unchanged_by_a_later_one(client, db, case):
    _correct(client, case.id, "Second.", 1, author_label="first editor")
    second = _stored(db, case.id)[1]

    _correct(client, case.id, "Third.", 2, author_label="second editor")

    assert _stored(db, case.id)[1] == second


def test_version_three_is_made_from_version_two(client, db, case):
    two = _correct(client, case.id, "Second.", 1).json()

    three = _correct(client, case.id, "Third.", 2).json()

    assert three["version_number"] == 3 and three["parent_version_id"] == two["id"]
    assert [row[1] for row in _stored(db, case.id)] == [1, 2, 3]


def test_text_is_stored_exactly_as_submitted(client, db, case):
    text = "  Leading space, CRLF\r\nand Café / Café\t "

    body = _correct(client, case.id, text, 1).json()

    assert body["text"] == text
    assert _stored(db, case.id)[1][4] == text


@pytest.mark.parametrize("status", ["DRAFT", "REVIEWED", "REJECTED"])
def test_correction_can_be_made_until_the_case_is_approved(client, db, case, status):
    from models.models import CaseStatusEnum

    case.status = CaseStatusEnum(status)
    db.commit()

    assert _correct(client, case.id, "Corrected text.", 1).status_code == 200


def test_correction_of_an_approved_case_is_refused_and_stores_nothing(client, db, case):
    legacy_approve(case.id, draft=False)  # SQL: the models refuse it without a snapshot
    db.expire_all()

    response = _correct(client, case.id, "Corrected text.", 1)

    assert response.status_code == 400
    assert response.json() == {"detail": "This case is approved and can no longer be changed."}
    assert len(_stored(db, case.id)) == 1


def test_correction_does_not_log_text_label_or_reason(client, case, caplog):
    with caplog.at_level(logging.DEBUG):
        _correct(client, case.id, "Zubeida Marfatia corrected text", 1,
                 author_label="Quillon Label", reason="Bazaar Reason")

    for word in ("Zubeida", "Marfatia", "Quillon", "Bazaar"):
        assert word not in caplog.text


# --- Validation ------------------------------------------------------------------------

def test_missing_expected_version_is_rejected(client, db, case):
    response = client.put(_url(case.id), data={"text": "Corrected text."})

    assert response.status_code == 422
    assert len(_stored(db, case.id)) == 1


@pytest.mark.parametrize("base_version", ["0", "-1", "abc", "1.5", ""])
def test_invalid_expected_version_is_rejected(client, db, case, base_version):
    response = _correct(client, case.id, "Corrected text.", base_version)

    assert response.status_code == 422
    assert len(_stored(db, case.id)) == 1


@pytest.mark.parametrize("text", ["", "   ", "\n\t "])
def test_blank_text_is_rejected(client, db, case, text):
    response = _correct(client, case.id, text, 1)

    assert response.status_code == 422
    assert len(_stored(db, case.id)) == 1


def test_missing_text_is_rejected(client, db, case):
    assert client.put(_url(case.id), data={"base_version": 1}).status_code == 422
    assert len(_stored(db, case.id)) == 1


def test_overlong_author_label_or_reason_is_rejected(client, db, case):
    assert _correct(client, case.id, "Corrected.", 1, author_label="a" * 256).status_code == 422
    assert _correct(client, case.id, "Corrected.", 1, reason="r" * 2001).status_code == 422
    assert len(_stored(db, case.id)) == 1

    assert _correct(client, case.id, "Corrected.", 1, author_label="a" * 255, reason="r" * 2000).status_code == 200


# --- C. Stale-version protection ---------------------------------------------------------

def test_stale_version_is_rejected_with_409_and_stores_nothing(client, db, case):
    _correct(client, case.id, "Second.", 1)
    before = _stored(db, case.id)

    response = _correct(client, case.id, "Based on the old version.", 1)

    assert response.status_code == 409
    assert response.headers["X-Current-Transcript-Version"] == "2"
    assert "Nothing was stored" in response.json()["detail"]
    assert _stored(db, case.id) == before


def test_conflict_response_contains_no_transcript_text(client, case):
    _correct(client, case.id, "Zubeida Marfatia second version", 1)

    response = _correct(client, case.id, "Quillon Bazaar stale text", 1)

    assert response.status_code == 409
    for word in ("Zubeida", "Marfatia", "Quillon", "Bazaar", "Asha"):
        assert word not in response.text


def test_expected_version_ahead_of_the_current_one_is_rejected(client, db, case):
    response = _correct(client, case.id, "Corrected.", 5)

    assert response.status_code == 409
    assert response.headers["X-Current-Transcript-Version"] == "1"
    assert len(_stored(db, case.id)) == 1


def test_another_cases_version_number_does_not_authorise_a_correction(client, db, case, make_case):
    """Versions are per case: case B at version 1 cannot be corrected 'from version 2'."""
    other = make_case(text="Other case.")
    _correct(client, case.id, "Second.", 1)

    response = _correct(client, other.id, "Corrected.", 2)

    assert response.status_code == 409
    assert len(_stored(db, other.id)) == 1


def test_correction_lost_to_a_concurrent_request_is_reported_as_stale(db, case, monkeypatch):
    """
    Two requests both read version 1. The other one commits version 2 first;
    this one must store nothing and report the conflict.
    """
    import services.transcript_versions as versions
    from database import SessionLocal

    real_lookup = versions.get_current_transcript
    raced = []

    def lookup_then_lose_the_race(session, case_id):
        current = real_lookup(session, case_id)
        if not raced:
            raced.append(True)
            other = SessionLocal()
            try:
                outcome = versions.create_correction(other, case_id, "The other request.", 1)
                assert outcome.status == "created"
            finally:
                other.close()
        return current

    monkeypatch.setattr(versions, "get_current_transcript", lookup_then_lose_the_race)
    outcome = versions.create_correction(db, case.id, "This request.", 1)

    assert outcome.status == "stale" and outcome.current_version == 2 and outcome.version is None
    stored = _stored(db, case.id)
    assert [row[1] for row in stored] == [1, 2]
    assert stored[1][4] == "The other request."


def test_simultaneous_corrections_produce_exactly_one_new_version(client, db, case):
    results = []
    barrier = threading.Barrier(6)
    case_id = str(case.id)  # read once: the test's own session is not shared between threads

    def attempt(index):
        barrier.wait()
        results.append(_correct(client, case_id, f"Attempt {index}.", 1).status_code)

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(results) == [200] + [409] * 5
    stored = _stored(db, case_id)
    assert [row[1] for row in stored] == [1, 2]
    assert stored[1][3] == stored[0][0]


def test_database_failure_during_correction_is_generic_and_stores_nothing(client, db, case, monkeypatch, caplog):
    import services.transcript_versions as versions

    def boom(*args, **kwargs):
        raise RuntimeError("Zubeida Marfatia secret detail")

    monkeypatch.setattr(versions, "Transcript", boom)
    with caplog.at_level(logging.DEBUG):
        response = _correct(client, case.id, "Corrected.", 1)

    assert response.status_code == 500
    assert response.json() == {"detail": "Transcript correction failed due to an internal error."}
    assert "Zubeida" not in response.text + caplog.text
    assert len(_stored(db, case.id)) == 1


# --- D. Identical correction ----------------------------------------------------------------

def test_identical_correction_creates_no_version(client, db, case):
    before = _stored(db, case.id)

    response = _correct(client, case.id, ORIGINAL, 1, author_label="typed label", reason="typed reason")

    assert response.status_code == 200
    body = response.json()
    assert body["version_created"] is False
    assert (body["version_number"], body["origin"], body["is_current"]) == (1, "ASR_ORIGINAL", True)
    assert body["author_label"] is None  # the unchanged current version is returned as stored
    assert _stored(db, case.id) == before


def test_identical_to_the_current_correction_creates_no_version(client, db, case):
    _correct(client, case.id, "Second.", 1)

    body = _correct(client, case.id, "Second.", 2).json()

    assert body["version_created"] is False and body["version_number"] == 2
    assert len(_stored(db, case.id)) == 2


def test_returning_to_earlier_wording_is_a_new_version(client, db, case):
    """Identity is judged against the current version only."""
    _correct(client, case.id, "Second.", 1)

    body = _correct(client, case.id, ORIGINAL, 2).json()

    assert body["version_created"] is True and body["version_number"] == 3


@pytest.mark.parametrize("variant", [
    ORIGINAL + " ",
    " " + ORIGINAL,
    ORIGINAL.upper(),
    ORIGINAL.replace(". ", ".\n"),
    ORIGINAL + "\n",
])
def test_text_differing_only_in_whitespace_or_case_is_a_new_version(client, db, case, variant):
    body = _correct(client, case.id, variant, 1).json()

    assert body["version_created"] is True and body["text"] == variant
    assert len(_stored(db, case.id)) == 2


def test_unicode_forms_are_not_normalised_before_comparison(client, db, make_case):
    composed = unicodedata.normalize("NFC", "Café में चोरी")
    decomposed = unicodedata.normalize("NFD", composed)
    assert composed != decomposed
    case = make_case(text=composed)

    body = _correct(client, case.id, decomposed, 1).json()

    assert body["version_created"] is True and body["text"] == decomposed
    assert _correct(client, case.id, decomposed, 2).json()["version_created"] is False


def test_identical_text_based_on_a_stale_version_is_still_a_conflict(client, case):
    _correct(client, case.id, "Second.", 1)

    assert _correct(client, case.id, "Second.", 1).status_code == 409


# --- E. Current-version retrieval --------------------------------------------------------------

def test_transcript_endpoint_returns_the_current_version(client, case):
    _correct(client, case.id, "Second.", 1)
    _correct(client, case.id, "Third.", 2)

    body = client.get(_url(case.id)).json()

    assert (body["text"], body["version_number"], body["is_current"]) == ("Third.", 3, True)


def test_a_specific_version_can_be_requested(client, case):
    _correct(client, case.id, "Second.", 1)

    one = client.get(_url(case.id), params={"version": 1}).json()
    two = client.get(_url(case.id), params={"version": 2}).json()

    assert (one["text"], one["origin"], one["is_current"]) == (ORIGINAL, "ASR_ORIGINAL", False)
    assert (two["text"], two["origin"], two["is_current"]) == ("Second.", "HUMAN_CORRECTION", True)
    assert client.get(_url(case.id), params={"version": 9}).status_code == 404
    assert client.get(_url(case.id), params={"version": 0}).status_code == 422


def test_case_detail_returns_the_current_version(client, case):
    _correct(client, case.id, "Second.", 1)
    _correct(client, case.id, "Third.", 2)

    transcript = client.get(f"/api/review/case/{case.id}").json()["transcript"]

    assert (transcript["text"], transcript["version_number"], transcript["is_current"]) == ("Third.", 3, True)


def test_entity_extraction_reads_the_current_version(client, case):
    """The lookup only; the extraction pipeline itself is unchanged."""
    _correct(client, case.id, "My name is Rohan Mehta. My phone was taken in Pune.", 1)

    extracted = client.post(f"/api/ner/extract/{case.id}")

    assert extracted.status_code == 200
    assert extracted.json()["entities"]["person_names"] == ["Rohan Mehta"]


def test_current_version_does_not_depend_on_insertion_or_storage_order(db, make_case):
    """Highest version_number wins even when rows were stored out of order."""
    from models.models import IdentityAssurance, Transcript, TranscriptOrigin
    from services.transcript_versions import get_current_transcript, list_transcript_versions

    cases = [make_case(text=f"Case {i}.") for i in range(3)]
    for number in (2, 3):
        for case in reversed(cases):
            parent = get_current_transcript(db, case.id)
            db.add(Transcript(
                case_id=case.id, version_number=number, parent_version_id=parent.id,
                origin=TranscriptOrigin.HUMAN_CORRECTION,
                identity_assurance=IdentityAssurance.UNAUTHENTICATED, text=f"v{number}",
            ))
            db.commit()

    for case in cases:
        assert get_current_transcript(db, case.id).version_number == 3
        assert [v.version_number for v in list_transcript_versions(db, case.id)] == [1, 2, 3]
        db.expire_all()
        assert case.transcript.version_number == 3  # ORM convenience property agrees


def test_recording_fields_stay_available_after_a_correction(client, case):
    """Existing clients read audio_filename from the transcript response."""
    _correct(client, case.id, "Second.", 1)

    body = client.get(_url(case.id)).json()

    assert body["version_number"] == 2 and body["audio_filename"] == "synthetic.wav"


def test_no_route_uses_an_unordered_transcript_lookup():
    """Every transcript read goes through the version-aware helpers."""
    import re
    from conftest import BACKEND_DIR

    for path in sorted((BACKEND_DIR / "routes").glob("*.py")):
        source = path.read_text()
        assert not re.search(r"query\(Transcript\)", source), path.name


# --- F. Version history --------------------------------------------------------------------------

def test_history_lists_every_version_in_ascending_order(client, case):
    _correct(client, case.id, "Second.", 1, author_label="first editor", reason="first reason")
    _correct(client, case.id, "Third.", 2)

    history = _history(client, case.id)

    assert history["case_id"] == str(case.id)
    assert (history["total"], history["current_version"]) == (3, 3)
    versions = history["versions"]
    assert [v["version_number"] for v in versions] == [1, 2, 3]
    assert [v["origin"] for v in versions] == ["ASR_ORIGINAL", "HUMAN_CORRECTION", "HUMAN_CORRECTION"]
    assert [v["text"] for v in versions] == [ORIGINAL, "Second.", "Third."]
    assert [v["is_current"] for v in versions] == [False, False, True]
    assert versions[0]["parent_version_id"] is None
    assert versions[1]["parent_version_id"] == versions[0]["id"]
    assert versions[2]["parent_version_id"] == versions[1]["id"]
    assert (versions[1]["author_label"], versions[1]["correction_reason"]) == ("first editor", "first reason")
    assert [v["identity_assurance"] for v in versions] == [None, "UNAUTHENTICATED", "UNAUTHENTICATED"]
    for version in versions:
        assert ORIGINAL_FIELDS | VERSION_FIELDS - {"version_created"} <= set(version)
        assert version["created_at"] and version["case_id"] == str(case.id)


def test_history_of_an_uncorrected_case_has_one_entry(client, case):
    history = _history(client, case.id)

    assert (history["total"], history["current_version"]) == (1, 1)
    assert history["versions"][0]["is_current"] is True


def test_history_exposes_only_the_stored_allowlisted_asr_metadata(upload, client, db):
    case_id = upload().json()["case_id"]

    history = client.get(f"{_url(case_id)}/versions")

    stored = _stored(db, case_id)[0][7]
    assert history.json()["versions"][0]["asr_metadata"] == stored
    assert "words_json" not in history.text and "raw_response" not in history.text


def test_history_is_not_changed_by_reading_it(client, db, case):
    _correct(client, case.id, "Second.", 1)
    before = _stored(db, case.id)

    _history(client, case.id)
    client.get(_url(case.id))
    client.get(f"/api/review/case/{case.id}")

    assert _stored(db, case.id) == before


# --- Legacy transcripts ----------------------------------------------------------------------------

def test_legacy_transcript_is_retrieved_as_legacy(client, legacy_case):
    body = client.get(_url(legacy_case.id)).json()

    assert body["text"] == "Synthetic legacy transcript."
    assert (body["origin"], body["version_number"], body["is_current"]) == ("LEGACY_UNVERSIONED", 1, True)
    assert body["asr_metadata"] is None and body["author_label"] is None
    assert body["identity_assurance"] is None and body["parent_version_id"] is None
    assert client.get(f"/api/review/case/{legacy_case.id}").json()["transcript"]["origin"] == "LEGACY_UNVERSIONED"


def test_correcting_a_legacy_transcript_never_relabels_it(client, db, legacy_case):
    legacy = _stored(db, legacy_case.id)[0]

    body = _correct(client, legacy_case.id, "Corrected legacy text.", 1).json()

    assert body["version_number"] == 2 and body["parent_version_id"] == legacy[0]
    stored = _stored(db, legacy_case.id)
    assert stored[0] == legacy                          # untouched, still LEGACY_UNVERSIONED
    origins = [v["origin"] for v in _history(client, legacy_case.id)["versions"]]
    assert origins == ["LEGACY_UNVERSIONED", "HUMAN_CORRECTION"]
    assert "ASR_ORIGINAL" not in origins


def test_identical_correction_of_a_legacy_transcript_creates_nothing(client, db, legacy_case):
    body = _correct(client, legacy_case.id, "Synthetic legacy transcript.", 1).json()

    assert body["version_created"] is False and body["origin"] == "LEGACY_UNVERSIONED"
    assert len(_stored(db, legacy_case.id)) == 1


# --- Invalid parent / version relationships (below the API) ------------------------------------------

def test_a_parent_from_another_case_is_rejected_by_the_database(db, case, make_case):
    from models.models import IdentityAssurance, Transcript, TranscriptOrigin
    from services.transcript_versions import get_current_transcript

    other = make_case(text="Other case.")
    foreign_parent = get_current_transcript(db, other.id)
    db.add(Transcript(
        case_id=case.id, version_number=2, parent_version_id=foreign_parent.id,
        origin=TranscriptOrigin.HUMAN_CORRECTION,
        identity_assurance=IdentityAssurance.UNAUTHENTICATED, text="Cross-case correction.",
    ))

    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    assert len(_stored(db, case.id)) == 1


@pytest.mark.parametrize("fields", [
    dict(version_number=2, origin="HUMAN_CORRECTION", parent=False),            # correction without parent
    dict(version_number=3, origin="HUMAN_CORRECTION", parent=True),             # skips a version
    dict(version_number=2, origin="ASR_ORIGINAL", parent=True),                 # second "original"
    dict(version_number=2, origin="HUMAN_CORRECTION", parent=True, identity_assurance=None),
    dict(version_number=2, origin="HUMAN_CORRECTION", parent=True, identity_assurance="AUTHENTICATED_OFFICER"),
    dict(version_number=1, origin="ASR_ORIGINAL", parent=False),                # replaces version 1
])
def test_invalid_version_relationships_are_rejected_by_the_database(db, case, fields):
    from models.models import Transcript
    from services.transcript_versions import get_current_transcript

    fields = dict(fields)
    parent = get_current_transcript(db, case.id) if fields.pop("parent") else None
    fields.setdefault("identity_assurance", "UNAUTHENTICATED" if fields["origin"] == "HUMAN_CORRECTION" else None)
    db.add(Transcript(case_id=case.id, parent_version_id=parent.id if parent else None,
                      text="Invalid.", **fields))

    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    assert len(_stored(db, case.id)) == 1


# --- Errors for nonexistent cases and transcripts -------------------------------------------------------

def test_unknown_case_returns_404_everywhere(client):
    unknown = uuid4()

    # Every case route answers an unknown case as it answers a case of another
    # officer, before the route runs (services/case_access.py)
    assert client.get(_url(unknown)).json() == {"detail": "Case not found"}
    assert client.get(_url(unknown)).status_code == 404
    assert client.get(f"{_url(unknown)}/versions").status_code == 404
    assert _correct(client, unknown, "Corrected.", 1).status_code == 404
    assert client.get(f"/api/review/case/{unknown}").status_code == 404


def test_malformed_case_id_returns_400_everywhere(client):
    for response in (
        client.get(_url("not-a-uuid")),
        client.get(f"{_url('not-a-uuid')}/versions"),
        _correct(client, "not-a-uuid", "Corrected.", 1),
    ):
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid case ID format"}


def test_case_without_a_transcript(client, db):
    from models.models import Case, LanguageEnum

    empty = Case(language=LanguageEnum.ENGLISH)
    db.add(empty)
    db.commit()

    assert client.get(_url(empty.id)).status_code == 404
    assert client.get(f"{_url(empty.id)}/versions").status_code == 404
    assert _correct(client, empty.id, "Corrected.", 1).status_code == 404
    assert client.get(f"/api/review/case/{empty.id}").json()["transcript"] is None
    assert client.post(f"/api/ner/extract/{empty.id}").json() == {"detail": "Transcript not found for this case"}


# --- G. Response compatibility ---------------------------------------------------------------------------

def test_existing_transcript_fields_are_unchanged(client, db, case):
    stored = _stored(db, case.id)[0]

    body = client.get(_url(case.id)).json()

    assert ORIGINAL_FIELDS <= set(body)
    assert body["id"] == stored[0] and body["case_id"] == str(case.id)
    assert (body["text"], body["audio_filename"], body["duration_seconds"]) == (ORIGINAL, "synthetic.wav", None)
    assert set(body) == ORIGINAL_FIELDS | VERSION_FIELDS   # additions only


def test_case_detail_keeps_its_structure(client, case):
    body = client.get(f"/api/review/case/{case.id}").json()

    assert set(body) == {"case", "transcript", "entities", "fir_draft"}
    assert ORIGINAL_FIELDS <= set(body["transcript"])
    assert body["transcript"]["text"] == ORIGINAL


def test_other_read_only_endpoints_are_unaffected(client, case):
    assert client.get("/health").status_code == 200
    assert client.get("/api/review/stats").status_code == 200
    listing = client.get("/api/review/cases").json()
    assert {"cases", "total"} <= set(listing)
    # The original fields are unchanged; Phase 2.1 added registration fields
    # and the has_transcript / has_fir_draft flags (all additive).
    original = {"id", "language", "status", "created_at", "updated_at"}
    assert original <= set(listing["cases"][0])


def test_deleting_a_corrected_case_removes_all_versions(client, db, case):
    _correct(client, case.id, "Second.", 1)
    _correct(client, case.id, "Third.", 2)

    assert client.delete(f"/api/review/case/{case.id}").status_code == 200

    assert _stored(db, case.id) == []


def test_api_documentation_describes_the_new_operations(client):
    paths = client.app.openapi()["paths"]

    assert set(paths["/api/upload/transcript/{case_id}"]) == {"get", "put"}
    assert set(paths["/api/upload/transcript/{case_id}/versions"]) == {"get"}
    query = [p["name"] for p in paths["/api/upload/transcript/{case_id}"]["get"]["parameters"]]
    assert query == ["case_id", "version"]
    # corrected text, label and reason travel in the body, never in the URL
    assert [p["name"] for p in paths["/api/upload/transcript/{case_id}"]["put"]["parameters"]] == ["case_id"]
