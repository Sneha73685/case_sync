"""
Transcript Provenance of Entities and FIR Drafts
How a stored extraction or FIR draft relates to its case's transcript versions.

Rules:
- The provenance of an extraction or draft is only what was stored with it
  (``source_transcript_id``). It is never inferred from timestamps, entity
  values, draft text or the latest request.
- A record is stale unless it names the current transcript version of its
  case. Unknown provenance (NULL) is stale. This is the only place that
  decides staleness.
"""

from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from models.models import Entity, FIRDraft, Transcript
from schemas.schemas import EntityResponse, FIRDraftResponse
from services.transcript_versions import get_current_transcript


def is_stale_source(db: Session, case_id: UUID, source_transcript_id: Optional[UUID]) -> bool:
    """
    True unless ``source_transcript_id`` is the current transcript version
    of the case. NULL, an older version, or a case without a transcript are
    all stale. Called inside a write transaction, it reads the version that
    transaction will commit against.
    """
    if source_transcript_id is None:
        return True
    current = get_current_transcript(db, case_id)
    return current is None or current.id != source_transcript_id


def entity_response(db: Session, entity: Entity) -> EntityResponse:
    """API representation of a stored extraction, with its provenance."""
    response = EntityResponse.model_validate(entity)

    source_id = entity.source_transcript_id
    if source_id is not None:
        # The composite foreign key guarantees the source is a version of
        # this same case; the case filter is repeated here regardless.
        response.source_version_number = (
            db.query(Transcript.version_number)
            .filter(Transcript.id == source_id, Transcript.case_id == entity.case_id)
            .scalar()
        )

    response.is_stale = is_stale_source(db, entity.case_id, source_id)
    return response


def fir_draft_response(db: Session, fir_draft: FIRDraft) -> FIRDraftResponse:
    """API representation of an FIR draft, with its transcript provenance."""
    response = FIRDraftResponse.model_validate(fir_draft)
    response.is_stale = is_stale_source(db, fir_draft.case_id, fir_draft.source_transcript_id)
    return response
