"""
C12 field review models (0014_field_review): FieldDecision, FIRSnapshot,
AuditEvent, their database safeguards, and approval recognition
(services/case_status.is_approved).

Runs on the temporary test database (conftest), built by the migrations.
All data is synthetic.
"""

import hashlib
import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from models.models import (
    AuditEvent, Case, CaseStatusEnum, FieldDecision, FIRSnapshot, ImmutableRecordError,
    LanguageEnum, Officer, Transcript, TranscriptOrigin,
)
from services.case_status import APPROVED_CASE_MESSAGE, ensure_not_approved, is_approved

TEXT = "My name is Asha Verma. मेरा फ़ोन 9876543210 है।"
NAME = (11, 21)
PHONE = (TEXT.index("9876"), TEXT.index("9876") + 10)
AI_FIELD = {"status": "extracted", "candidates": [{"value": "Asha Verma"}]}
NO_CANDIDATES = {"status": "not_stated", "candidates": []}


@pytest.fixture()
def officer(db, test_officer_id):
    return db.get(Officer, test_officer_id)


@pytest.fixture()
def case(db):
    case = Case(language=LanguageEnum("en"))
    db.add(case)
    db.flush()
    version = Transcript(case_id=case.id, version_number=1, origin=TranscriptOrigin.ASR_ORIGINAL,
                         text=TEXT, audio_filename="synthetic.wav")
    db.add(version)
    db.commit()
    return case


def version_of(db, case):
    return db.query(Transcript).filter(Transcript.case_id == case.id).one()


def decision(case, officer, version, **overrides):
    values = dict(
        case_id=case.id, field_id="IIF1.06A.INF_NAME", revision=1, action="accept",
        value="Asha Verma", evidence={"start": NAME[0], "end": NAME[1], "quote": "Asha Verma"},
        source_transcript_id=version.id, extractor_version="c10-v1", ai_field=AI_FIELD,
        reason=None, phone_owner_confirmed=None, decided_by_officer_id=officer.id,
    )
    values.update(overrides)
    return FieldDecision(**values)


def snapshot(case, officer, version, payload=None):
    body = json.dumps(payload or {"case_id": str(case.id), "fields": []},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return FIRSnapshot(case_id=case.id, payload=body,
                       content_sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
                       source_transcript_id=version.id, extractor_version="c10-v1",
                       catalogue_version="iif-i-v1", approved_by_officer_id=officer.id)


def refused(db, statement_or_object, match=None):
    """Store something the database must refuse; roll back afterwards."""
    with pytest.raises(IntegrityError) as raised:
        if isinstance(statement_or_object, str):
            db.execute(text(statement_or_object))
        else:
            db.add(statement_or_object)
        db.flush()
    db.rollback()
    if match:
        # Several triggers can refuse the same row; SQLite does not fix their order
        matches = (match,) if isinstance(match, str) else match
        assert any(m in str(raised.value.orig) for m in matches), str(raised.value.orig)


def count(db, model, case):
    return db.query(model).filter(model.case_id == case.id).count()


# --- FieldDecision ---------------------------------------------------------------------

def test_a_valid_decision_is_stored_with_its_ai_field_apart(db, case, officer):
    version = version_of(db, case)
    db.add(decision(case, officer, version))
    db.commit()
    db.expire_all()
    stored = db.query(FieldDecision).filter(FieldDecision.case_id == case.id).one()
    assert (stored.value, stored.ai_field, stored.evidence["quote"]) == (
        "Asha Verma", AI_FIELD, TEXT[NAME[0]:NAME[1]])
    assert stored.decided_by_officer_id == officer.id and stored.decided_at is not None
    assert "Asha" not in repr(stored)


def test_revisions_are_unique_and_consecutive_per_field(db, case, officer):
    version = version_of(db, case)
    db.add(decision(case, officer, version))
    db.commit()

    refused(db, decision(case, officer, version), ("cannot be replaced", "next revision"))
    refused(db, decision(case, officer, version, revision=3), "next revision")
    refused(db, decision(case, officer, version, revision=0))

    db.add(decision(case, officer, version, revision=2, action="edit", value="Asha R. Verma",
                    evidence=None, reason="spelling confirmed with the informant"))
    # Another field starts again at 1
    db.add(decision(case, officer, version, field_id="IIF1.01.DISTRICT", value="Synthetic District",
                    evidence=None, ai_field=NO_CANDIDATES))
    db.commit()
    assert count(db, FieldDecision, case) == 3


def test_decisions_are_append_only(db, case, officer):
    version = version_of(db, case)
    stored = decision(case, officer, version)
    db.add(stored)
    db.commit()
    row = stored.id.hex

    refused(db, f"UPDATE field_decisions SET value = '\"Other\"' WHERE id = '{row}'", "append-only")
    refused(db, f"DELETE FROM field_decisions WHERE id = '{row}'", "cannot be deleted")
    refused(db, f"INSERT OR REPLACE INTO field_decisions SELECT * FROM field_decisions WHERE id = '{row}'",
            ("cannot be replaced", "next revision"))

    stored = db.get(FieldDecision, stored.id)
    stored.value = "Changed"
    with pytest.raises(ImmutableRecordError):
        db.flush()
    db.rollback()
    db.expire_all()
    assert db.get(FieldDecision, stored.id).value == "Asha Verma"


@pytest.mark.parametrize("evidence, ok", [
    ({"start": NAME[0], "end": NAME[1], "quote": "Asha Verma"}, True),
    ({"start": PHONE[0], "end": PHONE[1], "quote": "9876543210"}, True),          # after Devanagari
    ({"start": 23, "end": 27, "quote": TEXT[23:27]}, True),                       # Devanagari itself
    ({"start": NAME[0], "end": NAME[1], "quote": "asha verma"}, False),          # not the exact slice
    ({"start": NAME[0] + 1, "end": NAME[1] + 1, "quote": "Asha Verma"}, False),  # wrong offsets
    ({"start": len(TEXT) - 2, "end": len(TEXT) + 5, "quote": TEXT[-2:]}, False),  # beyond the text
    ({"start": 5, "end": 5, "quote": ""}, False),                                # empty
    ({"start": -1, "end": 3, "quote": "My"}, False),
    ({"start": "11", "end": 21, "quote": "Asha Verma"}, False),                  # not integers
    ({"end": 21, "quote": "Asha Verma"}, False),                                 # missing start
    ({}, False),
])
def test_evidence_must_be_the_exact_transcript_slice(db, case, officer, evidence, ok):
    version = version_of(db, case)
    row = decision(case, officer, version, evidence=evidence)
    if ok:
        db.add(row)
        db.commit()
    else:
        refused(db, row)
        assert count(db, FieldDecision, case) == 0


def test_evidence_must_come_from_the_named_version_of_the_same_case(db, case, officer):
    other = Case(language=LanguageEnum("en"))
    db.add(other)
    db.flush()
    other_version = Transcript(case_id=other.id, version_number=1, origin=TranscriptOrigin.ASR_ORIGINAL,
                               text=TEXT, audio_filename="synthetic.wav")
    db.add(other_version)
    db.commit()
    refused(db, decision(case, officer, other_version))   # composite FK and trigger
    assert count(db, FieldDecision, case) == 0


@pytest.mark.parametrize("overrides", [
    {"action": "edit", "reason": None},
    {"action": "edit", "reason": "   "},
    {"action": "choose", "reason": None},
    {"action": "choose", "reason": ""},
    {"action": "not_stated", "value": None, "evidence": None, "reason": None},      # AI had a candidate
    {"action": "not_stated", "value": None, "evidence": None, "reason": " "},
    {"action": "not_stated", "value": "x", "evidence": None, "reason": "said nothing",
     "ai_field": NO_CANDIDATES},
    {"action": "not_stated", "value": None, "reason": "said nothing"},             # evidence kept
    {"action": "accept", "value": None},
    {"action": "manual", "value": None},
    {"action": "approve"},
    {"ai_field": {"status": "extracted"}},                                         # no candidates list
    {"ai_field": ["not", "an", "object"]},
    {"field_id": ""},
    {"phone_owner_confirmed": True},                                               # not the phone field
])
def test_check_constraints_refuse_incomplete_decisions(db, case, officer, overrides):
    refused(db, decision(case, officer, version_of(db, case), **overrides))
    assert count(db, FieldDecision, case) == 0


def test_decisions_the_constraints_allow(db, case, officer):
    version = version_of(db, case)
    fields = ["IIF1.06A.INF_NAME", "IIF1.06G.INF_ADDRESS", "IIF1.01.DISTRICT",
              "IIF1.06H.INF_TEL_NO", "IIF1.03A.OCC_DATE_FROM"]
    rows = [
        # not_stated without a reason when assembly had no candidate
        decision(case, officer, version, field_id=fields[1], action="not_stated", value=None,
                 evidence=None, ai_field=NO_CANDIDATES),
        # a manual value without evidence
        decision(case, officer, version, field_id=fields[2], action="manual",
                 value="Synthetic District", evidence=None, ai_field=NO_CANDIDATES),
        # the phone field records whether its owner was confirmed
        decision(case, officer, version, field_id=fields[3], value="+919876543210",
                 evidence={"start": PHONE[0], "end": PHONE[1], "quote": "9876543210"},
                 phone_owner_confirmed=True),
        # not_stated over a candidate, with a reason
        decision(case, officer, version, field_id=fields[4], action="not_stated", value=None,
                 evidence=None, reason="the informant corrected the date later"),
    ]
    db.add_all(rows)
    db.commit()
    assert count(db, FieldDecision, case) == 4


# --- FIRSnapshot and approval ------------------------------------------------------------

def test_a_snapshot_is_written_once_and_never_changed(db, case, officer):
    version = version_of(db, case)
    stored = snapshot(case, officer, version)
    db.add(stored)
    db.commit()
    row = stored.id.hex
    assert hashlib.sha256(stored.payload.encode("utf-8")).hexdigest() == stored.content_sha256

    refused(db, f"UPDATE fir_snapshots SET content_sha256 = '{'0' * 64}' WHERE id = '{row}'", "immutable")
    refused(db, f"DELETE FROM fir_snapshots WHERE id = '{row}'", "cannot be deleted")
    refused(db, f"INSERT OR REPLACE INTO fir_snapshots SELECT * FROM fir_snapshots WHERE id = '{row}'",
            "already has one")
    refused(db, snapshot(case, officer, version, {"case_id": str(case.id), "fields": ["second"]}),
            "already has one")

    stored = db.get(FIRSnapshot, stored.id)
    stored.payload = "{}"
    with pytest.raises(ImmutableRecordError):
        db.flush()
    db.rollback()
    assert count(db, FIRSnapshot, case) == 1


@pytest.mark.parametrize("overrides", [
    {"payload": "not json"},
    {"payload": "[]"},
    {"content_sha256": "A" * 64},
    {"content_sha256": "0" * 63},
    {"catalogue_version": ""},
])
def test_snapshot_constraints(db, case, officer, overrides):
    row = snapshot(case, officer, version_of(db, case))
    for key, value in overrides.items():
        setattr(row, key, value)
    refused(db, row)
    assert count(db, FIRSnapshot, case) == 0


def test_no_decision_once_the_case_has_a_snapshot(db, case, officer):
    version = version_of(db, case)
    db.add(decision(case, officer, version))
    db.commit()
    db.add(snapshot(case, officer, version))
    db.commit()

    refused(db, decision(case, officer, version, revision=2, action="reconfirm"), "the case is approved")
    refused(db, decision(case, officer, version, field_id="IIF1.01.DISTRICT", value="X", evidence=None,
                         ai_field=NO_CANDIDATES), "the case is approved")
    assert count(db, FieldDecision, case) == 1


def test_a_snapshot_alone_makes_the_case_approved(db, case, officer):
    assert not is_approved(db, case.id)
    ensure_not_approved(db, case.id)   # no error

    db.add(snapshot(case, officer, version_of(db, case)))
    db.commit()

    # The status columns still say DRAFT: the snapshot is enough
    assert db.get(Case, case.id).status == CaseStatusEnum.DRAFT
    assert is_approved(db, case.id)
    with pytest.raises(Exception) as raised:
        ensure_not_approved(db, case.id)
    assert raised.value.status_code == 400 and raised.value.detail == APPROVED_CASE_MESSAGE


def test_existing_approval_states_are_still_recognised(db, case):
    other = Case(language=LanguageEnum("en"))
    db.add(other)
    db.commit()
    from conftest import legacy_approve
    legacy_approve(other.id, draft=False)  # an approval made before snapshots existed
    db.expire_all()
    assert is_approved(db, other.id) and not is_approved(db, case.id)
    assert not is_approved(db, uuid.uuid4())


def test_routes_refuse_changes_to_a_case_approved_by_snapshot(db, case, officer, client):
    db.add(snapshot(case, officer, version_of(db, case)))
    db.commit()

    for method, path, body in (
            ("post", f"/api/people/{case.id}", {"name": "Synthetic Person"}),
            ("patch", f"/api/review/case/{case.id}", {"district": "Synthetic District"}),
            ("post", f"/api/upload/transcript/{case.id}/revisions",
             {"base_version": 1, "reason": "synthetic correction", "text": "Changed text."}),
            ("post", f"/api/ner/extract/{case.id}", None)):
        response = getattr(client, method)(path, json=body) if body is not None else \
            getattr(client, method)(path)
        assert response.status_code == 400, (path, response.status_code, response.text)
        assert response.json()["detail"] == APPROVED_CASE_MESSAGE

    db.expire_all()
    assert count(db, FIRSnapshot, case) == 1
    assert db.query(Transcript).filter(Transcript.case_id == case.id).count() == 1


# --- AuditEvent ----------------------------------------------------------------------------

def test_audit_events_are_append_only(db, case, officer):
    event = AuditEvent(officer_id=officer.id, case_id=case.id, action="approval.refused",
                       details={"undecided_field_ids": ["IIF1.01.DISTRICT"]})
    db.add(event)
    db.commit()
    row = event.id.hex

    refused(db, f"UPDATE audit_events SET action = 'approval.approved' WHERE id = '{row}'", "append-only")
    refused(db, f"DELETE FROM audit_events WHERE id = '{row}'", "append-only")
    refused(db, f"INSERT OR REPLACE INTO audit_events SELECT * FROM audit_events WHERE id = '{row}'",
            "cannot be replaced")

    event = db.get(AuditEvent, event.id)
    event.details = {}
    with pytest.raises(ImmutableRecordError):
        db.flush()
    db.rollback()
    assert db.get(AuditEvent, event.id).action == "approval.refused"


@pytest.mark.parametrize("overrides", [
    {"action": "Approval.Approved"},
    {"action": "approve"},
    {"action": "approval approved"},
    {"details": ["not", "an", "object"]},
    {"officer_id": uuid.uuid4()},                     # must name an existing officer
])
def test_audit_constraints(db, officer, overrides):
    values = dict(officer_id=officer.id, case_id=None, action="approval.refused", details={})
    values.update(overrides)
    refused(db, AuditEvent(**values))


# --- Case deletion ---------------------------------------------------------------------------

def test_deleting_a_case_removes_its_decisions_and_snapshot_but_keeps_its_audit(db, case, officer):
    from services.case_files import delete_case_and_files

    version = version_of(db, case)
    db.add(decision(case, officer, version))
    db.add(decision(case, officer, version, revision=2, action="reconfirm"))
    db.commit()   # decisions first: approval locks them
    db.add(snapshot(case, officer, version))
    event = AuditEvent(officer_id=officer.id, case_id=case.id, action="approval.approved",
                       details={"revision": 2})
    db.add(event)
    db.commit()
    case_id, event_id = case.id, event.id

    delete_case_and_files(db, db.get(Case, case_id))

    db.expire_all()
    assert db.get(Case, case_id) is None
    assert db.query(FieldDecision).filter(FieldDecision.case_id == case_id).count() == 0
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).count() == 0
    assert db.get(AuditEvent, event_id).case_id == case_id   # history outlives the case
    assert db.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    assert db.execute(text("SELECT COUNT(*) FROM transcript_deletion_permits")).scalar() == 0
