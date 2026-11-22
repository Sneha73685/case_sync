"""Processing status of a case: four nullable columns on ``cases``.

Revision ID: 0010_processing_status
Revises: 0009_officer_auth
Create Date: 2026-11-22

What changes (C6, background processing; task 1 of 8: the stored state only):

- ``cases`` gains four nullable columns:
  - ``processing_status``: where the processing of the case's recording
    stands: ``queued``, ``transcribing``, ``extracting``, ``ready`` or
    ``failed``. A column CHECK (``ck_cases_processing_status_valid``)
    refuses any other non-NULL value. NULL means "not recorded": no
    recording was submitted through the processing pipeline.
  - ``processing_error_code``: a short machine-readable code for the
    latest failure (the codes are defined by the pipeline, not here).
  - ``processing_updated_at``: server time (naive UTC, the storage
    convention of ``core/timeutils.py``) of the latest status change.
  - ``processing_attempts``: how many times processing was started.
- This status is separate from ``cases.status``, the review workflow
  state (DRAFT, REVIEWED, APPROVED, REJECTED), which is not touched.

Existing rows: every case keeps its id and values, and all four columns are
NULL, including cases that already have a transcript or entities. Nothing
is inferred: whether and how an existing case's recording was processed
was never stored.

SQLite handling: the columns are added with plain ``ALTER TABLE ... ADD
COLUMN``. ``processing_status`` is added with an explicit statement so that
its named column CHECK is part of the column definition (Alembic's
``add_column`` does not render column constraints); the statement is
identical to what ``create_all()`` writes for the model's column. ``cases``
is not rebuilt, so its indexes, every other table and every trigger are not
touched. Foreign keys, the triggers and row counts are checked before and
after. The whole migration runs in one transaction (migrations/env.py); a
failure leaves the database as it was.

Downgrade drops the four columns again with ``ALTER TABLE ... DROP COLUMN``
(SQLite 3.35 or later). It refuses, changing nothing, while any case holds
a value in any of the four columns, and it refuses on an older SQLite
rather than rebuilding the table.

This migration is implemented for SQLite only. On any other database it
stops before changing anything.

This revision does not import the models.
"""

import sqlite3

from alembic import op
import sqlalchemy as sa

revision = "0010_processing_status"
down_revision = "0009_officer_auth"
branch_labels = None
depends_on = None

# Created by 0002_transcript_versions, 0005_case_people and
# 0009_officer_auth. This revision must leave them alone.
TRIGGERS = (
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

PROCESSING_STATUSES = ("queued", "transcribing", "extracting", "ready", "failed")
STATUS_CHECK = "ck_cases_processing_status_valid"

# Identical to the column create_all() writes for models.Case.processing_status
# (a test compares the two schemas).
STATUS_COLUMN_DDL = (
    "processing_status VARCHAR(16) CONSTRAINT " + STATUS_CHECK + " CHECK "
    "(processing_status IN (" + ", ".join(f"'{s}'" for s in PROCESSING_STATUSES) + "))"
)

COLUMNS = (
    "processing_status", "processing_error_code", "processing_updated_at", "processing_attempts",
)


def _other_columns() -> tuple:
    """The three columns without a constraint: Alembic's add_column suffices."""
    return (
        sa.Column("processing_error_code", sa.String(length=64), nullable=True,
                  comment="Code of the latest processing failure; NULL = none recorded"),
        sa.Column("processing_updated_at", sa.DateTime(), nullable=True,
                  comment="Server time (UTC) of the latest processing status change"),
        sa.Column("processing_attempts", sa.Integer(), nullable=True,
                  comment="Number of times processing was started; NULL = not recorded"),
    )


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0010_processing_status is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the processing status migration found "
            f"{count} violation(s). Nothing is repaired or deleted automatically; "
            "the migration was rolled back."
        )


def _triggers() -> tuple:
    rows = op.get_bind().execute(sa.text(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' ORDER BY name"
    ))
    return tuple(row[0] for row in rows)


def _stop_unless_triggers_present(when: str) -> None:
    if _triggers() != TRIGGERS:
        raise RuntimeError(
            f"The expected triggers are not all present {when} the processing "
            "status migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in APP_TABLES)


def _cases_holding_processing_data() -> int:
    condition = " OR ".join(f"{column} IS NOT NULL" for column in COLUMNS)
    return _scalar(f"SELECT COUNT(*) FROM cases WHERE {condition}")


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before")
    counts_before = _row_counts()

    # 2. Plain ADD COLUMN: no table rebuild, no batch mode, no reflection.
    op.execute(sa.text(f"ALTER TABLE cases ADD COLUMN {STATUS_COLUMN_DDL}"))
    for column in _other_columns():
        op.add_column("cases", column)

    # 3. Post-checks.
    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after")
    invented = _cases_holding_processing_data()
    if _row_counts() != counts_before or invented:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, "
            f"cases holding processing data={invented}). The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0009 schema. Allowed only when it loses nothing: no case may
    hold a value in any of the four columns. Otherwise restore from a backup.
    """
    _require_sqlite()

    would_be_lost = _cases_holding_processing_data()
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} case(s) hold processing data, "
            "which the earlier schema cannot hold. Nothing was changed."
        )

    if sqlite3.sqlite_version_info < DROP_COLUMN_MIN_SQLITE:
        raise RuntimeError(
            "Refusing to downgrade: this SQLite version cannot drop columns, and "
            "the cases table is not rebuilt to remove them. Nothing was changed. "
            "Restore from a backup instead."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before")
    counts_before = _row_counts()

    for column in reversed(COLUMNS):
        op.drop_column("cases", column)

    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). "
            "The downgrade was rolled back."
        )
