"""Case registration: registration columns on ``cases``.

Revision ID: 0004_case_registration
Revises: 0003_transcript_provenance
Create Date: 2026-11-16

What changes:

- ``cases`` gains twelve nullable columns holding what an officer enters
  when registering a case without audio: the official FIR number (entered,
  never generated), police station and district, complainant name, address
  and phone, incident date, time, location and description, a free-text
  registering-officer label, and ``registered_at`` (server time of
  registration).

Existing rows: every case keeps its id and values, and the new columns are
NULL. Nothing is inferred: a case created from an audio upload simply has
no registration data.

SQLite handling: each column is added with a plain ``ALTER TABLE ... ADD
COLUMN``. ``cases`` is not rebuilt, so the foreign keys that refer to it,
its index, and the tables ``transcripts``, ``entities`` and ``fir_drafts``
(with their triggers, composite foreign keys and indexes) are not touched.
The three transcript triggers are checked before and after, as are foreign
keys and row counts. The whole migration runs in one transaction
(migrations/env.py); a failure leaves the database as it was.

Downgrade drops the columns again with ``ALTER TABLE ... DROP COLUMN``
(SQLite 3.35 or later). It refuses, changing nothing, while any case holds
registration data, and it refuses on an older SQLite rather than rebuilding
the table.

This migration is implemented for SQLite only. On any other database it
stops before changing anything.

This revision does not import the models.
"""

import sqlite3

from alembic import op
import sqlalchemy as sa

revision = "0004_case_registration"
down_revision = "0003_transcript_provenance"
branch_labels = None
depends_on = None

# Created by 0002_transcript_versions. This revision must leave them alone.
TRANSCRIPT_TRIGGERS = (
    "transcripts_parent_is_previous_version",
    "transcripts_reject_replace",
    "transcripts_reject_update",
)

APP_TABLES = ("cases", "transcripts", "entities", "fir_drafts")

# SQLite added ALTER TABLE ... DROP COLUMN in 3.35.0.
DROP_COLUMN_MIN_SQLITE = (3, 35, 0)


def _registration_columns() -> list:
    """The added columns, in table order. Every one is nullable, no default."""
    return [
        sa.Column("official_fir_number", sa.String(length=64), nullable=True,
                  comment="Official FIR number entered by an officer; never generated"),
        sa.Column("police_station", sa.String(length=255), nullable=True),
        sa.Column("district", sa.String(length=255), nullable=True),
        sa.Column("complainant_name", sa.String(length=255), nullable=True),
        sa.Column("complainant_address", sa.Text(), nullable=True),
        sa.Column("complainant_phone", sa.String(length=20), nullable=True),
        sa.Column("incident_date", sa.Date(), nullable=True),
        sa.Column("incident_time", sa.Time(), nullable=True),
        sa.Column("incident_location", sa.Text(), nullable=True),
        sa.Column("incident_description", sa.Text(), nullable=True,
                  comment="Officer-entered description; independent of any transcript"),
        sa.Column("registering_officer_label", sa.String(length=255), nullable=True,
                  comment="Free-text label typed at registration; not an identity"),
        sa.Column("registered_at", sa.DateTime(), nullable=True,
                  comment="Server time of registration; NULL for cases created from audio"),
    ]


REGISTRATION_COLUMNS = tuple(column.name for column in _registration_columns())


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0004_case_registration is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the case registration migration found "
            f"{count} violation(s). Nothing is repaired or deleted automatically; "
            "the migration was rolled back."
        )


def _transcript_triggers() -> tuple:
    rows = op.get_bind().execute(sa.text(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'trigger' AND tbl_name = 'transcripts' ORDER BY name"
    ))
    return tuple(row[0] for row in rows)


def _stop_unless_transcript_triggers_present(when: str) -> None:
    if _transcript_triggers() != TRANSCRIPT_TRIGGERS:
        raise RuntimeError(
            f"The transcript triggers are not all present {when} the case "
            "registration migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in APP_TABLES)


def _cases_with_registration_data() -> int:
    condition = " OR ".join(f"{column} IS NOT NULL" for column in REGISTRATION_COLUMNS)
    return _scalar(f"SELECT COUNT(*) FROM cases WHERE {condition}")


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_transcript_triggers_present("before")
    counts_before = _row_counts()

    # 2. Plain ADD COLUMN: no table rebuild, no batch mode, no reflection.
    for column in _registration_columns():
        op.add_column("cases", column)

    # 3. Post-checks.
    _stop_on_foreign_key_violations("after")
    _stop_unless_transcript_triggers_present("after")
    invented = _cases_with_registration_data()
    if _row_counts() != counts_before or invented:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, "
            f"cases with registration data={invented}). The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0003 schema. Allowed only when it loses nothing: no case may
    hold registration data. Otherwise restore from a backup.
    """
    _require_sqlite()

    would_be_lost = _cases_with_registration_data()
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} case(s) hold registration "
            "data that the earlier schema cannot hold. Nothing was changed."
        )

    if sqlite3.sqlite_version_info < DROP_COLUMN_MIN_SQLITE:
        raise RuntimeError(
            "Refusing to downgrade: this SQLite version cannot drop columns, and "
            "the cases table is not rebuilt to remove them. Nothing was changed. "
            "Restore from a backup instead."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_transcript_triggers_present("before")
    counts_before = _row_counts()

    for column in reversed(REGISTRATION_COLUMNS):
        op.drop_column("cases", column)

    _stop_on_foreign_key_violations("after")
    _stop_unless_transcript_triggers_present("after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). "
            "The downgrade was rolled back."
        )
