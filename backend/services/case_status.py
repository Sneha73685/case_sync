"""
Case Workflow Rules
The two rules every route that changes a case must apply the same way.

1. An approved case is final. Once the case or its FIR draft is APPROVED,
   or its fields have an approved snapshot (fir_snapshots), nothing that
   belongs to it is changed, replaced or deleted. Reading it, and
   downloading its PDF, stays possible.
2. A review is a review of one exact draft text. When the text of a draft is
   changed or replaced, the earlier review (or rejection) no longer applies:
   the document returns to DRAFT and must be reviewed again before approval.
3. While a case's recording is being processed (processing status queued,
   transcribing or extracting, as stored), nothing the processing reads or
   writes is changed: the case is not deleted, its transcript is not
   corrected, extraction and FIR generation are not run, and no other
   recording is attached. Refused with 409.
"""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models.models import ACTIVE_PROCESSING_STATUSES, Case, CaseStatusEnum, FIRDraft, FIRSnapshot

APPROVED_CASE_MESSAGE = "This case is approved and can no longer be changed."
PROCESSING_IN_PROGRESS_MESSAGE = (
    "The recording of this case is still being processed. Wait until processing "
    "has finished, then try again. Nothing was changed."
)


def is_approved(db: Session, case_id: UUID) -> bool:
    """
    True if the case or its FIR draft is APPROVED, or the case has an
    approved field snapshot (C12, 0014_field_review). The snapshot alone is
    enough: whatever the status columns say, a case whose fields were
    approved is final.
    """
    case_status = db.query(Case.status).filter(Case.id == case_id).scalar()
    draft_status = db.query(FIRDraft.status).filter(FIRDraft.case_id == case_id).scalar()
    if CaseStatusEnum.APPROVED in (case_status, draft_status):
        return True
    return db.query(FIRSnapshot.id).filter(FIRSnapshot.case_id == case_id).first() is not None


def ensure_not_approved(db: Session, case_id: UUID) -> None:
    """Refuse a change to an approved case (HTTP 400). Call before changing anything."""
    if is_approved(db, case_id):
        raise HTTPException(status_code=400, detail=APPROVED_CASE_MESSAGE)


def is_processing(db: Session, case_id: UUID) -> bool:
    """True if the stored processing status of the case is queued, transcribing or extracting."""
    status = db.query(Case.processing_status).filter(Case.id == case_id).scalar()
    return status in ACTIVE_PROCESSING_STATUSES


def ensure_not_processing(db: Session, case_id: UUID) -> None:
    """
    Refuse a change while the case is being processed (HTTP 409). Reads the
    persisted status, so it holds whatever process or request queued it.
    Call after ensure_not_approved (an approved case answers 400).
    """
    if is_processing(db, case_id):
        raise HTTPException(status_code=409, detail=PROCESSING_IN_PROGRESS_MESSAGE)


def return_to_draft(db: Session, fir_draft: FIRDraft) -> None:
    """
    Invalidate the earlier review of a draft whose text has changed.

    The draft and its case go back to DRAFT and the reviewer's name is
    cleared (label and officer ID): nobody has reviewed the text as it now
    stands. The caller commits. Never called for an approved case (see ensure_not_approved).
    """
    fir_draft.status = CaseStatusEnum.DRAFT
    fir_draft.reviewed_by = None
    fir_draft.reviewed_by_officer_id = None
    case = db.query(Case).filter(Case.id == fir_draft.case_id).first()
    if case is not None:
        case.status = CaseStatusEnum.DRAFT
