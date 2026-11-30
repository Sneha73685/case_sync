"""
Workflow rules of a case (services/case_status.py):

- An approved case is final: no route changes, replaces or deletes anything
  that belongs to it, while reading it stays possible.
- A review belongs to one draft text: changing or replacing the text returns
  the document to DRAFT, and approval needs a review of the current text.
- A partly processed case (transcript only, or entities without a draft) can
  be completed without uploading the audio again.

Everything here is synthetic and runs on the isolated test database.
"""

import pytest
from sqlalchemy import text

from conftest import TEST_OFFICER_LABEL, assign_officer, legacy_approve, officer_label
from conftest import INTAKE_FORM
from models.models import Case, CaseStatusEnum, Entity, FIRDraft, Transcript

# The reviewer of reviewed_case: the officer the default client signs in as.
# Officer names sent in request bodies below are ignored by the server.
OFFICER_A = TEST_OFFICER_LABEL

APPROVED_DETAIL = {"detail": "This case is approved and can no longer be changed."}
# PUT /api/review/status/{id} no longer approves (M5): routes/review.py
from routes.review import LEGACY_APPROVAL_RETIRED_MESSAGE  # noqa: E402
LEGACY_REFUSED = {"detail": LEGACY_APPROVAL_RETIRED_MESSAGE}
REGISTRATION_COLUMNS = (
    "official_fir_number", "police_station", "district", "complainant_name",
    "complainant_address", "complainant_phone", "incident_date", "incident_time",
    "incident_location", "incident_description", "registering_officer_label", "registered_at",
)
ENTITIES = {
    "person_names": ["Asha Verma"],
    "locations": ["Lakeview Market"],
    "dates": ["12/03/2026"],
    "incident": "Synthetic incident statement.",
}


def set_status(client, case_id, status):
    return client.put(
        f"/api/review/status/{case_id}",
        json={"status": status, "officer_name": "Synthetic Officer"},
    )


def statuses(db, case_id):
    """(case status, draft status) as stored."""
    db.expire_all()
    case = db.query(Case).filter(Case.id == case_id).one()
    draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_id).one()
    return case.status.value, draft.status.value


@pytest.fixture()
def draft_case(client, make_case):
    """A case with transcript, entities and a generated draft (DRAFT)."""
    case = make_case(entities=ENTITIES)
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    return case


@pytest.fixture()
def reviewed_case(client, draft_case):
    assert set_status(client, draft_case.id, "REVIEWED").status_code == 200
    return draft_case


@pytest.fixture()
def approved_case(client, reviewed_case, test_officer_id):
    """
    A case approved through the retired draft approval, as an older
    database holds it (case and draft APPROVED, no snapshot): the lock must
    hold for such records too. Field-approved cases: test_approval_route_security.py.
    """
    legacy_approve(reviewed_case.id, approved_by=OFFICER_A, approved_by_officer_id=test_officer_id)
    return reviewed_case


def snapshot(db, case_id):
    """Everything stored for a case, to prove that a refused request changed nothing."""
    db.expire_all()
    case = db.query(Case).filter(Case.id == case_id).one()
    entity = db.query(Entity).filter(Entity.case_id == case_id).one()
    draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_id).one()
    transcripts = (
        db.query(Transcript).filter(Transcript.case_id == case_id)
        .order_by(Transcript.version_number).all()
    )
    return (
        case.status,
        case.language,
        case.updated_at,
        tuple(getattr(case, name) for name in REGISTRATION_COLUMNS),
        [(t.version_number, t.text) for t in transcripts],
        (entity.person_names, entity.locations, entity.dates, entity.incident),
        (draft.content, draft.status, draft.officer_notes, draft.reviewed_by, draft.approved_by),
    )


# ------------------------------------------------------------------ approval locks

PROHIBITED_ON_APPROVED = {
    "transcript correction": lambda c, i: c.put(
        f"/api/upload/transcript/{i}", data={"text": "Changed transcript.", "base_version": "1"}),
    "transcript revision (workspace)": lambda c, i: c.post(
        f"/api/upload/transcript/{i}/revisions",
        json={"base_version": 1, "reason": "Changed", "text": "Changed transcript."}),
    "entity re-extraction": lambda c, i: c.post(f"/api/ner/extract/{i}"),
    "entity edit": lambda c, i: c.put(f"/api/ner/entities/{i}", json={"person_names": ["Changed"]}),
    "entity deletion": lambda c, i: c.delete(f"/api/ner/entities/{i}"),
    "FIR generation": lambda c, i: c.post(f"/api/fir/generate/{i}"),
    "FIR regeneration": lambda c, i: c.post(f"/api/fir/regenerate/{i}"),
    "FIR edit (fir route)": lambda c, i: c.put(f"/api/fir/draft/{i}", json={"content": "Changed"}),
    "FIR edit (review route)": lambda c, i: c.put(f"/api/review/edit/{i}", json={"content": "Changed"}),
    "notes-only edit": lambda c, i: c.put(
        f"/api/review/edit/{i}", json={"content": "unused", "officer_notes": "Changed"}),
    "case deletion (review route)": lambda c, i: c.delete(f"/api/review/case/{i}"),
    "case deletion (upload route)": lambda c, i: c.delete(f"/api/upload/audio/{i}"),
    "PDF regeneration": lambda c, i: c.post(f"/api/pdf/regenerate/{i}"),
    "PDF deletion": lambda c, i: c.delete(f"/api/pdf/{i}"),
    "registration update": lambda c, i: c.patch(
        f"/api/review/case/{i}", json={"district": "Changed District"}),
    "recording upload to the case": lambda c, i: c.post(
        f"/api/upload/audio/{i}", data=INTAKE_FORM, files={"file": ("synthetic.wav", b"synthetic audio", "audio/wav")}),
    "processing retry": lambda c, i: c.post(f"/api/cases/{i}/retry"),
    # Who works on the case (services/case_access.py): not changed once approved
    "officer assignment": lambda c, i: c.post(f"/api/cases/{i}/officers", json={"badge_id": "TEST-0001"}),
    "officer unassignment": lambda c, i: c.delete(
        f"/api/cases/{i}/officers/00000000-0000-0000-0000-000000000000"),
    "ownership transfer": lambda c, i: c.post(f"/api/cases/{i}/owner", json={"badge_id": "TEST-0001"}),
}


@pytest.mark.parametrize("operation", sorted(PROHIBITED_ON_APPROVED))
def test_approved_case_cannot_be_changed(client, db, approved_case, operation):
    before = snapshot(db, approved_case.id)

    response = PROHIBITED_ON_APPROVED[operation](client, approved_case.id)

    assert response.status_code == 400
    assert response.json() == APPROVED_DETAIL
    assert snapshot(db, approved_case.id) == before
    assert before[0] == CaseStatusEnum.APPROVED


@pytest.mark.parametrize("text", ["Other text.", "", "   "])
def test_extraction_text_is_refused_with_422_even_for_an_approved_case(
        client, db, approved_case, monkeypatch, text):
    """
    Client-supplied text is refused (422) before anything else is checked,
    so an approved case answers 422 too. Nothing runs and nothing changes;
    extraction without text is still refused by the approval lock (above).
    """
    from services.extraction import extraction_service

    calls = []

    async def recorder(*args, **kwargs):
        calls.append(True)
        return {}

    monkeypatch.setattr(extraction_service, "extract_entities", recorder)
    before = snapshot(db, approved_case.id)

    response = client.post(f"/api/ner/extract/{approved_case.id}", json={"text": text})

    assert response.status_code == 422
    assert "current stored transcript" in response.json()["detail"]
    assert calls == []
    assert snapshot(db, approved_case.id) == before
    assert before[0] == CaseStatusEnum.APPROVED


@pytest.mark.parametrize("new_status", ["DRAFT", "REVIEWED", "REJECTED", "APPROVED"])
def test_approved_case_status_cannot_be_changed(client, db, approved_case, new_status):
    response = set_status(client, approved_case.id, new_status)

    assert response.status_code == 400
    assert statuses(db, approved_case.id) == ("APPROVED", "APPROVED")


@pytest.mark.parametrize("approved_on", ["case", "draft"])
def test_lock_applies_when_only_one_of_case_and_draft_is_approved(client, db, draft_case, approved_on):
    """An inconsistent pair is treated as approved, never as editable."""
    # Written with SQL, as such rows exist in an older database: the models
    # refuse to approve either without a snapshot (models.APPROVAL_INVARIANT)
    table, column = ("cases", "id") if approved_on == "case" else ("fir_drafts", "case_id")
    db.execute(text(f"UPDATE {table} SET status = 'APPROVED' WHERE {column} = :id"),
               {"id": draft_case.id.hex})
    db.commit()
    before = snapshot(db, draft_case.id)

    for operation in sorted(PROHIBITED_ON_APPROVED):
        response = PROHIBITED_ON_APPROVED[operation](client, draft_case.id)
        assert response.status_code == 400, operation
        assert response.json() == APPROVED_DETAIL, operation

    assert snapshot(db, draft_case.id) == before


def test_approved_case_stays_readable(client, approved_case):
    case_id = approved_case.id

    for url in (
        f"/api/review/case/{case_id}",
        f"/api/upload/transcript/{case_id}",
        f"/api/upload/transcript/{case_id}/versions",
        f"/api/ner/entities/{case_id}",
        f"/api/fir/draft/{case_id}",
        f"/api/pdf/preview/{case_id}",
        "/api/review/cases",
        "/api/review/stats",
    ):
        assert client.get(url).status_code == 200, url

    # No approved FIR snapshot: no approved PDF, and never the draft instead
    # (M5; the PDF of a field-approved case: test_snapshot_pdf.py)
    from routes.pdf import NO_SNAPSHOT_MESSAGE
    pdf = client.get(f"/api/pdf/generate/{case_id}")
    assert (pdf.status_code, pdf.json()) == (409, {"detail": NO_SNAPSHOT_MESSAGE})


def test_every_mutating_route_is_covered_by_the_approval_tests(client):
    """
    A new POST/PUT/DELETE route on a case must be added to the lock tests
    (or to this list of routes that are deliberately not locked).
    """
    not_locked = {
        ("post", "/api/upload/audio"),              # creates a new case
        ("post", "/api/review/cases"),              # registers a new case
        ("put", "/api/review/status/{case_id}"),    # refused by the transition rules, tested above
        ("post", "/api/auth/login"),                # belongs to no case (test_auth.py)
        ("post", "/api/auth/logout"),               # belongs to no case (test_auth.py)
    }
    covered = {
        ("put", "/api/upload/transcript/{case_id}"),
        ("post", "/api/upload/transcript/{case_id}/revisions"),
        ("post", "/api/ner/extract/{case_id}"),
        ("put", "/api/ner/entities/{case_id}"),
        ("delete", "/api/ner/entities/{case_id}"),
        ("post", "/api/fir/generate/{case_id}"),
        ("post", "/api/fir/regenerate/{case_id}"),
        ("put", "/api/fir/draft/{case_id}"),
        ("put", "/api/review/edit/{case_id}"),
        ("delete", "/api/review/case/{case_id}"),
        ("delete", "/api/upload/audio/{case_id}"),
        ("post", "/api/pdf/regenerate/{case_id}"),
        ("delete", "/api/pdf/{case_id}"),
        ("patch", "/api/review/case/{case_id}"),
        ("post", "/api/upload/audio/{case_id}"),
        ("post", "/api/cases/{case_id}/retry"),
        ("post", "/api/cases/{case_id}/officers"),
        ("delete", "/api/cases/{case_id}/officers/{officer_id}"),
        ("post", "/api/cases/{case_id}/owner"),
        # People routes need a person: their approval locks are tested in
        # tests/test_case_people.py (test_approved_case_people_cannot_be_changed)
        ("post", "/api/people/{case_id}"),
        ("post", "/api/people/{case_id}/import"),
        ("put", "/api/people/{case_id}/{person_id}"),
        ("delete", "/api/people/{case_id}/{person_id}"),
        ("post", "/api/people/{case_id}/{person_id}/roles"),
        ("delete", "/api/people/{case_id}/{person_id}/roles/{role}"),
        ("post", "/api/people/{case_id}/{person_id}/confirm"),
        # Field review routes: approval locks tested in tests/test_fields_api.py
        # (test_an_approved_case_accepts_no_decision_or_reextraction)
        ("post", "/api/fields/{case_id}/decisions"),
        ("post", "/api/fields/{case_id}/reextract"),
        # Approval of an approved case: tests/test_field_approval.py
        # (test_an_approved_case_cannot_be_approved_again)
        ("post", "/api/fields/{case_id}/approve"),
    }
    schema = client.app.openapi()
    mutating = {
        (method, path)
        for path, operations in schema["paths"].items()
        for method in operations
        if method in ("post", "put", "patch", "delete")
    }

    assert mutating == covered | not_locked


# ------------------------------------------------------------- review invalidation

EDIT_ROUTES = ["/api/fir/draft/{id}", "/api/review/edit/{id}"]


@pytest.mark.parametrize("route", EDIT_ROUTES)
def test_editing_a_draft_leaves_it_in_draft(client, db, draft_case, route):
    response = client.put(route.format(id=draft_case.id), json={"content": "Edited text."})

    assert response.status_code == 200
    assert response.json()["status"] == "DRAFT"
    assert statuses(db, draft_case.id) == ("DRAFT", "DRAFT")


@pytest.mark.parametrize("route", EDIT_ROUTES)
def test_editing_a_reviewed_draft_returns_it_to_draft(client, db, reviewed_case, route):
    assert statuses(db, reviewed_case.id) == ("REVIEWED", "REVIEWED")

    response = client.put(route.format(id=reviewed_case.id), json={"content": "Edited after review."})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "DRAFT"
    assert body["content"] == "Edited after review."
    assert body["reviewed_by"] is None          # nobody has reviewed this text
    assert statuses(db, reviewed_case.id) == ("DRAFT", "DRAFT")


@pytest.mark.parametrize("route", EDIT_ROUTES)
def test_edited_draft_cannot_be_approved_without_a_new_review(client, db, reviewed_case, route):
    client.put(route.format(id=reviewed_case.id), json={"content": "Edited after review."})

    assert set_status(client, reviewed_case.id, "APPROVED").status_code == 400
    assert statuses(db, reviewed_case.id) == ("DRAFT", "DRAFT")

    # Reviewed again: the review holds, but the draft route never approves
    # (approval is field approval only, M5)
    assert set_status(client, reviewed_case.id, "REVIEWED").status_code == 200
    response = set_status(client, reviewed_case.id, "APPROVED")
    assert (response.status_code, response.json()) == (400, LEGACY_REFUSED)
    db.expire_all()
    draft = db.query(FIRDraft).filter(FIRDraft.case_id == reviewed_case.id).one()
    assert draft.content == "Edited after review."
    assert draft.status == CaseStatusEnum.REVIEWED


@pytest.mark.parametrize("route", EDIT_ROUTES)
def test_saving_unchanged_text_keeps_the_review(client, db, reviewed_case, route):
    """Only a change of the text invalidates a review; notes do not."""
    content = db.query(FIRDraft).filter(FIRDraft.case_id == reviewed_case.id).one().content

    response = client.put(
        route.format(id=reviewed_case.id),
        json={"content": content, "officer_notes": "Synthetic note."},
    )

    assert response.status_code == 200
    assert response.json()["reviewed_by"] == OFFICER_A
    assert statuses(db, reviewed_case.id) == ("REVIEWED", "REVIEWED")


@pytest.mark.parametrize("route", EDIT_ROUTES)
def test_editing_a_rejected_draft_returns_it_to_draft(client, db, reviewed_case, route):
    assert set_status(client, reviewed_case.id, "REJECTED").status_code == 200

    assert client.put(route.format(id=reviewed_case.id), json={"content": "Corrected."}).status_code == 200

    assert statuses(db, reviewed_case.id) == ("DRAFT", "DRAFT")


def test_regeneration_invalidates_an_earlier_review(client, db, reviewed_case):
    response = client.post(f"/api/fir/regenerate/{reviewed_case.id}")

    assert response.status_code == 200
    assert response.json()["status"] == "DRAFT"
    assert statuses(db, reviewed_case.id) == ("DRAFT", "DRAFT")
    assert db.query(FIRDraft).filter(FIRDraft.case_id == reviewed_case.id).one().reviewed_by is None
    assert set_status(client, reviewed_case.id, "APPROVED").status_code == 400


def test_approval_without_a_review_is_rejected(client, db, draft_case):
    assert set_status(client, draft_case.id, "APPROVED").status_code == 400
    assert statuses(db, draft_case.id) == ("DRAFT", "DRAFT")


def test_approval_needs_the_draft_itself_to_be_reviewed(client, db, draft_case):
    """A case record marked REVIEWED does not make an unreviewed draft approvable."""
    draft_case.status = CaseStatusEnum.REVIEWED
    db.commit()

    response = set_status(client, draft_case.id, "APPROVED")

    assert response.status_code == 400
    assert statuses(db, draft_case.id) == ("REVIEWED", "DRAFT")


def test_entity_edit_does_not_change_the_document_state(client, db, reviewed_case):
    """Correcting a field is not a change of the reviewed document text."""
    before = db.query(FIRDraft).filter(FIRDraft.case_id == reviewed_case.id).one().content

    assert client.put(
        f"/api/ner/entities/{reviewed_case.id}", json={"locations": ["Changed Place"]}
    ).status_code == 200

    assert statuses(db, reviewed_case.id) == ("REVIEWED", "REVIEWED")
    assert db.query(FIRDraft).filter(FIRDraft.case_id == reviewed_case.id).one().content == before


def test_reading_does_not_change_the_document_state(client, db, reviewed_case):
    case_id = reviewed_case.id
    for url in (f"/api/review/case/{case_id}", f"/api/fir/draft/{case_id}", f"/api/pdf/generate/{case_id}"):
        assert client.get(url).status_code == 200

    assert statuses(db, case_id) == ("REVIEWED", "REVIEWED")


# --------------------------------------------------------------- reviewer metadata

def draft_row(db, case_id):
    db.expire_all()
    return db.query(FIRDraft).filter(FIRDraft.case_id == case_id).one()


def test_review_records_the_reviewer(client, db, reviewed_case, test_officer_id):
    """The signed-in officer, not the name sent in the request body."""
    draft = draft_row(db, reviewed_case.id)
    assert draft.reviewed_by == OFFICER_A
    assert draft.reviewed_by_officer_id == test_officer_id


def test_returning_a_reviewed_draft_to_draft_clears_the_reviewer(client, db, reviewed_case):
    response = client.put(
        f"/api/review/status/{reviewed_case.id}",
        json={"status": "DRAFT", "notes": "Synthetic note."},
    )

    assert response.status_code == 200
    draft = draft_row(db, reviewed_case.id)
    assert draft.reviewed_by is None
    assert draft.reviewed_by_officer_id is None
    assert draft.officer_notes == "Synthetic note."      # unrelated metadata is kept
    assert statuses(db, reviewed_case.id) == ("DRAFT", "DRAFT")
    assert client.get(f"/api/fir/draft/{reviewed_case.id}").json()["reviewed_by"] is None


def test_returning_a_rejected_draft_to_draft_clears_the_reviewer(client, db, reviewed_case):
    assert set_status(client, reviewed_case.id, "REJECTED").status_code == 200
    # While rejected, the name still says who reviewed and rejected it
    assert draft_row(db, reviewed_case.id).reviewed_by == OFFICER_A
    assert statuses(db, reviewed_case.id) == ("REJECTED", "REJECTED")

    assert set_status(client, reviewed_case.id, "DRAFT").status_code == 200

    assert draft_row(db, reviewed_case.id).reviewed_by is None
    assert draft_row(db, reviewed_case.id).reviewed_by_officer_id is None
    assert statuses(db, reviewed_case.id) == ("DRAFT", "DRAFT")


def test_a_new_review_records_the_new_reviewer(client, db, reviewed_case, officer_client):
    set_status(client, reviewed_case.id, "DRAFT")
    second = officer_client("WF-SECOND", "Second Officer")
    assign_officer(reviewed_case.id, "WF-SECOND")

    response = second.put(
        f"/api/review/status/{reviewed_case.id}",
        json={"status": "REVIEWED", "officer_name": "Spoofed Name"},
    )

    assert response.status_code == 200
    draft = draft_row(db, reviewed_case.id)
    assert draft.reviewed_by == officer_label("WF-SECOND", "Second Officer")
    assert str(draft.reviewed_by_officer_id) == second.get("/api/auth/me").json()["id"]


def test_draft_approval_by_another_officer_is_refused_and_keeps_the_reviewer(
        client, db, reviewed_case, officer_client, test_officer_id):
    """The draft route never approves (M5), whoever asks: nothing is recorded."""
    approver = officer_client("WF-APPROVER", "Approving Officer")
    assign_officer(reviewed_case.id, "WF-APPROVER")
    response = approver.put(
        f"/api/review/status/{reviewed_case.id}",
        json={"status": "APPROVED", "officer_name": "Spoofed Name"},
    )

    assert (response.status_code, response.json()) == (400, LEGACY_REFUSED)
    draft = draft_row(db, reviewed_case.id)
    assert draft.reviewed_by == OFFICER_A
    assert draft.reviewed_by_officer_id == test_officer_id
    assert (draft.approved_by, draft.approved_by_officer_id, draft.approved_at) == (None, None, None)
    assert statuses(db, reviewed_case.id) == ("REVIEWED", "REVIEWED")


def test_rejection_by_another_officer_records_the_rejecter_and_keeps_the_reviewer(
        client, db, reviewed_case, officer_client):
    """Officer A reviewed the draft; officer B rejects it. Both are recorded, separately."""
    before = client.get(f"/api/fir/draft/{reviewed_case.id}").json()
    assert before["reviewed_by"] == OFFICER_A  # officer A
    rejecter = officer_client("WF-REJECTER", "Rejecting Officer")
    assign_officer(reviewed_case.id, "WF-REJECTER")
    officer_b = officer_label("WF-REJECTER", "Rejecting Officer")

    response = rejecter.put(
        f"/api/review/status/{reviewed_case.id}",
        json={"status": "REJECTED", "officer_name": "Spoofed Name",
              "notes": "Rejected: synthetic reason."},
    )

    assert response.status_code == 200
    after = client.get(f"/api/fir/draft/{reviewed_case.id}").json()
    assert after["status"] == "REJECTED"
    assert after.get("rejected_by") == officer_b  # officer B
    assert after["rejected_by_officer_id"] == rejecter.get("/api/auth/me").json()["id"]
    assert after["reviewed_by"] == OFFICER_A      # officer A, not overwritten
    assert after["approved_by"] is None
    assert after["officer_notes"] == "Rejected: synthetic reason."
    # Nothing else about the draft changes
    for key in ("id", "content", "source_transcript_id", "is_stale", "created_at"):
        assert after[key] == before[key], key
    draft = draft_row(db, reviewed_case.id)
    assert (draft.rejected_by, draft.reviewed_by, draft.approved_by) == (
        officer_b, OFFICER_A, None)
    assert statuses(db, reviewed_case.id) == ("REJECTED", "REJECTED")


def attribution(db, case_id):
    draft = draft_row(db, case_id)
    return draft.status.value, draft.reviewed_by, draft.rejected_by, draft.approved_by


def test_rejection_attribution_is_kept_as_history_and_names_only_its_own_rejection(
        client, db, reviewed_case, officer_client):
    case_id = reviewed_case.id
    assigned = set()

    def acting(key):
        acting_client = officer_client(f"WF-{key}")
        if key not in assigned:
            assign_officer(case_id, f"WF-{key}")
            assigned.add(key)
        return acting_client

    def label(key):
        return officer_label(f"WF-{key}")

    def review_by(key):
        # A different name in the body is ignored: the signed-in officer is recorded
        assert acting(key).put(f"/api/review/status/{case_id}",
                               json={"status": "REVIEWED", "officer_name": "Spoofed"}).status_code == 200

    def reject_by(key):
        assert acting(key).put(f"/api/review/status/{case_id}",
                               json={"status": "REJECTED"}).status_code == 200

    reject_by("B")
    assert attribution(db, case_id) == ("REJECTED", OFFICER_A, label("B"), None)

    # Back to DRAFT: the review is cleared, the rejection is kept as history
    assert set_status(client, case_id, "DRAFT").status_code == 200
    assert attribution(db, case_id) == ("DRAFT", None, label("B"), None)

    # A second rejection, by another officer, names that officer only
    review_by("C")
    reject_by("D")
    assert attribution(db, case_id) == ("REJECTED", label("C"), label("D"), None)

    # The reviewer rejecting it themselves: the earlier rejecter is not credited
    assert set_status(client, case_id, "DRAFT").status_code == 200
    review_by("C")
    reject_by("C")
    assert attribution(db, case_id) == ("REJECTED", label("C"), label("C"), None)

    # Rejected by E, then edited: back to DRAFT, rejection kept
    assert set_status(client, case_id, "DRAFT").status_code == 200
    review_by("C")
    reject_by("E")
    assert client.put(f"/api/fir/draft/{case_id}", json={"content": "Synthetic edit."}).status_code == 200
    assert attribution(db, case_id) == ("DRAFT", None, label("E"), None)
    assert draft_row(db, case_id).reviewed_by_officer_id is None

    # A new review records its own officer and keeps the rejection history;
    # the draft route then refuses an approval, recording nothing (M5)
    review_by("F")
    assert acting("G").put(f"/api/review/status/{case_id}",
                           json={"status": "APPROVED", "officer_name": "Spoofed"}).status_code == 400
    assert attribution(db, case_id) == ("REVIEWED", label("F"), label("E"), None)
    body = client.get(f"/api/fir/draft/{case_id}").json()
    assert body["rejected_by"] == label("E")
    me = {key: acting(key).get("/api/auth/me").json()["id"] for key in "EF"}
    assert (body["reviewed_by_officer_id"], body["rejected_by_officer_id"],
            body["approved_by_officer_id"]) == (me["F"], me["E"], None)


@pytest.mark.parametrize("status", ["DRAFT", "REVIEWED", "REJECTED"])
def test_repeating_the_current_status_changes_nothing(client, db, reviewed_case, status):
    """A status update to the status the case already has is refused; metadata stays as it was."""
    if status == "DRAFT":
        set_status(client, reviewed_case.id, "DRAFT")
    elif status == "REJECTED":
        set_status(client, reviewed_case.id, "REJECTED")
    before = snapshot(db, reviewed_case.id)

    response = client.put(
        f"/api/review/status/{reviewed_case.id}",
        json={"status": status, "officer_name": "Other Officer", "notes": "Other note."},
    )

    assert response.status_code == 400
    assert snapshot(db, reviewed_case.id) == before
    assert statuses(db, reviewed_case.id) == (status, status)


# ------------------------------------------------------------------------ recovery

def transcript_count(db, case_id):
    db.expire_all()
    return db.query(Transcript).filter(Transcript.case_id == case_id).count()


def test_case_with_transcript_only_can_be_completed(client, db, make_case):
    """Upload succeeded, the later steps did not: finish without a new upload."""
    case = make_case(text="My name is Asha Verma. It happened near Lakeview Market.")
    detail = client.get(f"/api/review/case/{case.id}").json()
    assert detail["transcript"] is not None
    assert detail["entities"] is None and detail["fir_draft"] is None

    assert client.post(f"/api/ner/extract/{case.id}").status_code == 200
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200

    detail = client.get(f"/api/review/case/{case.id}").json()
    assert "Asha Verma" in detail["entities"]["person_names"]
    assert detail["fir_draft"]["status"] == "DRAFT"
    assert detail["case"]["id"] == str(case.id)
    assert transcript_count(db, case.id) == 1


def test_case_with_entities_but_no_draft_can_generate_one(client, db, make_case):
    case = make_case(entities=ENTITIES)

    response = client.post(f"/api/fir/generate/{case.id}")

    assert response.status_code == 200
    assert statuses(db, case.id) == ("DRAFT", "DRAFT")


def test_generation_without_entities_says_what_is_missing(client, db, make_case):
    case = make_case()

    response = client.post(f"/api/fir/generate/{case.id}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Entities not found. Please run entity extraction first."}
    assert db.query(FIRDraft).filter(FIRDraft.case_id == case.id).count() == 0


def test_failed_extraction_can_be_retried(client, db, make_case, monkeypatch):
    from services.extraction import extraction_service

    case = make_case(text="My name is Asha Verma.")
    real_extract = extraction_service.extract_entities

    async def failing_extract(*args, **kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(extraction_service, "extract_entities", failing_extract)
    assert client.post(f"/api/ner/extract/{case.id}").status_code == 500
    assert db.query(Entity).filter(Entity.case_id == case.id).count() == 0

    monkeypatch.setattr(extraction_service, "extract_entities", real_extract)
    assert client.post(f"/api/ner/extract/{case.id}").status_code == 200

    # The case and its one transcript version are as they were
    assert db.query(Entity).filter(Entity.case_id == case.id).count() == 1
    assert transcript_count(db, case.id) == 1
    assert db.query(Case).filter(Case.id == case.id).count() == 1


def test_failed_generation_can_be_retried(client, db, make_case, monkeypatch):
    from services.fir_service import fir_service

    case = make_case(entities=ENTITIES)
    real_generate = fir_service.generate_fir_draft

    def failing_generate(*args, **kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(fir_service, "generate_fir_draft", failing_generate)
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 500

    monkeypatch.setattr(fir_service, "generate_fir_draft", real_generate)
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    assert db.query(FIRDraft).filter(FIRDraft.case_id == case.id).count() == 1


def test_generate_does_not_overwrite_an_existing_edited_draft(client, db, draft_case):
    edited = "Draft edited by an officer."
    assert client.put(f"/api/fir/draft/{draft_case.id}", json={"content": edited}).status_code == 200

    response = client.post(f"/api/fir/generate/{draft_case.id}")

    assert response.status_code == 409
    assert response.json() == {"detail": "An FIR draft already exists for this case. It was not replaced."}
    db.expire_all()
    assert db.query(FIRDraft).filter(FIRDraft.case_id == draft_case.id).one().content == edited


def test_regenerate_is_the_explicit_way_to_replace_a_draft(client, db, draft_case):
    edited = "Draft edited by an officer."
    client.put(f"/api/fir/draft/{draft_case.id}", json={"content": edited})

    assert client.post(f"/api/fir/regenerate/{draft_case.id}").status_code == 200

    db.expire_all()
    content = db.query(FIRDraft).filter(FIRDraft.case_id == draft_case.id).one().content
    assert content != edited
    assert "FIRST INFORMATION REPORT" in content


def test_approved_case_offers_no_recovery_operation(client, db, approved_case):
    before = snapshot(db, approved_case.id)

    assert client.post(f"/api/ner/extract/{approved_case.id}").json() == APPROVED_DETAIL
    assert client.post(f"/api/fir/generate/{approved_case.id}").json() == APPROVED_DETAIL
    assert client.post(f"/api/fir/regenerate/{approved_case.id}").json() == APPROVED_DETAIL

    assert snapshot(db, approved_case.id) == before
