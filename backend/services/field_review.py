"""
Field review (C12): the officer's decisions on the IIF-I fields of a case.

The single place where C12 decides:
- CATALOGUE_VERSION, the field types and the FIR sections;
- the required-field policy (required_field_ids);
- candidate IDs (candidate_id);
- the current decision of a field and whether it is still valid
  (current_decisions, decision_validity);
- what a decision may contain (record_decision and its validators);
- re-extraction (rerun_extraction).

AI candidates come from C11 assembly (services/assemble.py), re-run on the
server for every request; nothing the client sends is taken as a
candidate, a value of the AI or evidence without checking it here.
Decisions are append-only rows (models.FieldDecision); each one is written
with its audit event (services/audit.py) in one transaction.

Approval and the approved snapshot are not part of this module yet.
"""

import hashlib
import json
import logging
import math
import re
import unicodedata
from dataclasses import dataclass, field as dataclass_field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from core.timeutils import isoformat_utc, utc_now
from models.models import (
    Case, CasePerson, CasePersonRole, CaseStatusEnum, Entity, FieldDecision, FIRSnapshot, Officer,
    PHONE_FIELD_ID, PersonRole, Transcript,
)
from services import assemble as assembly, audit, verify
from services.assemble import CATALOGUE_BY_ID, FIELD_CATALOGUE, assemble_fields
from services.case_status import (
    APPROVED_CASE_MESSAGE, PROCESSING_IN_PROGRESS_MESSAGE, is_approved, is_processing,
)
from services.extraction import rules
from services.transcript_versions import get_current_transcript

logger = logging.getLogger(__name__)

# Version of the IIF-I field catalogue (services/assemble.FIELD_CATALOGUE,
# 51 fields) that decisions and snapshots are made against. Change it
# whenever the catalogue's fields or their meaning change.
CATALOGUE_VERSION = "iif-i-51-v1"

# ===================================================================== required-field policy

# The seven informant fields the C10/C11 extraction assesses (FieldSpec.assessed_by).
ASSESSED_INFORMANT_FIELDS = (
    "IIF1.03A.OCC_DATE_FROM",
    "IIF1.03A.OCC_TIME_FROM",
    "IIF1.05B.OCC_ADDRESS",
    "IIF1.06A.INF_NAME",
    "IIF1.06G.INF_ADDRESS",
    "IIF1.06H.INF_TEL_NO",
    "IIF1.10.PROPERTY_TOTAL_VALUE",
)
# Required whatever the extraction found.
ALWAYS_REQUIRED_FIELDS = ASSESSED_INFORMANT_FIELDS + ("IIF1.01.DISTRICT", "IIF1.01.POLICE_STATION")
# Never required, even with a candidate or an officer value: the FIR number
# and date are assigned by the police station outside CaseSync.
NEVER_REQUIRED_FIELDS = ("IIF1.01.FIR_NO", "IIF1.01.FIR_DATE")
# Only a field the extraction assesses can be decided as "not stated by the
# informant". A not_assessed informant field and a police-record or legal
# field are never "not stated": nothing claims what the informant said.
NOT_STATED_FIELDS = ASSESSED_INFORMANT_FIELDS
# The informant fields no extraction rule looks for (status not_assessed).
NOT_ASSESSED_INFORMANT_FIELDS = tuple(
    spec.field_id for spec in FIELD_CATALOGUE if spec.source == "A" and spec.assessed_by is None)

# The policy names exact catalogue fields: stop at import if the catalogue changes under it.
assert set(ASSESSED_INFORMANT_FIELDS) == {s.field_id for s in FIELD_CATALOGUE if s.assessed_by}
assert set(ALWAYS_REQUIRED_FIELDS) | set(NEVER_REQUIRED_FIELDS) <= set(CATALOGUE_BY_ID)
assert len(NOT_ASSESSED_INFORMANT_FIELDS) == 14 and len(FIELD_CATALOGUE) == 51


# Item 7 is "known/suspected/unknown accused": a person an officer gave one
# of these roles makes it required (the roles C11 assembly reads into item 7).
ACCUSED_FIELD_ID = "IIF1.07.ACCUSED_DETAILS"
ACCUSED_ROLES = (PersonRole.ACCUSED.value, PersonRole.SUSPECT.value)


def required_field_ids(fields: Optional[Dict[str, Dict[str, Any]]], accused_assigned: bool = False) -> List[str]:
    """
    The fields that must have a current decision before approval, in
    catalogue order: ALWAYS_REQUIRED_FIELDS; every field that has an AI
    candidate or is conflicting; ACCUSED_DETAILS when a person holds an
    accused role (``accused_assigned``); never NEVER_REQUIRED_FIELDS.
    ``fields`` are the assembled fields by id (None when assembly is not
    usable: then only the fixed set and the accused rule are known).
    """
    required = set(ALWAYS_REQUIRED_FIELDS)
    for field_id, field in (fields or {}).items():
        if field.get("candidates") or field.get("status") == "conflicting":
            required.add(field_id)
    if accused_assigned:
        required.add(ACCUSED_FIELD_ID)
    required -= set(NEVER_REQUIRED_FIELDS)
    return [spec.field_id for spec in FIELD_CATALOGUE if spec.field_id in required]


# ===================================================================== field types and sections

FIELD_TYPES = {
    "IIF1.01.YEAR": "year",
    "IIF1.01.FIR_DATE": "date",
    "IIF1.03A.OCC_DATE_FROM": "date",
    "IIF1.03A.OCC_DATE_TO": "date",
    "IIF1.03A.OCC_TIME_FROM": "time",
    "IIF1.03A.OCC_TIME_TO": "time",
    "IIF1.03B.INFO_RECEIVED_DATE": "date",
    "IIF1.03B.INFO_RECEIVED_TIME": "time",
    "IIF1.03C.GD_TIME": "time",
    "IIF1.06C.INF_DOB_YEAR": "date_or_year",
    "IIF1.06E.INF_PASSPORT_ISSUE_DATE": "date",
    "IIF1.06H.INF_TEL_NO": "phone",
    "IIF1.07.ACCUSED_DETAILS": "names",
    "IIF1.10.PROPERTY_TOTAL_VALUE": "amount",
    "IIF1.15.COURT_DESPATCH_DATETIME": "datetime",
}
assert set(FIELD_TYPES) <= set(CATALOGUE_BY_ID)


def field_type(field_id: str) -> str:
    """'text' unless FIELD_TYPES says otherwise."""
    return FIELD_TYPES.get(field_id, "text")


SECTION_TITLES = {
    "1": "FIR details", "2": "Acts and sections", "3": "Occurrence of offence",
    "4": "Type of information", "5": "Place of occurrence", "6": "Complainant / informant",
    "7": "Accused", "8": "Reasons for delay", "9": "Properties",
    "10": "Total value of property", "11": "Inquest report / U.D. case",
    "12": "F.I.R. contents", "13": "Action taken", "15": "Despatch to court",
}


def section_of(item: str) -> str:
    """The FIR section of a catalogue item: '3(a)' -> '3', '13/14' -> '13'."""
    return re.match(r"\d+", item).group(0)


SECTIONS = tuple(dict.fromkeys(section_of(spec.item) for spec in FIELD_CATALOGUE))
assert set(SECTIONS) == set(SECTION_TITLES)


# ===================================================================== errors

class FieldReviewError(HTTPException):
    """
    A refused request, answered as it is (like case_status.ensure_not_approved).
    ``detail`` is fixed text: it never repeats a submitted value or text.

    ``refusal_kind`` classifies an approval the officer may not make as it
    stands (REFUSAL_KINDS); only such a refusal is audited as
    ``approval.refused``. None for every other error.
    """

    def __init__(self, status_code: int, detail: Any, refusal_kind: Optional[str] = None):
        super().__init__(status_code=status_code, detail=detail)
        if refusal_kind is not None and refusal_kind not in REFUSAL_KINDS:
            raise ValueError("unknown refusal kind")
        self.refusal_kind = refusal_kind


# Approval refusals that are audited (approval.refused). Nothing else is:
# not an unknown case, a malformed request, an approved case, processing,
# or any internal or database error.
REFUSAL_KINDS = ("not_ready", "hash_mismatch", "extraction_unusable")


class SnapshotIntegrityError(RuntimeError):
    """Snapshot evidence that is not the exact text of its transcript. Never repaired."""


def _invalid(detail: str) -> FieldReviewError:
    return FieldReviewError(422, detail)


def _conflict(detail: str) -> FieldReviewError:
    return FieldReviewError(409, detail)


TRANSCRIPT_CHANGED_MESSAGE = (
    "The transcript has changed since this field was shown. Reload the fields and decide "
    "again. Nothing was changed."
)
REVISION_CONFLICT_MESSAGE = (
    "This field was decided by someone else in the meantime. Reload the fields and decide "
    "again. Nothing was changed."
)
EXTRACTION_CHANGED_MESSAGE = (
    "The extracted information was replaced while this decision was being stored. Reload "
    "the fields and decide again. Nothing was changed."
)
STALE_CANDIDATE_MESSAGE = (
    "That candidate is not one of the current candidates of this field. Reload the fields "
    "and decide again. Nothing was changed."
)
AADHAAR_MESSAGE = "{what} contains an Aadhaar-like number, which is never recorded. Nothing was changed."


# ===================================================================== candidate IDs

def canonical_json(value: Any) -> str:
    """Deterministic JSON text: keys sorted, compact separators, UTF-8, no NaN."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def candidate_id(field_id: str, value: Any, transcript_id: Any, transcript_version: int,
                 start: int, end: int, quote: str) -> str:
    """SHA-256 (hex) of the canonical JSON of one candidate and its evidence."""
    payload = {
        "field_id": field_id, "value": value,
        "transcript_id": str(transcript_id), "transcript_version": transcript_version,
        "start": start, "end": end, "quote": quote,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


_CANDIDATE_ID = re.compile(r"[0-9a-f]{64}")


# ===================================================================== masking

def _mask(value: Any) -> Any:
    """``value`` with every Aadhaar-like number in its strings masked (recursively)."""
    if isinstance(value, str):
        return rules.mask_aadhaar_in_text(value)
    if isinstance(value, list):
        return [_mask(item) for item in value]
    if isinstance(value, dict):
        return {key: _mask(item) for key, item in value.items()}
    return value


def _holds_aadhaar(value: Any) -> bool:
    """True when any string (or number written out) in ``value`` holds an Aadhaar-like number."""
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return rules.contains_aadhaar(str(int(value)) if float(value).is_integer() else str(value))
    if isinstance(value, str):
        return rules.contains_aadhaar(value)
    if isinstance(value, list):
        return any(_holds_aadhaar(item) for item in value)
    if isinstance(value, dict):
        return any(_holds_aadhaar(item) for item in value.values())
    return False


_STORED_PHONE = re.compile(r"\+91[0-9]{10}")


def _value_holds_aadhaar(field_id: str, value: Any) -> bool:
    """
    _holds_aadhaar for a field's value. A telephone number stored as
    +91XXXXXXXXXX has twelve digits, as an Aadhaar number has, so on the
    telephone field the format decides instead: only "+91" or "0" followed
    by exactly ten national digits is a valid value (validate_value), and
    a bare twelve-digit number is refused there.
    """
    if field_type(field_id) == "phone" and isinstance(value, str) and _STORED_PHONE.fullmatch(value):
        return False
    return _holds_aadhaar(value)


# ===================================================================== review context

@dataclass
class ReviewContext:
    """Everything one request needs about a case, read in one go."""
    case: Case
    state: str                                  # assembly state
    message: Optional[str]
    approved: bool
    processing: bool
    transcript: Optional[Transcript]            # the current version
    extractor_version: Optional[str]
    extracted_at: Any
    fields: Optional[Dict[str, Dict[str, Any]]]  # assembled fields by id, only when state == 'ok'
    unassigned: List[Dict[str, Any]]
    history: Dict[str, List[FieldDecision]] = dataclass_field(default_factory=dict)
    # Officer values per field (registration columns and role assignments,
    # as C11 assembly reads them), whatever the assembly state
    officer_values: Dict[str, List[Dict[str, Any]]] = dataclass_field(default_factory=dict)
    people: List[CasePerson] = dataclass_field(default_factory=list)

    @property
    def accused_assigned(self) -> bool:
        return any(role.role in ACCUSED_ROLES for person in self.people for role in person.roles)

    @property
    def usable(self) -> bool:
        return self.state == "ok"


def _with_candidate_ids(field: Dict[str, Any], transcript: Transcript) -> Dict[str, Any]:
    candidates = []
    for candidate in field["candidates"]:
        evidence = candidate["evidence"]
        candidates.append({
            **candidate,
            "candidate_id": candidate_id(field["field_id"], candidate["value"], transcript.id,
                                         transcript.version_number, evidence["start"],
                                         evidence["end"], evidence["quote"]),
        })
    return {**field, "candidates": candidates}


def load_context(db: Session, case_id: UUID) -> Optional[ReviewContext]:
    """The review context of ``case_id``, or None when the case does not exist. Read-only."""
    case = db.get(Case, case_id)
    if case is None:
        return None
    assembled = assemble_fields(db, case_id)
    transcript = get_current_transcript(db, case_id)
    entity = db.query(Entity.extractor_version, Entity.extracted_at).filter(
        Entity.case_id == case_id).first()

    fields = None
    if assembled["state"] == "ok":
        fields = {f["field_id"]: _with_candidate_ids(f, transcript) for f in assembled["fields"]}

    history: Dict[str, List[FieldDecision]] = {}
    for row in (db.query(FieldDecision).filter(FieldDecision.case_id == case_id)
                .order_by(FieldDecision.field_id, FieldDecision.revision).all()):
        history.setdefault(row.field_id, []).append(row)

    people = (db.query(CasePerson).options(selectinload(CasePerson.roles))
              .filter(CasePerson.case_id == case_id).all())
    people.sort(key=lambda person: str(person.id))

    return ReviewContext(
        case=case, state=assembled["state"], message=assembled.get("message"),
        approved=is_approved(db, case_id), processing=is_processing(db, case_id),
        transcript=transcript,
        extractor_version=entity.extractor_version if entity else None,
        extracted_at=entity.extracted_at if entity else None,
        fields=fields, unassigned=assembled.get("unassigned_mentions") or [],
        history=history,
        # Read-only reuse of assembly's officer overlay (services/assemble.py)
        officer_values=assembly._officer_values(db, case),
        people=people,
    )


# ===================================================================== current decision and validity

def current_decisions(history: Dict[str, List[FieldDecision]]) -> Dict[str, FieldDecision]:
    """The current decision of each decided field: its highest revision."""
    return {field_id: rows[-1] for field_id, rows in history.items() if rows}


def depends_on_transcript(decision: FieldDecision) -> bool:
    """
    True when the decision rests on what the transcript says: it quotes
    evidence, or it records that the informant did not state the field (a
    NULL value: not_stated, or a reconfirmation of one).
    """
    return decision.evidence is not None or decision.value is None


def is_officer_sourced(decision: FieldDecision) -> bool:
    """
    True for a decision that accepted the officer's own value (registration
    column or role assignment): an ``accept`` without evidence. Accepting an
    AI candidate always stores the candidate's evidence (C11 gives every
    candidate evidence), and edit, manual, choose and not_stated are other
    actions, so this is unambiguous. A reconfirmation is never one: only a
    transcript-dependent decision can be reconfirmed.
    """
    return getattr(decision, "action", None) == "accept" and decision.evidence is None


def decision_validity(decision: FieldDecision, current_transcript_id: Optional[UUID],
                      officer_entries: Optional[List[Dict[str, Any]]] = None) -> Tuple[str, Optional[str]]:
    """
    ('current', None) or ('needs_review', reason):

    - 'transcript_changed': the decision depends on the transcript (evidence,
      or "not stated") and was made against an older version;
    - 'officer_value_removed' / 'officer_value_changed': the decision
      accepted the officer's value, and the field's officer value
      (``officer_entries``, as assembly reads them now) is gone or is no
      longer the value the decision stored.

    Anything else stays current: an officer's own value without evidence
    (edit, manual) whatever the transcript or other fields say. With
    ``officer_entries`` None, the officer value is not compared.
    """
    if decision.source_transcript_id != current_transcript_id and depends_on_transcript(decision):
        return "needs_review", "transcript_changed"
    if officer_entries is not None and is_officer_sourced(decision):
        options = officer_options(decision.field_id, officer_entries)
        if not options:
            return "needs_review", "officer_value_removed"
        if len(options) != 1 or _officer_key(decision.field_id, options[0]) != \
                value_key(decision.field_id, decision.value):
            return "needs_review", "officer_value_changed"
    return "current", None


def validity_in(ctx: "ReviewContext", decision: FieldDecision) -> Tuple[str, Optional[str]]:
    """decision_validity against the case as it is now."""
    return decision_validity(decision, ctx.transcript.id if ctx.transcript else None,
                             ctx.officer_values.get(decision.field_id, []))


def needs_review_blocks(field_id: str, review_reason: Optional[str], required: Set[str]) -> bool:
    """
    Whether a decision that needs review blocks approval. Every one does,
    with one exception: a decision whose officer value was removed
    ('officer_value_removed') on a field that is not required now. Such a
    field has nothing left to decide from and needs no decision, so it is
    approved as 'undecided' (no value, no decision attributed); its earlier
    decision stays in its history. ``required`` is the current
    required_field_ids, so a field that becomes required blocks again.
    """
    return not (review_reason == "officer_value_removed" and field_id not in required)


def _candidate_ids(field: Optional[Dict[str, Any]]) -> List[str]:
    return sorted(c["candidate_id"] for c in (field or {}).get("candidates", []))


def ai_candidates_changed(decision: FieldDecision, field: Optional[Dict[str, Any]]) -> bool:
    """Informational: the AI candidates differ from those the decision was made beside."""
    if field is None:
        return False
    before = sorted(c.get("candidate_id") for c in (decision.ai_field or {}).get("candidates", []))
    return before != _candidate_ids(field)


# ===================================================================== state for the API

def _comparable(value: Any) -> Any:
    """Strings equal after NFC, case folding and collapsing spaces are the same value (as C11)."""
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFC", value).casefold().split())
    if isinstance(value, list):
        return sorted(canonical_json(_comparable(item)) for item in value)
    return value


def comparable_key(value: Any) -> str:
    return canonical_json(_comparable(value))


def _distinct_values(items: Sequence[Dict[str, Any]]) -> List[Any]:
    seen, out = set(), []
    for item in items:
        value = item["value"]
        key = comparable_key(value)
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out


def officer_options(field_id: str, entries: Sequence[Dict[str, Any]]) -> List[Any]:
    """
    The distinct officer values of a field. For the names field (item 7,
    one entry per person holding an accused role) the officer value is the
    list of all those names together: [names], or [] without any.
    """
    distinct = _distinct_values(entries)
    if field_type(field_id) == "names":
        return [distinct] if distinct else []
    return distinct


def value_key(field_id: str, value: Any) -> str:
    """comparable_key of a stored decision value."""
    return comparable_key(value)


def _officer_key(field_id: str, officer_value: Any) -> Optional[str]:
    """
    comparable_key of an officer value as a decision would store it
    (validate_value normalises it, e.g. a phone number to +91...); None when
    it is not a valid value for the field, which then equals nothing.
    """
    try:
        return comparable_key(validate_value(field_id, officer_value))
    except FieldReviewError:
        return None


def _decision_view(db: Session, ctx: ReviewContext, decision: FieldDecision) -> Dict[str, Any]:
    validity, review_reason = validity_in(ctx, decision)
    officer = db.get(Officer, decision.decided_by_officer_id)
    source_version = db.query(Transcript.version_number).filter(
        Transcript.id == decision.source_transcript_id).scalar()
    field = ctx.fields.get(decision.field_id) if ctx.fields else None
    return {
        "id": str(decision.id), "revision": decision.revision, "action": decision.action,
        "value": decision.value, "evidence": decision.evidence, "reason": decision.reason,
        "phone_owner_confirmed": decision.phone_owner_confirmed,
        "decided_by": {"id": str(officer.id), "label": officer.label} if officer else None,
        "decided_at": isoformat_utc(decision.decided_at),
        "source_transcript_id": str(decision.source_transcript_id),
        "source_version_number": source_version,
        "extractor_version": decision.extractor_version,
        "validity": validity, "review_reason": review_reason,
        "ai_candidates_changed": validity == "current" and ctx.usable
                                 and ai_candidates_changed(decision, field),
        "history_count": len(ctx.history.get(decision.field_id, [])),
    }


def _field_view(db: Session, ctx: ReviewContext, spec, required: set,
                current: Dict[str, FieldDecision]) -> Dict[str, Any]:
    field = ctx.fields.get(spec.field_id) if ctx.fields else None
    decision = current.get(spec.field_id)
    decision_view = _decision_view(db, ctx, decision) if decision else None
    candidates = [{
        "candidate_id": c["candidate_id"], "value": c["value"], "origin": c["origin"],
        "warnings": c["warnings"], "evidence": c["evidence"],
    } for c in (field or {}).get("candidates", [])]
    return {
        "field_id": spec.field_id, "item": spec.item, "section": section_of(spec.item),
        "label": spec.label, "source_class": spec.source, "type": field_type(spec.field_id),
        # None when assembly is not usable: no status is claimed then
        "status": field["status"] if field else None,
        "value": field["value"] if field else None,
        "origin": field["origin"] if field else None,
        "warnings": field["warnings"] if field else [],
        "candidates": candidates,
        "officer_values": field["officer_values"] if field else [],
        "officer_value_source": is_officer_sourced(decision) if decision else False,
        "required": spec.field_id in required,
        "not_stated_allowed": spec.field_id in NOT_STATED_FIELDS,
        "decision": decision_view,
        "revision": decision.revision if decision else None,
        "decided": decision_view is not None and decision_view["validity"] == "current",
    }


def readiness(ctx: ReviewContext, required: Sequence[str],
              current: Dict[str, FieldDecision], *, ignore_approved: bool = False) -> Dict[str, Any]:
    """
    Whether the fields could be approved now. Nothing is approved or stored.

    ``blocked_by`` names every reason, in this order: 'approved',
    'processing', the assembly state when it is not 'ok' ('stale',
    'reextract_required', 'no_extraction'), 'undecided_fields' (a required
    field without a decision), 'accused_details_undecided' (item 7 is
    required by an accused role and has no decision), 'needs_review' (any
    current decision that needs review, required or not).
    ``undecided`` lists the required fields without a current valid
    decision; ``needs_review`` every decision that needs review, with
    ``blocks_approval`` (needs_review_blocks): only the blocking ones count.
    """
    required_set = set(required)
    undecided, needs_review = [], []
    for field_id in required:
        if field_id not in current:
            undecided.append({"field_id": field_id, "label": CATALOGUE_BY_ID[field_id].label,
                              "why": "no_decision", "review_reason": None})
    for spec in FIELD_CATALOGUE:
        decision = current.get(spec.field_id)
        if decision is None:
            continue
        validity, reason = validity_in(ctx, decision)
        if validity == "needs_review":
            entry = {"field_id": spec.field_id, "label": spec.label, "why": "needs_review",
                     "review_reason": reason,
                     "blocks_approval": needs_review_blocks(spec.field_id, reason, required_set)}
            needs_review.append(entry)
            if spec.field_id in required_set:
                undecided.append(entry)
    undecided.sort(key=lambda entry: _CATALOGUE_ORDER[entry["field_id"]])
    blocked = []
    if ctx.approved and not ignore_approved:
        blocked.append("approved")
    if ctx.processing:
        blocked.append("processing")
    if not ctx.usable:
        blocked.append(ctx.state)
    missing = [u for u in undecided if u["why"] == "no_decision"]
    if any(u["field_id"] != ACCUSED_FIELD_ID for u in missing):
        blocked.append("undecided_fields")
    if any(u["field_id"] == ACCUSED_FIELD_ID for u in missing):
        blocked.append("accused_details_undecided")
    if any(entry["blocks_approval"] for entry in needs_review):
        blocked.append("needs_review")
    return {"ready": not blocked, "blocked_by": blocked, "undecided": undecided,
            "needs_review": needs_review}


_CATALOGUE_ORDER = {spec.field_id: index for index, spec in enumerate(FIELD_CATALOGUE)}


def review_state(db: Session, case_id: UUID) -> Optional[Dict[str, Any]]:
    """The field review state of a case (GET /api/fields/{case_id}), or None. Read-only."""
    ctx = load_context(db, case_id)
    if ctx is None:
        return None
    current = current_decisions(ctx.history)
    required_ids = required_field_ids(ctx.fields, ctx.accused_assigned)
    required = set(required_ids)
    fields = {spec.field_id: _field_view(db, ctx, spec, required, current) for spec in FIELD_CATALOGUE}
    sections = []
    for section in SECTIONS:
        ids = [spec.field_id for spec in FIELD_CATALOGUE if section_of(spec.item) == section]
        sections.append({"section": section, "title": SECTION_TITLES[section],
                         "fields": [fields[field_id] for field_id in ids]})
    return {
        "case_id": str(case_id),
        "state": ctx.state,
        "message": ctx.message,
        "approved": ctx.approved,
        "locked": ctx.approved,
        "processing": ctx.processing,
        "transcript_id": str(ctx.transcript.id) if ctx.transcript else None,
        "transcript_version": ctx.transcript.version_number if ctx.transcript else None,
        "extractor_version": ctx.extractor_version,
        "catalogue_version": CATALOGUE_VERSION,
        "sections": sections,
        "required_field_ids": required_ids,
        "unassigned_mentions": ctx.unassigned if ctx.usable else [],
        "people": [_person_view(person) for person in ctx.people],
        "approval": {**readiness(ctx, required_ids, current),
                     "content_sha256": _preview_sha256(db, ctx)},
        "snapshot": _snapshot_summary(db, case_id),
    }


def field_state(db: Session, case_id: UUID, field_id: str) -> Dict[str, Any]:
    """One field as review_state shows it, with the approval readiness."""
    state = review_state(db, case_id)
    field = next(f for s in state["sections"] for f in s["fields"] if f["field_id"] == field_id)
    return {"field": field, "approval": state["approval"]}


# ===================================================================== value validation

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
_YEAR = re.compile(r"[0-9]{4}")
_PHONE_SEPARATORS = re.compile(r"[\s-]")
_PHONE = re.compile(r"(?:\+91|0)?([0-9]{10})")
TEXT_MAX_LENGTH = 2000
REASON_MAX_LENGTH = 2000
QUOTE_MAX_LENGTH = 5000
NAMES_MAX = 50
AMOUNT_MAX = 10 ** 12


def _valid_date(value: str) -> bool:
    if not _DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _text(value: Any, what: str = "The value") -> str:
    if not isinstance(value, str):
        raise _invalid(f"{what} must be text.")
    value = unicodedata.normalize("NFC", value).strip()
    if not value:
        raise _invalid(f"{what} must not be blank.")
    if len(value) > TEXT_MAX_LENGTH:
        raise _invalid(f"{what} must be at most {TEXT_MAX_LENGTH} characters.")
    return value


def validate_value(field_id: str, value: Any) -> Any:
    """
    The value as it will be stored, or FieldReviewError (422). Never
    accepts an Aadhaar-like number, whatever the field.
    """
    kind = field_type(field_id)
    # The telephone format admits no twelve-digit number without "+91" (see
    # _value_holds_aadhaar); every other value is checked here.
    if kind != "phone" and _holds_aadhaar(value):
        raise _invalid(AADHAAR_MESSAGE.format(what="The value"))
    if kind == "text":
        return _text(value)
    if kind == "names":
        if isinstance(value, list):
            if not 1 <= len(value) <= NAMES_MAX:
                raise _invalid(f"Give between 1 and {NAMES_MAX} names.")
            names = [_text(item, "Each name") for item in value]
            return names
        return _text(value)
    if kind == "date":
        if not isinstance(value, str) or not _valid_date(value):
            raise _invalid("The value must be a calendar date written YYYY-MM-DD.")
        return value
    if kind == "time":
        if not isinstance(value, str) or not _TIME.fullmatch(value):
            raise _invalid("The value must be a 24-hour time written HH:MM (00:00 to 23:59).")
        return value
    if kind == "datetime":
        parts = value.split("T") if isinstance(value, str) else []
        if len(parts) != 2 or not _valid_date(parts[0]) or not _TIME.fullmatch(parts[1]):
            raise _invalid("The value must be a date and time written YYYY-MM-DDTHH:MM.")
        return value
    if kind in ("year", "date_or_year"):
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if isinstance(value, str) and _YEAR.fullmatch(value) and 1900 <= int(value) <= utc_now().year:
            return value
        if kind == "date_or_year" and isinstance(value, str) and _valid_date(value):
            return value
        raise _invalid("The value must be a year written YYYY" +
                       (" or a date written YYYY-MM-DD." if kind == "date_or_year" else "."))
    if kind == "amount":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or \
                not math.isfinite(value) or not 0 < value <= AMOUNT_MAX:
            raise _invalid("The value must be a positive amount in rupees.")
        return int(value) if float(value).is_integer() else value
    if kind == "phone":
        if not isinstance(value, str):
            raise _invalid("The value must be a 10-digit telephone number.")
        match = _PHONE.fullmatch(_PHONE_SEPARATORS.sub("", value))
        if not match:
            raise _invalid("The value must be a 10-digit telephone number "
                           "(optionally starting with +91 or 0).")
        return "+91" + match.group(1)
    raise AssertionError(kind)


def validate_reason(reason: Any, required: bool) -> Optional[str]:
    """The reason as it will be stored (None when absent and optional), or 422."""
    if reason is None or (isinstance(reason, str) and not reason.strip()):
        if required:
            raise _invalid("A reason is required for this decision.")
        return None
    if not isinstance(reason, str):
        raise _invalid("The reason must be text.")
    reason = unicodedata.normalize("NFC", reason).strip()
    if len(reason) > REASON_MAX_LENGTH:
        raise _invalid(f"The reason must be at most {REASON_MAX_LENGTH} characters.")
    if rules.contains_aadhaar(reason):
        raise _invalid(AADHAAR_MESSAGE.format(what="The reason"))
    return reason


def validate_evidence(text: str, evidence: Any) -> Dict[str, Any]:
    """
    {start, end, quote} checked against the current transcript ``text``:
    integer offsets with 0 <= start < end <= len(text), the quote exactly
    text[start:end] with no surrounding whitespace, touching no Aadhaar-like
    number of the transcript (verify.protected_spans, the C10 rule over the
    whole transcript) and holding none itself. 422 otherwise.
    """
    if not isinstance(evidence, dict):
        raise _invalid("Evidence must be {start, end, quote}.")
    start, end, quote = evidence.get("start"), evidence.get("end"), evidence.get("quote")
    if type(start) is not int or type(end) is not int or not isinstance(quote, str):
        raise _invalid("Evidence must be {start, end, quote} with integer offsets.")
    if not 0 <= start < end <= len(text):
        raise _invalid("Evidence offsets must satisfy 0 <= start < end <= the transcript length.")
    if len(quote) > QUOTE_MAX_LENGTH:
        raise _invalid(f"Evidence must be at most {QUOTE_MAX_LENGTH} characters.")
    if text[start:end] != quote:
        raise _invalid("The evidence quote is not the transcript text at those offsets.")
    if quote.strip() != quote:
        raise _invalid("Evidence must not start or end with whitespace.")
    if verify.overlaps_protected(start, end, verify.protected_spans(text)) or rules.contains_aadhaar(quote):
        raise _invalid(AADHAAR_MESSAGE.format(what="The evidence"))
    return {"start": start, "end": end, "quote": quote}


# ===================================================================== recording a decision

DECISION_KEYS = ("candidate_id", "source", "value", "evidence", "reason", "phone_owner_confirmed")
# Which request keys each action may carry (all others must be absent)
ACTION_KEYS = {
    "accept": {"candidate_id", "source", "reason", "phone_owner_confirmed"},
    "choose": {"candidate_id", "reason", "phone_owner_confirmed"},
    "edit": {"value", "evidence", "reason", "phone_owner_confirmed"},
    "manual": {"value", "evidence", "reason", "phone_owner_confirmed"},
    "not_stated": {"reason"},
    "reconfirm": {"evidence", "reason", "phone_owner_confirmed"},
}


def _resolve_candidate(field: Dict[str, Any], requested: Any) -> Dict[str, Any]:
    if not isinstance(requested, str) or not _CANDIDATE_ID.fullmatch(requested):
        raise _invalid("candidate_id must be a candidate ID of this field.")
    for candidate in field["candidates"]:
        if candidate["candidate_id"] == requested:
            return candidate
    raise _conflict(STALE_CANDIDATE_MESSAGE)


def _candidate_evidence(candidate: Dict[str, Any]) -> Dict[str, Any]:
    evidence = candidate["evidence"]
    return {"start": evidence["start"], "end": evidence["end"], "quote": evidence["quote"]}


def _stored_ai_field(field: Dict[str, Any]) -> Dict[str, Any]:
    """
    The assembled field as the decision keeps it, with Aadhaar-like numbers
    masked. Candidate IDs are kept exactly: each is a SHA-256 hex digest
    (candidate_id), not content, and ai_candidates_changed compares them with
    the current candidates' IDs. A digest can hold twelve decimal digits in a
    row ("621523838687..."), which the mask would otherwise change.
    """
    stored = _mask({
        "field_id": field["field_id"], "status": field["status"], "value": field["value"],
        "origin": field["origin"], "warnings": field["warnings"],
        "candidates": [{
            "candidate_id": c["candidate_id"], "value": c["value"], "origin": c["origin"],
            "warnings": c["warnings"], "evidence": c["evidence"],
        } for c in field["candidates"]],
        "officer_values": field["officer_values"],
    })
    for kept, candidate in zip(stored["candidates"], field["candidates"]):
        if _CANDIDATE_ID.fullmatch(candidate["candidate_id"]):
            kept["candidate_id"] = candidate["candidate_id"]
    return stored


@dataclass
class _Decided:
    value: Any
    evidence: Optional[Dict[str, Any]]
    reason: Optional[str]
    phone_owner_confirmed: Optional[bool]


def _decide(action: str, request: Dict[str, Any], field: Dict[str, Any], text: str,
            previous: Optional[FieldDecision],
            previous_validity: Optional[Tuple[str, Optional[str]]]) -> _Decided:
    """What the decision will store, from the request and the server's own field. 422/409 otherwise."""
    field_id = field["field_id"]
    candidates = field["candidates"]
    ai_values = _distinct_values(candidates)
    officer_values = officer_options(field_id, field["officer_values"])
    present = {key for key in DECISION_KEYS if request.get(key) is not None}
    unexpected = present - ACTION_KEYS[action]
    if unexpected:
        raise _invalid(f"A {action} decision does not take: {', '.join(sorted(unexpected))}.")

    value, evidence = None, None
    reason_required = False
    if action == "accept":
        source = request.get("source") or "candidate"
        if source == "candidate":
            if len(ai_values) != 1:
                raise _invalid("Accept needs exactly one AI value; this field has "
                               f"{len(ai_values)}. Use choose, edit or manual instead.")
            if request.get("candidate_id") is None:
                raise _invalid("Accept needs the candidate_id of the candidate accepted.")
            candidate = _resolve_candidate(field, request["candidate_id"])
            value, evidence = candidate["value"], _candidate_evidence(candidate)
            if _value_holds_aadhaar(field_id, value):
                raise _invalid(AADHAAR_MESSAGE.format(what="The value"))
            # Accepting the AI's value over a different officer value needs a reason
            reason_required = any(_officer_key(field_id, officer_value) != value_key(field_id, value)
                                  for officer_value in officer_values)
        else:
            if request.get("candidate_id") is not None:
                raise _invalid("Accepting the officer's value takes no candidate_id.")
            if len(officer_values) != 1:
                raise _invalid("Accepting the officer's value needs exactly one officer value; "
                               f"this field has {len(officer_values)}. Use edit or manual instead.")
            value = validate_value(field_id, officer_values[0])
    elif action == "choose":
        if len(ai_values) < 2:
            raise _invalid("Choose is for a field with conflicting AI values. Use accept instead.")
        if request.get("candidate_id") is None:
            raise _invalid("Choose needs the candidate_id of the candidate chosen.")
        candidate = _resolve_candidate(field, request["candidate_id"])
        value, evidence = candidate["value"], _candidate_evidence(candidate)
        if _value_holds_aadhaar(field_id, value):
            raise _invalid(AADHAAR_MESSAGE.format(what="The value"))
        reason_required = True
    elif action == "edit":
        if not (candidates or field["officer_values"] or (previous is not None and previous.value is not None)):
            raise _invalid("There is no value to edit for this field. Use manual instead.")
        if "value" not in present:
            raise _invalid("Edit needs the corrected value.")
        value = validate_value(field_id, request["value"])
        if request.get("evidence") is not None:
            evidence = validate_evidence(text, request["evidence"])
        reason_required = True
    elif action == "manual":
        if candidates:
            raise _invalid("This field has AI candidates. Use accept, choose or edit instead.")
        if "value" not in present:
            raise _invalid("Manual needs the value.")
        value = validate_value(field_id, request["value"])
        if request.get("evidence") is not None:
            evidence = validate_evidence(text, request["evidence"])
    elif action == "not_stated":
        if field_id not in NOT_STATED_FIELDS:
            raise _invalid("Only a field the extraction assesses from the informant's statement "
                           "can be marked not stated.")
        reason_required = bool(candidates or field["officer_values"])
    elif action == "reconfirm":
        if previous is None:
            raise _invalid("There is no decision to reconfirm for this field.")
        if previous_validity is None or previous_validity[0] != "needs_review":
            raise _invalid("Only a decision that needs review can be reconfirmed.")
        if previous_validity[1] != "transcript_changed":
            raise _invalid("The officer's value this decision accepted has changed or been removed. "
                           "Accept the current officer value, or edit the field.")
        value = previous.value
        if previous.evidence is not None:
            if request.get("evidence") is None:
                raise _invalid("Reconfirming this decision needs fresh evidence from the "
                               "current transcript.")
            evidence = validate_evidence(text, request["evidence"])
            if unicodedata.normalize("NFC", evidence["quote"]) != \
                    unicodedata.normalize("NFC", previous.evidence.get("quote", "")):
                raise _invalid("The current transcript does not say the same at that evidence. "
                               "Use edit to decide the field again.")
        else:
            if request.get("evidence") is not None:
                raise _invalid("This decision had no evidence; reconfirm it without evidence.")
            # A reconfirmed "not stated" still needs a reason beside AI candidates
            reason_required = value is None and bool(candidates or field["officer_values"])
    else:
        raise _invalid("Unknown action.")

    reason = validate_reason(request.get("reason"), reason_required)

    # Phone ownership: only the telephone field records it, and a number is
    # recorded as the informant's only when the officer confirms whose it is.
    confirmed = request.get("phone_owner_confirmed")
    if field_id != PHONE_FIELD_ID:
        if confirmed is not None:
            raise _invalid("phone_owner_confirmed applies to the telephone field only.")
    elif value is not None:
        if confirmed is not True:
            raise _invalid("Confirm that the telephone number belongs to the informant "
                           "(phone_owner_confirmed: true) before recording it.")
    elif confirmed is not None:
        raise _invalid("phone_owner_confirmed applies only when a number is recorded.")

    return _Decided(value=value, evidence=evidence, reason=reason,
                    phone_owner_confirmed=confirmed if field_id == PHONE_FIELD_ID and value is not None else None)


def _guard_case(ctx: ReviewContext) -> None:
    if ctx.approved:
        raise FieldReviewError(400, APPROVED_CASE_MESSAGE)
    if ctx.processing:
        raise FieldReviewError(409, PROCESSING_IN_PROGRESS_MESSAGE)


def record_decision(db: Session, officer: Officer, case_id: UUID, request: Dict[str, Any]) -> FieldDecision:
    """
    Store one decision as the next revision of its field, with its audit
    event, in one transaction. ``request`` is the validated request body
    (schemas.FieldDecisionCreate). FieldReviewError for a refused request
    (nothing stored).
    """
    ctx = load_context(db, case_id)
    if ctx is None:
        raise FieldReviewError(404, "Case not found")
    _guard_case(ctx)
    field_id, action = request["field_id"], request["action"]
    if field_id not in CATALOGUE_BY_ID:
        raise _invalid("field_id is not a field of the IIF-I catalogue.")
    if not ctx.usable:
        raise _conflict(ctx.message or "The fields of this case cannot be decided until its "
                                       "information has been extracted from the current transcript.")
    transcript = ctx.transcript
    if request["source_transcript_id"] != transcript.id:
        raise _conflict(TRANSCRIPT_CHANGED_MESSAGE)

    rows = ctx.history.get(field_id, [])
    previous = rows[-1] if rows else None
    if request["expected_revision"] != (previous.revision if previous else None):
        raise _conflict(REVISION_CONFLICT_MESSAGE)
    previous_validity = validity_in(ctx, previous) if previous else None

    field = ctx.fields[field_id]
    decided = _decide(action, request, field, transcript.text, previous, previous_validity)

    decision = FieldDecision(
        case_id=case_id, field_id=field_id, revision=(previous.revision if previous else 0) + 1,
        action=action, value=decided.value, evidence=decided.evidence,
        source_transcript_id=transcript.id, extractor_version=ctx.extractor_version,
        ai_field=_stored_ai_field(field), reason=decided.reason,
        phone_owner_confirmed=decided.phone_owner_confirmed,
        decided_by_officer_id=officer.id, decided_at=utc_now(),
    )
    try:
        db.add(decision)
        db.flush()
        # Checked again inside the write transaction (the flush takes SQLite's
        # write lock): nothing approved, corrected or re-extracted meanwhile.
        if is_approved(db, case_id):
            raise FieldReviewError(400, APPROVED_CASE_MESSAGE)
        current = get_current_transcript(db, case_id)
        if current is None or current.id != transcript.id:
            raise _conflict(TRANSCRIPT_CHANGED_MESSAGE)
        entity = db.query(Entity.extractor_version, Entity.extracted_at,
                          Entity.source_transcript_id).filter(Entity.case_id == case_id).first()
        if entity is None or (entity.extractor_version, entity.extracted_at, entity.source_transcript_id) != (
                ctx.extractor_version, ctx.extracted_at, transcript.id):
            raise _conflict(EXTRACTION_CHANGED_MESSAGE)

        details = {
            "decision_action": action, "revision": decision.revision,
            "has_evidence": decided.evidence is not None,
            "candidate_count": len(field["candidates"]),
            "reason_present": decided.reason is not None,
            "transcript_version": transcript.version_number,
            "extractor_version": ctx.extractor_version,
        }
        if previous is not None:
            details["previous_revision"] = previous.revision
        if decided.evidence is not None:
            details["evidence_start"] = decided.evidence["start"]
            details["evidence_end"] = decided.evidence["end"]
        if field_id == PHONE_FIELD_ID:
            details["phone_owner_confirmed"] = decided.phone_owner_confirmed
        audit.record(db, officer, f"field.{action}", case_id, field_id=field_id,
                     decision_id=decision.id, details=details)
        db.commit()
    except FieldReviewError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        # Only the expected refusals are reported as such: the case was
        # approved meanwhile, or a concurrent decision took this revision.
        # Anything else is unexpected and raised as it is (the route answers
        # with the generic 500 and logs only its type and location).
        if is_approved(db, case_id):
            raise FieldReviewError(400, APPROVED_CASE_MESSAGE) from None
        latest = db.query(func.max(FieldDecision.revision)).filter(
            FieldDecision.case_id == case_id, FieldDecision.field_id == field_id).scalar()
        if (latest or 0) != (previous.revision if previous else 0):
            raise _conflict(REVISION_CONFLICT_MESSAGE) from None
        raise
    except Exception:
        db.rollback()
        raise
    return decision


# ===================================================================== re-extraction

async def rerun_extraction(db: Session, officer: Officer, case_id: UUID) -> Dict[str, Any]:
    """
    Extract again from the current transcript version and store the result
    (services/entity_store.store_extraction, with the current extractor
    version) together with its ``extraction.rerun`` audit event, in one
    transaction. Field decisions are never touched: whether they still hold
    is decided when they are read (decision_validity).

    FieldReviewError: 404 case or transcript missing; 400 approved; 409
    processing, transcript changed meanwhile, or a concurrent first
    extraction. Any other failure is raised as it is, with nothing stored.
    """
    from services.entity_store import (
        ConcurrentExtractionError, TranscriptChangedError, store_extraction,
    )
    from services.extraction import extraction_service

    case = db.get(Case, case_id)
    if case is None:
        raise FieldReviewError(404, "Case not found")
    if is_approved(db, case_id):
        raise FieldReviewError(400, APPROVED_CASE_MESSAGE)
    if is_processing(db, case_id):
        raise FieldReviewError(409, PROCESSING_IN_PROGRESS_MESSAGE)
    source = get_current_transcript(db, case_id)
    if source is None:
        raise FieldReviewError(404, "Transcript not found for this case")
    source_id, source_version = source.id, source.version_number
    text, language = source.text, case.language.value
    # No transaction or snapshot is held open while the extraction runs
    db.rollback()

    extracted = await extraction_service.extract_entities(text=text, language=language)
    extracted_at = utc_now()

    try:
        store_extraction(db, case_id, source_id, extracted, extracted_at, commit=False)
    except TranscriptChangedError:
        raise _conflict("The transcript was corrected while the information was being "
                        "extracted. Nothing was stored; extract again.") from None
    except ConcurrentExtractionError:
        raise _conflict("Another extraction of this case was stored first. Nothing was "
                        "stored; reload the fields.") from None
    try:
        # The write lock is held since the store's flush
        if is_approved(db, case_id):
            raise FieldReviewError(400, APPROVED_CASE_MESSAGE)
        if is_processing(db, case_id):
            raise FieldReviewError(409, PROCESSING_IN_PROGRESS_MESSAGE)
        version = extracted.get("extractor_version")
        details = {"transcript_version": source_version}
        if isinstance(version, str):
            details["extractor_version"] = version
        audit.record(db, officer, "extraction.rerun", case_id, details=details)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"case_id": str(case_id), "transcript_id": str(source_id),
            "transcript_version": source_version,
            "extractor_version": extracted.get("extractor_version")}


# ===================================================================== snapshot payload (Stage 3)
#
# The approved snapshot is canonical JSON text (snapshot_canonical_json) of
# build_snapshot_payload(), stored in fir_snapshots.payload; content_sha256
# is the SHA-256 of exactly that UTF-8 text. The hashed content is the case
# and its approved data: schema, case id, catalogue and extractor versions,
# the source transcript (id, version, origin, SHA-256 of its exact text and
# its length), every catalogue field (final value from its current valid
# human decision, decision references, evidence with audio times) and the
# people with their roles. It does not include the approval time or the
# approving officer: those are the snapshot's own columns (approved_at,
# approved_by_officer_id), so the hash an officer previews before approving
# is the hash that is stored.

SNAPSHOT_SCHEMA = "casesync-fir-snapshot-v1"
AUDIO_TIME_DECIMALS = 3
SNAPSHOT_HASH_MISMATCH_MESSAGE = (
    "The fields changed after they were reviewed: the reviewed hash no longer matches. "
    "Reload the fields, review them again and approve. Nothing was changed."
)
SNAPSHOT_INTEGRITY_MESSAGE = (
    "The stored snapshot of this case failed its integrity check and is not returned."
)
_SHA256 = re.compile(r"[0-9a-f]{64}")


# Strings kept exactly as they are, by their path in the payload ('*' is any
# list index): an evidence quote is the exact transcript text[start:end], so
# normalising it would replace the source evidence with other text.
_EXACT_PATHS = {("fields", "*", "evidence", "quote")}


def _nfc_tree(value: Any, path: Tuple[str, ...] = ()) -> Any:
    """
    ``value`` with every string (keys too) NFC-normalised, except the
    strings at _EXACT_PATHS, which are kept exactly; only JSON types allowed.
    """
    if isinstance(value, str):
        return value if path in _EXACT_PATHS else unicodedata.normalize("NFC", value)
    if isinstance(value, dict):
        return {unicodedata.normalize("NFC", str(key)): _nfc_tree(item, path + (str(key),))
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_nfc_tree(item, path + ("*",)) for item in value]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("snapshot numbers must be finite")
        return value
    if value is None or isinstance(value, (bool, int)):
        return value
    raise TypeError(f"not a JSON value: {type(value).__name__}")


def snapshot_canonical_json(payload: Dict[str, Any]) -> str:
    """
    The canonical text of a snapshot payload: every string NFC except the
    evidence quotes (kept exactly, _EXACT_PATHS), keys sorted, compact
    separators, UTF-8 (ensure_ascii=False), finite numbers only.
    Preview, approval and verification all use exactly this function.
    """
    return json.dumps(_nfc_tree(payload), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _iso(value: Any) -> Optional[str]:
    return isoformat_utc(value) if value is not None else None


def _uuid_text(value: Any) -> Optional[str]:
    return str(value) if value is not None else None


def _person_view(person: CasePerson) -> Dict[str, Any]:
    """A person and its roles as stored (stable ids, assignment times); roles by role, then id."""
    roles = sorted(person.roles, key=lambda role: (role.role, str(role.id)))
    return {
        "id": str(person.id), "name": person.name, "origin": person.origin,
        "extracted_from_transcript_id": _uuid_text(person.extracted_from_transcript_id),
        "confirmed_against_transcript_id": _uuid_text(person.confirmed_against_transcript_id),
        "confirmed_at": _iso(person.confirmed_at),
        "confirmed_by_label": person.confirmed_by_label,
        "created_at": _iso(person.created_at),
        "roles": [{"id": str(role.id), "role": role.role, "person_id": str(person.id),
                   "assigned_at": _iso(role.created_at)} for role in roles],
    }


def _value_source(rows: List[FieldDecision], decision: FieldDecision) -> str:
    """Where the decided value came from, following reconfirmations back to what they reconfirm."""
    index = rows.index(decision)
    while rows[index].action == "reconfirm" and index > 0:
        index -= 1
    base = rows[index]
    if base.value is None:
        return "not_stated"
    if base.action in ("accept", "choose") and base.evidence is not None:
        return "ai_candidate_accepted_by_officer"
    if is_officer_sourced(base):
        return "officer_registration"
    return "officer_entry"


def _exact_slice(text: Optional[str], start: Any, end: Any, quote: Any) -> bool:
    """True when ``quote`` is exactly text[start:end], with valid integer offsets."""
    return (isinstance(text, str) and type(start) is int and type(end) is int
            and isinstance(quote, str) and 0 <= start < end <= len(text) and text[start:end] == quote)


def _rounded_time(time_value: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if time_value is None:
        return None
    return {"start": round(float(time_value["start"]), AUDIO_TIME_DECIMALS),
            "end": round(float(time_value["end"]), AUDIO_TIME_DECIMALS),
            "precision": time_value["precision"]}


def build_snapshot_payload(db: Session, ctx: ReviewContext) -> Dict[str, Any]:
    """
    The snapshot of the case as it is now (assembly must be usable). Every
    final value comes from the field's current, valid human decision; a
    field without one is 'undecided' (or 'needs_review') with value null.
    AI candidates are never final values themselves.
    """
    transcript = ctx.transcript
    current = current_decisions(ctx.history)
    required = set(required_field_ids(ctx.fields, ctx.accused_assigned))
    # Audio times from the immutable word and segment times of the current
    # version only (read-only reuse of assembly's timing); never interpolated
    timing = assembly._timing(db, ctx.case.id, transcript)
    versions = {row.id: row.version_number for row in db.query(Transcript.id, Transcript.version_number)
                .filter(Transcript.case_id == ctx.case.id)}

    fields = []
    for spec in FIELD_CATALOGUE:
        rows = ctx.history.get(spec.field_id, [])
        decision = current.get(spec.field_id)
        entry = {
            "field_id": spec.field_id, "item": spec.item, "label": spec.label,
            "source_class": spec.source, "type": field_type(spec.field_id),
            "required": spec.field_id in required,
            "history": [{"id": str(row.id), "revision": row.revision, "action": row.action}
                        for row in rows],
            "status": "undecided", "value": None, "decision": None, "evidence": None,
        }
        validity, review_reason = validity_in(ctx, decision) if decision is not None else (None, None)
        if decision is not None and validity != "current":
            # A removed officer value on a field that is not required is
            # approved as undecided: no value, no decision attributed
            entry["status"] = ("needs_review" if needs_review_blocks(spec.field_id, review_reason, required)
                               else "undecided")
        elif decision is not None:
            entry["status"] = "not_stated" if decision.value is None else "decided"
            entry["value"] = decision.value
            entry["decision"] = {
                "id": str(decision.id), "revision": decision.revision, "action": decision.action,
                "value_source": _value_source(rows, decision),
                "reason": decision.reason,
                "phone_owner_confirmed": decision.phone_owner_confirmed,
                "decided_by_officer_id": str(decision.decided_by_officer_id),
                "decided_at": _iso(decision.decided_at),
                "source_transcript_id": str(decision.source_transcript_id),
                "source_transcript_version": versions.get(decision.source_transcript_id),
                "extractor_version": decision.extractor_version,
            }
            if decision.evidence is not None:
                start, end = decision.evidence["start"], decision.evidence["end"]
                same_version = decision.source_transcript_id == transcript.id
                source_text = transcript.text if same_version else db.query(Transcript.text).filter(
                    Transcript.id == decision.source_transcript_id,
                    Transcript.case_id == ctx.case.id).scalar()
                if not _exact_slice(source_text, start, end, decision.evidence["quote"]):
                    raise SnapshotIntegrityError("decision evidence is not its transcript text")
                entry["evidence"] = {
                    "transcript_id": str(decision.source_transcript_id),
                    "transcript_version": versions.get(decision.source_transcript_id),
                    "start": start, "end": end, "quote": decision.evidence["quote"],
                    "audio_time": _rounded_time(verify.audio_time(start, end, **timing))
                    if same_version else None,
                }
        fields.append(entry)

    return {
        "schema": SNAPSHOT_SCHEMA,
        "case_id": str(ctx.case.id),
        "catalogue_version": CATALOGUE_VERSION,
        "extractor_version": ctx.extractor_version,
        "transcript": {
            "id": str(transcript.id), "version_number": transcript.version_number,
            "origin": str(getattr(transcript.origin, "value", transcript.origin)),
            "text_sha256": sha256_text(transcript.text), "text_length": len(transcript.text),
        },
        "required_field_ids": required_field_ids(ctx.fields, ctx.accused_assigned),
        "fields": fields,
        "people": [_person_view(person) for person in ctx.people],
    }


def _preview_sha256(db: Session, ctx: ReviewContext) -> Optional[str]:
    """The content_sha256 approval would store now; None when assembly is not usable or approved."""
    if not ctx.usable or ctx.approved:
        return None
    return sha256_text(snapshot_canonical_json(build_snapshot_payload(db, ctx)))


def _snapshot_summary(db: Session, case_id: UUID) -> Optional[Dict[str, Any]]:
    snapshot = db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).first()
    if snapshot is None:
        return None
    approver = db.get(Officer, snapshot.approved_by_officer_id)
    return {"id": str(snapshot.id), "content_sha256": snapshot.content_sha256,
            "approved_at": _iso(snapshot.approved_at),
            "approved_by": {"id": str(approver.id), "label": approver.label} if approver else None}


def approval_preview(db: Session, case_id: UUID) -> Optional[Dict[str, Any]]:
    """
    GET /api/fields/{case_id}/approval: readiness, the current decisions with
    their validity, required, undecided and needs_review fields, provenance,
    people and roles, and the content_sha256 approval would store. Read-only:
    no snapshot is created.
    """
    ctx = load_context(db, case_id)
    if ctx is None:
        return None
    current = current_decisions(ctx.history)
    required_ids = required_field_ids(ctx.fields, ctx.accused_assigned)
    decisions = []
    for spec in FIELD_CATALOGUE:
        decision = current.get(spec.field_id)
        if decision is not None:
            validity, reason = validity_in(ctx, decision)
            decisions.append({"field_id": spec.field_id, "decision_id": str(decision.id),
                              "revision": decision.revision, "action": decision.action,
                              "validity": validity, "review_reason": reason})
    return {
        "case_id": str(case_id), "state": ctx.state, "message": ctx.message,
        "approved": ctx.approved, "processing": ctx.processing,
        "transcript_id": str(ctx.transcript.id) if ctx.transcript else None,
        "transcript_version": ctx.transcript.version_number if ctx.transcript else None,
        "extractor_version": ctx.extractor_version, "catalogue_version": CATALOGUE_VERSION,
        "required_field_ids": required_ids,
        "accused_assigned": ctx.accused_assigned,
        "decisions": decisions,
        "people": [_person_view(person) for person in ctx.people],
        **readiness(ctx, required_ids, current),
        "content_sha256": _preview_sha256(db, ctx),
        "snapshot": _snapshot_summary(db, case_id),
    }


# ===================================================================== approval (Stage 3)

def _not_ready(ready: Dict[str, Any]) -> FieldReviewError:
    return FieldReviewError(422, {
        "message": "The fields cannot be approved yet. Nothing was changed.",
        "blocked_by": ready["blocked_by"],
        "undecided": ready["undecided"],
        "needs_review": ready["needs_review"],
    }, refusal_kind="not_ready")


def _blocking_field_ids(ready: Dict[str, Any]) -> List[str]:
    """Catalogue ids of the fields that keep a case from approval, in catalogue order."""
    ids = {u["field_id"] for u in ready["undecided"]}
    ids |= {n["field_id"] for n in ready["needs_review"] if n["blocks_approval"]}
    return sorted(ids, key=_CATALOGUE_ORDER.__getitem__)


def _ready_payload(db: Session, ctx: ReviewContext, *, ignore_approved: bool,
                   refusal: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """
    (canonical text, sha256) of the case's snapshot, or FieldReviewError if
    it may not be approved. A refusal the officer could act on is also
    described in ``refusal`` (kind and blocking field ids) for its audit.
    """
    if refusal is None:
        refusal = {}
    if not ctx.usable:
        refusal.update(kind="extraction_unusable")
        raise FieldReviewError(409, ctx.message or "The information of this case must be extracted "
                                                   "from the current transcript before it can be approved.",
                               refusal_kind="extraction_unusable")
    current = current_decisions(ctx.history)
    ready = readiness(ctx, required_field_ids(ctx.fields, ctx.accused_assigned), current,
                      ignore_approved=ignore_approved)
    if not ready["ready"]:
        # Processing is transient, not the officer's to fix: not a refusal
        if "processing" in ready["blocked_by"]:
            raise FieldReviewError(409, PROCESSING_IN_PROGRESS_MESSAGE)
        refusal.update(kind="not_ready", undecided_field_ids=_blocking_field_ids(ready))
        raise _not_ready(ready)
    text = snapshot_canonical_json(build_snapshot_payload(db, ctx))
    return text, sha256_text(text)


def approve(db: Session, officer: Officer, case_id: UUID, reviewed_sha256: Any) -> FIRSnapshot:
    """
    Approve the fields of a case: store the snapshot, set the case APPROVED
    and write ``approval.approved``, in one transaction, or do none of it.

    The snapshot is rebuilt on the server from the current valid human
    decisions, people and roles; it must hash to ``reviewed_sha256`` (the
    content_sha256 the officer reviewed), both before the write and again
    inside the write transaction. FieldReviewError: 404 unknown case; 400
    already approved; 409 processing, unusable extraction, a hash that does
    not match (the fields changed); 422 not ready (with the blocking fields)
    or a malformed hash. An unexpected database error is raised as it is.

    A refusal the officer could act on (REFUSAL_KINDS: not ready, hash
    mismatch, extraction not usable) is audited as ``approval.refused``
    after the approval transaction has been rolled back, in its own
    transaction (_record_refusal); nothing else is.
    """
    if not isinstance(reviewed_sha256, str) or not _SHA256.fullmatch(reviewed_sha256):
        raise _invalid("content_sha256 must be the 64-character hash of the reviewed fields.")
    ctx = load_context(db, case_id)
    if ctx is None:
        raise FieldReviewError(404, "Case not found")
    _guard_case(ctx)

    # Filled in, with the refusal kind, by every refusal that is audited
    refusal: Dict[str, Any] = {}
    transcript_version, extractor_version = None, ctx.extractor_version
    if ctx.transcript is not None:
        transcript_version = ctx.transcript.version_number

    def mismatch() -> FieldReviewError:
        refusal.update(kind="hash_mismatch")
        return FieldReviewError(409, SNAPSHOT_HASH_MISMATCH_MESSAGE, refusal_kind="hash_mismatch")

    try:
        text, digest = _ready_payload(db, ctx, ignore_approved=False, refusal=refusal)
        if digest != reviewed_sha256:
            raise mismatch()
        # Independent check of what is about to be stored
        if snapshot_canonical_json(json.loads(text)) != text or sha256_text(text) != reviewed_sha256:
            raise AssertionError("snapshot serialisation is not canonical")

        transcript_id = ctx.transcript.id
        snapshot = FIRSnapshot(
            case_id=case_id, payload=text, content_sha256=digest,
            source_transcript_id=transcript_id, extractor_version=extractor_version,
            catalogue_version=CATALOGUE_VERSION, approved_by_officer_id=officer.id,
            approved_at=utc_now(),
        )
        db.add(snapshot)
        ctx.case.status = CaseStatusEnum.APPROVED
        db.flush()
        # Inside the write transaction (the flush takes SQLite's write lock):
        # rebuild from what is stored now. Any change since the preview, or
        # since the first check (a decision, correction, extraction, person,
        # role or registration value), changes the hash and is refused.
        db.expire_all()
        fresh = load_context(db, case_id)
        if fresh.processing:
            raise FieldReviewError(409, PROCESSING_IN_PROGRESS_MESSAGE)
        if fresh.transcript is None or fresh.transcript.id != transcript_id \
                or fresh.extractor_version != extractor_version:
            raise mismatch()
        _, fresh_digest = _ready_payload(db, fresh, ignore_approved=True, refusal=refusal)
        if fresh_digest != reviewed_sha256:
            raise mismatch()
        audit.record(db, officer, "approval.approved", case_id, details={
            "content_sha256": digest, "transcript_version": transcript_version,
            "extractor_version": extractor_version,
        })
        db.commit()
    except FieldReviewError:
        db.rollback()
        if refusal.get("kind") in REFUSAL_KINDS:
            _record_refusal(db, officer, case_id, refusal, reviewed_sha256,
                            transcript_version, extractor_version)
        raise
    except IntegrityError:
        db.rollback()
        # Expected: another approval of this case was stored first
        if db.query(FIRSnapshot.id).filter(FIRSnapshot.case_id == case_id).first() is not None:
            raise FieldReviewError(400, APPROVED_CASE_MESSAGE) from None
        raise
    except Exception:
        db.rollback()
        raise
    return snapshot


def _record_refusal(db: Session, officer: Officer, case_id: UUID, refusal: Dict[str, Any],
                    reviewed_sha256: str, transcript_version: Optional[int],
                    extractor_version: Optional[str]) -> None:
    """
    Write ``approval.refused`` in its own transaction, after the approval
    transaction was rolled back (so it holds no snapshot or status change).
    Metadata only: the refusal kind, the blocking catalogue field ids, the
    versions and the reviewed hash (already format-checked). If it cannot
    be written it is rolled back and only the error type is logged: the
    refusal itself is answered unchanged.
    """
    details: Dict[str, Any] = {"refusal_kind": refusal["kind"], "content_sha256": reviewed_sha256}
    if refusal.get("undecided_field_ids"):
        details["undecided_field_ids"] = list(refusal["undecided_field_ids"])
    if transcript_version is not None:
        details["transcript_version"] = transcript_version
    if isinstance(extractor_version, str):
        details["extractor_version"] = extractor_version
    try:
        audit.record(db, officer, "approval.refused", case_id, details=details)
        db.commit()
    except Exception as error:
        db.rollback()
        logger.warning("The approval refusal of case %s could not be audited (%s)",
                       case_id, type(error).__name__)


def _evidence_intact(db: Session, case_id: UUID, snapshot: FIRSnapshot, payload: Dict[str, Any]) -> bool:
    """
    The stored evidence against the stored transcript versions (immutable,
    never rebuilt): the source version exists in this case, its exact text
    hashes to the payload's text_sha256 with the recorded length, and every
    evidence quote is exactly the text of its version at its offsets.
    """
    texts: Dict[str, Optional[str]] = {}

    def text_of(transcript_id: Any) -> Optional[str]:
        if transcript_id not in texts:
            try:
                key = UUID(str(transcript_id))
            except ValueError:
                return None
            texts[transcript_id] = db.query(Transcript.text).filter(
                Transcript.id == key, Transcript.case_id == case_id).scalar()
        return texts[transcript_id]

    source = text_of(str(snapshot.source_transcript_id))
    meta = payload["transcript"]
    if source is None or sha256_text(source) != meta["text_sha256"] or len(source) != meta["text_length"]:
        return False
    for field in payload["fields"]:
        evidence = field.get("evidence")
        if evidence is not None and not _exact_slice(text_of(evidence.get("transcript_id")),
                                                     evidence.get("start"), evidence.get("end"),
                                                     evidence.get("quote")):
            return False
    return True


def stored_snapshot(db: Session, case_id: UUID) -> Dict[str, Any]:
    """
    GET /api/fields/{case_id}/snapshot: the snapshot exactly as stored,
    never rebuilt from the current tables. Its payload is checked against
    its content_sha256 (and its own case, transcript, extractor and
    catalogue against the snapshot's columns) before it is returned; a
    failed check is a 500 with fixed text. 404 without a snapshot.
    """
    if db.get(Case, case_id) is None:
        raise FieldReviewError(404, "Case not found")
    snapshot = db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).first()
    if snapshot is None:
        raise FieldReviewError(404, "This case has no approved snapshot.")
    try:
        payload = json.loads(snapshot.payload)
        intact = (
            sha256_text(snapshot.payload) == snapshot.content_sha256
            and snapshot_canonical_json(payload) == snapshot.payload
            and payload.get("case_id") == str(case_id)
            and payload.get("transcript", {}).get("id") == str(snapshot.source_transcript_id)
            and payload.get("extractor_version") == snapshot.extractor_version
            and payload.get("catalogue_version") == snapshot.catalogue_version
            and _evidence_intact(db, case_id, snapshot, payload)
        )
    except (ValueError, TypeError, AttributeError, KeyError):
        intact = False
    if not intact:
        logger.error("Snapshot %s of case %s failed its integrity check", snapshot.id, case_id)
        raise FieldReviewError(500, SNAPSHOT_INTEGRITY_MESSAGE)
    approver = db.get(Officer, snapshot.approved_by_officer_id)
    return {
        "snapshot_id": str(snapshot.id), "case_id": str(case_id),
        "content_sha256": snapshot.content_sha256,
        "approved_at": _iso(snapshot.approved_at),
        "approved_by": {"id": str(approver.id), "label": approver.label} if approver else None,
        "source_transcript_id": str(snapshot.source_transcript_id),
        "extractor_version": snapshot.extractor_version,
        "catalogue_version": snapshot.catalogue_version,
        "payload": payload,
    }
