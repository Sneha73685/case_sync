"""
Case Processing Routes (C6, background processing)

- GET  /api/cases/{case_id}/processing  where the processing of the case's
  recording stands, with a fixed message for a failure
- POST /api/cases/{case_id}/retry       queue a failed case again
- GET  /api/cases/{case_id}/audio       the stored recording, with HTTP
  Range support, for the transcript workspace (C9)
- GET  /api/cases/{case_id}/extraction-staleness  whether extraction
  results or the FIR draft were made from an older transcript version (C9)
- GET    /api/cases/{case_id}/officers               the case's owner and assigned officers
- POST   /api/cases/{case_id}/officers               assign an officer (owner only)
- DELETE /api/cases/{case_id}/officers/{officer_id}  remove an assigned officer (owner only)
- POST   /api/cases/{case_id}/owner                  transfer the ownership (owner only)

Every route is reachable only by an officer of the case (services/case_access.py,
router dependency in main.py).

Both require a signed-in officer (router dependency in main.py); the POST
is also subject to the Origin check. The processing itself runs in the
background (services/pipeline.py), one case at a time.
"""

import os
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from core.auth import current_officer
from core.timeutils import utc_now
from database import get_db
from models.models import Case, Officer, ProcessingStatus
from schemas.schemas import (
    CaseOfficerAssign, ExtractionStalenessResponse, ProcessingAcceptedResponse,
    ProcessingStatusResponse,
)
from services import case_access
from services.case_status import ensure_not_approved
from services.pipeline import (
    AUDIO_MISSING, PROCESSING_ERROR_MESSAGES, claim_for_retry, process_case,
    processing_error_message, stored_audio_path,
)
from services.transcript_versions import get_first_transcript_version
from services.transcript_workspace import (
    RangeNotSatisfiable, extraction_staleness, parse_byte_range,
)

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


# ── Recording playback (C9) ─────────────────────────────────────────────────

NO_RECORDING_MESSAGE = "No recording is stored for this case."

# Media types of the stored recording, by the extension the upload kept
# (services/case_files.AUDIO_EXTENSIONS).
AUDIO_MEDIA_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
}
STREAM_CHUNK_BYTES = 64 * 1024


def _read_range(handle, start: int, length: int):
    """Yield ``length`` bytes of ``handle`` from ``start``; closes the file."""
    try:
        handle.seek(start)
        remaining = length
        while remaining > 0:
            chunk = handle.read(min(STREAM_CHUNK_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
    finally:
        handle.close()


@router.api_route("/{case_id}/audio", methods=["GET", "HEAD"])
def stream_case_audio(case_id: str, request: Request, db: Session = Depends(get_db)):
    """
    The case's stored recording, exactly as uploaded, for playback.

    Signed-in officers only (router dependency). The file is found by the
    case ID through the existing storage layout (services/case_files.py);
    no file name or path is accepted or returned.

    - No Range header: 200 with the whole file.
    - ``Range: bytes=first-last`` / ``bytes=first-`` / ``bytes=-suffix``:
      206 with ``Content-Range: bytes first-last/size``.
    - A range starting at or beyond the end of the file (or "-0"): 416 with
      ``Content-Range: bytes */size``.
    - A malformed Range header, another unit, or several ranges: ignored,
      200 with the whole file (RFC 9110 14.2).
    - 404 when the case does not exist or has no stored recording.

    Responses are ``Cache-Control: no-store``: a complaint recording is
    never kept by a shared or browser cache.
    """
    case_uuid = _case_uuid(case_id)
    if db.query(Case.id).filter(Case.id == case_uuid).first() is None:
        raise HTTPException(status_code=404, detail="Case not found")
    path = stored_audio_path(case_uuid)
    if path is None:
        raise HTTPException(status_code=404, detail=NO_RECORDING_MESSAGE)
    try:
        handle = open(path, "rb")
    except OSError:
        # Removed between the lookup and the opening
        raise HTTPException(status_code=404, detail=NO_RECORDING_MESSAGE)

    size = os.fstat(handle.fileno()).st_size
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
    }
    media_type = AUDIO_MEDIA_TYPES.get(os.path.splitext(path)[1].lower(),
                                       "application/octet-stream")
    try:
        byte_range = parse_byte_range(request.headers.get("range"), size)
    except RangeNotSatisfiable:
        handle.close()
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})

    if byte_range is None:
        status, start, length = 200, 0, size
    else:
        start, last = byte_range
        status, length = 206, last - start + 1
        headers["Content-Range"] = f"bytes {start}-{last}/{size}"
    headers["Content-Length"] = str(length)

    if request.method == "HEAD":
        handle.close()
        return Response(status_code=status, headers=headers, media_type=media_type)
    return StreamingResponse(_read_range(handle, start, length), status_code=status,
                             headers=headers, media_type=media_type)


@router.get("/{case_id}/extraction-staleness", response_model=ExtractionStalenessResponse)
def get_extraction_staleness(case_id: str, db: Session = Depends(get_db)):
    """
    Whether the stored extraction results (entities, extracted people) or
    the FIR draft were made from a transcript version other than the
    current one, compared by the stored transcript version identifiers.
    A result whose source is unknown is reported with ``source_version``
    null and is not counted as stale. Nothing is re-extracted.
    404 when the case does not exist or has no transcript.
    """
    case_uuid = _case_uuid(case_id)
    if db.query(Case.id).filter(Case.id == case_uuid).first() is None:
        raise HTTPException(status_code=404, detail="Case not found")
    result = extraction_staleness(db, case_uuid)
    if result is None:
        raise HTTPException(status_code=404, detail="Transcript not found")
    return ExtractionStalenessResponse(case_id=case_uuid, **result)


# ----------------------------------------------------------------- the case's officers

@router.get("/{case_id}/officers")
def get_case_officers(case_id: str, db: Session = Depends(get_db),
                      officer: Officer = Depends(current_officer)):
    """The case's owner and assigned officers, and whether the signed-in officer may change them."""
    return case_access.case_officers(db, officer, _case_uuid(case_id))


@router.post("/{case_id}/officers", status_code=201)
def assign_case_officer(case_id: str, body: CaseOfficerAssign, db: Session = Depends(get_db),
                        officer: Officer = Depends(current_officer)):
    """
    Assign an active officer (by badge ID) to the case: they may then work
    on it, review its fields and approve it. Owner only (403 otherwise);
    400 approved case; 409 already assigned; 422 no active officer with that
    badge ID. Audited (case.officer_assigned).
    """
    case_uuid = _case_uuid(case_id)
    case_access.assign(db, officer, case_uuid, body.badge_id)
    return case_access.case_officers(db, officer, case_uuid)


@router.delete("/{case_id}/officers/{officer_id}")
def unassign_case_officer(case_id: str, officer_id: str, db: Session = Depends(get_db),
                          officer: Officer = Depends(current_officer)):
    """
    Remove an assigned officer: the case no longer exists for them. Owner
    only (403 otherwise); 400 approved case; 404 not assigned; 409 the
    owner (transfer the ownership instead). Audited (case.officer_unassigned).
    """
    case_uuid = _case_uuid(case_id)
    case_access.unassign(db, officer, case_uuid, officer_id)
    return case_access.case_officers(db, officer, case_uuid)


@router.post("/{case_id}/owner")
def transfer_case_ownership(case_id: str, body: CaseOfficerAssign, db: Session = Depends(get_db),
                            officer: Officer = Depends(current_officer)):
    """
    Make another active officer the owner. The previous owner (the
    signed-in officer) no longer works on the case afterwards. Owner only
    (403 otherwise); 400 approved case; 409 already the owner; 422 no
    active officer with that badge ID. Audited (case.owner_transferred).
    """
    case_uuid = _case_uuid(case_id)
    case_access.transfer_ownership(db, officer, case_uuid, body.badge_id)
    return {"success": True, "case_id": str(case_uuid)}
