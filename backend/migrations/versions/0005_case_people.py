"""Case people and officer-assigned roles.

Revision ID: 0005_case_people
Revises: 0004_case_registration
Create Date: 2026-11-18

What changes:

- New table ``case_people``: a person associated with a case, either
  EXTRACTED (created from a stored extraction's person names, recording the
  transcript version that extraction read) or OFFICER_ADDED (typed in by an
  officer). It can carry an officer's explicit confirmation against one
  transcript version (version id, server time, unauthenticated free-text
  label). Both transcript references are composite foreign keys
  ``(case_id, <transcript id>)`` to ``transcripts (case_id, id)`` with
  ``ON DELETE RESTRICT``, the pattern of 0003_transcript_provenance, so a
  reference can only name a version of the same case.
- New table ``case_person_roles``: roles an officer assigned to a person,
  each at most once (UNIQUE (person_id, role)), with a CHECK on the values.
- Trigger ``case_people_reject_provenance_update``: a person's case, origin
  and extraction source, and an extracted person's name, cannot be updated.

Existing tables are not changed in any way and no rows are created: there
is no backfill, and no person is inferred from stored extractions. Foreign
keys, row counts of the existing tables and the three transcript triggers
are checked before and after. The whole migration runs in one transaction
(migrations/env.py); a failure leaves the database as it was.

Downgrade drops the two tables and the trigger. It refuses, changing
nothing, while either table holds any row.

This migration is implemented for SQLite only. On any other database it
stops before changing anything.

This revision does not import the models.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_case_people"
down_revision = "0004_case_registration"
branch_labels = None
depends_on = None

# Created by 0002_transcript_versions. This revision must leave them alone.
TRANSCRIPT_TRIGGERS = (
    "transcripts_parent_is_previous_version",
    "transcripts_reject_replace",
    "transcripts_reject_update",
)

EXISTING_TABLES = ("cases", "transcripts", "entities", "fir_drafts")
PEOPLE_TABLES = ("case_people", "case_person_roles")

EXTRACTED_SOURCE_FK = "fk_case_people_extracted_from_transcript"
CONFIRMED_AGAINST_FK = "fk_case_people_confirmed_against_transcript"
ORIGIN_CHECK = "ck_case_people_origin_valid"
SOURCE_CHECK = "ck_case_people_source_only_when_extracted"
NAME_CHECK = "ck_case_people_name_valid"
CONFIRMATION_CHECK = "ck_case_people_confirmation_complete"
LABEL_CHECK = "ck_case_people_label_only_when_confirmed"
ROLE_UNIQUE = "uq_case_person_roles_person_id_role"
ROLE_CHECK = "ck_case_person_roles_role_valid"

# Identical to models.CASE_PEOPLE_TRIGGER_IMMUTABLE_PROVENANCE (a test
# compares them).
TRIGGER_IMMUTABLE_PROVENANCE = """\
CREATE TRIGGER case_people_reject_provenance_update
BEFORE UPDATE ON case_people
WHEN NEW.case_id IS NOT OLD.case_id
  OR NEW.origin IS NOT OLD.origin
  OR NEW.extracted_from_transcript_id IS NOT OLD.extracted_from_transcript_id
  OR (OLD.origin = 'EXTRACTED' AND NEW.name IS NOT OLD.name)
BEGIN
    SELECT RAISE(ABORT, 'case person origin and extraction source are immutable');
END"""


def _uuid():
    return postgresql.UUID(as_uuid=True)


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0005_case_people is implemented for SQLite only. Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the case people migration found "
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
            "people migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in EXISTING_TABLES)


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_transcript_triggers_present("before")
    counts_before = _row_counts()

    # 2. New tables only. Column and constraint order matches create_all().
    op.create_table(
        "case_people",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False,
                  comment="Display name, trimmed; for EXTRACTED people the extracted name"),
        sa.Column("origin", sa.String(length=16), nullable=False,
                  comment="EXTRACTED or OFFICER_ADDED"),
        sa.Column("extracted_from_transcript_id", _uuid(), nullable=True,
                  comment="Transcript version the extraction read; set only for EXTRACTED"),
        sa.Column("confirmed_against_transcript_id", _uuid(), nullable=True,
                  comment="Transcript version an officer confirmed the person against; "
                          "NULL = unconfirmed"),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True,
                  comment="Server time (UTC) of the confirmation"),
        sa.Column("confirmed_by_label", sa.String(length=255), nullable=True,
                  comment="Free-text label typed at confirmation; unauthenticated, "
                          "not an identity"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["case_id", "extracted_from_transcript_id"],
            ["transcripts.case_id", "transcripts.id"],
            name=EXTRACTED_SOURCE_FK, ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["case_id", "confirmed_against_transcript_id"],
            ["transcripts.case_id", "transcripts.id"],
            name=CONFIRMED_AGAINST_FK, ondelete="RESTRICT"),
        sa.CheckConstraint("origin IN ('EXTRACTED', 'OFFICER_ADDED')", name=ORIGIN_CHECK),
        sa.CheckConstraint(
            "(origin = 'EXTRACTED') = (extracted_from_transcript_id IS NOT NULL)",
            name=SOURCE_CHECK),
        sa.CheckConstraint(
            "length(name) BETWEEN 1 AND 255 AND name = trim(name)", name=NAME_CHECK),
        sa.CheckConstraint(
            "(confirmed_against_transcript_id IS NULL) = (confirmed_at IS NULL)",
            name=CONFIRMATION_CHECK),
        sa.CheckConstraint(
            "confirmed_by_label IS NULL OR (confirmed_at IS NOT NULL "
            "AND length(confirmed_by_label) BETWEEN 1 AND 255)",
            name=LABEL_CHECK),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_case_people_id", "case_people", ["id"], unique=False)
    op.create_index("ix_case_people_case_id", "case_people", ["case_id"], unique=False)

    op.create_table(
        "case_person_roles",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("person_id", _uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False,
                  comment="COMPLAINANT, VICTIM, ACCUSED, SUSPECT, WITNESS or OTHER"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("person_id", "role", name=ROLE_UNIQUE),
        sa.CheckConstraint(
            "role IN ('COMPLAINANT', 'VICTIM', 'ACCUSED', 'SUSPECT', 'WITNESS', 'OTHER')",
            name=ROLE_CHECK),
        sa.ForeignKeyConstraint(["person_id"], ["case_people.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_case_person_roles_id", "case_person_roles", ["id"], unique=False)

    op.execute(TRIGGER_IMMUTABLE_PROVENANCE)

    # 3. Post-checks.
    _stop_on_foreign_key_violations("after")
    _stop_unless_transcript_triggers_present("after")
    created = sum(_scalar(f"SELECT COUNT(*) FROM {table}") for table in PEOPLE_TABLES)
    if _row_counts() != counts_before or created:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, "
            f"people or roles created={created}). The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0004 schema. Allowed only when it loses nothing: both new
    tables must be empty. Otherwise restore from a backup.
    """
    _require_sqlite()

    people = _scalar("SELECT COUNT(*) FROM case_people")
    roles = _scalar("SELECT COUNT(*) FROM case_person_roles")
    if people or roles:
        raise RuntimeError(
            f"Refusing to downgrade: {people} case person row(s) and {roles} role "
            "row(s) exist, which the earlier schema cannot hold. Nothing was changed."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_transcript_triggers_present("before")
    counts_before = _row_counts()

    op.execute("DROP TRIGGER case_people_reject_provenance_update")
    op.drop_index("ix_case_person_roles_id", table_name="case_person_roles")
    op.drop_table("case_person_roles")
    op.drop_index("ix_case_people_case_id", table_name="case_people")
    op.drop_index("ix_case_people_id", table_name="case_people")
    op.drop_table("case_people")

    _stop_on_foreign_key_violations("after")
    _stop_unless_transcript_triggers_present("after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). "
            "The downgrade was rolled back."
        )
