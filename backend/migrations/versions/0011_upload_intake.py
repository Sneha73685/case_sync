"""Upload intake: declared language, recording consent and audio facts on ``cases``.

Revision ID: 0011_upload_intake
Revises: 0010_processing_status
Create Date: 2026-11-22

What changes (C7, hardened upload intake; step 2: the stored state only):

- ``cases`` gains five nullable columns:
  - ``declared_language``: the language the officer declares for the
    recording at upload: ``hi``, ``en`` or ``mixed``. A column CHECK
    (``ck_cases_declared_language_valid``) refuses any other non-NULL value.
    It is separate from ``cases.language`` (the detected language that
    selects the FIR template), which is not touched.
  - ``recording_consent_at``: server time (naive UTC, the storage
    convention of ``core/timeutils.py``) at which the officer confirmed the
    complainant's consent to the recording.
  - ``recording_consent_by``: the signed-in officer who confirmed it, set by
    the server from the session. A column CHECK
    (``ck_cases_recording_consent_paired``) requires it and
    ``recording_consent_at`` to be both NULL or both set: consent is never
    recorded without the officer, or the officer without the time.
  - ``audio_sha256``: SHA-256 (64 lower-case hex characters, CHECK
    ``ck_cases_audio_sha256_valid``) of the original upload as accepted.
  - ``audio_duration_seconds``: duration of the original upload measured by
    ffprobe; positive when set (CHECK
    ``ck_cases_audio_duration_positive``). The limit itself (10 minutes) is
    application policy and is not stored in the schema.
- Triggers ``cases_consent_officer_reference_insert`` and
  ``cases_consent_officer_reference_update``: a non-NULL
  ``recording_consent_by`` must name an existing officer. They do the work
  of a foreign key, which SQLite cannot add to an existing table without
  rebuilding it (the same approach as 0009_officer_auth for fir_drafts).
  Officers are never deleted (``officers_reject_delete``), so a reference
  cannot dangle later.

Existing rows: every case keeps its id and values, and all five columns are
NULL. Nothing is inferred: no consent, declared language, hash or duration
was ever recorded for them, and none is invented.

SQLite handling: the columns are added with plain ``ALTER TABLE ... ADD
COLUMN``. The four constrained columns are added with explicit statements
so that their named column CHECKs are part of the column definition
(Alembic's ``add_column`` does not render column constraints); each
statement is identical to what ``create_all()`` writes for the model's
column. ``cases`` is not rebuilt, so its indexes, every other table and
every existing trigger are not touched. Foreign keys, the triggers and row
counts are checked before and after. The whole migration runs in one
transaction (migrations/env.py); a failure leaves the database as it was.

Downgrade drops the two triggers, then the five columns in reverse order
(``ALTER TABLE ... DROP COLUMN``, SQLite 3.35 or later; the pairing CHECK
requires ``recording_consent_by`` to go before ``recording_consent_at``). It
refuses, changing nothing, while any case holds a value in any of the five
columns, and it refuses on an older SQLite rather than rebuilding the table.

This migration is implemented for SQLite only. On any other database it
stops before changing anything.

This revision does not import the models.
"""

import sqlite3

from alembic import op
import sqlalchemy as sa

revision = "0011_upload_intake"
down_revision = "0010_processing_status"
branch_labels = None
depends_on = None

# Present at 0010. This revision must leave them alone.
EXISTING_TRIGGERS = (
    "case_people_reject_provenance_update",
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

# SQLite added ALTER TABLE ... DROP COLUMN in 3.35.0.
DROP_COLUMN_MIN_SQLITE = (3, 35, 0)

DECLARED_LANGUAGES = ("hi", "en", "mixed")

LANGUAGE_CHECK = "ck_cases_declared_language_valid"
CONSENT_CHECK = "ck_cases_recording_consent_paired"
SHA256_CHECK = "ck_cases_audio_sha256_valid"
DURATION_CHECK = "ck_cases_audio_duration_positive"

# The CHECK expressions, identical to the model's (a test compares them).
LANGUAGE_CONDITION = (
    "declared_language IN (" + ", ".join(f"'{v}'" for v in DECLARED_LANGUAGES) + ")"
)
CONSENT_CONDITION = "(recording_consent_by IS NULL) = (recording_consent_at IS NULL)"
SHA256_CONDITION = "length(audio_sha256) = 64 AND audio_sha256 NOT GLOB '*[^0-9a-f]*'"
DURATION_CONDITION = "audio_duration_seconds > 0"

# In column order. Each constrained definition is identical to the column
# create_all() writes for the model (a test compares the two schemas).
COLUMN_DDL = (
    ("declared_language",
     f"declared_language VARCHAR(8) CONSTRAINT {LANGUAGE_CHECK} CHECK ({LANGUAGE_CONDITION})"),
    ("recording_consent_at", None),
    ("recording_consent_by",
     f"recording_consent_by UUID CONSTRAINT {CONSENT_CHECK} CHECK ({CONSENT_CONDITION})"),
    ("audio_sha256",
     f"audio_sha256 VARCHAR(64) CONSTRAINT {SHA256_CHECK} CHECK ({SHA256_CONDITION})"),
    ("audio_duration_seconds",
     f"audio_duration_seconds FLOAT CONSTRAINT {DURATION_CHECK} CHECK ({DURATION_CONDITION})"),
)
COLUMNS = tuple(name for name, _ in COLUMN_DDL)

# Identical to the models' CASE_TRIGGERS (a test compares them).
_CONSENT_REFERENCE_CONDITION = """\
WHEN NEW.recording_consent_by IS NOT NULL
     AND NOT EXISTS (SELECT 1 FROM officers WHERE id = NEW.recording_consent_by)
BEGIN
    SELECT RAISE(ABORT, 'recording consent must name an existing officer');
END"""

TRIGGER_CONSENT_INSERT = """\
CREATE TRIGGER cases_consent_officer_reference_insert
BEFORE INSERT ON cases
""" + _CONSENT_REFERENCE_CONDITION

TRIGGER_CONSENT_UPDATE = """\
CREATE TRIGGER cases_consent_officer_reference_update
BEFORE UPDATE OF recording_consent_by ON cases
""" + _CONSENT_REFERENCE_CONDITION

NEW_TRIGGERS = {
    "cases_consent_officer_reference_insert": TRIGGER_CONSENT_INSERT,
    "cases_consent_officer_reference_update": TRIGGER_CONSENT_UPDATE,
}
ALL_TRIGGERS = tuple(sorted(EXISTING_TRIGGERS + tuple(NEW_TRIGGERS)))


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0011_upload_intake is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the upload intake migration found "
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
            f"The expected triggers are not all present {when} the upload "
            "intake migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in APP_TABLES)


def _cases_holding_intake_data() -> int:
    condition = " OR ".join(f"{column} IS NOT NULL" for column in COLUMNS)
    return _scalar(f"SELECT COUNT(*) FROM cases WHERE {condition}")


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_are(EXISTING_TRIGGERS, "before")
    counts_before = _row_counts()

    # 2. Plain ADD COLUMN, in model order: no table rebuild, no batch mode.
    for name, ddl in COLUMN_DDL:
        if ddl is None:
            op.add_column("cases", sa.Column(
                name, sa.DateTime(), nullable=True,
                comment="Server time (UTC) the officer confirmed recording consent"))
        else:
            op.execute(sa.text(f"ALTER TABLE cases ADD COLUMN {ddl}"))

    # 3. The triggers that guard the officer reference.
    for ddl in NEW_TRIGGERS.values():
        op.execute(sa.text(ddl))

    # 4. Post-checks.
    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_are(ALL_TRIGGERS, "after")
    invented = _cases_holding_intake_data()
    if _row_counts() != counts_before or invented:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, "
            f"cases holding intake data={invented}). The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0010 schema. Allowed only when it loses nothing: no case may
    hold a value in any of the five columns. Otherwise restore from a backup.
    """
    _require_sqlite()

    would_be_lost = _cases_holding_intake_data()
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} case(s) hold upload intake data, "
            "which the earlier schema cannot hold. Nothing was changed."
        )

    if sqlite3.sqlite_version_info < DROP_COLUMN_MIN_SQLITE:
        raise RuntimeError(
            "Refusing to downgrade: this SQLite version cannot drop columns, and "
            "the cases table is not rebuilt to remove them. Nothing was changed. "
            "Restore from a backup instead."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_are(ALL_TRIGGERS, "before")
    counts_before = _row_counts()

    # The triggers name recording_consent_by: they go first. The pairing
    # CHECK on recording_consent_by names recording_consent_at: reverse order.
    for name in NEW_TRIGGERS:
        op.execute(sa.text(f"DROP TRIGGER {name}"))
    for column in reversed(COLUMNS):
        op.drop_column("cases", column)

    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_are(EXISTING_TRIGGERS, "after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). "
            "The downgrade was rolled back."
        )
