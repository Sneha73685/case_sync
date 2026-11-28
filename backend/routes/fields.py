"""
Field Review Routes (C12)

The IIF-I fields of a case, each with its AI candidates and evidence, and
the officer's decisions on them.

- GET  /api/fields/{case_id}            the field review state (read-only)
- POST /api/fields/{case_id}/decisions  one decision, as the next revision
- POST /api/fields/{case_id}/reextract  extract again from the current transcript
- GET  /api/fields/{case_id}/approval   approval readiness and the hash to approve (read-only)
- POST /api/fields/{case_id}/approve    approve: store the immutable snapshot
- GET  /api/fields/{case_id}/snapshot   the stored snapshot, hash-checked

Every route requires the signed-in officer (router dependency in main.py);
the write routes also take the officer from the session, never from the
request. The rules live in services/field_review.py.
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from core.auth import current_officer
from core.errors import internal_error
from database import get_db
from models.models import Officer
from schemas.schemas import FieldApprovalCreate, FieldDecisionCreate
from services import field_review
from services.field_review import FieldReviewError

logger = logging.getLogger(__name__)

router = APIRouter()


def _case_uuid(case_id: str) -> UUID:
    try:
        return UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")


@router.get("/{case_id}")
def get_field_review(case_id: str, db: Session = Depends(get_db)):
    """
    The field review state: assembly state, approval state, transcript and
    extractor versions, the catalogue version, the fields grouped by FIR
    section (status, AI candidates with candidate IDs and evidence, the
    current decision and whether it still holds, whether it is required),
    unassigned mentions and approval readiness. Nothing is written.

    When the stored extraction is stale or needs re-extraction, ``state``
    says so and no field has a status or candidates.
    """
    state = field_review.review_state(db, _case_uuid(case_id))
    if state is None:
        raise HTTPException(status_code=404, detail="Case not found")
    return state


@router.post("/{case_id}/decisions", status_code=201)
def create_field_decision(case_id: str, body: FieldDecisionCreate,
                          db: Session = Depends(get_db),
                          officer: Officer = Depends(current_officer)):
    """
    Record one decision on one field as its next revision, with its audit
    event. 400 approved case; 404 unknown case; 409 stale transcript,
    revision, candidate or extraction, or processing; 422 invalid decision.
    Returns the decided field and the approval readiness.
    """
    case_uuid = _case_uuid(case_id)
    try:
        decision = field_review.record_decision(db, officer, case_uuid, body.model_dump())
    except FieldReviewError:
        raise   # an HTTPException with fixed text
    except Exception as e:
        raise internal_error(logger, "Field decision", e)
    return {"decision_id": str(decision.id),
            **field_review.field_state(db, case_uuid, body.field_id)}


@router.post("/{case_id}/reextract")
async def reextract_fields(case_id: str, db: Session = Depends(get_db),
                           officer: Officer = Depends(current_officer)):
    """
    Extract the information again from the current transcript version and
    store it with the current extractor version, audited. Field decisions
    are kept as they are; those resting on an older transcript version are
    reported as needing review. 400 approved; 404 unknown case or no
    transcript; 409 processing, transcript corrected meanwhile, or a
    concurrent extraction.
    """
    case_uuid = _case_uuid(case_id)
    try:
        result = await field_review.rerun_extraction(db, officer, case_uuid)
    except FieldReviewError:
        raise   # an HTTPException with fixed text
    except Exception as e:
        raise internal_error(logger, "Entity extraction", e)
    return {"success": True, **result}


@router.get("/{case_id}/approval")
def get_approval_preview(case_id: str, db: Session = Depends(get_db)):
    """
    Whether the fields can be approved, and the content_sha256 approval
    would store: current decisions and their validity, required, undecided
    and needs_review fields (``blocked_by`` names each reason), transcript,
    extractor and catalogue versions, people and roles. Nothing is written.
    """
    preview = field_review.approval_preview(db, _case_uuid(case_id))
    if preview is None:
        raise HTTPException(status_code=404, detail="Case not found")
    return preview


@router.post("/{case_id}/approve", status_code=201)
def approve_fields(case_id: str, body: FieldApprovalCreate, db: Session = Depends(get_db),
                   officer: Officer = Depends(current_officer)):
    """
    Approve the case's fields as reviewed (``content_sha256`` from GET
    .../approval): the snapshot, the case's APPROVED status and the audit
    event are stored together, or nothing is. 400 already approved; 404
    unknown case; 409 processing, extraction not usable, or the fields
    changed since they were reviewed; 422 not ready (with the blocking
    fields) or a malformed hash.
    """
    case_uuid = _case_uuid(case_id)
    try:
        snapshot = field_review.approve(db, officer, case_uuid, body.content_sha256)
    except FieldReviewError:
        raise   # an HTTPException with fixed text
    except Exception as e:
        raise internal_error(logger, "Approval", e)
    return {"success": True, "snapshot_id": str(snapshot.id), "case_id": str(case_uuid),
            "content_sha256": snapshot.content_sha256,
            "approved_at": field_review.isoformat_utc(snapshot.approved_at),
            "approved_by": {"id": str(officer.id), "label": officer.label}}


@router.get("/{case_id}/snapshot")
def get_snapshot(case_id: str, db: Session = Depends(get_db)):
    """The approved snapshot exactly as stored, after checking its hash. 404 without one."""
    case_uuid = _case_uuid(case_id)
    try:
        return field_review.stored_snapshot(db, case_uuid)
    except FieldReviewError:
        raise   # an HTTPException with fixed text
