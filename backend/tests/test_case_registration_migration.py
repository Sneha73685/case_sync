"""
Migration 0004_case_registration: registration columns on ``cases``.

Every database here is a new SQLite file under pytest's temporary directory
(migration_support refuses a path inside the repository). All data is
synthetic. The application database is never opened.
"""

import inspect as pyinspect
import sqlite3
import uuid
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from migration_support import (
    BACKEND_DIR, PROVENANCE, REGISTRATION, config, connect, objects, revision, schema,
)

NOW = datetime(2026, 1, 1)
TABLES = ("cases", "transcripts", "entities", "fir_drafts")
TRIGGERS = {
    "transcripts_parent_is_previous_version",
    "transcripts_reject_replace",
    "transcripts_reject_update",
}
# The added columns in table order: (name, declared type, nullable)
REGISTRATION_COLUMNS = [
    ("official_fir_number", "VARCHAR(64)", True),
    ("police_station", "VARCHAR(255)", True),
    ("district", "VARCHAR(255)", True),
    ("complainant_name", "VARCHAR(255)", True),
    ("complainant_address", "TEXT", True),
    ("complainant_phone", "VARCHAR(20)", True),
    ("incident_date", "DATE", True),
    ("incident_time", "TIME", True),
    ("incident_location", "TEXT", True),
    ("incident_description", "TEXT", True),
    ("registering_officer_label", "VARCHAR(255)", True),
    ("registered_at", "DATETIME", True),
]
REGISTRATION_NAMES = [name for name, _type, _nullable in REGISTRATION_COLUMNS]
SAMPLE_VALUES = {
    "official_fir_number": "0123/2026",
    "police_station": "Synthetic P.S.",
    "district": "Synthetic District",
    "complainant_name": "Synthetic Complainant",
    "complainant_address": "1 Synthetic Road",
    "complainant_phone": "+91 98765 43210",
    "incident_date": "2026-01-01",
    "incident_time": "21:30:00.000000",
    "incident_location": "Synthetic Market",
    "incident_description": "Synthetic description.",
    "registering_officer_label": "Synthetic Officer",
    "registered_at": "2026-01-02 10:00:00.000000",
}


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(REGISTRATION).module


def _rows(path, table):
    engine = connect(path)
    try:
        with engine.connect() as connection:
            return sorted(tuple(row) for row in connection.execute(text(f"SELECT * FROM {table}")))
    finally:
        engine.dispose()


def _all_rows(path):
    return {table: _rows(path, table) for table in TABLES}


def _triggers(path):
    return {key: ddl for key, ddl in objects(path).items() if key[0] == "trigger"}


def _execute(path, statement, params=None):
    engine = connect(path)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), params or {})
    finally:
        engine.dispose()


@pytest.fixture()
def at_0003(tmp_path):
    """
    A database at 0003 holding synthetic data of every kind: a case with two
    transcript versions, entities and a draft (both with provenance), and a
    case with a transcript only.
    """
    path = tmp_path / "at_0003.db"
    command.upgrade(config(path), PROVENANCE)
    engine = connect(path)
    with engine.begin() as connection:
        full, partial = _hex(), _hex()
        for case_id in (full, partial):
            connection.execute(text(
                "INSERT INTO cases (id, language, status, created_at, updated_at) "
                "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now)"), {"id": case_id, "now": NOW})
        v1, v2, p1 = _hex(), _hex(), _hex()
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
            "identity_assurance, created_at) VALUES "
            "(:v1, :full, 1, NULL, 'ASR_ORIGINAL', 'synthetic v1', NULL, :now), "
            "(:v2, :full, 2, :v1, 'HUMAN_CORRECTION', 'synthetic v2', 'UNAUTHENTICATED', :now), "
            "(:p1, :partial, 1, NULL, 'ASR_ORIGINAL', 'synthetic p1', NULL, :now)"
        ), {"v1": v1, "v2": v2, "p1": p1, "full": full, "partial": partial, "now": NOW})
        connection.execute(text(
            "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, "
            "raw_entities, created_at, updated_at, source_transcript_id, extracted_at) VALUES "
            "(:id, :case, '[\"Synthetic Person\"]', '[]', '[]', 'synthetic', NULL, :now, :now, :v2, :now)"
        ), {"id": _hex(), "case": full, "now": NOW, "v2": v2})
        connection.execute(text(
            "INSERT INTO fir_drafts (id, case_id, content, status, created_at, updated_at, "
            "source_transcript_id) VALUES (:id, :case, 'synthetic draft', 'REVIEWED', :now, :now, :v2)"
        ), {"id": _hex(), "case": full, "now": NOW, "v2": v2})
    engine.dispose()
    return path


# --- Revision ------------------------------------------------------------------------

def test_revision_follows_0003_and_fits_the_version_table():
    module = _migration_module()

    assert module.revision == REGISTRATION == "0004_case_registration"
    assert module.down_revision == PROVENANCE
    assert len(module.revision) <= 32


def test_revision_is_sqlite_only_and_does_not_import_the_models():
    module = _migration_module()
    source = pyinspect.getsource(module)

    assert "from models" not in source and "import models" not in source
    assert pyinspect.getsource(module.upgrade).split("\n")[1].strip() == "_require_sqlite()"
    assert pyinspect.getsource(module.downgrade).split("\n")[5].strip() == "_require_sqlite()"


def test_upgrade_uses_add_column_only():
    """No table rebuild: no create, drop, rename or batch operation."""
    source = pyinspect.getsource(_migration_module().upgrade)

    assert "op.add_column" in source
    for forbidden in ("create_table", "drop_table", "rename_table", "batch_alter_table", "op.execute"):
        assert forbidden not in source


# --- Upgrade ------------------------------------------------------------------------

def test_upgrade_adds_exactly_the_registration_columns(at_0003):
    before = schema(at_0003)["tables"]["cases"]["columns"]

    command.upgrade(config(at_0003), REGISTRATION)

    after = schema(at_0003)["tables"]["cases"]["columns"]
    assert revision(at_0003) == [REGISTRATION]
    assert after[:len(before)] == before
    assert [(c[0], c[1], c[2], c[3]) for c in after[len(before):]] == [
        (name, declared, nullable, None) for name, declared, nullable in REGISTRATION_COLUMNS
    ]


def test_upgrade_changes_only_the_cases_table(at_0003):
    before = objects(at_0003)

    command.upgrade(config(at_0003), REGISTRATION)

    after = objects(at_0003)
    changed = {key for key in before if "alembic_version" not in key[1] and before[key] != after[key]}
    assert changed == {("table", "cases")}
    assert set(after) == set(before)


def test_upgrade_keeps_indexes_and_foreign_keys(at_0003):
    before = schema(at_0003)["tables"]

    command.upgrade(config(at_0003), REGISTRATION)

    after = schema(at_0003)["tables"]
    for table in TABLES:
        for part in ("indexes", "foreign_keys", "unique", "checks"):
            assert after[table][part] == before[table][part], (table, part)
    for table in ("transcripts", "entities", "fir_drafts"):
        assert after[table] == before[table]


def test_existing_rows_are_preserved_and_registration_is_null(at_0003):
    before = _all_rows(at_0003)

    command.upgrade(config(at_0003), REGISTRATION)

    after = _all_rows(at_0003)
    for table in ("transcripts", "entities", "fir_drafts"):
        assert after[table] == before[table], table
    assert [row[:5] for row in after["cases"]] == before["cases"]
    assert all(row[5:] == (None,) * len(REGISTRATION_COLUMNS) for row in after["cases"])


def test_transcript_triggers_are_preserved_and_still_work(at_0003):
    before = _triggers(at_0003)
    assert {name for _kind, name in before} == TRIGGERS

    command.upgrade(config(at_0003), REGISTRATION)

    assert _triggers(at_0003) == before
    with pytest.raises(IntegrityError, match="immutable"):
        _execute(at_0003, "UPDATE transcripts SET text = 'changed'")


def test_foreign_keys_hold_and_are_enforced_after_upgrade(at_0003):
    command.upgrade(config(at_0003), REGISTRATION)

    engine = connect(at_0003)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            other_case = connection.execute(text(
                "SELECT case_id FROM transcripts WHERE text = 'synthetic p1'")).scalar()
            foreign_version = connection.execute(text(
                "SELECT id FROM transcripts WHERE text = 'synthetic v1'")).scalar()
            # The composite key still rejects a source version of another case
            with pytest.raises(IntegrityError):
                connection.execute(text(
                    "INSERT INTO fir_drafts (id, case_id, content, status, created_at, updated_at, "
                    "source_transcript_id) VALUES (:id, :case, 'x', 'DRAFT', :now, :now, :source)"
                ), {"id": _hex(), "case": other_case, "now": NOW, "source": foreign_version})
            connection.rollback()
    finally:
        engine.dispose()


def test_upgrade_stops_when_a_transcript_trigger_is_missing(at_0003):
    _execute(at_0003, "DROP TRIGGER transcripts_reject_update")
    before = schema(at_0003), _all_rows(at_0003)

    with pytest.raises(RuntimeError, match="transcript triggers are not all present before"):
        command.upgrade(config(at_0003), REGISTRATION)

    assert (schema(at_0003), _all_rows(at_0003)) == before
    assert revision(at_0003) == [PROVENANCE]


def test_failure_part_way_rolls_the_upgrade_back(at_0003, monkeypatch):
    before = schema(at_0003), _all_rows(at_0003), revision(at_0003)
    original = Operations.add_column
    calls = []

    def failing(self, table_name, column, **kwargs):
        calls.append(column.name)
        if len(calls) == 6:
            raise RuntimeError("synthetic failure")
        return original(self, table_name, column, **kwargs)

    monkeypatch.setattr(Operations, "add_column", failing)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(config(at_0003), REGISTRATION)

    assert (schema(at_0003), _all_rows(at_0003), revision(at_0003)) == before

    monkeypatch.undo()
    command.upgrade(config(at_0003), REGISTRATION)
    assert revision(at_0003) == [REGISTRATION]


# --- Downgrade ----------------------------------------------------------------------

def test_downgrade_without_registration_data_restores_0003(at_0003, tmp_path):
    rows_at_0003 = _all_rows(at_0003)
    reference = tmp_path / "reference.db"
    command.upgrade(config(reference), PROVENANCE)

    command.upgrade(config(at_0003), REGISTRATION)
    command.downgrade(config(at_0003), PROVENANCE)

    assert revision(at_0003) == [PROVENANCE]
    assert _all_rows(at_0003) == rows_at_0003
    assert schema(at_0003)["tables"] == schema(reference)["tables"]
    assert _triggers(at_0003) == _triggers(reference)

    # ... and upgrades again cleanly
    command.upgrade(config(at_0003), REGISTRATION)
    assert revision(at_0003) == [REGISTRATION]


@pytest.mark.parametrize("column", REGISTRATION_NAMES)
def test_downgrade_refuses_and_changes_nothing_when_registration_data_exists(at_0003, column):
    command.upgrade(config(at_0003), REGISTRATION)
    _execute(at_0003, f"UPDATE cases SET {column} = :value WHERE rowid = 1",
             {"value": SAMPLE_VALUES[column]})
    before = schema(at_0003), _all_rows(at_0003)

    with pytest.raises(RuntimeError, match="Refusing to downgrade: 1 case"):
        command.downgrade(config(at_0003), PROVENANCE)

    assert (schema(at_0003), _all_rows(at_0003)) == before
    assert revision(at_0003) == [REGISTRATION]


def test_downgrade_refuses_on_sqlite_without_drop_column(at_0003, monkeypatch):
    command.upgrade(config(at_0003), REGISTRATION)
    before = schema(at_0003), _all_rows(at_0003)

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
    with pytest.raises(RuntimeError, match="cannot drop columns"):
        command.downgrade(config(at_0003), PROVENANCE)

    assert (schema(at_0003), _all_rows(at_0003)) == before
    assert revision(at_0003) == [REGISTRATION]


def test_refusal_messages_contain_no_case_data(at_0003):
    command.upgrade(config(at_0003), REGISTRATION)
    _execute(at_0003, "UPDATE cases SET complainant_name = 'Zubeida Synthetic' WHERE rowid = 1")

    with pytest.raises(RuntimeError) as raised:
        command.downgrade(config(at_0003), PROVENANCE)

    assert "Zubeida" not in str(raised.value)
