"""
Transcript provenance for entities and FIR drafts (M1.4, database layer):
migration 0003_transcript_provenance, the constraints it creates, and the
matching SQLAlchemy models and relationships.

Only the schema and the models are covered here. Nothing writes provenance
yet: extraction and FIR generation are changed in later milestones.

Every migration test uses a new SQLite file under pytest's temporary
directory. All rows are synthetic. Foreign keys are enforced on test
connections exactly as the application enforces them.
"""

import inspect as pyinspect
import re
import uuid
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from migration_support import (
    APP_TABLES, BACKEND_DIR, BASELINE, INTAKE_TRIGGERS, SEGMENT_TRIGGERS, OFFICER_TRIGGERS, PEOPLE_TRIGGERS, PROVENANCE, TRANSCRIPT_VERSIONS,
    REVIEW_TRIGGERS,
    config, connect, grant_deletion_permit, objects, revision, schema, without_version_table,
)

NOW = "2026-01-01 00:00:00"
EXTRACTED = "2026-02-02 02:02:02"
TABLES = ("cases", "transcripts", "entities", "fir_drafts")
TRIGGERS = {
    "transcripts_reject_update",
    "transcripts_reject_replace",
    "transcripts_parent_is_previous_version",
}
# Text chosen so that any normalisation, trimming or re-encoding would show.
INCIDENT = "  Leading space, \r\n line break, मेरा बटुआ, Café and Café  "


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(PROVENANCE).module


def _unquoted(ddl):
    """DDL with the quotes SQLite puts round the name of a renamed table removed."""
    return re.sub(r'^CREATE TABLE "(\w+)"', r"CREATE TABLE \1", ddl)


# Added to fir_drafts by 0006_rejection_attribution, 0007_rejection_reason
# and 0008_approval_time (and 0009_officer_auth) with ALTER TABLE ... ADD
# COLUMN, which SQLite writes into the table's DDL without create_all's line
# breaks.
ADDED_COLUMN_DDL = (", rejected_by VARCHAR(255), rejection_reason TEXT, approved_at DATETIME, "
                    "reviewed_by_officer_id UUID, approved_by_officer_id UUID, "
                    "rejected_by_officer_id UUID, \n\tPRIMARY KEY (id)")


# The entities column 0013_extractor_version adds, as SQLite and as create_all() write it
ENTITY_ADDED_COLUMN_DDL = (" DATETIME, extractor_version VARCHAR(32), \n\tPRIMARY KEY (id)",
                           " DATETIME, \n\textractor_version VARCHAR(32), \n\tPRIMARY KEY (id)")


def _as_created(ddl):
    """DDL with the columns 0006-0009 and 0013 added spaced as create_all() writes them; nothing else changes."""
    ddl = ddl.replace(*ENTITY_ADDED_COLUMN_DDL)
    return ddl.replace(ADDED_COLUMN_DDL, ", \n\trejected_by VARCHAR(255), "
                                         "\n\trejection_reason TEXT, "
                                         "\n\tapproved_at DATETIME, "
                                         "\n\treviewed_by_officer_id UUID, "
                                         "\n\tapproved_by_officer_id UUID, "
                                         "\n\trejected_by_officer_id UUID, \n\tPRIMARY KEY (id)")


def _rows(path, table):
    """All rows of a table as a sorted list (synthetic data only)."""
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


def _insert_case(connection):
    case_id = _hex()
    connection.execute(text(
        "INSERT INTO cases (id, language, status, created_at, updated_at) "
        "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now)"
    ), {"id": case_id, "now": NOW})
    return case_id


def _insert_versions(connection, case_id, count=1):
    """Version 1 and count - 1 corrections. Returns the version IDs in order."""
    ids, parent = [], None
    for number in range(1, count + 1):
        version_id = _hex()
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
            "identity_assurance, created_at) VALUES (:id, :case, :number, :parent, :origin, :text, "
            ":assurance, :now)"
        ), {"id": version_id, "case": case_id, "number": number, "parent": parent,
            "origin": "ASR_ORIGINAL" if number == 1 else "HUMAN_CORRECTION",
            "assurance": None if number == 1 else "UNAUTHENTICATED",
            "text": f"synthetic v{number}", "now": NOW})
        ids.append(version_id)
        parent = version_id
    return ids


def _insert_entity(connection, case_id, **provenance):
    entity_id = _hex()
    row = {"id": entity_id, "case": case_id, "incident": INCIDENT, "now": NOW}
    columns = "id, case_id, person_names, locations, dates, incident, raw_entities, created_at, updated_at"
    values = ":id, :case, '[\"Synthetic Person\"]', '[]', '[\"1 January\"]', :incident, NULL, :now, :now"
    for name, value in provenance.items():
        columns += f", {name}"
        values += f", :{name}"
        row[name] = value
    connection.execute(text(f"INSERT INTO entities ({columns}) VALUES ({values})"), row)
    return entity_id


def _insert_draft(connection, case_id, **provenance):
    draft_id = _hex()
    row = {"id": draft_id, "case": case_id, "now": NOW}
    columns = "id, case_id, content, status, officer_notes, reviewed_by, approved_by, created_at, updated_at"
    values = ":id, :case, 'synthetic draft', 'REVIEWED', 'synthetic note', 'synthetic reviewer', NULL, :now, :now"
    for name, value in provenance.items():
        columns += f", {name}"
        values += f", :{name}"
        row[name] = value
    connection.execute(text(f"INSERT INTO fir_drafts ({columns}) VALUES ({values})"), row)
    return draft_id


@pytest.fixture()
def head(tmp_path):
    """
    An empty database migrated to head (the schema the models describe).
    Tests about revision 0003 itself upgrade to PROVENANCE explicitly: later
    revisions have their own tests (test_case_registration_migration.py).
    """
    path = tmp_path / "head.db"
    command.upgrade(config(path), "head")
    return path


@pytest.fixture()
def at_0003(tmp_path):
    """An empty database migrated to exactly 0003."""
    path = tmp_path / "at_0003.db"
    command.upgrade(config(path), PROVENANCE)
    return path


@pytest.fixture()
def at_0002(tmp_path):
    """
    A database at 0002 holding data from before provenance existed: a case
    with three transcript versions, entities and a draft; a case with one
    version and entities only; a case with a transcript and nothing else.
    """
    path = tmp_path / "at_0002.db"
    command.upgrade(config(path), TRANSCRIPT_VERSIONS)
    engine = connect(path)
    with engine.begin() as connection:
        corrected = _insert_case(connection)
        _insert_versions(connection, corrected, count=3)
        _insert_entity(connection, corrected)
        _insert_draft(connection, corrected)
        entities_only = _insert_case(connection)
        _insert_versions(connection, entities_only)
        _insert_entity(connection, entities_only)
        _insert_versions(connection, _insert_case(connection))
    engine.dispose()
    return path


@pytest.fixture()
def conn(head):
    """
    Connection to a migrated database with two cases: A has versions 1 and
    2, B has version 1. Each has an entity row and a draft, without provenance.
    """
    engine = connect(head)
    with engine.connect() as connection:
        info = connection.info
        info["a"], info["b"] = _insert_case(connection), _insert_case(connection)
        info["a1"], info["a2"] = _insert_versions(connection, info["a"], count=2)
        (info["b1"],) = _insert_versions(connection, info["b"])
        info["entity_a"] = _insert_entity(connection, info["a"])
        info["draft_a"] = _insert_draft(connection, info["a"])
        connection.commit()
        yield connection
        connection.rollback()
    engine.dispose()


def _rejected(connection, statement, params=None):
    with pytest.raises(IntegrityError) as raised:
        connection.execute(text(statement), params or {})
    connection.rollback()
    return str(raised.value.orig)


def _provenance(connection, table, row_id):
    columns = "source_transcript_id, extracted_at" if table == "entities" else "source_transcript_id"
    return tuple(connection.execute(
        text(f"SELECT {columns} FROM {table} WHERE id = :id"), {"id": row_id}).one())


# --- Fresh database to head ------------------------------------------------------

def test_fresh_database_upgrades_to_0003(tmp_path):
    head = tmp_path / "at_0003.db"
    command.upgrade(config(head), PROVENANCE)
    snapshot = schema(head)

    assert revision(head) == [PROVENANCE]
    assert set(snapshot["tables"]) == APP_TABLES | {"alembic_version"}
    assert {name for kind, name in snapshot["objects"] if kind == "trigger"} == TRIGGERS


def test_revision_id_fits_the_version_table():
    """alembic_version.version_num is VARCHAR(32)."""
    module = _migration_module()

    assert len(module.revision) <= 32
    assert module.down_revision == TRANSCRIPT_VERSIONS


def test_entities_table_has_the_approved_columns_and_constraints(head):
    table = schema(head)["tables"]["entities"]

    assert [(c[0], c[1], c[2]) for c in table["columns"]] == [
        ("id", "NUMERIC", False),  # declared UUID; SQLite reflects it as NUMERIC
        ("case_id", "NUMERIC", False),
        ("person_names", "JSON", False),
        ("locations", "JSON", False),
        ("dates", "JSON", False),
        ("incident", "TEXT", True),
        ("raw_entities", "JSON", True),
        ("created_at", "DATETIME", False),
        ("updated_at", "DATETIME", False),
        ("source_transcript_id", "NUMERIC", True),
        ("extracted_at", "DATETIME", True),
        ("extractor_version", "VARCHAR(32)", True),  # 0013_extractor_version
    ]
    assert table["foreign_keys"] == [
        (("case_id",), "cases", ("id",), "CASCADE"),
        (("case_id", "source_transcript_id"), "transcripts", ("case_id", "id"), "RESTRICT"),
    ]
    assert table["indexes"] == {
        "ix_entities_id": (("id",), False),
        "ix_entities_case_id": (("case_id",), True),
    }
    assert table["checks"] == [
        ("ck_entities_provenance_complete", "(source_transcript_id IS NULL) = (extracted_at IS NULL)"),
    ]


def test_fir_drafts_table_has_the_approved_columns_and_constraints(at_0003):
    # Revision 0003's table. Later revisions add columns (0006: rejected_by,
    # tested in test_rejection_attribution_migration.py; 0007: rejection_reason,
    # tested in test_rejection_reason_migration.py; 0008: approved_at, tested in
    # test_approval_time_migration.py).
    table = schema(at_0003)["tables"]["fir_drafts"]

    assert [(c[0], c[1], c[2]) for c in table["columns"]] == [
        ("id", "NUMERIC", False),
        ("case_id", "NUMERIC", False),
        ("content", "TEXT", False),
        ("status", "VARCHAR(8)", False),
        ("officer_notes", "TEXT", True),
        ("reviewed_by", "VARCHAR(255)", True),
        ("approved_by", "VARCHAR(255)", True),
        ("created_at", "DATETIME", False),
        ("updated_at", "DATETIME", False),
        ("source_transcript_id", "NUMERIC", True),
    ]
    assert table["foreign_keys"] == [
        (("case_id",), "cases", ("id",), "CASCADE"),
        (("case_id", "source_transcript_id"), "transcripts", ("case_id", "id"), "RESTRICT"),
    ]
    assert table["indexes"] == {
        "ix_fir_drafts_id": (("id",), False),
        "ix_fir_drafts_case_id": (("case_id",), True),
    }
    assert table["checks"] == []


def test_new_constraints_and_index_are_explicitly_named(head):
    ddl = objects(head)

    assert "CONSTRAINT fk_entities_source_transcript FOREIGN KEY" in ddl[("table", "entities")]
    assert "CONSTRAINT ck_entities_provenance_complete CHECK" in ddl[("table", "entities")]
    assert "CONSTRAINT fk_fir_drafts_source_transcript FOREIGN KEY" in ddl[("table", "fir_drafts")]
    assert ddl[("index", "uq_transcripts_case_id_id")] == (
        "CREATE UNIQUE INDEX uq_transcripts_case_id_id ON transcripts (case_id, id)")


def test_declared_uuid_type_survives_the_rebuilds(head):
    """The rebuilds must not turn the declared UUID type into NUMERIC."""
    ddl = objects(head)

    for table in ("entities", "fir_drafts"):
        assert "id UUID NOT NULL" in ddl[("table", table)]
        assert "case_id UUID NOT NULL" in ddl[("table", table)]
        assert "source_transcript_id UUID" in ddl[("table", table)]
        assert "NUMERIC" not in ddl[("table", table)]


def test_0003_changes_only_what_it_says(tmp_path, at_0003):
    """Compared with 0002: one index added, two tables extended, nothing else."""
    before_path = tmp_path / "at_0002.db"
    command.upgrade(config(before_path), TRANSCRIPT_VERSIONS)
    before, after = objects(before_path), objects(at_0003)

    changed = {key for key in before if "alembic_version" not in key[1] and before[key] != after[key]}
    assert changed == {("table", "entities"), ("table", "fir_drafts")}
    assert set(after) - set(before) == {("index", "uq_transcripts_case_id_id")}
    assert set(before) - set(after) == set()


def test_repeated_upgrade_changes_nothing(at_0002):
    command.upgrade(config(at_0002), PROVENANCE)
    before = schema(at_0002), _all_rows(at_0002)

    command.upgrade(config(at_0002), PROVENANCE)

    assert (schema(at_0002), _all_rows(at_0002)) == before


# --- Existing data: 0002 -> 0003 -------------------------------------------------

def test_existing_database_upgrades_from_0002_to_0003(at_0002, at_0003):
    command.upgrade(config(at_0002), PROVENANCE)

    assert revision(at_0002) == [PROVENANCE]
    assert schema(at_0002) == schema(at_0003)


def test_existing_entity_and_draft_rows_are_preserved_exactly(at_0002):
    before = _all_rows(at_0002)
    assert (len(before["entities"]), len(before["fir_drafts"])) == (2, 1)

    command.upgrade(config(at_0002), PROVENANCE)

    after = _all_rows(at_0002)
    # every existing value is unchanged; the new columns come last
    assert [row[:9] for row in after["entities"]] == before["entities"]
    assert [row[:9] for row in after["fir_drafts"]] == before["fir_drafts"]
    assert INCIDENT in {row[5] for row in after["entities"]}
    assert after["cases"] == before["cases"]
    assert after["transcripts"] == before["transcripts"]


def test_no_provenance_is_invented_for_existing_rows(at_0002):
    command.upgrade(config(at_0002), PROVENANCE)

    after = _all_rows(at_0002)
    assert [row[9:] for row in after["entities"]] == [(None, None), (None, None)]
    assert [row[9:] for row in after["fir_drafts"]] == [(None,)]


def test_database_from_before_migrations_keeps_its_rows_through_to_0003(tmp_path):
    """Baseline data -> 0002 -> 0003 in one upgrade."""
    path = tmp_path / "legacy.db"
    command.upgrade(config(path), BASELINE)
    engine = connect(path)
    with engine.begin() as connection:
        case_id = _insert_case(connection)
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, text, created_at) VALUES (:id, :case, 'legacy text', :now)"
        ), {"id": _hex(), "case": case_id, "now": NOW})
        _insert_entity(connection, case_id)
        _insert_draft(connection, case_id)
    engine.dispose()
    before = _all_rows(path)

    command.upgrade(config(path), PROVENANCE)

    after = _all_rows(path)
    assert revision(path) == [PROVENANCE]
    assert [row[:9] for row in after["entities"]] == before["entities"]
    assert [row[:9] for row in after["fir_drafts"]] == before["fir_drafts"]
    assert [row[9:] for row in after["entities"]] == [(None, None)]
    assert [row[9:] for row in after["fir_drafts"]] == [(None,)]


# --- The transcript triggers --------------------------------------------------------

def test_transcript_triggers_survive_the_migration(at_0002):
    before = _triggers(at_0002)
    assert {name for _kind, name in before} == TRIGGERS

    command.upgrade(config(at_0002), PROVENANCE)

    assert _triggers(at_0002) == before  # same three triggers, identical definitions


def test_transcripts_are_still_immutable_after_the_migration(at_0002):
    command.upgrade(config(at_0002), PROVENANCE)
    engine = connect(at_0002)
    with engine.connect() as connection:
        assert "immutable" in _rejected(connection, "UPDATE transcripts SET text = 'changed'")
        assert "immutable" in _rejected(connection, (
            "INSERT OR REPLACE INTO transcripts (id, case_id, version_number, origin, text, created_at) "
            "SELECT id, case_id, version_number, origin, 'REPLACEMENT', created_at "
            "FROM transcripts WHERE version_number = 1"
        ))
        case_id = connection.execute(text(
            "SELECT case_id FROM transcripts WHERE version_number = 3")).scalar()
        assert "previous version" in _rejected(connection, (
            "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
            "identity_assurance, created_at) SELECT :id, case_id, 4, id, 'HUMAN_CORRECTION', 'x', "
            "'UNAUTHENTICATED', :now FROM transcripts WHERE case_id = :case AND version_number = 1"
        ), {"id": _hex(), "case": case_id, "now": NOW})
    engine.dispose()


def test_migration_stops_when_a_transcript_trigger_is_missing(at_0002):
    engine = connect(at_0002)
    with engine.begin() as connection:
        connection.execute(text("DROP TRIGGER transcripts_reject_update"))
    engine.dispose()
    before = schema(at_0002), _all_rows(at_0002)

    with pytest.raises(RuntimeError, match="transcript triggers are not all present before"):
        command.upgrade(config(at_0002), PROVENANCE)

    assert (schema(at_0002), _all_rows(at_0002)) == before
    assert revision(at_0002) == [TRANSCRIPT_VERSIONS]


# --- Constraints ---------------------------------------------------------------------

def test_same_case_transcript_reference_is_accepted(conn):
    info = conn.info

    conn.execute(text(
        "UPDATE entities SET source_transcript_id = :source, extracted_at = :at WHERE id = :id"
    ), {"source": info["a2"], "at": EXTRACTED, "id": info["entity_a"]})
    conn.execute(text("UPDATE fir_drafts SET source_transcript_id = :source WHERE id = :id"),
                 {"source": info["a1"], "id": info["draft_a"]})
    conn.commit()

    assert _provenance(conn, "entities", info["entity_a"]) == (info["a2"], EXTRACTED)
    assert _provenance(conn, "fir_drafts", info["draft_a"]) == (info["a1"],)
    assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []


def test_new_rows_can_be_stored_with_or_without_provenance(conn):
    info = conn.info

    _insert_entity(conn, info["b"])
    _insert_draft(conn, info["b"], source_transcript_id=info["b1"])
    conn.commit()

    assert conn.execute(text(
        "SELECT source_transcript_id, extracted_at FROM entities WHERE case_id = :case"
    ), {"case": info["b"]}).one() == (None, None)


@pytest.mark.parametrize("table, extra", [
    ("entities", ", extracted_at = '2026-02-02 02:02:02'"),
    ("fir_drafts", ""),
])
def test_cross_case_transcript_reference_is_rejected(conn, table, extra):
    """Case A's row cannot name a version of case B."""
    info = conn.info
    row_id = info["entity_a"] if table == "entities" else info["draft_a"]

    message = _rejected(
        conn, f"UPDATE {table} SET source_transcript_id = :source{extra} WHERE id = :id",
        {"source": info["b1"], "id": row_id})

    assert "FOREIGN KEY constraint failed" in message
    assert _provenance(conn, table, row_id)[0] is None


@pytest.mark.parametrize("table, extra", [
    ("entities", ", extracted_at = '2026-02-02 02:02:02'"),
    ("fir_drafts", ""),
])
def test_nonexistent_transcript_reference_is_rejected(conn, table, extra):
    info = conn.info
    row_id = info["entity_a"] if table == "entities" else info["draft_a"]

    message = _rejected(
        conn, f"UPDATE {table} SET source_transcript_id = :source{extra} WHERE id = :id",
        {"source": _hex(), "id": row_id})

    assert "FOREIGN KEY constraint failed" in message
    assert _provenance(conn, table, row_id)[0] is None


def test_source_transcript_without_extracted_at_is_rejected(conn):
    info = conn.info

    message = _rejected(conn, "UPDATE entities SET source_transcript_id = :source WHERE id = :id",
                        {"source": info["a2"], "id": info["entity_a"]})

    assert "ck_entities_provenance_complete" in message
    assert _provenance(conn, "entities", info["entity_a"]) == (None, None)


def test_extracted_at_without_source_transcript_is_rejected(conn):
    info = conn.info

    message = _rejected(conn, "UPDATE entities SET extracted_at = :at WHERE id = :id",
                        {"at": EXTRACTED, "id": info["entity_a"]})

    assert "ck_entities_provenance_complete" in message
    assert _provenance(conn, "entities", info["entity_a"]) == (None, None)


def test_half_of_a_stored_provenance_cannot_be_removed(conn):
    info = conn.info
    conn.execute(text(
        "UPDATE entities SET source_transcript_id = :source, extracted_at = :at WHERE id = :id"
    ), {"source": info["a2"], "at": EXTRACTED, "id": info["entity_a"]})
    conn.commit()

    for column in ("source_transcript_id", "extracted_at"):
        message = _rejected(conn, f"UPDATE entities SET {column} = NULL WHERE id = :id",
                            {"id": info["entity_a"]})
        assert "ck_entities_provenance_complete" in message

    assert _provenance(conn, "entities", info["entity_a"]) == (info["a2"], EXTRACTED)


@pytest.mark.parametrize("table", ["entities", "fir_drafts"])
def test_a_referenced_transcript_version_cannot_be_deleted(conn, table):
    """
    Version 2 of case A has no later correction, so only the provenance
    reference can be what stops its deletion; once the reference is gone the
    same delete succeeds. Both deletes run under case A's deletion permit
    (0012_transcript_segments), so the version guard is not what is tested.
    """
    info = conn.info
    if table == "entities":
        conn.execute(text(
            "UPDATE entities SET source_transcript_id = :source, extracted_at = :at WHERE id = :id"
        ), {"source": info["a2"], "at": EXTRACTED, "id": info["entity_a"]})
    else:
        conn.execute(text("UPDATE fir_drafts SET source_transcript_id = :source WHERE id = :id"),
                     {"source": info["a2"], "id": info["draft_a"]})
    conn.commit()

    grant_deletion_permit(conn, info["a"])
    message = _rejected(conn, "DELETE FROM transcripts WHERE id = :id", {"id": info["a2"]})

    assert "FOREIGN KEY constraint failed" in message
    assert conn.execute(text("SELECT COUNT(*) FROM transcripts WHERE id = :id"),
                        {"id": info["a2"]}).scalar() == 1
    row_id = info["entity_a"] if table == "entities" else info["draft_a"]
    assert _provenance(conn, table, row_id)[0] == info["a2"]

    conn.execute(text(f"DELETE FROM {table} WHERE id = :id"), {"id": row_id})
    grant_deletion_permit(conn, info["a"])
    conn.execute(text("DELETE FROM transcripts WHERE id = :id"), {"id": info["a2"]})
    conn.commit()
    assert conn.execute(text("SELECT COUNT(*) FROM transcripts WHERE id = :id"),
                        {"id": info["a2"]}).scalar() == 0


# --- Migration safety ------------------------------------------------------------------

def test_migration_refuses_other_database_dialects():
    module = _migration_module()
    source = pyinspect.getsource(module)

    assert pyinspect.getsource(module.upgrade).split("\n")[1].strip() == "_require_sqlite()"
    assert "_require_sqlite()" in pyinspect.getsource(module.downgrade)
    assert "import models" not in source and "from models" not in source


@pytest.mark.parametrize("operation", ["upgrade", "downgrade"])
def test_failure_part_way_rolls_everything_back(at_0002, monkeypatch, operation):
    """Fails after entities has been rebuilt and while fir_drafts is being swapped in."""
    if operation == "downgrade":
        command.upgrade(config(at_0002), PROVENANCE)
    before = schema(at_0002), _all_rows(at_0002), revision(at_0002)

    original = Operations.rename_table

    def failing(self, old_table_name, new_table_name, **kwargs):
        if new_table_name == "fir_drafts":
            raise RuntimeError("synthetic failure")
        return original(self, old_table_name, new_table_name, **kwargs)

    monkeypatch.setattr(Operations, "rename_table", failing)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        if operation == "upgrade":
            command.upgrade(config(at_0002), PROVENANCE)
        else:
            command.downgrade(config(at_0002), TRANSCRIPT_VERSIONS)

    assert (schema(at_0002), _all_rows(at_0002), revision(at_0002)) == before

    # ... and the same database migrates cleanly afterwards
    monkeypatch.undo()
    command.upgrade(config(at_0002), PROVENANCE)
    assert revision(at_0002) == [PROVENANCE]


def test_existing_foreign_key_violation_stops_the_migration_without_repair(at_0002):
    """An orphan row is reported by count only and nothing is changed."""
    orphan_case = _hex()
    engine = connect(at_0002, foreign_keys=False)
    with engine.begin() as connection:
        _insert_entity(connection, orphan_case)
    engine.dispose()
    before = schema(at_0002), _all_rows(at_0002)

    with pytest.raises(RuntimeError) as raised:
        command.upgrade(config(at_0002), PROVENANCE)

    message = str(raised.value)
    assert "1 violation(s)" in message
    assert orphan_case not in message and "Synthetic Person" not in message
    assert (schema(at_0002), _all_rows(at_0002)) == before  # the orphan row is still there
    assert revision(at_0002) == [TRANSCRIPT_VERSIONS]


# --- Downgrade ----------------------------------------------------------------------------

def test_downgrade_restores_the_0002_schema_and_keeps_the_rows(at_0002):
    schema_at_0002, rows_at_0002 = schema(at_0002), _all_rows(at_0002)
    command.upgrade(config(at_0002), PROVENANCE)

    command.downgrade(config(at_0002), TRANSCRIPT_VERSIONS)

    assert revision(at_0002) == [TRANSCRIPT_VERSIONS]
    assert _all_rows(at_0002) == rows_at_0002
    restored = schema(at_0002)
    assert restored["tables"] == schema_at_0002["tables"]
    assert {name for kind, name in restored["objects"] if kind == "trigger"} == TRIGGERS
    assert ("index", "uq_transcripts_case_id_id") not in restored["objects"]
    # identical DDL apart from the quoted name SQLite writes when renaming
    assert {key: _unquoted(ddl) for key, ddl in restored["objects"].items()} == {
        key: _unquoted(ddl) for key, ddl in schema_at_0002["objects"].items()}


def test_downgrade_then_upgrade_again(at_0002):
    command.upgrade(config(at_0002), PROVENANCE)
    at_head = schema(at_0002), _all_rows(at_0002)

    command.downgrade(config(at_0002), TRANSCRIPT_VERSIONS)
    command.upgrade(config(at_0002), PROVENANCE)

    assert (schema(at_0002), _all_rows(at_0002)) == at_head


def test_downgrade_to_base_and_back_on_an_empty_database(head):
    before = schema(head)

    command.downgrade(config(head), "base")
    assert set(schema(head)["tables"]) == {"alembic_version"}

    command.upgrade(config(head), "head")
    assert schema(head) == before


@pytest.mark.parametrize("carrier", ["entity", "draft"])
def test_downgrade_refuses_and_changes_nothing_when_provenance_exists(at_0002, carrier):
    command.upgrade(config(at_0002), PROVENANCE)
    engine = connect(at_0002)
    with engine.begin() as connection:
        source = connection.execute(text(
            "SELECT id, case_id FROM transcripts WHERE version_number = 3")).one()
        if carrier == "entity":
            connection.execute(text(
                "UPDATE entities SET source_transcript_id = :source, extracted_at = :at "
                "WHERE case_id = :case"
            ), {"source": source.id, "at": EXTRACTED, "case": source.case_id})
        else:
            connection.execute(text(
                "UPDATE fir_drafts SET source_transcript_id = :source WHERE case_id = :case"
            ), {"source": source.id, "case": source.case_id})
    engine.dispose()
    before = schema(at_0002), _all_rows(at_0002)

    with pytest.raises(RuntimeError, match="Refusing to downgrade") as raised:
        command.downgrade(config(at_0002), TRANSCRIPT_VERSIONS)

    message = str(raised.value)
    assert "1 entity or draft row(s)" in message and "Nothing was changed" in message
    assert source.id not in message and source.case_id not in message
    assert (schema(at_0002), _all_rows(at_0002)) == before
    assert revision(at_0002) == [PROVENANCE]


def test_downgrade_checks_before_it_changes_anything():
    """The refusal comes before the first schema operation of downgrade()."""
    source = pyinspect.getsource(_migration_module().downgrade)

    assert source.index("Refusing to downgrade") < source.index("_rebuild(")
    assert source.index("Refusing to downgrade") < source.index("op.drop_index")


# --- SQLAlchemy models -----------------------------------------------------------------------

def _create_all(path):
    from database import Base
    from models import models  # noqa: F401

    engine = connect(path)
    Base.metadata.create_all(engine)
    return engine


def test_model_schema_matches_the_migrated_schema(head, tmp_path):
    """Tables, columns, keys, indexes, constraints and DDL of the model equal 0003."""
    reference = tmp_path / "reference.db"
    _create_all(reference).dispose()

    migrated = without_version_table(schema(head))
    modelled = schema(reference)

    assert migrated["tables"] == modelled["tables"]
    assert set(migrated["objects"]) == set(modelled["objects"])
    for key in (("table", "entities"), ("table", "fir_drafts"), ("index", "uq_transcripts_case_id_id")):
        # exact DDL, apart from the quotes SQLite puts round a renamed table
        # and the spacing ALTER TABLE ... ADD COLUMN writes (0006-0008)
        assert _as_created(_unquoted(migrated["objects"][key])) == modelled["objects"][key], key


def test_autogenerate_finds_no_difference_from_the_models(head):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from database import Base
    from models import models  # noqa: F401

    engine = connect(head)
    try:
        with engine.connect() as connection:
            # Type comparison is off: SQLite reflects the declared type "UUID"
            # as NUMERIC. Declared types are compared exactly by the DDL test.
            context = MigrationContext.configure(connection, opts={"compare_type": False})
            diff = compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()
    assert diff == []


def test_constraint_names_in_model_and_migration_are_identical():
    from models.models import Entity, FIRDraft, Transcript

    module = _migration_module()

    def names(model):
        return {constraint.name for constraint in model.__table__.constraints if constraint.name}

    assert {module.ENTITY_SOURCE_FK, module.ENTITY_PROVENANCE_CHECK} == names(Entity)
    assert {module.DRAFT_SOURCE_FK} == names(FIRDraft)
    assert module.PARENT_KEY_INDEX in {index.name for index in Transcript.__table__.indexes}
    # the parent key is a unique index, not a UNIQUE constraint (the migration can only add an index)
    assert module.PARENT_KEY_INDEX not in names(Transcript)


def test_provenance_columns_have_no_default_and_are_never_set_implicitly():
    """Nothing may fill provenance in on insert or on an unrelated update."""
    from models.models import Entity, FIRDraft

    for column in (Entity.__table__.c.source_transcript_id, Entity.__table__.c.extracted_at,
                   FIRDraft.__table__.c.source_transcript_id):
        assert column.nullable is True
        assert column.default is None and column.server_default is None
        assert column.onupdate is None and column.server_onupdate is None


def test_provenance_relationships_are_one_directional_many_to_one():
    from sqlalchemy.orm import MANYTOONE, configure_mappers
    from models.models import Entity, FIRDraft, Transcript

    configure_mappers()
    for model in (Entity, FIRDraft):
        relation = model.source_transcript.property
        assert relation.mapper.class_ is Transcript
        assert relation.direction is MANYTOONE
        assert relation.viewonly is False
        assert relation.back_populates is None and relation.backref is None
        assert [column.name for column in relation.local_columns] == ["source_transcript_id"]
        assert not relation.cascade.delete and not relation.cascade.delete_orphan

    # no reverse collection: Transcript does not point at entities or drafts
    targets = {relation.mapper.class_ for relation in Transcript.__mapper__.relationships}
    assert Entity not in targets and FIRDraft not in targets
    # (segments, 0012_transcript_segments: the version's own timed segments)
    assert {relation.key for relation in Transcript.__mapper__.relationships} == {"case", "parent", "segments"}


class _Statements:
    """Records the SQL an engine executes (statement text only, never values)."""

    def __init__(self, engine):
        self.log = []
        event.listen(engine, "before_cursor_execute", self._record)

    def _record(self, _conn, _cursor, statement, _params, _context, _many):
        self.log.append(" ".join(statement.split()))

    def starting_with(self, *verbs):
        return [statement for statement in self.log if statement.split()[0] in verbs]


@pytest.fixture()
def orm(head):
    """ORM session on a migrated database, with foreign keys enforced."""
    engine = connect(head)
    session = sessionmaker(bind=engine, autoflush=False)()
    session.info["statements"] = _Statements(engine)
    yield session
    session.close()
    engine.dispose()


def _orm_case(session, versions, entity_source=None, draft_source=None):
    """A case with a version chain and, optionally, an entity row and a draft with provenance."""
    from models.models import (
        Case, CaseStatusEnum, Entity, FIRDraft, IdentityAssurance, LanguageEnum,
        Transcript, TranscriptOrigin,
    )

    case = Case(language=LanguageEnum.ENGLISH)
    previous = Transcript(version_number=1, origin=TranscriptOrigin.ASR_ORIGINAL, text="synthetic v1")
    case.transcripts.append(previous)
    for number in range(2, versions + 1):
        previous = Transcript(
            version_number=number, origin=TranscriptOrigin.HUMAN_CORRECTION, parent=previous,
            identity_assurance=IdentityAssurance.UNAUTHENTICATED, text=f"synthetic v{number}",
        )
        case.transcripts.append(previous)
    session.add(case)
    session.flush()
    if entity_source:
        session.add(Entity(
            case_id=case.id, person_names=["Synthetic Person"], locations=[], dates=[],
            incident="synthetic incident", raw_entities=[],
            source_transcript=case.transcripts[entity_source - 1],
            extracted_at=datetime(2026, 2, 2, 2, 2, 2),
        ))
    if draft_source:
        session.add(FIRDraft(
            case_id=case.id, content="synthetic draft", status=CaseStatusEnum.DRAFT,
            source_transcript=case.transcripts[draft_source - 1],
        ))
    session.commit()
    return case.id


def _case_rows(session, case_id):
    """Every stored row of one case, read with plain SQL."""
    rows = {}
    for table, key in (("cases", "id"), ("transcripts", "case_id"),
                       ("entities", "case_id"), ("fir_drafts", "case_id")):
        rows[table] = sorted(tuple(row) for row in session.execute(
            text(f"SELECT * FROM {table} WHERE {key} = :case"), {"case": case_id.hex}))
    return rows


def test_model_stores_and_reads_provenance_through_the_relationships(orm):
    from models.models import Entity, FIRDraft

    case_id = _orm_case(orm, versions=3, entity_source=2, draft_source=3)
    orm.expire_all()

    entity = orm.query(Entity).filter(Entity.case_id == case_id).one()
    draft = orm.query(FIRDraft).filter(FIRDraft.case_id == case_id).one()
    assert entity.source_transcript.version_number == 2
    assert entity.source_transcript_id == entity.source_transcript.id
    assert entity.extracted_at == datetime(2026, 2, 2, 2, 2, 2)
    assert draft.source_transcript.version_number == 3
    assert entity.source_transcript.case_id == draft.source_transcript.case_id == case_id


def test_model_leaves_provenance_null_unless_it_is_given(orm):
    from models.models import Case, CaseStatusEnum, Entity, FIRDraft, LanguageEnum

    case = Case(language=LanguageEnum.ENGLISH)
    orm.add(case)
    orm.flush()
    orm.add(Entity(case_id=case.id, person_names=[], locations=[], dates=[]))
    orm.add(FIRDraft(case_id=case.id, content="synthetic draft", status=CaseStatusEnum.DRAFT))
    orm.commit()

    assert orm.execute(text("SELECT source_transcript_id, extracted_at FROM entities")).one() == (None, None)
    assert orm.execute(text("SELECT source_transcript_id FROM fir_drafts")).one() == (None,)


def test_model_cannot_point_at_another_cases_version(orm):
    from models.models import Entity, Transcript

    case_a = _orm_case(orm, versions=1, entity_source=1)
    case_b = _orm_case(orm, versions=1)
    entity = orm.query(Entity).filter(Entity.case_id == case_a).one()
    entity.source_transcript = orm.query(Transcript).filter(Transcript.case_id == case_b).one()

    with pytest.raises(IntegrityError):
        orm.commit()
    orm.rollback()

    assert orm.query(Entity).filter(Entity.case_id == case_a).one().source_transcript.case_id == case_a


def test_unrelated_entity_update_leaves_provenance_unchanged(orm):
    """What a human edit of the lists does: provenance stays, updated_at moves."""
    from models.models import Entity

    case_id = _orm_case(orm, versions=2, entity_source=2)
    before = _case_rows(orm, case_id)["entities"][0]

    entity = orm.query(Entity).filter(Entity.case_id == case_id).one()
    entity.person_names = ["Edited Person"]
    orm.commit()

    after = _case_rows(orm, case_id)["entities"][0]
    assert after[9:] == before[9:]                      # source_transcript_id, extracted_at
    assert after[2] != before[2] and after[8] != before[8]  # person_names, updated_at


# --- Deletion ------------------------------------------------------------------------------------

def test_deleting_a_case_with_provenance_removes_it_and_nothing_else(orm):
    """
    The real deletion function, on a case with three versions, an entity row
    naming version 2 and a draft naming version 3. A second case with its
    own provenance must be untouched.
    """
    from models.models import Case
    from services.case_files import delete_case_and_files

    doomed = _orm_case(orm, versions=3, entity_source=2, draft_source=3)
    kept = _orm_case(orm, versions=2, entity_source=2, draft_source=1)
    kept_before = _case_rows(orm, kept)
    assert [len(kept_before[table]) for table in TABLES] == [1, 2, 1, 1]
    assert orm.execute(text("PRAGMA foreign_keys")).scalar() == 1
    orm.expire_all()

    statements = orm.info["statements"]
    statements.log.clear()
    case = orm.query(Case).filter(Case.id == doomed).first()  # as the routes load it
    result = delete_case_and_files(orm, case)

    assert result == {"files_deleted": 0, "files_pending_cleanup": 0}
    assert _case_rows(orm, doomed) == {table: [] for table in TABLES}
    assert _case_rows(orm, kept) == kept_before
    assert orm.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    assert {row[0] for row in orm.execute(text(
        "SELECT name FROM sqlite_master WHERE type = 'trigger'"))} == TRIGGERS | PEOPLE_TRIGGERS | OFFICER_TRIGGERS | INTAKE_TRIGGERS | SEGMENT_TRIGGERS | REVIEW_TRIGGERS

    # Provenance was never set to NULL on the way: the session issued no
    # UPDATE at all, and deleted the referring rows before the versions.
    assert statements.starting_with("UPDATE") == []
    deleted = [statement.split()[2] for statement in statements.starting_with("DELETE")]
    assert sorted(deleted) == ["cases", "entities", "fir_drafts", "transcripts", "transcripts", "transcripts"]
    assert max(deleted.index("entities"), deleted.index("fir_drafts")) < deleted.index("transcripts")
    assert deleted[-1] == "cases"


def test_case_deletion_order_is_stable(orm):
    """Repeated, so that an ordering that only works by chance would show."""
    from models.models import Case
    from services.case_files import delete_case_and_files

    kept = _orm_case(orm, versions=3, entity_source=1, draft_source=2)
    kept_before = _case_rows(orm, kept)

    for _ in range(15):
        doomed = _orm_case(orm, versions=3, entity_source=2, draft_source=3)
        orm.expire_all()
        delete_case_and_files(orm, orm.query(Case).filter(Case.id == doomed).first())
        assert _case_rows(orm, doomed) == {table: [] for table in TABLES}

    assert _case_rows(orm, kept) == kept_before
    assert orm.execute(text("SELECT COUNT(*) FROM cases")).scalar() == 1
    assert orm.execute(text("PRAGMA foreign_key_check")).fetchall() == []


@pytest.mark.parametrize("carrier", ["entity", "draft"])
def test_deleting_one_referenced_version_through_the_model_is_refused(orm, carrier):
    """
    Version 2 is the newest, so no later correction protects it: only the
    provenance reference does. The refusal must come from that foreign key,
    not from the session first setting the reference to NULL. The case's
    deletion permit is granted, so the version guard (0012) is not what refuses.
    """
    from models.models import Transcript

    case_id = _orm_case(orm, versions=2,
                        entity_source=2 if carrier == "entity" else None,
                        draft_source=2 if carrier == "draft" else None)
    before = _case_rows(orm, case_id)
    orm.expire_all()
    grant_deletion_permit(orm, case_id)

    statements = orm.info["statements"]
    statements.log.clear()
    orm.delete(orm.query(Transcript).filter(
        Transcript.case_id == case_id, Transcript.version_number == 2).one())
    with pytest.raises(IntegrityError) as raised:
        orm.commit()
    orm.rollback()

    assert "FOREIGN KEY constraint failed" in str(raised.value.orig)
    assert statements.starting_with("UPDATE") == []       # provenance was not touched
    assert statements.starting_with("DELETE") == [
        "DELETE FROM transcripts WHERE transcripts.id = ?"]
    assert _case_rows(orm, case_id) == before             # version and provenance still there
    table = "entities" if carrier == "entity" else "fir_drafts"
    assert before[table][0][9] is not None


# --- Through the application ------------------------------------------------------------------------

@pytest.mark.parametrize("endpoint", ["/api/review/case/{id}", "/api/upload/audio/{id}"])
def test_deletion_routes_remove_a_case_that_has_provenance(client, db, make_case, endpoint):
    """Both deletion routes, on the application's own (disposable) test database."""
    from models.models import (
        Case, CaseStatusEnum, Entity, FIRDraft, IdentityAssurance, Transcript, TranscriptOrigin,
    )

    def build():
        case = make_case(entities={"person_names": ["Synthetic Person"]})
        versions = [db.query(Transcript).filter(Transcript.case_id == case.id).one()]
        for number in (2, 3):
            versions.append(Transcript(
                case_id=case.id, version_number=number, parent=versions[-1],
                origin=TranscriptOrigin.HUMAN_CORRECTION, text=f"synthetic v{number}",
                identity_assurance=IdentityAssurance.UNAUTHENTICATED,
            ))
            db.add(versions[-1])
            db.flush()
        entity = db.query(Entity).filter(Entity.case_id == case.id).one()
        entity.source_transcript, entity.extracted_at = versions[1], datetime(2026, 2, 2, 2, 2, 2)
        db.add(FIRDraft(case_id=case.id, content="synthetic draft", status=CaseStatusEnum.DRAFT,
                        source_transcript=versions[2]))
        db.commit()
        return case.id

    doomed, kept = build(), build()
    kept_before = _case_rows(db, kept)
    db.expire_all()

    response = client.delete(endpoint.format(id=doomed))

    assert response.status_code == 200
    db.expire_all()
    assert _case_rows(db, doomed) == {table: [] for table in TABLES}
    assert _case_rows(db, kept) == kept_before
    assert db.query(Case).filter(Case.id == kept).count() == 1
    assert db.execute(text("PRAGMA foreign_key_check")).fetchall() == []
