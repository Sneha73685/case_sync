"""
Transcript workspace (C9): timed segments of every version, segment-wise
corrections with a required reason, extraction staleness, and authenticated
playback of the stored recording with HTTP Range support.

Synthetic data only, on the disposable test database and upload folder.
"""

import uuid
from pathlib import Path

import pytest
from conftest import TEST_ORIGIN, create_officer, sign_in
from conftest import assign_officer, legacy_approve
from fastapi.testclient import TestClient
from sqlalchemy import text as sql
from sqlalchemy.exc import IntegrityError

from asr_fakes import fake_transcription
from core.config import settings
from database import SessionLocal
from models.models import (
    Case, CaseStatusEnum, Entity, LanguageEnum, Transcript, TranscriptOrigin, TranscriptSegment,
)
from services.case_files import delete_case_and_files
from services.transcript_versions import new_original_transcript
from services.transcript_workspace import (
    RangeNotSatisfiable, Segment, carry_segments, parse_byte_range, splice_segment_edits,
)

SPOKEN = "My name is Asha Verma. It happened near Lakeview Market. Then I went home."
AUDIO = bytes(range(256)) * 40  # 10240 synthetic bytes; never decoded


# --- fixtures and helpers ------------------------------------------------------

@pytest.fixture()
def segmented(db):
    """A case with an ASR_ORIGINAL version 1 with three stored segments and a recording."""
    case = Case(language=LanguageEnum.ENGLISH)
    db.add(case)
    db.flush()
    db.add(new_original_transcript(case.id, fake_transcription(SPOKEN), "synthetic.wav",
                                   declared_language="en"))
    db.commit()
    recording = Path(settings.UPLOAD_DIR) / f"{case.id}.wav"
    recording.write_bytes(AUDIO)
    yield case.id
    with SessionLocal() as session:
        existing = session.get(Case, case.id)
        if existing is not None:
            delete_case_and_files(session, existing)
    recording.unlink(missing_ok=True)


def _rows(case_id):
    """Every stored column of every version and segment of a case, as raw database values."""
    with SessionLocal() as session:
        versions = session.execute(sql(
            "SELECT * FROM transcripts WHERE case_id = :c ORDER BY version_number"),
            {"c": uuid.UUID(str(case_id)).hex}).fetchall()
        segments = session.execute(sql(
            "SELECT s.* FROM transcript_segments s JOIN transcripts t ON t.id = s.transcript_id "
            "WHERE t.case_id = :c ORDER BY t.version_number, s.segment_index"),
            {"c": uuid.UUID(str(case_id)).hex}).fetchall()
    return [tuple(r) for r in versions], [tuple(r) for r in segments]


def _segments(client, case_id, version):
    response = client.get(f"/api/upload/transcript/{case_id}/segments?version={version}")
    assert response.status_code == 200, response.text
    return response.json()


def _revise(client, case_id, **body):
    return client.post(f"/api/upload/transcript/{case_id}/revisions", json=body)


# --- segments -----------------------------------------------------------------

def test_version_1_segments_are_returned_in_time_order_with_offsets(client, segmented):
    body = _segments(client, segmented, 1)
    assert (body["origin"], body["derived"], body["current_version"]) == ("ASR_ORIGINAL", False, 1)
    segments = body["segments"]
    assert [s["index"] for s in segments] == [0, 1, 2]
    assert [s["text"] for s in segments] == [
        "My name is Asha Verma.", "It happened near Lakeview Market.", "Then I went home."]
    starts = [s["start_seconds"] for s in segments]
    assert starts == sorted(starts) and starts[0] == 0.0
    for s in segments:
        assert SPOKEN[s["char_start"]:s["char_end"]] == s["text"]
        assert s["end_seconds"] >= s["start_seconds"]


def test_segments_of_unknown_case_or_version(client, segmented, make_case):
    url = "/api/upload/transcript/{}/segments"
    assert client.get(url.format(uuid.uuid4())).status_code == 404
    assert client.get(url.format(segmented) + "?version=2").status_code == 404
    assert client.get(url.format(segmented) + "?version=0").status_code == 422
    assert client.get(url.format("not-a-uuid")).status_code == 400
    # Without a version: the current one
    assert client.get(url.format(segmented)).json()["version_number"] == 1
    # A version 1 without stored segments: the plain text only
    plain = make_case(text="Synthetic transcript without segments.")
    assert _segments(client, plain.id, 1)["segments"] == []


def test_has_recording_is_true_when_the_recording_is_stored(client, segmented):
    assert _segments(client, segmented, 1)["has_recording"] is True
    # The same for a correction: the recording belongs to the case
    assert _revise(client, segmented, base_version=1, reason="Synthetic reason",
                   segment_edits=[{"index": 2, "text": "Then I walked home."}]).status_code == 201
    assert _segments(client, segmented, 2)["has_recording"] is True
    assert _segments(client, segmented, 1)["has_recording"] is True


def test_legacy_transcript_naming_an_audio_file_without_a_stored_recording(client, db):
    """
    A legacy transcript can carry an audio file name although no recording is in
    storage: has_recording is false (the audio endpoint answers 404 for it), and
    neither the stored file name nor any storage path is disclosed.
    """
    legacy = Case(language=LanguageEnum.ENGLISH)
    legacy.transcripts.append(Transcript(
        version_number=1, origin=TranscriptOrigin.LEGACY_UNVERSIONED,
        text="Synthetic legacy transcript.", audio_filename="synthetic legacy recording.m4a",
    ))
    db.add(legacy)
    db.commit()
    try:
        response = client.get(f"/api/upload/transcript/{legacy.id}/segments")
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["origin"], body["has_recording"], body["segments"]) == (
            "LEGACY_UNVERSIONED", False, [])
        assert "synthetic legacy recording" not in response.text
        assert settings.UPLOAD_DIR not in response.text
        assert client.get(f"/api/cases/{legacy.id}/audio").status_code == 404
    finally:
        with SessionLocal() as session:
            delete_case_and_files(session, session.get(Case, legacy.id))


# --- creating a revision -------------------------------------------------------

def test_segment_edit_creates_version_2_linked_to_version_1(client, db, segmented):
    response = _revise(client, segmented, base_version=1, reason="Market name misheard",
                       segment_edits=[{"index": 1, "text": "It happened near Lakeside Market."}])
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["version_number"] == 2 and body["version_created"] is True
    assert body["origin"] == "HUMAN_CORRECTION"
    assert body["correction_reason"] == "Market name misheard"
    assert body["identity_assurance"] == "UNAUTHENTICATED"
    assert body["text"] == SPOKEN.replace("Lakeview", "Lakeside")

    first = db.query(Transcript).filter_by(case_id=segmented, version_number=1).one()
    assert body["parent_version_id"] == str(first.id)


def test_version_1_and_its_segments_stay_byte_identical(client, segmented):
    versions_before, segments_before = _rows(segmented)
    segments_api_before = _segments(client, segmented, 1)["segments"]
    first_before = client.get(f"/api/upload/transcript/{segmented}?version=1").json()

    for base, edit in ((1, "It happened near Lakeside Market."), (2, "Then I walked home.")):
        index = 1 if base == 1 else 2
        assert _revise(client, segmented, base_version=base, reason="Correction",
                       segment_edits=[{"index": index, "text": edit}]).status_code == 201

    versions_after, segments_after = _rows(segmented)
    assert versions_after[0] == versions_before[0]
    assert segments_after == segments_before  # no segment added, changed or removed
    assert len(versions_after) == 3
    first_after = client.get(f"/api/upload/transcript/{segmented}?version=1").json()
    assert first_after.pop("is_current") is False and first_before.pop("is_current") is True
    assert first_after == first_before
    assert _segments(client, segmented, 1)["segments"] == segments_api_before


def test_revision_segments_keep_times_and_point_into_their_own_text(client, segmented):
    original = _segments(client, segmented, 1)["segments"]
    _revise(client, segmented, base_version=1, reason="Name spelling",
            segment_edits=[{"index": 0, "text": "My name is Asha Varma, from Delhi."}])
    body = _segments(client, segmented, 2)
    revised_text = client.get(f"/api/upload/transcript/{segmented}?version=2").json()["text"]

    assert body["derived"] is True and body["origin"] == "HUMAN_CORRECTION"
    revised = body["segments"]
    assert [s["index"] for s in revised] == [0, 1, 2]
    assert [(s["start_seconds"], s["end_seconds"]) for s in revised] == \
        [(s["start_seconds"], s["end_seconds"]) for s in original]
    assert revised[0]["text"] == "My name is Asha Varma, from Delhi."
    assert [s["text"] for s in revised[1:]] == [s["text"] for s in original[1:]]
    for s in revised:
        assert revised_text[s["char_start"]:s["char_end"]] == s["text"]
    ends = [s["char_end"] for s in revised]
    assert all(e <= n["char_start"] for e, n in zip(ends, revised[1:]))


def test_revision_of_a_revision_is_made_from_its_parent(client, segmented):
    _revise(client, segmented, base_version=1, reason="r1",
            segment_edits=[{"index": 1, "text": "It happened near Lakeside Market."}])
    response = _revise(client, segmented, base_version=2, reason="r2",
                       segment_edits=[{"index": 2, "text": "Then I went to the police station."}])
    assert response.status_code == 201
    assert response.json()["text"] == (
        "My name is Asha Verma. It happened near Lakeside Market. "
        "Then I went to the police station.")
    texts = [s["text"] for s in _segments(client, segmented, 3)["segments"]]
    assert texts[1:] == ["It happened near Lakeside Market.", "Then I went to the police station."]


@pytest.mark.parametrize("reason", [None, "", "   ", "\n\t"])
def test_reason_is_required(client, segmented, reason):
    before = _rows(segmented)
    body = {"base_version": 1, "segment_edits": [{"index": 0, "text": "Changed."}]}
    if reason is not None:
        body["reason"] = reason
    response = _revise(client, segmented, **body)
    assert response.status_code == 422
    assert _rows(segmented) == before


def test_overlong_reason_is_rejected(client, segmented):
    response = _revise(client, segmented, base_version=1, reason="r" * 2001,
                       segment_edits=[{"index": 0, "text": "Changed."}])
    assert response.status_code == 422


@pytest.mark.parametrize("body", [
    {"segment_edits": [{"index": 9, "text": "No such segment."}]},
    {"segment_edits": [{"index": 0, "text": "   "}]},
    {"segment_edits": [{"index": 0, "text": "A."}, {"index": 0, "text": "B."}]},
    {"segment_edits": [{"index": -1, "text": "Negative."}]},
    {"segment_edits": []},
    {},
    {"text": "Whole text.", "segment_edits": [{"index": 0, "text": "Both."}]},
    {"text": "  "},
    {"segment_edits": [{"index": 0, "text": "x"}], "identity_assurance": "VERIFIED"},
], ids=["unknown-index", "blank-text", "duplicate", "negative", "empty", "neither", "both",
        "blank-whole-text", "extra-field"])
def test_invalid_edits_are_rejected_and_store_nothing(client, segmented, body):
    before = _rows(segmented)
    response = _revise(client, segmented, base_version=1, reason="Reason", **body)
    assert response.status_code == 422, response.text
    assert _rows(segmented) == before


def test_stale_base_version_is_refused_with_409(client, segmented):
    _revise(client, segmented, base_version=1, reason="first",
            segment_edits=[{"index": 0, "text": "First change."}])
    before = _rows(segmented)
    response = _revise(client, segmented, base_version=1, reason="second",
                       segment_edits=[{"index": 1, "text": "Second change."}])
    assert response.status_code == 409
    assert response.headers["X-Current-Transcript-Version"] == "2"
    assert _rows(segmented) == before


def test_identical_edit_stores_nothing(client, segmented):
    before = _rows(segmented)
    response = _revise(client, segmented, base_version=1, reason="No change",
                       segment_edits=[{"index": 0, "text": "My name is Asha Verma."}])
    assert response.status_code == 200
    assert response.json()["version_created"] is False
    assert _rows(segmented) == before


def test_whole_text_revision_of_a_transcript_without_segments(client, make_case):
    case = make_case(text="Synthetic legacy-style transcript.")
    response = _revise(client, case.id, base_version=1, reason="Typo",
                       text="Synthetic legacy style transcript.")
    assert response.status_code == 201
    refused = _revise(client, case.id, base_version=2, reason="Typo",
                      segment_edits=[{"index": 0, "text": "x"}])
    assert refused.status_code == 422


def test_revision_of_an_approved_case_is_refused(client, db, segmented):
    legacy_approve(segmented, draft=False)  # SQL: the models refuse it without a snapshot
    db.expire_all()
    before = _rows(segmented)
    response = _revise(client, segmented, base_version=1, reason="Too late",
                       segment_edits=[{"index": 0, "text": "Changed."}])
    assert response.status_code == 400
    assert _rows(segmented) == before


def test_revision_of_unknown_case(client):
    response = _revise(client, uuid.uuid4(), base_version=1, reason="r",
                       segment_edits=[{"index": 0, "text": "x"}])
    assert response.status_code == 404


# --- immutability stays enforced by the database ---------------------------------

def test_segments_and_version_1_remain_immutable_in_the_database(client, segmented):
    _revise(client, segmented, base_version=1, reason="r",
            segment_edits=[{"index": 0, "text": "Changed."}])
    before = _rows(segmented)
    with SessionLocal() as session:
        for statement in ("UPDATE transcript_segments SET text = 'x'",
                          "UPDATE transcripts SET text = 'x' WHERE version_number = 1"):
            with pytest.raises(IntegrityError, match="immutable"):
                session.execute(sql(statement))
            session.rollback()
        correction = session.query(Transcript).filter_by(
            case_id=segmented, version_number=2).one()
        session.add(TranscriptSegment(
            transcript_id=correction.id, segment_index=0, start_seconds=0.0, end_seconds=1.0,
            char_start=0, char_end=8, text=correction.text[0:8], words_json=[]))
        with pytest.raises(IntegrityError, match="ASR_ORIGINAL"):
            session.commit()
        session.rollback()
    assert _rows(segmented) == before


# --- extraction staleness ----------------------------------------------------------

def _staleness(client, case_id):
    response = client.get(f"/api/cases/{case_id}/extraction-staleness")
    assert response.status_code == 200, response.text
    return response.json()


def test_extraction_from_the_current_version_is_not_stale(client, make_case):
    case = make_case(text="Synthetic transcript.", entities={"person_names": ["Asha"]})
    body = _staleness(client, case.id)
    assert body["stale"] is False
    assert body["entities"] == {"exists": True, "source_version": 1, "stale": False}
    assert body["fir_draft"] == {"exists": False, "source_version": None, "stale": False}


def test_a_new_revision_makes_earlier_extraction_stale(client, make_case):
    case = make_case(text="Synthetic transcript.", entities={"person_names": ["Asha"]})
    assert _revise(client, case.id, base_version=1, reason="Fix",
                   text="Synthetic corrected transcript.").status_code == 201
    body = _staleness(client, case.id)
    assert body["current_version"] == 2
    assert body["stale"] is True
    assert body["entities"] == {"exists": True, "source_version": 1, "stale": True}


def test_staleness_is_decided_by_version_identity_not_by_text(client, db, make_case):
    """Returning to the original wording is still a new version: the extraction is stale."""
    case = make_case(text="Original words.", entities={"person_names": ["Asha"]})
    _revise(client, case.id, base_version=1, reason="a", text="Changed words.")
    _revise(client, case.id, base_version=2, reason="b", text="Original words.")
    body = _staleness(client, case.id)
    assert body["current_version"] == 3 and body["stale"] is True


def test_unknown_extraction_source_is_not_reported_as_older(client, make_case):
    case = make_case(text="Synthetic transcript.", entities={"person_names": ["Asha"]},
                     legacy_entities=True)
    body = _staleness(client, case.id)
    assert body["entities"] == {"exists": True, "source_version": None, "stale": False}
    assert body["stale"] is False


def test_staleness_of_unknown_case_or_case_without_transcript(client, db):
    assert client.get(f"/api/cases/{uuid.uuid4()}/extraction-staleness").status_code == 404
    bare = Case(language=LanguageEnum.ENGLISH)
    db.add(bare)
    db.commit()
    assert client.get(f"/api/cases/{bare.id}/extraction-staleness").status_code == 404


# --- audio streaming -----------------------------------------------------------------

def _audio(client, case_id, range_header=None, method="GET"):
    headers = {"Range": range_header} if range_header is not None else {}
    return client.request(method, f"/api/cases/{case_id}/audio", headers=headers)


def test_full_recording_is_streamed(client, segmented):
    response = _audio(client, segmented)
    assert response.status_code == 200
    assert response.content == AUDIO
    assert response.headers["content-type"] == "audio/wav"
    assert response.headers["content-length"] == str(len(AUDIO))
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["cache-control"] == "no-store"
    assert "content-range" not in response.headers


@pytest.mark.parametrize("header,first,last", [
    ("bytes=0-0", 0, 0),
    ("bytes=0-1", 0, 1),
    ("bytes=100-199", 100, 199),
    ("bytes=10000-", 10000, 10239),
    ("bytes=-40", 10200, 10239),
    ("bytes=10200-99999", 10200, 10239),
    ("bytes=-99999", 0, 10239),
])
def test_byte_range_is_answered_with_206(client, segmented, header, first, last):
    response = _audio(client, segmented, header)
    assert response.status_code == 206
    assert response.content == AUDIO[first:last + 1]
    assert response.headers["content-range"] == f"bytes {first}-{last}/{len(AUDIO)}"
    assert response.headers["content-length"] == str(last - first + 1)
    assert response.headers["accept-ranges"] == "bytes"


@pytest.mark.parametrize("header", ["bytes=10240-", "bytes=20000-20010", "bytes=-0"])
def test_unsatisfiable_range_is_answered_with_416(client, segmented, header):
    response = _audio(client, segmented, header)
    assert response.status_code == 416
    assert response.headers["content-range"] == f"bytes */{len(AUDIO)}"
    assert response.content == b""


@pytest.mark.parametrize("header", [
    "bytes=abc-def", "bytes=5-2", "items=0-10", "bytes=0-1,5-6", "bytes=", "bytes=-", "0-10",
])
def test_invalid_or_multiple_ranges_are_ignored(client, segmented, header):
    response = _audio(client, segmented, header)
    assert response.status_code == 200
    assert response.content == AUDIO


def test_head_request_reports_size_without_body(client, segmented):
    response = _audio(client, segmented, "bytes=0-9", method="HEAD")
    assert response.status_code == 206
    assert response.headers["content-length"] == "10"
    assert response.content == b""


def test_streaming_never_discloses_the_storage_location(client, segmented):
    response = _audio(client, segmented, "bytes=0-1")
    disclosed = " ".join(f"{k}: {v}" for k, v in response.headers.items())
    assert settings.UPLOAD_DIR not in disclosed and str(segmented) not in disclosed
    assert ".wav" not in disclosed
    missing = _audio(client, uuid.uuid4())
    assert missing.status_code == 404 and settings.UPLOAD_DIR not in missing.text


def test_each_case_streams_only_its_own_recording(client, segmented, make_case):
    other = make_case(text="Another case without a recording.")
    assert _audio(client, other.id).status_code == 404
    assert _audio(client, other.id).json() == {"detail": "No recording is stored for this case."}
    assert _audio(client, "not-a-uuid").status_code == 400
    assert _audio(client, "..%2F..%2Fcasesync.db").status_code in (400, 404)


# --- authentication ------------------------------------------------------------------

def _workspace_requests(case_id):
    return [
        ("GET", f"/api/cases/{case_id}/audio", None),
        ("HEAD", f"/api/cases/{case_id}/audio", None),
        ("GET", f"/api/cases/{case_id}/extraction-staleness", None),
        ("GET", f"/api/upload/transcript/{case_id}/segments", None),
        ("POST", f"/api/upload/transcript/{case_id}/revisions",
         {"base_version": 1, "reason": "r", "segment_edits": [{"index": 0, "text": "x"}]}),
    ]


def test_workspace_requires_a_signed_in_officer(anon_client, segmented):
    before = _rows(segmented)
    for method, url, body in _workspace_requests(segmented):
        response = anon_client.request(method, url, json=body, headers={"Range": "bytes=0-9"})
        assert response.status_code == 401, (method, url)
        assert AUDIO[:10] not in response.content
    assert _rows(segmented) == before


def test_a_deactivated_officer_loses_access(segmented):
    from main import app
    from models.models import Officer

    badge = f"C9-{uuid.uuid4().hex[:6].upper()}"
    officer_id = create_officer(badge, "c9-synthetic-password-1")
    assign_officer(segmented, badge)
    with TestClient(app, raise_server_exceptions=False, headers={"Origin": TEST_ORIGIN}) as c:
        sign_in(c, badge, "c9-synthetic-password-1")
        assert c.get(f"/api/cases/{segmented}/audio").status_code == 200
        with SessionLocal() as session:
            session.get(Officer, officer_id).is_active = False
            session.commit()
        for method, url, body in _workspace_requests(segmented):
            assert c.request(method, url, json=body).status_code == 401, (method, url)


def test_revision_from_a_foreign_origin_is_refused(client, segmented):
    before = _rows(segmented)
    response = client.post(
        f"/api/upload/transcript/{segmented}/revisions",
        json={"base_version": 1, "reason": "r", "segment_edits": [{"index": 0, "text": "x"}]},
        headers={"Origin": "https://attacker.example"})
    assert response.status_code == 403
    assert _rows(segmented) == before


# --- unit: derivation and range parsing ------------------------------------------------

def _units(text, parts):
    out = []
    for i, part in enumerate(parts):
        start = text.index(part)
        out.append(Segment(i, float(i), float(i) + 0.9, start, start + len(part), part))
    return out


@pytest.mark.parametrize("edits,expected", [
    ([(0, "X"), (1, "Y"), (2, "Z")], ["X", "Y", "Z"]),
    ([(0, "A B"), (1, "C D")], ["A B", "C D", "Then I went home."]),
    ([(1, "Something else entirely")],
     ["My name is Asha Verma.", "Something else entirely", "Then I went home."]),
    ([(2, "Then I went home and slept.")],
     ["My name is Asha Verma.", "It happened near Lakeview Market.", "Then I went home and slept."]),
])
def test_segment_edits_are_carried_into_the_new_text(edits, expected):
    parent = _units(SPOKEN, ["My name is Asha Verma.", "It happened near Lakeview Market.",
                             "Then I went home."])
    child = splice_segment_edits(SPOKEN, parent, edits)
    carried = carry_segments(SPOKEN, parent, child)
    assert [s.text for s in carried] == expected
    assert [(s.start, s.end) for s in carried] == [(s.start, s.end) for s in parent]
    for s in carried:
        assert child[s.char_start:s.char_end] == s.text


def test_free_text_corrections_keep_every_word_in_some_segment():
    parent = _units(SPOKEN, ["My name is Asha Verma.", "It happened near Lakeview Market.",
                             "Then I went home."])
    for child in ("Prefix. " + SPOKEN + " Suffix.", "completely different words",
                  SPOKEN.replace(". ", ".\n\n"), "x"):
        carried = carry_segments(SPOKEN, parent, child)
        covered = "".join(s.text for s in carried)
        assert "".join(child.split()) == "".join(covered.split())
        for s in carried:
            assert child[s.char_start:s.char_end] == s.text


@pytest.mark.parametrize("header,size,expected", [
    (None, 10, None), ("bytes=0-4", 10, (0, 4)), ("bytes=5-", 10, (5, 9)),
    ("bytes=-3", 10, (7, 9)), ("bytes=0-100", 10, (0, 9)), (" bytes = 2 - 3 ", 10, (2, 3)),
    ("bytes=4-2", 10, None), ("bytes=1-2,4-5", 10, None), ("pages=1-2", 10, None),
])
def test_parse_byte_range(header, size, expected):
    assert parse_byte_range(header, size) == expected


@pytest.mark.parametrize("header,size", [("bytes=10-", 10), ("bytes=-0", 10), ("bytes=-5", 0),
                                         ("bytes=0-", 0)])
def test_parse_byte_range_unsatisfiable(header, size):
    with pytest.raises(RangeNotSatisfiable):
        parse_byte_range(header, size)
