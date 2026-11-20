"""
Case Workflow Rules
The two rules every route that changes a case must apply the same way.

1. An approved case is final. Once the case or its FIR draft is APPROVED,
   nothing that belongs to it is changed, replaced or deleted. Reading it,
   and downloading its PDF, stays possible.
2. A review is a review of one exact draft text. When the text of a draft is
   changed or replaced, the earlier review (or rejection) no longer applies:
   the document returns to DRAFT and must be reviewed again before approval.
"""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models.models import Case, CaseStatusEnum, FIRDraft

APPROVED_CASE_MESSAGE = "This case is approved and can no longer be changed."


def is_approved(db: Session, case_id: UUID) -> bool:
    """True if the case or its FIR draft is APPROVED."""
    case_status = db.query(Case.status).filter(Case.id == case_id).scalar()
    draft_status = db.query(FIRDraft.status).filter(FIRDraft.case_id == case_id).scalar()
    return CaseStatusEnum.APPROVED in (case_status, draft_status)


def ensure_not_approved(db: Session, case_id: UUID) -> None:
    """Refuse a change to an approved case (HTTP 400). Call before changing anything."""
    if is_approved(db, case_id):
        raise HTTPException(status_code=400, detail=APPROVED_CASE_MESSAGE)


def return_to_draft(db: Session, fir_draft: FIRDraft) -> None:
    """
    Invalidate the earlier review of a draft whose text has changed.

    The draft and its case go back to DRAFT and the reviewer's name is
    cleared: nobody has reviewed the text as it now stands. The caller
    commits. Never called for an approved case (see ensure_not_approved).
    """
    fir_draft.status = CaseStatusEnum.DRAFT
    fir_draft.reviewed_by = None
    case = db.query(Case).filter(Case.id == fir_draft.case_id).first()
    if case is not None:
        case.status = CaseStatusEnum.DRAFT
