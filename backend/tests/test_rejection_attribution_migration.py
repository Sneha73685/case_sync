"""
Migration 0006_rejection_attribution: ``fir_drafts.rejected_by``.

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
    BACKEND_DIR, PEOPLE, REASON, REJECTION, config, connect, objects, revision, schema,
    without_version_table,
)

NOW = datetime(2026, 1, 1)
TABLES = ("cases", "transcripts", "entities", "fir_drafts", "case_people", "case_person_roles")
TRIGGERS = {
    "case_people_reject_provenance_update",
    "transcripts_parent_is_previous_version",
    "transcripts_reject_replace",
    "transcripts_reject_update",
}


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(REJECTION).module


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
def at_0005(tmp_path):
    """
    A database at 0005 holding synthetic data of every kind: a case with two
    transcript versions, entities, a REJECTED draft that names its reviewer,
    and a person with a role; and a case with a REVIEWED draft.
    """
    path = tmp_path / "at_0005.db"
    command.upgrade(config(path), PEOPLE)
    engine = connect(path)
    with engine.begin() as connection:
        rejected, reviewed = _hex(), _hex()
        for case_id, status in ((rejected, "REJECTED"), (reviewed, "REVIEWED")):
            connection.execute(text(
                "INSERT INTO cases (id, language, status, created_at, updated_at) "
                "VALUES (:id, 'ENGLISH', :status, :now, :now)"),
                {"id": case_id, "status": status, "now": NOW})
        v1, v2, r1 = _hex(), _hex(), _hex()
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
            "identity_assurance, created_at) VALUES "
            "(:v1, :rejected, 1, NULL, 'ASR_ORIGINAL', 'synthetic v1', NULL, :now), "
            "(:v2, :rejected, 2, :v1, 'HUMAN_CORRECTION', 'synthetic v2', 'UNAUTHENTICATED', :now), "
            "(:r1, :reviewed, 1, NULL, 'ASR_ORIGINAL', 'synthetic r1', NULL, :now)"
        ), {"v1": v1, "v2": v2, "r1": r1, "rejected": rejected, "reviewed": reviewed, "now": NOW})
        connection.execute(text(
            "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, "
            "raw_entities, created_at, updated_at, source_transcript_id, extracted_at) VALUES "
            "(:id, :case, '[\"Synthetic Person\"]', '[]', '[]', 'synthetic', NULL, :now, :now, :v2, :now)"
        ), {"id": _hex(), "case": rejected, "now": NOW, "v2": v2})
        connection.execute(text(
            "INSERT INTO fir_drafts (id, case_id, content, status, officer_notes, reviewed_by, "
            "approved_by, created_at, updated_at, source_transcript_id) VALUES "
            "(:a, :rejected, 'synthetic draft', 'REJECTED', 'Rejected: synthetic.', "
            "'Synthetic Reviewer', NULL, :now, :now, :v2), "
            "(:b, :reviewed, 'synthetic draft 2', 'REVIEWED', NULL, 'Synthetic Reviewer', NULL, "
            ":now, :now, :r1)"
        ), {"a": _hex(), "b": _hex(), "rejected": rejected, "reviewed": reviewed,
            "now": NOW, "v2": v2, "r1": r1})
        person = _hex()
        connection.execute(text(
            "INSERT INTO case_people (id, case_id, name, origin, extracted_from_transcript_id, "
            "confirmed_against_transcript_id, confirmed_at, confirmed_by_label, created_at, "
            "updated_at) VALUES (:id, :case, 'Synthetic Person', 'EXTRACTED', :v2, :v2, :now, "
            "'Synthetic Desk', :now, :now)"
        ), {"id": person, "case": rejected, "v2": v2, "now": NOW})
        connection.execute(text(
            "INSERT INTO case_person_roles (id, person_id, role, created_at) "
            "VALUES (:id, :person, 'WITNESS', :now)"), {"id": _hex(), "person": person, "now": NOW})
    engine.dispose()
    return path


# --- Revision ------------------------------------------------------------------------

def test_revision_follows_0005_and_fits_the_version_table():
    module = _migration_module()
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    assert module.revision == REJECTION == "0006_rejection_attribution"
    assert module.down_revision == script.get_revision(PEOPLE).revision
    # 0007_rejection_reason follows it (test_rejection_reason_migration.py)
    assert script.get_revision(REASON).down_revision == REJECTION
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

def test_upgrade_adds_exactly_the_rejected_by_column(at_0005):
    before = schema(at_0005)["tables"]["fir_drafts"]["columns"]

    command.upgrade(config(at_0005), REJECTION)

    after = schema(at_0005)["tables"]["fir_drafts"]["columns"]
    assert revision(at_0005) == [REJECTION]
    assert after[:len(before)] == before
    assert [(c[0], c[1], c[2], c[3], c[4]) for c in after[len(before):]] == [
        ("rejected_by", "VARCHAR(255)", True, None, 0)]


def test_upgrade_changes_only_the_fir_drafts_table(at_0005):
    before = objects(at_0005)
    tables_before = schema(at_0005)["tables"]

    command.upgrade(config(at_0005), REJECTION)

    after = objects(at_0005)
    changed = {key for key in before if "alembic_version" not in key[1] and before[key] != after[key]}
    assert changed == {("table", "fir_drafts")}
    assert set(after) == set(before)
    tables_after = schema(at_0005)["tables"]
    for table in TABLES:
        for part in ("indexes", "foreign_keys", "unique", "checks"):
            assert tables_after[table][part] == tables_before[table][part], (table, part)
        if table != "fir_drafts":
            assert tables_after[table] == tables_before[table], table


def test_existing_rows_are_preserved_and_nobody_is_named_as_rejecter(at_0005):
    before = _all_rows(at_0005)

    command.upgrade(config(at_0005), REJECTION)

    after = _all_rows(at_0005)
    for table in TABLES:
        if table != "fir_drafts":
            assert after[table] == before[table], table
    # Every draft keeps its values; rejected_by is NULL, never copied from reviewed_by
    assert [row[:-1] for row in after["fir_drafts"]] == before["fir_drafts"]
    assert [row[-1] for row in after["fir_drafts"]] == [None, None]


def test_triggers_are_preserved_and_still_work(at_0005):
    before = _triggers(at_0005)
    assert {name for _kind, name in before} == TRIGGERS

    command.upgrade(config(at_0005), REJECTION)

    assert _triggers(at_0005) == before
    with pytest.raises(IntegrityError, match="immutable"):
        _execute(at_0005, "UPDATE transcripts SET text = 'changed'")


def test_foreign_keys_hold_and_the_composite_key_is_still_enforced(at_0005):
    command.upgrade(config(at_0005), REJECTION)

    engine = connect(at_0005)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            other_case = connection.execute(text(
                "SELECT case_id FROM transcripts WHERE text = 'synthetic r1'")).scalar()
            foreign_version = connection.execute(text(
                "SELECT id FROM transcripts WHERE text = 'synthetic v1'")).scalar()
            connection.execute(text("DELETE FROM fir_drafts WHERE case_id = :case"),
                               {"case": other_case})
            with pytest.raises(IntegrityError):
                connection.execute(text(
                    "INSERT INTO fir_drafts (id, case_id, content, status, created_at, updated_at, "
                    "source_transcript_id, rejected_by) VALUES "
                    "(:id, :case, 'x', 'DRAFT', :now, :now, :source, NULL)"
                ), {"id": _hex(), "case": other_case, "now": NOW, "source": foreign_version})
            connection.rollback()
    finally:
        engine.dispose()


def test_upgrade_stops_when_a_trigger_is_missing(at_0005):
    _execute(at_0005, "DROP TRIGGER case_people_reject_provenance_update")
    before = schema(at_0005), _all_rows(at_0005)

    with pytest.raises(RuntimeError, match="triggers are not all present before"):
        command.upgrade(config(at_0005), REJECTION)

    assert (schema(at_0005), _all_rows(at_0005)) == before
    assert revision(at_0005) == [PEOPLE]


def test_failure_part_way_rolls_the_upgrade_back(at_0005, monkeypatch):
    before = schema(at_0005), _all_rows(at_0005), revision(at_0005)
    original = Operations.add_column

    def add_then_fail(self, table_name, column, **kwargs):
        original(self, table_name, column, **kwargs)
        raise RuntimeError("synthetic failure")  # after the column was added

    monkeypatch.setattr(Operations, "add_column", add_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(config(at_0005), REJECTION)

    assert (schema(at_0005), _all_rows(at_0005), revision(at_0005)) == before

    monkeypatch.undo()
    command.upgrade(config(at_0005), REJECTION)
    assert revision(at_0005) == [REJECTION]


def test_repeated_upgrade_to_head_changes_nothing(at_0005):
    command.upgrade(config(at_0005), "head")
    before = schema(at_0005), _all_rows(at_0005)

    command.upgrade(config(at_0005), "head")

    assert (schema(at_0005), _all_rows(at_0005)) == before


def test_model_matches_the_migrated_fir_drafts_table(at_0005, tmp_path):
    """
    At 0006 the table is the model's table without the columns 0007 and 0008
    add (the complete match at head is in test_approval_time_migration.py).
    """
    from database import Base
    from models import models  # noqa: F401

    command.upgrade(config(at_0005), REJECTION)
    reference = tmp_path / "reference.db"
    engine = connect(reference)
    Base.metadata.create_all(engine)
    engine.dispose()

    migrated = without_version_table(schema(at_0005))["tables"]["fir_drafts"]
    modelled = schema(reference)["tables"]["fir_drafts"]
    assert [c[0] for c in modelled["columns"][-5:]] == [  # 0007, 0008, 0009
        "rejection_reason", "approved_at",
        "reviewed_by_officer_id", "approved_by_officer_id", "rejected_by_officer_id"]
    assert migrated == {**modelled, "columns": modelled["columns"][:-5]}


# --- Downgrade ----------------------------------------------------------------------

def test_downgrade_without_rejection_names_restores_0005(at_0005, tmp_path):
    rows_at_0005 = _all_rows(at_0005)
    reference = tmp_path / "reference.db"
    command.upgrade(config(reference), PEOPLE)

    command.upgrade(config(at_0005), REJECTION)
    command.downgrade(config(at_0005), PEOPLE)

    assert revision(at_0005) == [PEOPLE]
    assert _all_rows(at_0005) == rows_at_0005
    assert schema(at_0005)["tables"] == schema(reference)["tables"]
    assert _triggers(at_0005) == _triggers(reference)

    # ... and upgrades again cleanly
    command.upgrade(config(at_0005), REJECTION)
    assert revision(at_0005) == [REJECTION]


def test_downgrade_refuses_and_changes_nothing_when_a_rejecter_is_named(at_0005):
    command.upgrade(config(at_0005), REJECTION)
    _execute(at_0005, "UPDATE fir_drafts SET rejected_by = 'Synthetic Rejecter' "
                      "WHERE status = 'REJECTED'")
    before = schema(at_0005), _all_rows(at_0005)

    with pytest.raises(RuntimeError, match="Refusing to downgrade: 1 draft"):
        command.downgrade(config(at_0005), PEOPLE)

    assert (schema(at_0005), _all_rows(at_0005)) == before
    assert revision(at_0005) == [REJECTION]


def test_downgrade_refuses_on_sqlite_without_drop_column(at_0005, monkeypatch):
    command.upgrade(config(at_0005), REJECTION)
    before = schema(at_0005), _all_rows(at_0005)

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
    with pytest.raises(RuntimeError, match="cannot drop columns"):
        command.downgrade(config(at_0005), PEOPLE)

    assert (schema(at_0005), _all_rows(at_0005)) == before
    assert revision(at_0005) == [REJECTION]


def test_refusal_message_contains_no_officer_name(at_0005):
    command.upgrade(config(at_0005), REJECTION)
    _execute(at_0005, "UPDATE fir_drafts SET rejected_by = 'Zubeida Synthetic'")

    with pytest.raises(RuntimeError) as raised:
        command.downgrade(config(at_0005), PEOPLE)

    assert "Zubeida" not in str(raised.value)
