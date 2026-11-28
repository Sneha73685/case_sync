"""
C12 Stage 3 remediation: exact snapshot evidence (no NFC rewriting of
quotes) and its verification on retrieval; removed officer values on
fields that are not required; approval.refused audit events; the
SUSPECT-only accused-details requirement.

Runs on the temporary test database (conftest), never the application
database. All data is synthetic.
"""

import hashlib
import json
import unicodedata
import uuid

import pytest

from models.models import (
    AuditEvent, Case, CaseStatusEnum, FieldDecision, FIRSnapshot, ProcessingStatus,
)
from services import field_review
from services.field_review import SnapshotIntegrityError, build_snapshot_payload, load_context
from services.transcript_versions import get_current_transcript
from test_field_approval import (
    ACCUSED, OCCUPATION, add_person, approve, approved_case, case_status, decide_all, preview,
    snapshot_field, snapshot_rows,
)
from test_fields_api import (
    DISTRICT, FULL, HOME, NAME, audits_of, correct, decide, decisions_of, field_of, make_case,
    state_of,
)

FIR_CONTENTS = "IIF1.12.FIR_CONTENTS"
SENTINEL_REASON = "SENTINEL-REFUSAL-REASON-9d2e"
# U+0958 (DEVANAGARI LETTER QA) is excluded from composition: NFC turns it
# into U+0915 U+093C, so a quote holding it changes under NFC.
QA = "क़"
NON_NFC = FULL + " I live in " + QA + "asba Road."


def refusals(db, case_id):
    return [e for e in audits_of(db, case_id) if e.action == "approval.refused"]


def approvals(db, case_id):
    return [e for e in audits_of(db, case_id) if e.action == "approval.approved"]


# ===================================================================== 1. exact evidence

def test_a_non_nfc_evidence_quote_is_stored_exactly(db, client):
    case_id = make_case(db, FULL)
    correct(db, case_id, NON_NFC)                       # stored as typed: not normalised
    assert client.post(f"/api/fields/{case_id}/reextract").status_code == 200
    current = get_current_transcript(db, case_id)
    assert QA in current.text and unicodedata.normalize("NFC", current.text) != current.text

    start = current.text.index(QA)
    end = start + len(QA + "asba Road")
    quote = current.text[start:end]
    response = decide(client, case_id, HOME, "manual", value=QA + "asba Road",
                      evidence={"start": start, "end": end, "quote": quote})
    assert response.status_code == 201, response.text
    decide_all(client, case_id)
    reviewed = preview(client, case_id)["content_sha256"]
    assert preview(client, case_id)["content_sha256"] == reviewed          # deterministic
    assert approve(client, case_id, reviewed).status_code == 201

    [snapshot] = snapshot_rows(db, case_id)
    assert snapshot.content_sha256 == reviewed
    evidence = snapshot_field(json.loads(snapshot.payload), HOME)["evidence"]
    assert evidence["quote"] == current.text[evidence["start"]:evidence["end"]] == quote
    assert [ord(c) for c in evidence["quote"]][0] == 0x0958                  # original code point kept
    assert unicodedata.normalize("NFC", evidence["quote"]) != evidence["quote"]
    assert QA in snapshot.payload                                           # in the stored text itself
    # The same payload serialises to the same text and hash
    assert field_review.snapshot_canonical_json(json.loads(snapshot.payload)) == snapshot.payload
    assert client.get(f"/api/fields/{case_id}/snapshot").status_code == 200


def test_only_evidence_quotes_escape_nfc():
    decomposed = "é"                               # NFC: U+00E9
    payload = {"fields": [{"evidence": {"quote": decomposed}, "label": decomposed}],
               "people": [{"name": decomposed, "quote": decomposed}], "quote": decomposed}
    canonical = json.loads(field_review.snapshot_canonical_json(payload))
    assert canonical["fields"][0]["evidence"]["quote"] == decomposed            # exact
    assert canonical["fields"][0]["label"] == "é"                          # still NFC
    assert canonical["people"][0] == {"name": "é", "quote": "é"}      # other paths NFC
    assert canonical["quote"] == "é"


def test_building_a_snapshot_refuses_evidence_that_is_not_the_transcript_text(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    ctx = load_context(db, case_id)
    decision = ctx.history[NAME][-1]
    db.expunge(decision)                                # changed in memory only, never stored
    decision.evidence = {**decision.evidence, "quote": "Asha Varma"}
    with pytest.raises(SnapshotIntegrityError):
        build_snapshot_payload(db, ctx)
    db.rollback()


def _store_snapshot_of(db, case_id, officer_id, tamper):
    """A snapshot written directly (as approval would) from a payload changed by ``tamper``."""
    ctx = load_context(db, case_id)
    payload = build_snapshot_payload(db, ctx)
    tamper(payload)
    text = field_review.snapshot_canonical_json(payload)
    db.add(FIRSnapshot(case_id=case_id, payload=text,
                       content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                       source_transcript_id=ctx.transcript.id, extractor_version=ctx.extractor_version,
                       catalogue_version=field_review.CATALOGUE_VERSION, approved_by_officer_id=officer_id))
    db.commit()


def _shift_name_evidence(payload):
    evidence = snapshot_field(payload, NAME)["evidence"]
    evidence["start"] += 1
    evidence["end"] += 1                                # the quote no longer matches its offsets


def _change_name_quote(payload):
    snapshot_field(payload, NAME)["evidence"]["quote"] = "Asha Varma"


def _change_transcript_hash(payload):
    payload["transcript"]["text_sha256"] = "0" * 64


def _out_of_bounds(payload):
    evidence = snapshot_field(payload, NAME)["evidence"]
    evidence["start"], evidence["end"] = 10_000, 10_010


@pytest.mark.parametrize("tamper", [_shift_name_evidence, _change_name_quote, _change_transcript_hash,
                                    _out_of_bounds])
def test_retrieval_refuses_evidence_that_does_not_match_its_transcript(db, client, test_officer_id, tamper):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    # The hash and canonical form of this payload are valid: only the evidence check can catch it
    _store_snapshot_of(db, case_id, test_officer_id, tamper)
    response = client.get(f"/api/fields/{case_id}/snapshot")
    assert response.status_code == 500
    assert response.json() == {"detail": field_review.SNAPSHOT_INTEGRITY_MESSAGE}
    assert "Asha" not in response.text and "Verma" not in response.text


def test_retrieval_accepts_an_untampered_directly_stored_snapshot(db, client, test_officer_id):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    _store_snapshot_of(db, case_id, test_officer_id, lambda payload: None)
    assert client.get(f"/api/fields/{case_id}/snapshot").status_code == 200


# ===================================================================== 2. removed optional officer values

def test_a_removed_officer_value_on_an_optional_field_does_not_block(db, client):
    case_id = make_case(db, FULL, incident_description="Officer's synthetic account.")
    assert decide(client, case_id, FIR_CONTENTS, "accept", source="officer").status_code == 201
    decide_all(client, case_id)
    client.patch(f"/api/review/case/{case_id}", json={"incident_description": None})

    result = preview(client, case_id)
    [entry] = result["needs_review"]
    assert (entry["field_id"], entry["review_reason"], entry["blocks_approval"]) == (
        FIR_CONTENTS, "officer_value_removed", False)
    assert FIR_CONTENTS not in result["required_field_ids"]
    assert result["ready"] is True and result["blocked_by"] == []

    assert approve(client, case_id, result["content_sha256"]).status_code == 201
    field = snapshot_field(json.loads(snapshot_rows(db, case_id)[0].payload), FIR_CONTENTS)
    assert (field["status"], field["value"], field["decision"], field["evidence"]) == (
        "undecided", None, None, None)
    [row] = decisions_of(db, case_id, FIR_CONTENTS)               # history kept, unchanged
    assert field["history"] == [{"id": str(row.id), "revision": 1, "action": "accept"}]
    assert row.value == "Officer's synthetic account."


def test_a_removed_officer_value_on_a_required_field_still_blocks(db, client):
    case_id = make_case(db, FULL, district="Synthetic District")
    decide_all(client, case_id)
    assert decisions_of(db, case_id, DISTRICT)[0].action == "accept"
    client.patch(f"/api/review/case/{case_id}", json={"district": None})
    result = preview(client, case_id)
    assert "needs_review" in result["blocked_by"]
    assert {(n["field_id"], n["blocks_approval"]) for n in result["needs_review"]} == {(DISTRICT, True)}
    assert approve(client, case_id, result["content_sha256"]).status_code == 422
    assert snapshot_rows(db, case_id) == []


def test_other_review_reasons_on_optional_fields_still_block(db, client):
    # A changed (not removed) officer value
    case_id = make_case(db, FULL, incident_description="Officer's synthetic account.")
    decide(client, case_id, FIR_CONTENTS, "accept", source="officer")
    decide_all(client, case_id)
    client.patch(f"/api/review/case/{case_id}", json={"incident_description": "Another account."})
    result = preview(client, case_id)
    assert result["blocked_by"] == ["needs_review"] and result["needs_review"][0]["blocks_approval"]

    # Evidence from an older transcript version
    other = make_case(db, "I need help. I work as a teacher.")
    start = "I need help. I work as a teacher.".index("teacher")
    decide(client, other, OCCUPATION, "manual", value="Teacher",
           evidence={"start": start, "end": start + 7, "quote": "teacher"})
    decide_all(client, other)
    correct(db, other, "Hello. I need help. I work as a teacher.")
    client.post(f"/api/fields/{other}/reextract")
    result = preview(client, other)
    entry = next(n for n in result["needs_review"] if n["field_id"] == OCCUPATION)
    assert (entry["review_reason"], entry["blocks_approval"]) == ("transcript_changed", True)
    assert "needs_review" in result["blocked_by"]


def test_a_field_that_becomes_required_loses_the_exemption(db, client, monkeypatch):
    case_id = make_case(db, FULL, incident_description="Officer's synthetic account.")
    decide(client, case_id, FIR_CONTENTS, "accept", source="officer")
    decide_all(client, case_id)
    client.patch(f"/api/review/case/{case_id}", json={"incident_description": None})
    assert preview(client, case_id)["ready"] is True

    real = field_review.required_field_ids
    monkeypatch.setattr(field_review, "required_field_ids",
                        lambda fields, accused=False: real(fields, accused) + [FIR_CONTENTS])
    result = preview(client, case_id)
    assert result["ready"] is False and "needs_review" in result["blocked_by"]
    assert [n["blocks_approval"] for n in result["needs_review"]] == [True]
    assert approve(client, case_id).status_code == 422
    assert snapshot_rows(db, case_id) == []


# ===================================================================== 3. approval.refused

def _keys_and_secrets_ok(event):
    assert set(event.details) <= {"refusal_kind", "content_sha256", "undecided_field_ids",
                                  "transcript_version", "extractor_version"}
    dumped = json.dumps(event.details)
    for secret in (SENTINEL_REASON, "Asha", "9876543210", "Lakeview", "stolen"):
        assert secret not in dumped


def test_not_ready_is_refused_and_audited_once(db, client, test_officer_id):
    case_id = make_case(db, FULL)
    decide(client, case_id, NAME, "edit", value="Asha R. Verma", reason=SENTINEL_REASON)
    response = approve(client, case_id, "a" * 64)
    assert response.status_code == 422
    [event] = refusals(db, case_id)
    assert event.officer_id == test_officer_id and event.details["refusal_kind"] == "not_ready"
    assert event.details["content_sha256"] == "a" * 64
    assert set(event.details["undecided_field_ids"]) == {u["field_id"] for u in response.json()["detail"]["undecided"]}
    assert all(fid in field_review.CATALOGUE_BY_ID for fid in event.details["undecided_field_ids"])
    assert (event.details["transcript_version"], event.details["extractor_version"]) == (1, "c10-v1")
    _keys_and_secrets_ok(event)
    assert approvals(db, case_id) == [] and snapshot_rows(db, case_id) == []


def test_a_mismatched_hash_is_refused_and_audited_once(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    assert approve(client, case_id, "b" * 64).status_code == 409
    [event] = refusals(db, case_id)
    assert event.details["refusal_kind"] == "hash_mismatch" and "undecided_field_ids" not in event.details
    _keys_and_secrets_ok(event)
    assert approvals(db, case_id) == [] and case_status(db, case_id) != CaseStatusEnum.APPROVED


def test_unusable_extraction_is_refused_and_audited_once(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    correct(db, case_id, FULL + " More.")
    assert approve(client, case_id, "c" * 64).status_code == 409
    [event] = refusals(db, case_id)
    assert event.details["refusal_kind"] == "extraction_unusable"
    assert event.details["transcript_version"] == 2
    _keys_and_secrets_ok(event)


def test_errors_that_are_not_refusals_are_not_audited(db, client):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    # Malformed hash
    for bad in ("not-a-hash", "A" * 64, ""):
        assert approve(client, case_id, bad).status_code == 422
    assert refusals(db, case_id) == []
    # Unknown case
    unknown = uuid.uuid4()
    assert approve(client, unknown, "d" * 64).status_code == 404
    assert db.query(AuditEvent).filter(AuditEvent.case_id == unknown).count() == 0
    # Processing
    case = db.get(Case, case_id)
    case.processing_status = ProcessingStatus.TRANSCRIBING.value
    db.commit()
    assert approve(client, case_id, "d" * 64).status_code == 409
    assert refusals(db, case_id) == []
    case = db.get(Case, case_id)
    case.processing_status = ProcessingStatus.READY.value
    db.commit()
    # Already approved
    assert approve(client, case_id).status_code == 201
    assert approve(client, case_id, "d" * 64).status_code == 400
    assert refusals(db, case_id) == [] and len(approvals(db, case_id)) == 1


def test_an_internal_error_is_not_audited_as_a_refusal(db, client, monkeypatch):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic internal failure")
    monkeypatch.setattr(field_review, "build_snapshot_payload", broken)
    assert approve(client, case_id, "e" * 64).status_code == 500
    monkeypatch.undo()
    assert refusals(db, case_id) == [] and snapshot_rows(db, case_id) == []


def test_a_refusal_whose_audit_fails_is_answered_unchanged(db, client, monkeypatch):
    case_id = make_case(db, FULL)
    expected = approve(client, case_id, "f" * 64)       # audited normally
    assert expected.status_code == 422 and len(refusals(db, case_id)) == 1

    real = field_review.audit.record

    def refusal_audit_fails(db_, officer, action, *args, **kwargs):
        if action == "approval.refused":
            real(db_, officer, action, *args, **kwargs)    # flushed, then the write fails
            raise RuntimeError("synthetic audit failure")
        return real(db_, officer, action, *args, **kwargs)
    monkeypatch.setattr(field_review.audit, "record", refusal_audit_fails)
    response = approve(client, case_id, "f" * 64)
    assert (response.status_code, response.json()) == (expected.status_code, expected.json())
    assert len(refusals(db, case_id)) == 1                 # no partial second event
    assert snapshot_rows(db, case_id) == [] and approvals(db, case_id) == []
    assert case_status(db, case_id) != CaseStatusEnum.APPROVED


# ===================================================================== 4. SUSPECT alone

def test_a_suspect_alone_makes_accused_details_required(db, client):
    case_id = make_case(db, FULL)

    def required_now():
        from_preview = ACCUSED in preview(client, case_id)["required_field_ids"]
        ctx = load_context(db, case_id)
        from_snapshot = ACCUSED in build_snapshot_payload(db, ctx)["required_field_ids"]
        db.rollback()
        assert from_preview == from_snapshot
        return from_preview

    assert required_now() is False
    person = add_person(client, case_id, "Mohan", "SUSPECT")
    db.expire_all()
    assert required_now() is True
    assert "accused_details_undecided" in preview(client, case_id)["blocked_by"]
    assert field_of(state_of(client, case_id), ACCUSED)["required"]

    assert client.delete(f"/api/people/{case_id}/{person}/roles/SUSPECT").status_code == 200
    db.expire_all()
    assert required_now() is False
    assert "accused_details_undecided" not in preview(client, case_id)["blocked_by"]
