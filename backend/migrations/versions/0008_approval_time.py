"""Approval time: ``fir_drafts.approved_at``.

Revision ID: 0008_approval_time
Revises: 0007_rejection_reason
Create Date: 2026-11-20

What changes:

- ``fir_drafts`` gains one nullable column, ``approved_at``: the server time
  (naive UTC, the storage convention of ``core/timeutils.py``) at which the
  draft was approved. Until now no approval time was stored; ``updated_at``
  changes on other writes and, before approved cases were locked, could
  change after approval, so it is not an approval time.

Existing rows: every draft keeps its id and values, and ``approved_at`` is
NULL, including drafts that are already APPROVED. Nothing is inferred:
``updated_at``, ``created_at`` and ``officer_notes`` are not copied, because
none of them records when the draft was approved.

SQLite handling: the column is added with a plain ``ALTER TABLE ... ADD
COLUMN``. ``fir_drafts`` is not rebuilt, so its composite foreign key to
``transcripts``, its indexes, and every other table and trigger are not
touched. Foreign keys, the triggers and row counts are checked before and
after. The whole migration runs in one transaction (migrations/env.py); a
failure leaves the database as it was.

Downgrade drops the column again with ``ALTER TABLE ... DROP COLUMN``
(SQLite 3.35 or later). It refuses, changing nothing, while any draft holds
an approval time, and it refuses on an older SQLite rather than rebuilding
the table.

This migration is implemented for SQLite only. On any other database it
stops before changing anything.

This revision does not import the models.
"""

import sqlite3

from alembic import op
import sqlalchemy as sa

revision = "0008_approval_time"
down_revision = "0007_rejection_reason"
branch_labels = None
depends_on = None

# Created by 0002_transcript_versions and 0005_case_people. This revision
# must leave them alone.
TRIGGERS = (
    "case_people_reject_provenance_update",
    "transcripts_parent_is_previous_version",
    "transcripts_reject_replace",
    "transcripts_reject_update",
)

APP_TABLES = ("cases", "transcripts", "entities", "fir_drafts", "case_people", "case_person_roles")

# SQLite added ALTER TABLE ... DROP COLUMN in 3.35.0.
DROP_COLUMN_MIN_SQLITE = (3, 35, 0)

COLUMN = "approved_at"


def _approved_at_column() -> sa.Column:
    """Nullable, no default."""
    return sa.Column(COLUMN, sa.DateTime(), nullable=True,
                     comment="Server time (UTC) the draft was approved; NULL = not recorded")


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0008_approval_time is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the approval time migration found "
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
            f"The expected triggers are not all present {when} the approval "
            "time migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in APP_TABLES)


def _drafts_holding_an_approval_time() -> int:
    return _scalar(f"SELECT COUNT(*) FROM fir_drafts WHERE {COLUMN} IS NOT NULL")


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before")
    counts_before = _row_counts()

    # 2. Plain ADD COLUMN: no table rebuild, no batch mode, no reflection.
    op.add_column("fir_drafts", _approved_at_column())

    # 3. Post-checks.
    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after")
    invented = _drafts_holding_an_approval_time()
    if _row_counts() != counts_before or invented:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, "
            f"drafts holding an approval time={invented}). The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0007 schema. Allowed only when it loses nothing: no draft may
    hold an approval time. Otherwise restore from a backup.
    """
    _require_sqlite()

    would_be_lost = _drafts_holding_an_approval_time()
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} draft(s) hold an approval time, "
            "which the earlier schema cannot hold. Nothing was changed."
        )

    if sqlite3.sqlite_version_info < DROP_COLUMN_MIN_SQLITE:
        raise RuntimeError(
            "Refusing to downgrade: this SQLite version cannot drop columns, and "
            "the fir_drafts table is not rebuilt to remove them. Nothing was changed. "
            "Restore from a backup instead."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before")
    counts_before = _row_counts()

    op.drop_column("fir_drafts", COLUMN)

    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). "
            "The downgrade was rolled back."
        )
