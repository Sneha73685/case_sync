"""Transcript versions: each ``transcripts`` row becomes one immutable version.

Revision ID: 0002_transcript_versions
Revises: 0001_baseline
Create Date: 2026-11-15

What changes (table ``transcripts`` only; no other table is touched):

- New columns: ``version_number``, ``parent_version_id``, ``origin``,
  ``asr_metadata``, ``author_label``, ``identity_assurance``,
  ``correction_reason``.
- The UNIQUE index on ``case_id`` becomes a plain index; uniqueness moves to
  ``(case_id, version_number)``.
- ``parent_version_id`` references ``transcripts.id`` with ON DELETE RESTRICT.
- CHECK constraints tie origin, parent, version number and attribution
  together (see ``_create_versioned_table``).
- Three triggers, created LAST: one rejects every UPDATE of a transcript
  row; one rejects an INSERT that collides with an existing version's id or
  (case_id, version_number), which is how INSERT OR REPLACE would otherwise
  swap a row out without an UPDATE; one rejects an INSERT whose parent is
  not the previous version of the same case. There is no DELETE trigger.

Existing rows: every row that exists when this migration runs becomes
version 1 with origin ``LEGACY_UNVERSIONED``. It is never labelled
``ASR_ORIGINAL``: the application used to allow in-place edits, so the text
cannot be shown to be the engine's original output. No ASR metadata, author
or identity is invented. Text and all other existing values are copied
unchanged; no row is deleted.

SQLite handling: SQLite cannot add these constraints in place, so the table
is rebuilt by the procedure SQLite documents (create new table, copy rows,
drop old, rename). It is written out explicitly instead of using Alembic's
batch mode, because batch mode reflects the existing table and SQLite
reports the declared type ``UUID`` as NUMERIC. The whole migration runs in
one transaction with foreign-key enforcement off (migrations/env.py);
integrity is checked before and after, and a failure leaves the database as
it was.

This migration is implemented for SQLite only. On any other database it
stops before changing anything, because the immutability trigger is not
implemented there.

This revision does not import the models.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_transcript_versions"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None

NEW_TABLE = "transcripts_m1_versioned"
OLD_SHAPE_TABLE = "transcripts_m1_baseline"

ORIGINS = ("ASR_ORIGINAL", "HUMAN_CORRECTION", "LEGACY_UNVERSIONED")

# Kept identical to models/models.py (a test compares them).
TRIGGER_NO_UPDATE = """\
CREATE TRIGGER transcripts_reject_update
BEFORE UPDATE ON transcripts
BEGIN
    SELECT RAISE(ABORT, 'transcript versions are immutable');
END"""

TRIGGER_NO_REPLACE = """\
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

TRIGGER_PARENT_IS_PREVIOUS_VERSION = """\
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


def _uuid():
    return postgresql.UUID(as_uuid=True)


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0002_transcript_versions is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _foreign_key_violations() -> int:
    """Number of foreign-key violations. Only the count is ever used."""
    return len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())


def _stop_on_foreign_key_violations(when: str) -> None:
    count = _foreign_key_violations()
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the transcript migration found {count} "
            "violation(s). Nothing is repaired or deleted automatically; the "
            "migration was rolled back."
        )


def _create_versioned_table(name: str) -> None:
    op.create_table(
        name,
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False,
                  comment="1, 2, 3 ... within a case; defines version order"),
        sa.Column("parent_version_id", _uuid(), nullable=True,
                  comment="The exact version this one was made from; NULL only for version 1"),
        sa.Column("origin", sa.String(length=32), nullable=False,
                  comment="ASR_ORIGINAL, HUMAN_CORRECTION or LEGACY_UNVERSIONED"),
        sa.Column("text", sa.Text(), nullable=False,
                  comment="Full transcribed text from audio"),
        sa.Column("audio_filename", sa.String(length=255), nullable=True,
                  comment="Original audio filename"),
        sa.Column("duration_seconds", sa.String(length=50), nullable=True,
                  comment="Audio duration in seconds"),
        sa.Column("asr_metadata", sa.JSON(none_as_null=True), nullable=True,
                  comment="ASR execution metadata; only on ASR_ORIGINAL rows"),
        sa.Column("author_label", sa.String(length=255), nullable=True,
                  comment="Free-text label of whoever made a correction; not an identity"),
        sa.Column("identity_assurance", sa.String(length=32), nullable=True,
                  comment="UNAUTHENTICATED for human corrections; NULL otherwise"),
        sa.Column("correction_reason", sa.Text(), nullable=True,
                  comment="Optional reason given for a correction"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["parent_version_id"], ["transcripts.id"],
            name="fk_transcripts_parent_version_id", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("case_id", "version_number",
                            name="uq_transcripts_case_id_version_number"),
        sa.CheckConstraint("version_number >= 1",
                           name="ck_transcripts_version_number_positive"),
        sa.CheckConstraint(
            "origin IN ('ASR_ORIGINAL', 'HUMAN_CORRECTION', 'LEGACY_UNVERSIONED')",
            name="ck_transcripts_origin_valid"),
        sa.CheckConstraint(
            "origin <> 'HUMAN_CORRECTION' OR parent_version_id IS NOT NULL",
            name="ck_transcripts_correction_has_parent"),
        sa.CheckConstraint(
            "(version_number = 1) = (parent_version_id IS NULL)",
            name="ck_transcripts_only_first_version_has_no_parent"),
        sa.CheckConstraint(
            "(origin = 'HUMAN_CORRECTION') = (version_number > 1)",
            name="ck_transcripts_later_versions_are_corrections"),
        sa.CheckConstraint(
            "parent_version_id IS NULL OR parent_version_id <> id",
            name="ck_transcripts_not_its_own_parent"),
        sa.CheckConstraint(
            "identity_assurance IS NULL OR identity_assurance IN ('UNAUTHENTICATED')",
            name="ck_transcripts_identity_assurance_valid"),
        sa.CheckConstraint(
            "(origin = 'HUMAN_CORRECTION') = (identity_assurance IS NOT NULL)",
            name="ck_transcripts_identity_assurance_on_corrections_only"),
        sa.CheckConstraint(
            "origin = 'HUMAN_CORRECTION' OR (author_label IS NULL AND correction_reason IS NULL)",
            name="ck_transcripts_author_fields_on_corrections_only"),
        sa.CheckConstraint(
            "asr_metadata IS NULL OR origin = 'ASR_ORIGINAL'",
            name="ck_transcripts_asr_metadata_on_asr_original_only"),
    )


def _create_baseline_shaped_table(name: str) -> None:
    """The ``transcripts`` table exactly as 0001_baseline defines it."""
    op.create_table(
        name,
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False,
                  comment="Full transcribed text from audio"),
        sa.Column("audio_filename", sa.String(length=255), nullable=True,
                  comment="Original audio filename"),
        sa.Column("duration_seconds", sa.String(length=50), nullable=True,
                  comment="Audio duration in seconds"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    rows_before = _scalar("SELECT COUNT(*) FROM transcripts")
    cases_with_several = _scalar(
        "SELECT COUNT(*) FROM (SELECT case_id FROM transcripts "
        "GROUP BY case_id HAVING COUNT(*) > 1)"
    )
    if cases_with_several:
        # Every existing row becomes version 1, so a case with two rows would
        # collide on (case_id, version_number). The baseline's unique index
        # makes this impossible; it is checked rather than assumed.
        raise RuntimeError(
            f"{cases_with_several} case(s) have more than one transcript row. "
            "This is not a baseline database; nothing was changed."
        )

    # 2. New table with the final columns and constraints.
    _create_versioned_table(NEW_TABLE)

    # 3. Copy + backfill in one statement. The new columns get constants:
    #    version 1, LEGACY_UNVERSIONED, and NULL for everything unknown.
    op.execute(
        f"""
        INSERT INTO {NEW_TABLE} (
            id, case_id, version_number, parent_version_id, origin,
            text, audio_filename, duration_seconds,
            asr_metadata, author_label, identity_assurance, correction_reason,
            created_at
        )
        SELECT
            id, case_id, 1, NULL, 'LEGACY_UNVERSIONED',
            text, audio_filename, duration_seconds,
            NULL, NULL, NULL, NULL,
            created_at
        FROM transcripts
        """
    )

    # 4. Prove the copy is complete and exact before the old table is dropped.
    copied = _scalar(f"SELECT COUNT(*) FROM {NEW_TABLE}")
    identical = _scalar(
        f"""
        SELECT COUNT(*) FROM transcripts AS old
        JOIN {NEW_TABLE} AS new ON new.id = old.id
        WHERE new.case_id = old.case_id
          AND new.text = old.text
          AND new.audio_filename IS old.audio_filename
          AND new.duration_seconds IS old.duration_seconds
          AND new.created_at = old.created_at
        """
    )
    if copied != rows_before or identical != rows_before:
        raise RuntimeError(
            "Transcript rows were not copied exactly "
            f"(before={rows_before}, copied={copied}, identical={identical}). "
            "The migration was rolled back."
        )

    # 5. Swap the tables and build the indexes.
    op.drop_table("transcripts")  # also drops ix_transcripts_id / ix_transcripts_case_id
    op.rename_table(NEW_TABLE, "transcripts")
    op.create_index("ix_transcripts_id", "transcripts", ["id"], unique=False)
    op.create_index("ix_transcripts_case_id", "transcripts", ["case_id"], unique=False)
    op.create_index("ix_transcripts_parent_version_id", "transcripts",
                    ["parent_version_id"], unique=False)

    # 6. Post-checks on the final table.
    _stop_on_foreign_key_violations("after")
    rows_after = _scalar("SELECT COUNT(*) FROM transcripts")
    not_legacy = _scalar(
        "SELECT COUNT(*) FROM transcripts WHERE NOT ("
        "origin = 'LEGACY_UNVERSIONED' AND version_number = 1 "
        "AND parent_version_id IS NULL AND asr_metadata IS NULL "
        "AND author_label IS NULL AND identity_assurance IS NULL "
        "AND correction_reason IS NULL)"
    )
    if rows_after != rows_before or not_legacy:
        raise RuntimeError(
            "Post-migration check failed "
            f"(before={rows_before}, after={rows_after}, not_legacy={not_legacy}). "
            "The migration was rolled back."
        )

    # 7. Triggers LAST: every backfill, rebuild and check above is complete.
    #    Nothing in this migration modifies transcripts after this point.
    _create_triggers()


def _create_triggers() -> None:
    op.execute(TRIGGER_NO_UPDATE)
    op.execute(TRIGGER_NO_REPLACE)
    op.execute(TRIGGER_PARENT_IS_PREVIOUS_VERSION)


def downgrade() -> None:
    """
    Back to the baseline shape. Allowed only when it loses nothing: every
    transcript must be a version-1 LEGACY_UNVERSIONED row (or the table is
    empty). Otherwise restore from a backup instead.
    """
    _require_sqlite()

    would_be_lost = _scalar(
        "SELECT COUNT(*) FROM transcripts "
        "WHERE origin <> 'LEGACY_UNVERSIONED' OR version_number <> 1"
    )
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} transcript version(s) carry "
            "versioning information that the baseline schema cannot hold. "
            "Nothing was changed."
        )
    _stop_on_foreign_key_violations("before")
    rows_before = _scalar("SELECT COUNT(*) FROM transcripts")

    op.execute("DROP TRIGGER transcripts_reject_update")
    op.execute("DROP TRIGGER transcripts_reject_replace")
    op.execute("DROP TRIGGER transcripts_parent_is_previous_version")

    _create_baseline_shaped_table(OLD_SHAPE_TABLE)
    op.execute(
        f"""
        INSERT INTO {OLD_SHAPE_TABLE}
            (id, case_id, text, audio_filename, duration_seconds, created_at)
        SELECT id, case_id, text, audio_filename, duration_seconds, created_at
        FROM transcripts
        """
    )
    if _scalar(f"SELECT COUNT(*) FROM {OLD_SHAPE_TABLE}") != rows_before:
        raise RuntimeError("Transcript rows were not copied exactly; rolled back.")

    op.drop_table("transcripts")
    op.rename_table(OLD_SHAPE_TABLE, "transcripts")
    op.create_index("ix_transcripts_case_id", "transcripts", ["case_id"], unique=True)
    op.create_index("ix_transcripts_id", "transcripts", ["id"], unique=False)
    _stop_on_foreign_key_violations("after")
