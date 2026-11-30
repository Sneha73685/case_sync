"""
CaseSync Database Models
SQLAlchemy ORM models for the FIR generation system.

Tables:
- Case: Main case record with language and status, and the upload intake
  facts of its recording (declared language, consent, hash, duration;
  0011_upload_intake)
- Transcript: One immutable version of a case's transcript
- TranscriptSegment: One timed segment of an ASR_ORIGINAL version, with its
  words and character offsets into that version's text (0012_transcript_segments)
- Entity: Extracted named entities (persons, locations, dates), with the
  transcript version they were extracted from
- FIRDraft: Generated FIR content with review status, with the transcript
  version it was generated from
- CasePerson: A person of a case, either extracted (with the transcript
  version extracted from) or added by an officer, with an optional officer
  confirmation against a transcript version
- CasePersonRole: A role an officer assigned to a case person
- Officer: An authorised officer who can sign in (0009_officer_auth)
- OfficerSession: A signed-in session, stored by token hash only
- FieldDecision: One officer decision on one IIF-I field, append-only
  (0014_field_review)
- FIRSnapshot: The approved, hashed snapshot of a case's fields; one per
  case, immutable (0014_field_review)
- AuditEvent: One audited action, append-only (0014_field_review)
- CaseOfficer: An officer who may work on a case: its one owner, or an
  officer the owner assigned (0015_case_officers)

The approval invariant (APPROVAL_INVARIANT below): a case becomes APPROVED
only together with its immutable FIRSnapshot, and an FIR draft never
becomes APPROVED. It is checked on every flush, whatever code path sets it.
"""

import uuid
from core.timeutils import utc_now
from sqlalchemy import (
    Boolean, CheckConstraint, Column, DDL, Date, DateTime, Enum, Float, ForeignKey,
    ForeignKeyConstraint, Index, Integer, JSON, String, Text, Time,
    UniqueConstraint, event
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.orm import Session, object_session, relationship
import enum

from database import Base


class LanguageEnum(str, enum.Enum):
    """Supported languages for FIR generation."""
    HINDI = "hi"
    ENGLISH = "en"


class CaseStatusEnum(str, enum.Enum):
    """Case status lifecycle states."""
    DRAFT = "DRAFT"
    REVIEWED = "REVIEWED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ProcessingStatus(str, enum.Enum):
    """
    Where the processing of a case's recording stands (cases.processing_status,
    0010_processing_status). Stored as text and constrained by the database
    to exactly these values; NULL means "not recorded".
    """
    QUEUED = "queued"
    TRANSCRIBING = "transcribing"
    EXTRACTING = "extracting"
    READY = "ready"
    FAILED = "failed"


PROCESSING_STATUSES = tuple(status.value for status in ProcessingStatus)


class DeclaredLanguage(str, enum.Enum):
    """
    Language the officer declares for a recording at upload
    (cases.declared_language, 0011_upload_intake). Stored as text and
    constrained by the database to exactly these values; NULL means "not
    recorded". Separate from LanguageEnum: it does not select the FIR
    template and is never replaced by the detected language.
    """
    HINDI = "hi"
    ENGLISH = "en"
    MIXED = "mixed"


DECLARED_LANGUAGES = tuple(language.value for language in DeclaredLanguage)

# A case in one of these is being processed (or waits for it): nothing that
# the pipeline reads or writes may be changed meanwhile
# (services/case_status.ensure_not_processing).
ACTIVE_PROCESSING_STATUSES = (
    ProcessingStatus.QUEUED.value,
    ProcessingStatus.TRANSCRIBING.value,
    ProcessingStatus.EXTRACTING.value,
)


class Case(Base):
    """
    Main case record that ties together all related data.

    A case is created either by registration (POST /api/review/cases, no
    audio needed; ``registered_at`` is set) or by the audio-first upload
    (POST /api/upload/audio; every registration column stays NULL).

    The registration columns (migration 0004_case_registration) are all
    nullable: a case created from audio has none of them, and NULL means
    "not recorded". Nothing fills them in by inference. ``id`` is the
    internal Case ID; ``official_fir_number`` is a separate value that only
    an officer enters and that is never generated.
    """
    __tablename__ = "cases"
    
    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True
    )
    language = Column(
        Enum(LanguageEnum),
        nullable=False,
        default=LanguageEnum.ENGLISH,
        comment="Detected language of the audio (hi/en)"
    )
    status = Column(
        Enum(CaseStatusEnum),
        nullable=False,
        default=CaseStatusEnum.DRAFT,
        comment="Current case status in the review workflow"
    )
    created_at = Column(
        DateTime,
        default=utc_now,
        nullable=False
    )
    updated_at = Column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        nullable=False
    )

    # Registration (0004_case_registration). All nullable, no defaults.
    official_fir_number = Column(
        String(64), nullable=True,
        comment="Official FIR number entered by an officer; never generated"
    )
    police_station = Column(String(255), nullable=True)
    district = Column(String(255), nullable=True)
    complainant_name = Column(String(255), nullable=True)
    complainant_address = Column(Text, nullable=True)
    complainant_phone = Column(String(20), nullable=True)
    incident_date = Column(Date, nullable=True)
    incident_time = Column(Time, nullable=True)
    incident_location = Column(Text, nullable=True)
    incident_description = Column(
        Text, nullable=True,
        comment="Officer-entered description; independent of any transcript"
    )
    registering_officer_label = Column(
        String(255), nullable=True,
        comment="Free-text label typed at registration; not an identity"
    )
    registered_at = Column(
        DateTime, nullable=True,
        comment="Server time of registration; NULL for cases created from audio"
    )

    # Processing of the recording (0010_processing_status; declared last:
    # SQLite's ADD COLUMN appends them). Separate from ``status``, the
    # review workflow. All nullable: NULL means "not recorded", which is the
    # value of every case that existed before the migration. Nothing infers
    # them. The CHECK is a column constraint so that create_all() writes the
    # same column definition as the migration.
    processing_status = Column(
        String(16),
        CheckConstraint(
            "processing_status IN (" + ", ".join(f"'{s}'" for s in PROCESSING_STATUSES) + ")",
            name="ck_cases_processing_status_valid",
        ),
        nullable=True,
        comment="queued, transcribing, extracting, ready or failed; NULL = not recorded"
    )
    processing_error_code = Column(
        String(64), nullable=True,
        comment="Code of the latest processing failure; NULL = none recorded"
    )
    processing_updated_at = Column(
        DateTime, nullable=True,
        comment="Server time (UTC) of the latest processing status change"
    )
    processing_attempts = Column(
        Integer, nullable=True,
        comment="Number of times processing was started; NULL = not recorded"
    )

    # Upload intake (0011_upload_intake; declared last: SQLite's ADD COLUMN
    # appends them). Written by the upload, never inferred: NULL for every
    # case that existed before the migration and for every case without an
    # accepted recording. The CHECKs are column constraints with the same
    # names and expressions as the migration, so that create_all() writes
    # the same column definitions.
    declared_language = Column(
        String(8),
        CheckConstraint(
            "declared_language IN (" + ", ".join(f"'{v}'" for v in DECLARED_LANGUAGES) + ")",
            name="ck_cases_declared_language_valid",
        ),
        nullable=True,
        comment="hi, en or mixed, as declared by the officer at upload; NULL = not recorded"
    )
    recording_consent_at = Column(
        DateTime, nullable=True,
        comment="Server time (UTC) the officer confirmed recording consent"
    )
    # The signed-in officer, set by the server from the session, never from
    # the request. Must name an existing officer (triggers
    # cases_consent_officer_reference_*, below), and is set together with
    # recording_consent_at or not at all.
    recording_consent_by = Column(
        UUID(as_uuid=True),
        CheckConstraint(
            "(recording_consent_by IS NULL) = (recording_consent_at IS NULL)",
            name="ck_cases_recording_consent_paired",
        ),
        nullable=True,
        comment="Signed-in officer who confirmed recording consent; NULL = not recorded"
    )
    audio_sha256 = Column(
        String(64),
        CheckConstraint(
            "length(audio_sha256) = 64 AND audio_sha256 NOT GLOB '*[^0-9a-f]*'",
            name="ck_cases_audio_sha256_valid",
        ),
        nullable=True,
        comment="SHA-256 (lower-case hex) of the original upload as accepted"
    )
    audio_duration_seconds = Column(
        Float,
        CheckConstraint("audio_duration_seconds > 0", name="ck_cases_audio_duration_positive"),
        nullable=True,
        comment="Duration of the original upload measured by ffprobe, in seconds"
    )

    # Relationships
    # Every transcript version of the case, oldest first. Deleting the case
    # deletes all of its versions (newest first, see Transcript.parent).
    transcripts = relationship(
        "Transcript",
        back_populates="case",
        order_by="Transcript.version_number",
        cascade="all, delete-orphan"
    )
    entities = relationship(
        "Entity",
        back_populates="case",
        uselist=False,
        cascade="all, delete-orphan"
    )
    fir_draft = relationship(
        "FIRDraft",
        back_populates="case",
        uselist=False,
        cascade="all, delete-orphan"
    )
    # People of the case (0005_case_people). Declared so that deleting the
    # case deletes them (and their roles) before its transcript versions,
    # which their provenance refers to with ON DELETE RESTRICT.
    people = relationship(
        "CasePerson",
        back_populates="case",
        order_by="CasePerson.created_at",
        cascade="all, delete-orphan"
    )
    # Field review (0014_field_review). Declared so that deleting the case
    # deletes them before its transcript versions, which they refer to with
    # ON DELETE RESTRICT (their delete triggers allow it under the case's
    # deletion permit). Audit events are not related: they outlive the case.
    field_decisions = relationship(
        "FieldDecision",
        back_populates="case",
        order_by="(FieldDecision.field_id, FieldDecision.revision)",
        cascade="all, delete-orphan"
    )
    fir_snapshot = relationship(
        "FIRSnapshot",
        back_populates="case",
        uselist=False,
        cascade="all, delete-orphan"
    )
    # The officers who may work on the case (0015_case_officers): its owner
    # and the officers assigned to it. Deleted with the case.
    officers = relationship(
        "CaseOfficer",
        back_populates="case",
        order_by="CaseOfficer.assigned_at",
        cascade="all, delete-orphan"
    )

    @property
    def transcript(self):
        """The current (highest-numbered) transcript version, or None."""
        return self.transcripts[-1] if self.transcripts else None

    def __repr__(self):
        return f"<Case(id={self.id}, language={self.language}, status={self.status})>"


class TranscriptOrigin:
    """
    Where a transcript version came from. Stored as text and constrained by
    the database to exactly these values.
    """
    # Output of the ASR engine, stored by the upload operation and by nothing else.
    ASR_ORIGINAL = "ASR_ORIGINAL"
    # A correction made by a person from an identified parent version.
    HUMAN_CORRECTION = "HUMAN_CORRECTION"
    # A transcript that existed before versioning. Its text could have been
    # edited in place, so it is never presented as original ASR output.
    # Written only by migration 0002_transcript_versions.
    LEGACY_UNVERSIONED = "LEGACY_UNVERSIONED"

    ALL = (ASR_ORIGINAL, HUMAN_CORRECTION, LEGACY_UNVERSIONED)


class IdentityAssurance:
    """How far the author of a human correction has been identified."""
    # The only level that exists: nobody is authenticated in this system.
    UNAUTHENTICATED = "UNAUTHENTICATED"


class ImmutableTranscriptError(RuntimeError):
    """Raised when code tries to change a stored transcript version."""


class Transcript(Base):
    """
    One immutable version of a case's transcript.

    Version 1 is the ASR output (or a legacy transcript); every later version
    is a human correction that names the version it was made from. Rows are
    inserted and never updated: an ORM guard below and database triggers
    reject any change. A correction is a new row.
    """
    __tablename__ = "transcripts"
    __table_args__ = (
        UniqueConstraint("case_id", "version_number",
                         name="uq_transcripts_case_id_version_number"),
        CheckConstraint("version_number >= 1",
                        name="ck_transcripts_version_number_positive"),
        CheckConstraint(
            "origin IN ('ASR_ORIGINAL', 'HUMAN_CORRECTION', 'LEGACY_UNVERSIONED')",
            name="ck_transcripts_origin_valid"),
        CheckConstraint(
            "origin <> 'HUMAN_CORRECTION' OR parent_version_id IS NOT NULL",
            name="ck_transcripts_correction_has_parent"),
        CheckConstraint(
            "(version_number = 1) = (parent_version_id IS NULL)",
            name="ck_transcripts_only_first_version_has_no_parent"),
        CheckConstraint(
            "(origin = 'HUMAN_CORRECTION') = (version_number > 1)",
            name="ck_transcripts_later_versions_are_corrections"),
        CheckConstraint(
            "parent_version_id IS NULL OR parent_version_id <> id",
            name="ck_transcripts_not_its_own_parent"),
        CheckConstraint(
            "identity_assurance IS NULL OR identity_assurance IN ('UNAUTHENTICATED')",
            name="ck_transcripts_identity_assurance_valid"),
        CheckConstraint(
            "(origin = 'HUMAN_CORRECTION') = (identity_assurance IS NOT NULL)",
            name="ck_transcripts_identity_assurance_on_corrections_only"),
        CheckConstraint(
            "origin = 'HUMAN_CORRECTION' OR (author_label IS NULL AND correction_reason IS NULL)",
            name="ck_transcripts_author_fields_on_corrections_only"),
        CheckConstraint(
            "asr_metadata IS NULL OR origin = 'ASR_ORIGINAL'",
            name="ck_transcripts_asr_metadata_on_asr_original_only"),
        # Parent key of the composite foreign keys on entities and
        # fir_drafts: (case_id, id) lets them require that a source version
        # belongs to the same case. It is an index, not a UNIQUE constraint,
        # because a migration can add an index to the existing table without
        # rebuilding it (0003_entity_and_draft_transcript_provenance).
        Index("uq_transcripts_case_id_id", "case_id", "id", unique=True),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True
    )
    case_id = Column(
        UUID(as_uuid=True),
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    # No default on version_number or origin: whoever creates a version must
    # state what it is.
    version_number = Column(
        Integer,
        nullable=False,
        comment="1, 2, 3 ... within a case; defines version order"
    )
    parent_version_id = Column(
        UUID(as_uuid=True),
        ForeignKey(
            "transcripts.id",
            name="fk_transcripts_parent_version_id",
            ondelete="RESTRICT"
        ),
        nullable=True,
        index=True,
        comment="The exact version this one was made from; NULL only for version 1"
    )
    origin = Column(
        String(32),
        nullable=False,
        comment="ASR_ORIGINAL, HUMAN_CORRECTION or LEGACY_UNVERSIONED"
    )
    text = Column(
        Text,
        nullable=False,
        comment="Full transcribed text from audio"
    )
    audio_filename = Column(
        String(255),
        nullable=True,
        comment="Original audio filename"
    )
    duration_seconds = Column(
        String(50),
        nullable=True,
        comment="Audio duration in seconds"
    )
    asr_metadata = Column(
        JSON(none_as_null=True),
        nullable=True,
        comment="ASR execution metadata; only on ASR_ORIGINAL rows"
    )
    author_label = Column(
        String(255),
        nullable=True,
        comment="Free-text label of whoever made a correction; not an identity"
    )
    identity_assurance = Column(
        String(32),
        nullable=True,
        comment="UNAUTHENTICATED for human corrections; NULL otherwise"
    )
    correction_reason = Column(
        Text,
        nullable=True,
        comment="Optional reason given for a correction"
    )
    created_at = Column(
        DateTime,
        default=utc_now,
        nullable=False
    )

    # Relationship back to case
    case = relationship("Case", back_populates="transcripts")

    # The version this one was made from. Declaring it lets the session
    # insert a parent before its correction and delete a correction before
    # its parent, which ON DELETE RESTRICT requires.
    parent = relationship("Transcript", remote_side=[id])

    # The timed segments of an ASR_ORIGINAL version (0012_transcript_segments),
    # inserted with it and never changed or deleted on their own. Deleting the
    # version deletes them in the database (ON DELETE CASCADE) only.
    # - No "delete"/"delete-orphan" cascade: the ORM never issues a DELETE
    #   for a segment (transcript_segments_reject_delete would refuse it).
    # - passive_deletes="all": deleting a version never loads, deletes or
    #   un-links its segments in the ORM, even when they are loaded; the
    #   database cascade does it.
    # Removing a segment from this list would un-link it (an UPDATE): the
    # segment's before_update guard and the update trigger refuse that.
    segments = relationship(
        "TranscriptSegment",
        back_populates="transcript",
        order_by="TranscriptSegment.segment_index",
        cascade="save-update, merge",
        passive_deletes="all",
    )

    def __repr__(self):
        return (
            f"<Transcript(id={self.id}, case_id={self.case_id}, "
            f"version={self.version_number}, origin={self.origin})>"
        )


@event.listens_for(Transcript, "before_update")
def _reject_transcript_update(_mapper, _connection, target):
    """Application-level immutability: a stored version is never changed."""
    if object_session(target).is_modified(target, include_collections=False):
        raise ImmutableTranscriptError(
            "Transcript versions are immutable; create a new version instead."
        )


# Database-level safeguards (SQLite). Migration 0002_transcript_versions
# creates the same triggers; a test keeps the definitions identical.
TRANSCRIPT_TRIGGER_NO_UPDATE = """\
CREATE TRIGGER transcripts_reject_update
BEFORE UPDATE ON transcripts
BEGIN
    SELECT RAISE(ABORT, 'transcript versions are immutable');
END"""

TRANSCRIPT_TRIGGER_PARENT_IS_PREVIOUS_VERSION = """\
CREATE TRIGGER transcripts_parent_is_previous_version
BEFORE INSERT ON transcripts
WHEN NEW.parent_version_id IS NOT NULL
 AND NOT EXISTS (
    SELECT 1 FROM transcripts AS parent
    WHERE parent.id = NEW.parent_version_id
      AND parent.case_id = NEW.case_id
      AND parent.version_number = NEW.version_number - 1
 )
BEGIN
    SELECT RAISE(ABORT, 'transcript parent must be the previous version of the same case');
END"""

# INSERT OR REPLACE (and REPLACE INTO) would delete a conflicting row and
# insert another without any UPDATE, so the update trigger alone does not
# stop it. A BEFORE INSERT trigger runs before SQLite resolves the conflict
# and aborts the statement while the existing row is still in place.
TRANSCRIPT_TRIGGER_NO_REPLACE = """\
CREATE TRIGGER transcripts_reject_replace
BEFORE INSERT ON transcripts
WHEN EXISTS (
    SELECT 1 FROM transcripts AS existing
    WHERE existing.id = NEW.id
       OR (existing.case_id = NEW.case_id
           AND existing.version_number = NEW.version_number)
 )
BEGIN
    SELECT RAISE(ABORT, 'transcript versions are immutable: an existing version cannot be replaced');
END"""

TRANSCRIPT_TRIGGERS = (
    TRANSCRIPT_TRIGGER_NO_UPDATE,
    TRANSCRIPT_TRIGGER_NO_REPLACE,
    TRANSCRIPT_TRIGGER_PARENT_IS_PREVIOUS_VERSION,
)

for _trigger in TRANSCRIPT_TRIGGERS:
    event.listen(
        Transcript.__table__,
        "after_create",
        DDL(_trigger).execute_if(dialect="sqlite"),
    )



class ImmutableTranscriptSegmentError(RuntimeError):
    """Raised when code tries to change a stored transcript segment."""


class TranscriptSegment(Base):
    """
    One timed segment of an ASR_ORIGINAL transcript version (C8).

    ``text`` is exactly ``transcript.text[char_start:char_end]`` (Python
    string indexes, i.e. Unicode code points). ``words_json`` lists the
    segment's words in order: {text, start, end, char_start, char_end,
    probability}, with char offsets into the same transcript text and times
    in seconds of the recording. ``flags`` are the ASR guard flags
    (services/asr/assembly.py); NULL when there are none.

    Segments are written once, with their version, and never changed or
    deleted while it exists: an ORM guard and database triggers reject any
    change, any DELETE while the version exists (deleting the version, e.g.
    with its case, removes them by ON DELETE CASCADE), an insert beyond the
    version's recorded segment count (asr_metadata.segment_count), an insert
    for a version that is not ASR_ORIGINAL, and a segment whose text is not
    the version's text at its offsets.
    """
    __tablename__ = "transcript_segments"
    __table_args__ = (
        UniqueConstraint("transcript_id", "segment_index",
                         name="uq_transcript_segments_transcript_id_segment_index"),
        CheckConstraint("segment_index >= 0",
                        name="ck_transcript_segments_index_non_negative"),
        CheckConstraint("start_seconds >= 0 AND end_seconds >= start_seconds",
                        name="ck_transcript_segments_times_ordered"),
        CheckConstraint("char_start >= 0 AND char_end > char_start",
                        name="ck_transcript_segments_offsets_ordered"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transcript_id = Column(
        UUID(as_uuid=True),
        ForeignKey("transcripts.id", name="fk_transcript_segments_transcript_id",
                   ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="The ASR_ORIGINAL transcript version this segment belongs to"
    )
    segment_index = Column(Integer, nullable=False, comment="0, 1, 2 ... in time order")
    start_seconds = Column(Float, nullable=False, comment="Segment start in the recording")
    end_seconds = Column(Float, nullable=False, comment="Segment end in the recording")
    char_start = Column(Integer, nullable=False,
                        comment="Start offset of the segment in the transcript text")
    char_end = Column(Integer, nullable=False,
                      comment="End offset (exclusive) of the segment in the transcript text")
    text = Column(Text, nullable=False, comment="transcript text[char_start:char_end]")
    words_json = Column(JSON, nullable=False,
                        comment="Words with times and character offsets, in order")
    avg_logprob = Column(Float, nullable=True, comment="Engine's average log probability")
    no_speech_prob = Column(Float, nullable=True, comment="Engine's no-speech probability")
    compression_ratio = Column(Float, nullable=True, comment="Engine's compression ratio")
    flags = Column(JSON(none_as_null=True), nullable=True,
                   comment="ASR guard flags; NULL when there are none")

    transcript = relationship("Transcript", back_populates="segments")

    def __repr__(self):
        return (f"<TranscriptSegment(transcript_id={self.transcript_id}, "
                f"index={self.segment_index})>")


@event.listens_for(TranscriptSegment, "before_update")
def _reject_segment_update(_mapper, _connection, target):
    """Application-level immutability: a stored segment is never changed."""
    if object_session(target).is_modified(target, include_collections=False):
        raise ImmutableTranscriptSegmentError(
            "Transcript segments are immutable; they belong to an immutable version."
        )


# Database-level safeguards (SQLite). Migration 0012_transcript_segments
# creates the same triggers; a test keeps the definitions identical.
SEGMENT_TRIGGER_NO_UPDATE = """\
CREATE TRIGGER transcript_segments_reject_update
BEFORE UPDATE ON transcript_segments
BEGIN
    SELECT RAISE(ABORT, 'transcript segments are immutable');
END"""

SEGMENT_TRIGGER_NO_REPLACE = """\
CREATE TRIGGER transcript_segments_reject_replace
BEFORE INSERT ON transcript_segments
WHEN EXISTS (
    SELECT 1 FROM transcript_segments AS existing
    WHERE existing.id = NEW.id
       OR (existing.transcript_id = NEW.transcript_id
           AND existing.segment_index = NEW.segment_index)
 )
BEGIN
    SELECT RAISE(ABORT, 'transcript segments are immutable: an existing segment cannot be replaced');
END"""

SEGMENT_TRIGGER_MATCHES_VERSION = """\
CREATE TRIGGER transcript_segments_match_version
BEFORE INSERT ON transcript_segments
WHEN NOT EXISTS (
    SELECT 1 FROM transcripts AS version
    WHERE version.id = NEW.transcript_id
      AND version.origin = 'ASR_ORIGINAL'
      AND NEW.segment_index < COALESCE(json_extract(version.asr_metadata, '$.segment_count'), 0)
      AND substr(version.text, NEW.char_start + 1, NEW.char_end - NEW.char_start) = NEW.text
 )
BEGIN
    SELECT RAISE(ABORT, 'a transcript segment must belong to an ASR_ORIGINAL version, within its segment count, and match its text');
END"""

# A segment may only disappear with its version: SQLite runs the ON DELETE
# CASCADE of transcript_segments after the version row is gone, so the
# cascade passes this trigger while a direct DELETE (or delete followed by a
# re-insert with other times or words) is refused.
SEGMENT_TRIGGER_NO_DELETE = """\
CREATE TRIGGER transcript_segments_reject_delete
BEFORE DELETE ON transcript_segments
WHEN EXISTS (
    SELECT 1 FROM transcripts AS version
    WHERE version.id = OLD.transcript_id
 )
BEGIN
    SELECT RAISE(ABORT, 'transcript segments are immutable: a segment of a stored version cannot be deleted');
END"""

SEGMENT_TRIGGERS = (
    SEGMENT_TRIGGER_NO_UPDATE,
    SEGMENT_TRIGGER_NO_REPLACE,
    SEGMENT_TRIGGER_MATCHES_VERSION,
    SEGMENT_TRIGGER_NO_DELETE,
)

for _trigger in SEGMENT_TRIGGERS:
    event.listen(
        TranscriptSegment.__table__,
        "after_create",
        DDL(_trigger).execute_if(dialect="sqlite"),
    )


class TranscriptDeletionPermit(Base):
    """
    Permission to delete the transcript versions of one case, granted only
    by the deletion of that case (services/case_files.delete_case_and_files),
    in the same transaction as the case's DELETE (0012_transcript_segments).

    A transcript version cannot be deleted while its case exists
    (transcripts_reject_delete), unless its case holds a permit. Deleting a
    case needs one: the ORM deletes the versions newest first (the parent
    reference is ON DELETE RESTRICT, so the database cascade alone cannot
    remove a chain of corrections) before the case row. The permit is
    removed with its case (ON DELETE CASCADE); a failed deletion rolls it
    back. Nothing else writes it.
    """
    __tablename__ = "transcript_deletion_permits"

    case_id = Column(
        UUID(as_uuid=True),
        ForeignKey("cases.id", name="fk_transcript_deletion_permits_case_id",
                   ondelete="CASCADE"),
        primary_key=True,
        comment="The case being deleted in this transaction"
    )


# A version may be deleted only once its case is gone (the ON DELETE CASCADE
# from cases runs after the case row is deleted), or while its case is being
# deleted (a permit). Migration 0012_transcript_segments creates the same
# trigger; a test keeps the definitions identical.
TRANSCRIPT_TRIGGER_NO_DELETE = """\
CREATE TRIGGER transcripts_reject_delete
BEFORE DELETE ON transcripts
WHEN EXISTS (
    SELECT 1 FROM cases AS owner
    WHERE owner.id = OLD.case_id
 )
 AND NOT EXISTS (
    SELECT 1 FROM transcript_deletion_permits AS permit
    WHERE permit.case_id = OLD.case_id
 )
BEGIN
    SELECT RAISE(ABORT, 'transcript versions are immutable: a version cannot be deleted while its case exists');
END"""

event.listen(
    Transcript.__table__,
    "after_create",
    DDL(TRANSCRIPT_TRIGGER_NO_DELETE).execute_if(dialect="sqlite"),
)

class Entity(Base):
    """
    Stores extracted named entities from the transcript.
    Uses JSON columns for flexible entity storage.

    Provenance: ``source_transcript_id`` and ``extracted_at`` say which
    transcript version the stored extraction read and when. Both are NULL
    when that is not known (rows that existed before provenance was
    recorded); nothing ever fills them in afterwards by assumption.
    """
    __tablename__ = "entities"
    __table_args__ = (
        # The source version must be a version of this same case.
        ForeignKeyConstraint(
            ["case_id", "source_transcript_id"],
            ["transcripts.case_id", "transcripts.id"],
            name="fk_entities_source_transcript",
            ondelete="RESTRICT"),
        CheckConstraint(
            "(source_transcript_id IS NULL) = (extracted_at IS NULL)",
            name="ck_entities_provenance_complete"),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True
    )
    case_id = Column(
        UUID(as_uuid=True),
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True
    )
    person_names = Column(
        JSON,
        nullable=False,
        default=list,
        comment="List of extracted person names"
    )
    locations = Column(
        JSON,
        nullable=False,
        default=list,
        comment="List of extracted locations/places"
    )
    dates = Column(
        JSON,
        nullable=False,
        default=list,
        comment="List of extracted dates/times"
    )
    incident = Column(
        Text,
        nullable=True,
        comment="Extracted incident description/summary"
    )
    raw_entities = Column(
        JSON,
        nullable=True,
        comment="Raw NER output for debugging"
    )
    created_at = Column(
        DateTime,
        default=utc_now,
        nullable=False
    )
    updated_at = Column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        nullable=False
    )
    
    # No default and no onupdate on either provenance column: they change
    # only when an extraction result is stored, never on a human edit.
    source_transcript_id = Column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Transcript version the stored extraction read; NULL = unknown"
    )
    extracted_at = Column(
        DateTime,
        nullable=True,
        comment="UTC time the extraction finished and its result was prepared "
                "for storage (not the commit time); NULL = unknown"
    )
    # Which extractor produced the stored extraction (0013_extractor_version):
    # services/extraction/service.EXTRACTOR_VERSION, written only with a
    # stored extraction result, in the same transaction. NULL = unknown
    # (every row stored before the column existed); never filled in later.
    extractor_version = Column(
        String(32),
        nullable=True,
        comment="Extractor that produced the stored extraction; NULL = unknown"
    )

    # Relationship back to case
    case = relationship("Case", back_populates="entities")

    # The version the extraction read. One direction only, with no backref:
    # a reverse collection on Transcript would make the session set
    # source_transcript_id to NULL when a version is deleted. It is not
    # view-only, because the session needs it to delete this row before the
    # transcript versions when a case is deleted (ON DELETE RESTRICT).
    source_transcript = relationship(
        "Transcript",
        primaryjoin="Entity.source_transcript_id == Transcript.id",
        foreign_keys=[source_transcript_id]
    )

    def __repr__(self):
        return f"<Entity(id={self.id}, case_id={self.case_id})>"


class FIRDraft(Base):
    """
    Stores the generated FIR draft content.
    Tracks review status and modifications.

    ``source_transcript_id`` is the transcript version the draft was
    generated from, or NULL when that is not known.
    """
    __tablename__ = "fir_drafts"
    __table_args__ = (
        # The source version must be a version of this same case.
        ForeignKeyConstraint(
            ["case_id", "source_transcript_id"],
            ["transcripts.case_id", "transcripts.id"],
            name="fk_fir_drafts_source_transcript",
            ondelete="RESTRICT"),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True
    )
    case_id = Column(
        UUID(as_uuid=True),
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True
    )
    content = Column(
        Text,
        nullable=False,
        comment="Full FIR draft content"
    )
    status = Column(
        Enum(CaseStatusEnum),
        nullable=False,
        default=CaseStatusEnum.DRAFT,
        comment="FIR draft status (mirrors case status)"
    )
    officer_notes = Column(
        Text,
        nullable=True,
        comment="Officer review notes/comments"
    )
    reviewed_by = Column(
        String(255),
        nullable=True,
        comment="Name/ID of reviewing officer"
    )
    approved_by = Column(
        String(255),
        nullable=True,
        comment="Name/ID of approving officer"
    )
    created_at = Column(
        DateTime,
        default=utc_now,
        nullable=False
    )
    updated_at = Column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        nullable=False
    )
    
    # Set only when a draft is generated; never by an edit of its content.
    source_transcript_id = Column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Transcript version consumed when the draft was generated; NULL = unknown"
    )

    # Added by 0006_rejection_attribution (declared last: SQLite's ADD COLUMN
    # appends it). The officer named in the most recent rejection; NULL if the
    # draft was never rejected or the rejection named nobody. Kept when the
    # draft is edited, regenerated, reviewed again or approved: it is history,
    # and the draft's status says whether it is rejected now.
    rejected_by = Column(
        String(255),
        nullable=True,
        comment="Name/ID of the officer who performed the latest rejection"
    )

    # Added by 0007_rejection_reason (declared last: SQLite's ADD COLUMN
    # appends it). The reason given with the most recent rejection; NULL if
    # the draft was never rejected or that rejection gave no reason. Written
    # only by a rejection, independently of officer_notes, and kept as history
    # (like rejected_by) when the draft is edited, regenerated, reviewed
    # again or approved.
    rejection_reason = Column(
        Text,
        nullable=True,
        comment="Reason given with the latest rejection"
    )

    # Added by 0008_approval_time (declared last: SQLite's ADD COLUMN appends
    # it). Server time (naive UTC, core/timeutils.utc_now) at which the draft
    # moved to APPROVED. Written only by that transition; APPROVED is final,
    # so it is never replaced. NULL for drafts approved before it was
    # recorded, and for drafts that are not approved: never inferred.
    approved_at = Column(
        DateTime,
        nullable=True,
        comment="Server time (UTC) the draft was approved; NULL = not recorded"
    )

    # Added by 0009_officer_auth (declared last: SQLite's ADD COLUMN appends
    # them). The authenticated officer behind each recorded action, set by
    # the server from the signed-in session, never from the request body.
    # NULL for actions recorded before sign-in existed: their free-text
    # labels above are kept as unverified history and no officer is inferred
    # from them. A non-NULL value must name an existing officer: enforced by
    # the triggers fir_drafts_officer_reference_* (below), because SQLite
    # cannot add a foreign key to an existing table without rebuilding it. Each mirrors its label: reviewed_by_officer_id is cleared
    # with reviewed_by when the draft returns to DRAFT; the other two are
    # kept as history like approved_by and rejected_by.
    reviewed_by_officer_id = Column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Authenticated officer who reviewed the draft; NULL = none recorded"
    )
    approved_by_officer_id = Column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Authenticated officer who approved the draft; NULL = none recorded"
    )
    rejected_by_officer_id = Column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Authenticated officer who performed the latest rejection; NULL = none recorded"
    )

    # Relationship back to case
    case = relationship("Case", back_populates="fir_draft")

    # One direction only, no backref, not view-only: see Entity.source_transcript.
    source_transcript = relationship(
        "Transcript",
        primaryjoin="FIRDraft.source_transcript_id == Transcript.id",
        foreign_keys=[source_transcript_id]
    )
    
    def __repr__(self):
        return f"<FIRDraft(id={self.id}, case_id={self.case_id}, status={self.status})>"


# ============== Case people and roles (0005_case_people) ==============

class PersonOrigin(str, enum.Enum):
    """
    Where a case person came from. Stored as text and constrained by the
    database to exactly these values.
    """
    # Produced by the AI extraction: an Entity.person_names entry backed by
    # an AI-produced person-name span in Entity.raw_entities (regex output
    # or promoted model output) of the transcript version recorded with it.
    # A name an officer typed or changed in the entity record is never
    # EXTRACTED (see services/case_people.ai_backed_names).
    EXTRACTED = "EXTRACTED"
    # Typed in by an officer. Has no extraction source.
    OFFICER_ADDED = "OFFICER_ADDED"


class PersonRole(str, enum.Enum):
    """
    Roles an officer can assign to a case person. Only an officer assigns a
    role: nothing assigns one automatically (not from extraction, the order
    of names, or anything else).
    """
    COMPLAINANT = "COMPLAINANT"
    VICTIM = "VICTIM"
    ACCUSED = "ACCUSED"
    SUSPECT = "SUSPECT"
    WITNESS = "WITNESS"
    OTHER = "OTHER"


PERSON_NAME_MAX_LENGTH = 255
CONFIRMED_BY_LABEL_MAX_LENGTH = 255


class ImmutablePersonProvenanceError(RuntimeError):
    """Raised when code tries to change what a case person's origin records."""


class CasePerson(Base):
    """
    One person associated with a case.

    - ``origin`` EXTRACTED: created from a stored extraction's person names.
      ``extracted_from_transcript_id`` is the transcript version that
      extraction read (required), and ``name`` is the extracted name.
    - ``origin`` OFFICER_ADDED: typed in by an officer. No extraction source.

    ``case_id``, ``origin`` and ``extracted_from_transcript_id`` never change
    after creation, nor does the name of an EXTRACTED person (an ORM guard
    below and a database trigger reject it).

    Confirmation (``confirmed_against_transcript_id``, ``confirmed_at``,
    ``confirmed_by_label``) records that an officer explicitly confirmed the
    person against one transcript version. It is current only while that
    version is the current one; a later correction makes it stale without
    erasing it. ``confirmed_by_label`` is unauthenticated free text, never an
    identity. Neither extraction nor any other automatic step sets it.
    """
    __tablename__ = "case_people"
    __table_args__ = (
        # Both transcript references must be versions of this same case.
        ForeignKeyConstraint(
            ["case_id", "extracted_from_transcript_id"],
            ["transcripts.case_id", "transcripts.id"],
            name="fk_case_people_extracted_from_transcript",
            ondelete="RESTRICT"),
        ForeignKeyConstraint(
            ["case_id", "confirmed_against_transcript_id"],
            ["transcripts.case_id", "transcripts.id"],
            name="fk_case_people_confirmed_against_transcript",
            ondelete="RESTRICT"),
        CheckConstraint(
            "origin IN ('EXTRACTED', 'OFFICER_ADDED')",
            name="ck_case_people_origin_valid"),
        CheckConstraint(
            "(origin = 'EXTRACTED') = (extracted_from_transcript_id IS NOT NULL)",
            name="ck_case_people_source_only_when_extracted"),
        CheckConstraint(
            "length(name) BETWEEN 1 AND 255 AND name = trim(name)",
            name="ck_case_people_name_valid"),
        CheckConstraint(
            "(confirmed_against_transcript_id IS NULL) = (confirmed_at IS NULL)",
            name="ck_case_people_confirmation_complete"),
        CheckConstraint(
            "confirmed_by_label IS NULL OR (confirmed_at IS NOT NULL "
            "AND length(confirmed_by_label) BETWEEN 1 AND 255)",
            name="ck_case_people_label_only_when_confirmed"),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True
    )
    case_id = Column(
        UUID(as_uuid=True),
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    name = Column(
        String(255),
        nullable=False,
        comment="Display name, trimmed; for EXTRACTED people the extracted name"
    )
    # No default: whoever creates a person must state where it came from.
    origin = Column(
        String(16),
        nullable=False,
        comment="EXTRACTED or OFFICER_ADDED"
    )
    extracted_from_transcript_id = Column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Transcript version the extraction read; set only for EXTRACTED"
    )
    confirmed_against_transcript_id = Column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Transcript version an officer confirmed the person against; NULL = unconfirmed"
    )
    confirmed_at = Column(
        DateTime,
        nullable=True,
        comment="Server time (UTC) of the confirmation"
    )
    confirmed_by_label = Column(
        String(255),
        nullable=True,
        comment="Free-text label typed at confirmation; unauthenticated, not an identity"
    )
    created_at = Column(
        DateTime,
        default=utc_now,
        nullable=False
    )
    updated_at = Column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        nullable=False
    )

    case = relationship("Case", back_populates="people")
    roles = relationship(
        "CasePersonRole",
        back_populates="person",
        order_by="CasePersonRole.created_at",
        cascade="all, delete-orphan"
    )

    # One direction only, no backref, not view-only: see Entity.source_transcript.
    extracted_from_transcript = relationship(
        "Transcript",
        primaryjoin="CasePerson.extracted_from_transcript_id == Transcript.id",
        foreign_keys=[extracted_from_transcript_id]
    )
    confirmed_against_transcript = relationship(
        "Transcript",
        primaryjoin="CasePerson.confirmed_against_transcript_id == Transcript.id",
        foreign_keys=[confirmed_against_transcript_id]
    )

    def __repr__(self):
        return f"<CasePerson(id={self.id}, case_id={self.case_id}, origin={self.origin})>"


@event.listens_for(CasePerson, "before_update")
def _reject_person_provenance_update(_mapper, _connection, target):
    """Application-level guard; the trigger below is the database-level one."""
    state = sa_inspect(target)

    def changed(key):
        return state.attrs[key].history.has_changes()

    # When origin is unchanged, its current value is the stored one.
    if any(changed(key) for key in ("case_id", "origin", "extracted_from_transcript_id")) or (
            changed("name") and target.origin == PersonOrigin.EXTRACTED.value):
        raise ImmutablePersonProvenanceError(
            "A case person's case, origin and extraction source (and an extracted "
            "person's name) cannot be changed; add another person instead."
        )


# Database-level safeguard (SQLite). Migration 0005_case_people creates the
# same trigger; a test keeps the definitions identical.
CASE_PEOPLE_TRIGGER_IMMUTABLE_PROVENANCE = """\
CREATE TRIGGER case_people_reject_provenance_update
BEFORE UPDATE ON case_people
WHEN NEW.case_id IS NOT OLD.case_id
  OR NEW.origin IS NOT OLD.origin
  OR NEW.extracted_from_transcript_id IS NOT OLD.extracted_from_transcript_id
  OR (OLD.origin = 'EXTRACTED' AND NEW.name IS NOT OLD.name)
BEGIN
    SELECT RAISE(ABORT, 'case person origin and extraction source are immutable');
END"""

event.listen(
    CasePerson.__table__,
    "after_create",
    DDL(CASE_PEOPLE_TRIGGER_IMMUTABLE_PROVENANCE).execute_if(dialect="sqlite"),
)


class CasePersonRole(Base):
    """
    One role an officer assigned to a case person. A person can hold several
    roles, each at most once. A role says nothing about confirmation: an
    assigned role does not mean the person is confirmed.
    """
    __tablename__ = "case_person_roles"
    __table_args__ = (
        UniqueConstraint("person_id", "role", name="uq_case_person_roles_person_id_role"),
        CheckConstraint(
            "role IN ('COMPLAINANT', 'VICTIM', 'ACCUSED', 'SUSPECT', 'WITNESS', 'OTHER')",
            name="ck_case_person_roles_role_valid"),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True
    )
    person_id = Column(
        UUID(as_uuid=True),
        ForeignKey("case_people.id", ondelete="CASCADE"),
        nullable=False
    )
    role = Column(
        String(16),
        nullable=False,
        comment="COMPLAINANT, VICTIM, ACCUSED, SUSPECT, WITNESS or OTHER"
    )
    created_at = Column(
        DateTime,
        default=utc_now,
        nullable=False
    )

    person = relationship("CasePerson", back_populates="roles")

    def __repr__(self):
        return f"<CasePersonRole(person_id={self.person_id}, role={self.role})>"


# ============== Officer authentication (0009_officer_auth) ==============

class Officer(Base):
    """
    An authorised officer who can sign in.

    Created only with ``manage_officers.py``; there is no registration
    endpoint. Officers are deactivated, never deleted (trigger
    ``officers_reject_delete``), so that drafts and sessions that reference
    them stay valid. ``badge_id`` is stored trimmed and upper case
    (``core.security.normalise_badge_id``). ``password_hash`` holds a scrypt
    hash, never a password.
    """
    __tablename__ = "officers"
    # Names and expressions identical to 0009_officer_auth (a test compares
    # the model schema with the migrated one).
    __table_args__ = (
        UniqueConstraint("badge_id", name="uq_officers_badge_id"),
        CheckConstraint(
            "length(badge_id) BETWEEN 1 AND 32 "
            "AND badge_id = upper(trim(badge_id)) "
            "AND badge_id NOT GLOB '*[^A-Z0-9/._-]*'",
            name="ck_officers_badge_id_valid"),
        CheckConstraint("length(trim(name)) > 0", name="ck_officers_name_valid"),
        CheckConstraint("length(trim(police_station)) > 0", name="ck_officers_police_station_valid"),
        CheckConstraint("password_hash LIKE 'scrypt$%'", name="ck_officers_password_hash_format"),
        CheckConstraint("is_active IN (0, 1)", name="ck_officers_is_active_boolean"),
        CheckConstraint("failed_login_count >= 0", name="ck_officers_failed_login_count_valid"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    badge_id = Column(String(32), nullable=False,
                      comment="Unique badge ID, trimmed and upper case")
    name = Column(String(255), nullable=False)
    police_station = Column(String(255), nullable=False)
    password_hash = Column(String(255), nullable=False,
                           comment="scrypt$N$r$p$salt$hash (core/security.py); never a password")
    is_active = Column(Boolean, nullable=False, default=True,
                       comment="Inactive officers cannot sign in; officers are never deleted")
    failed_login_count = Column(Integer, nullable=False, default=0, server_default="0",
                                comment="Consecutive failed sign-ins since the last success or lockout")
    locked_until = Column(DateTime, nullable=True,
                          comment="Server time (UTC) until which sign-in is refused; NULL = not locked")
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)
    last_login_at = Column(DateTime, nullable=True)

    @property
    def label(self) -> str:
        """The text recorded in the draft's free-text columns: "Name (BADGE)"."""
        return f"{self.name} ({self.badge_id})"

    def __repr__(self):
        # Never the password hash.
        return f"<Officer(id={self.id}, badge_id={self.badge_id}, active={self.is_active})>"


class OfficerSession(Base):
    """
    A signed-in browser session. Only the SHA-256 hash of the session token
    is stored. A session ends at logout, at the absolute ``expires_at``,
    after the idle limit since ``last_seen_at``, or when its officer is
    deactivated.
    """
    __tablename__ = "officer_sessions"
    __table_args__ = (
        ForeignKeyConstraint(["officer_id"], ["officers.id"],
                             name="fk_officer_sessions_officer", ondelete="RESTRICT"),
        UniqueConstraint("token_hash", name="uq_officer_sessions_token_hash"),
        CheckConstraint(
            "length(token_hash) = 64 AND token_hash NOT GLOB '*[^0-9a-f]*'",
            name="ck_officer_sessions_token_hash_valid"),
        CheckConstraint("expires_at > created_at", name="ck_officer_sessions_expiry_valid"),
        Index("ix_officer_sessions_officer_id", "officer_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    officer_id = Column(UUID(as_uuid=True), nullable=False)
    token_hash = Column(String(64), nullable=False,
                        comment="SHA-256 hex of the session token; the token is never stored")
    created_at = Column(DateTime, nullable=False)
    last_seen_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False,
                        comment="Absolute expiry (UTC); the idle limit is applied to last_seen_at")

    officer = relationship("Officer")

    def __repr__(self):
        # Never the token hash.
        return f"<OfficerSession(id={self.id}, officer_id={self.officer_id})>"


# Database-level safeguards (SQLite). Migration 0009_officer_auth creates
# the same triggers; a test keeps the definitions identical. The reference
# triggers do the work of foreign keys on the officer columns of fir_drafts.
_OFFICER_REFERENCE_CONDITION = """\
WHEN (NEW.reviewed_by_officer_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM officers WHERE id = NEW.reviewed_by_officer_id))
  OR (NEW.approved_by_officer_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM officers WHERE id = NEW.approved_by_officer_id))
  OR (NEW.rejected_by_officer_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM officers WHERE id = NEW.rejected_by_officer_id))
BEGIN
    SELECT RAISE(ABORT, 'fir draft officer reference must name an existing officer');
END"""

FIR_DRAFT_TRIGGER_OFFICER_REFERENCE_INSERT = """\
CREATE TRIGGER fir_drafts_officer_reference_insert
BEFORE INSERT ON fir_drafts
""" + _OFFICER_REFERENCE_CONDITION

FIR_DRAFT_TRIGGER_OFFICER_REFERENCE_UPDATE = """\
CREATE TRIGGER fir_drafts_officer_reference_update
BEFORE UPDATE OF reviewed_by_officer_id, approved_by_officer_id, rejected_by_officer_id
ON fir_drafts
""" + _OFFICER_REFERENCE_CONDITION

OFFICER_TRIGGER_NO_DELETE = """\
CREATE TRIGGER officers_reject_delete
BEFORE DELETE ON officers
BEGIN
    SELECT RAISE(ABORT, 'officers are deactivated, never deleted');
END"""

OFFICER_TRIGGERS = {
    "fir_drafts_officer_reference_insert": FIR_DRAFT_TRIGGER_OFFICER_REFERENCE_INSERT,
    "fir_drafts_officer_reference_update": FIR_DRAFT_TRIGGER_OFFICER_REFERENCE_UPDATE,
    "officers_reject_delete": OFFICER_TRIGGER_NO_DELETE,
}

for _trigger in (FIR_DRAFT_TRIGGER_OFFICER_REFERENCE_INSERT, FIR_DRAFT_TRIGGER_OFFICER_REFERENCE_UPDATE):
    event.listen(FIRDraft.__table__, "after_create", DDL(_trigger).execute_if(dialect="sqlite"))
event.listen(Officer.__table__, "after_create", DDL(OFFICER_TRIGGER_NO_DELETE).execute_if(dialect="sqlite"))


# Migration 0011_upload_intake creates the same triggers; a test keeps the
# definitions identical. They do the work of a foreign key on
# cases.recording_consent_by.
_CONSENT_REFERENCE_CONDITION = """\
WHEN NEW.recording_consent_by IS NOT NULL
     AND NOT EXISTS (SELECT 1 FROM officers WHERE id = NEW.recording_consent_by)
BEGIN
    SELECT RAISE(ABORT, 'recording consent must name an existing officer');
END"""

CASE_TRIGGER_CONSENT_INSERT = """\
CREATE TRIGGER cases_consent_officer_reference_insert
BEFORE INSERT ON cases
""" + _CONSENT_REFERENCE_CONDITION

CASE_TRIGGER_CONSENT_UPDATE = """\
CREATE TRIGGER cases_consent_officer_reference_update
BEFORE UPDATE OF recording_consent_by ON cases
""" + _CONSENT_REFERENCE_CONDITION

CASE_TRIGGERS = {
    "cases_consent_officer_reference_insert": CASE_TRIGGER_CONSENT_INSERT,
    "cases_consent_officer_reference_update": CASE_TRIGGER_CONSENT_UPDATE,
}

for _trigger in CASE_TRIGGERS.values():
    event.listen(Case.__table__, "after_create", DDL(_trigger).execute_if(dialect="sqlite"))


# ============== Field review and approval (0014_field_review) ==============

# The decisions an officer can record on one IIF-I field (C12).
FIELD_DECISION_ACTIONS = ("accept", "edit", "not_stated", "choose", "manual", "reconfirm")
# The actions that record a value (a not_stated decision records none; a
# reconfirmation repeats the decision it reconfirms, with or without one).
FIELD_DECISION_VALUE_ACTIONS = ("accept", "edit", "choose", "manual")
# The only field whose decision records whether the phone owner was confirmed
PHONE_FIELD_ID = "IIF1.06H.INF_TEL_NO"


class ImmutableRecordError(RuntimeError):
    """A field decision, approved snapshot or audit event cannot be changed."""


class FieldDecision(Base):
    """
    One officer decision on one IIF-I field of a case. Append-only: a new
    decision on the same field is a new row with the next ``revision``
    (1, 2, 3 ...); the field's current decision is its highest revision.

    ``ai_field`` is the field as C11 assembly gave it when the decision was
    made (status, candidates, evidence, warnings), kept apart from the
    officer's ``value`` and ``evidence``. ``evidence`` is {start, end, quote}
    in the text of ``source_transcript_id``, and its quote is exactly that
    text[start:end] (trigger ``field_decisions_evidence_matches_transcript``).
    No decision can be added once the case has an approved snapshot.

    The officer is the signed-in officer, set by the server from the session.
    Nothing here may hold an unmasked Aadhaar-like number; the service that
    records decisions refuses one.
    """
    __tablename__ = "field_decisions"
    __table_args__ = (
        UniqueConstraint("case_id", "field_id", "revision",
                         name="uq_field_decisions_case_id_field_id_revision"),
        # The source version must be a version of this same case.
        ForeignKeyConstraint(
            ["case_id", "source_transcript_id"],
            ["transcripts.case_id", "transcripts.id"],
            name="fk_field_decisions_source_transcript",
            ondelete="RESTRICT"),
        ForeignKeyConstraint(["decided_by_officer_id"], ["officers.id"],
                             name="fk_field_decisions_officer", ondelete="RESTRICT"),
        CheckConstraint("revision >= 1", name="ck_field_decisions_revision_positive"),
        CheckConstraint("length(field_id) BETWEEN 1 AND 64", name="ck_field_decisions_field_id_valid"),
        CheckConstraint(
            "action IN ('accept', 'edit', 'not_stated', 'choose', 'manual', 'reconfirm')",
            name="ck_field_decisions_action_valid"),
        CheckConstraint(
            "action NOT IN ('accept', 'edit', 'choose', 'manual') OR value IS NOT NULL",
            name="ck_field_decisions_value_present"),
        CheckConstraint(
            "action <> 'not_stated' OR (value IS NULL AND evidence IS NULL)",
            name="ck_field_decisions_not_stated_has_no_value"),
        CheckConstraint(
            "action NOT IN ('edit', 'choose') OR length(trim(COALESCE(reason, ''))) > 0",
            name="ck_field_decisions_reason_required"),
        CheckConstraint(
            "action <> 'not_stated' OR json_array_length(ai_field, '$.candidates') = 0 "
            "OR length(trim(COALESCE(reason, ''))) > 0",
            name="ck_field_decisions_not_stated_reason"),
        CheckConstraint(
            "json_valid(ai_field) AND json_type(ai_field) = 'object' "
            "AND COALESCE(json_type(ai_field, '$.candidates'), '') = 'array'",
            name="ck_field_decisions_ai_field_object"),
        CheckConstraint(
            "evidence IS NULL OR COALESCE(json_valid(evidence) "
            "AND json_type(evidence) = 'object' "
            "AND json_type(evidence, '$.start') = 'integer' "
            "AND json_type(evidence, '$.end') = 'integer' "
            "AND json_type(evidence, '$.quote') = 'text' "
            "AND json_extract(evidence, '$.start') >= 0 "
            "AND json_extract(evidence, '$.end') > json_extract(evidence, '$.start'), 0)",
            name="ck_field_decisions_evidence_shape"),
        CheckConstraint(
            "phone_owner_confirmed IS NULL "
            "OR (phone_owner_confirmed IN (0, 1) AND field_id = 'IIF1.06H.INF_TEL_NO')",
            name="ck_field_decisions_phone_owner_confirmed"),
        Index("ix_field_decisions_case_id", "case_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    case_id = Column(UUID(as_uuid=True), ForeignKey("cases.id", name="fk_field_decisions_case_id",
                                                    ondelete="CASCADE"), nullable=False)
    field_id = Column(String(64), nullable=False, comment="IIF-I catalogue field id (services/assemble.py)")
    revision = Column(Integer, nullable=False, comment="1, 2, 3 ... per case and field; the highest is current")
    action = Column(String(16), nullable=False,
                    comment="accept, edit, not_stated, choose, manual or reconfirm")
    value = Column(JSON(none_as_null=True), nullable=True,
                   comment="The officer's value; NULL for not_stated")
    evidence = Column(JSON(none_as_null=True), nullable=True,
                      comment="{start, end, quote}: quote = source transcript text[start:end]; NULL = none")
    source_transcript_id = Column(UUID(as_uuid=True), nullable=False,
                                  comment="Transcript version the decision was made against")
    extractor_version = Column(String(32), nullable=False,
                               comment="Extractor of the extraction assembled for the decision")
    ai_field = Column(JSON, nullable=False,
                      comment="The field as assembly gave it at decision time (AI candidates and evidence)")
    reason = Column(Text, nullable=True, comment="Officer's reason; required for edit and choose")
    phone_owner_confirmed = Column(Boolean, nullable=True,
                                   comment="Telephone field only: the officer confirmed whose number it is")
    decided_by_officer_id = Column(UUID(as_uuid=True), nullable=False,
                                   comment="Signed-in officer who made the decision")
    decided_at = Column(DateTime, nullable=False, default=utc_now, comment="Server time (UTC)")

    case = relationship("Case", back_populates="field_decisions")
    # One direction only, not view-only: see Entity.source_transcript.
    source_transcript = relationship(
        "Transcript",
        primaryjoin="FieldDecision.source_transcript_id == Transcript.id",
        foreign_keys=[source_transcript_id]
    )
    decided_by = relationship("Officer", foreign_keys=[decided_by_officer_id])

    def __repr__(self):
        # Never the value, evidence or reason.
        return (f"<FieldDecision(id={self.id}, case_id={self.case_id}, field_id={self.field_id}, "
                f"revision={self.revision}, action={self.action})>")


class FIRSnapshot(Base):
    """
    The approved fields of a case: one per case, written once by approval
    and never changed.

    ``payload`` is the canonical JSON text of the snapshot (keys sorted,
    compact separators, UTF-8, strings NFC) and ``content_sha256`` the
    SHA-256 of exactly that text, so the hash can be checked against the
    stored payload at any time. The approver and the approval time are
    columns, not part of the hashed content.
    """
    __tablename__ = "fir_snapshots"
    __table_args__ = (
        UniqueConstraint("case_id", name="uq_fir_snapshots_case_id"),
        ForeignKeyConstraint(
            ["case_id", "source_transcript_id"],
            ["transcripts.case_id", "transcripts.id"],
            name="fk_fir_snapshots_source_transcript",
            ondelete="RESTRICT"),
        ForeignKeyConstraint(["approved_by_officer_id"], ["officers.id"],
                             name="fk_fir_snapshots_officer", ondelete="RESTRICT"),
        CheckConstraint("json_valid(payload) AND json_type(payload) = 'object'",
                        name="ck_fir_snapshots_payload_object"),
        CheckConstraint(
            "length(content_sha256) = 64 AND content_sha256 NOT GLOB '*[^0-9a-f]*'",
            name="ck_fir_snapshots_content_sha256_valid"),
        CheckConstraint("length(catalogue_version) BETWEEN 1 AND 32",
                        name="ck_fir_snapshots_catalogue_version_valid"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    case_id = Column(UUID(as_uuid=True), ForeignKey("cases.id", name="fk_fir_snapshots_case_id",
                                                    ondelete="CASCADE"), nullable=False)
    payload = Column(Text, nullable=False, comment="Canonical JSON text of the approved fields")
    content_sha256 = Column(String(64), nullable=False, comment="SHA-256 (hex) of payload")
    source_transcript_id = Column(UUID(as_uuid=True), nullable=False,
                                  comment="Transcript version the approved fields rest on")
    extractor_version = Column(String(32), nullable=False,
                               comment="Extractor of the extraction the fields were assembled from")
    catalogue_version = Column(String(32), nullable=False, comment="Version of the IIF-I field catalogue")
    approved_by_officer_id = Column(UUID(as_uuid=True), nullable=False,
                                    comment="Signed-in officer who approved")
    approved_at = Column(DateTime, nullable=False, default=utc_now, comment="Server time (UTC)")

    case = relationship("Case", back_populates="fir_snapshot")
    # One direction only, not view-only: see Entity.source_transcript.
    source_transcript = relationship(
        "Transcript",
        primaryjoin="FIRSnapshot.source_transcript_id == Transcript.id",
        foreign_keys=[source_transcript_id]
    )
    approved_by = relationship("Officer", foreign_keys=[approved_by_officer_id])

    def __repr__(self):
        # Never the payload.
        return f"<FIRSnapshot(id={self.id}, case_id={self.case_id}, sha256={self.content_sha256})>"


class AuditEvent(Base):
    """
    One audited action (services/audit.py, which writes it in the same
    transaction as the action). Append-only: never updated or deleted.

    ``case_id`` and ``decision_id`` have no foreign key, so the history
    survives the deletion of its case. ``details`` holds whitelisted
    metadata only: never a field value, transcript text, evidence quote,
    reason text or Aadhaar-like number.
    """
    __tablename__ = "audit_events"
    __table_args__ = (
        ForeignKeyConstraint(["officer_id"], ["officers.id"],
                             name="fk_audit_events_officer", ondelete="RESTRICT"),
        CheckConstraint(
            "length(action) BETWEEN 3 AND 48 AND action GLOB '[a-z]*.[a-z]*' "
            "AND action NOT GLOB '*[^a-z._]*'",
            name="ck_audit_events_action_valid"),
        CheckConstraint("field_id IS NULL OR length(field_id) BETWEEN 1 AND 64",
                        name="ck_audit_events_field_id_valid"),
        CheckConstraint("json_valid(details) AND json_type(details) = 'object'",
                        name="ck_audit_events_details_object"),
        Index("ix_audit_events_case_id", "case_id"),
        Index("ix_audit_events_occurred_at", "occurred_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    occurred_at = Column(DateTime, nullable=False, default=utc_now, comment="Server time (UTC)")
    officer_id = Column(UUID(as_uuid=True), nullable=False, comment="Signed-in officer who acted")
    case_id = Column(UUID(as_uuid=True), nullable=True,
                     comment="Case acted on; no foreign key, so the event outlives the case")
    action = Column(String(48), nullable=False, comment="What was done, e.g. field.accept")
    field_id = Column(String(64), nullable=True, comment="IIF-I field id, when the action is on one")
    decision_id = Column(UUID(as_uuid=True), nullable=True,
                         comment="The field decision recorded, if any; no foreign key")
    details = Column(JSON, nullable=False, default=dict,
                     comment="Whitelisted metadata only (services/audit.py)")

    officer = relationship("Officer", foreign_keys=[officer_id])

    def __repr__(self):
        return f"<AuditEvent(id={self.id}, action={self.action}, case_id={self.case_id})>"


@event.listens_for(FieldDecision, "before_update")
@event.listens_for(FIRSnapshot, "before_update")
@event.listens_for(AuditEvent, "before_update")
def _reject_review_record_update(_mapper, _connection, target):
    """Application-level immutability; the triggers below are the database-level one."""
    if object_session(target).is_modified(target, include_collections=False):
        raise ImmutableRecordError(
            f"{type(target).__name__} rows are append-only and cannot be changed."
        )


# Database-level safeguards (SQLite). Migration 0014_field_review creates the
# same triggers; a test keeps the definitions identical.
FIELD_DECISION_TRIGGER_NO_UPDATE = """\
CREATE TRIGGER field_decisions_reject_update
BEFORE UPDATE ON field_decisions
BEGIN
    SELECT RAISE(ABORT, 'field decisions are append-only');
END"""

# INSERT OR REPLACE would swap a stored decision out without an UPDATE (see
# transcripts_reject_replace).
FIELD_DECISION_TRIGGER_NO_REPLACE = """\
CREATE TRIGGER field_decisions_reject_replace
BEFORE INSERT ON field_decisions
WHEN EXISTS (
    SELECT 1 FROM field_decisions AS existing
    WHERE existing.id = NEW.id
       OR (existing.case_id = NEW.case_id
           AND existing.field_id = NEW.field_id
           AND existing.revision = NEW.revision)
 )
BEGIN
    SELECT RAISE(ABORT, 'field decisions are append-only: an existing decision cannot be replaced');
END"""

# Revisions of one field are 1, 2, 3 ... with no gap: a decision can only be
# the next one.
FIELD_DECISION_TRIGGER_NEXT_REVISION = """\
CREATE TRIGGER field_decisions_next_revision
BEFORE INSERT ON field_decisions
WHEN NEW.revision <> 1 + COALESCE((
    SELECT MAX(existing.revision) FROM field_decisions AS existing
    WHERE existing.case_id = NEW.case_id AND existing.field_id = NEW.field_id
 ), 0)
BEGIN
    SELECT RAISE(ABORT, 'a field decision must be the next revision of its field');
END"""

# Approval locks the fields: no decision once the case has a snapshot.
FIELD_DECISION_TRIGGER_NOT_AFTER_APPROVAL = """\
CREATE TRIGGER field_decisions_reject_after_approval
BEFORE INSERT ON field_decisions
WHEN EXISTS (
    SELECT 1 FROM fir_snapshots AS snapshot
    WHERE snapshot.case_id = NEW.case_id
 )
BEGIN
    SELECT RAISE(ABORT, 'the case is approved: its field decisions cannot be changed');
END"""

# The C11 invariant, for decisions: evidence quotes the source version exactly
# (SQLite's substr counts characters, as Python string indexes do).
FIELD_DECISION_TRIGGER_EVIDENCE_MATCHES = """\
CREATE TRIGGER field_decisions_evidence_matches_transcript
BEFORE INSERT ON field_decisions
WHEN NEW.evidence IS NOT NULL
 AND NOT EXISTS (
    SELECT 1 FROM transcripts AS version
    WHERE version.id = NEW.source_transcript_id
      AND version.case_id = NEW.case_id
      AND json_extract(NEW.evidence, '$.end') <= length(version.text)
      AND substr(version.text,
                 json_extract(NEW.evidence, '$.start') + 1,
                 json_extract(NEW.evidence, '$.end') - json_extract(NEW.evidence, '$.start'))
          = json_extract(NEW.evidence, '$.quote')
 )
BEGIN
    SELECT RAISE(ABORT, 'field decision evidence must be the exact text of its transcript version');
END"""

# A decision disappears only with its case: by the ON DELETE CASCADE (run
# after the case row is gone) or while the case is being deleted (a permit).
FIELD_DECISION_TRIGGER_NO_DELETE = """\
CREATE TRIGGER field_decisions_reject_delete
BEFORE DELETE ON field_decisions
WHEN EXISTS (
    SELECT 1 FROM cases AS owner
    WHERE owner.id = OLD.case_id
 )
 AND NOT EXISTS (
    SELECT 1 FROM transcript_deletion_permits AS permit
    WHERE permit.case_id = OLD.case_id
 )
BEGIN
    SELECT RAISE(ABORT, 'field decisions are append-only: a decision cannot be deleted while its case exists');
END"""

FIR_SNAPSHOT_TRIGGER_NO_UPDATE = """\
CREATE TRIGGER fir_snapshots_reject_update
BEFORE UPDATE ON fir_snapshots
BEGIN
    SELECT RAISE(ABORT, 'an approved snapshot is immutable');
END"""

FIR_SNAPSHOT_TRIGGER_NO_REPLACE = """\
CREATE TRIGGER fir_snapshots_reject_replace
BEFORE INSERT ON fir_snapshots
WHEN EXISTS (
    SELECT 1 FROM fir_snapshots AS existing
    WHERE existing.id = NEW.id OR existing.case_id = NEW.case_id
 )
BEGIN
    SELECT RAISE(ABORT, 'an approved snapshot is immutable: the case already has one');
END"""

FIR_SNAPSHOT_TRIGGER_NO_DELETE = """\
CREATE TRIGGER fir_snapshots_reject_delete
BEFORE DELETE ON fir_snapshots
WHEN EXISTS (
    SELECT 1 FROM cases AS owner
    WHERE owner.id = OLD.case_id
 )
 AND NOT EXISTS (
    SELECT 1 FROM transcript_deletion_permits AS permit
    WHERE permit.case_id = OLD.case_id
 )
BEGIN
    SELECT RAISE(ABORT, 'an approved snapshot cannot be deleted while its case exists');
END"""

AUDIT_TRIGGER_NO_UPDATE = """\
CREATE TRIGGER audit_events_reject_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only');
END"""

AUDIT_TRIGGER_NO_DELETE = """\
CREATE TRIGGER audit_events_reject_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only');
END"""

AUDIT_TRIGGER_NO_REPLACE = """\
CREATE TRIGGER audit_events_reject_replace
BEFORE INSERT ON audit_events
WHEN EXISTS (
    SELECT 1 FROM audit_events AS existing
    WHERE existing.id = NEW.id
 )
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only: an existing event cannot be replaced');
END"""

FIELD_DECISION_TRIGGERS = {
    "field_decisions_reject_update": FIELD_DECISION_TRIGGER_NO_UPDATE,
    "field_decisions_reject_replace": FIELD_DECISION_TRIGGER_NO_REPLACE,
    "field_decisions_next_revision": FIELD_DECISION_TRIGGER_NEXT_REVISION,
    "field_decisions_reject_after_approval": FIELD_DECISION_TRIGGER_NOT_AFTER_APPROVAL,
    "field_decisions_evidence_matches_transcript": FIELD_DECISION_TRIGGER_EVIDENCE_MATCHES,
    "field_decisions_reject_delete": FIELD_DECISION_TRIGGER_NO_DELETE,
}
FIR_SNAPSHOT_TRIGGERS = {
    "fir_snapshots_reject_update": FIR_SNAPSHOT_TRIGGER_NO_UPDATE,
    "fir_snapshots_reject_replace": FIR_SNAPSHOT_TRIGGER_NO_REPLACE,
    "fir_snapshots_reject_delete": FIR_SNAPSHOT_TRIGGER_NO_DELETE,
}
AUDIT_TRIGGERS = {
    "audit_events_reject_update": AUDIT_TRIGGER_NO_UPDATE,
    "audit_events_reject_delete": AUDIT_TRIGGER_NO_DELETE,
    "audit_events_reject_replace": AUDIT_TRIGGER_NO_REPLACE,
}

for _table, _triggers in ((FieldDecision.__table__, FIELD_DECISION_TRIGGERS),
                          (FIRSnapshot.__table__, FIR_SNAPSHOT_TRIGGERS),
                          (AuditEvent.__table__, AUDIT_TRIGGERS)):
    for _trigger in _triggers.values():
        event.listen(_table, "after_create", DDL(_trigger).execute_if(dialect="sqlite"))


# ============== Case officers (0015_case_officers) ==============

CASE_OFFICER_OWNER = "owner"
CASE_OFFICER_ASSIGNED = "assigned"
CASE_OFFICER_ROLES = (CASE_OFFICER_OWNER, CASE_OFFICER_ASSIGNED)


class CaseOfficer(Base):
    """
    An officer who may work on a case (services/case_access.py).

    Each case has at most one ``owner`` (the officer who created it, until
    ownership is transferred) and any number of ``assigned`` officers, whom
    the owner added. Only these officers can read or change the case, review
    and decide its fields, approve it or download its PDF; to every other
    officer it does not exist (404). A case created before 0015 has no row:
    nobody can open it until an operator assigns it (manage_officers.py
    assign-case). Every change is audited (case.officer_*).
    """
    __tablename__ = "case_officers"
    # Names and expressions identical to 0015_case_officers (a test compares
    # the model schema with the migrated one).
    __table_args__ = (
        ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_case_officers_case_id",
                             ondelete="CASCADE"),
        ForeignKeyConstraint(["officer_id"], ["officers.id"], name="fk_case_officers_officer_id",
                             ondelete="RESTRICT"),
        ForeignKeyConstraint(["assigned_by_officer_id"], ["officers.id"],
                             name="fk_case_officers_assigned_by_officer_id", ondelete="RESTRICT"),
        UniqueConstraint("case_id", "officer_id", name="uq_case_officers_case_id_officer_id"),
        CheckConstraint("role IN ('owner', 'assigned')", name="ck_case_officers_role_valid"),
        Index("uq_case_officers_one_owner", "case_id", unique=True,
              sqlite_where=text("role = 'owner'")),
        Index("ix_case_officers_officer_id", "officer_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    case_id = Column(UUID(as_uuid=True), nullable=False)
    officer_id = Column(UUID(as_uuid=True), nullable=False)
    role = Column(String(8), nullable=False)
    assigned_by_officer_id = Column(UUID(as_uuid=True), nullable=False)
    assigned_at = Column(DateTime, nullable=False, default=utc_now)

    case = relationship("Case", back_populates="officers")
    officer = relationship("Officer", foreign_keys=[officer_id])

    def __repr__(self):
        return f"<CaseOfficer(case_id={self.case_id}, officer_id={self.officer_id}, role={self.role})>"


# ============== The approval invariant ==============

APPROVAL_INVARIANT = (
    "A case becomes APPROVED only through field approval (C12), together with its "
    "immutable FIR snapshot; an FIR draft is never approved."
)


class ApprovalInvariantError(RuntimeError):
    """A flush would approve a case without its snapshot, or approve an FIR draft."""


def _is_approved_status(value) -> bool:
    return getattr(value, "value", value) == CaseStatusEnum.APPROVED.value


def _status_becomes_approved(session, obj) -> bool:
    if not _is_approved_status(obj.status):
        return False
    return obj in session.new or bool(sa_inspect(obj).attrs.status.history.added)


@event.listens_for(Session, "before_flush")
def _enforce_approval_invariant(session, _flush_context, _instances):
    """
    Refuse (ApprovalInvariantError, nothing written) a flush that sets a
    case to APPROVED without a snapshot of that case in the same flush or
    already stored, or that sets an FIR draft to APPROVED. Applies to every
    session, so no route or service can approve any other way. Rows changed
    by raw SQL are not seen here: the snapshot lock (case_status.is_approved)
    and the immutability triggers cover those.
    """
    changed = [obj for obj in list(session.new) + list(session.dirty)
               if isinstance(obj, (Case, FIRDraft))]
    if not changed:
        return
    pending = {obj.case_id for obj in session.new if isinstance(obj, FIRSnapshot)}
    for obj in changed:
        if not _status_becomes_approved(session, obj):
            continue
        if isinstance(obj, FIRDraft):
            raise ApprovalInvariantError(APPROVAL_INVARIANT)
        if obj.id is not None and obj.id in pending:
            continue
        with session.no_autoflush:
            stored = obj.id is not None and session.query(FIRSnapshot.id).filter(
                FIRSnapshot.case_id == obj.id).first() is not None
        if not stored:
            raise ApprovalInvariantError(APPROVAL_INVARIANT)
