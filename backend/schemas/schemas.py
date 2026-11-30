"""
CaseSync Pydantic Schemas
Request and response schemas for API validation and serialization.
"""

import re
from pydantic import BaseModel, Field, ConfigDict, PlainSerializer, WithJsonSchema, field_validator
from typing import Annotated, List, Optional, Any
from datetime import date, datetime, time
from uuid import UUID
from enum import Enum

from core.timeutils import isoformat_utc


# An instant in an API response. Stored values are naive UTC; in JSON every
# instant is ISO 8601 UTC with a "Z" suffix (e.g. "2026-11-20T04:30:00Z"),
# so a client never has to guess the zone. A naive value is read as UTC and
# an aware one is converted to UTC (core/timeutils.py). Officer-entered
# incident dates and times are `date`/`time`, not instants, and do not use it.
# The serializer's return type (str) would otherwise drop the date-time format
# from the response JSON Schema (and so from /docs); WithJsonSchema restores
# it for the serialization schema only. The validation schema is unchanged.
UtcDatetime = Annotated[
    datetime,
    PlainSerializer(isoformat_utc, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "format": "date-time"}, mode="serialization"),
]


# ============== Enums ==============

class LanguageEnum(str, Enum):
    """Supported languages."""
    HINDI = "hi"
    ENGLISH = "en"


class CaseStatusEnum(str, Enum):
    """Case status lifecycle."""
    DRAFT = "DRAFT"
    REVIEWED = "REVIEWED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ProcessingStatus(str, Enum):
    """
    Processing of a case's recording (mirrors models.ProcessingStatus; a test
    keeps the two identical). Separate from the review status above.
    """
    QUEUED = "queued"
    TRANSCRIBING = "transcribing"
    EXTRACTING = "extracting"
    READY = "ready"
    FAILED = "failed"


class DeclaredLanguage(str, Enum):
    """
    Language declared by the officer at upload (mirrors
    models.DeclaredLanguage; a test keeps the two identical). Separate from
    LanguageEnum, the detected language that selects the FIR template.
    """
    HINDI = "hi"
    ENGLISH = "en"
    MIXED = "mixed"


# ============== Case Schemas ==============

class CaseBase(BaseModel):
    """Base schema for case data."""
    language: LanguageEnum = LanguageEnum.ENGLISH


class CaseCreate(CaseBase):
    """Schema for creating a new case."""
    pass


class CaseResponse(CaseBase):
    """
    Schema for case response with all fields. The registration fields were
    added compatibly: they are NULL for a case created from an audio upload.
    """
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: CaseStatusEnum
    created_at: UtcDatetime
    updated_at: UtcDatetime

    official_fir_number: Optional[str] = None
    police_station: Optional[str] = None
    district: Optional[str] = None
    complainant_name: Optional[str] = None
    complainant_address: Optional[str] = None
    complainant_phone: Optional[str] = None
    incident_date: Optional[date] = None
    incident_time: Optional[time] = None
    incident_location: Optional[str] = None
    incident_description: Optional[str] = None
    registering_officer_label: Optional[str] = None
    registered_at: Optional[UtcDatetime] = None

    # Processing of the recording (0010_processing_status), separate from
    # the review ``status``. Null = not recorded (every case that existed
    # before the processing status, and every case without a recording).
    processing_status: Optional[ProcessingStatus] = Field(
        None, description="queued, transcribing, extracting, ready or failed; null = not recorded")
    processing_error_code: Optional[str] = Field(
        None, description="Code of the latest processing failure; null = none recorded")
    processing_updated_at: Optional[UtcDatetime] = Field(
        None, description="Server time (UTC) of the latest processing status change")
    processing_attempts: Optional[int] = Field(
        None, description="Number of times processing was started; null = not recorded")

    # Upload intake (0011_upload_intake). Set by the server when a recording
    # is accepted; null for every case without one, including all cases
    # created before these facts were recorded. Read-only.
    declared_language: Optional[DeclaredLanguage] = Field(
        None, description="hi, en or mixed, as declared by the officer at upload; "
                          "null = not recorded. Independent of the detected language")
    recording_consent_at: Optional[UtcDatetime] = Field(
        None, description="Server time (UTC) the officer confirmed recording consent; "
                          "null = not recorded")
    recording_consent_by: Optional[UUID] = Field(
        None, description="Signed-in officer who confirmed recording consent; null = not recorded")
    audio_sha256: Optional[str] = Field(
        None, description="SHA-256 (lower-case hex) of the original upload as accepted")
    audio_duration_seconds: Optional[float] = Field(
        None, description="Duration of the original upload in seconds, measured at upload")


class CaseListItem(CaseResponse):
    """One row of the case list: the case plus what has been stored for it."""
    has_transcript: bool = False
    has_fir_draft: bool = False


class CaseListResponse(BaseModel):
    """Schema for listing multiple cases."""
    cases: List[CaseListItem]
    total: int


# ============== Case Registration Schemas ==============

# Maximum lengths. String columns follow their database width; text columns
# get a limit that comfortably fits a manual entry.
REGISTRATION_MAX_LENGTHS = {
    "official_fir_number": 64,
    "police_station": 255,
    "district": 255,
    "complainant_name": 255,
    "complainant_address": 1000,
    "complainant_phone": 20,
    "incident_location": 1000,
    "incident_description": 10000,
    "registering_officer_label": 255,
}
REGISTRATION_REQUIRED_FIELDS = ("complainant_name", "police_station")
REGISTRATION_OPTIONAL_TEXT_FIELDS = tuple(
    name for name in REGISTRATION_MAX_LENGTHS if name not in REGISTRATION_REQUIRED_FIELDS
)

# Digits, with an optional leading "+", and spaces or hyphens between digits.
PHONE_PATTERN = re.compile(r"\+?[0-9](?:[0-9 -]*[0-9])?")
# The only accepted text shapes for incident date and time. Checked before
# Pydantic parses them, so a numeric string is never read as a Unix timestamp.
# ASCII: \d must not match non-ASCII digits.
DATE_TEXT_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$", re.ASCII)
TIME_TEXT_PATTERN = re.compile(r"^\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?$", re.ASCII)


def _check_length(name: str, value: str) -> str:
    limit = REGISTRATION_MAX_LENGTHS[name]
    if len(value) > limit:
        raise ValueError(f"must be at most {limit} characters")
    return value


class _RegistrationFields(BaseModel):
    """
    Validation shared by registration create and update.

    Text is trimmed of surrounding whitespace. A required field must not be
    blank. An optional field that is blank is "not given" and stored as
    NULL. Unknown fields (including id, status, timestamps and
    registered_at, which the server controls) are rejected.
    """
    model_config = ConfigDict(extra="forbid")

    @field_validator(*REGISTRATION_REQUIRED_FIELDS, mode="before", check_fields=False)
    @classmethod
    def _required_text(cls, value, info):
        if value is None:
            raise ValueError("must not be null")
        if not isinstance(value, str):
            raise ValueError("must be a string")
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return _check_length(info.field_name, value)

    @field_validator(*REGISTRATION_OPTIONAL_TEXT_FIELDS, mode="before", check_fields=False)
    @classmethod
    def _optional_text(cls, value, info):
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("must be a string")
        value = value.strip()
        if not value:
            return None
        return _check_length(info.field_name, value)

    @field_validator("complainant_phone", check_fields=False)
    @classmethod
    def _phone_format(cls, value):
        if value is not None and not PHONE_PATTERN.fullmatch(value):
            raise ValueError(
                "must contain only digits, an optional leading +, spaces and hyphens")
        return value

    @field_validator("incident_date", "incident_time", mode="before", check_fields=False)
    @classmethod
    def _date_and_time_as_text(cls, value, info):
        """Accept ISO text (or a date/time object), never a number."""
        is_date = info.field_name == "incident_date"
        if isinstance(value, str):
            # fullmatch: "$" alone would also accept a trailing newline.
            # Matching values still go through Pydantic's calendar/clock checks.
            pattern = DATE_TEXT_PATTERN if is_date else TIME_TEXT_PATTERN
            if not pattern.fullmatch(value):
                raise ValueError("must be YYYY-MM-DD" if is_date
                                 else "must be HH:MM or HH:MM:SS")
            return value
        expected = date if is_date else time
        if value is None or (isinstance(value, expected) and not isinstance(value, datetime)):
            return value
        raise ValueError("must be given as ISO text")

    @field_validator("incident_time", check_fields=False)
    @classmethod
    def _time_without_timezone(cls, value):
        if value is not None and value.tzinfo is not None:
            raise ValueError("must be a local time without a timezone")
        return value


class CaseRegistrationCreate(_RegistrationFields):
    """Register a case without audio. registered_at is set by the server."""
    complainant_name: str = Field(..., description="Required")
    police_station: str = Field(..., description="Required")
    language: LanguageEnum = Field(
        LanguageEnum.ENGLISH,
        description="Provisional; replaced by the detected language when audio is uploaded")

    official_fir_number: Optional[str] = Field(
        None, description="Official FIR number, only as entered by an officer; never generated")
    district: Optional[str] = None
    complainant_address: Optional[str] = None
    complainant_phone: Optional[str] = None
    incident_date: Optional[date] = Field(None, description="YYYY-MM-DD")
    incident_time: Optional[time] = Field(None, description="HH:MM or HH:MM:SS, local time")
    incident_location: Optional[str] = None
    incident_description: Optional[str] = None
    registering_officer_label: Optional[str] = Field(
        None, description="Free-text label; not an identity")


class CaseRegistrationUpdate(_RegistrationFields):
    """
    Change registration fields. Only the fields present in the request are
    changed; an omitted field keeps its value. An optional field sent as
    null is cleared. The required fields cannot be cleared. Language,
    status, identifiers and timestamps cannot be changed here.
    """
    complainant_name: Optional[str] = None
    police_station: Optional[str] = None

    official_fir_number: Optional[str] = None
    district: Optional[str] = None
    complainant_address: Optional[str] = None
    complainant_phone: Optional[str] = None
    incident_date: Optional[date] = Field(None, description="YYYY-MM-DD")
    incident_time: Optional[time] = Field(None, description="HH:MM or HH:MM:SS, local time")
    incident_location: Optional[str] = None
    incident_description: Optional[str] = None
    registering_officer_label: Optional[str] = None


# ============== Transcript Schemas ==============

class TranscriptBase(BaseModel):
    """Base schema for transcript data."""
    text: str = Field(..., min_length=1, description="Transcribed text content")


class TranscriptCreate(TranscriptBase):
    """Schema for creating a transcript."""
    case_id: UUID
    audio_filename: Optional[str] = None
    duration_seconds: Optional[str] = None


class TranscriptResponse(TranscriptBase):
    """
    One transcript version. The first six fields are the original response;
    the version fields were added compatibly.
    """
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    case_id: UUID
    audio_filename: Optional[str] = None
    duration_seconds: Optional[str] = None
    created_at: UtcDatetime

    version_number: Optional[int] = Field(None, description="1, 2, 3 ... within the case")
    origin: Optional[str] = Field(
        None, description="ASR_ORIGINAL, HUMAN_CORRECTION or LEGACY_UNVERSIONED")
    parent_version_id: Optional[UUID] = Field(
        None, description="The version a correction was made from")
    is_current: Optional[bool] = Field(
        None, description="True for the highest-numbered version of the case")
    author_label: Optional[str] = Field(
        None, description="Free-text label typed by whoever made a correction; not an identity")
    identity_assurance: Optional[str] = Field(
        None, description="UNAUTHENTICATED for human corrections: nobody is authenticated")
    correction_reason: Optional[str] = None
    asr_metadata: Optional[Any] = Field(
        None, description="Allowlisted ASR execution metadata (ASR_ORIGINAL versions only)")
    version_created: Optional[bool] = Field(
        None, description="Correction responses only: false when the text was identical "
                          "to the current version and nothing was stored")


class TranscriptVersionListResponse(BaseModel):
    """Complete version history of a case's transcript, oldest first."""
    case_id: UUID
    current_version: int
    total: int
    versions: List[TranscriptResponse]


class TranscriptSegmentResponse(BaseModel):
    """One timed segment of a transcript version (C9 workspace)."""
    index: int = Field(..., description="Index of the version-1 segment it belongs to")
    start_seconds: float = Field(..., description="Start in the recording, in seconds")
    end_seconds: float = Field(..., description="End in the recording, in seconds")
    char_start: int = Field(..., description="Start offset in this version's text")
    char_end: int = Field(..., description="End offset (exclusive) in this version's text")
    text: str = Field(..., description="This version's text[char_start:char_end]")
    flags: Optional[List[str]] = Field(None, description="ASR guard flags, if any")


class TranscriptSegmentsResponse(BaseModel):
    """
    The timed segments of one transcript version, in time order.
    ``derived`` is true for a correction: its segments are the stored ASR
    segments carried into its text (times from the recording, offsets into
    the correction's text), computed on read and never stored.
    """
    case_id: UUID
    version_number: int
    current_version: int
    origin: str
    derived: bool
    has_recording: bool = Field(
        ..., description="Whether the case's recording is in storage and can be played. "
                         "A transcript's audio file name alone does not mean it is.")
    segments: List[TranscriptSegmentResponse]


class SegmentEdit(BaseModel):
    """New text for one segment of the base version."""
    index: int = Field(..., ge=0)
    text: str


class TranscriptRevisionCreate(BaseModel):
    """
    A correction stored as a new transcript version (C9). Exactly one of
    ``segment_edits`` (the base version's segments whose text changes) or
    ``text`` (the complete new text, for a version without segments) is
    given. ``reason`` is required.
    """
    model_config = ConfigDict(extra="forbid")

    base_version: int = Field(..., ge=1, description="The version being corrected")
    reason: str = Field(..., max_length=2000, description="Why the transcript is corrected")
    author_label: Optional[str] = Field(
        None, max_length=255, description="Free-text label; not an identity")
    segment_edits: Optional[List[SegmentEdit]] = Field(None, min_length=1, max_length=5000)
    text: Optional[str] = None

    @field_validator("reason")
    @classmethod
    def _reason_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A reason for the correction is required")
        return value


class SourceStateResponse(BaseModel):
    exists: bool
    source_version: Optional[int] = Field(
        None, description="Version the result was made from; null when absent or unknown")
    stale: bool = Field(..., description="Made from a known version other than the current one")


class ExtractionStalenessResponse(BaseModel):
    """
    Whether extraction results or the FIR draft were made from an older
    transcript version, decided by stored version identifiers only.
    """
    case_id: UUID
    current_version: int
    stale: bool
    entities: SourceStateResponse
    fir_draft: SourceStateResponse
    people: SourceStateResponse


class TranscriptUpdate(BaseModel):
    """Schema for updating transcript text."""
    text: str = Field(..., min_length=1)


# ============== Entity Schemas ==============

class EntityBase(BaseModel):
    """Base schema for extracted entities."""
    person_names: List[str] = Field(default_factory=list, description="Extracted person names")
    locations: List[str] = Field(default_factory=list, description="Extracted locations")
    dates: List[str] = Field(default_factory=list, description="Extracted dates/times")
    incident: Optional[str] = Field(None, description="Incident description")


class EntityCreate(EntityBase):
    """Schema for creating entity record."""
    case_id: UUID
    raw_entities: Optional[Any] = None


class EntityResponse(EntityBase):
    """
    Schema for entity response. The provenance fields were added
    compatibly; they are computed from stored data only
    (services/entity_provenance.py).
    """
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    case_id: UUID
    raw_entities: Optional[Any] = None
    created_at: UtcDatetime
    updated_at: UtcDatetime

    source_transcript_id: Optional[UUID] = Field(
        None, description="Transcript version the stored extraction read; null = unknown")
    source_version_number: Optional[int] = Field(
        None, description="Version number of source_transcript_id; null = unknown")
    extracted_at: Optional[UtcDatetime] = Field(
        None, description="UTC time the extraction finished; null = unknown")
    is_stale: bool = Field(
        True, description="False only when the extraction was made from the current "
                          "transcript version; true when its source is unknown or older")


class EntityUpdate(BaseModel):
    """Schema for updating entities (officer corrections)."""
    person_names: Optional[List[str]] = None
    locations: Optional[List[str]] = None
    dates: Optional[List[str]] = None
    incident: Optional[str] = None


# ============== FIR Draft Schemas ==============

class FIRDraftBase(BaseModel):
    """Base schema for FIR draft."""
    content: str = Field(..., min_length=1, description="FIR draft content")


class FIRDraftCreate(FIRDraftBase):
    """Schema for creating FIR draft."""
    case_id: UUID


class FIRDraftResponse(FIRDraftBase):
    """
    Schema for FIR draft response. The provenance fields were added
    compatibly; is_stale is computed from stored data only
    (services/entity_provenance.py).
    """
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    case_id: UUID
    status: CaseStatusEnum
    officer_notes: Optional[str] = None
    reviewed_by: Optional[str] = None
    approved_by: Optional[str] = None
    rejected_by: Optional[str] = Field(
        None, description="Officer named in the most recent rejection; kept as history "
                          "after the draft is edited, reviewed again or approved")
    rejection_reason: Optional[str] = Field(
        None, description="Reason given with the most recent rejection (null when it gave "
                          "none); kept as history after the draft is edited, reviewed again "
                          "or approved. Never taken from officer_notes")
    created_at: UtcDatetime
    updated_at: UtcDatetime
    approved_at: Optional[UtcDatetime] = Field(
        None, description="Server time (UTC) the draft was approved; null when the draft is "
                          "not approved or was approved before the time was recorded")

    reviewed_by_officer_id: Optional[UUID] = Field(
        None, description="Signed-in officer who reviewed the draft; null when the review "
                          "was recorded before sign-in existed (reviewed_by is then an "
                          "unverified label) or there is no current review")
    approved_by_officer_id: Optional[UUID] = Field(
        None, description="Signed-in officer who approved the draft; null when not approved "
                          "or approved before sign-in existed (approved_by is then unverified)")
    rejected_by_officer_id: Optional[UUID] = Field(
        None, description="Signed-in officer who performed the latest rejection; null when "
                          "never rejected or rejected before sign-in existed")

    source_transcript_id: Optional[UUID] = Field(
        None, description="Transcript version the draft was generated from; null = unknown")
    is_stale: bool = Field(
        True, description="False only when the draft was generated from the current "
                          "transcript version; a stale draft cannot be reviewed or approved")


class FIRDraftUpdate(BaseModel):
    """Schema for updating FIR draft content."""
    content: str = Field(..., min_length=1)
    officer_notes: Optional[str] = None


class FIREditRequest(BaseModel):
    """Request body for direct FIR edits (never sent in the URL)."""
    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, description="New FIR content")
    officer_notes: Optional[str] = Field(None, description="Optional notes about the edit")


# ============== Audio Upload Schemas ==============

class ProcessingAcceptedResponse(BaseModel):
    """
    HTTP 202 from an audio upload or a retry: the case is queued and its
    recording is processed in the background (services/pipeline.py).
    """
    success: bool = True
    message: str
    case_id: UUID
    processing_status: ProcessingStatus


class ProcessingStatusResponse(BaseModel):
    """GET /api/cases/{case_id}/processing."""
    case_id: UUID
    processing_status: Optional[ProcessingStatus] = Field(
        None, description="queued, transcribing, extracting, ready or failed; null = not recorded")
    processing_error_code: Optional[str] = Field(
        None, description="Stable code of the latest failure (only while failed)")
    processing_error_message: Optional[str] = Field(
        None, description="Fixed, user-facing text for the error code; never provider or exception text")
    processing_attempts: Optional[int] = None
    processing_updated_at: Optional[UtcDatetime] = None


# ============== NER Extraction Schemas ==============

class NERExtractionRequest(BaseModel):
    """
    Request schema for NER extraction. Extraction always reads the current
    stored transcript: ``text`` is kept only so that a client still sending
    it is refused (422) rather than silently ignored. It must be omitted or null.
    """
    text: Optional[str] = Field(
        None, description="Not accepted: must be omitted or null (any other value is refused with 422)")


class NERExtractionResponse(BaseModel):
    """Response schema for NER extraction."""
    success: bool = True
    case_id: UUID
    entities: EntityResponse


# ============== FIR Generation Schemas ==============

class FIRGenerateRequest(BaseModel):
    """Request schema for FIR generation."""
    # Optional overrides for entity data
    complainant_name: Optional[str] = None
    complainant_address: Optional[str] = None
    police_station: Optional[str] = None


class FIRGenerateResponse(BaseModel):
    """Response schema for FIR generation."""
    success: bool = True
    case_id: UUID
    fir_content: str
    language: LanguageEnum
    status: CaseStatusEnum


# ============== Review Schemas ==============

class ReviewStatusUpdate(BaseModel):
    """
    Schema for updating case/FIR status.

    The officer is never taken from the request: the server records the
    signed-in officer (core/auth.py). An ``officer_name`` sent by an older
    client is not a field of this schema and is ignored.
    """
    status: CaseStatusEnum
    notes: Optional[str] = None


class ReviewResponse(BaseModel):
    """Response schema for review operations."""
    success: bool = True
    case_id: UUID
    previous_status: CaseStatusEnum
    new_status: CaseStatusEnum
    updated_at: UtcDatetime
    message: str


# ============== PDF Schemas ==============

class PDFGenerateResponse(BaseModel):
    """Response schema for PDF generation."""
    success: bool = True
    case_id: UUID
    filename: str
    message: str


# ============== Dashboard/List Schemas ==============

class CaseDetailResponse(BaseModel):
    """Complete case details for dashboard."""
    case: CaseResponse
    transcript: Optional[TranscriptResponse] = None
    entities: Optional[EntityResponse] = None
    fir_draft: Optional[FIRDraftResponse] = None


class DashboardStats(BaseModel):
    """Dashboard statistics."""
    total_cases: int
    draft_cases: int
    reviewed_cases: int
    approved_cases: int
    rejected_cases: int
    hindi_cases: int
    english_cases: int


# ============== Generic Response Schemas ==============

class SuccessResponse(BaseModel):
    """Generic success response."""
    success: bool = True
    message: str


class ErrorResponse(BaseModel):
    """Generic error response."""
    success: bool = False
    message: str
    detail: Optional[str] = None


# ============== Case People Schemas ==============

PERSON_NAME_MAX_LENGTH = 255
CONFIRMED_BY_LABEL_MAX_LENGTH = 255


class PersonOriginEnum(str, Enum):
    """Where a case person came from. Set by the server only."""
    EXTRACTED = "EXTRACTED"
    OFFICER_ADDED = "OFFICER_ADDED"


class PersonRoleEnum(str, Enum):
    """Roles an officer can assign. Never assigned automatically."""
    COMPLAINANT = "COMPLAINANT"
    VICTIM = "VICTIM"
    ACCUSED = "ACCUSED"
    SUSPECT = "SUSPECT"
    WITNESS = "WITNESS"
    OTHER = "OTHER"


def clean_text(value, limit: int, required: bool):
    """
    Trim surrounding whitespace; refuse non-text, control characters and
    over-long values. Blank is refused when required, otherwise "not given".
    """
    if value is None:
        if required:
            raise ValueError("must not be null")
        return None
    if not isinstance(value, str):
        raise ValueError("must be a string")
    value = value.strip()
    if not value:
        if required:
            raise ValueError("must not be blank")
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("must not contain control characters")
    if len(value) > limit:
        raise ValueError(f"must be at most {limit} characters")
    return value


class _PersonName(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description=f"Display name, 1-{PERSON_NAME_MAX_LENGTH} characters "
                                       "after trimming")

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, value):
        return clean_text(value, PERSON_NAME_MAX_LENGTH, required=True)


class PersonCreate(_PersonName):
    """
    Add a person an officer entered. Only ``name`` is accepted: origin
    (always OFFICER_ADDED), provenance, confirmation and roles cannot be
    supplied here (unknown fields are refused with 422).
    """


class PersonUpdate(_PersonName):
    """Change the display name of an officer-added person. Nothing else."""


class PersonRoleAssignment(BaseModel):
    """Assign one role to a person."""
    model_config = ConfigDict(extra="forbid")

    role: PersonRoleEnum


class PersonConfirmRequest(BaseModel):
    """
    Confirm a person against the CURRENT transcript version, chosen by the
    server. The version, time and any identity claim cannot be supplied
    (unknown fields are refused with 422). The label is free text, recorded
    as unauthenticated.
    """
    model_config = ConfigDict(extra="forbid")

    confirmed_by_label: Optional[str] = Field(
        None, description="Free-text label; unauthenticated, not an identity")

    @field_validator("confirmed_by_label", mode="before")
    @classmethod
    def _label(cls, value):
        return clean_text(value, CONFIRMED_BY_LABEL_MAX_LENGTH, required=False)


class PeopleImportRequest(BaseModel):
    """
    Import takes no input: names are read only from the stored extraction.
    Any field (for example a list of names) is refused with 422.
    """
    model_config = ConfigDict(extra="forbid")


class PersonResponse(BaseModel):
    """
    A case person. Computed fields use stored data only:

    - ``is_stale``: for EXTRACTED people, true unless the person was
      extracted from the current transcript version. Always false for
      OFFICER_ADDED people, to whom extraction staleness does not apply.
    - ``is_confirmation_current``: true only when the person was confirmed
      against the current transcript version; false when unconfirmed or
      confirmed against an older version (the old confirmation is kept).
    - ``confirmed_by_identity_assurance``: UNAUTHENTICATED whenever a
      confirmation exists; the label is never proof of identity.
    - ``roles`` are independent of confirmation.
    """
    id: UUID
    case_id: UUID
    name: str
    origin: PersonOriginEnum
    extracted_from_transcript_id: Optional[UUID] = None
    roles: List[PersonRoleEnum] = Field(default_factory=list)
    confirmed_against_transcript_id: Optional[UUID] = None
    confirmed_at: Optional[UtcDatetime] = None
    confirmed_by_label: Optional[str] = None
    confirmed_by_identity_assurance: Optional[str] = None
    is_confirmation_current: bool = False
    is_stale: bool
    created_at: UtcDatetime
    updated_at: UtcDatetime


class PeopleListResponse(BaseModel):
    """All people of a case, oldest first."""
    case_id: UUID
    current_transcript_id: Optional[UUID] = Field(
        None, description="The current transcript version; null when the case has none")
    people: List[PersonResponse]


class PeopleImportResponse(BaseModel):
    """
    Result of importing the AI-extracted names of the current extraction.
    ``people`` are the EXTRACTED people of ``source_transcript_id``, whether
    created now or by an earlier import (``already_imported``).
    ``skipped_count`` and ``unverified_count`` describe the stored entries.
    """
    success: bool
    case_id: UUID
    source_transcript_id: UUID
    already_imported: bool
    created_count: int
    skipped_count: int = Field(
        0, description="Extracted entries that are not a usable name (blank, not text, "
                       "too long or containing control characters); nothing was created for them")
    unverified_count: int = Field(
        0, description="Usable entries not backed by an AI-produced person-name span of the "
                       "source transcript version (for example a name an officer typed or "
                       "changed in the entity record). Nothing was created for them; an officer "
                       "adds such a person explicitly")
    people: List[PersonResponse]


# ============== Officer authentication ==============

class LoginRequest(BaseModel):
    """Sign-in. Lengths are bounded so a request cannot make hashing expensive."""
    badge_id: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=1024)


class OfficerProfile(BaseModel):
    """The signed-in officer, as shown in the interface. Never the password hash."""
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    badge_id: str
    name: str
    police_station: str


# ============== Field review (C12, routes/fields.py) ==============

from typing import Literal  # noqa: E402

from pydantic import StrictBool, StrictInt  # noqa: E402


class FieldDecisionCreate(BaseModel):
    """
    One officer decision on one IIF-I field (POST /api/fields/{case_id}/decisions).

    Only the shape is checked here. What each action may carry, the value
    for the field's type, the evidence against the transcript, the reason
    and the candidate are checked by services/field_review.py, whose
    messages never repeat what was sent. Free text (value, reason, quote)
    therefore has no length limit here: a validation error of this schema
    would echo it back.

    The officer is the signed-in officer; no officer is accepted here.
    """
    model_config = ConfigDict(extra="forbid")

    field_id: str = Field(..., min_length=1, max_length=64)
    action: Literal["accept", "edit", "not_stated", "choose", "manual", "reconfirm"]
    # The transcript version the officer decided against (must still be current)
    source_transcript_id: UUID
    # The field's current revision as the officer saw it; null when it had no decision
    expected_revision: Optional[StrictInt] = Field(..., ge=1)
    candidate_id: Optional[str] = None
    # accept only: "candidate" (default) or "officer" (the officer's registration value)
    source: Optional[Literal["candidate", "officer"]] = None
    value: Optional[Any] = None
    evidence: Optional[Any] = None
    reason: Optional[Any] = None
    phone_owner_confirmed: Optional[StrictBool] = None


class FieldApprovalCreate(BaseModel):
    """
    Approval of a case's fields (POST /api/fields/{case_id}/approve): the
    content_sha256 of the snapshot the officer reviewed (GET
    /api/fields/{case_id}/approval). Nothing else is accepted: the snapshot
    is built on the server, and the approver is the signed-in officer.
    """
    model_config = ConfigDict(extra="forbid")

    content_sha256: str


class CaseOfficerAssign(BaseModel):
    """
    An officer to assign to a case, or to make its owner (POST
    /api/cases/{case_id}/officers, POST /api/cases/{case_id}/owner), by
    badge ID. The officer acting is the signed-in officer.
    """
    model_config = ConfigDict(extra="forbid")

    badge_id: str = Field(..., min_length=1, max_length=64)
