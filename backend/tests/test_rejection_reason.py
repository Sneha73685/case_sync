"""
Rejection reason (``fir_drafts.rejection_reason``, 0007_rejection_reason).

The defect: the reason given with a rejection was stored only in the shared
``officer_notes`` field, so a later status change with notes (an approval
note, for example) overwrote it and the reason was lost.

The rules tested here:
- A rejection stores its reason (the notes sent with it) in
  ``rejection_reason``, and its officer in ``rejected_by``; the reviewer's
  name is kept.
- Nothing but a rejection writes ``rejection_reason``. Editing, returning to
  DRAFT, regenerating, a transcript correction, a new review and approval all
  keep it, as history.
- A later rejection replaces both the reason and the officer. A later
  rejection without a reason stores NULL: an earlier reason is never shown as
  the reason of a newer rejection.
- ``officer_notes`` behaves exactly as before (each route keeps its own
  replace or append rule).

Synthetic, fictional data only, on the isolated test database and folders
(tests/conftest.py). Speech-to-text is replaced by a fake (no network).
"""

import sqlite3
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.engine import make_url

from conftest import TEST_OFFICER_LABEL, assign_officer, officer_label
from routes.review import LEGACY_APPROVAL_RETIRED_MESSAGE
from conftest import INTAKE_FORM

from core.config import settings

STATEMENT = "My name is Asha Verma. I saw Mr. Ravi Kumar near Lakeview Market."
CORRECTED = "My name is Asha Verma. I saw Mr. Ravi Kumar near the east gate of Lakeview Market."
REGISTRATION = {"complainant_name": "Asha Verma", "police_station": "Lakeview P.S."}
SYNTHETIC_AUDIO = b"synthetic audio bytes"

R1 = "Rejected: the place of the incident is incomplete (synthetic)."
R2 = "Rejected: the time of the incident was not checked (synthetic)."
APPROVAL_NOTE = "Approved after the place was completed (synthetic)."


# The officers acting in these tests: each one a separate signed-in officer
# (conftest.officer_client). The server records "Name (BADGE)" from the
# session; the name each test also sends in the request body is ignored.
OFFICER = {key: officer_label(f"RR-{key}", f"Officer {key}") for key in "ABCDEFG"}
_BADGE = {label: f"RR-{key}" for key, label in OFFICER.items()}
_officer_client = None
_ASSIGNED = set()


# --- helpers ---------------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _acting_officers(officer_client):
    global _officer_client
    _officer_client = officer_client
    yield
    _officer_client = None


@pytest.fixture()
def speech(monkeypatch):
    """A fake speech service; no network."""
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


@pytest.fixture()
def reviewed_case(client, speech):
    """A registered case with a current draft reviewed by Officer A. Returns the case id."""
    registered = client.post("/api/review/cases", json=REGISTRATION)
    assert registered.status_code == 201
    case_id = registered.json()["id"]
    upload = client.post(f"/api/upload/audio/{case_id}",
                         data=INTAKE_FORM, files={"file": ("statement.wav", SYNTHETIC_AUDIO, "audio/wav")})
    # 202: queued; the test client returns once the background processing
    # (transcription and extraction) has finished
    assert upload.status_code == 202
    assert client.get(f"/api/cases/{case_id}/processing").json()["processing_status"] == "ready"
    assert client.post(f"/api/ner/extract/{case_id}").status_code == 200
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    assert _set_status(client, case_id, "REVIEWED", OFFICER["A"]).status_code == 200
    yield case_id
    for path in Path(settings.UPLOAD_DIR).glob(f"{case_id}.*"):
        path.unlink()  # an approved case cannot be deleted through the API


def _set_status(client, case_id, status, officer=None, notes=None):
    """
    The status change made by ``officer`` (one of OFFICER, signed in as
    themselves), or by ``client`` when no officer is given. A different name
    is sent in the body to show that it is never recorded.
    """
    acting = client
    if officer is not None:
        badge = _BADGE[officer]
        acting = _officer_client(badge, f"Officer {badge[-1]}")
        # The officer works on the case (services/case_access.py)
        if (case_id, badge) not in _ASSIGNED:
            assign_officer(UUID(str(case_id)), badge)
            _ASSIGNED.add((case_id, badge))
    body = {"status": status, "officer_name": "Spoofed Name (ignored)"}
    if notes is not None:
        body["notes"] = notes
    return acting.put(f"/api/review/status/{case_id}", json=body)


def _refused_approval(client, case_id, officer, notes=None):
    """The draft route no longer approves (M5): refused, nothing written."""
    response = _set_status(client, case_id, "APPROVED", officer, notes=notes)
    assert (response.status_code, response.json()) == (400, {"detail": LEGACY_APPROVAL_RETIRED_MESSAGE})
    return response


def _ok(response):
    assert response.status_code == 200, response.json()
    return response


def _draft(client, case_id):
    return _ok(client.get(f"/api/fir/draft/{case_id}")).json()


def _detail_draft(client, case_id):
    return _ok(client.get(f"/api/review/case/{case_id}")).json()["fir_draft"]


def _stored(case_id):
    """
    The draft row as stored, read straight from the isolated test database
    (read-only connection), not through the API or the ORM.
    """
    path = make_url(settings.DATABASE_URL).database
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute(
            "SELECT * FROM fir_drafts WHERE replace(case_id, '-', '') = ?",
            (case_id.replace("-", ""),)).fetchone()
        return dict(row)
    finally:
        connection.close()


def _attribution(draft):
    return {key: draft[key] for key in (
        "status", "reviewed_by", "rejected_by", "approved_by", "rejection_reason", "officer_notes")}


def _edit(client, case_id, suffix, **extra):
    """Edit the draft text through the route the case page uses."""
    content = _draft(client, case_id)["content"] + suffix
    _ok(client.put(f"/api/fir/draft/{case_id}", json={"content": content, **extra}))
    return content


# --- A. The rejection reason survives editing, a new review and approval ----------------------

def test_a_rejection_reason_survives_edit_review_and_approval(client, reviewed_case):
    case_id = reviewed_case
    generated = _draft(client, case_id)

    # Officer B rejects the review of Officer A, with reason R1
    _ok(_set_status(client, case_id, "REJECTED", OFFICER["B"], notes=R1))
    rejected = _draft(client, case_id)
    assert _attribution(rejected) == {
        "status": "REJECTED", "reviewed_by": OFFICER["A"], "rejected_by": OFFICER["B"],
        "approved_by": None, "rejection_reason": R1,
        # officer_notes keeps its existing behaviour: the status route stores the notes
        "officer_notes": R1,
    }

    # Edited (the review route's edit, which appends a timestamped note): back to DRAFT
    edited = _ok(client.put(f"/api/review/edit/{case_id}", json={
        "content": generated["content"] + "\nSynthetic correction: the east gate.",
        "officer_notes": "Place completed (synthetic).",
    })).json()
    assert (edited["status"], edited["reviewed_by"], edited["rejected_by"],
            edited["rejection_reason"]) == ("DRAFT", None, OFFICER["B"], R1)
    assert edited["officer_notes"].startswith(R1 + "\n[")  # appended, as before
    assert edited["officer_notes"].endswith("] Place completed (synthetic).")

    # Reviewed again by Officer C
    _ok(_set_status(client, case_id, "REVIEWED", OFFICER["C"]))
    re_reviewed = _draft(client, case_id)
    assert (re_reviewed["reviewed_by"], re_reviewed["rejected_by"],
            re_reviewed["rejection_reason"]) == (OFFICER["C"], OFFICER["B"], R1)

    # An approval by Officer D through the draft route is refused (M5): its
    # note replaces nothing, and the reason stays
    _refused_approval(client, case_id, OFFICER["D"], notes=APPROVAL_NOTE)
    final = _draft(client, case_id)
    assert _attribution(final) == {
        "status": "REVIEWED", "reviewed_by": OFFICER["C"], "rejected_by": OFFICER["B"],
        "approved_by": None, "rejection_reason": R1,
        "officer_notes": edited["officer_notes"],
    }
    # The same values are reported by the case detail and stored in the database
    assert _attribution(_detail_draft(client, case_id)) == _attribution(final)
    stored = _stored(case_id)
    assert {key: stored[key] for key in _attribution(final)} == _attribution(final)


def test_the_original_defect_the_reason_is_still_recorded_after_an_approval_note(
        client, reviewed_case):
    """
    The defect as observed: the reason was held only in officer_notes, and an
    approval note replaced it, so it was recorded nowhere. Checked without
    naming the new field, so the same assertion runs on the old code.
    """
    case_id = reviewed_case
    _ok(_set_status(client, case_id, "REJECTED", OFFICER["B"], notes=R1))
    _edit(client, case_id, "\nSynthetic correction.")
    _ok(_set_status(client, case_id, "REVIEWED", OFFICER["C"]))
    _refused_approval(client, case_id, OFFICER["D"], notes=APPROVAL_NOTE)

    assert R1 in _draft(client, case_id).values()
    assert R1 in _stored(case_id).values()


# --- B. A later rejection replaces the earlier reason and officer -----------------------------

def test_b_a_later_rejection_replaces_the_reason_and_the_rejecting_officer(client, reviewed_case):
    case_id = reviewed_case

    _ok(_set_status(client, case_id, "REJECTED", OFFICER["B"], notes=R1))
    _edit(client, case_id, "\nSynthetic correction one.")
    _ok(_set_status(client, case_id, "REVIEWED", OFFICER["C"]))
    assert _draft(client, case_id)["rejection_reason"] == R1

    _ok(_set_status(client, case_id, "REJECTED", OFFICER["E"], notes=R2))

    second = _draft(client, case_id)
    assert (second["status"], second["reviewed_by"], second["rejected_by"],
            second["rejection_reason"]) == ("REJECTED", OFFICER["C"], OFFICER["E"], R2)
    stored = _stored(case_id)
    assert (stored["rejected_by"], stored["rejection_reason"]) == (OFFICER["E"], R2)


# --- C. A later rejection without a reason stores NULL ----------------------------------------

@pytest.mark.parametrize("no_reason", [None, "", "   \n\t "])
def test_c_a_later_rejection_without_a_reason_never_keeps_the_earlier_reason(
        client, reviewed_case, no_reason):
    case_id = reviewed_case

    _ok(_set_status(client, case_id, "REJECTED", OFFICER["B"], notes=R1))
    _edit(client, case_id, "\nSynthetic correction.")
    _ok(_set_status(client, case_id, "REVIEWED", OFFICER["C"]))

    _ok(_set_status(client, case_id, "REJECTED", OFFICER["F"], notes=no_reason))

    latest = _draft(client, case_id)
    assert (latest["status"], latest["rejected_by"], latest["rejection_reason"]) == (
        "REJECTED", OFFICER["F"], None)
    stored = _stored(case_id)
    assert (stored["rejected_by"], stored["rejection_reason"]) == (OFFICER["F"], None)


def test_a_rejection_giving_no_reason_records_none_and_credits_only_its_own_officer(
        client, reviewed_case, test_officer_id):
    """
    A rejection always names the signed-in officer (it can no longer name
    nobody), and one without a reason records none: neither the earlier
    officer nor the earlier reason is carried over.
    """
    case_id = reviewed_case
    _ok(_set_status(client, case_id, "REJECTED", OFFICER["B"], notes=R1))
    _edit(client, case_id, "\nSynthetic correction.")
    _ok(_set_status(client, case_id, "REVIEWED", OFFICER["C"]))

    _ok(_set_status(client, case_id, "REJECTED"))

    latest = _draft(client, case_id)
    assert (latest["rejected_by"], latest["rejection_reason"]) == (TEST_OFFICER_LABEL, None)
    assert latest["rejected_by_officer_id"] == str(test_officer_id)


# --- D. Persistence, other draft fields and the other mutation paths --------------------------

def test_d_rejection_changes_only_status_rejection_and_notes(client, reviewed_case):
    case_id = reviewed_case
    before = _stored(case_id)

    _ok(_set_status(client, case_id, "REJECTED", OFFICER["B"], notes=R1))

    after = _stored(case_id)
    changed = {key for key in before if before[key] != after[key]}
    assert changed == {"status", "rejected_by", "rejected_by_officer_id", "rejection_reason",
                       "officer_notes", "updated_at"}
    # Content and provenance are untouched
    for key in ("id", "case_id", "content", "source_transcript_id", "reviewed_by", "approved_by",
                "reviewed_by_officer_id", "approved_by_officer_id", "created_at"):
        assert after[key] == before[key], key
    assert after["rejection_reason"] == R1


def test_d_a_review_or_approval_without_notes_keeps_reason_and_notes(client, reviewed_case):
    case_id = reviewed_case
    _ok(_set_status(client, case_id, "REJECTED", OFFICER["B"], notes=R1))
    _edit(client, case_id, "\nSynthetic correction.")

    _ok(_set_status(client, case_id, "REVIEWED", OFFICER["C"]))
    _refused_approval(client, case_id, OFFICER["D"])

    final = _draft(client, case_id)
    assert (final["rejection_reason"], final["officer_notes"]) == (R1, R1)


def test_d_returning_to_draft_regenerating_and_correcting_keep_the_reason(
        client, reviewed_case, speech):
    case_id = reviewed_case
    _ok(_set_status(client, case_id, "REJECTED", OFFICER["B"], notes=R1))

    # REJECTED -> DRAFT through the status route, with notes of its own
    _ok(_set_status(client, case_id, "DRAFT", OFFICER["C"], notes="Returned for correction."))
    returned = _draft(client, case_id)
    assert (returned["status"], returned["rejected_by"], returned["rejection_reason"],
            returned["officer_notes"]) == ("DRAFT", OFFICER["B"], R1, "Returned for correction.")

    # Regenerated from the same entities: text replaced, rejection history kept
    _ok(client.post(f"/api/fir/regenerate/{case_id}"))
    regenerated = _draft(client, case_id)
    assert (regenerated["status"], regenerated["rejected_by"],
            regenerated["rejection_reason"]) == ("DRAFT", OFFICER["B"], R1)

    # A transcript correction makes the draft stale; the rejection history stays
    current = _ok(client.get(f"/api/upload/transcript/{case_id}")).json()
    _ok(client.put(f"/api/upload/transcript/{case_id}",
                   data={"text": CORRECTED, "base_version": str(current["version_number"]),
                         "reason": "Synthetic correction reason"}))
    after_correction = _draft(client, case_id)
    assert (after_correction["is_stale"], after_correction["rejected_by"],
            after_correction["rejection_reason"]) == (True, OFFICER["B"], R1)

    # Re-extracted and regenerated from the corrected version: still kept
    _ok(client.post(f"/api/ner/extract/{case_id}"))
    _ok(client.post(f"/api/fir/regenerate/{case_id}"))
    recovered = _draft(client, case_id)
    assert (recovered["is_stale"], recovered["rejected_by"], recovered["rejection_reason"]) == (
        False, OFFICER["B"], R1)
    assert _stored(case_id)["rejection_reason"] == R1


def test_d_a_draft_never_rejected_has_no_reason(client, reviewed_case):
    case_id = reviewed_case
    _refused_approval(client, case_id, OFFICER["D"], notes=APPROVAL_NOTE)

    final = _draft(client, case_id)
    assert (final["rejected_by"], final["rejection_reason"], final["officer_notes"]) == (
        None, None, None)
    assert _stored(case_id)["rejection_reason"] is None


def test_the_rejection_reason_cannot_be_set_through_draft_edits(client, reviewed_case):
    """No edit route accepts the field: it is written only by a rejection."""
    case_id = reviewed_case
    content = _draft(client, case_id)["content"]

    edit = client.put(f"/api/review/edit/{case_id}",
                      json={"content": content, "rejection_reason": "Injected"})
    assert edit.status_code == 422  # FIREditRequest forbids unknown fields
    _ok(client.put(f"/api/fir/draft/{case_id}",
                   json={"content": content + "\nx", "rejection_reason": "Injected"}))
    assert _draft(client, case_id)["rejection_reason"] is None
