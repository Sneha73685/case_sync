"""
Transcript Versions
Reading and creating immutable transcript versions.

Rules (enforced again by the database, see migration 0002):
- A stored version is never changed. A correction is a new row.
- The current version of a case is the one with the highest version_number.
- A human correction names the version it was based on, and that version
  must still be the current one when the correction is stored.
- Nobody is authenticated in this system. Every correction is recorded as
  UNAUTHENTICATED; the author label is free text, not an identity.
"""

import logging
from typing import Any, Dict, List, NamedTuple, Optional
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.models import FIRDraft, IdentityAssurance, LanguageEnum, Transcript, TranscriptOrigin
from schemas.schemas import TranscriptResponse
from services.case_status import is_approved, return_to_draft

logger = logging.getLogger(__name__)

AUTHOR_LABEL_MAX_LENGTH = 255
CORRECTION_REASON_MAX_LENGTH = 2000

# --- ASR metadata allowlist -------------------------------------------------
# Only these keys of the speech service's result are ever stored. The object
# is built by copying permitted values, never by removing unwanted ones, so
# a new key in the service result is not stored until it is listed here.
# stored key -> (key in the service result, accepted types, max text length)
_ASR_METADATA_FIELDS = {
    "engine": ("service", (str,), 50),
    "model": ("model", (str,), 100),
    "requested_language": ("requested_language", (str,), 20),
    "reported_language": ("reported_language", (str,), 20),
    "confidence": ("confidence", (int, float), None),
    "duration_seconds": ("duration", (int, float), None),
    "word_count": ("word_count", (int,), None),
}
_ASR_REQUEST_OPTIONS = (
    "smart_format", "punctuate", "diarize", "utterances",
    "language", "detect_language", "mip_opt_out",
)
_ASR_OPTION_VALUE_MAX_LENGTH = 20


def _permitted(value: Any, types: tuple, max_length: Optional[int]) -> bool:
    if isinstance(value, bool) or not isinstance(value, types):
        return False  # bool is an int in Python; it is not a number here
    return max_length is None or len(value) <= max_length


def build_asr_metadata(result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Allowlisted, sanitised ASR execution metadata for an ASR_ORIGINAL version.

    Never contains the transcript text, word-level output, the raw engine
    response, credentials, headers or URLs: none of those is on the list. A
    value of the wrong type or length is dropped, not converted.
    """
    metadata: Dict[str, Any] = {}
    for stored_key, (source_key, types, max_length) in _ASR_METADATA_FIELDS.items():
        value = result.get(source_key)
        if _permitted(value, types, max_length):
            metadata[stored_key] = value

    # "auto-detect requested" is recorded explicitly as null
    if "requested_language" in result and result["requested_language"] is None:
        metadata["requested_language"] = None

    options = result.get("request_options")
    if isinstance(options, dict):
        kept = {
            name: options[name] for name in _ASR_REQUEST_OPTIONS
            if isinstance(options.get(name), bool)
            or _permitted(options.get(name), (str,), _ASR_OPTION_VALUE_MAX_LENGTH)
        }
        if kept:
            metadata["request_options"] = kept

    return metadata or None


def detected_case_language(transcription_result: Dict[str, Any]) -> LanguageEnum:
    """The case language for a transcription result: Hindi if detected, otherwise English."""
    return LanguageEnum.HINDI if transcription_result.get('language') == 'hi' else LanguageEnum.ENGLISH


def new_original_transcript(case_id: UUID, transcription_result: Dict[str, Any],
                            audio_filename: str) -> Transcript:
    """
    The original transcript of a case (version 1, ASR_ORIGINAL), built from
    a successful speech-to-text result, not yet added to a session.

    Machine output: no author label and no identity assurance are recorded
    (no person produced this text). The ASR metadata is the allowlisted
    build_asr_metadata() plus ``detected_language`` (hi/en), as the upload
    route records it for a case with a registration.
    """
    asr_metadata = build_asr_metadata(transcription_result) or {}
    asr_metadata["detected_language"] = detected_case_language(transcription_result).value
    return Transcript(
        case_id=case_id,
        version_number=1,
        origin=TranscriptOrigin.ASR_ORIGINAL,
        text=transcription_result['text'],
        audio_filename=audio_filename,
        duration_seconds=str(transcription_result.get('duration', 0)),
        asr_metadata=asr_metadata,
    )


# --- Reading ----------------------------------------------------------------

def list_transcript_versions(db: Session, case_id: UUID) -> List[Transcript]:
    """Every version of a case's transcript, oldest first."""
    return (
        db.query(Transcript)
        .filter(Transcript.case_id == case_id)
        .order_by(Transcript.version_number.asc())
        .all()
    )


def get_current_transcript(db: Session, case_id: UUID) -> Optional[Transcript]:
    """
    The current version: the highest version_number of the case.

    Use this wherever "the transcript of a case" is needed. An unordered
    lookup would return an arbitrary version once corrections exist.
    """
    return (
        db.query(Transcript)
        .filter(Transcript.case_id == case_id)
        .order_by(Transcript.version_number.desc())
        .first()
    )


def get_transcript_version(db: Session, case_id: UUID, version_number: int) -> Optional[Transcript]:
    return (
        db.query(Transcript)
        .filter(Transcript.case_id == case_id, Transcript.version_number == version_number)
        .first()
    )


def get_first_transcript_version(db: Session, case_id: UUID) -> Optional[Transcript]:
    return get_transcript_version(db, case_id, 1)


def transcript_response(
    version: Transcript,
    first_version: Optional[Transcript],
    current_version_number: int,
    version_created: Optional[bool] = None,
) -> TranscriptResponse:
    """
    API representation of one version.

    The recording's file name and duration are held on version 1 only; they
    are repeated on every version's response so that the fields existing
    clients read do not become empty after a correction.
    """
    recording = first_version or version
    return TranscriptResponse(
        id=version.id,
        case_id=version.case_id,
        text=version.text,
        audio_filename=recording.audio_filename,
        duration_seconds=recording.duration_seconds,
        created_at=version.created_at,
        version_number=version.version_number,
        origin=version.origin,
        parent_version_id=version.parent_version_id,
        is_current=version.version_number == current_version_number,
        author_label=version.author_label,
        identity_assurance=version.identity_assurance,
        correction_reason=version.correction_reason,
        asr_metadata=version.asr_metadata,
        version_created=version_created,
    )


def current_transcript_response(db: Session, case_id: UUID) -> Optional[TranscriptResponse]:
    current = get_current_transcript(db, case_id)
    if current is None:
        return None
    first = current if current.version_number == 1 else get_first_transcript_version(db, case_id)
    return transcript_response(current, first, current.version_number)


# --- Creating a correction ---------------------------------------------------

class CorrectionOutcome(NamedTuple):
    """
    Result of a correction request.

    status:
    - "created":       ``version`` is the new version.
    - "identical":     the text equals the current text; nothing was stored
                       and ``version`` is the unchanged current version.
    - "stale":         the correction was not based on the current version;
                       nothing was stored. ``current_version`` is the actual
                       current version number.
    - "no_transcript": the case has no transcript.
    - "approved":      the case was approved before the correction could be
                       stored; nothing was stored.
    """
    status: str
    version: Optional[Transcript] = None
    current_version: Optional[int] = None


def create_correction(
    db: Session,
    case_id: UUID,
    text: str,
    base_version: int,
    author_label: Optional[str] = None,
    correction_reason: Optional[str] = None,
) -> CorrectionOutcome:
    """
    Store a human correction as a new version.

    ``base_version`` is the version the person was correcting. It must be
    the current version, both when the request arrives and when the row is
    stored: if a concurrent request stores the next version first, this one
    is reported as stale and stores nothing.

    Identical text is detected by plain string equality with the stored
    text: no trimming, case folding or Unicode normalisation.

    An existing FIR draft was generated from an earlier version, so its
    review (or rejection) no longer applies: it returns to DRAFT with the
    reviewer cleared (services.case_status.return_to_draft). Its text,
    provenance and the entities are not changed: both are now stale by
    their provenance, and only an explicit regeneration replaces the draft.

    The new version and the draft invalidation are committed together in
    one transaction, or rolled back together. The flush of the new version
    takes SQLite's write lock first, so the approval state and the draft are
    read inside that transaction: a case approved meanwhile is refused.
    """
    current = get_current_transcript(db, case_id)
    if current is None:
        return CorrectionOutcome("no_transcript")
    if base_version != current.version_number:
        return CorrectionOutcome("stale", current_version=current.version_number)
    if text == current.text:
        return CorrectionOutcome("identical", version=current, current_version=current.version_number)

    correction = Transcript(
        case_id=case_id,
        version_number=current.version_number + 1,
        parent_version_id=current.id,
        origin=TranscriptOrigin.HUMAN_CORRECTION,
        text=text,
        author_label=author_label,
        # Set here and nowhere else; never taken from the request.
        identity_assurance=IdentityAssurance.UNAUTHENTICATED,
        correction_reason=correction_reason,
    )
    db.add(correction)
    try:
        db.flush()
        if is_approved(db, case_id):
            db.rollback()
            return CorrectionOutcome("approved", current_version=current.version_number)
        fir_draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_id).first()
        if fir_draft is not None:
            return_to_draft(db, fir_draft)
        db.commit()
    except IntegrityError:
        # Another request stored version n + 1 first: UNIQUE (case_id,
        # version_number) and the database triggers let exactly one win.
        db.rollback()
        latest = get_current_transcript(db, case_id)
        if latest is not None and latest.version_number != base_version:
            return CorrectionOutcome("stale", current_version=latest.version_number)
        raise
    except Exception:
        db.rollback()
        raise
    db.refresh(correction)
    return CorrectionOutcome("created", version=correction, current_version=correction.version_number)
