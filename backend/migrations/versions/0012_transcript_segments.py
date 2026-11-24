"""Transcript segments: the timed segments and words of an ASR original version.

Revision ID: 0012_transcript_segments
Revises: 0011_upload_intake
Create Date: 2026-11-24

What changes (C8, local ASR adapter):

- New table ``transcript_segments``: one row per timed segment of an
  ``ASR_ORIGINAL`` transcript version, with
  - ``transcript_id`` -> ``transcripts.id`` (ON DELETE CASCADE: deleting a
    case deletes its versions, and with them their segments);
  - ``segment_index`` (0, 1, 2 ... in time order; UNIQUE per version);
  - ``start_seconds`` / ``end_seconds`` in the recording;
  - ``char_start`` / ``char_end``: the segment's offsets in the version's
    text; ``text`` is exactly that slice;
  - ``words_json``: the words, each with times and character offsets;
  - the engine's ``avg_logprob``, ``no_speech_prob``, ``compression_ratio``
    and the ASR guard ``flags``.
  CHECKs: index >= 0; 0 <= start <= end; 0 <= char_start < char_end.
- Index ``ix_transcript_segments_transcript_id``.
- New table ``transcript_deletion_permits`` (``case_id`` primary key ->
  ``cases.id`` ON DELETE CASCADE): a case being deleted, written only by
  the deletion of that case, in the same transaction.
- Five triggers, created last:
  - ``transcript_segments_reject_update``: every UPDATE is rejected;
  - ``transcript_segments_reject_replace``: an INSERT colliding with an
    existing id or (transcript_id, segment_index) is rejected, which is how
    INSERT OR REPLACE would otherwise swap a row out without an UPDATE;
  - ``transcript_segments_match_version``: an INSERT is rejected unless the
    version is ``ASR_ORIGINAL``, the index is below the segment count
    recorded in the version's ``asr_metadata`` (so no segment can be added
    to a stored version later), and ``text`` equals the version's text at
    ``[char_start, char_end)`` (SQLite's substr counts characters, as
    Python string indexes do);
  - ``transcript_segments_reject_delete``: a DELETE is rejected while the
    segment's version exists, so a stored segment can neither be removed
    nor deleted and re-inserted with other times or words. SQLite performs
    the ON DELETE CASCADE after the version row is gone, so deleting a case
    (and with it its versions) still removes their segments.
  - ``transcripts_reject_delete``: a transcript version cannot be deleted
    while its case exists, unless the case holds a deletion permit. The
    application deletes a case by granting the permit and then deleting
    the versions newest first and the case (the parent reference is ON
    DELETE RESTRICT, so the cascade alone cannot remove a chain of
    corrections); the permit goes with the case. A version whose case is
    already gone (the ON DELETE CASCADE from ``cases``) is never refused.

No other table is changed. Existing transcript versions get no segments:
none were ever recorded, and none are invented.

Downgrade drops the triggers, the index and both tables. It refuses,
changing nothing, while any segment exists.

This migration is implemented for SQLite only. On any other database it
stops before changing anything.

This revision does not import the models.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0012_transcript_segments"
down_revision = "0011_upload_intake"
branch_labels = None
depends_on = None

TABLE = "transcript_segments"
PERMITS = "transcript_deletion_permits"
PERMITS_FOREIGN_KEY = "fk_transcript_deletion_permits_case_id"
INDEX = "ix_transcript_segments_transcript_id"
FOREIGN_KEY = "fk_transcript_segments_transcript_id"
UNIQUE = "uq_transcript_segments_transcript_id_segment_index"
INDEX_CHECK = "ck_transcript_segments_index_non_negative"
TIMES_CHECK = "ck_transcript_segments_times_ordered"
OFFSETS_CHECK = "ck_transcript_segments_offsets_ordered"

# Present at 0011. This revision must leave them alone.
EXISTING_TRIGGERS = (
    "case_people_reject_provenance_update",
    "cases_consent_officer_reference_insert",
    "cases_consent_officer_reference_update",
    "fir_drafts_officer_reference_insert",
    "fir_drafts_officer_reference_update",
    "officers_reject_delete",
    "transcripts_parent_is_previous_version",
    "transcripts_reject_replace",
    "transcripts_reject_update",
)

APP_TABLES = (
    "cases", "transcripts", "entities", "fir_drafts", "case_people", "case_person_roles",
    "officers", "officer_sessions",
)

# Identical to the models' SEGMENT_TRIGGERS and TRANSCRIPT_TRIGGER_NO_DELETE
# (a test compares them).
TRIGGER_NO_UPDATE = """\
CREATE TRIGGER transcript_segments_reject_update
BEFORE UPDATE ON transcript_segments
BEGIN
    SELECT RAISE(ABORT, 'transcript segments are immutable');
END"""

TRIGGER_NO_REPLACE = """\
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

TRIGGER_MATCHES_VERSION = """\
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

TRIGGER_NO_DELETE = """\
CREATE TRIGGER transcript_segments_reject_delete
BEFORE DELETE ON transcript_segments
WHEN EXISTS (
    SELECT 1 FROM transcripts AS version
    WHERE version.id = OLD.transcript_id
 )
BEGIN
    SELECT RAISE(ABORT, 'transcript segments are immutable: a segment of a stored version cannot be deleted');
END"""

TRIGGER_TRANSCRIPT_NO_DELETE = """\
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

NEW_TRIGGERS = {
    "transcript_segments_reject_update": TRIGGER_NO_UPDATE,
    "transcript_segments_reject_replace": TRIGGER_NO_REPLACE,
    "transcript_segments_match_version": TRIGGER_MATCHES_VERSION,
    "transcript_segments_reject_delete": TRIGGER_NO_DELETE,
    "transcripts_reject_delete": TRIGGER_TRANSCRIPT_NO_DELETE,
}
ALL_TRIGGERS = tuple(sorted(EXISTING_TRIGGERS + tuple(NEW_TRIGGERS)))


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0012_transcript_segments is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the transcript segments migration found "
            f"{count} violation(s). Nothing is repaired or deleted automatically; "
            "the migration was rolled back."
        )


def _triggers() -> tuple:
    rows = op.get_bind().execute(sa.text(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' ORDER BY name"
    ))
    return tuple(row[0] for row in rows)


def _stop_unless_triggers_are(expected: tuple, when: str) -> None:
    if _triggers() != expected:
        raise RuntimeError(
            f"The expected triggers are not all present {when} the transcript "
            "segments migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in APP_TABLES)


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_are(EXISTING_TRIGGERS, "before")
    counts_before = _row_counts()

    # 2. The table and its index, as create_all() writes them for the model.
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transcript_id", postgresql.UUID(as_uuid=True), nullable=False,
                  comment="The ASR_ORIGINAL transcript version this segment belongs to"),
        sa.Column("segment_index", sa.Integer(), nullable=False, comment="0, 1, 2 ... in time order"),
        sa.Column("start_seconds", sa.Float(), nullable=False, comment="Segment start in the recording"),
        sa.Column("end_seconds", sa.Float(), nullable=False, comment="Segment end in the recording"),
        sa.Column("char_start", sa.Integer(), nullable=False,
                  comment="Start offset of the segment in the transcript text"),
        sa.Column("char_end", sa.Integer(), nullable=False,
                  comment="End offset (exclusive) of the segment in the transcript text"),
        sa.Column("text", sa.Text(), nullable=False, comment="transcript text[char_start:char_end]"),
        sa.Column("words_json", sa.JSON(), nullable=False,
                  comment="Words with times and character offsets, in order"),
        sa.Column("avg_logprob", sa.Float(), nullable=True, comment="Engine's average log probability"),
        sa.Column("no_speech_prob", sa.Float(), nullable=True, comment="Engine's no-speech probability"),
        sa.Column("compression_ratio", sa.Float(), nullable=True, comment="Engine's compression ratio"),
        sa.Column("flags", sa.JSON(none_as_null=True), nullable=True,
                  comment="ASR guard flags; NULL when there are none"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("transcript_id", "segment_index", name=UNIQUE),
        sa.CheckConstraint("segment_index >= 0", name=INDEX_CHECK),
        sa.CheckConstraint("start_seconds >= 0 AND end_seconds >= start_seconds", name=TIMES_CHECK),
        sa.CheckConstraint("char_start >= 0 AND char_end > char_start", name=OFFSETS_CHECK),
        sa.ForeignKeyConstraint(["transcript_id"], ["transcripts.id"], name=FOREIGN_KEY,
                                ondelete="CASCADE"),
    )
    op.create_index(INDEX, TABLE, ["transcript_id"], unique=False)
    op.create_table(
        PERMITS,
        sa.Column("case_id", postgresql.UUID(as_uuid=True), nullable=False,
                  comment="The case being deleted in this transaction"),
        sa.PrimaryKeyConstraint("case_id"),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name=PERMITS_FOREIGN_KEY,
                                ondelete="CASCADE"),
    )

    # 3. The immutability triggers, last.
    for ddl in NEW_TRIGGERS.values():
        op.execute(sa.text(ddl))

    # 4. Post-checks.
    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_are(ALL_TRIGGERS, "after")
    segments = _scalar(f"SELECT COUNT(*) FROM {TABLE}")
    permits = _scalar(f"SELECT COUNT(*) FROM {PERMITS}")
    if _row_counts() != counts_before or segments or permits:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, segments={segments}, "
            f"permits={permits}). "
            "The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0011 schema. Allowed only when it loses nothing: no segment
    may exist. Otherwise restore from a backup.
    """
    _require_sqlite()

    would_be_lost = _scalar(f"SELECT COUNT(*) FROM {TABLE}")
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} transcript segment(s) exist, which the "
            "earlier schema cannot hold. Nothing was changed."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_are(ALL_TRIGGERS, "before")
    counts_before = _row_counts()

    for name in NEW_TRIGGERS:
        op.execute(sa.text(f"DROP TRIGGER {name}"))
    # A permit exists only inside the transaction that deletes its case
    op.drop_table(PERMITS)
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_table(TABLE)

    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_are(EXISTING_TRIGGERS, "after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). The downgrade was rolled back."
        )
