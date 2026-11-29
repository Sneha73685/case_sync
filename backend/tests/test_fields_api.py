"""
C12 field review API (routes/fields.py, services/field_review.py):
GET /api/fields/{case_id}, POST .../decisions and POST .../reextract.

Runs through the real C10 extraction and C11 assembly on the temporary test
database (conftest), with the signed-in test client. All data is synthetic.
"""

import asyncio
import hashlib
import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from asr_fakes import fake_transcription
from models.models import (
    AuditEvent, Case, Entity, FieldDecision, FIRSnapshot, LanguageEnum, Officer,
)
from services.entity_store import store_extraction
from services import field_review
from services.extraction import extraction_service, rules
from services.field_review import ALWAYS_REQUIRED_FIELDS, CATALOGUE_VERSION, SECTION_TITLES
from services.transcript_versions import create_correction, get_current_transcript, new_original_transcript

FULL = ("My name is Asha Verma. My phone number is 9876543210. On 3 March 2026 at 9:30 PM my "
        "phone was stolen near Lakeview Market.")
CONFLICT = "My name is Asha Verma. It happened at 9:30 PM. No, actually it happened at 10:15 PM."
AADHAAR_TEXT = "My name is Asha Verma. My Aadhaar is 2345 6789 0123 and it happened at 9:30 PM."
SENTINEL_REASON = "SENTINEL-REASON-41c7"

NAME = "IIF1.06A.INF_NAME"
PHONE = "IIF1.06H.INF_TEL_NO"
TIME = "IIF1.03A.OCC_TIME_FROM"
DATE = "IIF1.03A.OCC_DATE_FROM"
PLACE = "IIF1.05B.OCC_ADDRESS"
HOME = "IIF1.06G.INF_ADDRESS"
DISTRICT = "IIF1.01.DISTRICT"


def extract(text_, language="en"):
    return asyncio.run(extraction_service.extract_entities(text_, language))


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def make_case(db, spoken, extract_now=True, **case_columns):
    case = Case(language=LanguageEnum("en"), **case_columns)
    db.add(case)
    db.flush()
    db.add(new_original_transcript(case.id, fake_transcription(spoken, "en"), "synthetic.wav",
                                   declared_language="en"))
    db.commit()
    if extract_now:
        current = get_current_transcript(db, case.id)
        store_extraction(db, case.id, current.id, extract(current.text), now())
    return case.id


def correct(db, case_id, new_text):
    current = get_current_transcript(db, case_id)
    create_correction(db, case_id, new_text, base_version=current.version_number,
                      correction_reason="synthetic correction")
    db.commit()


def state_of(client, case_id):
    response = client.get(f"/api/fields/{case_id}")
    assert response.status_code == 200, response.text
    return response.json()


def field_of(state, field_id):
    return next(f for s in state["sections"] for f in s["fields"] if f["field_id"] == field_id)


def decide(client, case_id, field_id, action, state=None, **body):
    state = state or state_of(client, case_id)
    field = field_of(state, field_id)
    payload = {"field_id": field_id, "action": action,
               "source_transcript_id": state["transcript_id"],
               "expected_revision": field["revision"], **body}
    return client.post(f"/api/fields/{case_id}/decisions", json=payload)


def candidate(state, field_id, index=0):
    return field_of(state, field_id)["candidates"][index]


def decisions_of(db, case_id, field_id=None):
    db.expire_all()
    query = db.query(FieldDecision).filter(FieldDecision.case_id == case_id)
    if field_id:
        query = query.filter(FieldDecision.field_id == field_id)
    return query.order_by(FieldDecision.field_id, FieldDecision.revision).all()


def audits_of(db, case_id):
    db.expire_all()
    return db.query(AuditEvent).filter(AuditEvent.case_id == case_id).order_by(AuditEvent.occurred_at).all()


def approve_directly(db, case_id, officer_id):
    """Stage 1 model only: an approved snapshot, as approval will write it."""
    current = get_current_transcript(db, case_id)
    body = json.dumps({"case_id": str(case_id)}, sort_keys=True, separators=(",", ":"))
    db.add(FIRSnapshot(case_id=case_id, payload=body,
                       content_sha256=hashlib.sha256(body.encode()).hexdigest(),
                       source_transcript_id=current.id, extractor_version="c10-v1",
                       catalogue_version=CATALOGUE_VERSION, approved_by_officer_id=officer_id))
    db.commit()


# ===================================================================== GET

def test_get_groups_the_catalogue_by_section_with_candidates_and_ids(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)

    assert state["state"] == "ok" and state["approved"] is False and state["locked"] is False
    assert state["catalogue_version"] == CATALOGUE_VERSION and state["extractor_version"] == "c10-v1"
    assert state["transcript_version"] == 1
    assert [s["section"] for s in state["sections"]] == list(SECTION_TITLES)
    assert sum(len(s["fields"]) for s in state["sections"]) == 51

    name = field_of(state, NAME)
    assert (name["status"], name["type"], name["label"], name["section"]) == (
        "extracted", "text", "Name of complainant/informant", "6")
    [cand] = name["candidates"]
    assert cand["value"] == "Asha Verma" and cand["evidence"]["quote"] == "Asha Verma"
    assert len(cand["candidate_id"]) == 64
    assert state_of(client, case_id)["sections"] == state["sections"]   # deterministic
    assert field_of(state, PHONE)["type"] == "phone" and field_of(state, TIME)["type"] == "time"
    assert name["decision"] is None and name["decided"] is False

    # Not assessed stays not assessed; officer fields stay officer entries
    assert field_of(state, "IIF1.06F.INF_OCCUPATION")["status"] == "not_assessed"
    assert field_of(state, "IIF1.06F.INF_OCCUPATION")["not_stated_allowed"] is False
    assert field_of(state, DISTRICT)["status"] == "officer_entry"


def test_get_reports_required_fields_and_readiness(db, client):
    case_id = make_case(db, CONFLICT)
    state = state_of(client, case_id)

    required = set(state["required_field_ids"])
    assert set(ALWAYS_REQUIRED_FIELDS) <= required
    assert not required & {"IIF1.01.FIR_NO", "IIF1.01.FIR_DATE", "IIF1.06F.INF_OCCUPATION"}
    assert field_of(state, TIME)["status"] == "conflicting" and field_of(state, TIME)["required"]
    readiness = state["approval"]
    assert readiness["ready"] is False and "undecided_fields" in readiness["blocked_by"]
    assert {u["field_id"] for u in readiness["undecided"]} == required
    assert all(u["why"] == "no_decision" for u in readiness["undecided"])
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).count() == 0


def test_get_exposes_stale_and_unextracted_states_without_field_statuses(db, client):
    case_id = make_case(db, FULL)
    correct(db, case_id, FULL + " That is all.")
    state = state_of(client, case_id)
    assert state["state"] == "stale" and state["message"]
    assert all(f["status"] is None and f["candidates"] == [] for s in state["sections"] for f in s["fields"])
    assert state["approval"]["ready"] is False and "stale" in state["approval"]["blocked_by"]
    assert state["unassigned_mentions"] == []

    fresh = make_case(db, FULL, extract_now=False)
    assert state_of(client, fresh)["state"] == "no_extraction"
    entity = db.query(Entity).filter(Entity.case_id == case_id).one()
    entity.extractor_version = None
    db.commit()
    assert state_of(client, case_id)["state"] in ("stale", "reextract_required")


def test_get_unknown_case(client):
    assert client.get(f"/api/fields/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/fields/not-a-uuid").status_code == 400


# ===================================================================== accept and choose

def test_accepting_a_candidate_stores_the_server_value_and_evidence(db, client, test_officer_id):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    response = decide(client, case_id, NAME, "accept", state,
                      candidate_id=candidate(state, NAME)["candidate_id"])
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["field"]["decided"] and body["field"]["revision"] == 1
    assert body["field"]["decision"]["validity"] == "current"
    assert body["field"]["decision"]["decided_by"]["id"] == str(test_officer_id)

    [row] = decisions_of(db, case_id, NAME)
    current = get_current_transcript(db, case_id)
    assert (row.action, row.value, row.revision) == ("accept", "Asha Verma", 1)
    assert row.evidence == {"start": 11, "end": 21, "quote": "Asha Verma"}
    assert row.evidence["quote"] == current.text[row.evidence["start"]:row.evidence["end"]]
    assert row.source_transcript_id == current.id and row.extractor_version == "c10-v1"
    assert row.decided_by_officer_id == test_officer_id
    assert row.ai_field["candidates"][0]["candidate_id"] == candidate(state, NAME)["candidate_id"]


# A candidate ID (a SHA-256 hex digest) that starts with twelve decimal
# digits, as an Aadhaar number has: the Aadhaar mask would change it.
DIGIT_RUN_PREFIX = "621523838687b"


@pytest.fixture
def digit_run_candidate_ids(monkeypatch):
    """Every candidate ID starts with DIGIT_RUN_PREFIX (still unique, 64 hex characters)."""
    real = field_review.candidate_id
    monkeypatch.setattr(field_review, "candidate_id",
                        lambda *args, **kwargs: DIGIT_RUN_PREFIX + real(*args, **kwargs)[len(DIGIT_RUN_PREFIX):])


def stored_ai_field(db, case_id):
    """The ai_field column of the case's only decision, as the database holds it."""
    [raw] = db.execute(text("SELECT ai_field FROM field_decisions WHERE case_id = :c"),
                       {"c": case_id.hex}).scalars().all()
    return json.loads(raw)


def test_a_candidate_id_with_an_aadhaar_like_digit_run_is_stored_exactly(db, client, digit_run_candidate_ids):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    chosen = candidate(state, NAME)["candidate_id"]
    assert chosen.startswith(DIGIT_RUN_PREFIX) and len(chosen) == 64
    assert rules.contains_aadhaar(chosen)

    response = decide(client, case_id, NAME, "accept", state, candidate_id=chosen)
    assert response.status_code == 201, response.text
    assert response.json()["field"]["decision"]["ai_candidates_changed"] is False

    # Stored and read back byte for byte
    assert stored_ai_field(db, case_id)["candidates"][0]["candidate_id"].encode() == chosen.encode()
    [row] = decisions_of(db, case_id, NAME)
    assert row.ai_field["candidates"][0]["candidate_id"] == chosen
    # The server's value and evidence, as without the digit run
    assert (row.action, row.value) == ("accept", "Asha Verma")
    assert row.evidence == {"start": 11, "end": 21, "quote": "Asha Verma"}
    assert row.ai_field["candidates"][0]["evidence"]["quote"] == "Asha Verma"

    field = field_of(state_of(client, case_id), NAME)
    assert field["candidates"][0]["candidate_id"] == chosen
    assert field["decision"]["validity"] == "current"
    assert field["decision"]["ai_candidates_changed"] is False


def test_aadhaar_like_officer_values_stay_masked_beside_an_exact_candidate_id(db, client, digit_run_candidate_ids):
    case_id = make_case(db, FULL, complainant_name="Asha 2345 6789 0123")
    state = state_of(client, case_id)
    chosen = candidate(state, NAME)["candidate_id"]
    response = decide(client, case_id, NAME, "accept", state, candidate_id=chosen,
                      reason="The registration copy is wrong")
    assert response.status_code == 201, response.text

    stored = stored_ai_field(db, case_id)
    assert stored["officer_values"] == [{"value": "Asha XXXX XXXX 0123", "source": "registration"}]
    assert "2345 6789" not in json.dumps(stored) and "6789 0123" not in json.dumps(stored)
    assert stored["candidates"][0]["candidate_id"] == chosen


@pytest.mark.parametrize("candidate_id, status", [
    ("0" * 64, 409),          # well formed, not a current candidate
    ("not-a-candidate", 422),
])
def test_unknown_candidate_ids_are_refused(db, client, candidate_id, status):
    case_id = make_case(db, FULL)
    response = decide(client, case_id, NAME, "accept", candidate_id=candidate_id)
    assert response.status_code == status
    assert decisions_of(db, case_id) == [] and audits_of(db, case_id) == []


def test_a_candidate_from_an_earlier_transcript_version_is_stale(db, client):
    case_id = make_case(db, FULL)
    old = state_of(client, case_id)
    correct(db, case_id, "Hello. " + FULL)
    client.post(f"/api/fields/{case_id}/reextract")
    new = state_of(client, case_id)
    # Same words, but at other offsets of another version: another candidate
    assert candidate(old, NAME)["candidate_id"] != candidate(new, NAME)["candidate_id"]
    response = decide(client, case_id, NAME, "accept", new,
                      candidate_id=candidate(old, NAME)["candidate_id"])
    assert response.status_code == 409
    # And a request still naming the old version is refused outright
    response = decide(client, case_id, NAME, "accept", old,
                      candidate_id=candidate(old, NAME)["candidate_id"])
    assert response.status_code == 409
    assert decisions_of(db, case_id) == []


def test_choosing_between_conflicting_candidates_needs_a_reason(db, client):
    case_id = make_case(db, CONFLICT)
    state = state_of(client, case_id)
    later = next(c for c in field_of(state, TIME)["candidates"] if c["value"] == "22:15")

    assert decide(client, case_id, TIME, "accept", state, candidate_id=later["candidate_id"]).status_code == 422
    assert decide(client, case_id, TIME, "choose", state, candidate_id=later["candidate_id"]).status_code == 422
    response = decide(client, case_id, TIME, "choose", state, candidate_id=later["candidate_id"],
                      reason="the informant corrected the time")
    assert response.status_code == 201, response.text
    [row] = decisions_of(db, case_id, TIME)
    assert (row.action, row.value, row.evidence["quote"], row.reason) == (
        "choose", "22:15", "10:15 PM", "the informant corrected the time")
    # Choose is only for conflicts
    assert decide(client, case_id, NAME, "choose", candidate_id=candidate(state, NAME)["candidate_id"],
                  reason="x").status_code == 422


def test_client_values_cannot_ride_along_with_a_candidate(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    response = decide(client, case_id, NAME, "accept", state,
                      candidate_id=candidate(state, NAME)["candidate_id"], value="Someone Else")
    assert response.status_code == 422
    response = decide(client, case_id, NAME, "accept", state,
                      candidate_id=candidate(state, NAME)["candidate_id"],
                      evidence={"start": 0, "end": 2, "quote": "My"})
    assert response.status_code == 422
    assert decisions_of(db, case_id) == []


def test_unknown_request_keys_and_officer_identity_are_refused(db, client):
    case_id = make_case(db, FULL)
    for extra in ({"decided_by_officer_id": str(uuid.uuid4())}, {"officer": "x"}, {"revision": 1}):
        assert decide(client, case_id, NAME, "accept", **extra).status_code == 422
    assert decisions_of(db, case_id) == []


# ===================================================================== edit, manual, not_stated

def test_edit_needs_a_reason_and_a_valid_value(db, client):
    case_id = make_case(db, FULL)
    assert decide(client, case_id, NAME, "edit", value="Asha R. Verma").status_code == 422
    assert decide(client, case_id, NAME, "edit", value="  ", reason="typo").status_code == 422
    assert decide(client, case_id, TIME, "edit", value="9.30 pm", reason="typo").status_code == 422

    response = decide(client, case_id, NAME, "edit", value="Asha R. Verma", reason="spelling checked",
                      evidence={"start": 11, "end": 21, "quote": "Asha Verma"})
    assert response.status_code == 201, response.text
    [row] = decisions_of(db, case_id, NAME)
    assert (row.value, row.reason, row.evidence["quote"]) == ("Asha R. Verma", "spelling checked", "Asha Verma")
    # A field with nothing to edit needs manual instead
    assert decide(client, case_id, HOME, "edit", value="12 Lake Road", reason="x").status_code == 422


def test_manual_values_by_field_type(db, client):
    case_id = make_case(db, "I need help.")
    ok = [(DISTRICT, "Synthetic District"), (DATE, "2026-03-03"), (TIME, "21:30"),
          ("IIF1.10.PROPERTY_TOTAL_VALUE", 15000)]
    for field_id, value in ok:
        response = decide(client, case_id, field_id, "manual", value=value)
        assert response.status_code == 201, (field_id, response.text)
    bad = [(DATE, "2026-13-01"), (TIME, "25:00"), ("IIF1.10.PROPERTY_TOTAL_VALUE", -1),
           (PHONE, "12345"), (HOME, "")]
    for field_id, value in bad:
        body = {"phone_owner_confirmed": True} if field_id == PHONE else {}
        assert decide(client, case_id, field_id, "manual", value=value, **body).status_code == 422
    # A field with candidates is not decided manually
    full = make_case(db, FULL)
    assert decide(client, full, NAME, "manual", value="Asha Verma").status_code == 422


def test_manual_values_with_optional_evidence(db, client):
    case_id = make_case(db, "I need help. I live at 12 Lake Road.")
    current = get_current_transcript(db, case_id)
    start = current.text.index("12 Lake Road")
    evidence = {"start": start, "end": start + 12, "quote": "12 Lake Road"}
    response = decide(client, case_id, HOME, "manual", value="12 Lake Road, Synthetic Town",
                      evidence=evidence)
    assert response.status_code == 201, response.text
    assert decisions_of(db, case_id, HOME)[0].evidence == evidence


@pytest.mark.parametrize("evidence", [
    {"start": 0, "end": 4, "quote": "i ne"},                 # not exact
    {"start": 1, "end": 5, "quote": "I ne"},                 # wrong offsets
    {"start": 5, "end": 3, "quote": "x"},
    {"start": 0, "end": 10_000, "quote": "I need help."},
    {"start": "0", "end": 4, "quote": "I ne"},
])
def test_evidence_must_be_the_exact_current_slice(db, client, evidence):
    case_id = make_case(db, "I need help. I live at 12 Lake Road.")
    response = decide(client, case_id, HOME, "manual", value="12 Lake Road", evidence=evidence)
    assert response.status_code == 422
    assert decisions_of(db, case_id) == []


def test_evidence_from_an_older_transcript_version_is_refused(db, client):
    case_id = make_case(db, "I need help. I live at 12 Lake Road.")
    old = state_of(client, case_id)
    correct(db, case_id, "Please, please help. I live at 12 Lake Road.")
    client.post(f"/api/fields/{case_id}/reextract")
    # The old version's offsets of "12 Lake Road" are not the same text now
    response = decide(client, case_id, HOME, "manual", state_of(client, case_id), value="12 Lake Road",
                      evidence={"start": 23, "end": 35, "quote": "12 Lake Road"})
    assert response.status_code == 422
    # A request still naming the old version is refused as stale
    response = decide(client, case_id, HOME, "manual", old, value="12 Lake Road")
    assert response.status_code == 409
    assert decisions_of(db, case_id) == []


def test_not_stated_reason_rules_and_field_limits(db, client):
    case_id = make_case(db, FULL)
    # A candidate exists: a reason is required
    assert decide(client, case_id, NAME, "not_stated").status_code == 422
    assert decide(client, case_id, NAME, "not_stated", reason="  ").status_code == 422
    assert decide(client, case_id, NAME, "not_stated", reason="someone else's name").status_code == 201
    # No candidate: no reason needed
    assert decide(client, case_id, HOME, "not_stated").status_code == 201
    # Never for not-assessed informant fields or officer fields
    for field_id in ("IIF1.06F.INF_OCCUPATION", DISTRICT, "IIF1.01.FIR_NO"):
        assert decide(client, case_id, field_id, "not_stated", reason="x").status_code == 422
    # No value, evidence or phone flag with it
    assert decide(client, case_id, PLACE, "not_stated", reason="x", value="y").status_code == 422
    rows = decisions_of(db, case_id)
    assert {(r.field_id, r.action, r.value, r.evidence) for r in rows} == {
        (NAME, "not_stated", None, None), (HOME, "not_stated", None, None)}


def test_accepting_the_officers_registration_value(db, client):
    case_id = make_case(db, FULL, district="Synthetic District")
    response = decide(client, case_id, DISTRICT, "accept", source="officer")
    assert response.status_code == 201, response.text
    [row] = decisions_of(db, case_id, DISTRICT)
    assert (row.value, row.evidence) == ("Synthetic District", None)
    # No officer value: nothing to accept
    assert decide(client, case_id, "IIF1.01.POLICE_STATION", "accept", source="officer").status_code == 422


# ===================================================================== Aadhaar and phone

def test_aadhaar_like_numbers_are_refused_everywhere(db, client):
    case_id = make_case(db, AADHAAR_TEXT)
    current = get_current_transcript(db, case_id)
    number = current.text.index("2345")
    attempts = [
        dict(action="manual", field_id=HOME, value="House 2345 6789 0123"),
        dict(action="manual", field_id=HOME, value="12 Lake Road", reason="Aadhaar 2345 6789 0123"),
        dict(action="edit", field_id=NAME, value="Asha Verma", reason="ok",
             evidence={"start": number, "end": number + 14, "quote": current.text[number:number + 14]}),
        # partial overlap with the protected number
        dict(action="edit", field_id=NAME, value="Asha Verma", reason="ok",
             evidence={"start": number - 3, "end": number + 4, "quote": current.text[number - 3:number + 4]}),
    ]
    for attempt in attempts:
        field_id, action = attempt.pop("field_id"), attempt.pop("action")
        response = decide(client, case_id, field_id, action, **attempt)
        assert response.status_code == 422, attempt
        assert "6789" not in response.text
    assert decisions_of(db, case_id) == [] and audits_of(db, case_id) == []
    # The registration copy of such a number is not accepted either
    other = make_case(db, FULL, complainant_address="Aadhaar 2345 6789 0123")
    assert decide(client, other, HOME, "accept", source="officer").status_code == 422


def test_phone_numbers_need_ownership_confirmation(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    phone = candidate(state, PHONE)["candidate_id"]
    assert decide(client, case_id, PHONE, "accept", state, candidate_id=phone).status_code == 422
    assert decide(client, case_id, PHONE, "accept", state, candidate_id=phone,
                  phone_owner_confirmed=False).status_code == 422
    # Never on another field
    assert decide(client, case_id, NAME, "accept", state, candidate_id=candidate(state, NAME)["candidate_id"],
                  phone_owner_confirmed=True).status_code == 422
    response = decide(client, case_id, PHONE, "accept", state, candidate_id=phone, phone_owner_confirmed=True)
    assert response.status_code == 201, response.text
    [row] = decisions_of(db, case_id, PHONE)
    assert (row.value, row.phone_owner_confirmed) == ("+919876543210", True)
    # not_stated takes no flag
    assert decide(client, case_id, PHONE, "not_stated", reason="not the informant's",
                  phone_owner_confirmed=True).status_code == 422


# ===================================================================== concurrency and history

def test_expected_revision_guards_against_stale_writes(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    cand = candidate(state, NAME)["candidate_id"]
    assert decide(client, case_id, NAME, "accept", state, candidate_id=cand).status_code == 201
    # Same view again: the field is at revision 1 now
    assert decide(client, case_id, NAME, "accept", state, candidate_id=cand).status_code == 409
    for expected in (5, None):   # ahead of, and behind, the stored revision 1
        response = client.post(
            f"/api/fields/{case_id}/decisions",
            json={"field_id": NAME, "action": "edit", "value": "Asha R. Verma", "reason": "x",
                  "source_transcript_id": state["transcript_id"], "expected_revision": expected})
        assert response.status_code == 409
    assert len(decisions_of(db, case_id, NAME)) == 1


def test_decisions_are_appended_never_changed(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    decide(client, case_id, NAME, "accept", state, candidate_id=candidate(state, NAME)["candidate_id"])
    [first] = decisions_of(db, case_id, NAME)
    before = (first.id, first.value, first.evidence, first.decided_at)

    assert decide(client, case_id, NAME, "edit", value="Asha R. Verma", reason="spelling").status_code == 201
    assert decide(client, case_id, NAME, "not_stated", reason="not the informant").status_code == 201

    rows = decisions_of(db, case_id, NAME)
    assert [r.revision for r in rows] == [1, 2, 3]
    assert (rows[0].id, rows[0].value, rows[0].evidence, rows[0].decided_at) == before
    field = field_of(state_of(client, case_id), NAME)
    assert (field["revision"], field["decision"]["action"], field["decision"]["history_count"]) == (
        3, "not_stated", 3)


# ===================================================================== audit

def test_every_decision_is_audited_with_whitelisted_metadata(db, client, test_officer_id):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    decide(client, case_id, NAME, "accept", state, candidate_id=candidate(state, NAME)["candidate_id"])
    decide(client, case_id, NAME, "edit", value="Asha R. Verma", reason=SENTINEL_REASON)
    decide(client, case_id, PHONE, "accept", state, candidate_id=candidate(state, PHONE)["candidate_id"],
           phone_owner_confirmed=True)

    events = audits_of(db, case_id)
    rows = {(r.field_id, r.revision): r for r in decisions_of(db, case_id)}
    assert [(e.action, e.field_id) for e in events] == [
        ("field.accept", NAME), ("field.edit", NAME), ("field.accept", PHONE)]
    assert all(e.officer_id == test_officer_id for e in events)
    assert [e.decision_id for e in events] == [rows[(NAME, 1)].id, rows[(NAME, 2)].id, rows[(PHONE, 1)].id]
    assert events[0].details == {
        "decision_action": "accept", "revision": 1, "has_evidence": True, "candidate_count": 1,
        "reason_present": False, "transcript_version": 1, "extractor_version": "c10-v1",
        "evidence_start": 11, "evidence_end": 21}
    assert events[1].details["previous_revision"] == 1 and events[1].details["reason_present"] is True
    assert events[2].details["phone_owner_confirmed"] is True

    dumped = json.dumps([[str(v) for v in row] for row in db.execute(
        text("SELECT * FROM audit_events WHERE case_id = :c"), {"c": case_id.hex})])
    for secret in (SENTINEL_REASON, "Asha", "9876543210", "Lakeview", "stolen"):
        assert secret not in dumped


def test_refused_decisions_leave_no_audit_event(db, client):
    case_id = make_case(db, FULL)
    decide(client, case_id, NAME, "edit", value="Asha R. Verma")            # no reason
    decide(client, case_id, NAME, "accept", candidate_id="0" * 64)           # stale candidate
    assert audits_of(db, case_id) == [] and decisions_of(db, case_id) == []


# ===================================================================== authentication and locking

def test_unauthenticated_requests_are_refused_and_change_nothing(db, anon_client):
    case_id = make_case(db, FULL)
    for method, path in (("get", f"/api/fields/{case_id}"),
                         ("post", f"/api/fields/{case_id}/decisions"),
                         ("post", f"/api/fields/{case_id}/reextract")):
        response = getattr(anon_client, method)(path, json={"field_id": NAME, "action": "manual"}) \
            if method == "post" else anon_client.get(path)
        assert response.status_code == 401
    assert decisions_of(db, case_id) == [] and audits_of(db, case_id) == []


def test_an_approved_case_accepts_no_decision_or_reextraction(db, client, test_officer_id):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    decide(client, case_id, NAME, "accept", state, candidate_id=candidate(state, NAME)["candidate_id"])
    approve_directly(db, case_id, test_officer_id)
    entity_before = db.query(Entity.extracted_at).filter(Entity.case_id == case_id).scalar()

    state = state_of(client, case_id)
    assert state["approved"] and state["locked"] and "approved" in state["approval"]["blocked_by"]
    response = decide(client, case_id, NAME, "edit", state, value="Asha R. Verma", reason="x")
    assert response.status_code == 400
    assert client.post(f"/api/fields/{case_id}/reextract").status_code == 400
    assert len(decisions_of(db, case_id)) == 1
    assert [e.action for e in audits_of(db, case_id)] == ["field.accept"]
    db.expire_all()
    assert db.query(Entity.extracted_at).filter(Entity.case_id == case_id).scalar() == entity_before


def test_decisions_need_a_usable_assembly(db, client):
    case_id = make_case(db, FULL, extract_now=False)
    state = state_of(client, case_id)
    assert decide(client, case_id, DISTRICT, "manual", state, value="Synthetic District").status_code == 409
    stale = make_case(db, FULL)
    correct(db, stale, FULL + " More.")
    assert decide(client, stale, DISTRICT, "manual", value="Synthetic District").status_code == 409
    assert decisions_of(db, case_id) == [] and decisions_of(db, stale) == []


# ===================================================================== re-extraction and validity

def test_reextraction_stores_the_current_extractor_and_is_audited(db, client, test_officer_id):
    case_id = make_case(db, FULL)
    correct(db, case_id, FULL + " That is all.")
    assert state_of(client, case_id)["state"] == "stale"

    response = client.post(f"/api/fields/{case_id}/reextract")
    assert response.status_code == 200, response.text
    assert response.json()["transcript_version"] == 2 and response.json()["extractor_version"] == "c10-v1"
    db.expire_all()
    entity = db.query(Entity).filter(Entity.case_id == case_id).one()
    assert entity.source_transcript_id == get_current_transcript(db, case_id).id
    assert entity.extractor_version == "c10-v1"
    [event] = audits_of(db, case_id)
    assert (event.action, event.officer_id, event.field_id, event.details) == (
        "extraction.rerun", test_officer_id, None, {"transcript_version": 2, "extractor_version": "c10-v1"})
    assert state_of(client, case_id)["state"] == "ok"


def test_reextraction_preserves_decisions_and_flags_transcript_dependent_ones(db, client):
    case_id = make_case(db, FULL, district="Synthetic District")
    state = state_of(client, case_id)
    decide(client, case_id, NAME, "accept", state, candidate_id=candidate(state, NAME)["candidate_id"])
    decide(client, case_id, HOME, "not_stated")
    decide(client, case_id, DISTRICT, "accept", source="officer")
    decide(client, case_id, "IIF1.06F.INF_OCCUPATION", "manual", value="Teacher")
    before = [(r.id, r.revision, r.value, r.evidence) for r in decisions_of(db, case_id)]

    correct(db, case_id, "Hello. " + FULL)
    assert client.post(f"/api/fields/{case_id}/reextract").status_code == 200

    assert [(r.id, r.revision, r.value, r.evidence) for r in decisions_of(db, case_id)] == before
    state = state_of(client, case_id)
    validity = {f: field_of(state, f)["decision"]["validity"] for f in
                (NAME, HOME, DISTRICT, "IIF1.06F.INF_OCCUPATION")}
    assert validity == {NAME: "needs_review", HOME: "needs_review",
                        DISTRICT: "current", "IIF1.06F.INF_OCCUPATION": "current"}
    assert field_of(state, NAME)["decision"]["review_reason"] == "transcript_changed"
    undecided = {u["field_id"]: u["why"] for u in state["approval"]["undecided"]}
    assert undecided[NAME] == "needs_review" and undecided[HOME] == "needs_review"
    assert DISTRICT not in undecided


def test_reconfirming_needs_fresh_matching_evidence(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    decide(client, case_id, NAME, "accept", state, candidate_id=candidate(state, NAME)["candidate_id"])
    decide(client, case_id, HOME, "not_stated")
    # Nothing to reconfirm while the decision is current
    assert decide(client, case_id, NAME, "reconfirm",
                  evidence={"start": 11, "end": 21, "quote": "Asha Verma"}).status_code == 422

    correct(db, case_id, "Hello. " + FULL)
    client.post(f"/api/fields/{case_id}/reextract")
    shifted = {"start": 18, "end": 28, "quote": "Asha Verma"}
    assert decide(client, case_id, NAME, "reconfirm").status_code == 422                  # no evidence
    assert decide(client, case_id, NAME, "reconfirm",                                      # the old offsets
                  evidence={"start": 11, "end": 21, "quote": "Asha Verma"}).status_code == 422
    assert decide(client, case_id, NAME, "reconfirm",                                      # other words
                  evidence={"start": 0, "end": 5, "quote": "Hello"}).status_code == 422
    assert decide(client, case_id, NAME, "reconfirm", value="X", evidence=shifted).status_code == 422
    response = decide(client, case_id, NAME, "reconfirm", evidence=shifted)
    assert response.status_code == 201, response.text
    assert decide(client, case_id, HOME, "reconfirm").status_code == 201

    rows = decisions_of(db, case_id, NAME)
    assert [(r.action, r.value, r.evidence) for r in rows] == [
        ("accept", "Asha Verma", {"start": 11, "end": 21, "quote": "Asha Verma"}),
        ("reconfirm", "Asha Verma", shifted)]
    state = state_of(client, case_id)
    assert field_of(state, NAME)["decision"]["validity"] == "current"
    assert field_of(state, HOME)["decision"]["validity"] == "current"
    assert [e.action for e in audits_of(db, case_id)][-2:] == ["field.reconfirm", "field.reconfirm"]


def test_changed_ai_candidates_on_the_same_transcript_keep_the_decision(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    decide(client, case_id, NAME, "accept", state, candidate_id=candidate(state, NAME)["candidate_id"])
    # A different extraction of the same version: the name mention is gone
    entity = db.query(Entity).filter(Entity.case_id == case_id).one()
    raw = [e for e in entity.raw_entities if e.get("entity_group") != "PER"]
    current = get_current_transcript(db, case_id)
    store_extraction(db, case_id, current.id, {**extract(current.text), "raw_entities": raw}, now())

    field = field_of(state_of(client, case_id), NAME)
    assert field["candidates"] == []
    assert field["decision"]["validity"] == "current" and field["decided"]
    assert field["decision"]["ai_candidates_changed"] is True
    assert len(decisions_of(db, case_id, NAME)) == 1


def test_a_failed_or_stale_reextraction_changes_nothing(db, client, monkeypatch):
    case_id = make_case(db, FULL)
    correct(db, case_id, FULL + " More.")
    db.expire_all()
    before = db.query(Entity.source_transcript_id, Entity.extracted_at, Entity.extractor_version).filter(
        Entity.case_id == case_id).one()

    async def broken(*args, **kwargs):
        raise RuntimeError("synthetic extraction failure")
    monkeypatch.setattr(extraction_service, "extract_entities", broken)
    response = client.post(f"/api/fields/{case_id}/reextract")
    assert response.status_code == 500 and "synthetic" not in response.text

    real = type(extraction_service).extract_entities

    async def corrected_meanwhile(self_or_text, *args, **kwargs):
        from database import SessionLocal
        with SessionLocal() as other:
            correct(other, case_id, FULL + " More. Even more.")
        return await real(extraction_service, *args, **kwargs) if args else \
            await real(extraction_service, **kwargs)
    monkeypatch.setattr(extraction_service, "extract_entities",
                        lambda **kwargs: corrected_meanwhile(None, **kwargs))
    response = client.post(f"/api/fields/{case_id}/reextract")
    assert response.status_code == 409

    db.expire_all()
    after = db.query(Entity.source_transcript_id, Entity.extracted_at, Entity.extractor_version).filter(
        Entity.case_id == case_id).one()
    assert after == before
    assert audits_of(db, case_id) == []
    assert state_of(client, case_id)["state"] == "stale"
