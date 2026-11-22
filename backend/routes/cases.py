"""
Case Processing Routes (C6, background processing)

- GET  /api/cases/{case_id}/processing  where the processing of the case's
  recording stands, with a fixed message for a failure
- POST /api/cases/{case_id}/retry       queue a failed case again

Both require a signed-in officer (router dependency in main.py); the POST
is also subject to the Origin check. The processing itself runs in the
background (services/pipeline.py), one case at a time.
"""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from core.timeutils import utc_now
from database import get_db
from models.models import Case, ProcessingStatus
from schemas.schemas import ProcessingAcceptedResponse, ProcessingStatusResponse
from services.case_status import ensure_not_approved
from services.pipeline import (
    AUDIO_MISSING, PROCESSING_ERROR_MESSAGES, claim_for_retry, process_case,
    processing_error_message, stored_audio_path,
)
from services.transcript_versions import get_first_transcript_version

router = APIRouter()

RETRY_ACCEPTED_MESSAGE = (
    "The case was queued again. Its processing resumes in the background; follow it "
    "with GET /api/cases/{case_id}/processing."
)
NOT_FAILED_MESSAGE = (
    "Only a case whose processing failed can be retried. Nothing was changed."
)


def _case_uuid(case_id: str) -> UUID:
    try:
        return UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")


def _status_response(case: Case) -> ProcessingStatusResponse:
    failed = case.processing_status == ProcessingStatus.FAILED.value
    code = case.processing_error_code if failed else None
    return ProcessingStatusResponse(
        case_id=case.id,
        processing_status=case.processing_status,
        processing_error_code=code,
        processing_error_message=processing_error_message(code),
        processing_attempts=case.processing_attempts,
        processing_updated_at=case.processing_updated_at,
    )


@router.get("/{case_id}/processing", response_model=ProcessingStatusResponse)
def get_processing_status(case_id: str, db: Session = Depends(get_db)):
    """
    The stored processing status of a case. ``processing_error_code`` and
    its fixed ``processing_error_message`` are given only while the status
    is ``failed``. Null fields mean "not recorded" (for example a case
    registered without a recording, or processed before the status existed).
    404 when the case does not exist.
    """
    case = db.query(Case).filter(Case.id == _case_uuid(case_id)).first()
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")
    return _status_response(case)


@router.post("/{case_id}/retry", response_model=ProcessingAcceptedResponse, status_code=202)
def retry_processing(case_id: str, background_tasks: BackgroundTasks,
                     db: Session = Depends(get_db)):
    """
    Queue a failed case again and return **202** with ``processing_status``
    ``queued``. Processing resumes where the case stands: extraction when it
    has transcript version 1, otherwise transcription of the stored
    recording.

    Refused, changing nothing (unless stated):
    - 404 when the case does not exist; 400 when it is approved;
    - 409 when its processing status is not ``failed`` (including a case
      that is queued or running, ready, or never processed), also when a
      concurrent retry queued it first;
    - 409 with the ``audio_missing`` message when it has no transcript and
      its recording cannot be found. The case's error code is then set to
      ``audio_missing``, so that its status says why; it stays ``failed``.
    """
    case_uuid = _case_uuid(case_id)
    case = db.query(Case).filter(Case.id == case_uuid).first()
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")

    ensure_not_approved(db, case_uuid)

    if case.processing_status != ProcessingStatus.FAILED.value:
        raise HTTPException(status_code=409, detail=NOT_FAILED_MESSAGE)

    needs_transcript = get_first_transcript_version(db, case_uuid) is None
    if needs_transcript and stored_audio_path(case_uuid) is None:
        if case.processing_error_code != AUDIO_MISSING:
            case.processing_error_code = AUDIO_MISSING
            case.processing_updated_at = utc_now()
            db.commit()
        raise HTTPException(status_code=409, detail=PROCESSING_ERROR_MESSAGES[AUDIO_MISSING])

    # One conditional UPDATE: of two concurrent retries exactly one queues it
    db.rollback()
    if not claim_for_retry(db, case_uuid):
        db.rollback()
        raise HTTPException(status_code=409, detail=NOT_FAILED_MESSAGE)
    db.commit()

    background_tasks.add_task(process_case, case_uuid)
    return ProcessingAcceptedResponse(
        message=RETRY_ACCEPTED_MESSAGE,
        case_id=case_uuid,
        processing_status=ProcessingStatus.QUEUED,
    )
