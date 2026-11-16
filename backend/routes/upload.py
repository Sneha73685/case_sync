"""
Audio Upload Routes
Handles audio file upload and transcription using Whisper.
"""

import logging
import os
import shutil
from uuid import UUID, uuid4
from typing import Optional
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, Form, Query
from sqlalchemy.orm import Session

from database import get_db
from models.models import Case, Transcript, TranscriptOrigin, LanguageEnum
from schemas.schemas import (
    AudioUploadResponse, CaseResponse, TranscriptResponse, TranscriptVersionListResponse
)
from services.transcript_versions import (
    AUTHOR_LABEL_MAX_LENGTH, CORRECTION_REASON_MAX_LENGTH,
    build_asr_metadata, create_correction, current_transcript_response,
    get_current_transcript, get_first_transcript_version, get_transcript_version,
    list_transcript_versions, transcript_response,
)
from services.whisper_service import whisper_service, DeepgramNotConfiguredError
from services.case_files import audio_path_for_case, delete_case_and_files
from services.case_status import ensure_not_approved
from core.config import settings
from core.errors import internal_error

logger = logging.getLogger(__name__)


router = APIRouter()


@router.post("/audio", response_model=AudioUploadResponse)
async def upload_audio(
    file: UploadFile = File(..., description="Audio file to transcribe"),
    db: Session = Depends(get_db)
):
    """
    Upload audio file and transcribe using Whisper.

    Accepts audio files in formats: wav, mp3, m4a, webm, ogg, flac, mp4

    Returns:
    - case_id: Unique case identifier
    - transcript: Transcribed text
    - detected_language: Detected language (hi/en)
    """

    # Validate file type
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    # Check file extension
    file_ext = os.path.splitext(file.filename)[1].lower()
    allowed_extensions = ['.wav', '.mp3', '.m4a', '.webm', '.ogg', '.flac', '.mp4']

    if file_ext not in allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format. Allowed: {', '.join(allowed_extensions)}"
        )

    # Check file size (read content to check)
    file_content = await file.read()
    file_size = len(file_content)

    if file_size > settings.MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"File too large. Maximum size: {settings.MAX_UPLOAD_SIZE // (1024*1024)}MB"
        )

    # Reset file pointer
    await file.seek(0)

    # Fail clearly (before storing anything) if speech-to-text is not configured
    try:
        whisper_service.ensure_configured()
    except DeepgramNotConfiguredError:
        # The configuration hint (which setting to add) stays in the server log
        logger.warning("Audio upload refused: DEEPGRAM_API_KEY is not configured")
        raise HTTPException(
            status_code=503,
            detail="Speech-to-text is not configured on the server, so audio cannot be transcribed."
        )

    # The stored audio is named after the case ID so that deleting a case can
    # locate exactly its own recording (the schema has no stored-path column).
    case_id = uuid4()
    file_path = audio_path_for_case(case_id, file_ext)

    try:
        # Save uploaded file
        os.makedirs(settings.UPLOAD_DIR, exist_ok=True)

        with open(file_path, "wb") as buffer:
            buffer.write(file_content)

        # Transcribe audio using Whisper service
        transcription_result = await whisper_service.transcribe(file_path)

        transcript_text = transcription_result['text']
        detected_language = transcription_result['language']
        duration = transcription_result.get('duration', 0)

        # Map language code to enum
        language_enum = LanguageEnum.HINDI if detected_language == 'hi' else LanguageEnum.ENGLISH

        # Create Case record
        new_case = Case(
            id=case_id,
            language=language_enum
        )
        db.add(new_case)
        db.flush()  # Get the case ID

        # Create the original transcript: version 1, straight from the ASR
        # engine. This is the only place ASR_ORIGINAL is ever written. No
        # author or identity is recorded: no person produced this text.
        new_transcript = Transcript(
            case_id=new_case.id,
            version_number=1,
            origin=TranscriptOrigin.ASR_ORIGINAL,
            text=transcript_text,
            audio_filename=file.filename,
            duration_seconds=str(duration),
            asr_metadata=build_asr_metadata(transcription_result)
        )
        db.add(new_transcript)

        # Commit transaction
        db.commit()
        db.refresh(new_case)
        db.refresh(new_transcript)

        return AudioUploadResponse(
            success=True,
            message="Audio uploaded and transcribed successfully",
            case_id=new_case.id,
            transcript=transcript_text,
            detected_language=language_enum.value,
            audio_filename=file.filename,
            transcript_id=new_transcript.id,
            transcript_version=new_transcript.version_number
        )

    except Exception as e:
        # Rollback on error
        db.rollback()

        # Clean up uploaded file
        if os.path.exists(file_path):
            os.remove(file_path)

        raise internal_error(logger, "Audio processing", e)


def _case_uuid(case_id: str) -> UUID:
    try:
        return UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")


@router.get("/transcript/{case_id}", response_model=TranscriptResponse)
async def get_transcript(
    case_id: str,
    version: Optional[int] = Query(
        None, ge=1, description="Version number; omit for the current version"),
    db: Session = Depends(get_db)
):
    """
    Get the transcript of a case.

    Returns the current version (the highest version number) unless a
    specific ``version`` is requested. Earlier versions stay readable.
    """
    case_uuid = _case_uuid(case_id)

    current = get_current_transcript(db, case_uuid)
    if not current:
        raise HTTPException(status_code=404, detail="Transcript not found")

    selected = current
    if version is not None and version != current.version_number:
        selected = get_transcript_version(db, case_uuid, version)
        if not selected:
            raise HTTPException(status_code=404, detail="Transcript version not found")

    first = get_first_transcript_version(db, case_uuid)
    return transcript_response(selected, first, current.version_number)


@router.get("/transcript/{case_id}/versions", response_model=TranscriptVersionListResponse)
async def get_transcript_versions(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Complete version history of a case's transcript, oldest first.

    Each entry states its origin (ASR_ORIGINAL, HUMAN_CORRECTION or
    LEGACY_UNVERSIONED), the version it was made from, and whether it is the
    current version.
    """
    case_uuid = _case_uuid(case_id)

    versions = list_transcript_versions(db, case_uuid)
    if not versions:
        raise HTTPException(status_code=404, detail="Transcript not found")

    current_number = versions[-1].version_number
    return TranscriptVersionListResponse(
        case_id=case_uuid,
        current_version=current_number,
        total=len(versions),
        versions=[transcript_response(v, versions[0], current_number) for v in versions],
    )


@router.put("/transcript/{case_id}", response_model=TranscriptResponse)
async def correct_transcript(
    case_id: str,
    text: str = Form(..., description="Corrected transcript text"),
    base_version: int = Form(
        ..., ge=1,
        description="Version number the correction was based on (the version being corrected)"),
    author_label: Optional[str] = Form(
        None, max_length=AUTHOR_LABEL_MAX_LENGTH,
        description="Optional free-text label of whoever made the correction. Not an identity."),
    reason: Optional[str] = Form(
        None, max_length=CORRECTION_REASON_MAX_LENGTH,
        description="Optional reason for the correction"),
    db: Session = Depends(get_db)
):
    """
    Correct a transcript by storing a NEW version.

    No stored version is ever changed. The request must name the version it
    was based on (``base_version``); if that is no longer the current
    version the request is refused with 409 and nothing is stored.

    An approved case is refused with 400 and nothing is stored.

    The correction is recorded as made by an UNAUTHENTICATED person: this
    system has no authentication, and ``author_label`` is only what was
    typed. The identity-assurance value is set by the server and cannot be
    supplied.

    If ``text`` is exactly the current text, no version is created and the
    current version is returned with ``version_created`` = false.
    """
    case_uuid = _case_uuid(case_id)

    # The transcript of an approved case is final: no further versions
    ensure_not_approved(db, case_uuid)

    # Blank means empty or whitespace only. The text itself is never altered:
    # it is stored exactly as submitted.
    if not text.strip():
        raise HTTPException(status_code=422, detail="Transcript text must not be blank")

    # An empty label or reason is "not given", not a value
    author_label = author_label if author_label and author_label.strip() else None
    reason = reason if reason and reason.strip() else None

    try:
        outcome = create_correction(
            db, case_uuid, text, base_version,
            author_label=author_label, correction_reason=reason,
        )
    except Exception as e:
        raise internal_error(logger, "Transcript correction", e)

    if outcome.status == "no_transcript":
        raise HTTPException(status_code=404, detail="Transcript not found")

    if outcome.status == "stale":
        raise HTTPException(
            status_code=409,
            detail=(
                "The transcript has changed since the version this correction was based on. "
                "Nothing was stored. Reload the current version and correct that."
            ),
            headers={"X-Current-Transcript-Version": str(outcome.current_version)},
        )

    first = get_first_transcript_version(db, case_uuid)
    return transcript_response(
        outcome.version, first, outcome.current_version,
        version_created=(outcome.status == "created"),
    )


@router.delete("/audio/{case_id}")
async def delete_audio(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Delete audio file and case record.
    Only allowed if case is in DRAFT status.

    Args:
        case_id: UUID of the case
    """
    from models.models import CaseStatusEnum

    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Query case
    case = db.query(Case).filter(Case.id == case_uuid).first()

    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    ensure_not_approved(db, case_uuid)

    # Check if case can be deleted (only DRAFT status)
    if case.status != CaseStatusEnum.DRAFT:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete case that is not in DRAFT status"
        )

    # Delete case (cascades to transcript, entities, fir_draft) together with
    # the files that belong to this case only
    result = delete_case_and_files(db, case)

    return {"success": True, "message": "Case and associated data deleted", **result}
