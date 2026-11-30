"""
C12 audit service (services/audit.py): strict metadata whitelist, and
events written in the caller's transaction.

Runs on the temporary test database (conftest). All data is synthetic.
"""

import json
import uuid

import pytest
from sqlalchemy import text

from models.models import AuditEvent, Case, LanguageEnum, Officer
from services import audit
from services.audit import AuditError, record, sanitize_details

SENTINEL = "SENTINEL-TRANSCRIPT-TEXT-7f3a"
AADHAAR = "2345 6789 0123"


@pytest.fixture()
def officer(db, test_officer_id):
    return db.get(Officer, test_officer_id)


@pytest.fixture()
def case_id(db):
    case = Case(language=LanguageEnum("en"))
    db.add(case)
    db.commit()
    return case.id


def events_of(db, case_id):
    db.expire_all()
    return db.query(AuditEvent).filter(AuditEvent.case_id == case_id).all()


ALLOWED = {
    'decision_action': 'edit', 'revision': 2, 'previous_revision': 1, 'has_evidence': True,
    'evidence_start': 11, 'evidence_end': 21, 'candidate_count': 2, 'phone_owner_confirmed': None,
    'reason_present': True, 'needs_review': False,
    'undecided_field_ids': ['IIF1.01.DISTRICT', 'IIF1.06H.INF_TEL_NO'],
    'content_sha256': 'a' * 64, 'role': 'ACCUSED', 'person_id': str(uuid.uuid4()),
    'extractor_version': 'c10-v1', 'transcript_version': 3, 'refusal_kind': 'hash_mismatch',
    # case.officer_* / case.owner_transferred (services/case_access.py)
    'officer_id': str(uuid.uuid4()), 'previous_owner_id': str(uuid.uuid4()), 'via': 'api',
}


def test_every_whitelisted_key_is_accepted():
    assert sanitize_details(ALLOWED) == ALLOWED
    assert set(ALLOWED) == set(audit.DETAIL_RULES)
    assert sanitize_details(None) == {}


@pytest.mark.parametrize("details", [
    # keys outside the whitelist: values, quotes, reasons, text of any kind
    {'value': 'Asha Verma'},
    {'quote': SENTINEL},
    {'reason': 'the informant said so'},
    {'transcript': SENTINEL},
    {'aadhaar': AADHAAR},
    {1: True},
    # whitelisted keys with free text, or values of the wrong kind
    {'decision_action': SENTINEL},
    {'role': AADHAAR},
    {'person_id': SENTINEL},
    {'person_id': uuid.uuid4()},                       # an object, not its text
    {'content_sha256': SENTINEL},
    {'content_sha256': 'A' * 64},
    {'extractor_version': SENTINEL},
    {'extractor_version': 'c10 v1 ' + AADHAAR},
    {'undecided_field_ids': [SENTINEL]},
    {'undecided_field_ids': ['IIF1.01.DISTRICT', 'IIF1.01.DISTRICT']},
    {'undecided_field_ids': 'IIF1.01.DISTRICT'},
    {'revision': -1},
    {'revision': True},                                # a bool is not a revision number
    {'revision': '2'},
    {'evidence_start': 1.5},
    {'has_evidence': 1},
    {'reason_present': 'yes'},
    {'refusal_kind': 'internal_error'},
    {'refusal_kind': SENTINEL},
])
def test_anything_outside_the_whitelist_is_refused_without_echoing_it(details):
    with pytest.raises(AuditError) as raised:
        sanitize_details(details)
    message = str(raised.value)
    assert SENTINEL not in message and AADHAAR not in message and 'Asha' not in message


def test_details_must_be_a_mapping():
    with pytest.raises(AuditError):
        sanitize_details([('revision', 1)])


def test_record_writes_in_the_callers_transaction_and_commits_with_it(db, officer, case_id):
    event = record(db, officer, 'field.edit', case_id, field_id='IIF1.06A.INF_NAME',
                   decision_id=uuid.uuid4(), details={'revision': 2, 'reason_present': True})
    # Flushed (visible in this transaction), not committed
    assert db.execute(text("SELECT COUNT(*) FROM audit_events WHERE id = :id"),
                      {"id": event.id.hex}).scalar() == 1
    db.commit()

    [stored] = events_of(db, case_id)
    assert (stored.officer_id, stored.action, stored.field_id, stored.details) == (
        officer.id, 'field.edit', 'IIF1.06A.INF_NAME', {'revision': 2, 'reason_present': True})
    assert stored.occurred_at is not None


def test_a_rolled_back_action_leaves_no_audit_event(db, officer, case_id):
    record(db, officer, 'approval.refused', case_id,
           details={'undecided_field_ids': ['IIF1.01.DISTRICT']})
    db.rollback()
    assert events_of(db, case_id) == []


def test_a_refused_event_writes_nothing_and_fails_the_action(db, officer, case_id):
    """The caller's change and the refused event are rolled back together."""
    case = db.get(Case, case_id)
    case.district = "Synthetic District"
    with pytest.raises(AuditError):
        record(db, officer, 'field.edit', case_id, details={'value': 'Synthetic District'})
    db.rollback()

    assert events_of(db, case_id) == []
    assert db.get(Case, case_id).district is None


@pytest.mark.parametrize("action", ['field.approve', 'FIELD.EDIT', 'delete', '', None])
def test_unknown_actions_are_refused(db, officer, case_id, action):
    with pytest.raises(AuditError):
        record(db, officer, action, case_id)
    db.rollback()
    assert events_of(db, case_id) == []


def test_the_officer_must_be_the_signed_in_officer_object(db, officer, case_id):
    for who in (officer.id, str(officer.id), None, "Synthetic Officer (SYN)"):
        with pytest.raises(AuditError):
            record(db, who, 'field.accept', case_id)
    with pytest.raises(AuditError):
        record(db, officer, 'field.accept', case_id, field_id='NOT.A.FIELD')
    with pytest.raises(AuditError):
        record(db, officer, 'field.accept', str(case_id))
    db.rollback()
    assert events_of(db, case_id) == []


def test_every_action_can_be_recorded(db, officer, case_id):
    for action in sorted(audit.ACTIONS):
        record(db, officer, action, case_id)
    db.commit()
    assert sorted(e.action for e in events_of(db, case_id)) == sorted(audit.ACTIONS)


def test_no_sensitive_text_reaches_audit_events(db, officer, case_id):
    """Whatever is attempted, the stored audit table never holds the sentinel or the number."""
    attempts = [{'value': SENTINEL}, {'quote': AADHAAR}, {'role': SENTINEL},
                {'undecided_field_ids': [AADHAAR]}]
    for details in attempts:
        with pytest.raises(AuditError):
            record(db, officer, 'field.manual', case_id, details=details)
        db.rollback()
    record(db, officer, 'field.manual', case_id, field_id='IIF1.06H.INF_TEL_NO',
           details={'has_evidence': False, 'phone_owner_confirmed': True})
    db.commit()

    rows = db.execute(text("SELECT * FROM audit_events")).fetchall()
    dumped = json.dumps([list(map(str, row)) for row in rows])
    assert SENTINEL not in dumped and AADHAAR not in dumped
