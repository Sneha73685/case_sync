"""
Migration 0005_case_people and the database constraints of case people and
roles.

Every database here is a new SQLite file under pytest's temporary directory
(migration_support refuses a path inside the repository). All data is
synthetic. The application database is never opened, and no migration is
run against it.
"""

import inspect as pyinspect
import uuid
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from migration_support import (
    BACKEND_DIR, HEAD, PEOPLE, PEOPLE_TABLES, REGISTRATION, config, connect, objects, revision,
    schema, without_version_table,
)

NOW = datetime(2026, 1, 1)
EXISTING_TABLES = ("cases", "transcripts", "entities", "fir_drafts")
PEOPLE_OBJECTS = {
    ("table", "case_people"), ("index", "ix_case_people_id"), ("index", "ix_case_people_case_id"),
    ("trigger", "case_people_reject_provenance_update"),
    ("table", "case_person_roles"), ("index", "ix_case_person_roles_id"),
}


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(PEOPLE).module


def _rows(path, table):
    engine = connect(path)
    try:
        with engine.connect() as connection:
            return sorted(tuple(row) for row in connection.execute(text(f"SELECT * FROM {table}")))
    finally:
        engine.dispose()


def _all_rows(path, tables=EXISTING_TABLES):
    return {table: _rows(path, table) for table in tables}


def _execute(path, statement, params=None):
    engine = connect(path)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), params or {})
    finally:
        engine.dispose()


def _seed(path):
    """Two cases (A with versions 1 and 2, B with version 1), entities and a draft."""
    ids = {"A": _hex(), "B": _hex(), "A1": _hex(), "A2": _hex(), "B1": _hex()}
    engine = connect(path)
    with engine.begin() as connection:
        for case in ("A", "B"):
            connection.execute(text(
                "INSERT INTO cases (id, language, status, created_at, updated_at) "
                "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now)"), {"id": ids[case], "now": NOW})
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
            "identity_assurance, created_at) VALUES "
            "(:A1, :A, 1, NULL, 'ASR_ORIGINAL', 'synthetic a1', NULL, :now), "
            "(:A2, :A, 2, :A1, 'HUMAN_CORRECTION', 'synthetic a2', 'UNAUTHENTICATED', :now), "
            "(:B1, :B, 1, NULL, 'ASR_ORIGINAL', 'synthetic b1', NULL, :now)"
        ), {**ids, "now": NOW})
        connection.execute(text(
            "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, "
            "raw_entities, created_at, updated_at, source_transcript_id, extracted_at) VALUES "
            "(:id, :A, '[\"Synthetic Person\"]', '[]', '[]', 'synthetic', NULL, :now, :now, :A2, :now)"
        ), {"id": _hex(), "now": NOW, **ids})
        connection.execute(text(
            "INSERT INTO fir_drafts (id, case_id, content, status, created_at, updated_at, "
            "source_transcript_id) VALUES (:id, :A, 'synthetic draft', 'REVIEWED', :now, :now, :A2)"
        ), {"id": _hex(), "now": NOW, **ids})
    engine.dispose()
    return ids


@pytest.fixture()
def at_0004(tmp_path):
    """A database at exactly 0004 holding synthetic data."""
    path = tmp_path / "at_0004.db"
    command.upgrade(config(path), REGISTRATION)
    return path


@pytest.fixture()
def seeded_0004(at_0004):
    ids = _seed(at_0004)
    return at_0004, ids


@pytest.fixture()
def migrated(seeded_0004):
    path, ids = seeded_0004
    command.upgrade(config(path), PEOPLE)
    return path, ids


# --- revision -----------------------------------------------------------------------------

def test_revision_follows_0004_by_its_actual_identifier():
    module = _migration_module()
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    assert module.revision == PEOPLE == "0005_case_people"
    # the revision identifier of 0004_case_registration.py, read from that revision
    assert module.down_revision == script.get_revision(REGISTRATION).revision
    # 0006_rejection_attribution follows it (test_rejection_attribution_migration.py)
    assert script.get_revision("0006_rejection_attribution").down_revision == PEOPLE
    assert len(module.revision) <= 32  # alembic_version.version_num is VARCHAR(32)
    assert [r.revision for r in script.walk_revisions()] == [
        "0015_case_officers", "0014_field_review", "0013_extractor_version", "0012_transcript_segments", "0011_upload_intake", "0010_processing_status", "0009_officer_auth", "0008_approval_time", "0007_rejection_reason", "0006_rejection_attribution", "0005_case_people", "0004_case_registration", "0003_transcript_provenance",
        "0002_transcript_versions", "0001_baseline"]


def test_revision_is_sqlite_only_and_does_not_import_the_models():
    source = (BACKEND_DIR / "migrations" / "versions" / "0005_case_people.py").read_text()

    assert "import models" not in source and "from models" not in source
    assert "metadata.create_all" not in source
    assert "_require_sqlite()" in pyinspect.getsource(_migration_module().upgrade)
    assert "_require_sqlite()" in pyinspect.getsource(_migration_module().downgrade)


def test_upgrade_only_creates_new_objects_and_never_inserts():
    source = pyinspect.getsource(_migration_module().upgrade)

    for forbidden in ("INSERT", "UPDATE ", "op.add_column", "op.alter_column", "op.drop",
                      "batch_alter_table", "rename_table"):
        assert forbidden not in source, forbidden


# --- upgrade --------------------------------------------------------------------------------

def test_upgrade_creates_exactly_the_people_objects(seeded_0004):
    path, _ = seeded_0004
    before = objects(path)

    command.upgrade(config(path), PEOPLE)

    after = objects(path)
    assert revision(path) == [PEOPLE]
    added = {key for key in set(after) - set(before) if "alembic_version" not in key[1]}
    assert added == PEOPLE_OBJECTS
    # every existing object keeps its exact DDL
    for key, ddl in before.items():
        assert after[key] == ddl, key


def test_existing_rows_are_preserved_and_no_person_is_created(seeded_0004):
    path, _ = seeded_0004
    before = _all_rows(path)

    command.upgrade(config(path), PEOPLE)

    assert _all_rows(path) == before
    assert _all_rows(path, sorted(PEOPLE_TABLES)) == {t: [] for t in sorted(PEOPLE_TABLES)}


def test_people_tables_have_the_approved_columns_keys_and_checks(migrated):
    path, _ = migrated
    tables = schema(path)["tables"]

    people = tables["case_people"]
    assert [(c[0], c[2]) for c in people["columns"]] == [
        ("id", False), ("case_id", False), ("name", False), ("origin", False),
        ("extracted_from_transcript_id", True), ("confirmed_against_transcript_id", True),
        ("confirmed_at", True), ("confirmed_by_label", True),
        ("created_at", False), ("updated_at", False),
    ]
    assert people["foreign_keys"] == sorted([
        (("case_id",), "cases", ("id",), "CASCADE"),
        (("case_id", "extracted_from_transcript_id"), "transcripts", ("case_id", "id"), "RESTRICT"),
        (("case_id", "confirmed_against_transcript_id"), "transcripts", ("case_id", "id"), "RESTRICT"),
    ])
    assert [name for name, _ in people["checks"]] == sorted([
        "ck_case_people_origin_valid", "ck_case_people_source_only_when_extracted",
        "ck_case_people_name_valid", "ck_case_people_confirmation_complete",
        "ck_case_people_label_only_when_confirmed",
    ])

    roles = tables["case_person_roles"]
    assert [(c[0], c[2]) for c in roles["columns"]] == [
        ("id", False), ("person_id", False), ("role", False), ("created_at", False)]
    assert roles["foreign_keys"] == [(("person_id",), "case_people", ("id",), "CASCADE")]
    assert roles["unique"] == [("uq_case_person_roles_person_id_role", ("person_id", "role"))]
    assert [name for name, _ in roles["checks"]] == ["ck_case_person_roles_role_valid"]


def test_transcript_triggers_are_untouched(seeded_0004):
    path, _ = seeded_0004
    before = {k: v for k, v in objects(path).items() if k[0] == "trigger"}

    command.upgrade(config(path), PEOPLE)

    after = {k: v for k, v in objects(path).items() if k[0] == "trigger"}
    assert {k: after[k] for k in before} == before


def test_upgrade_stops_when_a_transcript_trigger_is_missing(at_0004):
    _execute(at_0004, "DROP TRIGGER transcripts_reject_update")
    before = objects(at_0004)

    with pytest.raises(RuntimeError, match="transcript triggers are not all present"):
        command.upgrade(config(at_0004), PEOPLE)

    assert objects(at_0004) == before
    assert revision(at_0004) == [REGISTRATION]


def test_failure_part_way_rolls_the_upgrade_back(seeded_0004, monkeypatch):
    """Fail at the last step (the trigger), after both tables and indexes exist."""
    from alembic.operations import Operations

    path, _ = seeded_0004
    before = schema(path), _all_rows(path), revision(path)
    original = Operations.execute
    calls = []

    def failing(self, sqltext, *args, **kwargs):
        if "CREATE TRIGGER case_people" in str(sqltext):
            calls.append(True)
            raise RuntimeError("synthetic failure")
        return original(self, sqltext, *args, **kwargs)

    monkeypatch.setattr(Operations, "execute", failing)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(config(path), PEOPLE)

    assert calls == [True]
    assert (schema(path), _all_rows(path), revision(path)) == before

    monkeypatch.undo()
    command.upgrade(config(path), PEOPLE)
    assert revision(path) == [PEOPLE]


def test_repeated_upgrade_to_0005_changes_nothing(migrated):
    path, _ = migrated
    before = schema(path)

    command.upgrade(config(path), PEOPLE)

    assert schema(path) == before


# --- model parity ----------------------------------------------------------------------------

def _create_all(path):
    from database import Base
    from models import models  # noqa: F401

    engine = connect(path)
    Base.metadata.create_all(engine)
    engine.dispose()


def test_model_ddl_of_the_people_objects_is_identical_to_the_migration(tmp_path):
    migrated_path, modelled_path = tmp_path / "migrated.db", tmp_path / "modelled.db"
    command.upgrade(config(migrated_path), "head")
    _create_all(modelled_path)

    migrated_objects, modelled_objects = objects(migrated_path), objects(modelled_path)
    for key in PEOPLE_OBJECTS:
        assert migrated_objects[key] == modelled_objects[key], key
    migrated_tables = without_version_table(schema(migrated_path))["tables"]
    modelled_tables = schema(modelled_path)["tables"]
    for table in PEOPLE_TABLES:
        assert migrated_tables[table] == modelled_tables[table], table


def test_constraint_names_and_trigger_in_model_and_migration_are_identical():
    from models import models

    module = _migration_module()

    def names(model):
        return {c.name for c in model.__table__.constraints if c.name}

    assert names(models.CasePerson) == {
        module.EXTRACTED_SOURCE_FK, module.CONFIRMED_AGAINST_FK, module.ORIGIN_CHECK,
        module.SOURCE_CHECK, module.NAME_CHECK, module.CONFIRMATION_CHECK, module.LABEL_CHECK}
    assert names(models.CasePersonRole) == {module.ROLE_UNIQUE, module.ROLE_CHECK}
    assert module.TRIGGER_IMMUTABLE_PROVENANCE == models.CASE_PEOPLE_TRIGGER_IMMUTABLE_PROVENANCE


def test_allowed_values_in_checks_match_the_enums():
    from models.models import CasePerson, CasePersonRole, PersonOrigin, PersonRole
    from schemas.schemas import PersonOriginEnum, PersonRoleEnum

    def check(model, name):
        return next(str(c.sqltext) for c in model.__table__.constraints if c.name == name)

    role_check = check(CasePersonRole, "ck_case_person_roles_role_valid")
    origin_check = check(CasePerson, "ck_case_people_origin_valid")
    assert [r.value for r in PersonRole] == [r.value for r in PersonRoleEnum]
    assert [o.value for o in PersonOrigin] == [o.value for o in PersonOriginEnum]
    assert role_check == "role IN (" + ", ".join(f"'{r.value}'" for r in PersonRole) + ")"
    assert origin_check == "origin IN (" + ", ".join(f"'{o.value}'" for o in PersonOrigin) + ")"


def test_provenance_and_confirmation_columns_have_no_default():
    from models.models import CasePerson

    table = CasePerson.__table__
    for name in ("origin", "extracted_from_transcript_id", "confirmed_against_transcript_id",
                 "confirmed_at", "confirmed_by_label"):
        column = table.c[name]
        assert column.default is None and column.server_default is None, name
        assert column.onupdate is None, name


# --- downgrade ---------------------------------------------------------------------------------

def test_downgrade_on_an_empty_people_schema_restores_0004_exactly(seeded_0004, tmp_path):
    path, _ = seeded_0004
    before_schema, before_rows = schema(path), _all_rows(path)

    command.upgrade(config(path), PEOPLE)
    command.downgrade(config(path), REGISTRATION)

    assert revision(path) == [REGISTRATION]
    assert schema(path) == before_schema
    assert _all_rows(path) == before_rows


@pytest.mark.parametrize("data", ["person", "person with a role"])
def test_downgrade_refuses_and_changes_nothing_while_people_exist(migrated, data):
    path, ids = migrated
    person = _hex()
    _execute(path, (
        "INSERT INTO case_people (id, case_id, name, origin, created_at, updated_at) "
        "VALUES (:id, :A, 'Synthetic Officer Entry', 'OFFICER_ADDED', :now, :now)"),
        {"id": person, "now": NOW, **ids})
    if data == "person with a role":
        _execute(path, "INSERT INTO case_person_roles (id, person_id, role, created_at) "
                       "VALUES (:id, :p, 'WITNESS', :now)", {"id": _hex(), "p": person, "now": NOW})
    before_schema = schema(path)
    before_rows = _all_rows(path, EXISTING_TABLES + tuple(sorted(PEOPLE_TABLES)))

    with pytest.raises(RuntimeError, match="Refusing to downgrade") as refused:
        command.downgrade(config(path), REGISTRATION)

    assert "Synthetic" not in str(refused.value) and ids["A"] not in str(refused.value)
    assert revision(path) == [PEOPLE]
    assert schema(path) == before_schema
    assert _all_rows(path, EXISTING_TABLES + tuple(sorted(PEOPLE_TABLES))) == before_rows


# --- database constraints -------------------------------------------------------------------

@pytest.fixture()
def conn(migrated):
    """Connection to the migrated database (foreign keys enforced, as in the app)."""
    path, ids = migrated
    engine = connect(path)
    with engine.connect() as connection:
        connection.ids = ids
        yield connection
        connection.rollback()
    engine.dispose()


def _person(connection, case="A", origin="OFFICER_ADDED", source=None, name="Synthetic Name",
            confirmed=None, confirmed_at=None, label=None, person_id=None):
    ids = connection.ids
    person_id = person_id or _hex()
    connection.execute(text(
        "INSERT INTO case_people (id, case_id, name, origin, extracted_from_transcript_id, "
        "confirmed_against_transcript_id, confirmed_at, confirmed_by_label, created_at, updated_at) "
        "VALUES (:id, :case, :name, :origin, :source, :confirmed, :confirmed_at, :label, :now, :now)"
    ), {"id": person_id, "case": ids[case], "name": name, "origin": origin,
        "source": ids.get(source, source), "confirmed": ids.get(confirmed, confirmed),
        "confirmed_at": confirmed_at, "label": label, "now": NOW})
    return person_id


def _role(connection, person_id, role):
    connection.execute(text(
        "INSERT INTO case_person_roles (id, person_id, role, created_at) VALUES (:id, :p, :r, :now)"),
        {"id": _hex(), "p": person_id, "r": role, "now": NOW})


def _refused(connection, action, *args, **kwargs):
    with pytest.raises(IntegrityError) as raised:
        action(connection, *args, **kwargs)
    connection.rollback()
    return str(raised.value.orig)


def test_valid_extracted_and_officer_added_people_are_accepted(conn):
    _person(conn, origin="EXTRACTED", source="A2")
    _person(conn, origin="OFFICER_ADDED")
    _person(conn, origin="EXTRACTED", source="A1", confirmed="A2", confirmed_at=NOW, label="Desk 4")
    assert conn.execute(text("SELECT COUNT(*) FROM case_people")).scalar() == 3


@pytest.mark.parametrize("values, constraint", [
    (dict(origin="AI_ASSIGNED"), "ck_case_people_origin_valid"),
    (dict(origin="EXTRACTED"), "ck_case_people_source_only_when_extracted"),
    (dict(origin="OFFICER_ADDED", source="A1"), "ck_case_people_source_only_when_extracted"),
    (dict(name=""), "ck_case_people_name_valid"),
    (dict(name="  padded  "), "ck_case_people_name_valid"),
    (dict(name="x" * 256), "ck_case_people_name_valid"),
    (dict(confirmed="A1"), "ck_case_people_confirmation_complete"),
    (dict(confirmed_at=NOW), "ck_case_people_confirmation_complete"),
    (dict(label="Desk 4"), "ck_case_people_label_only_when_confirmed"),
    (dict(confirmed="A1", confirmed_at=NOW, label=""), "ck_case_people_label_only_when_confirmed"),
], ids=["invalid origin", "extracted without source", "officer-added with source", "blank name",
        "untrimmed name", "name too long", "confirmation without time", "time without confirmation",
        "label without confirmation", "empty label"])
def test_invalid_people_are_rejected_by_the_database(conn, values, constraint):
    assert constraint in _refused(conn, _person, **values)


@pytest.mark.parametrize("values", [
    dict(case="B", origin="EXTRACTED", source="A1"),
    dict(case="B", confirmed="A1", confirmed_at=NOW),
], ids=["extraction source of another case", "confirmation against another case's transcript"])
def test_cross_case_transcript_references_are_rejected(conn, values):
    assert "FOREIGN KEY constraint failed" in _refused(conn, _person, **values)


def test_nonexistent_transcript_reference_is_rejected(conn):
    assert "FOREIGN KEY" in _refused(conn, _person, origin="EXTRACTED", source=_hex())


def test_duplicate_and_invalid_roles_are_rejected(conn):
    person = _person(conn)
    for role in ("COMPLAINANT", "VICTIM", "ACCUSED", "SUSPECT", "WITNESS", "OTHER"):
        _role(conn, person, role)
    conn.commit()

    assert "UNIQUE constraint failed" in _refused(conn, _role, person, "WITNESS")
    assert "ck_case_person_roles_role_valid" in _refused(conn, _role, person, "witness")
    assert "ck_case_person_roles_role_valid" in _refused(conn, _role, person, "INFORMANT")
    assert conn.execute(text("SELECT COUNT(*) FROM case_person_roles")).scalar() == 6


def test_deleting_a_person_deletes_its_roles(conn):
    person, other = _person(conn), _person(conn)
    _role(conn, person, "VICTIM")
    _role(conn, person, "WITNESS")
    _role(conn, other, "ACCUSED")

    conn.execute(text("DELETE FROM case_people WHERE id = :id"), {"id": person})

    assert [r[0] for r in conn.execute(text("SELECT role FROM case_person_roles"))] == ["ACCUSED"]


def test_a_referenced_transcript_version_cannot_be_deleted(conn):
    _person(conn, origin="EXTRACTED", source="A2")
    conn.commit()

    with pytest.raises(IntegrityError):
        conn.execute(text("DELETE FROM transcripts WHERE id = :id"), {"id": conn.ids["A2"]})
    conn.rollback()


@pytest.mark.parametrize("change", [
    "origin = 'OFFICER_ADDED', extracted_from_transcript_id = NULL",
    "extracted_from_transcript_id = :A1",
    "case_id = :B",
    "name = 'Changed Name'",
], ids=["origin", "extraction source", "case", "extracted name"])
def test_the_trigger_keeps_the_provenance_of_a_person_immutable(conn, change):
    person = _person(conn, origin="EXTRACTED", source="A2", name="Extracted Name")
    conn.commit()

    with pytest.raises(IntegrityError) as raised:
        conn.execute(text(f"UPDATE case_people SET {change} WHERE id = :id"),
                     {"id": person, **conn.ids})
    conn.rollback()
    assert "immutable" in str(raised.value.orig)


def test_officer_name_and_confirmation_can_still_be_updated(conn):
    officer = _person(conn, name="Officer Entry")
    extracted = _person(conn, origin="EXTRACTED", source="A1", name="Extracted Name")

    conn.execute(text("UPDATE case_people SET name = 'Officer Entry Renamed' WHERE id = :id"),
                 {"id": officer})
    conn.execute(text(
        "UPDATE case_people SET confirmed_against_transcript_id = :A2, confirmed_at = :now "
        "WHERE id = :id"), {"id": extracted, "now": NOW, **conn.ids})
    conn.execute(text("UPDATE case_people SET name = 'Extracted Name' WHERE id = :id"),
                 {"id": extracted})  # unchanged value: allowed

    assert conn.execute(text("SELECT COUNT(*) FROM case_people WHERE confirmed_at IS NOT NULL")
                        ).scalar() == 1
