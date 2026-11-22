"""Officer authentication: officers, sessions and authenticated draft attribution.

Revision ID: 0009_officer_auth
Revises: 0008_approval_time
Create Date: 2026-11-22

What changes:

- New table ``officers``: one authorised officer per row. ``badge_id`` is
  unique and stored trimmed and upper case (CHECK), ``password_hash`` is a
  scrypt hash in the self-describing format of ``core/security.py`` (CHECK
  on its prefix), ``is_active`` says whether the officer may sign in, and
  ``failed_login_count`` / ``locked_until`` implement the login lockout.
  Officers are deactivated, never deleted.
- New table ``officer_sessions``: one signed-in browser session per row. Only
  the SHA-256 hash of the session token is stored (``token_hash``, unique),
  never the token. ``officer_id`` references ``officers`` with ``ON DELETE
  RESTRICT``.
- ``fir_drafts`` gains three nullable columns, ``reviewed_by_officer_id``,
  ``approved_by_officer_id`` and ``rejected_by_officer_id``: the
  authenticated officer who performed the review, approval or latest
  rejection. The existing free-text columns (``reviewed_by``,
  ``approved_by``, ``rejected_by``) are not changed.
- Triggers ``fir_drafts_officer_reference_insert`` and
  ``fir_drafts_officer_reference_update``: a non-NULL officer reference in
  ``fir_drafts`` must name an existing officer. They do the work of a
  foreign key, which SQLite cannot add to an existing table without
  rebuilding it.
- Trigger ``officers_reject_delete``: officers are deactivated, never
  deleted, so no reference to an officer can ever dangle.

Existing rows: nothing is created, copied or inferred. Every existing draft
keeps its values and its free-text labels, and the three new columns are
NULL: those labels were never authenticated, and no officer is guessed from
them. No officer is created; the first one is provisioned with
``manage_officers.py``.

SQLite handling: the new tables are created; the draft columns are added
with plain ``ALTER TABLE ... ADD COLUMN`` and guarded by the triggers above.
``fir_drafts`` is not rebuilt, so its composite foreign key to
``transcripts``, its indexes, and every existing table and trigger are not
touched; the immutable ``transcripts`` table in particular is left alone.
Foreign keys, the triggers and the row counts of the existing tables are
checked before and after. The whole migration runs in one transaction
(migrations/env.py); a failure leaves the database as it was.

Downgrade drops the three triggers, the three columns (``ALTER TABLE ...
DROP COLUMN``, SQLite 3.35 or later) and the two tables. It refuses, changing nothing, while any
officer or session exists or any draft holds an authenticated officer
reference, and on an older SQLite rather than rebuilding ``fir_drafts``.

This migration is implemented for SQLite only. On any other database it
stops before changing anything.

This revision does not import the models.
"""

import sqlite3

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0009_officer_auth"
down_revision = "0008_approval_time"
branch_labels = None
depends_on = None

# Created by 0002_transcript_versions and 0005_case_people. This revision
# must leave them alone.
EXISTING_TRIGGERS = (
    "case_people_reject_provenance_update",
    "transcripts_parent_is_previous_version",
    "transcripts_reject_replace",
    "transcripts_reject_update",
)

EXISTING_TABLES = ("cases", "transcripts", "entities", "fir_drafts", "case_people", "case_person_roles")
NEW_TABLES = ("officers", "officer_sessions")

DRAFT_COLUMNS = ("reviewed_by_officer_id", "approved_by_officer_id", "rejected_by_officer_id")
DRAFT_COLUMN_COMMENTS = {
    "reviewed_by_officer_id": "Authenticated officer who reviewed the draft; NULL = none recorded",
    "approved_by_officer_id": "Authenticated officer who approved the draft; NULL = none recorded",
    "rejected_by_officer_id": "Authenticated officer who performed the latest rejection; NULL = none recorded",
}

# SQLite added ALTER TABLE ... DROP COLUMN in 3.35.0.
DROP_COLUMN_MIN_SQLITE = (3, 35, 0)

BADGE_CHECK = "ck_officers_badge_id_valid"
NAME_CHECK = "ck_officers_name_valid"
STATION_CHECK = "ck_officers_police_station_valid"
HASH_CHECK = "ck_officers_password_hash_format"
ACTIVE_CHECK = "ck_officers_is_active_boolean"
FAILED_CHECK = "ck_officers_failed_login_count_valid"
TOKEN_CHECK = "ck_officer_sessions_token_hash_valid"
EXPIRY_CHECK = "ck_officer_sessions_expiry_valid"

# Identical to the models' OFFICER_TRIGGERS (a test compares them).
_REFERENCE_CONDITION = """\
WHEN (NEW.reviewed_by_officer_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM officers WHERE id = NEW.reviewed_by_officer_id))
  OR (NEW.approved_by_officer_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM officers WHERE id = NEW.approved_by_officer_id))
  OR (NEW.rejected_by_officer_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM officers WHERE id = NEW.rejected_by_officer_id))
BEGIN
    SELECT RAISE(ABORT, 'fir draft officer reference must name an existing officer');
END"""

TRIGGER_REFERENCE_INSERT = """\
CREATE TRIGGER fir_drafts_officer_reference_insert
BEFORE INSERT ON fir_drafts
""" + _REFERENCE_CONDITION

TRIGGER_REFERENCE_UPDATE = """\
CREATE TRIGGER fir_drafts_officer_reference_update
BEFORE UPDATE OF reviewed_by_officer_id, approved_by_officer_id, rejected_by_officer_id
ON fir_drafts
""" + _REFERENCE_CONDITION

TRIGGER_NO_DELETE = """\
CREATE TRIGGER officers_reject_delete
BEFORE DELETE ON officers
BEGIN
    SELECT RAISE(ABORT, 'officers are deactivated, never deleted');
END"""

NEW_TRIGGERS = {
    "fir_drafts_officer_reference_insert": TRIGGER_REFERENCE_INSERT,
    "fir_drafts_officer_reference_update": TRIGGER_REFERENCE_UPDATE,
    "officers_reject_delete": TRIGGER_NO_DELETE,
}
ALL_TRIGGERS = tuple(sorted(EXISTING_TRIGGERS + tuple(NEW_TRIGGERS)))


def _uuid():
    return postgresql.UUID(as_uuid=True)


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0009_officer_auth is implemented for SQLite only. Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the officer authentication migration found "
            f"{count} violation(s). Nothing is repaired or deleted automatically; "
            "the migration was rolled back."
        )


def _triggers() -> tuple:
    rows = op.get_bind().execute(sa.text(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' ORDER BY name"
    ))
    return tuple(row[0] for row in rows)


def _stop_unless_triggers_present(when: str, expected: tuple = EXISTING_TRIGGERS) -> None:
    if _triggers() != expected:
        raise RuntimeError(
            f"The expected triggers are not all present {when} the officer "
            "authentication migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in EXISTING_TABLES)


def _authenticated_draft_references() -> int:
    condition = " OR ".join(f"{column} IS NOT NULL" for column in DRAFT_COLUMNS)
    return _scalar(f"SELECT COUNT(*) FROM fir_drafts WHERE {condition}")


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before")
    counts_before = _row_counts()

    # 2. New tables.
    op.create_table(
        "officers",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("badge_id", sa.String(length=32), nullable=False,
                  comment="Unique badge ID, trimmed and upper case"),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("police_station", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False,
                  comment="scrypt$N$r$p$salt$hash (core/security.py); never a password"),
        sa.Column("is_active", sa.Boolean(), nullable=False,
                  comment="Inactive officers cannot sign in; officers are never deleted"),
        sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default="0",
                  comment="Consecutive failed sign-ins since the last success or lockout"),
        sa.Column("locked_until", sa.DateTime(), nullable=True,
                  comment="Server time (UTC) until which sign-in is refused; NULL = not locked"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("badge_id", name="uq_officers_badge_id"),
        sa.CheckConstraint(
            "length(badge_id) BETWEEN 1 AND 32 "
            "AND badge_id = upper(trim(badge_id)) "
            "AND badge_id NOT GLOB '*[^A-Z0-9/._-]*'",
            name=BADGE_CHECK),
        sa.CheckConstraint("length(trim(name)) > 0", name=NAME_CHECK),
        sa.CheckConstraint("length(trim(police_station)) > 0", name=STATION_CHECK),
        sa.CheckConstraint("password_hash LIKE 'scrypt$%'", name=HASH_CHECK),
        sa.CheckConstraint("is_active IN (0, 1)", name=ACTIVE_CHECK),
        sa.CheckConstraint("failed_login_count >= 0", name=FAILED_CHECK),
    )

    op.create_table(
        "officer_sessions",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("officer_id", _uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False,
                  comment="SHA-256 hex of the session token; the token is never stored"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False,
                  comment="Absolute expiry (UTC); the idle limit is applied to last_seen_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["officer_id"], ["officers.id"],
                                name="fk_officer_sessions_officer", ondelete="RESTRICT"),
        sa.UniqueConstraint("token_hash", name="uq_officer_sessions_token_hash"),
        sa.CheckConstraint(
            "length(token_hash) = 64 AND token_hash NOT GLOB '*[^0-9a-f]*'",
            name=TOKEN_CHECK),
        sa.CheckConstraint("expires_at > created_at", name=EXPIRY_CHECK),
    )
    op.create_index("ix_officer_sessions_officer_id", "officer_sessions", ["officer_id"], unique=False)

    # 3. Plain ADD COLUMN on fir_drafts: no table rebuild, no batch mode.
    for column in DRAFT_COLUMNS:
        op.add_column("fir_drafts", sa.Column(
            column, _uuid(), nullable=True, comment=DRAFT_COLUMN_COMMENTS[column]))

    # 4. The triggers that guard the references.
    for ddl in NEW_TRIGGERS.values():
        op.execute(sa.text(ddl))

    # 5. Post-checks.
    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after", ALL_TRIGGERS)
    invented = _authenticated_draft_references()
    officers = _scalar("SELECT COUNT(*) FROM officers")
    if _row_counts() != counts_before or invented or officers:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, "
            f"drafts with an officer reference={invented}, officers={officers}). "
            "The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0008 schema. Allowed only when it loses nothing: no officer,
    no session, and no draft holding an authenticated officer reference.
    Otherwise restore from a backup.
    """
    _require_sqlite()

    officers = _scalar("SELECT COUNT(*) FROM officers")
    sessions = _scalar("SELECT COUNT(*) FROM officer_sessions")
    references = _authenticated_draft_references()
    if officers or sessions or references:
        raise RuntimeError(
            f"Refusing to downgrade: {officers} officer(s), {sessions} session(s) and "
            f"{references} draft(s) with an authenticated officer reference would be lost, "
            "which the earlier schema cannot hold. Nothing was changed."
        )

    if sqlite3.sqlite_version_info < DROP_COLUMN_MIN_SQLITE:
        raise RuntimeError(
            "Refusing to downgrade: this SQLite version cannot drop columns, and "
            "the fir_drafts table is not rebuilt to remove them. Nothing was changed. "
            "Restore from a backup instead."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before", ALL_TRIGGERS)
    counts_before = _row_counts()

    for name in NEW_TRIGGERS:
        op.execute(sa.text(f"DROP TRIGGER {name}"))
    for column in reversed(DRAFT_COLUMNS):
        op.drop_column("fir_drafts", column)
    op.drop_index("ix_officer_sessions_officer_id", table_name="officer_sessions")
    op.drop_table("officer_sessions")
    op.drop_table("officers")

    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). "
            "The downgrade was rolled back."
        )
