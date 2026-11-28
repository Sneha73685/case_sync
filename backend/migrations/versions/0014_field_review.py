"""Field review and approval: field decisions, approved snapshots, audit events.

Revision ID: 0014_field_review
Revises: 0013_extractor_version
Create Date: 2026-11-27

What changes (C12, field-level review and approval):

- New table ``field_decisions``: one officer decision on one IIF-I field,
  append-only. Per case and field the revisions are 1, 2, 3 ... (UNIQUE
  case_id, field_id, revision); the highest is the current decision. Each
  row keeps the field as C11 assembly gave it (``ai_field``) apart from the
  officer's ``value`` and ``evidence``, the transcript version and extractor
  it was decided against, the reason, the phone-owner confirmation (the
  telephone field only), the signed-in officer and the server time.
  CHECKs: the action is one of accept, edit, not_stated, choose, manual,
  reconfirm; a value for accept/edit/choose/manual; none (and no evidence)
  for not_stated; a reason for edit and choose, and for not_stated when
  assembly had a candidate; evidence shaped {start, end, quote}.
- New table ``fir_snapshots``: the approved fields of a case, one per case,
  as canonical JSON text with its SHA-256, the source transcript version,
  extractor and catalogue versions, the approving officer and time.
- New table ``audit_events``: one audited action, append-only. ``case_id``
  and ``decision_id`` have no foreign key, so the history outlives its case.
- Indexes ``ix_field_decisions_case_id``, ``ix_audit_events_case_id`` and
  ``ix_audit_events_occurred_at``.
- Twelve triggers, created last:
  - ``field_decisions_reject_update`` / ``_reject_replace``: append-only;
  - ``field_decisions_next_revision``: a decision is the next revision of
    its field, with no gap;
  - ``field_decisions_reject_after_approval``: no decision once the case
    has a snapshot;
  - ``field_decisions_evidence_matches_transcript``: evidence quotes its
    transcript version exactly (the C11 invariant);
  - ``field_decisions_reject_delete`` and ``fir_snapshots_reject_delete``:
    removed only with their case (the cascade, or the case's deletion
    permit, as ``transcripts_reject_delete``);
  - ``fir_snapshots_reject_update`` / ``_reject_replace``: a snapshot is
    written once;
  - ``audit_events_reject_update`` / ``_reject_delete`` /
    ``_reject_replace``: append-only, whatever happens to the case.

No existing table, column or trigger is changed and nothing is backfilled:
existing cases have no decisions, no snapshot and no audit history.

Downgrade drops the triggers, the indexes and the three tables. It refuses,
changing nothing, while any of the three tables holds a row.

This migration is implemented for SQLite only. On any other database it
stops before changing anything. The whole migration runs in one
transaction (migrations/env.py); a failure leaves the database as it was.

This revision does not import the models.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0014_field_review"
down_revision = "0013_extractor_version"
branch_labels = None
depends_on = None

DECISIONS = "field_decisions"
SNAPSHOTS = "fir_snapshots"
AUDIT = "audit_events"
NEW_TABLES = (DECISIONS, SNAPSHOTS, AUDIT)

# Present at 0013. This revision must leave them alone.
EXISTING_TRIGGERS = (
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

# Identical to the models' FIELD_DECISION_TRIGGERS, FIR_SNAPSHOT_TRIGGERS and
# AUDIT_TRIGGERS; a test keeps the definitions identical.
FIELD_DECISIONS_REJECT_UPDATE = """\
CREATE TRIGGER field_decisions_reject_update
BEFORE UPDATE ON field_decisions
BEGIN
    SELECT RAISE(ABORT, 'field decisions are append-only');
END"""

FIELD_DECISIONS_REJECT_REPLACE = """\
CREATE TRIGGER field_decisions_reject_replace
BEFORE INSERT ON field_decisions
WHEN EXISTS (
    SELECT 1 FROM field_decisions AS existing
    WHERE existing.id = NEW.id
       OR (existing.case_id = NEW.case_id
           AND existing.field_id = NEW.field_id
           AND existing.revision = NEW.revision)
 )
BEGIN
    SELECT RAISE(ABORT, 'field decisions are append-only: an existing decision cannot be replaced');
END"""

FIELD_DECISIONS_NEXT_REVISION = """\
CREATE TRIGGER field_decisions_next_revision
BEFORE INSERT ON field_decisions
WHEN NEW.revision <> 1 + COALESCE((
    SELECT MAX(existing.revision) FROM field_decisions AS existing
    WHERE existing.case_id = NEW.case_id AND existing.field_id = NEW.field_id
 ), 0)
BEGIN
    SELECT RAISE(ABORT, 'a field decision must be the next revision of its field');
END"""

FIELD_DECISIONS_REJECT_AFTER_APPROVAL = """\
CREATE TRIGGER field_decisions_reject_after_approval
BEFORE INSERT ON field_decisions
WHEN EXISTS (
    SELECT 1 FROM fir_snapshots AS snapshot
    WHERE snapshot.case_id = NEW.case_id
 )
BEGIN
    SELECT RAISE(ABORT, 'the case is approved: its field decisions cannot be changed');
END"""

FIELD_DECISIONS_EVIDENCE_MATCHES_TRANSCRIPT = """\
CREATE TRIGGER field_decisions_evidence_matches_transcript
BEFORE INSERT ON field_decisions
WHEN NEW.evidence IS NOT NULL
 AND NOT EXISTS (
    SELECT 1 FROM transcripts AS version
    WHERE version.id = NEW.source_transcript_id
      AND version.case_id = NEW.case_id
      AND json_extract(NEW.evidence, '$.end') <= length(version.text)
      AND substr(version.text,
                 json_extract(NEW.evidence, '$.start') + 1,
                 json_extract(NEW.evidence, '$.end') - json_extract(NEW.evidence, '$.start'))
          = json_extract(NEW.evidence, '$.quote')
 )
BEGIN
    SELECT RAISE(ABORT, 'field decision evidence must be the exact text of its transcript version');
END"""

FIELD_DECISIONS_REJECT_DELETE = """\
CREATE TRIGGER field_decisions_reject_delete
BEFORE DELETE ON field_decisions
WHEN EXISTS (
    SELECT 1 FROM cases AS owner
    WHERE owner.id = OLD.case_id
 )
 AND NOT EXISTS (
    SELECT 1 FROM transcript_deletion_permits AS permit
    WHERE permit.case_id = OLD.case_id
 )
BEGIN
    SELECT RAISE(ABORT, 'field decisions are append-only: a decision cannot be deleted while its case exists');
END"""

FIR_SNAPSHOTS_REJECT_UPDATE = """\
CREATE TRIGGER fir_snapshots_reject_update
BEFORE UPDATE ON fir_snapshots
BEGIN
    SELECT RAISE(ABORT, 'an approved snapshot is immutable');
END"""

FIR_SNAPSHOTS_REJECT_REPLACE = """\
CREATE TRIGGER fir_snapshots_reject_replace
BEFORE INSERT ON fir_snapshots
WHEN EXISTS (
    SELECT 1 FROM fir_snapshots AS existing
    WHERE existing.id = NEW.id OR existing.case_id = NEW.case_id
 )
BEGIN
    SELECT RAISE(ABORT, 'an approved snapshot is immutable: the case already has one');
END"""

FIR_SNAPSHOTS_REJECT_DELETE = """\
CREATE TRIGGER fir_snapshots_reject_delete
BEFORE DELETE ON fir_snapshots
WHEN EXISTS (
    SELECT 1 FROM cases AS owner
    WHERE owner.id = OLD.case_id
 )
 AND NOT EXISTS (
    SELECT 1 FROM transcript_deletion_permits AS permit
    WHERE permit.case_id = OLD.case_id
 )
BEGIN
    SELECT RAISE(ABORT, 'an approved snapshot cannot be deleted while its case exists');
END"""

AUDIT_EVENTS_REJECT_UPDATE = """\
CREATE TRIGGER audit_events_reject_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only');
END"""

AUDIT_EVENTS_REJECT_DELETE = """\
CREATE TRIGGER audit_events_reject_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only');
END"""

AUDIT_EVENTS_REJECT_REPLACE = """\
CREATE TRIGGER audit_events_reject_replace
BEFORE INSERT ON audit_events
WHEN EXISTS (
    SELECT 1 FROM audit_events AS existing
    WHERE existing.id = NEW.id
 )
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only: an existing event cannot be replaced');
END"""

NEW_TRIGGERS = {
    "field_decisions_reject_update": FIELD_DECISIONS_REJECT_UPDATE,
    "field_decisions_reject_replace": FIELD_DECISIONS_REJECT_REPLACE,
    "field_decisions_next_revision": FIELD_DECISIONS_NEXT_REVISION,
    "field_decisions_reject_after_approval": FIELD_DECISIONS_REJECT_AFTER_APPROVAL,
    "field_decisions_evidence_matches_transcript": FIELD_DECISIONS_EVIDENCE_MATCHES_TRANSCRIPT,
    "field_decisions_reject_delete": FIELD_DECISIONS_REJECT_DELETE,
    "fir_snapshots_reject_update": FIR_SNAPSHOTS_REJECT_UPDATE,
    "fir_snapshots_reject_replace": FIR_SNAPSHOTS_REJECT_REPLACE,
    "fir_snapshots_reject_delete": FIR_SNAPSHOTS_REJECT_DELETE,
    "audit_events_reject_update": AUDIT_EVENTS_REJECT_UPDATE,
    "audit_events_reject_delete": AUDIT_EVENTS_REJECT_DELETE,
    "audit_events_reject_replace": AUDIT_EVENTS_REJECT_REPLACE,
}

ALL_TRIGGERS = tuple(sorted(EXISTING_TRIGGERS + tuple(NEW_TRIGGERS)))


def _require_sqlite() -> None:
    if op.get_bind().dialect.name != "sqlite":
        raise RuntimeError(
            "0014_field_review is implemented for SQLite only. "
            "Nothing was changed."
        )


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar()


def _stop_on_foreign_key_violations(when: str) -> None:
    """Only the number of violations is ever used or reported."""
    count = len(op.get_bind().execute(sa.text("PRAGMA foreign_key_check")).fetchall())
    if count:
        raise RuntimeError(
            f"Foreign-key check {when} the field review migration found "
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
            f"The expected triggers are not all present {when} the field review "
            "migration. The migration was rolled back."
        )


def _row_counts() -> tuple:
    return tuple(_scalar(f"SELECT COUNT(*) FROM {table}") for table in APP_TABLES)


def _new_rows() -> int:
    return sum(_scalar(f"SELECT COUNT(*) FROM {table}") for table in NEW_TABLES)


def upgrade() -> None:
    _require_sqlite()

    # 1. Pre-checks. Nothing has been changed yet.
    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_are(EXISTING_TRIGGERS, "before")
    counts_before = _row_counts()

    # 2. The tables and indexes, as create_all() writes them for the models.
    op.create_table(
        DECISIONS,
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("field_id", sa.String(64), nullable=False,
                  comment="IIF-I catalogue field id (services/assemble.py)"),
        sa.Column("revision", sa.Integer(), nullable=False,
                  comment="1, 2, 3 ... per case and field; the highest is current"),
        sa.Column("action", sa.String(16), nullable=False,
                  comment="accept, edit, not_stated, choose, manual or reconfirm"),
        sa.Column("value", sa.JSON(none_as_null=True), nullable=True,
                  comment="The officer's value; NULL for not_stated"),
        sa.Column("evidence", sa.JSON(none_as_null=True), nullable=True,
                  comment="{start, end, quote}: quote = source transcript text[start:end]; NULL = none"),
        sa.Column("source_transcript_id", postgresql.UUID(as_uuid=True), nullable=False,
                  comment="Transcript version the decision was made against"),
        sa.Column("extractor_version", sa.String(32), nullable=False,
                  comment="Extractor of the extraction assembled for the decision"),
        sa.Column("ai_field", sa.JSON(), nullable=False,
                  comment="The field as assembly gave it at decision time (AI candidates and evidence)"),
        sa.Column("reason", sa.Text(), nullable=True,
                  comment="Officer's reason; required for edit and choose"),
        sa.Column("phone_owner_confirmed", sa.Boolean(), nullable=True,
                  comment="Telephone field only: the officer confirmed whose number it is"),
        sa.Column("decided_by_officer_id", postgresql.UUID(as_uuid=True), nullable=False,
                  comment="Signed-in officer who made the decision"),
        sa.Column("decided_at", sa.DateTime(), nullable=False, comment="Server time (UTC)"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id", "field_id", "revision",
                            name="uq_field_decisions_case_id_field_id_revision"),
        sa.ForeignKeyConstraint(["case_id", "source_transcript_id"],
                                ["transcripts.case_id", "transcripts.id"],
                                name="fk_field_decisions_source_transcript", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["decided_by_officer_id"], ["officers.id"],
                                name="fk_field_decisions_officer", ondelete="RESTRICT"),
        sa.CheckConstraint("revision >= 1", name="ck_field_decisions_revision_positive"),
        sa.CheckConstraint("length(field_id) BETWEEN 1 AND 64", name="ck_field_decisions_field_id_valid"),
        sa.CheckConstraint(
            "action IN ('accept', 'edit', 'not_stated', 'choose', 'manual', 'reconfirm')",
            name="ck_field_decisions_action_valid"),
        sa.CheckConstraint(
            "action NOT IN ('accept', 'edit', 'choose', 'manual') OR value IS NOT NULL",
            name="ck_field_decisions_value_present"),
        sa.CheckConstraint(
            "action <> 'not_stated' OR (value IS NULL AND evidence IS NULL)",
            name="ck_field_decisions_not_stated_has_no_value"),
        sa.CheckConstraint(
            "action NOT IN ('edit', 'choose') OR length(trim(COALESCE(reason, ''))) > 0",
            name="ck_field_decisions_reason_required"),
        sa.CheckConstraint(
            "action <> 'not_stated' OR json_array_length(ai_field, '$.candidates') = 0 "
            "OR length(trim(COALESCE(reason, ''))) > 0",
            name="ck_field_decisions_not_stated_reason"),
        sa.CheckConstraint(
            "json_valid(ai_field) AND json_type(ai_field) = 'object' "
            "AND COALESCE(json_type(ai_field, '$.candidates'), '') = 'array'",
            name="ck_field_decisions_ai_field_object"),
        sa.CheckConstraint(
            "evidence IS NULL OR COALESCE(json_valid(evidence) "
            "AND json_type(evidence) = 'object' "
            "AND json_type(evidence, '$.start') = 'integer' "
            "AND json_type(evidence, '$.end') = 'integer' "
            "AND json_type(evidence, '$.quote') = 'text' "
            "AND json_extract(evidence, '$.start') >= 0 "
            "AND json_extract(evidence, '$.end') > json_extract(evidence, '$.start'), 0)",
            name="ck_field_decisions_evidence_shape"),
        sa.CheckConstraint(
            "phone_owner_confirmed IS NULL "
            "OR (phone_owner_confirmed IN (0, 1) AND field_id = 'IIF1.06H.INF_TEL_NO')",
            name="ck_field_decisions_phone_owner_confirmed"),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_field_decisions_case_id",
                                ondelete="CASCADE"),
    )
    op.create_index("ix_field_decisions_case_id", DECISIONS, ["case_id"], unique=False)

    op.create_table(
        SNAPSHOTS,
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False,
                  comment="Canonical JSON text of the approved fields"),
        sa.Column("content_sha256", sa.String(64), nullable=False, comment="SHA-256 (hex) of payload"),
        sa.Column("source_transcript_id", postgresql.UUID(as_uuid=True), nullable=False,
                  comment="Transcript version the approved fields rest on"),
        sa.Column("extractor_version", sa.String(32), nullable=False,
                  comment="Extractor of the extraction the fields were assembled from"),
        sa.Column("catalogue_version", sa.String(32), nullable=False,
                  comment="Version of the IIF-I field catalogue"),
        sa.Column("approved_by_officer_id", postgresql.UUID(as_uuid=True), nullable=False,
                  comment="Signed-in officer who approved"),
        sa.Column("approved_at", sa.DateTime(), nullable=False, comment="Server time (UTC)"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id", name="uq_fir_snapshots_case_id"),
        sa.ForeignKeyConstraint(["case_id", "source_transcript_id"],
                                ["transcripts.case_id", "transcripts.id"],
                                name="fk_fir_snapshots_source_transcript", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approved_by_officer_id"], ["officers.id"],
                                name="fk_fir_snapshots_officer", ondelete="RESTRICT"),
        sa.CheckConstraint("json_valid(payload) AND json_type(payload) = 'object'",
                           name="ck_fir_snapshots_payload_object"),
        sa.CheckConstraint(
            "length(content_sha256) = 64 AND content_sha256 NOT GLOB '*[^0-9a-f]*'",
            name="ck_fir_snapshots_content_sha256_valid"),
        sa.CheckConstraint("length(catalogue_version) BETWEEN 1 AND 32",
                           name="ck_fir_snapshots_catalogue_version_valid"),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_fir_snapshots_case_id",
                                ondelete="CASCADE"),
    )

    op.create_table(
        AUDIT,
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False, comment="Server time (UTC)"),
        sa.Column("officer_id", postgresql.UUID(as_uuid=True), nullable=False,
                  comment="Signed-in officer who acted"),
        sa.Column("case_id", postgresql.UUID(as_uuid=True), nullable=True,
                  comment="Case acted on; no foreign key, so the event outlives the case"),
        sa.Column("action", sa.String(48), nullable=False, comment="What was done, e.g. field.accept"),
        sa.Column("field_id", sa.String(64), nullable=True,
                  comment="IIF-I field id, when the action is on one"),
        sa.Column("decision_id", postgresql.UUID(as_uuid=True), nullable=True,
                  comment="The field decision recorded, if any; no foreign key"),
        sa.Column("details", sa.JSON(), nullable=False,
                  comment="Whitelisted metadata only (services/audit.py)"),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["officer_id"], ["officers.id"],
                                name="fk_audit_events_officer", ondelete="RESTRICT"),
        sa.CheckConstraint(
            "length(action) BETWEEN 3 AND 48 AND action GLOB '[a-z]*.[a-z]*' "
            "AND action NOT GLOB '*[^a-z._]*'",
            name="ck_audit_events_action_valid"),
        sa.CheckConstraint("field_id IS NULL OR length(field_id) BETWEEN 1 AND 64",
                           name="ck_audit_events_field_id_valid"),
        sa.CheckConstraint("json_valid(details) AND json_type(details) = 'object'",
                           name="ck_audit_events_details_object"),
    )
    op.create_index("ix_audit_events_case_id", AUDIT, ["case_id"], unique=False)
    op.create_index("ix_audit_events_occurred_at", AUDIT, ["occurred_at"], unique=False)

    # 3. The triggers, last.
    for ddl in NEW_TRIGGERS.values():
        op.execute(sa.text(ddl))

    # 4. Post-checks. Nothing existing changed; nothing was invented.
    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_are(ALL_TRIGGERS, "after")
    new_rows = _new_rows()
    if _row_counts() != counts_before or new_rows:
        raise RuntimeError(
            "Post-migration check failed "
            f"(rows before={counts_before}, after={_row_counts()}, new rows={new_rows}). "
            "The migration was rolled back."
        )


def downgrade() -> None:
    """
    Back to the 0013 schema. Allowed only when it loses nothing: no field
    decision, snapshot or audit event may exist. Otherwise restore from a
    backup.
    """
    _require_sqlite()

    would_be_lost = _new_rows()
    if would_be_lost:
        raise RuntimeError(
            f"Refusing to downgrade: {would_be_lost} field decision, snapshot or audit "
            "row(s) exist, which the earlier schema cannot hold. Nothing was changed."
        )

    _stop_on_foreign_key_violations("before")
    _stop_unless_triggers_are(ALL_TRIGGERS, "before")
    counts_before = _row_counts()

    for name in NEW_TRIGGERS:
        op.execute(sa.text(f"DROP TRIGGER {name}"))
    op.drop_index("ix_audit_events_occurred_at", table_name=AUDIT)
    op.drop_index("ix_audit_events_case_id", table_name=AUDIT)
    op.drop_table(AUDIT)
    op.drop_table(SNAPSHOTS)
    op.drop_index("ix_field_decisions_case_id", table_name=DECISIONS)
    op.drop_table(DECISIONS)

    _stop_on_foreign_key_violations("after")
    _stop_unless_triggers_are(EXISTING_TRIGGERS, "after")
    if _row_counts() != counts_before:
        raise RuntimeError(
            "Post-downgrade check failed "
            f"(rows before={counts_before}, after={_row_counts()}). The downgrade was rolled back."
        )
