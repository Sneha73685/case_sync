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
import math
from typing import Any, Dict, List, NamedTuple, Optional
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.models import (
    FIRDraft, IdentityAssurance, LanguageEnum, Transcript, TranscriptOrigin, TranscriptSegment,
)
from schemas.schemas import TranscriptResponse
from services.asr.base import AsrTranscription, validate_transcription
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
    "model_revision": ("model_revision", (str,), 64),
    "requested_language": ("requested_language", (str,), 20),
    "reported_language": ("reported_language", (str,), 20),
    "confidence": ("confidence", (int, float), None),
    "duration_seconds": ("duration", (int, float), None),
    "word_count": ("word_count", (int,), None),
    "segment_count": ("segment_count", (int,), None),
}
# Deepgram request parameters (the optional external adapter)
_ASR_REQUEST_OPTIONS = (
    "smart_format", "punctuate", "diarize", "utterances",
    "language", "detect_language", "mip_opt_out",
)
_ASR_OPTION_VALUE_MAX_LENGTH = 20
# Local engine decoding and runtime settings (services/asr/local_whisper.py)
_ASR_DECODING_OPTIONS = (
    "task", "beam_size", "condition_on_previous_text", "vad_filter", "vad_parameters",
    "word_timestamps", "temperature", "compression_ratio_threshold", "log_prob_threshold",
    "no_speech_threshold", "device", "compute_type", "cpu_threads", "num_workers", "audio_input",
)
_ASR_DECODING_VALUE_MAX_LENGTH = 40
# Package versions of the engine
_ASR_ENGINE_PACKAGES = ("faster-whisper", "ctranslate2")
# Guard settings and counts (services/asr/assembly.py): numbers only
_ASR_GUARD_KEYS = (
    "repetition_min_run", "repetition_keep", "repetition_max_ngram", "no_speech_threshold",
    "log_prob_threshold", "compression_ratio_threshold", "segments_from_engine",
    "segments_dropped_without_content", "segments_repetition_trimmed",
    "words_removed_by_repetition_guard", "segments_flagged", "timestamps_adjusted",
    "duration_after_vad_seconds",
)


def _finite_number(value: Any) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def _permitted(value: Any, types: tuple, max_length: Optional[int]) -> bool:
    if isinstance(value, bool) or not isinstance(value, types):
        return False  # bool is an int in Python; it is not a number here
    if isinstance(value, float) and not math.isfinite(value):
        return False  # NaN / infinity are not JSON
    return max_length is None or len(value) <= max_length


def _setting_value(value: Any, max_length: int) -> bool:
    """A bool, a finite number, a short string, or a short list of finite numbers."""
    if isinstance(value, bool) or _finite_number(value):
        return True
    if isinstance(value, str):
        return len(value) <= max_length
    if isinstance(value, (list, tuple)):
        return len(value) <= 10 and all(_finite_number(item) for item in value)
    return False


def _allowlisted(options: Any, names, max_length: int) -> Dict[str, Any]:
    if not isinstance(options, dict):
        return {}
    return {
        name: list(options[name]) if isinstance(options[name], tuple) else options[name]
        for name in names
        if name in options and _setting_value(options[name], max_length)
    }


def build_asr_metadata(result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Allowlisted, sanitised ASR execution metadata for an ASR_ORIGINAL version.

    Never contains the transcript text, word-level output, the raw engine
    response, credentials, headers, URLs or file paths: none of those is on
    the list. A value of the wrong type or length is dropped, not converted.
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

    decoding = _allowlisted(result.get("decoding"), _ASR_DECODING_OPTIONS,
                            _ASR_DECODING_VALUE_MAX_LENGTH)
    if decoding:
        metadata["decoding"] = decoding

    versions = result.get("engine_versions")
    if isinstance(versions, dict):
        kept = {name: versions[name] for name in _ASR_ENGINE_PACKAGES
                if _permitted(versions.get(name), (str,), 20)}
        if kept:
            metadata["engine_versions"] = kept

    guards = result.get("guards")
    if isinstance(guards, dict):
        kept = {name: guards[name] for name in _ASR_GUARD_KEYS if _finite_number(guards.get(name))}
        if kept:
            metadata["guards"] = kept

    return metadata or None


def case_language_for(transcription: AsrTranscription) -> LanguageEnum:
    """The case language (FIR template) for a transcription: the language it was forced to."""
    return LanguageEnum.HINDI if transcription.language == "hi" else LanguageEnum.ENGLISH


def _segment_rows(transcription: AsrTranscription) -> List[TranscriptSegment]:
    return [
        TranscriptSegment(
            segment_index=segment.index,
            start_seconds=segment.start,
            end_seconds=segment.end,
            char_start=segment.char_start,
            char_end=segment.char_end,
            text=segment.text,
            words_json=[word.as_json() for word in segment.words],
            avg_logprob=segment.avg_logprob,
            no_speech_prob=segment.no_speech_prob,
            compression_ratio=segment.compression_ratio,
            flags=list(segment.flags) or None,
        )
        for segment in transcription.segments
    ]


def new_original_transcript(case_id: UUID, transcription: AsrTranscription,
                            audio_filename: str, *, declared_language: Optional[str] = None,
                            language_source: str = "declared") -> Transcript:
    """
    The original transcript of a case (version 1, ASR_ORIGINAL), built from
    a successful, validated speech-to-text result, with its segments, not
    yet added to a session (adding the version adds its segments).

    Machine output: no author label and no identity assurance are recorded
    (no person produced this text). The ASR metadata is the allowlisted
    build_asr_metadata() of the transcription's provenance (engine, model,
    model revision, decoding settings, engine versions, guard report,
    segment count) plus ``detected_language`` (hi/en: the language the
    engine was forced to), ``declared_language`` (hi/en/mixed, as declared
    at upload) and ``language_source`` ("declared", or "case_language" for a
    case recorded before declarations existed).
    """
    validate_transcription(transcription)
    asr_metadata = build_asr_metadata(transcription.provenance()) or {}
    asr_metadata["segment_count"] = len(transcription.segments)
    asr_metadata["detected_language"] = case_language_for(transcription).value
    asr_metadata["declared_language"] = declared_language
    asr_metadata["language_source"] = language_source
    version = Transcript(
        case_id=case_id,
        version_number=1,
        origin=TranscriptOrigin.ASR_ORIGINAL,
        text=transcription.text,
        audio_filename=audio_filename,
        duration_seconds=str(transcription.duration_seconds),
        asr_metadata=asr_metadata,
    )
    version.segments = _segment_rows(transcription)
    return version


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
