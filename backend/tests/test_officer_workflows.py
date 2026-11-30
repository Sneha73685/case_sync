"""
Chained officer workflows through the public API (functional validation).

E2: transcript correction and recovery from the out-of-date state it causes.
E6: rejection, editing, a new review and approval.

Each test drives one case from registration to approval through the HTTP
routes only, and checks the stored state at every step. The single-step
rules are tested in depth elsewhere (test_draft_provenance.py,
test_entity_provenance.py, test_case_people.py, test_workflow_rules.py);
these tests check that the steps work together in sequence.

Synthetic, fictional data only, on the isolated test database and folders
(tests/conftest.py). Speech-to-text is replaced by a fake (no network), and
extraction uses the regex fallback (the model is not loaded in tests), which
finds the people introduced by "My name is" and "Mr.".
"""

from pathlib import Path

from uuid import UUID

import pytest

from conftest import assign_officer, officer_label
from routes.review import LEGACY_APPROVAL_RETIRED_MESSAGE
from test_field_approval import approve, decide_all
from conftest import INTAKE_FORM
from core.config import settings

STATEMENT = "My name is Asha Verma. I saw Mr. Ravi Kumar near Lakeview Market."
CORRECTED = ("My name is Asha Verma. I saw Mr. Ravi Kumar and Mr. Mohan Das "
             "near Lakeview Market.")
REGISTRATION = {"complainant_name": "Asha Verma", "police_station": "Lakeview P.S."}
SYNTHETIC_AUDIO = b"synthetic audio bytes"
APPROVED_DETAIL = {"detail": "This case is approved and can no longer be changed."}


# --- helpers ---------------------------------------------------------------------------------

@pytest.fixture()
def speech(monkeypatch):
    """
    A fake speech service, as in test_case_registration.py. Returns the dict
    it answers with; a test sets its "text" before uploading.
    """
    from asr_fakes import install_fake_asr

    result = {
        "text": STATEMENT, "language": "en", "confidence": 0.9, "duration": 4.0,
        "word_count": 13, "service": "deepgram", "model": "nova-2",
        "reported_language": "en-IN", "requested_language": None,
    }

    async def fake_transcribe(path, language=None):
        assert Path(path).exists()
        return dict(result)
    install_fake_asr(monkeypatch, fake_transcribe)
    return result


def _register_and_upload(client):
    """A registered case with its recording transcribed (version 1). Returns (case_id, v1 id)."""
    registered = client.post("/api/review/cases", json=REGISTRATION)
    assert registered.status_code == 201
    case_id = registered.json()["id"]

    upload = client.post(f"/api/upload/audio/{case_id}",
                         data=INTAKE_FORM, files={"file": ("statement.wav", SYNTHETIC_AUDIO, "audio/wav")})
    # 202: queued; the test client returns once the background processing
    # (transcription and extraction) has finished
    assert upload.status_code == 202
    assert upload.json()["case_id"] == case_id
    assert upload.json()["processing_status"] == "queued"
    assert client.get(f"/api/cases/{case_id}/processing").json()["processing_status"] == "ready"
    transcript = client.get(f"/api/upload/transcript/{case_id}").json()
    assert (transcript["text"], transcript["version_number"]) == (STATEMENT, 1)
    return case_id, transcript["id"]


def _remove_files(case_id):
    """An approved case cannot be deleted: remove its stored recording here."""
    for path in Path(settings.UPLOAD_DIR).glob(f"{case_id}.*"):
        path.unlink()


# The officers acting in these workflows, each a separate signed-in officer
# (conftest.officer_client). The server records "Name (BADGE)" from the
# session (L(name)); the name sent in the request body is ignored.
BADGES = {
    "Synthetic Reviewer One": "OW-REV1",
    "Synthetic Reviewer Two": "OW-REV2",
    "Synthetic Reviewer": "OW-REV",
    "Second Synthetic Reviewer": "OW-REV-SECOND",
    "Synthetic Approver": "OW-APPROVER",
    "Synthetic Rejecting Officer": "OW-REJECTER",
    "Synthetic Officer": "OW-OFFICER",
}
_officer_client = None


def L(name):
    """The label the server records for the officer called ``name``."""
    return officer_label(BADGES[name], name)


@pytest.fixture(autouse=True)
def _acting_officers(officer_client):
    global _officer_client
    _officer_client = officer_client
    yield
    _officer_client = None


_ASSIGNED = set()


def _acting(case_id, officer):
    """The client of the signed-in ``officer``, assigned to the case (services/case_access.py)."""
    acting = _officer_client(BADGES[officer], officer)
    if (str(case_id), officer) not in _ASSIGNED:
        assign_officer(UUID(str(case_id)), BADGES[officer])
        _ASSIGNED.add((str(case_id), officer))
    return acting


def _field_approve(case_id, officer):
    """Approval as it is made now (M5): every required field decided, then field approval."""
    approver = _acting(case_id, officer)
    decide_all(approver, case_id)
    response = approve(approver, case_id)
    assert response.status_code == 201, response.text
    assert response.json()["approved_by"]["label"] == L(officer)
    return response.json()


def _set_status(client, case_id, status, officer=None, notes=None):
    """The status change made by the signed-in ``officer`` (or ``client``)."""
    acting = client if officer is None else _acting(case_id, officer)
    body = {"status": status, "officer_name": "Spoofed Name (ignored)"}
    if notes is not None:
        body["notes"] = notes
    return acting.put(f"/api/review/status/{case_id}", json=body)


def _detail(client, case_id):
    response = client.get(f"/api/review/case/{case_id}")
    assert response.status_code == 200
    return response.json()


def _draft(client, case_id):
    response = client.get(f"/api/fir/draft/{case_id}")
    assert response.status_code == 200
    return response.json()


def _entities(client, case_id):
    response = client.get(f"/api/ner/entities/{case_id}")
    assert response.status_code == 200
    return response.json()


def _people(client, case_id):
    response = client.get(f"/api/people/{case_id}")
    assert response.status_code == 200
    return response.json()


def _person_url(case_id, person_id):
    return f"/api/people/{case_id}/{person_id}"


def _assign(client, case_id, person_id, role):
    response = client.post(f"{_person_url(case_id, person_id)}/roles", json={"role": role})
    assert response.status_code == 201
    return response.json()


def _confirm(client, case_id, person_id, label):
    response = client.post(f"{_person_url(case_id, person_id)}/confirm",
                           json={"confirmed_by_label": label})
    assert response.status_code == 200
    return response.json()


def _statuses(client, case_id):
    """(case status, draft status) as the API reports them."""
    detail = _detail(client, case_id)
    return detail["case"]["status"], detail["fir_draft"]["status"]


# --- E2: transcript correction and recovery ---------------------------------------------------

def test_e2_transcript_correction_and_recovery_through_to_approval(client, speech):
    case_id, v1 = _register_and_upload(client)

    # --- Extraction from the stored transcript (version 1)
    assert client.post(f"/api/ner/extract/{case_id}").status_code == 200
    entities = _entities(client, case_id)
    assert entities["person_names"] == ["Asha Verma", "Ravi Kumar"]
    assert (entities["source_transcript_id"], entities["source_version_number"],
            entities["is_stale"]) == (v1, 1, False)

    # --- People: import the extracted names, add one, assign roles, confirm all
    imported = client.post(f"/api/people/{case_id}/import")
    assert imported.status_code == 200
    assert (imported.json()["created_count"], imported.json()["source_transcript_id"]) == (2, v1)
    v1_people = {p["name"]: p["id"] for p in imported.json()["people"]}
    assert set(v1_people) == {"Asha Verma", "Ravi Kumar"}

    added = client.post(f"/api/people/{case_id}", json={"name": "Meera Iyer"})
    assert added.status_code == 201
    officer_person = added.json()["id"]
    assert added.json()["origin"] == "OFFICER_ADDED"

    _assign(client, case_id, v1_people["Asha Verma"], "COMPLAINANT")
    _assign(client, case_id, v1_people["Ravi Kumar"], "ACCUSED")
    _assign(client, case_id, officer_person, "WITNESS")
    for person_id in (*v1_people.values(), officer_person):
        confirmed = _confirm(client, case_id, person_id, "Synthetic Desk 1")
        assert confirmed["confirmed_against_transcript_id"] == v1
        assert confirmed["is_confirmation_current"] is True

    # --- Draft from version 1, reviewed
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    draft = _draft(client, case_id)
    assert (draft["status"], draft["source_transcript_id"], draft["is_stale"]) == ("DRAFT", v1, False)
    reviewed = _set_status(client, case_id, "REVIEWED", "Synthetic Reviewer One",
                           notes="Synthetic review note.")
    assert reviewed.status_code == 200
    reviewed_draft = _draft(client, case_id)
    assert (reviewed_draft["status"], reviewed_draft["reviewed_by"],
            reviewed_draft["officer_notes"]) == ("REVIEWED", L("Synthetic Reviewer One"),
                                                 "Synthetic review note.")
    assert _statuses(client, case_id) == ("REVIEWED", "REVIEWED")
    people_before = {p["id"]: p for p in _people(client, case_id)["people"]}

    # --- The officer corrects the transcript: a new version 2
    corrected = client.put(f"/api/upload/transcript/{case_id}", data={
        "text": CORRECTED, "base_version": 1, "author_label": "Synthetic Desk 1",
        "reason": "A second person was omitted.",
    })
    assert corrected.status_code == 200
    v2_body = corrected.json()
    v2 = v2_body["id"]
    assert (v2_body["version_number"], v2_body["origin"], v2_body["parent_version_id"],
            v2_body["text"]) == (2, "HUMAN_CORRECTION", v1, CORRECTED)

    # The new version is current and version 1 is kept unchanged
    current = client.get(f"/api/upload/transcript/{case_id}").json()
    assert (current["id"], current["version_number"], current["text"]) == (v2, 2, CORRECTED)
    history = client.get(f"/api/upload/transcript/{case_id}/versions").json()
    assert (history["total"], history["current_version"]) == (2, 2)
    by_number = {v["version_number"]: v for v in history["versions"]}
    assert (by_number[1]["id"], by_number[1]["text"], by_number[1]["origin"]) == (
        v1, STATEMENT, "ASR_ORIGINAL")

    # The draft returns to DRAFT, the review is cleared, text and notes are kept,
    # and its provenance still names version 1 (out of date)
    stale_draft = _draft(client, case_id)
    assert (stale_draft["status"], stale_draft["reviewed_by"], stale_draft["approved_by"]) == (
        "DRAFT", None, None)
    assert (stale_draft["content"], stale_draft["officer_notes"]) == (
        reviewed_draft["content"], reviewed_draft["officer_notes"])
    assert (stale_draft["source_transcript_id"], stale_draft["is_stale"]) == (v1, True)
    assert _statuses(client, case_id) == ("DRAFT", "DRAFT")

    # The extraction is kept and reported out of date
    stale_entities = _entities(client, case_id)
    assert (stale_entities["source_transcript_id"], stale_entities["source_version_number"],
            stale_entities["is_stale"]) == (v1, 1, True)
    assert stale_entities["person_names"] == ["Asha Verma", "Ravi Kumar"]

    # People are kept as they were: nothing deleted, roles unchanged, the
    # confirmations kept but no longer current, extracted people out of date
    listed = _people(client, case_id)
    assert listed["current_transcript_id"] == v2
    people_after = {p["id"]: p for p in listed["people"]}
    assert set(people_after) == set(people_before)
    for person_id, person in people_after.items():
        assert person["roles"] == people_before[person_id]["roles"]
        assert person["confirmed_against_transcript_id"] == v1
        assert person["confirmed_at"] == people_before[person_id]["confirmed_at"]
        assert person["is_confirmation_current"] is False
        assert person["is_stale"] is (person["origin"] == "EXTRACTED")

    # --- Progress is refused while the draft or the information is out of date
    snapshot = _draft(client, case_id)
    review = _set_status(client, case_id, "REVIEWED", "Synthetic Reviewer One")
    assert review.status_code == 409
    assert "cannot be reviewed or approved" in review.json()["detail"]
    assert _set_status(client, case_id, "APPROVED", "Synthetic Approver").status_code == 400
    regenerate = client.post(f"/api/fir/regenerate/{case_id}")
    assert regenerate.status_code == 409
    assert "Re-extract" in regenerate.json()["detail"]
    reimport = client.post(f"/api/people/{case_id}/import")
    assert reimport.status_code == 409
    assert "Re-extract" in reimport.json()["detail"]
    assert _draft(client, case_id) == snapshot
    assert {p["id"] for p in _people(client, case_id)["people"]} == set(people_before)

    # --- Recovery: extract again from the current version
    assert client.post(f"/api/ner/extract/{case_id}").status_code == 200
    fresh = _entities(client, case_id)
    assert (fresh["source_transcript_id"], fresh["source_version_number"], fresh["is_stale"]) == (
        v2, 2, False)
    assert fresh["person_names"] == ["Asha Verma", "Ravi Kumar", "Mohan Das"]

    # Reconcile the people: import version 2 (new people; the earlier ones are
    # kept), move the roles to the new people, remove the out-of-date ones,
    # and confirm everyone against version 2
    imported = client.post(f"/api/people/{case_id}/import")
    assert imported.status_code == 200
    assert (imported.json()["already_imported"], imported.json()["created_count"],
            imported.json()["source_transcript_id"]) == (False, 3, v2)
    v2_people = {p["name"]: p["id"] for p in imported.json()["people"]
                 if p["extracted_from_transcript_id"] == v2}
    assert set(v2_people) == {"Asha Verma", "Ravi Kumar", "Mohan Das"}
    assert not set(v2_people.values()) & set(v1_people.values())

    _assign(client, case_id, v2_people["Asha Verma"], "COMPLAINANT")
    _assign(client, case_id, v2_people["Ravi Kumar"], "ACCUSED")
    _assign(client, case_id, v2_people["Mohan Das"], "ACCUSED")
    for person_id in v1_people.values():
        assert client.delete(_person_url(case_id, person_id)).status_code == 200
    for person_id in (*v2_people.values(), officer_person):
        assert _confirm(client, case_id, person_id, "Synthetic Desk 2")[
            "confirmed_against_transcript_id"] == v2

    reconciled = {p["name"]: p for p in _people(client, case_id)["people"]}
    assert set(reconciled) == {"Asha Verma", "Ravi Kumar", "Mohan Das", "Meera Iyer"}
    assert {name: p["roles"] for name, p in reconciled.items()} == {
        "Asha Verma": ["COMPLAINANT"], "Ravi Kumar": ["ACCUSED"],
        "Mohan Das": ["ACCUSED"], "Meera Iyer": ["WITNESS"]}
    for person in reconciled.values():
        assert (person["is_stale"], person["is_confirmation_current"],
                person["confirmed_by_label"]) == (False, True, "Synthetic Desk 2")

    # --- Regenerate from the current information
    regenerated = client.post(f"/api/fir/regenerate/{case_id}")
    assert regenerated.status_code == 200
    assert regenerated.json()["status"] == "DRAFT"
    new_draft = _draft(client, case_id)
    assert (new_draft["status"], new_draft["source_transcript_id"], new_draft["is_stale"],
            new_draft["reviewed_by"]) == ("DRAFT", v2, False, None)
    assert new_draft["content"] == regenerated.json()["fir_content"]
    assert new_draft["officer_notes"] == "Synthetic review note."  # notes are not regenerated
    assert "Mohan Das" in new_draft["content"] and "Mohan Das" not in reviewed_draft["content"]

    # --- Review and approve the regenerated draft
    assert _set_status(client, case_id, "REVIEWED", "Synthetic Reviewer Two").status_code == 200
    # The draft route no longer approves (M5); the approval is field approval
    refused = _set_status(client, case_id, "APPROVED", "Synthetic Approver")
    assert (refused.status_code, refused.json()["detail"]) == (400, LEGACY_APPROVAL_RETIRED_MESSAGE)
    _field_approve(case_id, "Synthetic Approver")

    # --- Final stored state
    detail = _detail(client, case_id)
    assert detail["case"]["status"] == "APPROVED"
    assert (detail["transcript"]["id"], detail["transcript"]["version_number"]) == (v2, 2)
    assert (detail["entities"]["source_transcript_id"], detail["entities"]["is_stale"]) == (v2, False)
    final = detail["fir_draft"]
    # The draft keeps its own review; the approval is the case's snapshot
    assert (final["status"], final["reviewed_by"], final["approved_by"],
            final["source_transcript_id"], final["is_stale"]) == (
        "REVIEWED", L("Synthetic Reviewer Two"), None, v2, False)
    snapshot = client.get(f"/api/fields/{case_id}/snapshot").json()
    assert snapshot["approved_by"]["label"] == L("Synthetic Approver")
    assert final["content"] == new_draft["content"]
    assert client.get(f"/api/upload/transcript/{case_id}/versions").json()["total"] == 2

    # The approved case is final
    late = client.put(f"/api/upload/transcript/{case_id}",
                      data={"text": "Synthetic late change.", "base_version": 2})
    assert (late.status_code, late.json()) == (400, APPROVED_DETAIL)
    assert client.post(f"/api/people/{case_id}", json={"name": "Late Person"}).status_code == 400
    assert _set_status(client, case_id, "DRAFT").status_code == 400
    assert _draft(client, case_id) == final

    _remove_files(case_id)


# --- E6: rejection, editing, a new review and approval ---------------------------------------

def test_e6_rejection_edit_re_review_and_approval(client, speech):
    case_id, v1 = _register_and_upload(client)
    assert client.post(f"/api/ner/extract/{case_id}").status_code == 200
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    generated = _draft(client, case_id)
    assert (generated["status"], generated["source_transcript_id"], generated["is_stale"]) == (
        "DRAFT", v1, False)

    # Invalid from DRAFT: REJECTED; APPROVED never through the draft (M5); nothing changes
    for status, detail in (("APPROVED", LEGACY_APPROVAL_RETIRED_MESSAGE),
                           ("REJECTED", "Invalid status transition from DRAFT to REJECTED")):
        refused = _set_status(client, case_id, status, "Synthetic Officer")
        assert refused.status_code == 400
        assert refused.json()["detail"] == detail
    assert _draft(client, case_id) == generated

    # --- Review
    assert _set_status(client, case_id, "REVIEWED", "Synthetic Reviewer").status_code == 200
    assert _draft(client, case_id)["reviewed_by"] == L("Synthetic Reviewer")

    # --- Reject, with a reason, by another officer. The rejecting officer is
    # recorded in rejected_by (0006_rejection_attribution); the reviewer's name
    # is kept and is not overwritten.
    rejected = _set_status(client, case_id, "REJECTED", "Synthetic Rejecting Officer",
                           notes="Rejected: the place of the incident is incomplete.")
    assert rejected.status_code == 200
    assert (rejected.json()["previous_status"], rejected.json()["new_status"]) == (
        "REVIEWED", "REJECTED")
    after_rejection = _draft(client, case_id)
    assert (after_rejection["status"], after_rejection["reviewed_by"],
            after_rejection["approved_by"], after_rejection["officer_notes"]) == (
        "REJECTED", L("Synthetic Reviewer"), None,
        "Rejected: the place of the incident is incomplete.")
    assert after_rejection["rejected_by"] == L("Synthetic Rejecting Officer")
    assert after_rejection["content"] == generated["content"]
    assert _statuses(client, case_id) == ("REJECTED", "REJECTED")

    # Invalid from REJECTED: review without returning to DRAFT; approval never here (M5)
    for status, detail in (("REVIEWED", "Invalid status transition from REJECTED to REVIEWED"),
                           ("APPROVED", LEGACY_APPROVAL_RETIRED_MESSAGE)):
        refused = _set_status(client, case_id, status, "Synthetic Officer")
        assert refused.status_code == 400
        assert refused.json()["detail"] == detail
    assert _draft(client, case_id) == after_rejection

    # --- The officer edits the rejected draft (the route the case page uses)
    edited_text = generated["content"] + "\nSynthetic correction: near the east gate of Lakeview Market."
    edited = client.put(f"/api/fir/draft/{case_id}", json={"content": edited_text})
    assert edited.status_code == 200
    after_edit = _draft(client, case_id)
    assert (after_edit["status"], after_edit["reviewed_by"], after_edit["approved_by"]) == (
        "DRAFT", None, None)
    assert after_edit["content"] == edited_text
    # The rejection reason is kept; the edit never changes provenance
    assert after_edit["officer_notes"] == after_rejection["officer_notes"]
    assert after_edit["rejected_by"] == L("Synthetic Rejecting Officer")  # kept as history
    assert (after_edit["source_transcript_id"], after_edit["is_stale"]) == (v1, False)
    assert _statuses(client, case_id) == ("DRAFT", "DRAFT")

    # Still not approvable without a new review
    assert _set_status(client, case_id, "APPROVED", "Synthetic Approver").status_code == 400

    # --- A new review, then approval
    assert _set_status(client, case_id, "REVIEWED", "Second Synthetic Reviewer").status_code == 200
    assert _draft(client, case_id)["reviewed_by"] == L("Second Synthetic Reviewer")
    assert _set_status(client, case_id, "APPROVED", "Synthetic Approver").status_code == 400
    _field_approve(case_id, "Synthetic Approver")

    # --- Final stored state
    final = _draft(client, case_id)
    assert (final["status"], final["reviewed_by"], final["approved_by"]) == (
        "REVIEWED", L("Second Synthetic Reviewer"), None)
    assert final["content"] == edited_text
    assert final["officer_notes"] == after_rejection["officer_notes"]
    assert final["rejected_by"] == L("Synthetic Rejecting Officer")  # the earlier rejection
    assert (final["source_transcript_id"], final["is_stale"]) == (v1, False)
    assert _statuses(client, case_id) == ("APPROVED", "REVIEWED")

    # Nothing leaves APPROVED, and the approved text cannot be edited
    for status in ("DRAFT", "REVIEWED", "REJECTED"):
        assert _set_status(client, case_id, status, "Synthetic Officer").status_code == 400
    late_edit = client.put(f"/api/fir/draft/{case_id}", json={"content": "Synthetic late edit."})
    assert (late_edit.status_code, late_edit.json()) == (400, APPROVED_DETAIL)
    assert _draft(client, case_id) == final

    _remove_files(case_id)
