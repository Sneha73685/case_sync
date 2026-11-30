"""
Server-derived officer identity on review, approval and rejection
(routes/review.py, services/case_status.py).

The officer recorded is always the signed-in officer: their ID in the
``*_by_officer_id`` columns and their "Name (BADGE)" label in the free-text
columns. A name sent by the browser is never stored. Free-text labels
recorded before sign-in existed are kept, unchanged, as unverified history.

Everything is synthetic and runs on the isolated test database.
"""

import uuid

import pytest

from conftest import TEST_OFFICER_LABEL, officer_label
from conftest import assign_officer, legacy_approve
from models.models import Case, CaseStatusEnum, FIRDraft
from routes.review import STALE_DRAFT_MESSAGE
from schemas.schemas import ReviewStatusUpdate

ENTITIES = {
    "person_names": ["Asha Verma"],
    "locations": ["Lakeview Market"],
    "dates": ["12/03/2026"],
    "incident": "Synthetic incident statement.",
}
IMPERSONATED = "Impersonated Superintendent"


def _status(test_client, case_id, status, **extra):
    return test_client.put(f"/api/review/status/{case_id}",
                           json={"status": status, "officer_name": IMPERSONATED, **extra})


def _row(db, case_id):
    db.expire_all()
    return db.query(FIRDraft).filter(FIRDraft.case_id == case_id).one()


def _identity(draft):
    return (draft.reviewed_by, draft.reviewed_by_officer_id,
            draft.approved_by, draft.approved_by_officer_id,
            draft.rejected_by, draft.rejected_by_officer_id)


def _officer_id(test_client):
    return uuid.UUID(test_client.get("/api/auth/me").json()["id"])


@pytest.fixture()
def drafted(client, make_case):
    case = make_case(entities=ENTITIES)
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    return case


def test_the_status_request_has_no_officer_field():
    assert set(ReviewStatusUpdate.model_fields) == {"status", "notes"}
    # An officer_name sent by an older client is accepted and ignored
    update = ReviewStatusUpdate.model_validate({"status": "REVIEWED", "officer_name": IMPERSONATED})
    assert not hasattr(update, "officer_name")


def test_review_records_the_signed_in_officer_and_a_draft_approval_records_nobody(
        client, db, drafted, officer_client, test_officer_id):
    """The draft route no longer approves (M5): the refused approval records no approver."""
    approver = officer_client("ID-APPROVER", "Identity Approver")
    assign_officer(drafted.id, "ID-APPROVER")

    assert _status(client, drafted.id, "REVIEWED").status_code == 200
    assert _status(approver, drafted.id, "APPROVED").status_code == 400

    draft = _row(db, drafted.id)
    assert _identity(draft) == (TEST_OFFICER_LABEL, test_officer_id, None, None, None, None)
    stored = " ".join(str(value) for value in _identity(draft) + (draft.officer_notes,))
    assert IMPERSONATED not in stored


def test_rejection_records_the_signed_in_officer(client, db, drafted, officer_client, test_officer_id):
    rejecter = officer_client("ID-REJECTER", "Identity Rejecter")
    assign_officer(drafted.id, "ID-REJECTER")
    assert _status(client, drafted.id, "REVIEWED").status_code == 200

    response = _status(rejecter, drafted.id, "REJECTED", notes="Synthetic reason.")

    assert response.status_code == 200
    draft = _row(db, drafted.id)
    assert _identity(draft) == (
        TEST_OFFICER_LABEL, test_officer_id, None, None,
        officer_label("ID-REJECTER", "Identity Rejecter"), _officer_id(rejecter))
    assert draft.rejection_reason == "Synthetic reason."


def test_the_api_returns_the_officer_ids(client, drafted, test_officer_id):
    assert _status(client, drafted.id, "REVIEWED").status_code == 200

    body = client.get(f"/api/fir/draft/{drafted.id}").json()
    detail = client.get(f"/api/review/case/{drafted.id}").json()["fir_draft"]

    for response in (body, detail):
        assert response["reviewed_by"] == TEST_OFFICER_LABEL
        assert response["reviewed_by_officer_id"] == str(test_officer_id)
        assert response["approved_by_officer_id"] is None
        assert response["rejected_by_officer_id"] is None


@pytest.mark.parametrize("change", ["return to draft", "edit text", "regenerate"])
def test_invalidating_a_review_clears_the_reviewer_label_and_id(client, db, drafted, change):
    assert _status(client, drafted.id, "REVIEWED").status_code == 200
    assert _row(db, drafted.id).reviewed_by_officer_id is not None

    if change == "return to draft":
        assert _status(client, drafted.id, "DRAFT").status_code == 200
    elif change == "edit text":
        assert client.put(f"/api/fir/draft/{drafted.id}",
                          json={"content": "Edited synthetic text."}).status_code == 200
    else:
        assert client.post(f"/api/fir/regenerate/{drafted.id}").status_code == 200

    draft = _row(db, drafted.id)
    assert (draft.status, draft.reviewed_by, draft.reviewed_by_officer_id) == (
        CaseStatusEnum.DRAFT, None, None)


def test_a_transcript_correction_clears_the_reviewer_label_and_id(client, db, drafted):
    assert _status(client, drafted.id, "REVIEWED").status_code == 200

    assert client.put(f"/api/upload/transcript/{drafted.id}",
                      data={"text": "Corrected synthetic statement.", "base_version": 1,
                            "reason": "Synthetic correction reason"}
                      ).status_code == 200

    draft = _row(db, drafted.id)
    assert (draft.status, draft.reviewed_by, draft.reviewed_by_officer_id) == (
        CaseStatusEnum.DRAFT, None, None)


# --------------------------------------------------------------- historical labels

@pytest.fixture()
def legacy_rejected(client, db, drafted):
    """A draft whose labels were recorded before sign-in existed (no officer IDs)."""
    draft = _row(db, drafted.id)
    case = db.query(Case).filter(Case.id == drafted.id).one()
    draft.status = case.status = CaseStatusEnum.REJECTED
    draft.reviewed_by = "Legacy Reviewer"
    draft.rejected_by = "Legacy Rejecter"
    draft.rejection_reason = "Legacy reason."
    db.commit()
    return drafted


def test_historical_labels_are_returned_unchanged_without_an_officer_id(client, legacy_rejected):
    body = client.get(f"/api/fir/draft/{legacy_rejected.id}").json()

    assert (body["reviewed_by"], body["reviewed_by_officer_id"]) == ("Legacy Reviewer", None)
    assert (body["rejected_by"], body["rejected_by_officer_id"]) == ("Legacy Rejecter", None)


def test_historical_rejection_is_kept_while_the_new_review_is_authenticated(
        client, db, legacy_rejected, test_officer_id):
    assert _status(client, legacy_rejected.id, "DRAFT").status_code == 200
    assert _status(client, legacy_rejected.id, "REVIEWED").status_code == 200

    draft = _row(db, legacy_rejected.id)
    assert (draft.reviewed_by, draft.reviewed_by_officer_id) == (TEST_OFFICER_LABEL, test_officer_id)
    # The earlier, unauthenticated rejection stays as it was recorded
    assert (draft.rejected_by, draft.rejected_by_officer_id, draft.rejection_reason) == (
        "Legacy Rejecter", None, "Legacy reason.")


def test_a_historically_approved_case_stays_final_and_unchanged(client, db, drafted):
    # Written with SQL, as such rows exist in an older database (the models
    # refuse an approval without a snapshot: models.APPROVAL_INVARIANT)
    draft = _row(db, drafted.id)
    draft.reviewed_by = "Legacy Reviewer"
    db.commit()
    legacy_approve(drafted.id, approved_by="Legacy Approver")
    db.expire_all()
    before = _identity(_row(db, drafted.id))

    for status in ("DRAFT", "REVIEWED", "REJECTED", "APPROVED"):
        assert _status(client, drafted.id, status).status_code == 400, status

    assert _identity(_row(db, drafted.id)) == before == (
        "Legacy Reviewer", None, "Legacy Approver", None, None, None)


# --------------------------------------------------------------- safeguards kept

def test_approval_still_needs_a_review_and_records_nobody_when_refused(client, db, drafted):
    assert _status(client, drafted.id, "APPROVED").status_code == 400

    assert _identity(_row(db, drafted.id)) == (None,) * 6


def test_a_stale_draft_still_cannot_be_reviewed_and_records_nobody(client, db, drafted):
    from database import SessionLocal
    from services.transcript_versions import create_correction

    with SessionLocal() as other:  # a correction stored outside the draft routes
        assert create_correction(other, drafted.id, "Newer synthetic text.", 1).status == "created"

    response = _status(client, drafted.id, "REVIEWED")

    assert (response.status_code, response.json()) == (409, {"detail": STALE_DRAFT_MESSAGE})
    assert _identity(_row(db, drafted.id)) == (None,) * 6


def test_an_approved_case_records_no_later_officer(client, db, drafted, officer_client, test_officer_id):
    assert _status(client, drafted.id, "REVIEWED").status_code == 200
    legacy_approve(drafted.id, approved_by=TEST_OFFICER_LABEL, approved_by_officer_id=test_officer_id)
    before = _identity(_row(db, drafted.id))

    other = officer_client("ID-LATE", "Late Officer")
    assign_officer(drafted.id, "ID-LATE")
    for status in ("DRAFT", "REVIEWED", "REJECTED", "APPROVED"):
        assert _status(other, drafted.id, status).status_code == 400

    assert _identity(_row(db, drafted.id)) == before


def test_an_unauthenticated_status_change_is_refused_and_records_nothing(anon_client, db, drafted):
    response = _status(anon_client, drafted.id, "REVIEWED")

    assert response.status_code == 401
    draft = _row(db, drafted.id)
    assert draft.status == CaseStatusEnum.DRAFT
    assert _identity(draft) == (None,) * 6
