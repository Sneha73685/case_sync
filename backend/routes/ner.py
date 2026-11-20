"""
NER (Named Entity Recognition) Routes
Handles entity extraction from transcripts using multilingual BERT.
"""

import logging
from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import get_db
from models.models import Case, Entity
from schemas.schemas import (
    EntityResponse, EntityUpdate, NERExtractionRequest, NERExtractionResponse
)
from services.ner_service import ner_service
from services.entity_provenance import entity_response
from services.transcript_versions import get_current_transcript
from services.case_status import ensure_not_approved
from core.errors import internal_error

logger = logging.getLogger(__name__)


router = APIRouter()

CLIENT_TEXT_MESSAGE = (
    "Text cannot be supplied for extraction. Extraction always reads the current "
    "stored transcript; omit the text field. Nothing was extracted or changed."
)
TRANSCRIPT_CHANGED_MESSAGE = (
    "The transcript was changed while the extraction was running. The result was "
    "discarded and nothing was changed. Run the extraction again on the current version."
)
CONCURRENT_EXTRACTION_MESSAGE = (
    "Another extraction for this case was stored at the same time. This result was "
    "discarded. Reload the case to see the stored extraction."
)


@router.post("/extract/{case_id}", response_model=NERExtractionResponse)
async def extract_entities(
    case_id: str,
    request: NERExtractionRequest = None,
    db: Session = Depends(get_db)
):
    """
    Extract named entities from the current transcript version of a case.

    Uses multilingual BERT to extract:
    - Person names
    - Locations
    - Dates
    - Incident description

    The stored result records the exact transcript version it was made from
    (``source_transcript_id``) and when (``extracted_at``).

    Refused, changing nothing, checked in this order:
    - 422 when ``text`` is anything but omitted or null (including "" and
      whitespace), whatever the case ID or the state of the case;
    - 400 for a malformed case ID; 404 without a case;
    - 400 when the case is approved; 404 without a transcript;
    - 409 when the transcript is corrected while the extraction runs, or a
      concurrent first extraction of the case is stored first.

    Args:
        case_id: UUID of the case
        request: Optional body; ``text`` is not accepted

    Returns:
        Extracted entities stored in database, with their provenance
    """
    # Extraction reads only the stored transcript. Text supplied by the
    # client is refused, not ignored: entities from it would match no
    # version. Checked first, so the answer does not depend on the case.
    if request is not None and request.text is not None:
        raise HTTPException(status_code=422, detail=CLIENT_TEXT_MESSAGE)

    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Get case
    case = db.query(Case).filter(Case.id == case_uuid).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    ensure_not_approved(db, case_uuid)

    # The exact version extracted from: the current one (highest version
    # number). Its id is what the result is checked against and stored with.
    source = get_current_transcript(db, case_uuid)
    if not source:
        raise HTTPException(status_code=404, detail="Transcript not found for this case")
    source_id = source.id
    source_text = source.text
    language = case.language.value

    # End the read before the (possibly minutes-long) extraction, so that no
    # transaction or snapshot is held open while it runs. Nothing is pending.
    db.rollback()

    # Extract entities using NER service
    try:
        extracted = await ner_service.extract_entities(text=source_text, language=language)
    except Exception as e:
        raise internal_error(logger, "Entity extraction", e)

    # When the extraction finished and its result was prepared (server
    # clock, UTC, stored naive like every other timestamp column)
    extracted_at = datetime.now(timezone.utc).replace(tzinfo=None)

    entity = _store_extraction(db, case_uuid, source_id, extracted, extracted_at)

    return NERExtractionResponse(
        success=True,
        case_id=case_uuid,
        entities=entity_response(db, entity)
    )


def _store_extraction(db: Session, case_uuid: UUID, source_id: UUID,
                      extracted: dict, extracted_at: datetime) -> Entity:
    """
    Store an extraction result with its provenance, in one transaction, only
    if ``source_id`` is still the current transcript version.

    The entity row is written (flushed) first and the current version is
    checked afterwards, inside the same transaction. On SQLite the flush
    takes the database write lock, so no correction can be committed
    between the check and the commit: a correction stored at any time
    during the extraction is seen here, and the result is then discarded.

    Refused, storing nothing:
    - 409 when the transcript changed while the extraction ran;
    - 409 when this request was inserting the case's first entity row and a
      concurrent first extraction stored its row first (UNIQUE
      entities.case_id).
    Any other failure, including any integrity error while updating an
    existing row, is rolled back and reported as a generic 500.
    """
    inserting = False
    try:
        entity = db.query(Entity).filter(Entity.case_id == case_uuid).first()
        inserting = entity is None
        if inserting:
            entity = Entity(case_id=case_uuid)
            db.add(entity)

        entity.person_names = extracted['person_names']
        entity.locations = extracted['locations']
        entity.dates = extracted['dates']
        entity.incident = extracted['incident']
        entity.raw_entities = extracted.get('raw_entities', [])
        entity.source_transcript_id = source_id
        entity.extracted_at = extracted_at

        db.flush()

        current = get_current_transcript(db, case_uuid)
        if current is None or current.id != source_id:
            db.rollback()
            raise HTTPException(status_code=409, detail=TRANSCRIPT_CHANGED_MESSAGE)

        db.commit()
    except HTTPException:
        raise
    except IntegrityError as e:
        db.rollback()
        # Only the expected conflict is a 409: this request was inserting
        # the first row and another request has stored the case's row in
        # the meantime. Anything else (an update, or for example the case
        # deleted meanwhile) is not a concurrency conflict.
        if inserting and db.query(Entity.id).filter(Entity.case_id == case_uuid).first() is not None:
            raise HTTPException(status_code=409, detail=CONCURRENT_EXTRACTION_MESSAGE) from None
        raise internal_error(logger, "Entity extraction", e)
    except Exception as e:
        db.rollback()
        raise internal_error(logger, "Entity extraction", e)

    db.refresh(entity)
    return entity


@router.get("/entities/{case_id}", response_model=EntityResponse)
async def get_entities(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Get extracted entities for a case.

    Args:
        case_id: UUID of the case

    Returns:
        Stored entities for the case
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Query entities
    entity = db.query(Entity).filter(Entity.case_id == case_uuid).first()

    if not entity:
        raise HTTPException(
            status_code=404,
            detail="Entities not found. Please run entity extraction first."
        )

    return entity_response(db, entity)


@router.put("/entities/{case_id}", response_model=EntityResponse)
async def update_entities(
    case_id: str,
    entity_update: EntityUpdate,
    db: Session = Depends(get_db)
):
    """
    Update/correct extracted entities.
    Allows officers to fix NER mistakes.

    Args:
        case_id: UUID of the case
        entity_update: Updated entity values

    Returns:
        Updated entity record
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    ensure_not_approved(db, case_uuid)

    # Query entities
    entity = db.query(Entity).filter(Entity.case_id == case_uuid).first()

    if not entity:
        raise HTTPException(
            status_code=404,
            detail="Entities not found. Please run entity extraction first."
        )

    # Update only provided fields
    if entity_update.person_names is not None:
        entity.person_names = entity_update.person_names

    if entity_update.locations is not None:
        entity.locations = entity_update.locations

    if entity_update.dates is not None:
        entity.dates = entity_update.dates

    if entity_update.incident is not None:
        entity.incident = entity_update.incident

    db.commit()
    db.refresh(entity)

    return entity_response(db, entity)


@router.delete("/entities/{case_id}")
async def delete_entities(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Delete extracted entities for a case.
    Allows re-extraction with different settings.

    Args:
        case_id: UUID of the case
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    ensure_not_approved(db, case_uuid)

    # Query and delete entities
    entity = db.query(Entity).filter(Entity.case_id == case_uuid).first()

    if not entity:
        raise HTTPException(status_code=404, detail="Entities not found")

    db.delete(entity)
    db.commit()

    return {"success": True, "message": "Entities deleted successfully"}
