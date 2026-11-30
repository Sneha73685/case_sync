"""
Migration 0010_processing_status: four nullable processing columns on cases.

Every database here is a new SQLite file under pytest's temporary directory
(migration_support refuses a path inside the repository). All data is
synthetic. The application database is never opened.
"""

import inspect as pyinspect
import sqlite3
import uuid
from datetime import datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from migration_support import (
    BACKEND_DIR, HEAD, OFFICER_AUTH, PROCESSING_STATUS, UPLOAD_INTAKE, config, connect, objects, revision, schema,
    without_version_table,
)

CREATED = datetime(2026, 1, 1, 9, 0, 0)
UPDATED = datetime(2026, 1, 2, 10, 30, 0)
TABLES = ("cases", "transcripts", "entities", "fir_drafts", "case_people", "case_person_roles",
          "officers", "officer_sessions")
COLUMNS = ["processing_status", "processing_error_code", "processing_updated_at",
           "processing_attempts"]
STATUSES = ["queued", "transcribing", "extracting", "ready", "failed"]
SCRYPT_LIKE = "scrypt$65536$8$1$c2FsdHNhbHRzYWx0c2FsdA==$a2V5"  # format only; matches no password


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(PROCESSING_STATUS).module


def _rows(path, table):
    engine = connect(path)
    try:
        with engine.connect() as connection:
            return sorted(tuple(row) for row in connection.execute(text(f"SELECT * FROM {table}")))
    finally:
        engine.dispose()


def _all_rows(path):
    return {table: _rows(path, table) for table in TABLES}


def _execute(path, statement, params=None):
    engine = connect(path)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), params or {})
    finally:
        engine.dispose()


def _case_columns(path):
    return [c[0] for c in schema(path)["tables"]["cases"]["columns"]]


@pytest.fixture()
def at_0009(tmp_path):
    """
    A database at 0009 holding synthetic data of every kind: a registered
    case with a transcript, entities, an authenticated review and a person
    with a role; an audio-first case with a transcript only; a registered
    case without a recording; an officer and a session.
    """
    path = tmp_path / "at_0009.db"
    command.upgrade(config(path), OFFICER_AUTH)
    engine = connect(path)
    with engine.begin() as connection:
        officer = _hex()
        connection.execute(text(
            "INSERT INTO officers (id, badge_id, name, police_station, password_hash, is_active, "
            "failed_login_count, created_at, updated_at) VALUES "
            "(:id, 'MIG-10', 'Synthetic Officer', 'Synthetic Station', :hash, 1, 0, :now, :now)"),
            {"id": officer, "hash": SCRYPT_LIKE, "now": CREATED})
        connection.execute(text(
            "INSERT INTO officer_sessions (id, officer_id, token_hash, created_at, last_seen_at, "
            "expires_at) VALUES (:id, :officer, :hash, :now, :now, :later)"),
            {"id": _hex(), "officer": officer, "hash": "c" * 64, "now": CREATED,
             "later": CREATED + timedelta(hours=12)})

        registered, audio_first, no_recording = _hex(), _hex(), _hex()
        connection.execute(text(
            "INSERT INTO cases (id, language, status, created_at, updated_at, police_station, "
            "complainant_name, registered_at) VALUES "
            "(:a, 'ENGLISH', 'REVIEWED', :c, :u, 'Synthetic P.S.', 'Synthetic Person', :c), "
            "(:b, 'HINDI', 'DRAFT', :c, :u, NULL, NULL, NULL), "
            "(:n, 'ENGLISH', 'DRAFT', :c, :u, 'Synthetic P.S.', 'Another Person', :c)"),
            {"a": registered, "b": audio_first, "n": no_recording, "c": CREATED, "u": UPDATED})
        t1, t2 = _hex(), _hex()
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
            "identity_assurance, created_at) VALUES "
            "(:t1, :a, 1, NULL, 'ASR_ORIGINAL', 'synthetic a', NULL, :now), "
            "(:t2, :b, 1, NULL, 'ASR_ORIGINAL', 'synthetic b', NULL, :now)"),
            {"t1": t1, "t2": t2, "a": registered, "b": audio_first, "now": CREATED})
        connection.execute(text(
            "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, "
            "raw_entities, created_at, updated_at, source_transcript_id, extracted_at) VALUES "
            "(:id, :case, '[\"Synthetic Person\"]', '[]', '[]', 'synthetic', NULL, :now, :now, :t1, :now)"
        ), {"id": _hex(), "case": registered, "now": CREATED, "t1": t1})
        connection.execute(text(
            "INSERT INTO fir_drafts (id, case_id, content, status, reviewed_by, created_at, "
            "updated_at, source_transcript_id, reviewed_by_officer_id) VALUES "
            "(:id, :case, 'synthetic draft', 'REVIEWED', 'Synthetic Officer (MIG-10)', :c, :u, :t1, "
            ":officer)"),
            {"id": _hex(), "case": registered, "c": CREATED, "u": UPDATED, "t1": t1,
             "officer": officer})
        person = _hex()
        connection.execute(text(
            "INSERT INTO case_people (id, case_id, name, origin, extracted_from_transcript_id, "
            "created_at, updated_at) VALUES (:id, :case, 'Synthetic Person', 'EXTRACTED', :t1, "
            ":now, :now)"), {"id": person, "case": registered, "t1": t1, "now": CREATED})
        connection.execute(text(
            "INSERT INTO case_person_roles (id, person_id, role, created_at) "
            "VALUES (:id, :person, 'WITNESS', :now)"), {"id": _hex(), "person": person, "now": CREATED})
    engine.dispose()
    return path


@pytest.fixture()
def at_0010(at_0009):
    command.upgrade(config(at_0009), PROCESSING_STATUS)
    return at_0009


# --- Revision ------------------------------------------------------------------------

def test_revision_follows_0009_and_fits_the_version_table():
    module = _migration_module()
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    assert module.revision == PROCESSING_STATUS == "0010_processing_status"
    assert module.down_revision == script.get_revision(OFFICER_AUTH).revision
    # 0011_upload_intake follows it (test_upload_intake_migration.py)
    assert script.get_revision(UPLOAD_INTAKE).down_revision == PROCESSING_STATUS
    assert script.get_heads() == [HEAD]
    assert len(module.revision) <= 32  # alembic_version.version_num is VARCHAR(32)


def test_revision_does_not_import_the_models():
    source = pyinspect.getsource(_migration_module())
    assert "import models" not in source and "from models" not in source


# --- Upgrade -------------------------------------------------------------------------

def test_upgrade_appends_four_nullable_columns_to_cases_only(at_0009):
    before = schema(at_0009)

    command.upgrade(config(at_0009), PROCESSING_STATUS)

    after = schema(at_0009)
    assert _case_columns(at_0009)[-4:] == COLUMNS
    added = {c[0]: c for c in after["tables"]["cases"]["columns"] if c[0] in COLUMNS}
    # (name, declared type, nullable, default, primary key): nullable, no default
    assert added == {
        "processing_status": ("processing_status", "VARCHAR(16)", True, None, 0),
        "processing_error_code": ("processing_error_code", "VARCHAR(64)", True, None, 0),
        "processing_updated_at": ("processing_updated_at", "DATETIME", True, None, 0),
        "processing_attempts": ("processing_attempts", "INTEGER", True, None, 0),
    }
    # The earlier columns of cases are exactly as they were
    assert after["tables"]["cases"]["columns"][:-4] == before["tables"]["cases"]["columns"]
    # Every other table, index and trigger is untouched
    for table in TABLES:
        if table != "cases":
            assert after["tables"][table] == before["tables"][table], table
    changed = {key for key in before["objects"] if before["objects"][key] != after["objects"].get(key)}
    assert changed == {("table", "cases")}
    assert set(after["objects"]) - set(before["objects"]) == set()
    assert revision(at_0009) == [PROCESSING_STATUS]


def test_upgrade_keeps_every_row_and_leaves_existing_cases_null(at_0009):
    before = _all_rows(at_0009)

    command.upgrade(config(at_0009), PROCESSING_STATUS)

    after = _all_rows(at_0009)
    for table in TABLES:
        if table != "cases":
            assert after[table] == before[table], table
    assert [row[:-4] for row in after["cases"]] == before["cases"]
    # Every existing case, with or without a transcript or entities: all NULL
    assert [row[-4:] for row in after["cases"]] == [(None, None, None, None)] * 3


def test_upgrade_keeps_foreign_keys_and_triggers_working(at_0010):
    engine = connect(at_0010)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar() == "ok"
            with pytest.raises(IntegrityError, match="immutable"):
                connection.execute(text("UPDATE transcripts SET text = 'changed'"))
            connection.rollback()
            with pytest.raises(IntegrityError, match="never deleted"):
                connection.execute(text("DELETE FROM officers"))
    finally:
        engine.dispose()


def test_repeated_upgrade_to_head_changes_nothing(at_0010):
    command.upgrade(config(at_0010), "head")
    before = schema(at_0010), _all_rows(at_0010)

    command.upgrade(config(at_0010), "head")

    assert (schema(at_0010), _all_rows(at_0010)) == before


def test_failure_part_way_rolls_the_upgrade_back(at_0009, monkeypatch):
    before = schema(at_0009), _all_rows(at_0009), revision(at_0009)
    original = Operations.add_column

    def add_then_fail(self, table_name, column, **kwargs):
        original(self, table_name, column, **kwargs)
        raise RuntimeError("synthetic failure")  # after the status column and one more were added

    monkeypatch.setattr(Operations, "add_column", add_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(config(at_0009), PROCESSING_STATUS)

    assert (schema(at_0009), _all_rows(at_0009), revision(at_0009)) == before


def test_a_fresh_database_reaches_head_through_the_whole_chain(tmp_path):
    path = tmp_path / "fresh.db"

    command.upgrade(config(path), "head")

    assert revision(path) == [HEAD]
    columns = _case_columns(path)
    start = columns.index(COLUMNS[0])
    assert columns[start:start + 4] == COLUMNS  # followed by the 0011 columns


# --- Values --------------------------------------------------------------------------

def _first_case(path):
    return _rows(path, "cases")[0][0]


@pytest.mark.parametrize("status", STATUSES)
def test_every_processing_status_is_accepted(at_0010, status):
    case_id = _first_case(at_0010)
    _execute(at_0010, (
        "UPDATE cases SET processing_status = :status, processing_error_code = :code, "
        "processing_updated_at = :at, processing_attempts = 1 WHERE id = :id"),
        {"status": status, "code": "synthetic_code" if status == "failed" else None,
         "at": UPDATED, "id": case_id})

    row = [r for r in _rows(at_0010, "cases") if r[0] == case_id][0]
    assert row[-4:] == (status, "synthetic_code" if status == "failed" else None,
                        "2026-01-02 10:30:00", 1)


@pytest.mark.parametrize("status", [
    "QUEUED", "Ready", "done", "processing", "", " queued", "queued ", "DRAFT", "approved",
])
def test_any_other_processing_status_is_refused(at_0010, status):
    before = _all_rows(at_0010)
    with pytest.raises(IntegrityError, match="ck_cases_processing_status_valid"):
        _execute(at_0010, "UPDATE cases SET processing_status = :status", {"status": status})
    assert _all_rows(at_0010) == before


def test_a_new_case_may_omit_every_processing_column(at_0010):
    _execute(at_0010, "INSERT INTO cases (id, language, status, created_at, updated_at) "
                      "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now)", {"id": _hex(), "now": CREATED})
    assert all(row[-4:] == (None,) * 4 for row in _rows(at_0010, "cases"))


def test_a_status_can_be_cleared_back_to_null(at_0010):
    _execute(at_0010, "UPDATE cases SET processing_status = 'ready'")
    _execute(at_0010, "UPDATE cases SET processing_status = NULL")
    assert {row[-4] for row in _rows(at_0010, "cases")} == {None}


def test_the_review_status_is_independent(at_0010):
    """processing_status does not constrain or change cases.status."""
    before = {row[0]: row[2] for row in _rows(at_0010, "cases")}
    _execute(at_0010, "UPDATE cases SET processing_status = 'failed'")
    assert {row[0]: row[2] for row in _rows(at_0010, "cases")} == before


# --- Model and schema parity ---------------------------------------------------------

def test_model_matches_the_migrated_cases_table(at_0010, tmp_path):
    from database import Base
    from models import models  # noqa: F401

    # The model describes the newest schema: compare after the later revisions
    command.upgrade(config(at_0010), "head")

    reference = tmp_path / "reference.db"
    engine = connect(reference)
    Base.metadata.create_all(engine)
    engine.dispose()

    migrated = without_version_table(schema(at_0010))
    modelled = schema(reference)
    assert migrated["tables"]["cases"] == modelled["tables"]["cases"]
    # ADD COLUMN splices the column into the stored DDL without line breaks
    assert " ".join(migrated["objects"][("table", "cases")].split()) == \
        " ".join(modelled["objects"][("table", "cases")].split())


def test_status_values_are_identical_in_model_migration_and_api_schema():
    from models.models import PROCESSING_STATUSES, Case, ProcessingStatus
    from schemas.schemas import ProcessingStatus as ApiProcessingStatus

    module = _migration_module()
    assert list(PROCESSING_STATUSES) == list(module.PROCESSING_STATUSES) == STATUSES
    assert [s.value for s in ProcessingStatus] == [s.value for s in ApiProcessingStatus] == STATUSES
    checks = [c for c in Case.__table__.c.processing_status.constraints]
    assert [c.name for c in checks] == [module.STATUS_CHECK]
    assert f"CHECK ({checks[0].sqltext})" in module.STATUS_COLUMN_DDL


def test_case_response_and_list_item_expose_the_four_fields():
    from schemas.schemas import CaseListItem, CaseResponse

    for schema_class in (CaseResponse, CaseListItem):
        fields = schema_class.model_fields
        assert set(COLUMNS) <= set(fields), schema_class.__name__
        assert all(fields[name].default is None for name in COLUMNS)


def test_case_response_reads_and_serialises_the_fields():
    from models.models import Case, CaseStatusEnum, LanguageEnum
    from schemas.schemas import CaseListItem, CaseResponse

    case = Case(id=uuid.uuid4(), language=LanguageEnum.ENGLISH, status=CaseStatusEnum.DRAFT,
                created_at=CREATED, updated_at=UPDATED, processing_status="failed",
                processing_error_code="asr_timeout", processing_updated_at=UPDATED,
                processing_attempts=2)

    for schema_class in (CaseResponse, CaseListItem):
        body = schema_class.model_validate(case).model_dump(mode="json")
        assert (body["processing_status"], body["processing_error_code"],
                body["processing_updated_at"], body["processing_attempts"]) == (
            "failed", "asr_timeout", "2026-01-02T10:30:00Z", 2)


def test_api_returns_null_processing_fields_for_a_case(client):
    created = client.post("/api/review/cases", json={
        "police_station": "Synthetic P.S.", "complainant_name": "Synthetic Person"})
    assert created.status_code == 201
    case_id = created.json()["id"]

    detail = client.get(f"/api/review/case/{case_id}").json()["case"]
    listed = {c["id"]: c for c in client.get("/api/review/cases", params={"limit": 100}).json()["cases"]}

    for body in (created.json(), detail, listed[case_id]):
        assert {name: body[name] for name in COLUMNS} == dict.fromkeys(COLUMNS)


def test_the_openapi_schema_lists_the_status_values(client):
    components = client.app.openapi()["components"]["schemas"]
    assert components["ProcessingStatus"]["enum"] == STATUSES


# --- Downgrade -----------------------------------------------------------------------

def test_downgrade_with_only_nulls_restores_0009_and_upgrades_again(at_0009, tmp_path):
    rows_at_0009 = _all_rows(at_0009)
    reference = tmp_path / "reference.db"
    command.upgrade(config(reference), OFFICER_AUTH)

    command.upgrade(config(at_0009), PROCESSING_STATUS)
    command.downgrade(config(at_0009), OFFICER_AUTH)

    assert revision(at_0009) == [OFFICER_AUTH]
    assert _all_rows(at_0009) == rows_at_0009
    assert schema(at_0009)["tables"] == schema(reference)["tables"]
    assert {k for k in objects(at_0009) if k[0] == "trigger"} == \
        {k for k in objects(reference) if k[0] == "trigger"}

    # ... and upgrades again cleanly, still inventing nothing
    command.upgrade(config(at_0009), PROCESSING_STATUS)
    assert [row[-4:] for row in _rows(at_0009, "cases")] == [(None,) * 4] * 3


@pytest.mark.parametrize("column, value", [
    ("processing_status", "ready"),
    ("processing_error_code", "synthetic_code"),
    ("processing_updated_at", UPDATED),
    ("processing_attempts", 0),  # zero is a stored value, not "not recorded"
])
def test_downgrade_refuses_and_changes_nothing_while_processing_data_is_held(at_0010, column, value):
    _execute(at_0010, f"UPDATE cases SET {column} = :value WHERE id = :id",
             {"value": value, "id": _first_case(at_0010)})
    before = schema(at_0010), _all_rows(at_0010)

    with pytest.raises(RuntimeError, match=r"Refusing to downgrade: 1 case\(s\) hold processing data"):
        command.downgrade(config(at_0010), OFFICER_AUTH)

    assert (schema(at_0010), _all_rows(at_0010)) == before
    assert revision(at_0010) == [PROCESSING_STATUS]


def test_downgrade_refuses_on_sqlite_without_drop_column(at_0010, monkeypatch):
    before = schema(at_0010), _all_rows(at_0010)

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
    with pytest.raises(RuntimeError, match="cannot drop columns"):
        command.downgrade(config(at_0010), OFFICER_AUTH)

    assert (schema(at_0010), _all_rows(at_0010)) == before
    assert revision(at_0010) == [PROCESSING_STATUS]


def test_failure_part_way_rolls_the_downgrade_back(at_0010, monkeypatch):
    before = schema(at_0010), _all_rows(at_0010), revision(at_0010)
    original = Operations.drop_column

    def drop_then_fail(self, table_name, column_name, **kwargs):
        original(self, table_name, column_name, **kwargs)
        raise RuntimeError("synthetic failure")  # after a column was dropped

    monkeypatch.setattr(Operations, "drop_column", drop_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.downgrade(config(at_0010), OFFICER_AUTH)

    assert (schema(at_0010), _all_rows(at_0010), revision(at_0010)) == before
