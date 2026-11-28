"""
C12 Stage 3: approval and the immutable FIR snapshot (services/field_review.py,
routes/fields.py), officer-value validity, the accused-details policy, and
audited role changes (routes/people.py).

Runs through the real C10 extraction and C11 assembly on the temporary test
database (conftest), with the signed-in test client. All data is synthetic.
"""

import hashlib
import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from asr_fakes import WORD_SECONDS
from models.models import (
    AuditEvent, Case, CasePerson, CasePersonRole, CaseStatusEnum, Entity, FieldDecision, FIRSnapshot,
    ImmutableRecordError, LanguageEnum, Transcript, TranscriptOrigin,
)
from services import field_review
from services.entity_store import store_extraction
from services.transcript_versions import get_current_transcript
from test_fields_api import (
    AADHAAR_TEXT, DATE, DISTRICT, FULL, HOME, NAME, PHONE, PLACE, TIME, audits_of, candidate, correct,
    decide, decisions_of, extract, field_of, make_case, now, state_of,
)

STATION = "IIF1.01.POLICE_STATION"
ACCUSED = "IIF1.07.ACCUSED_DETAILS"
OCCUPATION = "IIF1.06F.INF_OCCUPATION"
SECRET_NAME = "Rajesh Secretname"


# ===================================================================== helpers

def preview(client, case_id):
    response = client.get(f"/api/fields/{case_id}/approval")
    assert response.status_code == 200, response.text
    return response.json()


def approve(client, case_id, sha=None):
    sha = sha if sha is not None else preview(client, case_id)["content_sha256"]
    return client.post(f"/api/fields/{case_id}/approve", json={"content_sha256": sha})


def decide_all(client, case_id):
    """Decide every required field the way an officer reviewing it would; returns the state."""
    for _ in range(80):
        state = state_of(client, case_id)
        pending = state["approval"]["undecided"]
        if not pending:
            return state
        field_id = pending[0]["field_id"]
        field = field_of(state, field_id)
        body = {"phone_owner_confirmed": True} if field_id == PHONE else {}
        if field["candidates"]:
            values = {json.dumps(c["value"]) for c in field["candidates"]}
            response = decide(client, case_id, field_id, "choose" if len(values) > 1 else "accept", state,
                              candidate_id=field["candidates"][0]["candidate_id"],
                              reason="reviewed against the recording", **body)
        elif field["officer_values"]:
            response = decide(client, case_id, field_id, "accept", state, source="officer", **body)
        elif field["not_stated_allowed"]:
            response = decide(client, case_id, field_id, "not_stated", state)
        else:
            response = decide(client, case_id, field_id, "manual", state, value=f"Synthetic {field_id}", **body)
        assert response.status_code == 201, (field_id, response.text)
    raise AssertionError("decide_all did not finish")


def add_person(client, case_id, name, *roles):
    response = client.post(f"/api/people/{case_id}", json={"name": name})
    assert response.status_code == 201, response.text
    person_id = response.json()["id"]
    for role in roles:
        assert client.post(f"/api/people/{case_id}/{person_id}/roles", json={"role": role}).status_code == 201
    return person_id


def snapshot_rows(db, case_id):
    db.expire_all()
    return db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).all()


def case_status(db, case_id):
    db.expire_all()
    return db.get(Case, case_id).status


def snapshot_field(payload, field_id):
    return next(f for f in payload["fields"] if f["field_id"] == field_id)


def approved_case(db, client, spoken=FULL, **columns):
    case_id = make_case(db, spoken, **columns)
    decide_all(client, case_id)
    response = approve(client, case_id)
    assert response.status_code == 201, response.text
    return case_id


# ===================================================================== decision 1: officer values

def test_officer_value_validity_follows_the_value_the_decision_accepted(db, client):
    case_id = make_case(db, FULL, district="Synthetic District", police_station="Synthetic PS")
    assert decide(client, case_id, DISTRICT, "accept", source="officer").status_code == 201
    assert decide(client, case_id, STATION, "manual", value="Officer Typed PS").status_code == 201
    assert decide(client, case_id, OCCUPATION, "manual", value="Teacher").status_code == 201

    def validity(field_id):
        decision = field_of(state_of(client, case_id), field_id)["decision"]
        return decision["validity"], decision["review_reason"]

    assert validity(DISTRICT) == ("current", None)                                     # unchanged
    # An unrelated officer field changes: nothing else is invalidated
    assert client.patch(f"/api/review/case/{case_id}", json={"police_station": "Other PS"}).status_code == 200
    assert validity(DISTRICT) == ("current", None)
    assert validity(STATION) == ("current", None)          # a manual value is independent of registration
    assert validity(OCCUPATION) == ("current", None)
    # Same value, other spacing and case: still the same value
    client.patch(f"/api/review/case/{case_id}", json={"district": "  synthetic   DISTRICT "})
    assert validity(DISTRICT) == ("current", None)
    # Changed
    client.patch(f"/api/review/case/{case_id}", json={"district": "Other District"})
    assert validity(DISTRICT) == ("needs_review", "officer_value_changed")
    # Removed
    client.patch(f"/api/review/case/{case_id}", json={"district": None})
    assert validity(DISTRICT) == ("needs_review", "officer_value_removed")
    # History is never modified
    [row] = decisions_of(db, case_id, DISTRICT)
    assert (row.revision, row.value) == (1, "Synthetic District")


def test_an_officer_value_change_is_resolved_explicitly_not_reconfirmed(db, client):
    case_id = make_case(db, FULL, district="Synthetic District")
    decide(client, case_id, DISTRICT, "accept", source="officer")
    client.patch(f"/api/review/case/{case_id}", json={"district": "Other District"})
    readiness = state_of(client, case_id)["approval"]
    assert "needs_review" in readiness["blocked_by"]
    assert {(n["field_id"], n["review_reason"]) for n in readiness["needs_review"]} == {
        (DISTRICT, "officer_value_changed")}

    assert decide(client, case_id, DISTRICT, "reconfirm").status_code == 422
    assert decide(client, case_id, DISTRICT, "accept", source="officer").status_code == 201
    rows = decisions_of(db, case_id, DISTRICT)
    assert [(r.revision, r.value) for r in rows] == [(1, "Synthetic District"), (2, "Other District")]
    assert field_of(state_of(client, case_id), DISTRICT)["decision"]["validity"] == "current"


def test_two_distinct_officer_values_cannot_be_accepted(db, client):
    case_id = make_case(db, FULL, complainant_name="Asha Verma")
    add_person(client, case_id, "Sunita Rao", "COMPLAINANT")
    response = decide(client, case_id, NAME, "accept", source="officer")
    assert response.status_code == 422 and "Sunita" not in response.text
    assert decisions_of(db, case_id, NAME) == []


# ===================================================================== decision 5: accept reason

def test_accepting_an_ai_value_over_a_different_registration_value_needs_a_reason(db, client):
    case_id = make_case(db, FULL, complainant_name="Asha R. Verma")
    state = state_of(client, case_id)
    cand = candidate(state, NAME)["candidate_id"]
    assert decide(client, case_id, NAME, "accept", state, candidate_id=cand).status_code == 422
    assert decide(client, case_id, NAME, "accept", state, candidate_id=cand, reason="  ").status_code == 422
    response = decide(client, case_id, NAME, "accept", state, candidate_id=cand,
                      reason="the informant spelled it this way")
    assert response.status_code == 201
    assert decisions_of(db, case_id, NAME)[0].reason == "the informant spelled it this way"


@pytest.mark.parametrize("columns, field_id", [
    ({"complainant_name": "  asha   VERMA "}, NAME),                   # same after case and spacing
    ({"complainant_phone": "98765 43210"}, PHONE),                     # same number once normalised
    ({}, NAME),                                                        # no registration value
])
def test_accepting_an_ai_value_equal_to_the_registration_value_needs_no_reason(db, client, columns, field_id):
    case_id = make_case(db, FULL, **columns)
    state = state_of(client, case_id)
    body = {"phone_owner_confirmed": True} if field_id == PHONE else {}
    response = decide(client, case_id, field_id, "accept", state,
                      candidate_id=candidate(state, field_id)["candidate_id"], **body)
    assert response.status_code == 201, response.text


# ===================================================================== decisions 3 and 4: accused, roles

def test_an_accused_role_makes_accused_details_required(db, client):
    case_id = make_case(db, FULL)
    assert ACCUSED not in state_of(client, case_id)["required_field_ids"]
    person = add_person(client, case_id, "Raju", "WITNESS")
    assert ACCUSED not in state_of(client, case_id)["required_field_ids"]

    assert client.post(f"/api/people/{case_id}/{person}/roles", json={"role": "ACCUSED"}).status_code == 201
    state = state_of(client, case_id)
    assert ACCUSED in state["required_field_ids"] and field_of(state, ACCUSED)["required"]
    assert "accused_details_undecided" in state["approval"]["blocked_by"]
    assert ACCUSED in {u["field_id"] for u in state["approval"]["undecided"]}

    assert client.delete(f"/api/people/{case_id}/{person}/roles/ACCUSED").status_code == 200
    state = state_of(client, case_id)
    assert ACCUSED not in state["required_field_ids"]
    assert "accused_details_undecided" not in state["approval"]["blocked_by"]


def test_accused_details_accepts_all_accused_names_and_notices_role_changes(db, client):
    case_id = make_case(db, FULL)
    add_person(client, case_id, "Raju", "ACCUSED")
    add_person(client, case_id, "Mohan", "SUSPECT")
    response = decide(client, case_id, ACCUSED, "accept", source="officer")
    assert response.status_code == 201, response.text
    assert sorted(decisions_of(db, case_id, ACCUSED)[0].value) == ["Mohan", "Raju"]
    assert field_of(state_of(client, case_id), ACCUSED)["decision"]["validity"] == "current"

    add_person(client, case_id, "Sohan", "ACCUSED")
    decision = field_of(state_of(client, case_id), ACCUSED)["decision"]
    assert (decision["validity"], decision["review_reason"]) == ("needs_review", "officer_value_changed")


def test_role_changes_are_made_by_the_signed_in_officer_and_audited(db, client, test_officer_id):
    case_id = make_case(db, FULL)
    person = add_person(client, case_id, SECRET_NAME, "ACCUSED")
    assert client.delete(f"/api/people/{case_id}/{person}/roles/ACCUSED").status_code == 200
    client.post(f"/api/people/{case_id}/{person}/roles", json={"role": "WITNESS"})
    client.post(f"/api/people/{case_id}/{person}/roles", json={"role": "OTHER"})
    assert client.delete(f"/api/people/{case_id}/{person}").status_code == 200

    events = [(e.action, e.details["role"]) for e in audits_of(db, case_id)]
    assert events[:4] == [("person.role_assigned", "ACCUSED"), ("person.role_removed", "ACCUSED"),
                          ("person.role_assigned", "WITNESS"), ("person.role_assigned", "OTHER")]
    # Deleting the person removes (and audits) each role it held
    assert sorted(events[4:]) == [("person.role_removed", "OTHER"), ("person.role_removed", "WITNESS")]
    for event in audits_of(db, case_id):
        assert event.officer_id == test_officer_id and event.case_id == case_id and event.field_id is None
        assert set(event.details) == {"person_id", "role"} and event.details["person_id"] == person
    dumped = json.dumps([[str(v) for v in row] for row in db.execute(
        text("SELECT * FROM audit_events WHERE case_id = :c"), {"c": case_id.hex})])
    assert "Secretname" not in dumped and "Rajesh" not in dumped


def test_a_role_change_and_its_audit_event_roll_back_together(db, client, monkeypatch):
    from routes import people as people_routes
    case_id = make_case(db, FULL)
    person = add_person(client, case_id, "Raju")
    real = people_routes.audit.record

    def record_then_fail(*args, **kwargs):
        real(*args, **kwargs)            # the event is flushed in the transaction ...
        raise RuntimeError("synthetic failure after the audit flush")
    monkeypatch.setattr(people_routes.audit, "record", record_then_fail)

    response = client.post(f"/api/people/{case_id}/{person}/roles", json={"role": "ACCUSED"})
    assert response.status_code == 500 and "synthetic" not in response.text
    db.expire_all()
    assert db.query(CasePersonRole).filter(CasePersonRole.person_id == uuid.UUID(person)).count() == 0
    assert audits_of(db, case_id) == []   # ... and rolled back with the role


def test_role_routes_require_a_signed_in_officer(db, anon_client, client):
    case_id = make_case(db, FULL)
    person = add_person(client, case_id, "Raju", "ACCUSED")
    assert anon_client.post(f"/api/people/{case_id}/{person}/roles", json={"role": "WITNESS"}).status_code == 401
    assert anon_client.delete(f"/api/people/{case_id}/{person}/roles/ACCUSED").status_code == 401
    assert anon_client.delete(f"/api/people/{case_id}/{person}").status_code == 401
    assert [e.action for e in audits_of(db, case_id)] == ["person.role_assigned"]


# ===================================================================== readiness and hash preview

def test_readiness_when_every_required_field_is_decided(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    result = preview(client, case_id)
    assert result["ready"] is True and result["blocked_by"] == [] and result["undecided"] == []
    assert result["needs_review"] == [] and len(result["content_sha256"]) == 64
    assert result["catalogue_version"] == field_review.CATALOGUE_VERSION
    assert result["extractor_version"] == "c10-v1" and result["transcript_version"] == 1
    assert {d["field_id"] for d in result["decisions"]} >= set(result["required_field_ids"])
    assert all(d["validity"] == "current" for d in result["decisions"])
    # The field review state shows the same hash
    assert state_of(client, case_id)["approval"]["content_sha256"] == result["content_sha256"]
    assert snapshot_rows(db, case_id) == []      # previewing stores nothing


def test_blocked_by_missing_decisions(db, client):
    case_id = make_case(db, FULL)
    result = preview(client, case_id)
    assert result["ready"] is False and result["blocked_by"] == ["undecided_fields"]
    assert approve(client, case_id).status_code == 422


def test_blocked_by_needs_review_after_a_correction(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    correct(db, case_id, "Hello. " + FULL)
    client.post(f"/api/fields/{case_id}/reextract")
    result = preview(client, case_id)
    assert "needs_review" in result["blocked_by"]
    assert {n["review_reason"] for n in result["needs_review"]} == {"transcript_changed"}
    response = approve(client, case_id)
    assert response.status_code == 422
    assert "needs_review" in response.json()["detail"]["blocked_by"]


def test_blocked_by_stale_extraction(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    sha = preview(client, case_id)["content_sha256"]
    correct(db, case_id, FULL + " That is all.")
    result = preview(client, case_id)
    assert result["state"] == "stale" and "stale" in result["blocked_by"]
    assert result["content_sha256"] is None
    assert approve(client, case_id, sha).status_code == 409
    assert snapshot_rows(db, case_id) == [] and case_status(db, case_id) != CaseStatusEnum.APPROVED


def test_blocked_by_a_changed_officer_value(db, client):
    case_id = make_case(db, FULL, district="Synthetic District")
    decide_all(client, case_id)
    assert decisions_of(db, case_id, DISTRICT)[0].action == "accept"
    client.patch(f"/api/review/case/{case_id}", json={"district": "Other District"})
    result = preview(client, case_id)
    assert result["blocked_by"] == ["needs_review"]
    assert result["needs_review"][0]["review_reason"] == "officer_value_changed"
    assert approve(client, case_id).status_code == 422


def test_blocked_by_missing_accused_details(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    add_person(client, case_id, "Raju", "ACCUSED")
    result = preview(client, case_id)
    assert result["blocked_by"] == ["accused_details_undecided"] and result["accused_assigned"]
    assert approve(client, case_id).status_code == 422
    decide(client, case_id, ACCUSED, "accept", source="officer")
    assert preview(client, case_id)["ready"] is True


def test_the_hash_is_deterministic_and_follows_every_relevant_change(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    first = preview(client, case_id)["content_sha256"]
    assert preview(client, case_id)["content_sha256"] == first

    seen = {first}

    def changed():
        sha = preview(client, case_id)["content_sha256"]
        assert sha not in seen
        seen.add(sha)

    decide(client, case_id, OCCUPATION, "manual", value="Teacher")                    # an optional field
    changed()
    decide(client, case_id, OCCUPATION, "edit", value="Retired teacher", reason="corrected")
    changed()
    person = add_person(client, case_id, "Raju")                                       # a person
    changed()
    client.post(f"/api/people/{case_id}/{person}/roles", json={"role": "WITNESS"})     # a role
    changed()
    client.put(f"/api/people/{case_id}/{person}", json={"name": "Raju Kumar"})         # a person's name
    changed()


def test_a_hash_that_no_longer_matches_is_refused(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    reviewed = preview(client, case_id)["content_sha256"]
    add_person(client, case_id, "Raju", "WITNESS")                 # changed after the review
    response = approve(client, case_id, reviewed)
    assert response.status_code == 409
    for bad in ("0" * 64, "not-a-hash", "A" * 64):
        assert approve(client, case_id, bad).status_code in (409, 422)
    assert snapshot_rows(db, case_id) == [] and case_status(db, case_id) != CaseStatusEnum.APPROVED
    # One approval.refused per hash that did not match (the reviewed one and "0" * 64);
    # none for the two malformed hashes, and never approval.approved
    events = [e for e in audits_of(db, case_id) if e.action.startswith("approval.")]
    assert [(e.action, e.details["refusal_kind"]) for e in events] == [
        ("approval.refused", "hash_mismatch"), ("approval.refused", "hash_mismatch")]


# ===================================================================== successful approval and snapshot

def test_a_successful_approval_stores_snapshot_status_and_audit_together(db, client, test_officer_id):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    reviewed = preview(client, case_id)["content_sha256"]

    response = approve(client, case_id, reviewed)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["content_sha256"] == reviewed and body["approved_by"]["id"] == str(test_officer_id)

    [snapshot] = snapshot_rows(db, case_id)
    assert hashlib.sha256(snapshot.payload.encode("utf-8")).hexdigest() == snapshot.content_sha256 == reviewed
    assert field_review.snapshot_canonical_json(json.loads(snapshot.payload)) == snapshot.payload
    assert snapshot.approved_by_officer_id == test_officer_id
    assert snapshot.catalogue_version == field_review.CATALOGUE_VERSION
    assert snapshot.extractor_version == "c10-v1"
    assert snapshot.source_transcript_id == get_current_transcript(db, case_id).id
    assert case_status(db, case_id) == CaseStatusEnum.APPROVED
    [event] = [e for e in audits_of(db, case_id) if e.action == "approval.approved"]
    assert event.officer_id == test_officer_id
    assert event.details == {"content_sha256": reviewed, "transcript_version": 1, "extractor_version": "c10-v1"}

    state = state_of(client, case_id)
    assert state["approved"] and state["locked"] and state["snapshot"]["content_sha256"] == reviewed
    assert state["approval"]["content_sha256"] is None


def test_the_snapshot_holds_only_human_decisions(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    # The officer rejects the AI's place: it must not appear as a value
    decide(client, case_id, PLACE, "not_stated", state, reason="the market is where the phone was found")
    decide_all(client, case_id)
    approve(client, case_id)
    payload = json.loads(snapshot_rows(db, case_id)[0].payload)

    assert len(payload["fields"]) == 51
    assert [f["field_id"] for f in payload["fields"]] == [s.field_id for s in field_review.FIELD_CATALOGUE]
    place = snapshot_field(payload, PLACE)
    assert (place["status"], place["value"], place["evidence"]) == ("not_stated", None, None)
    assert "Lakeview" not in json.dumps([f["value"] for f in payload["fields"]])
    current = {r.field_id: r for r in decisions_of(db, case_id)}
    for field in payload["fields"]:
        if field["status"] in ("decided", "not_stated"):
            row = current[field["field_id"]]
            assert field["decision"]["id"] == str(row.id) and field["value"] == row.value
        else:
            assert field["status"] == "undecided" and field["value"] is None and field["decision"] is None
    name = snapshot_field(payload, NAME)
    assert name["decision"]["value_source"] == "ai_candidate_accepted_by_officer"
    assert snapshot_field(payload, STATION)["decision"]["value_source"] == "officer_entry"
    assert snapshot_field(payload, OCCUPATION)["status"] == "undecided"


def test_the_snapshot_records_decision_ids_revisions_and_history(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    decide(client, case_id, NAME, "accept", state, candidate_id=candidate(state, NAME)["candidate_id"])
    decide(client, case_id, NAME, "edit", value="Asha R. Verma", reason="spelling checked")
    decide_all(client, case_id)
    approve(client, case_id)
    name = snapshot_field(json.loads(snapshot_rows(db, case_id)[0].payload), NAME)
    rows = decisions_of(db, case_id, NAME)
    assert name["history"] == [{"id": str(r.id), "revision": r.revision, "action": r.action} for r in rows]
    assert (name["decision"]["id"], name["decision"]["revision"], name["decision"]["action"]) == (
        str(rows[-1].id), 2, "edit")
    assert name["decision"]["decided_by_officer_id"] == str(rows[-1].decided_by_officer_id)
    assert (name["value"], name["decision"]["reason"]) == ("Asha R. Verma", "spelling checked")


def test_the_snapshot_includes_people_and_roles_as_stored(db, client):
    case_id = make_case(db, FULL)
    raju = add_person(client, case_id, "Raju", "ACCUSED", "WITNESS")
    add_person(client, case_id, "Mohan")
    decide_all(client, case_id)
    approve(client, case_id)
    payload = json.loads(snapshot_rows(db, case_id)[0].payload)

    db.expire_all()
    people = db.query(CasePerson).filter(CasePerson.case_id == case_id).all()
    assert [p["id"] for p in payload["people"]] == sorted(str(p.id) for p in people)
    stored = {str(p.id): p for p in people}
    for person in payload["people"]:
        row = stored[person["id"]]
        assert (person["name"], person["origin"]) == (row.name, row.origin)
        assert {(r["id"], r["role"], r["person_id"]) for r in person["roles"]} == {
            (str(r.id), r.role, str(row.id)) for r in row.roles}
    assert [r["role"] for r in next(p for p in payload["people"] if p["id"] == raju)["roles"]] == [
        "ACCUSED", "WITNESS"]
    assert sorted(snapshot_field(payload, ACCUSED)["value"]) == ["Raju"]


def test_snapshot_evidence_is_reproducible_with_word_times(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    approve(client, case_id)
    payload = json.loads(snapshot_rows(db, case_id)[0].payload)
    current = get_current_transcript(db, case_id)
    assert payload["transcript"] == {
        "id": str(current.id), "version_number": 1, "origin": str(current.origin),
        "text_sha256": hashlib.sha256(current.text.encode("utf-8")).hexdigest(),
        "text_length": len(current.text)}
    for field in payload["fields"]:
        evidence = field["evidence"]
        if evidence:
            assert evidence["quote"] == current.text[evidence["start"]:evidence["end"]]
            assert evidence["transcript_id"] == str(current.id) and evidence["transcript_version"] == 1
    # "My name is Asha Verma." -> words 4 and 5 of the fake recording
    assert snapshot_field(payload, NAME)["evidence"]["audio_time"] == {
        "start": round(3 * WORD_SECONDS, 3), "end": round(5 * WORD_SECONDS, 3), "precision": "word"}


def test_audio_times_are_null_without_timestamps(db, client):
    case = Case(language=LanguageEnum("en"))
    db.add(case)
    db.flush()
    db.add(Transcript(case_id=case.id, version_number=1, origin=TranscriptOrigin.LEGACY_UNVERSIONED, text=FULL))
    db.commit()
    store_extraction(db, case.id, get_current_transcript(db, case.id).id, extract(FULL), now())
    decide_all(client, case.id)
    assert approve(client, case.id).status_code == 201
    payload = json.loads(snapshot_rows(db, case.id)[0].payload)
    evidence = snapshot_field(payload, NAME)["evidence"]
    assert evidence["audio_time"] is None and (evidence["start"], evidence["end"]) == (11, 21)


def test_the_snapshot_is_immutable(db, client):
    case_id = approved_case(db, client)
    [snapshot] = snapshot_rows(db, case_id)
    for statement in (f"UPDATE fir_snapshots SET payload = '{{}}' WHERE id = '{snapshot.id.hex}'",
                      f"DELETE FROM fir_snapshots WHERE id = '{snapshot.id.hex}'"):
        with pytest.raises(IntegrityError):
            db.execute(text(statement))
            db.flush()
        db.rollback()
    snapshot = db.get(FIRSnapshot, snapshot.id)
    snapshot.content_sha256 = "0" * 64
    with pytest.raises(ImmutableRecordError):
        db.flush()
    db.rollback()
    assert snapshot_rows(db, case_id)[0].content_sha256 != "0" * 64


def test_get_snapshot_returns_the_stored_payload_after_checking_its_hash(db, client, monkeypatch):
    unapproved = make_case(db, FULL)
    assert client.get(f"/api/fields/{unapproved}/snapshot").status_code == 404
    assert client.get(f"/api/fields/{uuid.uuid4()}/snapshot").status_code == 404

    case_id = approved_case(db, client)
    [snapshot] = snapshot_rows(db, case_id)
    response = client.get(f"/api/fields/{case_id}/snapshot")
    assert response.status_code == 200
    body = response.json()
    assert body["content_sha256"] == snapshot.content_sha256
    assert body["payload"] == json.loads(snapshot.payload)
    # Stored, not rebuilt: later data cannot appear in it
    assert body["payload"]["people"] == []

    # A payload that no longer matches its hash is never returned
    monkeypatch.setattr(field_review, "sha256_text", lambda value: "0" * 64)
    response = client.get(f"/api/fields/{case_id}/snapshot")
    assert response.status_code == 500
    assert response.json() == {"detail": field_review.SNAPSHOT_INTEGRITY_MESSAGE}


# ===================================================================== locking after approval

def test_an_approved_case_cannot_be_approved_again(db, client):
    case_id = approved_case(db, client)
    sha = snapshot_rows(db, case_id)[0].content_sha256
    assert approve(client, case_id, sha).status_code == 400
    assert len(snapshot_rows(db, case_id)) == 1
    assert len([e for e in audits_of(db, case_id) if e.action == "approval.approved"]) == 1


def test_nothing_the_snapshot_rests_on_can_change_after_approval(db, client):
    case_id = make_case(db, FULL, district="Synthetic District")
    person = add_person(client, case_id, "Raju", "WITNESS")
    decide_all(client, case_id)
    assert approve(client, case_id).status_code == 201
    state = state_of(client, case_id)
    attempts = [
        ("post", f"/api/fields/{case_id}/decisions",
         {"field_id": OCCUPATION, "action": "manual", "value": "Teacher",
          "source_transcript_id": state["transcript_id"], "expected_revision": None}),
        ("post", f"/api/fields/{case_id}/reextract", None),
        ("post", f"/api/people/{case_id}/{person}/roles", {"role": "ACCUSED"}),
        ("delete", f"/api/people/{case_id}/{person}/roles/WITNESS", None),
        ("post", f"/api/people/{case_id}", {"name": "Mohan"}),
        ("put", f"/api/people/{case_id}/{person}", {"name": "Raju Kumar"}),
        ("delete", f"/api/people/{case_id}/{person}", None),
        ("post", f"/api/upload/transcript/{case_id}/revisions",
         {"base_version": 1, "reason": "synthetic correction", "text": "Changed."}),
        ("patch", f"/api/review/case/{case_id}", {"district": "Other District"}),
    ]
    for method, path, body in attempts:
        response = client.request(method.upper(), path, json=body) if body is not None else \
            client.request(method.upper(), path)
        assert response.status_code == 400, (method, path, response.status_code, response.text)
    db.expire_all()
    assert db.get(Case, case_id).district == "Synthetic District"
    assert db.query(Transcript).filter(Transcript.case_id == case_id).count() == 1
    assert db.query(CasePerson).filter(CasePerson.case_id == case_id).count() == 1
    assert [a.action for a in audits_of(db, case_id)][-1] == "approval.approved"


def test_a_registration_change_racing_an_approval_is_refused(db, client, monkeypatch, test_officer_id):
    """The registration route checks approval again inside its write transaction."""
    from database import SessionLocal
    from models.models import Officer
    from routes import review as review_routes
    case_id = make_case(db, FULL, district="Synthetic District")
    decide_all(client, case_id)
    real = review_routes.ensure_not_approved

    def approve_meanwhile(session, case_uuid):
        real(session, case_uuid)                        # passes: not approved yet ...
        with SessionLocal() as other:                   # ... then another request approves
            sha = field_review.approval_preview(other, case_id)["content_sha256"]
            field_review.approve(other, other.get(Officer, test_officer_id), case_id, sha)
    monkeypatch.setattr(review_routes, "ensure_not_approved", approve_meanwhile)
    response = client.patch(f"/api/review/case/{case_id}", json={"district": "Other District"})
    assert response.status_code == 400
    db.expire_all()
    assert db.get(Case, case_id).district == "Synthetic District"


# ===================================================================== transaction integrity

def test_a_failed_approval_leaves_nothing_behind(db, client, monkeypatch):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    status_before = case_status(db, case_id)
    real = field_review.audit.record

    def record_then_fail(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("synthetic failure after the approval audit flush")
    monkeypatch.setattr(field_review.audit, "record", record_then_fail)
    response = approve(client, case_id)
    assert response.status_code == 500 and "synthetic" not in response.text

    assert snapshot_rows(db, case_id) == [] and case_status(db, case_id) == status_before
    assert not [e for e in audits_of(db, case_id) if e.action.startswith("approval.")]
    monkeypatch.undo()
    assert approve(client, case_id).status_code == 201        # nothing partial was left


@pytest.mark.parametrize("change", ["person", "correction", "decision"])
def test_a_change_committed_during_approval_is_refused(db, client, monkeypatch, change):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    reviewed = preview(client, case_id)["content_sha256"]
    real = field_review._ready_payload
    calls = []

    def change_meanwhile(session, ctx, **kwargs):
        result = real(session, ctx, **kwargs)
        if not calls:                                    # after the first check, before the write
            from database import SessionLocal
            with SessionLocal() as other:
                if change == "person":
                    other.add(CasePerson(case_id=case_id, name="Late Person", origin="OFFICER_ADDED"))
                    other.commit()
                elif change == "correction":
                    correct(other, case_id, "Hello. " + FULL)
                else:
                    current = get_current_transcript(other, case_id)
                    other.add(FieldDecision(
                        case_id=case_id, field_id=OCCUPATION, revision=1, action="manual",
                        value="Teacher", evidence=None, source_transcript_id=current.id,
                        extractor_version="c10-v1", ai_field={"candidates": []},
                        decided_by_officer_id=ctx.history[NAME][0].decided_by_officer_id))
                    other.commit()
        calls.append(1)
        return result
    monkeypatch.setattr(field_review, "_ready_payload", change_meanwhile)

    response = approve(client, case_id, reviewed)
    assert response.status_code == 409, response.text
    assert snapshot_rows(db, case_id) == [] and case_status(db, case_id) != CaseStatusEnum.APPROVED
    # Detected by the rebuild inside the write transaction: exactly one refusal
    events = [e for e in audits_of(db, case_id) if e.action.startswith("approval.")]
    assert [(e.action, e.details["refusal_kind"]) for e in events] == [("approval.refused", "hash_mismatch")]


def test_an_unexpected_integrity_error_in_approval_is_a_generic_500(db, client, monkeypatch):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)

    def broken(*args, **kwargs):
        raise IntegrityError("INSERT ... Asha Verma", {"secret": "9876543210"}, Exception("synthetic"))
    monkeypatch.setattr(field_review.audit, "record", broken)
    response = approve(client, case_id)
    assert response.status_code == 500
    assert response.json() == {"detail": "Approval failed due to an internal error."}
    assert snapshot_rows(db, case_id) == [] and case_status(db, case_id) != CaseStatusEnum.APPROVED


def test_an_unexpected_integrity_error_in_a_decision_is_not_a_revision_conflict(db, client, monkeypatch):
    case_id = make_case(db, FULL)

    def broken(*args, **kwargs):
        raise IntegrityError("INSERT ... Asha Verma", {"secret": "9876543210"}, Exception("synthetic"))
    monkeypatch.setattr(field_review.audit, "record", broken)
    response = decide(client, case_id, DISTRICT, "manual", value="Synthetic District")
    assert response.status_code == 500
    assert response.json() == {"detail": "Field decision failed due to an internal error."}
    assert decisions_of(db, case_id) == [] and audits_of(db, case_id) == []


def test_approval_routes_require_a_signed_in_officer(db, client, anon_client):
    case_id = approved_case(db, client)
    assert anon_client.get(f"/api/fields/{case_id}/approval").status_code == 401
    assert anon_client.get(f"/api/fields/{case_id}/snapshot").status_code == 401
    assert anon_client.post(f"/api/fields/{case_id}/approve",
                            json={"content_sha256": "0" * 64}).status_code == 401


# ===================================================================== Stage 2 regressions

def test_a_refusal_after_the_audit_flush_rolls_back_decision_and_event(db, client, monkeypatch):
    case_id = make_case(db, FULL)
    real = field_review.audit.record

    def record_then_fail(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("synthetic failure after the decision audit flush")
    monkeypatch.setattr(field_review.audit, "record", record_then_fail)
    assert decide(client, case_id, DISTRICT, "manual", value="Synthetic District").status_code == 500
    assert decisions_of(db, case_id) == [] and audits_of(db, case_id) == []


def test_a_concurrent_decision_on_the_same_field_is_a_revision_conflict(db, client, test_officer_id,
                                                                       monkeypatch):
    case_id = make_case(db, FULL)
    real = field_review._decide

    def decided_meanwhile(*args, **kwargs):
        result = real(*args, **kwargs)
        from database import SessionLocal
        with SessionLocal() as other:
            current = get_current_transcript(other, case_id)
            other.add(FieldDecision(
                case_id=case_id, field_id=DISTRICT, revision=1, action="manual", value="Other District",
                evidence=None, source_transcript_id=current.id, extractor_version="c10-v1",
                ai_field={"candidates": []}, decided_by_officer_id=test_officer_id))
            other.commit()
        return result
    monkeypatch.setattr(field_review, "_decide", decided_meanwhile)

    response = decide(client, case_id, DISTRICT, "manual", value="Synthetic District")
    assert response.status_code == 409
    assert [(r.revision, r.value) for r in decisions_of(db, case_id)] == [(1, "Other District")]
    assert audits_of(db, case_id) == []


def test_reconfirm_evidence_touching_an_aadhaar_number_is_refused(db, client):
    case_id = make_case(db, AADHAAR_TEXT)
    state = state_of(client, case_id)
    decide(client, case_id, NAME, "accept", state, candidate_id=candidate(state, NAME)["candidate_id"])
    correct(db, case_id, "Hello. " + AADHAAR_TEXT)
    client.post(f"/api/fields/{case_id}/reextract")
    current = get_current_transcript(db, case_id)
    number = current.text.index("2345")
    response = decide(client, case_id, NAME, "reconfirm",
                      evidence={"start": number - 3, "end": number + 4,
                                "quote": current.text[number - 3:number + 4]})
    assert response.status_code == 422 and "6789" not in response.text
    start = current.text.index("Asha Verma")
    assert decide(client, case_id, NAME, "reconfirm",
                  evidence={"start": start, "end": start + 10, "quote": "Asha Verma"}).status_code == 201


def test_a_reworded_transcript_is_decided_again_by_edit(db, client):
    case_id = make_case(db, FULL)
    state = state_of(client, case_id)
    decide(client, case_id, TIME, "accept", state, candidate_id=candidate(state, TIME)["candidate_id"])
    correct(db, case_id, FULL.replace("9:30 PM", "21:30"))
    client.post(f"/api/fields/{case_id}/reextract")
    current = get_current_transcript(db, case_id)
    start = current.text.index("21:30")
    fresh = {"start": start, "end": start + 5, "quote": "21:30"}
    assert decide(client, case_id, TIME, "reconfirm", evidence=fresh).status_code == 422
    response = decide(client, case_id, TIME, "edit", value="21:30", evidence=fresh,
                      reason="the corrected transcript gives the time as 21:30")
    assert response.status_code == 201, response.text
    rows = decisions_of(db, case_id, TIME)
    assert [(r.action, r.value, r.evidence["quote"]) for r in rows] == [
        ("accept", "21:30", "9:30 PM"), ("edit", "21:30", "21:30")]
    assert field_of(state_of(client, case_id), TIME)["decision"]["validity"] == "current"


def test_duplicate_ai_values_with_different_evidence(db, client):
    case_id = make_case(db, "My name is Asha Verma. Yes, my name is Asha Verma.")
    state = state_of(client, case_id)
    name = field_of(state, NAME)
    assert name["status"] == "extracted" and len(name["candidates"]) == 2
    first, second = name["candidates"]
    assert first["candidate_id"] != second["candidate_id"]
    assert decide(client, case_id, NAME, "choose", state, candidate_id=second["candidate_id"],
                  reason="x").status_code == 422               # one value: nothing to choose between
    assert decide(client, case_id, NAME, "accept", state, candidate_id=second["candidate_id"]).status_code == 201
    [row] = decisions_of(db, case_id, NAME)
    assert row.evidence == {"start": second["evidence"]["start"], "end": second["evidence"]["end"],
                            "quote": "Asha Verma"}
