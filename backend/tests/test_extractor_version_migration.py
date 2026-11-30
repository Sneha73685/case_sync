"""
Migration 0013_extractor_version: ``entities.extractor_version`` (C11.1).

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
    BACKEND_DIR, EXTRACTOR_VERSION, HEAD, TRANSCRIPT_SEGMENTS, config, connect, objects, revision,
    schema,
)

NOW = datetime(2026, 1, 1, 9, 0, 0)
TABLES = ("cases", "transcripts", "entities", "fir_drafts", "case_people", "case_person_roles")


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(EXTRACTOR_VERSION).module


def _rows(path, table):
    engine = connect(path)
    try:
        with engine.connect() as connection:
            return sorted(tuple(row) for row in connection.execute(text(f"SELECT * FROM {table}")))
    finally:
        engine.dispose()


def _execute(path, statement, params=None):
    engine = connect(path)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), params or {})
    finally:
        engine.dispose()


def _entities(path):
    return {table: _rows(path, table) for table in TABLES}


@pytest.fixture()
def at_0012(tmp_path):
    """
    A database at 0012 with two cases, each with a current transcript
    version and an entity row: one holding mentions in the shape of the
    extractor before C10 (regex entries without 'rule'), one holding an
    empty extraction. Both name their current version as their source.
    """
    path = tmp_path / "at_0012.db"
    command.upgrade(config(path), TRANSCRIPT_SEGMENTS)
    populated, empty = _hex(), _hex()
    for case_id in (populated, empty):
        version = _hex()
        _execute(path, "INSERT INTO cases (id, language, status, created_at, updated_at) "
                       "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now)", {"id": case_id, "now": NOW})
        _execute(path, "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, "
                       "text, identity_assurance, created_at) VALUES "
                       "(:id, :case, 1, NULL, 'LEGACY_UNVERSIONED', 'synthetic text', NULL, :now)",
                 {"id": version, "case": case_id, "now": NOW})
        raw = ('[{"entity_group": "PER", "word": "Synthetic", "start": 0, "end": 9, '
               '"score": null, "source": "regex"}]') if case_id == populated else '[]'
        _execute(path, "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, "
                       "raw_entities, created_at, updated_at, source_transcript_id, extracted_at) VALUES "
                       "(:id, :case, '[]', '[]', '[]', 'synthetic text', :raw, :now, :now, :v, :now)",
                 {"id": _hex(), "case": case_id, "raw": raw, "now": NOW, "v": version})
    return path


# --- Revision --------------------------------------------------------------------------

def test_revision_follows_0012_is_head_and_fits_the_version_table():
    module = _migration_module()
    assert module.revision == EXTRACTOR_VERSION == "0013_extractor_version"
    assert module.down_revision == TRANSCRIPT_SEGMENTS
    # 0014_field_review follows it (test_field_review_migration.py)
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    assert script.get_revision("0014_field_review").down_revision == EXTRACTOR_VERSION
    assert len(module.revision) <= 32  # alembic_version.version_num is VARCHAR(32)


def test_revision_is_sqlite_only_and_does_not_import_the_models():
    source = (BACKEND_DIR / "migrations" / "versions" / "0013_extractor_version.py").read_text()
    assert "import models" not in source and "from models" not in source
    assert "create_all" not in source
    assert "_require_sqlite()" in pyinspect.getsource(_migration_module().upgrade)
    assert "_require_sqlite()" in pyinspect.getsource(_migration_module().downgrade)


# --- Upgrade ---------------------------------------------------------------------------

def test_upgrade_adds_a_nullable_column_and_backfills_nothing(at_0012):
    before_rows = _entities(at_0012)
    before_objects = objects(at_0012)

    command.upgrade(config(at_0012), EXTRACTOR_VERSION)

    assert revision(at_0012) == [EXTRACTOR_VERSION]
    columns = schema(at_0012)["tables"]["entities"]["columns"]
    assert columns[-1] == ("extractor_version", "VARCHAR(32)", True, None, False)
    # Every existing row keeps its values; the new column is NULL in all of them
    after = _entities(at_0012)
    assert {t: rows for t, rows in after.items() if t != "entities"} == {
        t: rows for t, rows in before_rows.items() if t != "entities"}
    assert sorted(row[:-1] for row in after["entities"]) == before_rows["entities"]
    assert [row[-1] for row in after["entities"]] == [None, None]
    # No other table, index or trigger is touched
    after_objects = objects(at_0012)
    assert {k: v for k, v in after_objects.items() if k != ("table", "entities")} == {
        k: v for k, v in before_objects.items() if k != ("table", "entities")}


# --- Downgrade -------------------------------------------------------------------------

def test_downgrade_restores_0012_when_no_row_holds_a_version(at_0012):
    before = (schema(at_0012), _entities(at_0012))
    command.upgrade(config(at_0012), EXTRACTOR_VERSION)
    command.downgrade(config(at_0012), TRANSCRIPT_SEGMENTS)

    assert revision(at_0012) == [TRANSCRIPT_SEGMENTS]
    assert (schema(at_0012)["tables"], _entities(at_0012)) == (before[0]["tables"], before[1])


def test_downgrade_refuses_while_a_row_holds_a_version(at_0012):
    command.upgrade(config(at_0012), EXTRACTOR_VERSION)
    _execute(at_0012, "UPDATE entities SET extractor_version = 'c10-v1' "
                      "WHERE raw_entities = '[]'")
    before = (schema(at_0012), _entities(at_0012))

    with pytest.raises(RuntimeError, match="hold an extractor version"):
        command.downgrade(config(at_0012), TRANSCRIPT_SEGMENTS)

    assert revision(at_0012) == [EXTRACTOR_VERSION]
    assert (schema(at_0012), _entities(at_0012)) == before
