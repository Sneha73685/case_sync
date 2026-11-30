"""
Migration 0014_field_review: field decisions, approved snapshots and audit
events (C12).

Every database here is a new SQLite file under pytest's temporary directory
(migration_support refuses a path inside the repository). All data is
synthetic. The application database is never opened.
"""

import inspect as pyinspect
import uuid
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from migration_support import (
    BACKEND_DIR, EXTRACTOR_VERSION, FIELD_REVIEW, HEAD, REVIEW_TABLES, REVIEW_TRIGGERS, config,
    connect, objects, revision, schema, without_version_table,
)

NOW = datetime(2026, 1, 1, 9, 0, 0)
EXISTING_TABLES = ("cases", "transcripts", "entities", "fir_drafts", "case_people",
                   "case_person_roles", "officers", "officer_sessions", "transcript_segments",
                   "transcript_deletion_permits")


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(FIELD_REVIEW).module


def _execute(path, statement, params=None):
    engine = connect(path)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), params or {})
    finally:
        engine.dispose()


def _all_rows(path, tables=EXISTING_TABLES):
    engine = connect(path)
    try:
        with engine.connect() as connection:
            return {table: sorted(tuple(row) for row in connection.execute(text(f"SELECT * FROM {table}")))
                    for table in tables}
    finally:
        engine.dispose()


def _triggers(path):
    return {name for kind, name in objects(path) if kind == "trigger"}


def _insert_officer(path):
    officer = _hex()
    _execute(path, "INSERT INTO officers (id, badge_id, name, police_station, password_hash, is_active, "
                   "failed_login_count, created_at, updated_at) VALUES "
                   "(:id, 'SYN-1', 'Synthetic Officer', 'Synthetic Station', 'scrypt$synthetic', 1, 0, "
                   ":now, :now)", {"id": officer, "now": NOW})
    return officer


def _insert_case(path, transcript_text="synthetic text"):
    case_id, version = _hex(), _hex()
    _execute(path, "INSERT INTO cases (id, language, status, created_at, updated_at) "
                   "VALUES (:id, 'ENGLISH', 'APPROVED', :now, :now)", {"id": case_id, "now": NOW})
    _execute(path, "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, "
                   "text, identity_assurance, created_at) VALUES "
                   "(:id, :case, 1, NULL, 'LEGACY_UNVERSIONED', :text, NULL, :now)",
             {"id": version, "case": case_id, "text": transcript_text, "now": NOW})
    _execute(path, "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, "
                   "raw_entities, created_at, updated_at, source_transcript_id, extracted_at, "
                   "extractor_version) VALUES "
                   "(:id, :case, '[]', '[]', '[]', :text, '[]', :now, :now, :v, :now, NULL)",
             {"id": _hex(), "case": case_id, "text": transcript_text, "now": NOW, "v": version})
    return case_id, version


@pytest.fixture()
def at_0013(tmp_path):
    """A database at 0013 with an officer and a case (approved the old way) holding an extraction."""
    path = tmp_path / "at_0013.db"
    command.upgrade(config(path), EXTRACTOR_VERSION)
    _insert_officer(path)
    _insert_case(path)
    return path


def _insert_audit_event(path, officer):
    _execute(path, "INSERT INTO audit_events (id, occurred_at, officer_id, case_id, action, field_id, "
                   "decision_id, details) VALUES (:id, :now, :officer, NULL, 'approval.refused', NULL, "
                   "NULL, '{}')", {"id": _hex(), "now": NOW, "officer": officer})


# --- Revision --------------------------------------------------------------------------

def test_revision_follows_0013_is_head_and_fits_the_version_table():
    module = _migration_module()
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    assert module.revision == FIELD_REVIEW == "0014_field_review"
    assert module.down_revision == EXTRACTOR_VERSION
    # 0015_case_officers follows it (test_case_officers_migration.py)
    assert script.get_revision(HEAD).down_revision == FIELD_REVIEW
    assert len(module.revision) <= 32  # alembic_version.version_num is VARCHAR(32)


def test_migration_stands_alone_and_refuses_other_databases():
    source = (BACKEND_DIR / "migrations" / "versions" / "0014_field_review.py").read_text()

    assert "from models" not in source and "import models" not in source
    assert "metadata.create_all" not in source
    assert "_require_sqlite()" in pyinspect.getsource(_migration_module().upgrade)
    assert "_require_sqlite()" in pyinspect.getsource(_migration_module().downgrade)


def test_migration_trigger_ddl_is_identical_to_the_models():
    from models import models

    expected = {**models.FIELD_DECISION_TRIGGERS, **models.FIR_SNAPSHOT_TRIGGERS, **models.AUDIT_TRIGGERS}
    assert _migration_module().NEW_TRIGGERS == expected
    assert set(expected) == REVIEW_TRIGGERS


# --- Upgrade ---------------------------------------------------------------------------

def test_upgrade_adds_the_tables_and_triggers_and_changes_nothing_else(at_0013):
    triggers_before = _triggers(at_0013)
    rows_before = _all_rows(at_0013)
    schema_before = without_version_table(schema(at_0013))

    command.upgrade(config(at_0013), FIELD_REVIEW)

    assert revision(at_0013) == [FIELD_REVIEW]
    after = without_version_table(schema(at_0013))
    assert set(after["tables"]) == set(schema_before["tables"]) | REVIEW_TABLES
    for table in schema_before["tables"]:
        assert after["tables"][table] == schema_before["tables"][table], table
    assert _triggers(at_0013) == triggers_before | REVIEW_TRIGGERS
    assert _all_rows(at_0013) == rows_before
    # Nothing is backfilled: no decisions, snapshots or audit history are invented
    assert _all_rows(at_0013, tuple(REVIEW_TABLES)) == {table: [] for table in REVIEW_TABLES}


def test_fresh_migration_equals_create_all(tmp_path):
    from database import Base
    from models import models  # noqa: F401

    migrated = tmp_path / "migrated.db"
    command.upgrade(config(migrated), "head")
    created = tmp_path / "created.db"
    engine = connect(created)
    Base.metadata.create_all(engine)
    engine.dispose()

    def review_objects(path):
        return {key: ddl for key, ddl in objects(path).items()
                if any(table in key[1] for table in REVIEW_TABLES)}

    assert review_objects(migrated) == review_objects(created)
    assert len(review_objects(created)) == len(REVIEW_TABLES) + 3 + len(REVIEW_TRIGGERS)  # 3 indexes
    for table in REVIEW_TABLES:
        assert without_version_table(schema(migrated))["tables"][table] == schema(created)["tables"][table]


def test_upgrade_stops_on_unexpected_triggers_and_changes_nothing(at_0013):
    _execute(at_0013, "CREATE TRIGGER synthetic_extra BEFORE UPDATE ON cases BEGIN SELECT 1; END")
    before = schema(at_0013), _all_rows(at_0013)

    with pytest.raises(RuntimeError, match="expected triggers"):
        command.upgrade(config(at_0013), FIELD_REVIEW)

    assert (schema(at_0013), _all_rows(at_0013)) == before
    assert revision(at_0013) == [EXTRACTOR_VERSION]


# --- Downgrade -------------------------------------------------------------------------

def test_downgrade_restores_0013_when_the_new_tables_are_empty(at_0013):
    before = schema(at_0013), _all_rows(at_0013)
    command.upgrade(config(at_0013), FIELD_REVIEW)

    command.downgrade(config(at_0013), EXTRACTOR_VERSION)

    assert revision(at_0013) == [EXTRACTOR_VERSION]
    assert (schema(at_0013), _all_rows(at_0013)) == before


def test_downgrade_refuses_while_any_review_row_exists(at_0013):
    command.upgrade(config(at_0013), FIELD_REVIEW)
    officer = _all_rows(at_0013, ("officers",))["officers"][0][0]
    _insert_audit_event(at_0013, officer)
    before = schema(at_0013), _all_rows(at_0013), _all_rows(at_0013, tuple(REVIEW_TABLES))

    with pytest.raises(RuntimeError, match="Refusing to downgrade") as raised:
        command.downgrade(config(at_0013), EXTRACTOR_VERSION)

    assert "1 field decision, snapshot or audit row(s)" in str(raised.value)
    assert "Nothing was changed" in str(raised.value)
    assert (schema(at_0013), _all_rows(at_0013), _all_rows(at_0013, tuple(REVIEW_TABLES))) == before
    assert revision(at_0013) == [FIELD_REVIEW]


def test_downgrade_checks_before_it_changes_anything():
    source = pyinspect.getsource(_migration_module().downgrade)

    assert source.index("Refusing to downgrade") < source.index("DROP TRIGGER")
    assert source.index("Refusing to downgrade") < source.index("op.drop_table")


# --- Triggers on a migrated database ---------------------------------------------------

def test_audit_events_are_append_only_on_a_migrated_database(at_0013):
    command.upgrade(config(at_0013), FIELD_REVIEW)
    officer = _all_rows(at_0013, ("officers",))["officers"][0][0]
    _insert_audit_event(at_0013, officer)
    before = _all_rows(at_0013, ("audit_events",))

    for statement in ("UPDATE audit_events SET action = 'approval.approved'",
                      "DELETE FROM audit_events",
                      "INSERT OR REPLACE INTO audit_events SELECT * FROM audit_events"):
        with pytest.raises(Exception, match="audit events are append-only"):
            _execute(at_0013, statement)

    assert _all_rows(at_0013, ("audit_events",)) == before
