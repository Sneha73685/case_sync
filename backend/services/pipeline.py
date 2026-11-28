"""
Background processing of a case's recording (C6).

    queued ──▶ transcribing ──▶ extracting ──▶ ready
                    │                │
                    └──────▶ failed ◀┘   (with processing_error_code)

- One process-wide asyncio.Lock (PROCESSING_LOCK): one case is processed at
  a time. A case waiting for the lock stays ``queued``: nothing is written
  until the lock is held. The lock works for one server process (one
  uvicorn worker), which is how CaseSync runs.
- Background work uses its own database sessions (SessionLocal), one short
  transaction per step, so it does not depend on the request or the
  officer's session that started it, and no transaction is held open while
  the speech-to-text request or the extraction runs.
- Before transcription, the original recording is converted to a 16 kHz
  mono WAV copy, ``<case_id>.16k.wav`` (services/audio.convert_to_wav),
  within the ``transcribing`` stage; the speech-to-text service is given
  that copy. The original is only read, never changed or removed. A valid
  copy at least as new as the original is reused (a retry does not convert
  again); a missing, invalid or older one is made again from the original.
  Nothing of the upload checks (consent, size, duration, SHA-256) is
  repeated here.
- Transcription calls the configured ASR adapter (services/asr,
  get_asr_adapter(): local Faster-Whisper by default, C8) with the language
  forced from the case's declaration (hi -> hi, en -> en, mixed -> hi; a
  case recorded before declarations existed uses its stored language). Its
  result becomes transcript version 1 (ASR_ORIGINAL, no author: machine
  output) with its timed segments and words, stored in the same
  transaction as the move to ``extracting``. An existing version 1 is never
  replaced.
- Extraction calls services.extraction (C10) in a worker thread (the
  model blocks), without a recording date (none is stored, so relative
  dates stay unresolved), and stores the result through
  services.entity_store.store_extraction, linked to the transcript version
  it was made from, in the same transaction as the move to ``ready``. The
  result is a suggestion for the officer, like a manual extraction.
- A failed stage stores nothing of its own, sets ``failed`` with a stable
  code (PIPELINE_ERROR_CODES) and keeps the uploaded audio. No provider
  message, exception text or traceback reaches the processing status or
  the log; the log names only the exception type and code location.
- Resuming: process_case() starts with transcription when the case has no
  transcript version 1, and with extraction when it has one. A retry (a
  later C6 task) queues the case again and calls process_case().

Nothing in process_case() sets ``queued``: the caller does, in its own
transaction (mark_queued(), claim_for_new_recording() or claim_for_retry()),
before scheduling process_case() with FastAPI BackgroundTasks.

At startup, recover_interrupted() marks runs the server did not finish as
``failed`` / ``interrupted``.
"""

import asyncio
import logging
import os
from typing import Any, Dict, Optional, Tuple
from uuid import UUID

from sqlalchemy import and_, exists, or_, update
from sqlalchemy.exc import IntegrityError

from core.config import settings
from core.errors import describe_error_location
from core.timeutils import utc_now
from database import SessionLocal
from models.models import ACTIVE_PROCESSING_STATUSES, Case, ProcessingStatus, Transcript
from services.audio import (
    AudioConversionError, AudioConversionTimeoutError, ConversionToolsUnavailableError,
    convert_to_wav, is_valid_converted,
)
from services.case_files import AUDIO_EXTENSIONS, audio_path_for_case, converted_audio_path
from services.case_status import is_approved
from services.entity_store import ConcurrentExtractionError, TranscriptChangedError, store_extraction
from services.extraction import extraction_service
from services.transcript_versions import (
    case_language_for, get_current_transcript, get_first_transcript_version,
    new_original_transcript,
)
from services import asr
from services.asr import ASR_ERROR_CODES, AsrError, asr_language_for

logger = logging.getLogger(__name__)

# The one processing lock of this process. Created unbound: asyncio binds it
# to the event loop of its first contended use (the server's loop).
PROCESSING_LOCK = asyncio.Lock()

# Codes the pipeline itself adds to the speech-to-text codes
AUDIO_MISSING = "audio_missing"
EXTRACTION_FAILED = "extraction_failed"
INTERRUPTED = "interrupted"  # set at startup for a run the server did not finish
INTERNAL = "internal"
# Conversion to 16 kHz mono WAV (services/audio.py), before transcription
AUDIO_CONVERSION_FAILED = AudioConversionError.code
AUDIO_CONVERSION_TIMEOUT = AudioConversionTimeoutError.code
AUDIO_TOOLS_UNAVAILABLE = ConversionToolsUnavailableError.code
CONVERSION_ERROR_CODES = (AUDIO_CONVERSION_FAILED, AUDIO_CONVERSION_TIMEOUT, AUDIO_TOOLS_UNAVAILABLE)
PIPELINE_ERROR_CODES = ASR_ERROR_CODES + CONVERSION_ERROR_CODES + (
    AUDIO_MISSING, EXTRACTION_FAILED, INTERRUPTED, INTERNAL)

# The fixed text shown to the officer for each code (never provider or
# exception text). Every code has one; a test keeps them complete.
PROCESSING_ERROR_MESSAGES = {
    "asr_not_configured": "Speech-to-text is not configured on the server. Ask the administrator "
                          "to configure it, then retry.",
    "asr_auth": "The speech-to-text service refused the server's credentials. Ask the "
                "administrator to check them, then retry.",
    "asr_rate_limited": "The speech-to-text service is limiting requests. Retry in a few minutes.",
    "asr_provider": "The speech-to-text service returned an error or an unexpected answer. "
                    "Retry; if it fails again, the recording may not be readable.",
    "asr_timeout": "The speech-to-text service did not answer in time. Retry.",
    "asr_network": "The speech-to-text service could not be reached. Check the server's "
                   "connection, then retry.",
    "asr_empty": "No speech was recognised in the recording.",
    "asr_model_unavailable": "The speech-to-text model is not installed on the server. Ask the "
                             "administrator to install it, then retry.",
    "asr_engine": "The speech-to-text engine failed while transcribing. Retry; if it fails "
                  "again, the recording may not be readable.",
    AUDIO_MISSING: "The stored recording of this case could not be found, so it cannot be "
                   "transcribed.",
    AUDIO_CONVERSION_FAILED: "The recording could not be prepared for transcription; it may be "
                             "damaged. The original recording is kept. Retry; if it fails "
                             "again, the recording may not be readable.",
    AUDIO_CONVERSION_TIMEOUT: "Preparing the recording for transcription took too long. The "
                              "original recording is kept. Retry.",
    AUDIO_TOOLS_UNAVAILABLE: "The server cannot prepare recordings for transcription: its audio "
                             "tools (FFmpeg) are not available. Ask the administrator to install "
                             "them, then retry.",
    EXTRACTION_FAILED: "The information could not be extracted from the transcript. Retry.",
    INTERRUPTED: "Processing was interrupted because the server stopped. Retry.",
    INTERNAL: "Processing failed because of an internal error. Retry.",
}


def processing_error_message(code: Optional[str]) -> Optional[str]:
    """The fixed message for a stored error code; None when there is no code."""
    if code is None:
        return None
    return PROCESSING_ERROR_MESSAGES.get(code, PROCESSING_ERROR_MESSAGES[INTERNAL])


class _CaseGone(Exception):
    """The case no longer exists (deleted while it waited or ran)."""


def mark_queued(case: Case) -> None:
    """
    Put ``case`` in the queue: status ``queued``, no error, current time.
    The caller commits, and then schedules process_case(case.id). The
    attempt counter is not changed here: it counts started runs.
    """
    case.processing_status = ProcessingStatus.QUEUED.value
    case.processing_error_code = None
    case.processing_updated_at = utc_now()


def _no_transcript(case_id: UUID):
    return ~exists().where(Transcript.case_id == case_id)


def claim_for_new_recording(db, case_id: UUID) -> bool:
    """
    Queue a case for its first recording, in one conditional UPDATE: only a
    case with no transcript and no processing yet (status NULL), or one
    whose earlier recording went missing before it was transcribed
    (``failed`` / ``audio_missing``). Of two requests racing for the same
    case exactly one succeeds. The caller commits. True if claimed.
    """
    now = utc_now()
    claimed = db.execute(
        update(Case)
        .where(
            Case.id == case_id,
            _no_transcript(case_id),
            or_(
                Case.processing_status.is_(None),
                and_(Case.processing_status == ProcessingStatus.FAILED.value,
                     Case.processing_error_code == AUDIO_MISSING),
            ),
        )
        .values(processing_status=ProcessingStatus.QUEUED.value, processing_error_code=None,
                processing_updated_at=now, updated_at=now)
        .execution_options(synchronize_session=False)
    ).rowcount
    return claimed == 1


def claim_for_retry(db, case_id: UUID) -> bool:
    """
    Queue a failed case again, in one conditional UPDATE: only while its
    status is ``failed``, so of two retries exactly one succeeds. The attempt
    counter is not changed here (it counts started runs). The caller commits.
    """
    now = utc_now()
    claimed = db.execute(
        update(Case)
        .where(Case.id == case_id, Case.processing_status == ProcessingStatus.FAILED.value)
        .values(processing_status=ProcessingStatus.QUEUED.value, processing_error_code=None,
                processing_updated_at=now, updated_at=now)
        .execution_options(synchronize_session=False)
    ).rowcount
    return claimed == 1


def recover_interrupted() -> int:
    """
    At startup: every case left queued, transcribing or extracting by a
    server that stopped is marked ``failed`` / ``interrupted`` (with the
    current time), so that it can be retried. One UPDATE; nothing else about
    the case changes (``updated_at`` is kept as it is). Returns the number
    of cases marked.
    """
    table = Case.__table__
    with SessionLocal() as db:
        marked = db.execute(
            update(table)
            .where(table.c.processing_status.in_(ACTIVE_PROCESSING_STATUSES))
            .values(processing_status=ProcessingStatus.FAILED.value,
                    processing_error_code=INTERRUPTED,
                    processing_updated_at=utc_now(),
                    updated_at=table.c.updated_at)
        ).rowcount
        db.commit()
    return marked


def stored_audio_path(case_id: UUID) -> Optional[str]:
    """The stored recording of a case, or None when there is none."""
    for extension in AUDIO_EXTENSIONS:
        path = audio_path_for_case(case_id, extension)
        if os.path.isfile(path):
            return path
    return None


async def process_case(case_id: UUID, *, audio_filename: Optional[str] = None) -> Optional[str]:
    """
    Process the recording of a case under the processing lock, and return
    the final processing status (``ready`` or ``failed``), or None when
    nothing was done (the case no longer exists, or it is approved).

    ``audio_filename`` is recorded as the transcript's audio file name; by
    default the stored file's name. Never raises (except cancellation):
    every failure is recorded on the case.
    """
    async with PROCESSING_LOCK:
        try:
            return await _process(case_id, audio_filename)
        except _CaseGone:
            logger.info("Processing of case %s stopped: the case no longer exists", case_id)
            return None
        except Exception as error:
            logger.error("Processing of case %s failed: %s at %s",
                         case_id, type(error).__name__, describe_error_location(error))
            return _record_failure(case_id, INTERNAL)


async def _process(case_id: UUID, audio_filename: Optional[str]) -> Optional[str]:
    # 1. The lock is held: start the run. Resume where the case stands.
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        if case is None:
            raise _CaseGone()
        if is_approved(db, case_id):
            # An approved case is final; nothing about it is processed again
            logger.warning("Processing of case %s skipped: the case is approved", case_id)
            return None
        needs_transcript = get_first_transcript_version(db, case_id) is None
        stage = ProcessingStatus.TRANSCRIBING if needs_transcript else ProcessingStatus.EXTRACTING
        declared = case.declared_language
        stored_language = case.language.value if case.language is not None else None
        case.processing_status = stage.value
        case.processing_error_code = None
        case.processing_updated_at = utc_now()
        case.processing_attempts = (case.processing_attempts or 0) + 1
        db.commit()

    # 2. Transcription, only without a version 1. Each stage returns the
    # code of its failure, or None.
    if needs_transcript:
        failure = await _transcribe(case_id, audio_filename, declared, stored_language)
        if failure is not None:
            return _record_failure(case_id, failure)

    # 3. Extraction from the current transcript version
    failure = await _extract(case_id)
    if failure is not None:
        return _record_failure(case_id, failure)
    return ProcessingStatus.READY.value


def transcription_language(declared: Optional[str], stored_language: Optional[str]) -> Tuple[str, str]:
    """
    The language the engine is forced to, and where it came from: the
    officer's declaration (hi -> hi, en -> en, mixed -> hi), or, for a case
    recorded before declarations existed (NULL), the case's stored language
    (hi/en). Never auto-detected.
    """
    if declared is not None:
        return asr_language_for(declared), "declared"
    return ("hi" if stored_language == "hi" else "en"), "case_language"


async def _transcribe(case_id: UUID, audio_filename: Optional[str], declared: Optional[str],
                      stored_language: Optional[str]) -> Optional[str]:
    """Store version 1 and move to "extracting"; or return the failure code, storing nothing."""
    path = stored_audio_path(case_id)
    if path is None:
        return AUDIO_MISSING

    converted, failure = await _converted_recording(case_id, path)
    if failure is not None:
        return failure

    language, language_source = transcription_language(declared, stored_language)
    try:
        result = await asr.get_asr_adapter().transcribe(converted, language=language)
    except AsrError as error:
        # The codes are class attributes: only the type is used
        return type(error).code
    except FileNotFoundError:
        # Removed between the check above and the read
        return AUDIO_MISSING

    # Version 1 and the move to "extracting" in one transaction
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        if case is None:
            raise _CaseGone()
        if get_first_transcript_version(db, case_id) is None:
            db.add(new_original_transcript(
                case_id, result, audio_filename or os.path.basename(path),
                declared_language=declared, language_source=language_source))
            case.language = case_language_for(result)
        else:
            # Stored meanwhile by someone else: never replaced. This result
            # is discarded and extraction reads the stored transcript.
            logger.warning("Case %s already has transcript version 1; the new result was discarded",
                           case_id)
        _set_stage(case, ProcessingStatus.EXTRACTING)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # Deleted meanwhile (foreign key), or a version 1 committed
            # meanwhile (unique version number): nothing of this result is kept.
            case = db.get(Case, case_id)
            if case is None:
                raise _CaseGone() from None
            if get_first_transcript_version(db, case_id) is None:
                raise
            _set_stage(case, ProcessingStatus.EXTRACTING)
            db.commit()
    return None


def _reusable_conversion(converted: str, original: str) -> bool:
    """A complete 16 kHz mono WAV made from this original: valid, and not
    older than the original (a copy left from an earlier, lost recording is
    never reused)."""
    try:
        if os.path.getmtime(converted) < os.path.getmtime(original):
            return False
    except OSError:
        return False
    return is_valid_converted(converted)


async def _converted_recording(case_id: UUID, original: str) -> Tuple[Optional[str], Optional[str]]:
    """
    The 16 kHz mono WAV copy of ``original`` for transcription: reused when a
    valid one exists, made otherwise. Returns (path, None), or (None, code)
    with a conversion code or AUDIO_MISSING. ``original`` is never changed.
    """
    target = converted_audio_path(case_id)
    if await asyncio.to_thread(_reusable_conversion, target, original):
        return target, None
    try:
        await convert_to_wav(original, target, ffmpeg_path=settings.FFMPEG_PATH or None,
                             timeout_seconds=settings.AUDIO_CONVERSION_TIMEOUT_SECONDS)
    except FileNotFoundError:
        # The original was removed between the lookup and the conversion
        return None, AUDIO_MISSING
    except AudioConversionError as error:
        # The codes are class attributes: only the type is used
        return None, type(error).code
    return target, None


def _run_extraction(text: str, language: str) -> Dict[str, Any]:
    """Worker-thread body: the extraction service's coroutine on its own event loop."""
    return asyncio.run(extraction_service.extract_entities(text=text, language=language))


async def _extract(case_id: UUID) -> Optional[str]:
    """Store the entities and move to "ready"; or return the failure code, storing nothing."""
    # Read what to extract from, then end the transaction before the
    # (possibly long) extraction
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        if case is None:
            raise _CaseGone()
        source = get_current_transcript(db, case_id)
        if source is None:
            return INTERNAL
        source_id, text, language = source.id, source.text, case.language.value

    try:
        extracted = await asyncio.to_thread(_run_extraction, text, language)
    except Exception as error:
        logger.warning("Extraction for case %s failed: %s at %s",
                       case_id, type(error).__name__, describe_error_location(error))
        return EXTRACTION_FAILED
    extracted_at = utc_now()

    # The entities and the move to "ready" in one transaction
    with SessionLocal() as db:
        try:
            store_extraction(db, case_id, source_id, extracted, extracted_at, commit=False)
            case = db.get(Case, case_id)
            if case is None:
                db.rollback()
                raise _CaseGone()
            _set_stage(case, ProcessingStatus.READY)
            db.commit()
        except (TranscriptChangedError, ConcurrentExtractionError):
            # Corrected, or extracted by an officer, while this ran: nothing stored
            return EXTRACTION_FAILED
        except IntegrityError:
            db.rollback()
            if db.get(Case, case_id) is None:
                raise _CaseGone() from None
            raise
    return None


def _set_stage(case: Case, status: ProcessingStatus) -> None:
    case.processing_status = status.value
    case.processing_error_code = None
    case.processing_updated_at = utc_now()


def _record_failure(case_id: UUID, code: str) -> Optional[str]:
    """
    Store ``failed`` with ``code`` (in its own transaction; nothing else is
    changed, and the audio is kept). Returns ``failed``, or None when the
    case no longer exists or the failure could not be stored.
    """
    if code not in PIPELINE_ERROR_CODES:
        code = INTERNAL
    try:
        with SessionLocal() as db:
            case = db.get(Case, case_id)
            if case is None:
                return None
            case.processing_status = ProcessingStatus.FAILED.value
            case.processing_error_code = code
            case.processing_updated_at = utc_now()
            db.commit()
    except Exception as error:
        logger.error("Recording the processing failure of case %s failed: %s at %s",
                     case_id, type(error).__name__, describe_error_location(error))
        return None
    logger.info("Processing of case %s failed: %s", case_id, code)
    return ProcessingStatus.FAILED.value
