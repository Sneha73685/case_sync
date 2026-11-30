"""
FIR Generation Routes
Handles FIR draft generation from extracted entities.
"""

import logging
from typing import Optional
from uuid import UUID
from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session

from database import get_db
from models.models import Case, Entity, FIRDraft, CaseStatusEnum
from schemas.schemas import (
    FIRDraftResponse, FIRDraftUpdate, FIRGenerateRequest, FIRGenerateResponse
)
from services.fir_service import fir_service
from services.case_status import ensure_not_approved, ensure_not_processing, return_to_draft
from services.entity_provenance import fir_draft_response, is_stale_source
from core.errors import internal_error

logger = logging.getLogger(__name__)


router = APIRouter()

STALE_ENTITIES_MESSAGE = (
    "The extracted information was not extracted from the current transcript version "
    "(or its source is unknown). Re-extract it from the current transcript, then generate "
    "the FIR draft. Nothing was changed."
)


def _generate_and_store(
    case_id: str,
    request: Optional[FIRGenerateRequest],
    db: Session,
    replace_existing: bool
) -> FIRGenerateResponse:
    """
    Generate the FIR draft of a case and store it (shared by generate and
    regenerate, so both apply the same rules).

    - An approved case is never changed.
    - An existing draft is replaced only when ``replace_existing`` is set:
      a draft may carry an officer's edits, so only the explicit regenerate
      route overwrites one.
    - A replaced draft returns to DRAFT: the earlier review was of other text.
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

    existing_fir = db.query(FIRDraft).filter(FIRDraft.case_id == case_uuid).first()
    if existing_fir and not replace_existing:
        raise HTTPException(
            status_code=409,
            detail="An FIR draft already exists for this case. It was not replaced."
        )

    # Get entities
    entity = db.query(Entity).filter(Entity.case_id == case_uuid).first()
    if not entity:
        raise HTTPException(
            status_code=404,
            detail="Entities not found. Please run entity extraction first."
        )

    # The draft is generated only from entities extracted from the current
    # transcript version; its provenance is that version.
    source_id = entity.source_transcript_id
    if is_stale_source(db, case_uuid, source_id):
        raise HTTPException(status_code=409, detail=STALE_ENTITIES_MESSAGE)

    # Prepare entity data
    entities_data = {
        'person_names': list(entity.person_names or []),
        'locations': list(entity.locations or []),
        'dates': list(entity.dates or []),
        'incident': entity.incident or ''
    }

    # Prepare additional info from request
    additional_info = {}
    if request:
        if request.police_station:
            additional_info['police_station'] = request.police_station
        if request.complainant_name:
            additional_info['complainant_name'] = request.complainant_name
        if request.complainant_address:
            additional_info['complainant_address'] = request.complainant_address

    # Generate FIR using template service
    try:
        fir_content = fir_service.generate_fir_draft(
            case_id=str(case_uuid),
            entities=entities_data,
            language=case.language.value,
            additional_info=additional_info
        )
    except Exception as e:
        raise internal_error(logger, "FIR generation", e)

    # Draft, its provenance and case status are stored together, in one
    # transaction. Provenance is set only here, never by an edit.
    if existing_fir:
        existing_fir.content = fir_content
        existing_fir.source_transcript_id = source_id
        return_to_draft(db, existing_fir)
    else:
        db.add(FIRDraft(
            case_id=case_uuid,
            content=fir_content,
            status=CaseStatusEnum.DRAFT,
            source_transcript_id=source_id
        ))
        case.status = CaseStatusEnum.DRAFT

    # Checked again inside the write transaction (the flush takes SQLite's
    # write lock): a correction committed since the check above means the
    # draft would not be from the current version. Nothing is stored.
    db.flush()
    if is_stale_source(db, case_uuid, source_id):
        db.rollback()
        raise HTTPException(status_code=409, detail=STALE_ENTITIES_MESSAGE)
    db.commit()

    return FIRGenerateResponse(
        success=True,
        case_id=case_uuid,
        fir_content=fir_content,
        language=case.language.value,
        status=CaseStatusEnum.DRAFT
    )


@router.post("/generate/{case_id}", response_model=FIRGenerateResponse)
async def generate_fir(
    case_id: str,
    request: FIRGenerateRequest = None,
    db: Session = Depends(get_db)
):
    """
    Generate the first FIR draft of a case from its extracted entities.

    Uses template-based generation (no LLM hallucination).
    Template adapts to detected language (Hindi/English).

    A case that already has a draft is refused with 409 and nothing is
    changed: the draft may have been edited. Use the regenerate route to
    replace a draft deliberately. An approved case is refused with 400.

    Entities that were not extracted from the current transcript version
    (older or unknown provenance) are refused with 409: re-extract first.
    The draft records the transcript version it was generated from.

    Args:
        case_id: UUID of the case
        request: Optional additional info (police station, etc.)

    Returns:
        Generated FIR draft content
    """
    return _generate_and_store(case_id, request, db, replace_existing=False)


@router.get("/draft/{case_id}", response_model=FIRDraftResponse)
async def get_fir_draft(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Get FIR draft for a case.

    Args:
        case_id: UUID of the case

    Returns:
        FIR draft content and metadata
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Query FIR draft
    fir_draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_uuid).first()

    if not fir_draft:
        raise HTTPException(
            status_code=404,
            detail="FIR draft not found. Please generate FIR first."
        )

    return fir_draft_response(db, fir_draft)


@router.put("/draft/{case_id}", response_model=FIRDraftResponse)
async def update_fir_draft(
    case_id: str,
    fir_update: FIRDraftUpdate,
    db: Session = Depends(get_db)
):
    """
    Update FIR draft content.
    Allows officers to edit the generated FIR.

    Refused (400) once the case is approved. Changing the text returns a
    reviewed or rejected draft to DRAFT: it must be reviewed again.

    Args:
        case_id: UUID of the case
        fir_update: Updated FIR content

    Returns:
        Updated FIR draft
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Query FIR draft
    fir_draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_uuid).first()

    if not fir_draft:
        raise HTTPException(
            status_code=404,
            detail="FIR draft not found. Please generate FIR first."
        )

    ensure_not_approved(db, case_uuid)

    # Changed text has not been reviewed: back to DRAFT
    if fir_update.content != fir_draft.content:
        fir_draft.content = fir_update.content
        return_to_draft(db, fir_draft)

    if fir_update.officer_notes:
        fir_draft.officer_notes = fir_update.officer_notes

    db.commit()
    db.refresh(fir_draft)

    return fir_draft_response(db, fir_draft)


@router.post("/regenerate/{case_id}", response_model=FIRGenerateResponse)
async def regenerate_fir(
    case_id: str,
    request: FIRGenerateRequest = None,
    db: Session = Depends(get_db)
):
    """
    Regenerate FIR draft (overwrites existing, including any edits made to it).
    Use after entity corrections. The new draft is in DRAFT status and must
    be reviewed again. An approved case is refused with 400. Stale entities
    are refused with 409, as for generate; the draft's provenance is updated.

    Args:
        case_id: UUID of the case
        request: Optional additional info

    Returns:
        Regenerated FIR draft
    """
    return _generate_and_store(case_id, request, db, replace_existing=True)
