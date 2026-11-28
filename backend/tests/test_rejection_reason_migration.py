"""
Migration 0007_rejection_reason: ``fir_drafts.rejection_reason``.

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
    APPROVAL_TIME, BACKEND_DIR, HEAD, INTAKE_TRIGGERS, REVIEW_TRIGGERS, SEGMENT_TRIGGERS, OFFICER_TRIGGERS, PEOPLE, REASON, REJECTION, config, connect, objects, revision, schema,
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
SYNTHETIC_REASON = "Zubeida synthetic reason: the place is incomplete."


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(REASON).module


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
def at_0006(tmp_path):
    """
    A database at 0006 holding synthetic data of every kind: a case with two
    transcript versions, entities, a REJECTED draft whose officer_notes hold
    the rejection reason (as before 0007) and which names its reviewer and
    rejecting officer, and a person with a role; a case with an APPROVED draft
    that was rejected earlier and whose notes are an approval note; and a
    case with a REVIEWED draft without notes.
    """
    path = tmp_path / "at_0006.db"
    command.upgrade(config(path), REJECTION)
    engine = connect(path)
    with engine.begin() as connection:
        rejected, approved, reviewed = _hex(), _hex(), _hex()
        for case_id, status in ((rejected, "REJECTED"), (approved, "APPROVED"),
                                (reviewed, "REVIEWED")):
            connection.execute(text(
                "INSERT INTO cases (id, language, status, created_at, updated_at) "
                "VALUES (:id, 'ENGLISH', :status, :now, :now)"),
                {"id": case_id, "status": status, "now": NOW})
        v1, v2, a1, r1 = _hex(), _hex(), _hex(), _hex()
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
            "identity_assurance, created_at) VALUES "
            "(:v1, :rejected, 1, NULL, 'ASR_ORIGINAL', 'synthetic v1', NULL, :now), "
            "(:v2, :rejected, 2, :v1, 'HUMAN_CORRECTION', 'synthetic v2', 'UNAUTHENTICATED', :now), "
            "(:a1, :approved, 1, NULL, 'ASR_ORIGINAL', 'synthetic a1', NULL, :now), "
            "(:r1, :reviewed, 1, NULL, 'ASR_ORIGINAL', 'synthetic r1', NULL, :now)"
        ), {"v1": v1, "v2": v2, "a1": a1, "r1": r1, "rejected": rejected, "approved": approved,
            "reviewed": reviewed, "now": NOW})
        connection.execute(text(
            "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, "
            "raw_entities, created_at, updated_at, source_transcript_id, extracted_at) VALUES "
            "(:id, :case, '[\"Synthetic Person\"]', '[]', '[]', 'synthetic', NULL, :now, :now, :v2, :now)"
        ), {"id": _hex(), "case": rejected, "now": NOW, "v2": v2})
        connection.execute(text(
            "INSERT INTO fir_drafts (id, case_id, content, status, officer_notes, reviewed_by, "
            "approved_by, created_at, updated_at, source_transcript_id, rejected_by) VALUES "
            "(:a, :rejected, 'synthetic draft', 'REJECTED', 'Rejected: synthetic.', "
            "'Synthetic Reviewer', NULL, :now, :now, :v2, 'Synthetic Rejecter'), "
            "(:b, :approved, 'synthetic draft 2', 'APPROVED', 'Approved: synthetic.', "
            "'Synthetic Reviewer', 'Synthetic Approver', :now, :now, :a1, 'Synthetic Rejecter'), "
            "(:c, :reviewed, 'synthetic draft 3', 'REVIEWED', NULL, 'Synthetic Reviewer', NULL, "
            ":now, :now, :r1, NULL)"
        ), {"a": _hex(), "b": _hex(), "c": _hex(), "rejected": rejected, "approved": approved,
            "reviewed": reviewed, "now": NOW, "v2": v2, "a1": a1, "r1": r1})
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

def test_revision_follows_0006_and_fits_the_version_table():
    module = _migration_module()
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    assert module.revision == REASON == "0007_rejection_reason"
    assert module.down_revision == script.get_revision(REJECTION).revision
    # 0008_approval_time follows it (test_approval_time_migration.py)
    assert script.get_revision(APPROVAL_TIME).down_revision == REASON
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


def test_upgrade_uses_add_column_only():
    """No table rebuild: no create, drop, rename or batch operation."""
    source = pyinspect.getsource(_migration_module().upgrade)

    assert "op.add_column" in source
    for forbidden in ("create_table", "drop_table", "rename_table", "batch_alter_table", "op.execute"):
        assert forbidden not in source


# --- Upgrade ------------------------------------------------------------------------

def test_upgrade_adds_exactly_the_rejection_reason_column(at_0006):
    before = schema(at_0006)["tables"]["fir_drafts"]["columns"]

    command.upgrade(config(at_0006), REASON)

    after = schema(at_0006)["tables"]["fir_drafts"]["columns"]
    assert revision(at_0006) == [REASON]
    assert after[:len(before)] == before
    assert [(c[0], c[1], c[2], c[3], c[4]) for c in after[len(before):]] == [
        ("rejection_reason", "TEXT", True, None, 0)]


def test_upgrade_changes_only_the_fir_drafts_table(at_0006):
    before = objects(at_0006)
    tables_before = schema(at_0006)["tables"]

    command.upgrade(config(at_0006), REASON)

    after = objects(at_0006)
    changed = {key for key in before if "alembic_version" not in key[1] and before[key] != after[key]}
    assert changed == {("table", "fir_drafts")}
    assert set(after) == set(before)
    tables_after = schema(at_0006)["tables"]
    for table in TABLES:
        for part in ("indexes", "foreign_keys", "unique", "checks"):
            assert tables_after[table][part] == tables_before[table][part], (table, part)
        if table != "fir_drafts":
            assert tables_after[table] == tables_before[table], table


def test_existing_rows_are_preserved_and_no_reason_is_inferred_from_notes(at_0006):
    before = _all_rows(at_0006)

    command.upgrade(config(at_0006), REASON)

    after = _all_rows(at_0006)
    for table in TABLES:
        if table != "fir_drafts":
            assert after[table] == before[table], table
    # Every draft keeps its values (officer_notes and rejected_by included);
    # rejection_reason is NULL, never copied from officer_notes
    assert [row[:-1] for row in after["fir_drafts"]] == before["fir_drafts"]
    assert [row[-1] for row in after["fir_drafts"]] == [None, None, None]


def test_triggers_are_preserved_and_still_work(at_0006):
    before = _triggers(at_0006)
    assert {name for _kind, name in before} == TRIGGERS

    command.upgrade(config(at_0006), REASON)

    assert _triggers(at_0006) == before
    with pytest.raises(IntegrityError, match="immutable"):
        _execute(at_0006, "UPDATE transcripts SET text = 'changed'")
    with pytest.raises(IntegrityError):
        _execute(at_0006, "UPDATE case_people SET origin = 'OFFICER_ADDED'")


def test_foreign_keys_hold_and_the_composite_key_is_still_enforced(at_0006):
    command.upgrade(config(at_0006), REASON)

    engine = connect(at_0006)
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
                    "source_transcript_id, rejected_by, rejection_reason) VALUES "
                    "(:id, :case, 'x', 'DRAFT', :now, :now, :source, NULL, NULL)"
                ), {"id": _hex(), "case": other_case, "now": NOW, "source": foreign_version})
            connection.rollback()
    finally:
        engine.dispose()


def test_upgrade_stops_when_a_trigger_is_missing(at_0006):
    _execute(at_0006, "DROP TRIGGER transcripts_reject_update")
    before = schema(at_0006), _all_rows(at_0006)

    with pytest.raises(RuntimeError, match="triggers are not all present before"):
        command.upgrade(config(at_0006), REASON)

    assert (schema(at_0006), _all_rows(at_0006)) == before
    assert revision(at_0006) == [REJECTION]


def test_upgrade_stops_on_a_foreign_key_violation(at_0006):
    _execute(at_0006, "PRAGMA foreign_keys=OFF")
    engine = connect(at_0006)
    try:
        with engine.begin() as connection:
            connection.execute(text("PRAGMA foreign_keys=OFF"))
            connection.execute(text(
                "INSERT INTO case_person_roles (id, person_id, role, created_at) "
                "VALUES (:id, :person, 'WITNESS', :now)"), {"id": _hex(), "person": _hex(), "now": NOW})
    finally:
        engine.dispose()
    before = schema(at_0006), _all_rows(at_0006)

    with pytest.raises(RuntimeError, match="Foreign-key check before"):
        command.upgrade(config(at_0006), REASON)

    assert (schema(at_0006), _all_rows(at_0006)) == before
    assert revision(at_0006) == [REJECTION]


def test_failure_part_way_rolls_the_upgrade_back(at_0006, monkeypatch):
    before = schema(at_0006), _all_rows(at_0006), revision(at_0006)
    original = Operations.add_column

    def add_then_fail(self, table_name, column, **kwargs):
        original(self, table_name, column, **kwargs)
        raise RuntimeError("synthetic failure")  # after the column was added

    monkeypatch.setattr(Operations, "add_column", add_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(config(at_0006), REASON)

    assert (schema(at_0006), _all_rows(at_0006), revision(at_0006)) == before

    monkeypatch.undo()
    command.upgrade(config(at_0006), REASON)
    assert revision(at_0006) == [REASON]


def test_repeated_upgrade_to_head_changes_nothing(at_0006):
    command.upgrade(config(at_0006), "head")
    before = schema(at_0006), _all_rows(at_0006)

    command.upgrade(config(at_0006), "head")

    assert revision(at_0006) == [HEAD]
    assert (schema(at_0006), _all_rows(at_0006)) == before


def test_model_matches_the_migrated_fir_drafts_table(at_0006, tmp_path):
    """
    At 0007 the table is the model's table without the one column 0008 adds
    (the complete match at head is in test_approval_time_migration.py).
    """
    from database import Base
    from models import models  # noqa: F401

    command.upgrade(config(at_0006), REASON)
    reference = tmp_path / "reference.db"
    engine = connect(reference)
    Base.metadata.create_all(engine)
    engine.dispose()

    migrated = without_version_table(schema(at_0006))["tables"]["fir_drafts"]
    modelled = schema(reference)["tables"]["fir_drafts"]
    assert modelled["columns"][-4][0] == "approved_at"  # added by 0008, then three by 0009
    assert migrated == {**modelled, "columns": modelled["columns"][:-4]}


def test_a_fresh_database_reaches_head_through_the_whole_chain(tmp_path):
    path = tmp_path / "fresh.db"

    command.upgrade(config(path), "head")

    assert revision(path) == [HEAD]
    assert "rejection_reason" in [c[0] for c in schema(path)["tables"]["fir_drafts"]["columns"]]
    assert {name for _kind, name in _triggers(path)} == TRIGGERS | OFFICER_TRIGGERS | INTAKE_TRIGGERS | SEGMENT_TRIGGERS | REVIEW_TRIGGERS


# --- Downgrade ----------------------------------------------------------------------

def test_downgrade_without_reasons_restores_0006(at_0006, tmp_path):
    rows_at_0006 = _all_rows(at_0006)
    reference = tmp_path / "reference.db"
    command.upgrade(config(reference), REJECTION)

    command.upgrade(config(at_0006), REASON)
    command.downgrade(config(at_0006), REJECTION)

    assert revision(at_0006) == [REJECTION]
    assert _all_rows(at_0006) == rows_at_0006
    assert schema(at_0006)["tables"] == schema(reference)["tables"]
    assert _triggers(at_0006) == _triggers(reference)

    # ... and upgrades again cleanly
    command.upgrade(config(at_0006), REASON)
    assert revision(at_0006) == [REASON]


def test_downgrade_refuses_and_changes_nothing_when_a_reason_is_held(at_0006):
    command.upgrade(config(at_0006), REASON)
    _execute(at_0006, "UPDATE fir_drafts SET rejection_reason = :reason WHERE status = 'REJECTED'",
             {"reason": SYNTHETIC_REASON})
    before = schema(at_0006), _all_rows(at_0006)

    with pytest.raises(RuntimeError, match="Refusing to downgrade: 1 draft"):
        command.downgrade(config(at_0006), REJECTION)

    assert (schema(at_0006), _all_rows(at_0006)) == before
    assert revision(at_0006) == [REASON]


def test_downgrade_refuses_on_sqlite_without_drop_column(at_0006, monkeypatch):
    command.upgrade(config(at_0006), REASON)
    before = schema(at_0006), _all_rows(at_0006)

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
    with pytest.raises(RuntimeError, match="cannot drop columns"):
        command.downgrade(config(at_0006), REJECTION)

    assert (schema(at_0006), _all_rows(at_0006)) == before
    assert revision(at_0006) == [REASON]


def test_failure_part_way_rolls_the_downgrade_back(at_0006, monkeypatch):
    command.upgrade(config(at_0006), REASON)
    before = schema(at_0006), _all_rows(at_0006), revision(at_0006)
    original = Operations.drop_column

    def drop_then_fail(self, table_name, column_name, **kwargs):
        original(self, table_name, column_name, **kwargs)
        raise RuntimeError("synthetic failure")  # after the column was dropped

    monkeypatch.setattr(Operations, "drop_column", drop_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.downgrade(config(at_0006), REJECTION)

    assert (schema(at_0006), _all_rows(at_0006), revision(at_0006)) == before


def test_refusal_message_contains_no_reason_text(at_0006):
    command.upgrade(config(at_0006), REASON)
    _execute(at_0006, "UPDATE fir_drafts SET rejection_reason = :reason", {"reason": SYNTHETIC_REASON})

    with pytest.raises(RuntimeError) as raised:
        command.downgrade(config(at_0006), REJECTION)

    assert "Zubeida" not in str(raised.value)
    assert "incomplete" not in str(raised.value)


def test_downgrade_to_0005_passes_through_0006(at_0006):
    """The chain still runs back past 0006 (whose own guard then applies)."""
    command.upgrade(config(at_0006), REASON)
    _execute(at_0006, "UPDATE fir_drafts SET rejected_by = NULL")

    command.downgrade(config(at_0006), PEOPLE)

    assert revision(at_0006) == [PEOPLE]
    assert "rejected_by" not in [c[0] for c in schema(at_0006)["tables"]["fir_drafts"]["columns"]]
