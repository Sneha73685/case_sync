"""Extractor provenance: ``entities.extractor_version``.

Revision ID: 0013_extractor_version
Revises: 0012_transcript_segments
Create Date: 2026-11-26

What changes (C11.1):

- ``entities`` gains one nullable column, ``extractor_version``: which
  extractor produced the stored extraction (``EXTRACTOR_VERSION`` in
  ``services/extraction/service.py``). It is written only when an
  extraction result is stored (services/entity_store.store_extraction),
  in the same transaction as the result itself.

  ``source_transcript_id`` says which transcript version an extraction
  read, not which extractor read it. The extractor that came before C10
  (services/ner_service.py) did not look for phone numbers or
  self-identified names and did not mask Aadhaar-like numbers, and its
  rows can name the current transcript version. Nothing stored with such a
  row identifies it reliably (an empty extraction looks the same from both
  extractors), so the extractor now records itself.

Existing rows: every entity keeps its id and values, and
``extractor_version`` is NULL. Nothing is inferred: which extractor made an
existing row is not known, so field assembly (services/assemble.py) asks
for a re-extraction instead of reading it.

SQLite handling: the column is added with a plain ``ALTER TABLE ... ADD
COLUMN``. ``entities`` is not rebuilt, so its composite foreign key to
``transcripts``, its CHECK, its indexes, and every other table and trigger
are not touched. Foreign keys, the triggers and row counts are checked
before and after. The whole migration runs in one transaction
(migrations/env.py); a failure leaves the database as it was.

Downgrade drops the column again with ``ALTER TABLE ... DROP COLUMN``
(SQLite 3.35 or later). It refuses, changing nothing, while any entity row
holds an extractor version, and it refuses on an older SQLite rather than
rebuilding the table.

This migration is implemented for SQLite only. On any other database it
stops before changing anything.

This revision does not import the models.
"""

import sqlite3

from alembic import op
import sqlalchemy as sa

revision = "0013_extractor_version"
down_revision = "0012_transcript_segments"
branch_labels = None
depends_on = None

# Present at 0012. This revision must leave them alone.
TRIGGERS = (
    "case_people_reject_provenance_update",
    "cases_consent_officer_reference_insert",
    "cases_consent_officer_reference_update",
    "fir_drafts_officer_reference_insert",
    "fir_drafts_officer_reference_update",
    "officers_reject_delete",
    "transcript_segments_match_version",
    "transcript_segments_reject_delete",
    "transcript_segments_reject_replace",
    "transcript_segments_reject_update",
    "transcripts_parent_is_previous_version",
    "transcripts_reject_delete",
    "transcripts_reject_replace",
    "transcripts_reject_update",
)

APP_TABLES = (
    "cases", "transcripts", "entities", "fir_drafts", "case_people", "case_person_roles",
    "officers", "officer_sessions", "transcript_segments", "transcript_deletion_permits",
)

# SQLite added ALTER TABLE ... DROP COLUMN in 3.35.0.
DROP_COLUMN_MIN_SQLITE = (3, 35, 0)

COLUMN = "extractor_version"


def _extractor_version_column() -> sa.Column:
    """Nullable, no default."""
    return sa.Column(COLUMN, sa.String(32), nullable=True,
                     comment="Extractor that produced the stored extraction; NULL = unknown")


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0013_extractor_version is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the extractor version migration found "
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
            f"The expected triggers are not all present {when} the extractor "
            "version migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in APP_TABLES)


def _entities_holding_a_version() -> int:
    return _scalar(f"SELECT COUNT(*) FROM entities WHERE {COLUMN} IS NOT NULL")


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before")
    counts_before = _row_counts()

    # 2. Plain ADD COLUMN: no table rebuild, no batch mode, no reflection.
    op.add_column("entities", _extractor_version_column())

    # 3. Post-checks. No existing row may be given a version.
    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after")
    invented = _entities_holding_a_version()
    if _row_counts() != counts_before or invented:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, "
            f"entities holding a version={invented}). The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0012 schema. Allowed only when it loses nothing: no entity
    row may hold an extractor version. Otherwise restore from a backup.
    """
    _require_sqlite()

    would_be_lost = _entities_holding_a_version()
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} entity row(s) hold an extractor "
            "version, which the earlier schema cannot hold. Nothing was changed."
        )

    if sqlite3.sqlite_version_info < DROP_COLUMN_MIN_SQLITE:
        raise RuntimeError(
            "Refusing to downgrade: this SQLite version cannot drop columns, and "
            "the entities table is not rebuilt to remove them. Nothing was changed. "
            "Restore from a backup instead."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before")
    counts_before = _row_counts()

    op.drop_column("entities", COLUMN)

    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). "
            "The downgrade was rolled back."
        )
