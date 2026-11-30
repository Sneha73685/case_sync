"""
Audio Upload Routes
Audio upload (queued for background transcription and extraction,
services/pipeline.py), transcript versions and case deletion.
"""

import logging
import os
from uuid import UUID, uuid4
from typing import Optional, Tuple
from fastapi import (
    APIRouter, BackgroundTasks, UploadFile, File, HTTPException, Depends, Form, Query, Response,
)
from sqlalchemy import update
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from core.auth import current_officer
from core.timeutils import utc_now
from database import get_db
from models.models import DECLARED_LANGUAGES, Case, LanguageEnum, Officer, ProcessingStatus
from services.audio import (
    AudioIntakeError, AudioProbe, StoredUpload, discard, find_ffprobe, probe_audio,
    save_upload_stream,
)
from schemas.schemas import (
    CaseResponse, ProcessingAcceptedResponse, TranscriptResponse, TranscriptRevisionCreate,
    TranscriptSegmentResponse, TranscriptSegmentsResponse, TranscriptVersionListResponse,
)
from services.transcript_versions import (
    AUTHOR_LABEL_MAX_LENGTH, CORRECTION_REASON_MAX_LENGTH,
    create_correction, current_transcript_response,
    get_current_transcript, get_first_transcript_version, get_transcript_version,
    list_transcript_versions, transcript_response,
)
from services.transcript_workspace import (
    segment_edit_problem, splice_segment_edits, version_segments,
)
from services import asr
from services.asr import AsrModelUnavailableError, AsrNotConfiguredError
from services.case_files import (
    AUDIO_EXTENSIONS, audio_path_for_case, converted_audio_path, delete_case_and_files,
)
from services.case_access import add_owner
from services.case_status import (
    APPROVED_CASE_MESSAGE, ensure_not_approved, ensure_not_processing,
)
from services.pipeline import (
    claim_for_new_recording, mark_queued, process_case, stored_audio_path,
)
from core.config import settings
from core.errors import internal_error

logger = logging.getLogger(__name__)


router = APIRouter()

PROCESSING_ACCEPTED_MESSAGE = (
    "Recording stored. Transcription and information extraction are running in the "
    "background; follow them with GET /api/cases/{case_id}/processing."
)

CASE_HAS_RECORDING_MESSAGE = (
    "This case already has a recording. Nothing was stored. A further recording "
    "cannot replace it or become a new transcript version."
)


# Every transcript correction (PUT and POST) must state why it was made (C9)
REASON_REQUIRED_MESSAGE = "A reason for the correction is required. Nothing was stored."

# ── Upload intake (C7) ──────────────────────────────────────────────────────

CONSENT_REQUIRED_MESSAGE = (
    "Confirm that the complainant consented to the recording (consent=true). "
    "Nothing was stored."
)
DECLARED_LANGUAGE_MESSAGE = (
    "Declare the language of the recording: hi (Hindi), en (English) or mixed. "
    "Nothing was stored."
)
ALLOWED_EXTENSIONS = list(AUDIO_EXTENSIONS)


def _intake_http_error(error: AudioIntakeError) -> HTTPException:
    """The API answer for a refused upload: the error's status and its safe
    message only. Only the stable code is logged; never a path or ffprobe output."""
    logger.info("Audio upload refused: %s", error.code)
    return HTTPException(status_code=error.status_code, detail=error.message)


def _declared_language(consent: Optional[str], declared_language: Optional[str]) -> str:
    """
    The officer's declarations, required before anything is stored: consent
    must be explicitly "true", and the language exactly hi, en or mixed.
    Returns the declared language. 422 otherwise.
    """
    if (consent or "").strip().lower() != "true":
        raise HTTPException(status_code=422, detail=CONSENT_REQUIRED_MESSAGE)
    if declared_language not in DECLARED_LANGUAGES:
        raise HTTPException(status_code=422, detail=DECLARED_LANGUAGE_MESSAGE)
    return declared_language


def _checked_extension(file: UploadFile) -> str:
    """The lower-case extension of an allowed audio file name, or 400. The
    name is used for nothing else: it is never stored. The extension is not
    proof of audio; the content is checked with ffprobe."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    file_ext = os.path.splitext(file.filename)[1].lower()
    if file_ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format. Allowed: {', '.join(ALLOWED_EXTENSIONS)}"
        )
    return file_ext


def _ensure_transcription_configured() -> None:
    """
    Fail clearly (before storing anything) if speech-to-text cannot run:
    Deepgram (the default engine) is not enabled (ENABLE_EXTERNAL_ASR) or
    has no key, or the deferred local engine, selected explicitly, has no
    model. Nothing is sent anywhere and readiness never loads a model.
    """
    try:
        asr.get_asr_adapter().ensure_ready()
    except AsrModelUnavailableError:
        # The hint (what to install) stays in the server log
        logger.warning("Audio upload refused: the local speech-to-text model is not installed "
                       "(see docs/architecture/local_asr_adapter.md)")
        raise HTTPException(
            status_code=503,
            detail="Speech-to-text is not configured on the server, so audio cannot be transcribed."
        )
    except AsrNotConfiguredError:
        # The configuration hint (which setting to add) stays in the server log
        logger.warning("Audio upload refused: external speech-to-text (Deepgram) is not enabled "
                       "(ENABLE_EXTERNAL_ASR=true) or DEEPGRAM_API_KEY is not configured")
        raise HTTPException(
            status_code=503,
            detail="Speech-to-text is not configured on the server, so audio cannot be transcribed."
        )


def resolve_ffprobe() -> str:
    """The ffprobe executable (FFPROBE_PATH, else found on PATH), or 503.
    Looked up per upload, never at startup: the application starts without it."""
    try:
        return settings.FFPROBE_PATH or find_ffprobe()
    except AudioIntakeError as error:
        raise _intake_http_error(error)


async def _accepted_upload(file: UploadFile, ffprobe: str) -> Tuple[StoredUpload, AudioProbe]:
    """
    Stream the upload into a private temporary file in UPLOAD_DIR (size
    limit, SHA-256) and check it with ffprobe (real audio in the container
    its extension states, 0 < duration <= MAX_AUDIO_DURATION_SECONDS). On
    success the caller owns the temporary file; on any refusal or error it
    has already been removed.
    """
    extension = os.path.splitext(file.filename or "")[1].lower()
    try:
        stored = await save_upload_stream(file, settings.UPLOAD_DIR,
                                          max_bytes=settings.MAX_UPLOAD_SIZE)
    except AudioIntakeError as error:
        raise _intake_http_error(error)
    except Exception as error:
        raise internal_error(logger, "Audio upload", error)

    try:
        probe = await run_in_threadpool(
            probe_audio, stored.path,
            max_duration_seconds=settings.MAX_AUDIO_DURATION_SECONDS, ffprobe_path=ffprobe,
            extension=extension)
    except AudioIntakeError as error:
        discard(stored.path)
        raise _intake_http_error(error)
    except Exception as error:
        discard(stored.path)
        raise internal_error(logger, "Audio upload", error)
    except BaseException:
        # Cancellation: still never leave the temporary file behind
        discard(stored.path)
        raise
    return stored, probe


def _place(temporary: str, final: str) -> None:
    """
    Give the accepted upload its case-specific name without ever replacing a
    file: a hard link fails with FileExistsError if ``final`` exists (a
    concurrent upload got there first). The temporary name is removed by the
    caller.
    """
    os.link(temporary, final)


def _intake_values(declared_language: str, officer_id: UUID, stored: StoredUpload,
                   probe: AudioProbe) -> dict:
    """The upload intake facts stored on the case (0011_upload_intake)."""
    return {
        "declared_language": declared_language,
        "recording_consent_at": utc_now(),
        "recording_consent_by": officer_id,  # from the session, never the request
        "audio_sha256": stored.sha256,
        "audio_duration_seconds": probe.duration_seconds,
    }


@router.post("/audio", response_model=ProcessingAcceptedResponse, status_code=202)
async def upload_audio(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(..., description="Audio file to transcribe"),
    consent: Optional[str] = Form(
        None, description="Must be true: the officer confirms the complainant consented to the recording"),
    declared_language: Optional[str] = Form(
        None, description="Language of the recording as declared by the officer: hi, en or mixed"),
    db: Session = Depends(get_db),
    officer: Officer = Depends(current_officer),
):
    """
    Upload a recording and create a NEW case for it (the audio-first
    workflow). To add the recording of a registered case, use
    POST /api/upload/audio/{case_id}.

    Required form fields besides ``file``: ``consent`` (true) and
    ``declared_language`` (hi, en or mixed). The officer who confirmed the
    consent is the signed-in officer.

    Accepts audio files in formats: wav, mp3, m4a, webm, ogg, flac, mp4. The
    file is streamed to a temporary file (never held in memory whole),
    hashed (SHA-256) and checked with ffprobe: it must be readable audio of
    more than 0 s and at most MAX_AUDIO_DURATION_SECONDS. The client's file
    name is never stored.

    The signed-in officer becomes the owner of the new case
    (services/case_access.py). The case is then created with processing
    status ``queued`` and the
    intake facts (declared language, consent time and officer, SHA-256,
    duration), and **202** is returned at once with ``case_id`` and
    ``processing_status``. Transcription (transcript version 1) and
    information extraction run in the background (services/pipeline.py);
    follow them with GET /api/cases/{case_id}/processing. The case language
    is provisional (English) until transcription sets it from the language
    declared by the officer, which is passed to the ASR engine (never
    detected from the recording); the declared language is kept separately.

    Refused before a case is created, leaving no file behind, in this order:
    missing consent or an invalid declared language (422); a missing or
    unsupported file name (400); speech-to-text not configured (503);
    ffprobe not available (503); a file over the size limit (413); an empty,
    damaged, truncated, non-audio or over-long file, or one whose content is
    not the format its extension states (422); an audio check that does not
    finish in time (503).

    Conversion to 16 kHz mono WAV happens later, in the background, before
    transcription.
    """
    language = _declared_language(consent, declared_language)
    file_ext = _checked_extension(file)
    _ensure_transcription_configured()
    ffprobe = resolve_ffprobe()
    officer_id = officer.id

    stored, probe = await _accepted_upload(file, ffprobe)

    # The stored audio is named after the case ID so that deleting a case can
    # locate exactly its own recording (the schema has no stored-path column).
    case_id = uuid4()
    file_path = audio_path_for_case(case_id, file_ext)
    placed = committed = False
    try:
        _place(stored.path, file_path)
        placed = True

        new_case = Case(id=case_id, language=LanguageEnum.ENGLISH,
                        **_intake_values(language, officer_id, stored, probe))
        mark_queued(new_case)
        db.add(new_case)
        # The signed-in officer owns the new case (services/case_access.py),
        # stored with it in the same transaction
        add_owner(db, officer, new_case)
        db.commit()
        committed = True
    except Exception as e:
        raise internal_error(logger, "Audio processing", e)
    finally:
        discard(stored.path)
        if not committed:
            db.rollback()
            # Nothing refers to the file: it is removed with the failed case
            if placed:
                discard(file_path)

    # No file name is passed: the transcript records the server's own name
    background_tasks.add_task(process_case, case_id)
    return ProcessingAcceptedResponse(
        message=PROCESSING_ACCEPTED_MESSAGE,
        case_id=case_id,
        processing_status=ProcessingStatus.QUEUED,
    )


@router.post("/audio/{case_id}", response_model=ProcessingAcceptedResponse, status_code=202)
async def upload_audio_to_case(
    case_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(..., description="Audio file to transcribe"),
    consent: Optional[str] = Form(
        None, description="Must be true: the officer confirms the complainant consented to the recording"),
    declared_language: Optional[str] = Form(
        None, description="Language of the recording as declared by the officer: hi, en or mixed"),
    db: Session = Depends(get_db),
    officer: Officer = Depends(current_officer),
):
    """
    Add the recording of an existing case (one registered without audio).

    Takes the same form fields and applies the same checks as POST
    /api/upload/audio. The accepted file is stored, the case is queued with
    the intake facts (declared language, consent time and officer, SHA-256,
    duration), and **202** is returned at once with ``case_id`` and
    ``processing_status``. The recording is then transcribed as the case's
    original transcript (version 1) and the information extracted, in the
    background, in the language declared by the officer, which is passed to
    the ASR engine (never detected from the recording); the case language
    set from it replaces the provisional language entered at registration.

    Refused, storing nothing:
    - 400 for a malformed case ID;
    - 404 when the case does not exist;
    - 400 when the case is approved;
    - 409 while the case is being processed;
    - 409 when the case already has a transcript or a recording, including
      when a concurrent upload for the same case got there first. A case has
      one recording: a second one cannot become version 2, which is
      reserved for human corrections;
    - then the same declaration, file and configuration errors as POST
      /api/upload/audio (422, 400, 503, 413).

    A case whose earlier recording was lost before it was transcribed
    (processing failed with ``audio_missing``) can be given its recording
    again; its intake facts then describe the new recording.
    """
    case_uuid = _case_uuid(case_id)

    case = db.query(Case).filter(Case.id == case_uuid).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    ensure_not_approved(db, case_uuid)
    ensure_not_processing(db, case_uuid)

    if get_current_transcript(db, case_uuid) is not None:
        raise HTTPException(status_code=409, detail=CASE_HAS_RECORDING_MESSAGE)
    if any(os.path.exists(audio_path_for_case(case_uuid, ext)) for ext in AUDIO_EXTENSIONS):
        raise HTTPException(status_code=409, detail=CASE_HAS_RECORDING_MESSAGE)

    language = _declared_language(consent, declared_language)
    file_ext = _checked_extension(file)
    _ensure_transcription_configured()
    ffprobe = resolve_ffprobe()
    officer_id = officer.id

    # End the read transaction: nothing is held while the upload is checked
    db.rollback()

    stored, probe = await _accepted_upload(file, ffprobe)
    file_path = audio_path_for_case(case_uuid, file_ext)

    try:
        # Never replaces a file. A concurrent upload for the same case with
        # the same extension that got here first wins; its file is not touched.
        _place(stored.path, file_path)
    except FileExistsError:
        raise HTTPException(status_code=409, detail=CASE_HAS_RECORDING_MESSAGE)
    except Exception as e:
        # A failed link creates nothing at file_path
        raise internal_error(logger, "Audio processing", e)
    finally:
        discard(stored.path)

    try:
        # One conditional UPDATE queues the case only if it still has no
        # recording and no processing: of two concurrent uploads (with
        # different extensions, so both files were placed) exactly one wins.
        # The winner's intake facts are written in the same transaction.
        claimed = claim_for_new_recording(db, case_uuid)
        if claimed:
            # A converted copy left from an earlier, lost recording describes
            # other audio: remove it before this recording can be processed.
            discard(converted_audio_path(case_uuid))
            db.execute(
                update(Case).where(Case.id == case_uuid)
                .values(**_intake_values(language, officer_id, stored, probe))
            )
            db.commit()
        else:
            db.rollback()
    except Exception as e:
        db.rollback()
        discard(file_path)
        raise internal_error(logger, "Audio processing", e)

    if not claimed:
        # Only this request's file is removed; the winner's stays.
        discard(file_path)
        raise HTTPException(status_code=409, detail=CASE_HAS_RECORDING_MESSAGE)

    # No file name is passed: the transcript records the server's own name
    background_tasks.add_task(process_case, case_uuid)
    return ProcessingAcceptedResponse(
        message=PROCESSING_ACCEPTED_MESSAGE,
        case_id=case_uuid,
        processing_status=ProcessingStatus.QUEUED,
    )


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
        description="Reason for the correction (required; not blank)"),
    db: Session = Depends(get_db)
):
    """
    Correct a transcript by storing a NEW version.

    No stored version is ever changed. The request must name the version it
    was based on (``base_version``); if that is no longer the current
    version the request is refused with 409 and nothing is stored.

    An approved case is refused with 400 and nothing is stored.

    A ``reason`` is required: a missing, empty or whitespace-only reason is
    refused with 422 and nothing is stored (checked after the approval and
    processing locks, so those still answer 400 and 409 first).

    The correction is recorded as made by an UNAUTHENTICATED person: this
    system has no authentication, and ``author_label`` is only what was
    typed. The identity-assurance value is set by the server and cannot be
    supplied.

    If ``text`` is exactly the current text, no version is created and the
    current version is returned with ``version_created`` = false.

    When a version is created, an existing FIR draft returns to DRAFT in the
    same transaction (its review no longer applies). The draft's text and
    the extracted entities are kept; both become stale by their provenance
    and must be regenerated and re-extracted before review or approval.
    """
    case_uuid = _case_uuid(case_id)

    # The transcript of an approved case is final: no further versions
    ensure_not_approved(db, case_uuid)
    ensure_not_processing(db, case_uuid)

    # Blank means empty or whitespace only. The text itself is never altered:
    # it is stored exactly as submitted.
    if not text.strip():
        raise HTTPException(status_code=422, detail="Transcript text must not be blank")

    # Every correction states why it was made (C9): the same rule as
    # POST /transcript/{case_id}/revisions. The reason is stored as given.
    if reason is None or not reason.strip():
        raise HTTPException(status_code=422, detail=REASON_REQUIRED_MESSAGE)

    # An empty label is "not given", not a value
    author_label = author_label if author_label and author_label.strip() else None

    try:
        outcome = create_correction(
            db, case_uuid, text, base_version,
            author_label=author_label, correction_reason=reason,
        )
    except Exception as e:
        raise internal_error(logger, "Transcript correction", e)

    if outcome.status == "no_transcript":
        raise HTTPException(status_code=404, detail="Transcript not found")

    if outcome.status == "approved":
        raise HTTPException(status_code=400, detail=APPROVED_CASE_MESSAGE)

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


STALE_CORRECTION_MESSAGE = (
    "The transcript has changed since the version this correction was based on. "
    "Nothing was stored. Reload the current version and correct that."
)


def _stale_correction(current_version: int) -> HTTPException:
    return HTTPException(
        status_code=409, detail=STALE_CORRECTION_MESSAGE,
        headers={"X-Current-Transcript-Version": str(current_version)},
    )


@router.get("/transcript/{case_id}/segments", response_model=TranscriptSegmentsResponse)
async def get_transcript_segments(
    case_id: str,
    version: Optional[int] = Query(
        None, ge=1, description="Version number; omit for the current version"),
    db: Session = Depends(get_db)
):
    """
    The timed segments of one transcript version, in time order (C9).
    ``version`` selects the version, as for GET /transcript/{case_id}.

    Version 1 (ASR_ORIGINAL) returns its stored segments. A correction
    returns the stored segments carried into its own text (``derived`` =
    true): times are the recording's, offsets point into the correction's
    text, and nothing is stored. A legacy transcript, or a version 1
    without stored segments, returns an empty list.

    ``has_recording`` says whether the case's recording is in storage, so
    the workspace offers playback only when GET /api/cases/{case_id}/audio
    can serve it. No path or file name is returned.
    """
    case_uuid = _case_uuid(case_id)
    current = get_current_transcript(db, case_uuid)
    if current is None:
        raise HTTPException(status_code=404, detail="Transcript not found")
    version_number = current.version_number if version is None else version
    selected = get_transcript_version(db, case_uuid, version_number)
    if selected is None:
        raise HTTPException(status_code=404, detail="Transcript version not found")

    segments = version_segments(db, case_uuid, version_number) or []
    return TranscriptSegmentsResponse(
        case_id=case_uuid,
        version_number=version_number,
        current_version=current.version_number,
        origin=selected.origin,
        derived=selected.origin == "HUMAN_CORRECTION",
        # Whether the recording is actually in storage (a legacy transcript can
        # name an audio file that was never kept); only the boolean is exposed
        has_recording=stored_audio_path(case_uuid) is not None,
        segments=[
            TranscriptSegmentResponse(
                index=s.index, start_seconds=s.start, end_seconds=s.end,
                char_start=s.char_start, char_end=s.char_end, text=s.text, flags=s.flags,
            )
            for s in segments
        ],
    )


@router.post("/transcript/{case_id}/revisions", response_model=TranscriptResponse,
             status_code=201)
async def create_transcript_revision(
    case_id: str,
    body: TranscriptRevisionCreate,
    response: Response,
    db: Session = Depends(get_db)
):
    """
    Correct a transcript from the transcript workspace (C9): store a NEW
    version made from ``base_version``, with a required ``reason``.

    Give either ``segment_edits`` (index and new text of each changed
    segment of the base version; every other character of the base text is
    kept exactly) or ``text`` (the complete new text, for a version without
    timed segments). No stored version or segment is changed; version 1
    stays exactly as stored.

    Answers 201 with the new version; 200 with ``version_created`` = false
    when the result equals the current text (nothing stored); 409 when
    ``base_version`` is not the current version (nothing stored); 400 for an
    approved case; 404 without a transcript; 422 for a missing or blank
    reason, blank text, or an invalid segment edit.

    As with every correction, an existing FIR draft returns to DRAFT and the
    extraction results become stale by their provenance. Nothing is
    extracted or regenerated automatically.
    """
    case_uuid = _case_uuid(case_id)

    ensure_not_approved(db, case_uuid)
    ensure_not_processing(db, case_uuid)

    if (body.segment_edits is None) == (body.text is None):
        raise HTTPException(
            status_code=422, detail="Give either segment_edits or text, not both and not neither.")

    current = get_current_transcript(db, case_uuid)
    if current is None:
        raise HTTPException(status_code=404, detail="Transcript not found")
    if body.base_version != current.version_number:
        raise _stale_correction(current.version_number)

    if body.text is not None:
        if not body.text.strip():
            raise HTTPException(status_code=422, detail="Transcript text must not be blank")
        new_text = body.text
    else:
        segments = version_segments(db, case_uuid, current.version_number) or []
        edits = [(edit.index, edit.text) for edit in body.segment_edits]
        problem = segment_edit_problem(segments, edits)
        if problem is not None:
            raise HTTPException(status_code=422, detail=problem)
        new_text = splice_segment_edits(current.text, segments, edits)

    author_label = body.author_label if body.author_label and body.author_label.strip() else None

    try:
        outcome = create_correction(
            db, case_uuid, new_text, body.base_version,
            author_label=author_label, correction_reason=body.reason,
        )
    except Exception as e:
        raise internal_error(logger, "Transcript revision", e)

    if outcome.status == "no_transcript":
        raise HTTPException(status_code=404, detail="Transcript not found")
    if outcome.status == "approved":
        raise HTTPException(status_code=400, detail=APPROVED_CASE_MESSAGE)
    if outcome.status == "stale":
        raise _stale_correction(outcome.current_version)

    created = outcome.status == "created"
    if not created:
        response.status_code = 200
    first = get_first_transcript_version(db, case_uuid)
    return transcript_response(outcome.version, first, outcome.current_version,
                               version_created=created)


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
    ensure_not_processing(db, case_uuid)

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
