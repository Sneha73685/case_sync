"""
Migration 0015_case_officers: ``case_officers`` (M5, case-level authorisation).

Every database here is a new SQLite file under pytest's temporary directory
(migration_support refuses a path inside the repository). All data is
synthetic. The application database is never opened.
"""

import uuid
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from migration_support import (
    BACKEND_DIR, CASE_OFFICERS, FIELD_REVIEW, HEAD, config, connect, objects, revision, schema,
    without_version_table,
)

NOW = datetime(2026, 1, 1, 9, 0, 0)
EXISTING = ("cases", "transcripts", "fir_drafts", "officers", "fir_snapshots", "audit_events")


def _hex():
    return uuid.uuid4().hex


def _execute(path, statement, params=None):
    engine = connect(path)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), params or {})
    finally:
        engine.dispose()


def _rows(path, table):
    engine = connect(path)
    try:
        with engine.connect() as connection:
            return sorted(tuple(row) for row in connection.execute(text(f"SELECT * FROM {table}")))
    finally:
        engine.dispose()


@pytest.fixture()
def at_0014(tmp_path):
    """A database at 0014 with an officer, a DRAFT case and an APPROVED case (with its draft)."""
    path = tmp_path / "at_0014.db"
    command.upgrade(config(path), FIELD_REVIEW)
    officer = _hex()
    _execute(path, "INSERT INTO officers (id, badge_id, name, police_station, password_hash, is_active, "
                   "failed_login_count, created_at, updated_at) VALUES (:id, 'MIG-1', 'Synthetic', "
                   "'Synthetic PS', 'scrypt$synthetic', 1, 0, :now, :now)", {"id": officer, "now": NOW})
    for status in ("DRAFT", "APPROVED"):
        case_id = _hex()
        _execute(path, "INSERT INTO cases (id, language, status, created_at, updated_at) "
                       "VALUES (:id, 'ENGLISH', :status, :now, :now)",
                 {"id": case_id, "status": status, "now": NOW})
        _execute(path, "INSERT INTO fir_drafts (id, case_id, content, status, created_at, updated_at) "
                       "VALUES (:id, :case, 'synthetic draft', :status, :now, :now)",
                 {"id": _hex(), "case": case_id, "status": status, "now": NOW})
    return path


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(CASE_OFFICERS).module


def test_revision_follows_0014_is_head_and_fits_the_version_table():
    module = _migration_module()
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    assert module.revision == CASE_OFFICERS == HEAD == "0015_case_officers"
    assert module.down_revision == FIELD_REVIEW
    assert script.get_heads() == [CASE_OFFICERS]
    assert len(module.revision) <= 32


def test_migration_stands_alone_and_is_sqlite_only():
    source = (BACKEND_DIR / "migrations" / "versions" / "0015_case_officers.py").read_text()
    assert "from models" not in source and "import models" not in source
    assert "metadata.create_all" not in source
    assert "implemented for SQLite only" in source


def test_upgrade_adds_only_the_table_and_changes_no_existing_row(at_0014):
    before_schema = schema(at_0014)
    before_rows = {table: _rows(at_0014, table) for table in EXISTING}

    command.upgrade(config(at_0014), "head")

    assert revision(at_0014) == [CASE_OFFICERS]
    after = schema(at_0014)
    assert set(after["tables"]) == set(before_schema["tables"]) | {"case_officers"}
    for table in before_schema["tables"]:
        if table != "alembic_version":
            assert after["tables"][table] == before_schema["tables"][table], table
    assert {table: _rows(at_0014, table) for table in EXISTING} == before_rows
    # Nothing is backfilled: no case gets an owner by inference
    assert _rows(at_0014, "case_officers") == []


def test_model_ddl_is_identical_to_the_migration(tmp_path):
    from database import Base
    from models import models  # noqa: F401

    migrated, modelled = tmp_path / "migrated.db", tmp_path / "modelled.db"
    command.upgrade(config(migrated), "head")
    engine = connect(modelled)
    Base.metadata.create_all(engine)
    engine.dispose()

    keys = {key for key in objects(migrated) if key[1] in ("case_officers", "uq_case_officers_one_owner",
                                                            "ix_case_officers_officer_id")}
    assert len(keys) == 3
    for key in keys:
        assert objects(migrated)[key] == objects(modelled)[key], key
    assert without_version_table(schema(migrated))["tables"]["case_officers"] == \
        schema(modelled)["tables"]["case_officers"]


def test_one_owner_per_case_and_one_row_per_officer(at_0014):
    command.upgrade(config(at_0014), "head")
    case_id = _rows(at_0014, "cases")[0][0]
    officer = _rows(at_0014, "officers")[0][0]
    other = _hex()
    _execute(at_0014, "INSERT INTO officers (id, badge_id, name, police_station, password_hash, is_active, "
                      "failed_login_count, created_at, updated_at) VALUES (:id, 'MIG-2', 'Synthetic', "
                      "'Synthetic PS', 'scrypt$synthetic', 1, 0, :now, :now)", {"id": other, "now": NOW})
    insert = ("INSERT INTO case_officers (id, case_id, officer_id, role, assigned_by_officer_id, assigned_at) "
              "VALUES (:id, :case, :officer, :role, :officer, :now)")
    _execute(at_0014, insert, {"id": _hex(), "case": case_id, "officer": officer, "role": "owner", "now": NOW})
    for officer_id, role in ((other, "owner"), (officer, "assigned"), (other, "admin")):
        with pytest.raises(IntegrityError):
            _execute(at_0014, insert, {"id": _hex(), "case": case_id, "officer": officer_id,
                                       "role": role, "now": NOW})
    _execute(at_0014, insert, {"id": _hex(), "case": case_id, "officer": other, "role": "assigned", "now": NOW})
    assert len(_rows(at_0014, "case_officers")) == 2


def test_rows_are_deleted_with_their_case(at_0014):
    command.upgrade(config(at_0014), "head")
    case_id = _rows(at_0014, "cases")[0][0]
    officer = _rows(at_0014, "officers")[0][0]
    _execute(at_0014, "INSERT INTO case_officers (id, case_id, officer_id, role, assigned_by_officer_id, "
                      "assigned_at) VALUES (:id, :case, :o, 'owner', :o, :now)",
             {"id": _hex(), "case": case_id, "o": officer, "now": NOW})
    _execute(at_0014, "DELETE FROM fir_drafts WHERE case_id = :case", {"case": case_id})
    _execute(at_0014, "DELETE FROM cases WHERE id = :case", {"case": case_id})
    assert _rows(at_0014, "case_officers") == []


def test_downgrade_of_an_empty_table_restores_0014(at_0014):
    before = schema(at_0014)
    command.upgrade(config(at_0014), "head")
    command.downgrade(config(at_0014), FIELD_REVIEW)
    assert revision(at_0014) == [FIELD_REVIEW]
    assert schema(at_0014) == before


def test_downgrade_refuses_while_a_case_has_officers(at_0014):
    command.upgrade(config(at_0014), "head")
    case_id = _rows(at_0014, "cases")[0][0]
    officer = _rows(at_0014, "officers")[0][0]
    _execute(at_0014, "INSERT INTO case_officers (id, case_id, officer_id, role, assigned_by_officer_id, "
                      "assigned_at) VALUES (:id, :case, :o, 'owner', :o, :now)",
             {"id": _hex(), "case": case_id, "o": officer, "now": NOW})
    before = schema(at_0014), _rows(at_0014, "case_officers")
    with pytest.raises(RuntimeError, match="Refusing to downgrade"):
        command.downgrade(config(at_0014), FIELD_REVIEW)
    assert (schema(at_0014), _rows(at_0014, "case_officers")) == before
    assert revision(at_0014) == [CASE_OFFICERS]
