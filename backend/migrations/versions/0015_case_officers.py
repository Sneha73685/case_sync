"""Case officers: who may work on a case (``case_officers``).

Revision ID: 0015_case_officers
Revises: 0014_field_review
Create Date: 2026-11-30

What changes (M5, case-level authorisation):

- New table ``case_officers``: one row per officer who may work on a case,
  with ``role`` ``owner`` (at most one per case: the officer who created it,
  until ownership is transferred) or ``assigned`` (added by the owner), the
  officer who made the assignment and the server time. UNIQUE (case_id,
  officer_id); a partial unique index allows one owner per case. Deleted
  with its case (ON DELETE CASCADE); officers are never deleted.
- Index ``ix_case_officers_officer_id`` (the case list of an officer).

No existing table, column or trigger is changed and nothing is backfilled:
which officer is responsible for an existing case is not recorded anywhere
reliably (``registering_officer_label`` is free text, and reviewers are not
owners), so an existing case gets no row. Such a case cannot be opened
through the API until an operator assigns it with ``manage_officers.py
assign-case`` (audited). Its data is not changed.

Downgrade drops the index and the table. It refuses, changing nothing,
while the table holds a row.

This migration is implemented for SQLite only. On any other database it
stops before changing anything. The whole migration runs in one
transaction (migrations/env.py); a failure leaves the database as it was.

This revision does not import the models.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0015_case_officers"
down_revision = "0014_field_review"
branch_labels = None
depends_on = None

TABLE = "case_officers"

# Present at 0014. This revision must leave them alone.
TRIGGERS = (
    "audit_events_reject_delete",
    "audit_events_reject_replace",
    "audit_events_reject_update",
    "case_people_reject_provenance_update",
    "cases_consent_officer_reference_insert",
    "cases_consent_officer_reference_update",
    "field_decisions_evidence_matches_transcript",
    "field_decisions_next_revision",
    "field_decisions_reject_after_approval",
    "field_decisions_reject_delete",
    "field_decisions_reject_replace",
    "field_decisions_reject_update",
    "fir_drafts_officer_reference_insert",
    "fir_drafts_officer_reference_update",
    "fir_snapshots_reject_delete",
    "fir_snapshots_reject_replace",
    "fir_snapshots_reject_update",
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
    "field_decisions", "fir_snapshots", "audit_events",
)


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0015_case_officers is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the case officers migration found "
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
            f"The expected triggers are not all present {when} the case officers "
            "migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in APP_TABLES)


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before")
    counts_before = _row_counts()

    # 2. The new table and its indexes. Identical to models.CaseOfficer.
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("officer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(8), nullable=False),
        sa.Column("assigned_by_officer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("assigned_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_case_officers_case_id",
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["officer_id"], ["officers.id"],
                                name="fk_case_officers_officer_id", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assigned_by_officer_id"], ["officers.id"],
                                name="fk_case_officers_assigned_by_officer_id", ondelete="RESTRICT"),
        sa.UniqueConstraint("case_id", "officer_id", name="uq_case_officers_case_id_officer_id"),
        sa.CheckConstraint("role IN ('owner', 'assigned')", name="ck_case_officers_role_valid"),
    )
    op.create_index("uq_case_officers_one_owner", TABLE, ["case_id"], unique=True,
                    sqlite_where=sa.text("role = 'owner'"))
    op.create_index("ix_case_officers_officer_id", TABLE, ["officer_id"], unique=False)

    # 3. Post-checks. Nothing existing changed; nothing was invented.
    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after")
    new_rows = _scalar(f"SELECT COUNT(*) FROM {TABLE}")
    if _row_counts() != counts_before or new_rows:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, new rows={new_rows}). "
            "The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0014 schema. Allowed only when it loses nothing: no case may
    have an owner or assigned officer. Otherwise restore from a backup.
    """
    _require_sqlite()

    would_be_lost = _scalar(f"SELECT COUNT(*) FROM {TABLE}")
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} case officer row(s) exist, which the "
            "earlier schema cannot hold. Nothing was changed."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_present("before")
    counts_before = _row_counts()

    op.drop_index("ix_case_officers_officer_id", table_name=TABLE)
    op.drop_index("uq_case_officers_one_owner", table_name=TABLE)
    op.drop_table(TABLE)

    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_present("after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). "
            "The downgrade was rolled back."
        )
