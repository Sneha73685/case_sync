"""
Audit events (C12): one append-only row per audited action.

    record(db, officer, 'field.edit', case_id, field_id=..., decision_id=...,
           details={'revision': 2, 'reason_present': True})

Transaction-aware: ``record`` adds the event to the caller's session and
flushes it, but never commits or rolls back. The event is committed with
the action it describes, or rolled back with it. A refused event (an
unknown action or metadata key, a value of the wrong kind) raises
AuditError before anything is written, so the caller's transaction fails
with it: an action is never stored without its audit event.

The officer is the signed-in Officer object (core.auth.current_officer),
never an identifier taken from a request.

``details`` is a strict whitelist (DETAIL_RULES). Every value is checked
for its kind, and strings only ever hold identifiers, versions or hashes
of a fixed pattern. Field values, transcript text, evidence quotes, reason
text and Aadhaar-like numbers therefore cannot be written: no metadata key
accepts free text.
"""

import re
import uuid
from typing import Any, Callable, Dict, Mapping, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from core.timeutils import utc_now
from models.models import FIELD_DECISION_ACTIONS, AuditEvent, Officer, PersonRole
from services.assemble import CATALOGUE_BY_ID


class AuditError(ValueError):
    """An audit event that may not be written. Nothing was written."""


ACTIONS = frozenset(
    {f"field.{action}" for action in FIELD_DECISION_ACTIONS}
    | {"person.role_assigned", "person.role_removed",
       "extraction.rerun", "approval.refused", "approval.approved",
       # Who may work on a case (services/case_access.py, 0015_case_officers)
       "case.officer_assigned", "case.officer_unassigned", "case.owner_transferred"}
)

_SHA256 = re.compile(r"[0-9a-f]{64}")
_VERSION = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}")
_MAX_LIST = len(CATALOGUE_BY_ID)


def _int(value: Any) -> bool:
    return type(value) is int and value >= 0


def _bool(value: Any) -> bool:
    return type(value) is bool


def _uuid_text(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _field_ids(value: Any) -> bool:
    return (isinstance(value, list) and len(value) <= _MAX_LIST
            and all(isinstance(item, str) and item in CATALOGUE_BY_ID for item in value)
            and len(set(value)) == len(value))


# Every metadata key an event may carry, with the check its value must pass.
DETAIL_RULES: Dict[str, Callable[[Any], bool]] = {
    'decision_action': lambda v: v in FIELD_DECISION_ACTIONS,
    'revision': _int,
    'previous_revision': _int,
    'has_evidence': _bool,
    'evidence_start': _int,
    'evidence_end': _int,
    'candidate_count': _int,
    'phone_owner_confirmed': lambda v: v is None or _bool(v),
    'reason_present': _bool,
    'needs_review': _bool,
    'undecided_field_ids': _field_ids,
    'content_sha256': lambda v: isinstance(v, str) and _SHA256.fullmatch(v) is not None,
    'role': lambda v: v in {role.value for role in PersonRole},
    'person_id': _uuid_text,
    'extractor_version': lambda v: isinstance(v, str) and _VERSION.fullmatch(v) is not None,
    'transcript_version': _int,
    'refusal_kind': lambda v: v in ("not_ready", "hash_mismatch", "extraction_unusable"),
    # case.officer_* / case.owner_transferred: officer ids only, never names
    'officer_id': _uuid_text,
    'previous_owner_id': _uuid_text,
    'via': lambda v: v in ("api", "operator"),
}


def sanitize_details(details: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """
    ``details`` as it will be stored, or AuditError. Unknown keys and values
    of the wrong kind are refused, not dropped, so a mistake is noticed.
    Messages name the key only, never the value.
    """
    if details is None:
        return {}
    if not isinstance(details, Mapping):
        raise AuditError("Audit details must be a mapping.")
    clean: Dict[str, Any] = {}
    for key, value in details.items():
        rule = DETAIL_RULES.get(key) if isinstance(key, str) else None
        if rule is None:
            raise AuditError(f"Audit detail {key!r} is not allowed.")
        if not rule(value):
            raise AuditError(f"Audit detail {key!r} has a value of the wrong kind.")
        clean[key] = list(value) if isinstance(value, list) else value
    return clean


def record(db: Session, officer: Officer, action: str, case_id: Optional[UUID], *,
           field_id: Optional[str] = None, decision_id: Optional[UUID] = None,
           details: Optional[Mapping[str, Any]] = None) -> AuditEvent:
    """
    Add one audit event to the caller's transaction and flush it. Never
    commits: the caller commits (or rolls back) the event together with the
    action. Raises AuditError, writing nothing, for an event that is not
    allowed.
    """
    if not isinstance(officer, Officer) or officer.id is None:
        raise AuditError("An audit event needs the signed-in officer.")
    if action not in ACTIONS:
        raise AuditError(f"Audit action {action!r} is not allowed.")
    if field_id is not None and field_id not in CATALOGUE_BY_ID:
        raise AuditError("Audit field id is not a catalogue field.")
    if case_id is not None and not isinstance(case_id, UUID):
        raise AuditError("Audit case id must be a UUID.")
    if decision_id is not None and not isinstance(decision_id, UUID):
        raise AuditError("Audit decision id must be a UUID.")

    event = AuditEvent(
        id=uuid.uuid4(),
        occurred_at=utc_now(),
        officer_id=officer.id,
        case_id=case_id,
        action=action,
        field_id=field_id,
        decision_id=decision_id,
        details=sanitize_details(details),
    )
    db.add(event)
    db.flush([event])
    return event
