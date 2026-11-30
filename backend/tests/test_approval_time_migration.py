"""
Migration 0008_approval_time: ``fir_drafts.approved_at``.

Every database here is a new SQLite file under pytest's temporary directory
(migration_support refuses a path inside the repository). All data is
synthetic. The application database is never opened.
"""

import inspect as pyinspect
import sqlite3
import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from migration_support import (
    APPROVAL_TIME, BACKEND_DIR, HEAD, INTAKE_TRIGGERS, REVIEW_TRIGGERS, SEGMENT_TRIGGERS, OFFICER_AUTH, OFFICER_TRIGGERS, REASON, REJECTION, config, connect, objects, revision,
    schema, without_version_table,
)

CREATED = datetime(2026, 1, 1, 9, 0, 0)
UPDATED = datetime(2026, 1, 2, 10, 30, 0)  # differs from CREATED, so a copy would be visible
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
    return script.get_revision(APPROVAL_TIME).module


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


def _columns(path):
    return [c[0] for c in schema(path)["tables"]["fir_drafts"]["columns"]]


@pytest.fixture()
def at_0007(tmp_path):
    """
    A database at 0007 holding synthetic data of every kind: an APPROVED draft
    naming its approver and an approval note (no approval time was ever
    stored), a REJECTED draft with a reason, and a REVIEWED draft; one case
    has two transcript versions, entities and a person with a role. Every
    draft has distinct created_at and updated_at values, so a copy of either
    into approved_at would be visible.
    """
    path = tmp_path / "at_0007.db"
    command.upgrade(config(path), REASON)
    engine = connect(path)
    with engine.begin() as connection:
        approved, rejected, reviewed = _hex(), _hex(), _hex()
        for case_id, status in ((approved, "APPROVED"), (rejected, "REJECTED"),
                                (reviewed, "REVIEWED")):
            connection.execute(text(
                "INSERT INTO cases (id, language, status, created_at, updated_at) "
                "VALUES (:id, 'ENGLISH', :status, :created, :updated)"),
                {"id": case_id, "status": status, "created": CREATED, "updated": UPDATED})
        v1, v2, a1, r1 = _hex(), _hex(), _hex(), _hex()
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
            "identity_assurance, created_at) VALUES "
            "(:v1, :rejected, 1, NULL, 'ASR_ORIGINAL', 'synthetic v1', NULL, :now), "
            "(:v2, :rejected, 2, :v1, 'HUMAN_CORRECTION', 'synthetic v2', 'UNAUTHENTICATED', :now), "
            "(:a1, :approved, 1, NULL, 'ASR_ORIGINAL', 'synthetic a1', NULL, :now), "
            "(:r1, :reviewed, 1, NULL, 'ASR_ORIGINAL', 'synthetic r1', NULL, :now)"
        ), {"v1": v1, "v2": v2, "a1": a1, "r1": r1, "rejected": rejected, "approved": approved,
            "reviewed": reviewed, "now": CREATED})
        connection.execute(text(
            "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, "
            "raw_entities, created_at, updated_at, source_transcript_id, extracted_at) VALUES "
            "(:id, :case, '[\"Synthetic Person\"]', '[]', '[]', 'synthetic', NULL, :now, :now, :v2, :now)"
        ), {"id": _hex(), "case": rejected, "now": CREATED, "v2": v2})
        connection.execute(text(
            "INSERT INTO fir_drafts (id, case_id, content, status, officer_notes, reviewed_by, "
            "approved_by, created_at, updated_at, source_transcript_id, rejected_by, "
            "rejection_reason) VALUES "
            "(:a, :approved, 'synthetic draft 1', 'APPROVED', 'Approved: synthetic.', "
            "'Synthetic Reviewer', 'Synthetic Approver', :created, :updated, :a1, NULL, NULL), "
            "(:b, :rejected, 'synthetic draft 2', 'REJECTED', 'Rejected: synthetic.', "
            "'Synthetic Reviewer', NULL, :created, :updated, :v2, 'Synthetic Rejecter', "
            "'Synthetic reason.'), "
            "(:c, :reviewed, 'synthetic draft 3', 'REVIEWED', NULL, 'Synthetic Reviewer', NULL, "
            ":created, :updated, :r1, NULL, NULL)"
        ), {"a": _hex(), "b": _hex(), "c": _hex(), "approved": approved, "rejected": rejected,
            "reviewed": reviewed, "created": CREATED, "updated": UPDATED, "v2": v2, "a1": a1,
            "r1": r1})
        person = _hex()
        connection.execute(text(
            "INSERT INTO case_people (id, case_id, name, origin, extracted_from_transcript_id, "
            "confirmed_against_transcript_id, confirmed_at, confirmed_by_label, created_at, "
            "updated_at) VALUES (:id, :case, 'Synthetic Person', 'EXTRACTED', :v2, :v2, :now, "
            "'Synthetic Desk', :now, :now)"
        ), {"id": person, "case": rejected, "v2": v2, "now": CREATED})
        connection.execute(text(
            "INSERT INTO case_person_roles (id, person_id, role, created_at) "
            "VALUES (:id, :person, 'WITNESS', :now)"), {"id": _hex(), "person": person, "now": CREATED})
    engine.dispose()
    return path


# --- Revision ------------------------------------------------------------------------

def test_revision_follows_0007_is_head_and_fits_the_version_table():
    module = _migration_module()
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    assert module.revision == APPROVAL_TIME == "0008_approval_time"
    assert module.down_revision == script.get_revision(REASON).revision
    # 0009_officer_auth follows it (test_officer_auth_migration.py)
    assert script.get_revision(OFFICER_AUTH).down_revision == APPROVAL_TIME
    assert script.get_heads() == [HEAD]
    assert len(module.revision) <= 32


def test_revision_is_sqlite_only_and_does_not_import_the_models():
    module = _migration_module()
    source = pyinspect.getsource(module)

    assert "from models" not in source and "import models" not in source
    assert pyinspect.getsource(module.upgrade).split("\n")[1].strip() == "_require_sqlite()"
    assert pyinspect.getsource(module.downgrade).split("\n")[5].strip() == "_require_sqlite()"


@pytest.mark.parametrize("step", ["upgrade", "downgrade"])
def test_another_database_type_is_refused_before_anything_is_done(monkeypatch, step):
    module = _migration_module()
    calls = []

    class _Op:
        @staticmethod
        def get_bind():
            calls.append("get_bind")
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        def __getattr__(self, name):
            raise AssertionError(f"op.{name} used on an unsupported database")

    monkeypatch.setattr(module, "op", _Op())
    with pytest.raises(RuntimeError, match="SQLite only. Nothing was changed."):
        getattr(module, step)()
    assert calls == ["get_bind"]


def test_upgrade_uses_add_column_only_and_backfills_nothing():
    """No table rebuild and no data statement: nothing can be copied into the column."""
    source = pyinspect.getsource(_migration_module().upgrade)

    assert "op.add_column" in source
    for forbidden in ("create_table", "drop_table", "rename_table", "batch_alter_table",
                      "op.execute", "UPDATE", "bulk_insert"):
        assert forbidden not in source


# --- Upgrade ------------------------------------------------------------------------

def test_upgrade_adds_exactly_the_nullable_approved_at_column(at_0007):
    before = schema(at_0007)["tables"]["fir_drafts"]["columns"]

    command.upgrade(config(at_0007), APPROVAL_TIME)

    after = schema(at_0007)["tables"]["fir_drafts"]["columns"]
    assert revision(at_0007) == [APPROVAL_TIME]
    assert after[:len(before)] == before
    assert [(c[0], c[1], c[2], c[3], c[4]) for c in after[len(before):]] == [
        ("approved_at", "DATETIME", True, None, 0)]


def test_upgrade_changes_only_the_fir_drafts_table(at_0007):
    before = objects(at_0007)
    tables_before = schema(at_0007)["tables"]

    command.upgrade(config(at_0007), APPROVAL_TIME)

    after = objects(at_0007)
    changed = {key for key in before if "alembic_version" not in key[1] and before[key] != after[key]}
    assert changed == {("table", "fir_drafts")}
    assert set(after) == set(before)
    tables_after = schema(at_0007)["tables"]
    for table in TABLES:
        for part in ("indexes", "foreign_keys", "unique", "checks"):
            assert tables_after[table][part] == tables_before[table][part], (table, part)
        if table != "fir_drafts":
            assert tables_after[table] == tables_before[table], table


def test_existing_rows_are_preserved_and_approved_at_stays_null(at_0007):
    """Even the APPROVED draft gets NULL: no time is copied from updated_at or created_at."""
    before = _all_rows(at_0007)

    command.upgrade(config(at_0007), APPROVAL_TIME)

    after = _all_rows(at_0007)
    for table in TABLES:
        if table != "fir_drafts":
            assert after[table] == before[table], table
    assert [row[:-1] for row in after["fir_drafts"]] == before["fir_drafts"]
    assert [row[-1] for row in after["fir_drafts"]] == [None, None, None]

    engine = connect(at_0007)
    try:
        with engine.connect() as connection:
            approved = connection.execute(text(
                "SELECT approved_by, approved_at FROM fir_drafts WHERE status = 'APPROVED'")).one()
    finally:
        engine.dispose()
    assert tuple(approved) == ("Synthetic Approver", None)


def test_triggers_are_preserved_and_still_work(at_0007):
    before = _triggers(at_0007)
    assert {name for _kind, name in before} == TRIGGERS

    command.upgrade(config(at_0007), APPROVAL_TIME)

    assert _triggers(at_0007) == before
    with pytest.raises(IntegrityError, match="immutable"):
        _execute(at_0007, "UPDATE transcripts SET text = 'changed'")
    with pytest.raises(IntegrityError):
        _execute(at_0007, "UPDATE case_people SET origin = 'OFFICER_ADDED'")


def test_foreign_keys_hold_after_the_upgrade(at_0007):
    command.upgrade(config(at_0007), APPROVAL_TIME)

    engine = connect(at_0007)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    finally:
        engine.dispose()


def test_upgrade_stops_when_a_trigger_is_missing(at_0007):
    _execute(at_0007, "DROP TRIGGER transcripts_reject_update")
    before = schema(at_0007), _all_rows(at_0007)

    with pytest.raises(RuntimeError, match="triggers are not all present before"):
        command.upgrade(config(at_0007), APPROVAL_TIME)

    assert (schema(at_0007), _all_rows(at_0007)) == before
    assert revision(at_0007) == [REASON]


def test_upgrade_stops_on_a_foreign_key_violation(at_0007):
    engine = connect(at_0007, foreign_keys=False)
    try:
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO case_person_roles (id, person_id, role, created_at) "
                "VALUES (:id, :person, 'WITNESS', :now)"), {"id": _hex(), "person": _hex(), "now": CREATED})
    finally:
        engine.dispose()
    before = schema(at_0007), _all_rows(at_0007)

    with pytest.raises(RuntimeError, match="Foreign-key check before"):
        command.upgrade(config(at_0007), APPROVAL_TIME)

    assert (schema(at_0007), _all_rows(at_0007)) == before
    assert revision(at_0007) == [REASON]


def test_failure_part_way_rolls_the_upgrade_back(at_0007, monkeypatch):
    before = schema(at_0007), _all_rows(at_0007), revision(at_0007)
    original = Operations.add_column

    def add_then_fail(self, table_name, column, **kwargs):
        original(self, table_name, column, **kwargs)
        raise RuntimeError("synthetic failure")  # after the column was added

    monkeypatch.setattr(Operations, "add_column", add_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(config(at_0007), APPROVAL_TIME)

    assert (schema(at_0007), _all_rows(at_0007), revision(at_0007)) == before

    monkeypatch.undo()
    command.upgrade(config(at_0007), APPROVAL_TIME)
    assert revision(at_0007) == [APPROVAL_TIME]


def test_repeated_upgrade_to_head_changes_nothing(at_0007):
    command.upgrade(config(at_0007), "head")
    before = schema(at_0007), _all_rows(at_0007)

    command.upgrade(config(at_0007), "head")

    assert revision(at_0007) == [HEAD]
    assert (schema(at_0007), _all_rows(at_0007)) == before


def test_model_matches_the_migrated_fir_drafts_table(at_0007, tmp_path):
    from database import Base
    from models import models  # noqa: F401

    command.upgrade(config(at_0007), APPROVAL_TIME)
    reference = tmp_path / "reference.db"
    engine = connect(reference)
    Base.metadata.create_all(engine)
    engine.dispose()

    migrated = without_version_table(schema(at_0007))["tables"]["fir_drafts"]
    modelled = schema(reference)["tables"]["fir_drafts"]
    assert [c[0] for c in modelled["columns"][-3:]] == [  # added by 0009
        "reviewed_by_officer_id", "approved_by_officer_id", "rejected_by_officer_id"]
    assert migrated == {**modelled, "columns": modelled["columns"][:-3]}


def test_a_fresh_database_reaches_head_through_the_whole_chain(tmp_path):
    path = tmp_path / "fresh.db"

    command.upgrade(config(path), "head")

    assert revision(path) == [HEAD]
    assert _columns(path)[-4] == "approved_at"  # followed by the three 0009 columns
    assert {name for _kind, name in _triggers(path)} == TRIGGERS | OFFICER_TRIGGERS | INTAKE_TRIGGERS | SEGMENT_TRIGGERS | REVIEW_TRIGGERS


# --- Downgrade ----------------------------------------------------------------------

def test_downgrade_with_only_null_times_restores_0007_and_upgrades_again(at_0007, tmp_path):
    rows_at_0007 = _all_rows(at_0007)
    reference = tmp_path / "reference.db"
    command.upgrade(config(reference), REASON)

    command.upgrade(config(at_0007), APPROVAL_TIME)
    command.downgrade(config(at_0007), REASON)

    assert revision(at_0007) == [REASON]
    assert _all_rows(at_0007) == rows_at_0007
    assert schema(at_0007)["tables"] == schema(reference)["tables"]
    assert _triggers(at_0007) == _triggers(reference)

    # ... and upgrades again cleanly, still inventing nothing
    command.upgrade(config(at_0007), APPROVAL_TIME)
    assert revision(at_0007) == [APPROVAL_TIME]
    assert [row[-1] for row in _rows(at_0007, "fir_drafts")] == [None, None, None]


def test_downgrade_refuses_and_changes_nothing_when_an_approval_time_is_held(at_0007):
    command.upgrade(config(at_0007), APPROVAL_TIME)
    _execute(at_0007, "UPDATE fir_drafts SET approved_at = :when WHERE status = 'APPROVED'",
             {"when": datetime(2026, 11, 20, 4, 30, 0)})
    before = schema(at_0007), _all_rows(at_0007)

    with pytest.raises(RuntimeError, match="Refusing to downgrade: 1 draft"):
        command.downgrade(config(at_0007), REASON)

    assert (schema(at_0007), _all_rows(at_0007)) == before
    assert revision(at_0007) == [APPROVAL_TIME]


def test_downgrade_refuses_on_sqlite_without_drop_column(at_0007, monkeypatch):
    command.upgrade(config(at_0007), APPROVAL_TIME)
    before = schema(at_0007), _all_rows(at_0007)

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
    with pytest.raises(RuntimeError, match="cannot drop columns"):
        command.downgrade(config(at_0007), REASON)

    assert (schema(at_0007), _all_rows(at_0007)) == before
    assert revision(at_0007) == [APPROVAL_TIME]


def test_failure_part_way_rolls_the_downgrade_back(at_0007, monkeypatch):
    command.upgrade(config(at_0007), APPROVAL_TIME)
    before = schema(at_0007), _all_rows(at_0007), revision(at_0007)
    original = Operations.drop_column

    def drop_then_fail(self, table_name, column_name, **kwargs):
        original(self, table_name, column_name, **kwargs)
        raise RuntimeError("synthetic failure")  # after the column was dropped

    monkeypatch.setattr(Operations, "drop_column", drop_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.downgrade(config(at_0007), REASON)

    assert (schema(at_0007), _all_rows(at_0007), revision(at_0007)) == before


def test_downgrade_to_0006_passes_through_0007(at_0007):
    """The chain still runs back past 0007 (whose own guard then applies)."""
    command.upgrade(config(at_0007), APPROVAL_TIME)
    _execute(at_0007, "UPDATE fir_drafts SET rejection_reason = NULL")

    command.downgrade(config(at_0007), REJECTION)

    assert revision(at_0007) == [REJECTION]
    assert "approved_at" not in _columns(at_0007)
    assert "rejection_reason" not in _columns(at_0007)
