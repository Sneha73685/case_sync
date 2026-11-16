"""Transcript provenance for extracted entities and FIR drafts.

Revision ID: 0003_transcript_provenance
Revises: 0002_transcript_versions
Create Date: 2026-11-16

The revision ID is shorter than the file name on purpose: Alembic stores it
in ``alembic_version.version_num``, which is VARCHAR(32).

What changes:

- ``entities`` gains ``source_transcript_id`` (the transcript version the
  stored extraction read) and ``extracted_at`` (UTC time the extraction
  finished and its result was prepared for storage; not the commit time).
  A CHECK keeps the two NULL together or set together.
- ``fir_drafts`` gains ``source_transcript_id`` (the transcript version
  consumed when the draft was generated).
- Both tables get a composite foreign key
  ``(case_id, source_transcript_id) -> transcripts (case_id, id)`` with
  ON DELETE RESTRICT, so a source version must belong to the same case and
  cannot be deleted on its own while it is referred to.
- ``transcripts`` gets the unique index ``uq_transcripts_case_id_id`` on
  ``(case_id, id)``: the parent key those foreign keys need. Nothing else
  about ``transcripts`` changes: the table is not rebuilt, no row is
  touched, and its three triggers stay in place (checked before and after).

Existing rows: every entity and draft row is copied unchanged and its new
columns are NULL. No provenance is invented: what an existing row was
derived from is not known.

SQLite handling: SQLite cannot add a table-level foreign key or CHECK in
place, so ``entities`` and ``fir_drafts`` are rebuilt by the procedure
SQLite documents (create new table, copy rows, drop old, rename), written
out explicitly as in ``0002_transcript_versions`` because Alembic's batch
mode would reflect the declared type ``UUID`` as NUMERIC. The whole
migration runs in one transaction with foreign-key enforcement off
(migrations/env.py); integrity is checked before and after, and a failure
leaves the database as it was.

This migration is implemented for SQLite only. On any other database it
stops before changing anything.

This revision does not import the models.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_transcript_provenance"
down_revision = "0002_transcript_versions"
branch_labels = None
depends_on = None

PARENT_KEY_INDEX = "uq_transcripts_case_id_id"
ENTITY_SOURCE_FK = "fk_entities_source_transcript"
ENTITY_PROVENANCE_CHECK = "ck_entities_provenance_complete"
DRAFT_SOURCE_FK = "fk_fir_drafts_source_transcript"

# Created by 0002_transcript_versions. This revision must leave them alone.
TRANSCRIPT_TRIGGERS = (
    "transcripts_parent_is_previous_version",
    "transcripts_reject_replace",
    "transcripts_reject_update",
)

# Columns that exist before this revision, in table order. Copied unchanged
# by the upgrade and again by the downgrade.
ENTITY_COLUMNS = (
    "id", "case_id", "person_names", "locations", "dates", "incident",
    "raw_entities", "created_at", "updated_at",
)
DRAFT_COLUMNS = (
    "id", "case_id", "content", "status", "officer_notes", "reviewed_by",
    "approved_by", "created_at", "updated_at",
)


def _uuid():
    return postgresql.UUID(as_uuid=True)


def _case_status_enum():
    return sa.Enum("DRAFT", "REVIEWED", "APPROVED", "REJECTED", name="casestatusenum")


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0003_transcript_provenance is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the provenance migration found {count} "
            "violation(s). Nothing is repaired or deleted automatically; the "
            "migration was rolled back."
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
            f"The transcript triggers are not all present {when} the provenance "
            "migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(
        _scalar(f"SELECT COUNT(*) FROM {table}")
        for table in ("transcripts", "entities", "fir_drafts")
    )


def _entity_columns(with_provenance: bool) -> list:
    columns = [
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("person_names", sa.JSON(), nullable=False,
                  comment="List of extracted person names"),
        sa.Column("locations", sa.JSON(), nullable=False,
                  comment="List of extracted locations/places"),
        sa.Column("dates", sa.JSON(), nullable=False,
                  comment="List of extracted dates/times"),
        sa.Column("incident", sa.Text(), nullable=True,
                  comment="Extracted incident description/summary"),
        sa.Column("raw_entities", sa.JSON(), nullable=True,
                  comment="Raw NER output for debugging"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    ]
    if with_provenance:
        columns += [
            sa.Column("source_transcript_id", _uuid(), nullable=True,
                      comment="Transcript version the stored extraction read; NULL = unknown"),
            sa.Column("extracted_at", sa.DateTime(), nullable=True,
                      comment="UTC time the extraction finished and its result was prepared "
                              "for storage (not the commit time); NULL = unknown"),
        ]
    return columns


def _draft_columns(with_provenance: bool) -> list:
    columns = [
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False,
                  comment="Full FIR draft content"),
        sa.Column("status", _case_status_enum(), nullable=False,
                  comment="FIR draft status (mirrors case status)"),
        sa.Column("officer_notes", sa.Text(), nullable=True,
                  comment="Officer review notes/comments"),
        sa.Column("reviewed_by", sa.String(length=255), nullable=True,
                  comment="Name/ID of reviewing officer"),
        sa.Column("approved_by", sa.String(length=255), nullable=True,
                  comment="Name/ID of approving officer"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    ]
    if with_provenance:
        columns.append(
            sa.Column("source_transcript_id", _uuid(), nullable=True,
                      comment="Transcript version consumed when the draft was generated; "
                              "NULL = unknown"))
    return columns


def _source_transcript_fk(name: str):
    return sa.ForeignKeyConstraint(
        ["case_id", "source_transcript_id"], ["transcripts.case_id", "transcripts.id"],
        name=name, ondelete="RESTRICT",
    )


def _create_entities(name: str, with_provenance: bool) -> None:
    constraints = [sa.PrimaryKeyConstraint("id")]
    if with_provenance:
        constraints += [
            _source_transcript_fk(ENTITY_SOURCE_FK),
            sa.CheckConstraint(
                "(source_transcript_id IS NULL) = (extracted_at IS NULL)",
                name=ENTITY_PROVENANCE_CHECK),
        ]
    constraints.append(sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"))
    op.create_table(name, *_entity_columns(with_provenance), *constraints)


def _create_fir_drafts(name: str, with_provenance: bool) -> None:
    constraints = [sa.PrimaryKeyConstraint("id")]
    if with_provenance:
        constraints.append(_source_transcript_fk(DRAFT_SOURCE_FK))
    constraints.append(sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"))
    op.create_table(name, *_draft_columns(with_provenance), *constraints)


def _rebuild(table: str, create, columns: tuple, with_provenance: bool) -> None:
    """
    Replace ``table`` by a table of the new shape holding the same rows.

    Only ``columns`` (the columns both shapes have) are copied; a column the
    new shape adds is left NULL. The copy is proved complete and exact
    before the old table is dropped.
    """
    replacement = f"{table}_m14_rebuild"
    rows_before = _scalar(f"SELECT COUNT(*) FROM {table}")

    create(replacement, with_provenance)
    column_list = ", ".join(columns)
    op.execute(
        f"INSERT INTO {replacement} ({column_list}) SELECT {column_list} FROM {table}"
    )

    copied = _scalar(f"SELECT COUNT(*) FROM {replacement}")
    same_values = " AND ".join(f"new.{column} IS old.{column}" for column in columns)
    identical = _scalar(
        f"SELECT COUNT(*) FROM {table} AS old "
        f"JOIN {replacement} AS new ON new.id = old.id WHERE {same_values}"
    )
    if copied != rows_before or identical != rows_before:
        raise RuntimeError(
            f"Rows of {table} were not copied exactly "
            f"(before={rows_before}, copied={copied}, identical={identical}). "
            "The migration was rolled back."
        )

    op.drop_table(table)  # also drops the table's indexes
    op.rename_table(replacement, table)
    op.create_index(f"ix_{table}_case_id", table, ["case_id"], unique=True)
    op.create_index(f"ix_{table}_id", table, ["id"], unique=False)


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_transcript_triggers_present("before")
    counts_before = _row_counts()

    # 2. Parent key for the composite foreign keys. Creating an index does
    #    not rebuild transcripts, changes no row and fires no trigger.
    op.create_index(PARENT_KEY_INDEX, "transcripts", ["case_id", "id"], unique=True)

    # 3. Rebuild the two tables with their provenance columns (all NULL).
    _rebuild("entities", _create_entities, ENTITY_COLUMNS, with_provenance=True)
    _rebuild("fir_drafts", _create_fir_drafts, DRAFT_COLUMNS, with_provenance=True)

    # 4. Post-checks on the final schema.
    _stop_on_foreign_key_violations("after")
    _stop_unless_transcript_triggers_present("after")
    invented = _scalar(
        "SELECT (SELECT COUNT(*) FROM entities "
        "        WHERE source_transcript_id IS NOT NULL OR extracted_at IS NOT NULL) "
        "     + (SELECT COUNT(*) FROM fir_drafts WHERE source_transcript_id IS NOT NULL)"
    )
    if _row_counts() != counts_before or invented:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, "
            f"rows with provenance={invented}). The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0002 schema. Allowed only when it loses nothing: no entity
    or draft row may carry provenance. Otherwise restore from a backup.
    """
    _require_sqlite()

    would_be_lost = _scalar(
        "SELECT (SELECT COUNT(*) FROM entities "
        "        WHERE source_transcript_id IS NOT NULL OR extracted_at IS NOT NULL) "
        "     + (SELECT COUNT(*) FROM fir_drafts WHERE source_transcript_id IS NOT NULL)"
    )
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} entity or draft row(s) carry "
            "transcript provenance that the earlier schema cannot hold. "
            "Nothing was changed."
        )
    _stop_on_foreign_key_violations("before")
    _stop_unless_transcript_triggers_present("before")
    counts_before = _row_counts()

    _rebuild("entities", _create_entities, ENTITY_COLUMNS, with_provenance=False)
    _rebuild("fir_drafts", _create_fir_drafts, DRAFT_COLUMNS, with_provenance=False)
    op.drop_index(PARENT_KEY_INDEX, table_name="transcripts")

    _stop_on_foreign_key_violations("after")
    _stop_unless_transcript_triggers_present("after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). "
            "The downgrade was rolled back."
        )
