"""
CaseSync Pydantic Schemas
Request and response schemas for API validation and serialization.
"""

import re
from pydantic import BaseModel, Field, ConfigDict, field_validator
from typing import List, Optional, Any
from datetime import date, datetime, time
from uuid import UUID
from enum import Enum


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
    created_at: datetime
    updated_at: datetime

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
    registered_at: Optional[datetime] = None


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
    created_at: datetime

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
    """Schema for entity response."""
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    case_id: UUID
    raw_entities: Optional[Any] = None
    created_at: datetime
    updated_at: datetime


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
    """Schema for FIR draft response."""
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    case_id: UUID
    status: CaseStatusEnum
    officer_notes: Optional[str] = None
    reviewed_by: Optional[str] = None
    approved_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime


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

class AudioUploadResponse(BaseModel):
    """Response schema for audio upload endpoint."""
    success: bool = True
    message: str
    case_id: UUID
    transcript: str
    detected_language: LanguageEnum
    audio_filename: str
    transcript_id: Optional[UUID] = None
    transcript_version: Optional[int] = None


# ============== NER Extraction Schemas ==============

class NERExtractionRequest(BaseModel):
    """Request schema for NER extraction (if manual trigger needed)."""
    text: Optional[str] = None  # If provided, use this instead of stored transcript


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
    """Schema for updating case/FIR status."""
    status: CaseStatusEnum
    officer_name: Optional[str] = None
    notes: Optional[str] = None


class ReviewResponse(BaseModel):
    """Response schema for review operations."""
    success: bool = True
    case_id: UUID
    previous_status: CaseStatusEnum
    new_status: CaseStatusEnum
    updated_at: datetime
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
