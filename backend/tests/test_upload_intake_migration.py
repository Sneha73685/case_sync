"""
Migration 0011_upload_intake: declared language, recording consent and audio
facts (five nullable columns on cases, plus two officer-reference triggers).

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
from sqlalchemy.orm import Session

from migration_support import (
    BACKEND_DIR, HEAD, INTAKE_TRIGGERS, PROCESSING_STATUS, UPLOAD_INTAKE, config, connect, objects,
    revision, schema, without_version_table,
)

CREATED = datetime(2026, 1, 1, 9, 0, 0)
UPDATED = datetime(2026, 1, 2, 10, 30, 0)
TABLES = ("cases", "transcripts", "entities", "fir_drafts", "case_people", "case_person_roles",
          "officers", "officer_sessions")
COLUMNS = ["declared_language", "recording_consent_at", "recording_consent_by", "audio_sha256",
           "audio_duration_seconds"]
LANGUAGES = ["hi", "en", "mixed"]
SHA = "0123456789abcdef" * 4  # 64 lower-case hex characters, synthetic
SCRYPT_LIKE = "scrypt$65536$8$1$c2FsdHNhbHRzYWx0c2FsdA==$a2V5"  # format only; matches no password


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(UPLOAD_INTAKE).module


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


def _scalar(path, statement, params=None):
    engine = connect(path)
    try:
        with engine.connect() as connection:
            return connection.execute(text(statement), params or {}).scalar()
    finally:
        engine.dispose()


def _case_columns(path):
    return [c[0] for c in schema(path)["tables"]["cases"]["columns"]]


def _triggers(path):
    return {name for kind, name in objects(path) if kind == "trigger"}


@pytest.fixture()
def at_0010(tmp_path):
    """
    A database at 0010 holding synthetic data: a registered case with a
    transcript, entities and a reviewed draft; an audio-first Hindi case
    that was processed; a registered case without a recording; an officer
    and a session.
    """
    path = tmp_path / "at_0010.db"
    command.upgrade(config(path), PROCESSING_STATUS)
    engine = connect(path)
    with engine.begin() as connection:
        officer = _hex()
        connection.execute(text(
            "INSERT INTO officers (id, badge_id, name, police_station, password_hash, is_active, "
            "failed_login_count, created_at, updated_at) VALUES "
            "(:id, 'MIG-11', 'Synthetic Officer', 'Synthetic Station', :hash, 1, 0, :now, :now)"),
            {"id": officer, "hash": SCRYPT_LIKE, "now": CREATED})
        connection.execute(text(
            "INSERT INTO officer_sessions (id, officer_id, token_hash, created_at, last_seen_at, "
            "expires_at) VALUES (:id, :officer, :hash, :now, :now, :later)"),
            {"id": _hex(), "officer": officer, "hash": "d" * 64, "now": CREATED,
             "later": CREATED + timedelta(hours=12)})

        registered, audio_first, no_recording = _hex(), _hex(), _hex()
        connection.execute(text(
            "INSERT INTO cases (id, language, status, created_at, updated_at, police_station, "
            "complainant_name, registered_at, processing_status, processing_updated_at, "
            "processing_attempts) VALUES "
            "(:a, 'ENGLISH', 'REVIEWED', :c, :u, 'Synthetic P.S.', 'Synthetic Person', :c, "
            " 'ready', :u, 1), "
            "(:b, 'HINDI', 'DRAFT', :c, :u, NULL, NULL, NULL, 'ready', :u, 1), "
            "(:n, 'ENGLISH', 'DRAFT', :c, :u, 'Synthetic P.S.', 'Another Person', :c, "
            " NULL, NULL, NULL)"),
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
            "(:id, :case, 'synthetic draft', 'REVIEWED', 'Synthetic Officer (MIG-11)', :c, :u, :t1, "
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
def at_0011(at_0010):
    command.upgrade(config(at_0010), UPLOAD_INTAKE)
    return at_0010


def _officer(path):
    return _scalar(path, "SELECT id FROM officers")


def _first_case(path):
    return _rows(path, "cases")[0][0]


# --- Revision ------------------------------------------------------------------------

def test_revision_follows_0010_and_fits_the_version_table():
    module = _migration_module()
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    assert module.revision == UPLOAD_INTAKE == "0011_upload_intake"
    assert module.down_revision == script.get_revision(PROCESSING_STATUS).revision
    # 0012_transcript_segments follows it (test_transcript_segments_migration.py)
    assert script.get_revision("0012_transcript_segments").down_revision == UPLOAD_INTAKE
    assert len(module.revision) <= 32  # alembic_version.version_num is VARCHAR(32)


def test_revision_is_sqlite_only_and_does_not_import_the_models():
    module = _migration_module()
    source = pyinspect.getsource(module)
    assert "import models" not in source and "from models" not in source
    assert "_require_sqlite()" in pyinspect.getsource(module.upgrade)
    assert "_require_sqlite()" in pyinspect.getsource(module.downgrade)


# --- Upgrade -------------------------------------------------------------------------

def test_upgrade_appends_five_nullable_columns_and_two_triggers_only(at_0010):
    before = schema(at_0010)

    command.upgrade(config(at_0010), UPLOAD_INTAKE)

    after = schema(at_0010)
    assert _case_columns(at_0010)[-5:] == COLUMNS
    added = {c[0]: c for c in after["tables"]["cases"]["columns"] if c[0] in COLUMNS}
    # (name, declared type, nullable, default, primary key): nullable, no default
    assert added == {
        "declared_language": ("declared_language", "VARCHAR(8)", True, None, 0),
        "recording_consent_at": ("recording_consent_at", "DATETIME", True, None, 0),
        # declared UUID; SQLAlchemy's SQLite inspector reports its affinity
        "recording_consent_by": ("recording_consent_by", "NUMERIC", True, None, 0),
        "audio_sha256": ("audio_sha256", "VARCHAR(64)", True, None, 0),
        "audio_duration_seconds": ("audio_duration_seconds", "FLOAT", True, None, 0),
    }
    assert "recording_consent_by UUID CONSTRAINT" in after["objects"][("table", "cases")]
    # The earlier columns of cases, and every other table, are exactly as they were
    assert after["tables"]["cases"]["columns"][:-5] == before["tables"]["cases"]["columns"]
    for table in TABLES:
        if table != "cases":
            assert after["tables"][table] == before["tables"][table], table
    changed = {key for key in before["objects"] if before["objects"][key] != after["objects"].get(key)}
    assert changed == {("table", "cases")}
    assert set(after["objects"]) - set(before["objects"]) == {("trigger", n) for n in INTAKE_TRIGGERS}
    assert revision(at_0010) == [UPLOAD_INTAKE]


def test_upgrade_keeps_every_row_and_invents_nothing(at_0010):
    before = _all_rows(at_0010)

    command.upgrade(config(at_0010), UPLOAD_INTAKE)

    after = _all_rows(at_0010)
    for table in TABLES:
        if table != "cases":
            assert after[table] == before[table], table
    # Every earlier value, including the detected language, is unchanged
    assert [row[:-5] for row in after["cases"]] == before["cases"]
    # No consent, declared language, hash or duration is invented for any case
    assert [row[-5:] for row in after["cases"]] == [(None,) * 5] * 3


def test_upgrade_keeps_foreign_keys_and_earlier_triggers_working(at_0011):
    engine = connect(at_0011)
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


def test_repeated_upgrade_to_0011_changes_nothing(at_0011):
    before = schema(at_0011), _all_rows(at_0011)

    command.upgrade(config(at_0011), UPLOAD_INTAKE)

    assert (schema(at_0011), _all_rows(at_0011)) == before


def test_failure_part_way_rolls_the_upgrade_back(at_0010, monkeypatch):
    before = schema(at_0010), _all_rows(at_0010), revision(at_0010)
    original = Operations.add_column

    def add_then_fail(self, table_name, column, **kwargs):
        original(self, table_name, column, **kwargs)
        raise RuntimeError("synthetic failure")  # after declared_language and the consent time

    monkeypatch.setattr(Operations, "add_column", add_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(config(at_0010), UPLOAD_INTAKE)

    assert (schema(at_0010), _all_rows(at_0010), revision(at_0010)) == before


def test_upgrade_refuses_unexpected_triggers_and_changes_nothing(at_0010):
    _execute(at_0010, "CREATE TRIGGER stray AFTER INSERT ON cases BEGIN SELECT 1; END")
    before = schema(at_0010), _all_rows(at_0010)

    with pytest.raises(RuntimeError, match="expected triggers"):
        command.upgrade(config(at_0010), UPLOAD_INTAKE)

    assert (schema(at_0010), _all_rows(at_0010), revision(at_0010)) == (*before, [PROCESSING_STATUS])


def test_a_fresh_database_reaches_head_through_the_whole_chain(tmp_path):
    path = tmp_path / "fresh.db"

    command.upgrade(config(path), "head")

    assert revision(path) == [HEAD]
    assert _case_columns(path)[-5:] == COLUMNS
    assert INTAKE_TRIGGERS <= _triggers(path)


# --- Values --------------------------------------------------------------------------

@pytest.mark.parametrize("language", LANGUAGES)
def test_every_declared_language_is_accepted(at_0011, language):
    case_id = _first_case(at_0011)
    _execute(at_0011, "UPDATE cases SET declared_language = :v WHERE id = :id",
             {"v": language, "id": case_id})
    assert _scalar(at_0011, "SELECT declared_language FROM cases WHERE id = :id",
                   {"id": case_id}) == language


@pytest.mark.parametrize("language", [
    "HI", "Hi", "hindi", "ENGLISH", "en-IN", "MIXED", "hinglish", "", " hi", "hi ", "auto",
])
def test_any_other_declared_language_is_refused(at_0011, language):
    before = _all_rows(at_0011)
    with pytest.raises(IntegrityError, match="ck_cases_declared_language_valid"):
        _execute(at_0011, "UPDATE cases SET declared_language = :v", {"v": language})
    assert _all_rows(at_0011) == before


def test_declared_language_never_changes_the_detected_language(at_0011):
    before = {row[0]: row[1] for row in _rows(at_0011, "cases")}
    _execute(at_0011, "UPDATE cases SET declared_language = 'mixed'")
    assert {row[0]: row[1] for row in _rows(at_0011, "cases")} == before


def test_consent_is_recorded_with_time_and_existing_officer(at_0011):
    case_id, officer = _first_case(at_0011), _officer(at_0011)
    _execute(at_0011, "UPDATE cases SET recording_consent_at = :at, recording_consent_by = :by "
                      "WHERE id = :id", {"at": UPDATED, "by": officer, "id": case_id})
    assert _scalar(at_0011, "SELECT recording_consent_by FROM cases WHERE id = :id",
                   {"id": case_id}) == officer


@pytest.mark.parametrize("assignment", [
    "recording_consent_at = :at",
    "recording_consent_by = :by",
])
def test_consent_time_and_officer_are_never_recorded_alone(at_0011, assignment):
    before = _all_rows(at_0011)
    with pytest.raises(IntegrityError, match="ck_cases_recording_consent_paired"):
        _execute(at_0011, f"UPDATE cases SET {assignment}",
                 {"at": UPDATED, "by": _officer(at_0011)})
    assert _all_rows(at_0011) == before


def test_consent_by_an_unknown_officer_is_refused_on_update(at_0011):
    before = _all_rows(at_0011)
    with pytest.raises(IntegrityError, match="recording consent must name an existing officer"):
        _execute(at_0011, "UPDATE cases SET recording_consent_at = :at, recording_consent_by = :by",
                 {"at": UPDATED, "by": _hex()})
    assert _all_rows(at_0011) == before


def test_consent_by_an_unknown_officer_is_refused_on_insert(at_0011):
    before = _all_rows(at_0011)
    with pytest.raises(IntegrityError, match="recording consent must name an existing officer"):
        _execute(at_0011, (
            "INSERT INTO cases (id, language, status, created_at, updated_at, "
            "recording_consent_at, recording_consent_by) "
            "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now, :now, :by)"),
            {"id": _hex(), "now": CREATED, "by": _hex()})
    assert _all_rows(at_0011) == before


def test_consent_can_be_cleared_back_to_null(at_0011):
    _execute(at_0011, "UPDATE cases SET recording_consent_at = :at, recording_consent_by = :by",
             {"at": UPDATED, "by": _officer(at_0011)})
    _execute(at_0011, "UPDATE cases SET recording_consent_at = NULL, recording_consent_by = NULL")
    assert {row[-4:-2] for row in _rows(at_0011, "cases")} == {(None, None)}


def test_a_valid_sha256_is_accepted(at_0011):
    _execute(at_0011, "UPDATE cases SET audio_sha256 = :v", {"v": SHA})
    assert {row[-2] for row in _rows(at_0011, "cases")} == {SHA}


@pytest.mark.parametrize("value", [
    SHA.upper(), SHA[:-1], SHA + "0", "g" + SHA[1:], " " + SHA[1:], "", "not-a-hash",
])
def test_any_other_sha256_is_refused(at_0011, value):
    before = _all_rows(at_0011)
    with pytest.raises(IntegrityError, match="ck_cases_audio_sha256_valid"):
        _execute(at_0011, "UPDATE cases SET audio_sha256 = :v", {"v": value})
    assert _all_rows(at_0011) == before


@pytest.mark.parametrize("value", [0.001, 2.0, 600.0, 3599.5])
def test_a_positive_duration_is_accepted(at_0011, value):
    _execute(at_0011, "UPDATE cases SET audio_duration_seconds = :v", {"v": value})
    assert {row[-1] for row in _rows(at_0011, "cases")} == {value}


@pytest.mark.parametrize("value", [0, 0.0, -1.5])
def test_a_zero_or_negative_duration_is_refused(at_0011, value):
    before = _all_rows(at_0011)
    with pytest.raises(IntegrityError, match="ck_cases_audio_duration_positive"):
        _execute(at_0011, "UPDATE cases SET audio_duration_seconds = :v", {"v": value})
    assert _all_rows(at_0011) == before


def test_a_new_case_may_omit_every_intake_column(at_0011):
    _execute(at_0011, "INSERT INTO cases (id, language, status, created_at, updated_at) "
                      "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now)", {"id": _hex(), "now": CREATED})
    assert all(row[-5:] == (None,) * 5 for row in _rows(at_0011, "cases"))


# --- Model and schema parity ---------------------------------------------------------

def _create_all(path):
    from database import Base
    from models import models  # noqa: F401

    engine = connect(path)
    Base.metadata.create_all(engine)
    return engine


def test_model_matches_the_migrated_schema(at_0011, tmp_path):
    reference = tmp_path / "reference.db"
    _create_all(reference).dispose()

    migrated = without_version_table(schema(at_0011))
    modelled = schema(reference)
    assert migrated["tables"]["cases"] == modelled["tables"]["cases"]
    # ADD COLUMN splices the column into the stored DDL without line breaks
    assert " ".join(migrated["objects"][("table", "cases")].split()) == \
        " ".join(modelled["objects"][("table", "cases")].split())
    for name in INTAKE_TRIGGERS:
        assert migrated["objects"][("trigger", name)] == modelled["objects"][("trigger", name)], name


def test_definitions_are_identical_in_model_migration_and_api_schema():
    from models.models import (
        CASE_TRIGGERS, DECLARED_LANGUAGES, Case, DeclaredLanguage, LanguageEnum,
    )
    from schemas.schemas import DeclaredLanguage as ApiDeclaredLanguage
    from schemas.schemas import LanguageEnum as ApiLanguageEnum

    module = _migration_module()
    assert list(DECLARED_LANGUAGES) == list(module.DECLARED_LANGUAGES) == LANGUAGES
    assert [v.value for v in DeclaredLanguage] == [v.value for v in ApiDeclaredLanguage] == LANGUAGES
    assert CASE_TRIGGERS == module.NEW_TRIGGERS
    assert set(CASE_TRIGGERS) == INTAKE_TRIGGERS

    expected = {
        "declared_language": (module.LANGUAGE_CHECK, module.LANGUAGE_CONDITION),
        "recording_consent_by": (module.CONSENT_CHECK, module.CONSENT_CONDITION),
        "audio_sha256": (module.SHA256_CHECK, module.SHA256_CONDITION),
        "audio_duration_seconds": (module.DURATION_CHECK, module.DURATION_CONDITION),
    }
    for column, (name, condition) in expected.items():
        checks = list(Case.__table__.c[column].constraints)
        assert [(c.name, str(c.sqltext)) for c in checks] == [(name, condition)], column
    assert list(Case.__table__.c.recording_consent_at.constraints) == []

    # The detected language that selects the FIR template is unchanged
    assert [v.value for v in LanguageEnum] == [v.value for v in ApiLanguageEnum] == ["hi", "en"]


def test_the_model_stores_and_reads_the_intake_facts(tmp_path):
    from models.models import Case, DeclaredLanguage, LanguageEnum, Officer

    engine = _create_all(tmp_path / "orm.db")
    officer_id, case_id = uuid.uuid4(), uuid.uuid4()
    with Session(engine) as session:
        session.add(Officer(id=officer_id, badge_id="MIG-11", name="Synthetic Officer",
                            police_station="Synthetic Station", password_hash=SCRYPT_LIKE))
        session.flush()
        session.add(Case(id=case_id, declared_language=DeclaredLanguage.MIXED.value,
                         recording_consent_at=UPDATED, recording_consent_by=officer_id,
                         audio_sha256=SHA, audio_duration_seconds=123.5))
        session.commit()

    with Session(engine) as session:
        case = session.get(Case, case_id)
        assert (case.declared_language, case.recording_consent_at, case.recording_consent_by,
                case.audio_sha256, case.audio_duration_seconds) == (
            "mixed", UPDATED, officer_id, SHA, 123.5)
        assert case.language == LanguageEnum.ENGLISH  # default; untouched by the declaration

        case.recording_consent_by = uuid.uuid4()  # not an officer
        with pytest.raises(IntegrityError, match="recording consent must name an existing officer"):
            session.commit()
    engine.dispose()


def test_case_response_and_list_item_expose_the_five_fields():
    from schemas.schemas import CaseListItem, CaseResponse

    for schema_class in (CaseResponse, CaseListItem):
        fields = schema_class.model_fields
        assert set(COLUMNS) <= set(fields), schema_class.__name__
        assert all(fields[name].default is None for name in COLUMNS)


def test_case_response_reads_and_serialises_the_fields():
    from models.models import Case, CaseStatusEnum, LanguageEnum
    from schemas.schemas import CaseListItem, CaseResponse

    officer = uuid.uuid4()
    case = Case(id=uuid.uuid4(), language=LanguageEnum.HINDI, status=CaseStatusEnum.DRAFT,
                created_at=CREATED, updated_at=UPDATED, declared_language="mixed",
                recording_consent_at=UPDATED, recording_consent_by=officer,
                audio_sha256=SHA, audio_duration_seconds=42.25)

    for schema_class in (CaseResponse, CaseListItem):
        body = schema_class.model_validate(case).model_dump(mode="json")
        assert {name: body[name] for name in COLUMNS} == {
            "declared_language": "mixed",
            "recording_consent_at": "2026-01-02T10:30:00Z",
            "recording_consent_by": str(officer),
            "audio_sha256": SHA,
            "audio_duration_seconds": 42.25,
        }
        assert body["language"] == "hi"


def test_api_returns_null_intake_fields_for_a_registered_case(client):
    created = client.post("/api/review/cases", json={
        "police_station": "Synthetic P.S.", "complainant_name": "Synthetic Person"})
    assert created.status_code == 201
    case_id = created.json()["id"]

    detail = client.get(f"/api/review/case/{case_id}").json()["case"]
    listed = {c["id"]: c for c in client.get("/api/review/cases", params={"limit": 100}).json()["cases"]}

    for body in (created.json(), detail, listed[case_id]):
        assert {name: body[name] for name in COLUMNS} == dict.fromkeys(COLUMNS)


def test_the_openapi_schema_lists_the_declared_languages(client):
    components = client.app.openapi()["components"]["schemas"]
    assert components["DeclaredLanguage"]["enum"] == LANGUAGES


# --- Downgrade -----------------------------------------------------------------------

def test_downgrade_with_only_nulls_restores_0010_and_upgrades_again(at_0010, tmp_path):
    rows_at_0010 = _all_rows(at_0010)
    reference = tmp_path / "reference.db"
    command.upgrade(config(reference), PROCESSING_STATUS)

    command.upgrade(config(at_0010), UPLOAD_INTAKE)
    command.downgrade(config(at_0010), PROCESSING_STATUS)

    assert revision(at_0010) == [PROCESSING_STATUS]
    assert _all_rows(at_0010) == rows_at_0010
    assert schema(at_0010)["tables"] == schema(reference)["tables"]
    assert _triggers(at_0010) == _triggers(reference)

    # ... and upgrades again cleanly, still inventing nothing
    command.upgrade(config(at_0010), UPLOAD_INTAKE)
    assert [row[-5:] for row in _rows(at_0010, "cases")] == [(None,) * 5] * 3


@pytest.mark.parametrize("assignment", [
    "declared_language = 'hi'",
    "recording_consent_at = :at, recording_consent_by = :by",
    f"audio_sha256 = '{SHA}'",
    "audio_duration_seconds = 1.5",
])
def test_downgrade_refuses_and_changes_nothing_while_intake_data_is_held(at_0011, assignment):
    _execute(at_0011, f"UPDATE cases SET {assignment} WHERE id = :id",
             {"at": UPDATED, "by": _officer(at_0011), "id": _first_case(at_0011)})
    before = schema(at_0011), _all_rows(at_0011)

    with pytest.raises(RuntimeError, match=r"Refusing to downgrade: 1 case\(s\) hold upload intake data"):
        command.downgrade(config(at_0011), PROCESSING_STATUS)

    assert (schema(at_0011), _all_rows(at_0011)) == before
    assert revision(at_0011) == [UPLOAD_INTAKE]


def test_downgrade_refuses_on_sqlite_without_drop_column(at_0011, monkeypatch):
    before = schema(at_0011), _all_rows(at_0011)

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
    with pytest.raises(RuntimeError, match="cannot drop columns"):
        command.downgrade(config(at_0011), PROCESSING_STATUS)

    assert (schema(at_0011), _all_rows(at_0011)) == before
    assert revision(at_0011) == [UPLOAD_INTAKE]


def test_failure_part_way_rolls_the_downgrade_back(at_0011, monkeypatch):
    before = schema(at_0011), _all_rows(at_0011), revision(at_0011)
    original = Operations.drop_column

    def drop_then_fail(self, table_name, column_name, **kwargs):
        original(self, table_name, column_name, **kwargs)
        raise RuntimeError("synthetic failure")  # after the triggers and a column were dropped

    monkeypatch.setattr(Operations, "drop_column", drop_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.downgrade(config(at_0011), PROCESSING_STATUS)

    assert (schema(at_0011), _all_rows(at_0011), revision(at_0011)) == before
