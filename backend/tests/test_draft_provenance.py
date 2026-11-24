"""
Stale-data safeguards and FIR draft invalidation (Phase 2.3, step 2).

- FIR generation and regeneration refuse entities that were not extracted
  from the current transcript version (older or unknown provenance): 409.
- A generated draft records the transcript version it was generated from.
- A transcript correction returns an existing draft to DRAFT (its review or
  rejection no longer applies), in the same transaction as the new version.
  Draft text, entities and earlier versions are kept.
- A draft can become REVIEWED or APPROVED only when it was generated from
  the current transcript version: 409 otherwise.
- FIR draft responses expose source_transcript_id and is_stale.

Synthetic data only, on the isolated test database.
"""

from datetime import datetime, timezone
from uuid import UUID

import pytest

from conftest import TEST_OFFICER_LABEL
from models.models import Case, CaseStatusEnum, Entity, FIRDraft, Transcript, TranscriptOrigin

ORIGINAL = "My name is Asha Verma. My bag was taken in Delhi."
CORRECTED = "My name is Rohan Mehta. My phone was taken in Pune."
ENTITIES = {"person_names": ["Asha Verma"], "locations": ["Delhi"], "dates": [],
            "incident": ORIGINAL}
STALE_ENTITIES = "Re-extract it from the current transcript"
STALE_DRAFT = "cannot be reviewed or approved"
APPROVED_DETAIL = {"detail": "This case is approved and can no longer be changed."}


# --- helpers --------------------------------------------------------------------

def _generate(client, case_id):
    return client.post(f"/api/fir/generate/{case_id}")


def _regenerate(client, case_id):
    return client.post(f"/api/fir/regenerate/{case_id}")


def _correct(client, case_id, text, base_version):
    return client.put(f"/api/upload/transcript/{case_id}",
                      data={"text": text, "base_version": base_version,
                            "reason": "Synthetic correction reason"})


def _set_status(client, case_id, status, officer="Officer Synthetic"):
    return client.put(f"/api/review/status/{case_id}",
                      json={"status": status, "officer_name": officer})


def _version_id(db, case_id, number):
    db.expire_all()
    return db.query(Transcript.id).filter(
        Transcript.case_id == UUID(str(case_id)), Transcript.version_number == number).scalar()


def _versions(db, case_id):
    db.expire_all()
    return [(t.version_number, t.origin, t.text) for t in db.query(Transcript).filter(
        Transcript.case_id == UUID(str(case_id))).order_by(Transcript.version_number)]


def _draft(db, case_id):
    """The stored draft and case state, as plain values."""
    db.expire_all()
    draft = db.query(FIRDraft).filter(FIRDraft.case_id == UUID(str(case_id))).first()
    case = db.query(Case).filter(Case.id == UUID(str(case_id))).one()
    if draft is None:
        return None, case.status.value
    return {
        "content": draft.content, "status": draft.status.value, "reviewed_by": draft.reviewed_by,
        "approved_by": draft.approved_by, "officer_notes": draft.officer_notes,
        "source_transcript_id": draft.source_transcript_id,
    }, case.status.value


def _entity(db, case_id):
    db.expire_all()
    e = db.query(Entity).filter(Entity.case_id == UUID(str(case_id))).one()
    return (e.person_names, e.locations, e.dates, e.incident, e.source_transcript_id, e.extracted_at)


def _add_legacy_draft(db, case_id, status=CaseStatusEnum.DRAFT, reviewed_by=None):
    """A draft stored before provenance was recorded (source unknown)."""
    db.add(FIRDraft(case_id=case_id, content="Legacy draft text.", status=status,
                    reviewed_by=reviewed_by))
    db.query(Case).filter(Case.id == case_id).one().status = status
    db.commit()


def _add_version_directly(db, case_id, text="A later version."):
    """
    Store version 2 without the correction route (and so without its draft
    invalidation): a way to obtain a REVIEWED draft whose source is older.
    """
    v1 = _version_id(db, case_id, 1)
    db.add(Transcript(case_id=case_id, version_number=2, parent_version_id=v1,
                      origin=TranscriptOrigin.HUMAN_CORRECTION, text=text,
                      identity_assurance="UNAUTHENTICATED"))
    db.commit()


def _correct_in_another_session(case_id, text, base_version):
    from database import SessionLocal
    from services.transcript_versions import create_correction

    other = SessionLocal()
    try:
        assert create_correction(other, case_id, text, base_version).status == "created"
    finally:
        other.close()


@pytest.fixture()
def case(make_case):
    """Transcript version 1 and entities extracted from it."""
    return make_case(text=ORIGINAL, entities=ENTITIES)


@pytest.fixture()
def drafted(client, case):
    assert _generate(client, case.id).status_code == 200
    return case


@pytest.fixture()
def reviewed(client, drafted):
    assert _set_status(client, drafted.id, "REVIEWED").status_code == 200
    return drafted


# --- generation -------------------------------------------------------------------

def test_generation_from_current_entities_records_the_exact_source_version(client, db, case):
    response = _generate(client, case.id)

    assert response.status_code == 200
    draft, case_status = _draft(db, case.id)
    assert draft["source_transcript_id"] == _version_id(db, case.id, 1)
    assert (draft["status"], case_status) == ("DRAFT", "DRAFT")


def test_generation_with_unknown_entity_provenance_is_refused(client, db, make_case):
    legacy = make_case(text=ORIGINAL, entities=ENTITIES, legacy_entities=True)

    response = _generate(client, legacy.id)

    assert response.status_code == 409
    assert STALE_ENTITIES in response.json()["detail"]
    assert _draft(db, legacy.id) == (None, "DRAFT")


def test_generation_with_entities_from_an_older_version_is_refused(client, db, case):
    assert _correct(client, case.id, CORRECTED, 1).status_code == 200
    entities_before = _entity(db, case.id)

    response = _generate(client, case.id)

    assert response.status_code == 409
    assert STALE_ENTITIES in response.json()["detail"]
    assert _draft(db, case.id) == (None, "DRAFT")
    assert _entity(db, case.id) == entities_before


def test_stale_entity_refusal_exposes_no_transcript_or_entity_text(client, case):
    _correct(client, case.id, CORRECTED, 1)

    response = _generate(client, case.id)

    for private in ("Asha", "Rohan", "Delhi", "Pune"):
        assert private not in response.text


def test_regeneration_with_stale_entities_is_refused_and_keeps_the_draft(client, db, drafted):
    _correct(client, drafted.id, CORRECTED, 1)
    before = _draft(db, drafted.id)

    response = _regenerate(client, drafted.id)

    assert response.status_code == 409
    assert STALE_ENTITIES in response.json()["detail"]
    assert _draft(db, drafted.id) == before


def test_regeneration_after_re_extraction_updates_the_draft_provenance(client, db, drafted):
    _correct(client, drafted.id, CORRECTED, 1)
    assert client.post(f"/api/ner/extract/{drafted.id}").status_code == 200

    response = _regenerate(client, drafted.id)

    assert response.status_code == 200
    draft, _ = _draft(db, drafted.id)
    assert draft["source_transcript_id"] == _version_id(db, drafted.id, 2)
    assert "Rohan Mehta" in draft["content"]
    assert client.get(f"/api/fir/draft/{drafted.id}").json()["is_stale"] is False


def test_correction_committed_during_generation_stores_no_draft(client, db, case, monkeypatch):
    """The entities are current when checked; the transcript changes before the draft is stored."""
    from services.fir_service import fir_service

    real = fir_service.generate_fir_draft

    def overtaken(*args, **kwargs):
        content = real(*args, **kwargs)
        _correct_in_another_session(case.id, CORRECTED, 1)
        return content

    monkeypatch.setattr(fir_service, "generate_fir_draft", overtaken)

    response = _generate(client, case.id)

    assert response.status_code == 409
    assert _draft(db, case.id) == (None, "DRAFT")
    assert [v[0] for v in _versions(db, case.id)] == [1, 2]


def test_correction_committed_during_regeneration_keeps_the_existing_draft(
        client, db, drafted, monkeypatch):
    """
    Regeneration of an EXISTING draft. The route's first check passes (the
    entities are from version 1, which is current); while the FIR text is
    being generated, a correction commits version 2 in a separate session.
    The route then changes the draft's content and provenance, flushes, and
    its check inside the write transaction must roll everything back.

    Without the in-transaction recheck (routes/fir.py), the regenerated
    content would be committed with version 1 provenance: this test fails.
    """
    from services.fir_service import fir_service

    # A recognisable draft: edited content and notes, still in DRAFT
    assert client.put(f"/api/fir/draft/{drafted.id}", json={
        "content": "Original draft text, edited by the officer.",
        "officer_notes": "Officer note to keep.",
    }).status_code == 200
    v1 = _version_id(db, drafted.id, 1)
    before, case_status = _draft(db, drafted.id)
    assert before["content"] == "Original draft text, edited by the officer."
    assert before["officer_notes"] == "Officer note to keep."
    assert (before["source_transcript_id"], before["status"], case_status) == (v1, "DRAFT", "DRAFT")
    assert _entity(db, drafted.id)[4] == v1

    real = fir_service.generate_fir_draft
    generated = []

    def overtaken(*args, **kwargs):
        content = real(*args, **kwargs)
        # Not yet committed by anyone: the correction lands mid-generation
        assert [v[0] for v in _versions(db, drafted.id)] == [1]
        _correct_in_another_session(drafted.id, CORRECTED, 1)
        generated.append(content)
        return content

    monkeypatch.setattr(fir_service, "generate_fir_draft", overtaken)

    response = _regenerate(client, drafted.id)

    assert len(generated) == 1, "the correction was not made during regeneration"
    assert response.status_code == 409
    assert STALE_ENTITIES in response.json()["detail"]

    # Persisted state, read freshly after both operations finished
    after, case_status = _draft(db, drafted.id)
    assert after == before and case_status == "DRAFT"
    assert after["content"] != generated[0]
    assert [v[0] for v in _versions(db, drafted.id)] == [1, 2]
    body = client.get(f"/api/fir/draft/{drafted.id}").json()
    assert body["source_transcript_id"] == str(v1) != str(_version_id(db, drafted.id, 2))
    assert body["is_stale"] is True


# --- correction invalidation --------------------------------------------------------

def test_correction_without_a_draft_proceeds_and_keeps_the_entities(client, db, case):
    entities_before = _entity(db, case.id)

    response = _correct(client, case.id, CORRECTED, 1)

    assert response.status_code == 200 and response.json()["version_number"] == 2
    assert _draft(db, case.id) == (None, "DRAFT")
    assert _entity(db, case.id) == entities_before
    assert client.get(f"/api/ner/entities/{case.id}").json()["is_stale"] is True


def test_correction_keeps_a_draft_in_draft_with_its_text_and_provenance(client, db, drafted):
    before, _ = _draft(db, drafted.id)

    assert _correct(client, drafted.id, CORRECTED, 1).status_code == 200

    after, case_status = _draft(db, drafted.id)
    assert after == before and case_status == "DRAFT"
    assert client.get(f"/api/fir/draft/{drafted.id}").json()["is_stale"] is True


def test_correction_returns_a_reviewed_draft_to_draft_and_clears_the_review(client, db, reviewed):
    before, case_status = _draft(db, reviewed.id)
    assert (before["status"], before["reviewed_by"], case_status) == (
        "REVIEWED", TEST_OFFICER_LABEL, "REVIEWED")

    assert _correct(client, reviewed.id, CORRECTED, 1).status_code == 200

    after, case_status = _draft(db, reviewed.id)
    assert (after["status"], after["reviewed_by"], case_status) == ("DRAFT", None, "DRAFT")
    # The text, notes and provenance are not replaced: only regeneration does that
    assert {k: after[k] for k in ("content", "officer_notes", "approved_by", "source_transcript_id")} == \
        {k: before[k] for k in ("content", "officer_notes", "approved_by", "source_transcript_id")}


def test_correction_returns_a_rejected_draft_to_draft(client, db, reviewed):
    assert client.put(f"/api/review/status/{reviewed.id}", json={
        "status": "REJECTED", "officer_name": "Officer Synthetic",
        "notes": "Rejected: the location is wrong.",
    }).status_code == 200
    before, case_status = _draft(db, reviewed.id)
    assert (before["status"], before["reviewed_by"], case_status) == (
        "REJECTED", TEST_OFFICER_LABEL, "REJECTED")
    assert before["officer_notes"] == "Rejected: the location is wrong."
    assert before["source_transcript_id"] == _version_id(db, reviewed.id, 1)

    response = _correct(client, reviewed.id, CORRECTED, 1)

    assert response.status_code == 200 and response.json()["version_number"] == 2
    after, case_status = _draft(db, reviewed.id)
    assert (after["status"], after["reviewed_by"], case_status) == ("DRAFT", None, "DRAFT")
    # The rejection note, the text and the provenance are kept
    assert {k: after[k] for k in ("officer_notes", "content", "source_transcript_id", "approved_by")} \
        == {k: before[k] for k in ("officer_notes", "content", "source_transcript_id", "approved_by")}
    assert _versions(db, reviewed.id) == [
        (1, "ASR_ORIGINAL", ORIGINAL), (2, "HUMAN_CORRECTION", CORRECTED)]


def test_corrected_case_cannot_be_approved_on_the_old_review(client, db, reviewed):
    _correct(client, reviewed.id, CORRECTED, 1)

    assert _set_status(client, reviewed.id, "APPROVED").status_code == 400
    assert _draft(db, reviewed.id)[0]["status"] == "DRAFT"


def test_correction_keeps_every_earlier_version(client, db, reviewed):
    _correct(client, reviewed.id, CORRECTED, 1)
    _correct(client, reviewed.id, "Third wording.", 2)

    assert _versions(db, reviewed.id) == [
        (1, "ASR_ORIGINAL", ORIGINAL), (2, "HUMAN_CORRECTION", CORRECTED),
        (3, "HUMAN_CORRECTION", "Third wording."),
    ]


@pytest.mark.parametrize("text, base_version, status", [
    (ORIGINAL, 1, 200),       # identical: no version is created
    (CORRECTED, 5, 409),      # stale base version: refused
], ids=["identical text", "stale base version"])
def test_correction_that_stores_no_version_leaves_the_review_alone(
        client, db, reviewed, text, base_version, status):
    before = _draft(db, reviewed.id)

    response = _correct(client, reviewed.id, text, base_version)

    assert response.status_code == status
    assert _draft(db, reviewed.id) == before
    assert len(_versions(db, reviewed.id)) == 1


def test_failure_after_invalidation_rolls_back_both_version_and_invalidation(
        client, db, reviewed, monkeypatch):
    """The draft invalidation and the new version are one transaction."""
    import services.transcript_versions as versions

    real = versions.return_to_draft

    def invalidate_then_fail(session, fir_draft):
        real(session, fir_draft)
        raise RuntimeError("synthetic failure after the invalidation")

    monkeypatch.setattr(versions, "return_to_draft", invalidate_then_fail)
    before = _draft(db, reviewed.id)

    response = _correct(client, reviewed.id, CORRECTED, 1)

    assert response.status_code == 500
    assert response.json() == {"detail": "Transcript correction failed due to an internal error."}
    assert _draft(db, reviewed.id) == before
    assert len(_versions(db, reviewed.id)) == 1


def test_case_approved_before_the_correction_is_stored_is_refused(client, db, reviewed, monkeypatch):
    """
    The route's approval check passes, then the case is approved before the
    correction is stored. The check inside the write transaction refuses it.
    """
    import routes.upload as upload_route

    assert _set_status(client, reviewed.id, "APPROVED").status_code == 200
    monkeypatch.setattr(upload_route, "ensure_not_approved", lambda *_: None)
    before = _draft(db, reviewed.id)

    response = _correct(client, reviewed.id, CORRECTED, 1)

    assert response.status_code == 400
    assert response.json() == APPROVED_DETAIL
    assert _draft(db, reviewed.id) == before
    assert len(_versions(db, reviewed.id)) == 1


# --- review and approval ---------------------------------------------------------------

def test_draft_from_the_current_version_can_be_reviewed_and_approved(client, db, drafted):
    assert _set_status(client, drafted.id, "REVIEWED").status_code == 200
    assert _set_status(client, drafted.id, "APPROVED").status_code == 200
    assert _draft(db, drafted.id)[0]["status"] == "APPROVED"


def test_draft_with_unknown_provenance_cannot_be_reviewed(client, db, case):
    _add_legacy_draft(db, case.id)
    before = _draft(db, case.id)

    response = _set_status(client, case.id, "REVIEWED")

    assert response.status_code == 409
    assert STALE_DRAFT in response.json()["detail"]
    assert _draft(db, case.id) == before


def test_reviewed_draft_with_unknown_provenance_cannot_be_approved(client, db, case):
    _add_legacy_draft(db, case.id, CaseStatusEnum.REVIEWED, reviewed_by="Earlier Officer")
    before = _draft(db, case.id)

    response = _set_status(client, case.id, "APPROVED")

    assert response.status_code == 409
    assert STALE_DRAFT in response.json()["detail"]
    assert _draft(db, case.id) == before


def test_draft_from_an_older_version_cannot_be_reviewed(client, db, drafted):
    _correct(client, drafted.id, CORRECTED, 1)
    before = _draft(db, drafted.id)

    response = _set_status(client, drafted.id, "REVIEWED")

    assert response.status_code == 409
    assert STALE_DRAFT in response.json()["detail"]
    assert _draft(db, drafted.id) == before


def test_reviewed_draft_from_an_older_version_cannot_be_approved(client, db, reviewed):
    _add_version_directly(db, reviewed.id)
    before = _draft(db, reviewed.id)

    response = _set_status(client, reviewed.id, "APPROVED")

    assert response.status_code == 409
    assert STALE_DRAFT in response.json()["detail"]
    assert _draft(db, reviewed.id) == before


@pytest.mark.parametrize("status", ["DRAFT", "REJECTED"])
def test_a_stale_reviewed_draft_can_still_be_returned_or_rejected(client, db, reviewed, status):
    _add_version_directly(db, reviewed.id)

    assert _set_status(client, reviewed.id, status).status_code == 200
    assert _draft(db, reviewed.id)[0]["status"] == status


def test_correction_committed_during_a_review_is_not_overwritten(client, db, drafted, monkeypatch):
    """
    The draft is current when the review is checked; a correction (which
    returns the draft to DRAFT) commits before the review is stored. The
    check inside the review's write transaction refuses it.
    """
    import routes.review as review_route

    real = review_route.is_stale_source
    calls = []

    def first_check_then_correction(session, case_uuid, source_id):
        result = real(session, case_uuid, source_id)
        if not calls:
            _correct_in_another_session(drafted.id, CORRECTED, 1)
        calls.append(result)
        return result if len(calls) == 1 else real(session, case_uuid, source_id)

    monkeypatch.setattr(review_route, "is_stale_source", first_check_then_correction)

    response = _set_status(client, drafted.id, "REVIEWED")

    assert response.status_code == 409
    assert calls[0] is False
    draft, case_status = _draft(db, drafted.id)
    assert (draft["status"], draft["reviewed_by"], case_status) == ("DRAFT", None, "DRAFT")
    assert [v[0] for v in _versions(db, drafted.id)] == [1, 2]


def test_correction_committed_during_an_approval_is_not_overwritten(client, db, reviewed):
    """
    REVIEWED -> APPROVED. The approval's checks (transition, draft REVIEWED,
    current provenance) all pass. Then, at the last moment before the
    approval's write transaction begins (SQLAlchemy's before_flush on the
    session that is about to write APPROVED), a correction commits version 2
    and returns the draft to DRAFT in a separate session. The approval's
    UPDATE then runs and its check inside the write transaction must roll
    it back.

    Without the in-transaction recheck (routes/review.py), the approval's
    UPDATE would set the case and the draft to APPROVED: this test fails.
    """
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    v1 = _version_id(db, reviewed.id, 1)
    before, case_status = _draft(db, reviewed.id)
    assert (before["status"], case_status) == ("REVIEWED", "REVIEWED")
    assert before["source_transcript_id"] == v1 and _entity(db, reviewed.id)[4] == v1

    fired = []

    def correct_before_the_approval_is_written(session, _context, _instances):
        writes_approval = any(
            isinstance(obj, FIRDraft) and obj.status == CaseStatusEnum.APPROVED
            for obj in session.dirty)
        if fired or not writes_approval:
            return
        fired.append(True)
        # Not yet committed by anyone: the correction lands mid-approval
        assert [v[0] for v in _versions(db, reviewed.id)] == [1]
        _correct_in_another_session(reviewed.id, CORRECTED, 1)

    event.listen(Session, "before_flush", correct_before_the_approval_is_written)
    try:
        response = _set_status(client, reviewed.id, "APPROVED")
    finally:
        event.remove(Session, "before_flush", correct_before_the_approval_is_written)

    assert fired == [True], "the correction was not made during the approval"
    assert response.status_code == 409
    assert STALE_DRAFT in response.json()["detail"]

    # Persisted state, read freshly after both operations finished: the
    # correction's invalidation stands and nothing of the approval remains
    after, case_status = _draft(db, reviewed.id)
    assert (after["status"], after["reviewed_by"], after["approved_by"], case_status) == (
        "DRAFT", None, None, "DRAFT")
    assert {k: after[k] for k in ("content", "officer_notes", "source_transcript_id")} == \
        {k: before[k] for k in ("content", "officer_notes", "source_transcript_id")}
    assert after["source_transcript_id"] == v1
    assert [v[0] for v in _versions(db, reviewed.id)] == [1, 2]
    assert client.get(f"/api/fir/draft/{reviewed.id}").json()["is_stale"] is True


def test_approved_case_restrictions_are_unchanged(client, db, reviewed):
    assert _set_status(client, reviewed.id, "APPROVED").status_code == 200
    before = _draft(db, reviewed.id)

    for response in (_correct(client, reviewed.id, CORRECTED, 1), _regenerate(client, reviewed.id),
                     _set_status(client, reviewed.id, "DRAFT")):
        assert response.status_code == 400
    assert _draft(db, reviewed.id) == before


def test_legacy_case_recovers_through_the_normal_workflow(client, db, make_case):
    """Unknown provenance everywhere: re-extract, regenerate, review, approve."""
    legacy = make_case(text=ORIGINAL, entities=ENTITIES, legacy_entities=True)
    _add_legacy_draft(db, legacy.id, CaseStatusEnum.REVIEWED, reviewed_by="Earlier Officer")

    assert _set_status(client, legacy.id, "APPROVED").status_code == 409
    assert _regenerate(client, legacy.id).status_code == 409

    assert client.post(f"/api/ner/extract/{legacy.id}").status_code == 200
    assert _regenerate(client, legacy.id).status_code == 200
    draft, _ = _draft(db, legacy.id)
    assert (draft["status"], draft["reviewed_by"]) == ("DRAFT", None)
    assert draft["source_transcript_id"] == _version_id(db, legacy.id, 1)

    assert _set_status(client, legacy.id, "REVIEWED").status_code == 200
    assert _set_status(client, legacy.id, "APPROVED").status_code == 200


# --- responses -----------------------------------------------------------------------

def _draft_bodies(client, case_id):
    """The draft as every route that returns it reports it."""
    return {
        "get": client.get(f"/api/fir/draft/{case_id}").json(),
        "case detail": client.get(f"/api/review/case/{case_id}").json()["fir_draft"],
    }


def test_draft_responses_expose_current_provenance(client, db, drafted):
    v1 = str(_version_id(db, drafted.id, 1))
    bodies = _draft_bodies(client, drafted.id)
    bodies["edit (fir route)"] = client.put(
        f"/api/fir/draft/{drafted.id}", json={"content": "Edited text."}).json()
    bodies["edit (review route)"] = client.put(
        f"/api/review/edit/{drafted.id}", json={"content": "Edited again."}).json()

    for name, body in bodies.items():
        assert (body["source_transcript_id"], body["is_stale"]) == (v1, False), name


def test_draft_response_keeps_its_existing_fields(client, drafted):
    body = client.get(f"/api/fir/draft/{drafted.id}").json()

    assert {"id", "case_id", "content", "status", "officer_notes", "reviewed_by", "approved_by",
            "created_at", "updated_at"} <= set(body)
    assert set(body) - {"id", "case_id", "content", "status", "officer_notes", "reviewed_by",
                        "approved_by", "created_at", "updated_at"} == {"source_transcript_id", "is_stale",
                                                                       "rejected_by", "rejection_reason",
                                                                       "approved_at",
                                                                       "reviewed_by_officer_id",
                                                                       "approved_by_officer_id",
                                                                       "rejected_by_officer_id"}


def test_draft_with_unknown_provenance_is_reported_stale(client, db, case):
    _add_legacy_draft(db, case.id)

    for name, body in _draft_bodies(client, case.id).items():
        assert (body["source_transcript_id"], body["is_stale"]) == (None, True), name


def test_draft_from_an_older_version_is_reported_stale(client, db, drafted):
    v1 = str(_version_id(db, drafted.id, 1))
    _correct(client, drafted.id, CORRECTED, 1)

    for name, body in _draft_bodies(client, drafted.id).items():
        assert (body["source_transcript_id"], body["is_stale"]) == (v1, True), name


def test_editing_a_draft_never_changes_its_provenance(client, db, drafted):
    before = _draft(db, drafted.id)[0]["source_transcript_id"]
    _correct(client, drafted.id, CORRECTED, 1)

    client.put(f"/api/fir/draft/{drafted.id}", json={"content": "Edited after the correction."})

    after = _draft(db, drafted.id)[0]
    assert after["content"] == "Edited after the correction."
    assert after["source_transcript_id"] == before
    assert client.get(f"/api/fir/draft/{drafted.id}").json()["is_stale"] is True
