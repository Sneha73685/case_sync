"""
Officer Review Routes
Handles FIR review workflow: Edit, Review, Approve.
"""

from uuid import UUID, uuid4
from core.timeutils import format_utc_display, utc_now
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import desc, exists

from core.auth import current_officer
from database import get_db
from models.models import Case, FIRDraft, CaseStatusEnum, Entity, Officer, Transcript
from services.case_access import accessible_case_ids, add_owner
from services.case_files import delete_case_and_files
from services.case_status import (
    APPROVED_CASE_MESSAGE, ensure_not_approved, ensure_not_processing, is_approved, return_to_draft,
)
from services.entity_provenance import entity_response, fir_draft_response, is_stale_source
from services.transcript_versions import current_transcript_response
from schemas.schemas import (
    ReviewStatusUpdate, ReviewResponse, CaseResponse, CaseListItem, CaseListResponse,
    CaseDetailResponse, FIRDraftResponse, TranscriptResponse,
    DashboardStats, FIREditRequest, CaseRegistrationCreate, CaseRegistrationUpdate
)


router = APIRouter()

# The template draft's own workflow can no longer approve (M5): a case is
# approved only by field approval (C12), which stores the immutable snapshot
# and its audit event (POST /api/fields/{case_id}/approve).
LEGACY_APPROVAL_RETIRED_MESSAGE = (
    "A case is approved only through field review: review and decide its fields, then "
    "approve them (the approved FIR is stored as an immutable snapshot). The FIR draft "
    "itself cannot be approved. Nothing was changed."
)

STALE_DRAFT_MESSAGE = (
    "This FIR draft was not generated from the current transcript version (or its source "
    "is unknown), so it cannot be reviewed or approved. Re-extract the information from the "
    "current transcript and regenerate the draft, then review it again. Nothing was changed."
)


@router.put("/status/{case_id}", response_model=ReviewResponse)
async def update_case_status(
    case_id: str,
    status_update: ReviewStatusUpdate,
    db: Session = Depends(get_db),
    officer: Officer = Depends(current_officer)
):
    """
    Update case and FIR status.

    The officer recorded for a review, approval or rejection is the
    signed-in officer: their ID in ``*_by_officer_id`` and their "Name
    (BADGE)" label in ``reviewed_by`` / ``approved_by`` / ``rejected_by``.
    No officer name is read from the request.

    Status lifecycle of the template draft: DRAFT → REVIEWED, REVIEWED →
    DRAFT or REJECTED, REJECTED → DRAFT.

    APPROVED is refused (400, LEGACY_APPROVAL_RETIRED_MESSAGE): approval is
    only by field approval, POST /api/fields/{case_id}/approve, which checks
    readiness and the reviewed hash and stores the immutable snapshot, the
    APPROVED status and the audit event together. The models refuse any
    other approval as well (models.APPROVAL_INVARIANT).

    A draft can become REVIEWED only when it was generated from the
    current transcript version. A draft with older or unknown (NULL)
    provenance is refused with 409 and nothing changes: regenerate it from
    entities extracted from the current transcript, then review it again.

    Args:
        case_id: UUID of the case
        status_update: New status and optional notes
        officer: The signed-in officer (from the session)

    Returns:
        Status update confirmation
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Get case
    case = db.query(Case).filter(Case.id == case_uuid).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    new_status = status_update.status
    previous_status = case.status

    # A case that is final by any other record (an approved draft, or a C12
    # field snapshot) is final here too, whatever its status column says
    # (services/case_status.is_approved). A case whose status is APPROVED is
    # refused by the transition rules below, as before.
    if previous_status != CaseStatusEnum.APPROVED and is_approved(db, case_uuid):
        raise HTTPException(status_code=400, detail=APPROVED_CASE_MESSAGE)

    # Approval is never made here, whatever the draft's state: refused
    # before the draft is read, changing nothing. (An APPROVED case keeps
    # its invalid-transition answer below.)
    if new_status == CaseStatusEnum.APPROVED and previous_status != CaseStatusEnum.APPROVED:
        raise HTTPException(status_code=400, detail=LEGACY_APPROVAL_RETIRED_MESSAGE)

    # Get FIR draft
    fir_draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_uuid).first()
    if not fir_draft:
        raise HTTPException(
            status_code=404,
            detail="FIR draft not found. Please generate FIR first."
        )

    # Validate status transitions
    valid_transitions = {
        CaseStatusEnum.DRAFT: [CaseStatusEnum.REVIEWED],
        CaseStatusEnum.REVIEWED: [CaseStatusEnum.DRAFT, CaseStatusEnum.REJECTED],
        CaseStatusEnum.APPROVED: [],  # No transitions from APPROVED
        CaseStatusEnum.REJECTED: [CaseStatusEnum.DRAFT]  # Can return rejected to draft for corrections
    }

    if new_status not in valid_transitions.get(previous_status, []):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status transition from {previous_status.value} to {new_status.value}"
        )

    # A review is of a draft generated from the current transcript version,
    # never of one whose source is older or unknown.
    needs_current_source = new_status == CaseStatusEnum.REVIEWED
    if needs_current_source and is_stale_source(db, case_uuid, fir_draft.source_transcript_id):
        raise HTTPException(status_code=409, detail=STALE_DRAFT_MESSAGE)

    # Update case status
    case.status = new_status

    # Update FIR draft status and officer info
    fir_draft.status = new_status

    # reviewed_by names the reviewer of a draft that is REVIEWED. A draft
    # that goes back to DRAFT has no current review, so the name is cleared
    # (as when its text is edited). It is kept on APPROVED (the review the
    # approval rests on) and on REJECTED (the review that was rejected), and
    # nothing else (notes, approver) is touched.
    if new_status == CaseStatusEnum.DRAFT:
        fir_draft.reviewed_by = None
        fir_draft.reviewed_by_officer_id = None

    # rejected_by names the signed-in officer who performed this rejection,
    # independently of the reviewer, and is replaced on every rejection, so
    # an earlier rejection is never attributed to this one. It is kept
    # afterwards as history, and so is rejection_reason.
    if new_status == CaseStatusEnum.REJECTED:
        fir_draft.rejected_by = officer.label
        fir_draft.rejected_by_officer_id = officer.id
        # The notes sent with a rejection are its reason. They are stored in
        # their own field, which nothing but a rejection writes, so a later
        # note (an approval note, say) cannot replace them. Replaced on every
        # rejection; None when this rejection gave no reason, so an earlier
        # reason is never shown as this one's.
        notes = status_update.notes
        fir_draft.rejection_reason = notes if notes and notes.strip() else None

    # The reviewer is the signed-in officer, never a name sent by the
    # browser. (approved_by / approved_at of a draft are written by no route
    # any more: they hold only approvals made before field approval.)
    if new_status == CaseStatusEnum.REVIEWED:
        fir_draft.reviewed_by = officer.label
        fir_draft.reviewed_by_officer_id = officer.id

    if status_update.notes:
        fir_draft.officer_notes = status_update.notes

    # Checked again inside the write transaction (the flush takes SQLite's
    # write lock): a correction committed since the check above makes the
    # draft stale, and nothing is stored.
    db.flush()
    if needs_current_source and is_stale_source(db, case_uuid, fir_draft.source_transcript_id):
        db.rollback()
        raise HTTPException(status_code=409, detail=STALE_DRAFT_MESSAGE)

    db.commit()
    db.refresh(case)
    db.refresh(fir_draft)

    # Create response message
    status_messages = {
        CaseStatusEnum.REVIEWED: "FIR has been marked as reviewed",
        CaseStatusEnum.REJECTED: "FIR has been rejected and requires corrections",
        CaseStatusEnum.DRAFT: "FIR has been returned to draft status"
    }

    return ReviewResponse(
        success=True,
        case_id=case_uuid,
        previous_status=previous_status,
        new_status=new_status,
        updated_at=fir_draft.updated_at,
        message=status_messages.get(new_status, "Status updated")
    )


@router.put("/edit/{case_id}", response_model=FIRDraftResponse)
async def edit_fir_content(
    case_id: str,
    edit: FIREditRequest,
    db: Session = Depends(get_db)
):
    """
    Edit FIR content directly.
    Refused (400) once the case is approved. Changing the text returns a
    reviewed or rejected draft to DRAFT: it must be reviewed again.

    The FIR content and officer notes are accepted in the JSON request body
    only. They must never be sent as URL query parameters, because request
    URLs are written to server and proxy access logs.

    Args:
        case_id: UUID of the case
        edit: New FIR content and optional notes about the edit

    Returns:
        Updated FIR draft
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Get FIR draft
    fir_draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_uuid).first()

    if not fir_draft:
        raise HTTPException(status_code=404, detail="FIR draft not found")

    ensure_not_approved(db, case_uuid)

    content = edit.content
    officer_notes = edit.officer_notes

    # Changed text has not been reviewed: back to DRAFT
    if content != fir_draft.content:
        fir_draft.content = content
        return_to_draft(db, fir_draft)

    if officer_notes:
        existing_notes = fir_draft.officer_notes or ""
        timestamp = format_utc_display(utc_now(), seconds=False)
        fir_draft.officer_notes = f"{existing_notes}\n[{timestamp}] {officer_notes}".strip()

    db.commit()
    db.refresh(fir_draft)

    return fir_draft_response(db, fir_draft)


@router.get("/cases", response_model=CaseListResponse)
async def list_cases(
    status: Optional[CaseStatusEnum] = None,
    language: Optional[str] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    officer: Officer = Depends(current_officer)
):
    """
    List the cases the signed-in officer works on (owner or assigned;
    services/case_access.py), with optional filtering.

    Args:
        status: Filter by case status
        language: Filter by language (hi/en)
        skip: Pagination offset
        limit: Number of results

    Returns:
        List of cases with total count
    """
    from models.models import LanguageEnum

    query = db.query(Case).filter(Case.id.in_(accessible_case_ids(officer)))

    # Apply filters
    if status:
        query = query.filter(Case.status == status)

    if language:
        if language.lower() in ['hi', 'hindi']:
            query = query.filter(Case.language == LanguageEnum.HINDI)
        elif language.lower() in ['en', 'english']:
            query = query.filter(Case.language == LanguageEnum.ENGLISH)

    # Get total count
    total = query.count()

    # Apply pagination and ordering. Whether a transcript and a draft exist
    # is read in the same statement (correlated EXISTS), not per case.
    has_transcript = exists().where(Transcript.case_id == Case.id).label("has_transcript")
    has_fir_draft = exists().where(FIRDraft.case_id == Case.id).label("has_fir_draft")
    rows = (
        query.add_columns(has_transcript, has_fir_draft)
        .order_by(desc(Case.created_at)).offset(skip).limit(limit).all()
    )

    items = []
    for case, case_has_transcript, case_has_draft in rows:
        item = CaseListItem.model_validate(case)
        item.has_transcript = bool(case_has_transcript)
        item.has_fir_draft = bool(case_has_draft)
        items.append(item)

    return CaseListResponse(cases=items, total=total)


@router.post("/cases", response_model=CaseResponse, status_code=201)
async def register_case(
    registration: CaseRegistrationCreate,
    db: Session = Depends(get_db),
    officer: Officer = Depends(current_officer)
):
    """
    Register a case without audio.

    Creates only the case record, in DRAFT, with the internal Case ID
    (``id``) generated by the server. No transcript, entities or FIR draft
    are created: a recording can be added later with
    POST /api/upload/audio/{case_id}.

    ``language`` is provisional: when a recording is attached, it is
    replaced by the language set from the officer's declaration at upload
    (hi for hi and mixed, en for en), which is passed to the ASR engine;
    it is never detected from the recording.
    The signed-in officer becomes the case's owner (services/case_access.py).
    ``registered_at`` is set from the server clock. An
    official FIR number is stored only as entered; none is ever generated.
    """
    from models.models import LanguageEnum

    fields = registration.model_dump()
    fields["language"] = LanguageEnum(registration.language.value)
    now = utc_now()
    case = Case(
        id=uuid4(),
        **fields,
        status=CaseStatusEnum.DRAFT,
        created_at=now,
        updated_at=now,
        registered_at=now,
    )
    db.add(case)
    # Stored with the case, in the same transaction
    add_owner(db, officer, case)
    db.commit()
    db.refresh(case)
    return case


@router.patch("/case/{case_id}", response_model=CaseResponse)
async def update_registration(
    case_id: str,
    update: CaseRegistrationUpdate,
    db: Session = Depends(get_db)
):
    """
    Change the registration fields of a case.

    Only the fields present in the request are changed; an optional field
    sent as null is cleared. Language, status, identifiers and timestamps
    cannot be changed here.

    Refused, changing nothing:
    - 404 when the case does not exist;
    - 400 when the case is approved;
    - 409 once an FIR draft exists, because the draft was generated from
      the registration as it was then and is never changed silently.
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    case = db.query(Case).filter(Case.id == case_uuid).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    ensure_not_approved(db, case_uuid)

    has_draft = db.query(exists().where(FIRDraft.case_id == case_uuid)).scalar()
    if has_draft:
        raise HTTPException(
            status_code=409,
            detail="An FIR draft already exists for this case, so its registration "
                   "can no longer be changed. Nothing was changed."
        )

    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(case, field, value)

    # Checked again inside the write transaction (the flush takes SQLite's
    # write lock): an approval committed since the check above makes the
    # registration final, and nothing is stored.
    db.flush()
    if is_approved(db, case_uuid):
        db.rollback()
        raise HTTPException(status_code=400, detail=APPROVED_CASE_MESSAGE)
    db.commit()
    db.refresh(case)
    return case


@router.get("/case/{case_id}", response_model=CaseDetailResponse)
async def get_case_detail(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Get complete case details including transcript, entities, and FIR draft.

    Args:
        case_id: UUID of the case

    Returns:
        Complete case information
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Get case
    case = db.query(Case).filter(Case.id == case_uuid).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    # Get related data
    transcript = current_transcript_response(db, case_uuid)  # highest version number
    entity = db.query(Entity).filter(Entity.case_id == case_uuid).first()
    fir_draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_uuid).first()

    return CaseDetailResponse(
        case=CaseResponse.model_validate(case),
        transcript=transcript,
        entities=entity_response(db, entity) if entity else None,
        fir_draft=fir_draft_response(db, fir_draft) if fir_draft else None
    )


@router.get("/stats", response_model=DashboardStats)
async def get_dashboard_stats(
    db: Session = Depends(get_db),
    officer: Officer = Depends(current_officer)
):
    """
    Get dashboard statistics of the cases the signed-in officer works on.

    Returns:
        Case counts by status and language
    """
    from models.models import LanguageEnum

    def cases():
        return db.query(Case).filter(Case.id.in_(accessible_case_ids(officer)))

    total = cases().count()
    draft = cases().filter(Case.status == CaseStatusEnum.DRAFT).count()
    reviewed = cases().filter(Case.status == CaseStatusEnum.REVIEWED).count()
    approved = cases().filter(Case.status == CaseStatusEnum.APPROVED).count()
    rejected = cases().filter(Case.status == CaseStatusEnum.REJECTED).count()
    hindi = cases().filter(Case.language == LanguageEnum.HINDI).count()
    english = cases().filter(Case.language == LanguageEnum.ENGLISH).count()

    return DashboardStats(
        total_cases=total,
        draft_cases=draft,
        reviewed_cases=reviewed,
        approved_cases=approved,
        rejected_cases=rejected,
        hindi_cases=hindi,
        english_cases=english
    )


@router.delete("/case/{case_id}")
async def delete_case(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Delete a case and all its related data.
    Only allowed for DRAFT status cases.

    Args:
        case_id: UUID of the case to delete

    Returns:
        Success confirmation
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Get case
    case = db.query(Case).filter(Case.id == case_uuid).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    ensure_not_approved(db, case_uuid)
    ensure_not_processing(db, case_uuid)

    # Check if case can be deleted (only DRAFT cases)
    if case.status != CaseStatusEnum.DRAFT:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete case with status {case.status.value}. Only DRAFT cases can be deleted."
        )

    # Delete the case (cascade handles related rows) together with the files
    # that belong to this case only
    result = delete_case_and_files(db, case)

    return {
        "success": True,
        "message": f"Case {case_id[:8]} and all related data deleted successfully",
        **result
    }
