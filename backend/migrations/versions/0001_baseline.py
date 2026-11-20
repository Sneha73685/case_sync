"""Baseline: the four-table schema as it existed before migrations were introduced.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-11-15

This revision is FROZEN. It reproduces exactly what
``Base.metadata.create_all()`` produced from ``models/models.py`` at the time
Alembic was adopted: tables ``cases``, ``transcripts``, ``entities`` and
``fir_drafts``. It deliberately does not import the models, so that later
model changes cannot alter it. Schema changes go into new revisions.

Notes for reviewers:
- Enums are stored as the member NAMES (``ENGLISH``/``HINDI``,
  ``DRAFT``/...), as SQLAlchemy does for ``Enum(<python enum>)``. On SQLite
  they are VARCHAR(7) / VARCHAR(8) with no CHECK constraint; on PostgreSQL
  they are the native types ``languageenum`` and ``casestatusenum``.
- Every ``case_id`` has ``ON DELETE CASCADE`` and a UNIQUE index, as today.
- No transcript-versioning column, no trigger, no change in behaviour.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None

TABLES = ("fir_drafts", "entities", "transcripts", "cases")  # children first


def _uuid():
    return postgresql.UUID(as_uuid=True)


def _language_enum():
    return sa.Enum("HINDI", "ENGLISH", name="languageenum")


def _case_status_enum():
    return sa.Enum("DRAFT", "REVIEWED", "APPROVED", "REJECTED", name="casestatusenum")


def upgrade() -> None:
    op.create_table(
        "cases",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("language", _language_enum(), nullable=False,
                  comment="Detected language of the audio (hi/en)"),
        sa.Column("status", _case_status_enum(), nullable=False,
                  comment="Current case status in the review workflow"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_cases_id", "cases", ["id"], unique=False)

    op.create_table(
        "transcripts",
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
    op.create_index("ix_transcripts_case_id", "transcripts", ["case_id"], unique=True)
    op.create_index("ix_transcripts_id", "transcripts", ["id"], unique=False)

    op.create_table(
        "entities",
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
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_entities_case_id", "entities", ["case_id"], unique=True)
    op.create_index("ix_entities_id", "entities", ["id"], unique=False)

    op.create_table(
        "fir_drafts",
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
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_fir_drafts_case_id", "fir_drafts", ["case_id"], unique=True)
    op.create_index("ix_fir_drafts_id", "fir_drafts", ["id"], unique=False)


def downgrade() -> None:
    """
    Remove the baseline tables. Dropping them would destroy every case, so
    this refuses unless all four tables are empty. Nothing is dropped when it
    refuses.
    """
    bind = op.get_bind()
    for table in TABLES:
        if bind.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first() is not None:
            raise RuntimeError(
                f"Refusing to downgrade below the baseline: table '{table}' "
                "contains data. Restore from a backup instead."
            )

    for table in TABLES:
        op.drop_table(table)  # also drops the table's indexes

    # Native enum types exist on PostgreSQL only; no-ops elsewhere.
    _case_status_enum().drop(bind, checkfirst=True)
    _language_enum().drop(bind, checkfirst=True)
