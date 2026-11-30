"""
Transcript versions (M1.2): migration 0002_transcript_versions, the
constraints and triggers it creates, and the matching SQLAlchemy model.

Every database is a new SQLite file under pytest's temporary directory. All
rows are synthetic. Foreign keys are enforced on test connections exactly as
the application enforces them.
"""

import inspect as pyinspect
import re
import uuid

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from migration_support import (
    APP_TABLES, BACKEND_DIR, BASELINE, BASELINE_DDL, HEAD, INTAKE_TRIGGERS, SEGMENT_TRIGGERS, OFFICER_TABLES, OFFICER_TRIGGERS,
    CASE_OFFICER_TABLES, PEOPLE_TABLES, PEOPLE_TRIGGERS, REVIEW_TABLES, REVIEW_TRIGGERS, SEGMENT_TABLES, TRANSCRIPT_VERSIONS,
    build_legacy_database, config, connect, grant_deletion_permit, objects, revision, schema,
    without_version_table,
)

NOW = "2026-01-01 00:00:00"
TRIGGERS = {
    "transcripts_reject_update",
    "transcripts_reject_replace",
    "transcripts_parent_is_previous_version",
}

# Text chosen so that any normalisation, trimming or re-encoding would show.
LEGACY_TEXTS = [
    "  Leading and trailing spaces  ",
    "Line one\r\nLine two\n\tTabbed\n",
    "मेरा बटुआ चोरी हो गया है। Café and Café",
]


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(TRANSCRIPT_VERSIONS).module


def _insert_case(conn, case_id=None):
    case_id = case_id or _hex()
    conn.execute(text(
        "INSERT INTO cases (id, language, status, created_at, updated_at) "
        "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now)"
    ), {"id": case_id, "now": NOW})
    return case_id


def _insert_version(conn, case_id, version=1, origin="ASR_ORIGINAL", parent=None, **extra):
    row = {
        "id": _hex(), "case_id": case_id, "version_number": version,
        "parent_version_id": parent, "origin": origin, "text": f"synthetic v{version}",
        "asr_metadata": None, "author_label": None, "identity_assurance": None,
        "correction_reason": None, "created_at": NOW,
    }
    if origin == "HUMAN_CORRECTION":
        row["identity_assurance"] = "UNAUTHENTICATED"
    row.update(extra)
    columns = ", ".join(row)
    values = ", ".join(f":{name}" for name in row)
    conn.execute(text(f"INSERT INTO transcripts ({columns}) VALUES ({values})"), row)
    return row["id"]


def _unquoted(ddl):
    """DDL with the quotes SQLite puts round the name of a renamed table removed."""
    return re.sub(r'^CREATE TABLE "(\w+)"', r"CREATE TABLE \1", ddl)


def _rows(path, table):
    """All rows of a table as a sorted list (synthetic data only)."""
    engine = connect(path)
    try:
        with engine.connect() as conn:
            return sorted(tuple(row) for row in conn.execute(text(f"SELECT * FROM {table}")))
    finally:
        engine.dispose()


def _transcripts(path):
    engine = connect(path)
    try:
        with engine.connect() as conn:
            return {row["id"]: dict(row) for row in conn.execute(
                text("SELECT * FROM transcripts")).mappings()}
    finally:
        engine.dispose()


@pytest.fixture()
def head(tmp_path):
    """An empty database migrated to head."""
    path = tmp_path / "head.db"
    command.upgrade(config(path), "head")
    return path


@pytest.fixture()
def legacy(tmp_path):
    """
    A database at the baseline revision holding pre-versioning data: three
    cases with transcripts, one of them with entities and a FIR draft.
    """
    path = tmp_path / "legacy.db"
    command.upgrade(config(path), BASELINE)
    engine = connect(path)
    with engine.begin() as conn:
        for index, body in enumerate(LEGACY_TEXTS):
            case_id = _insert_case(conn)
            conn.execute(text(
                "INSERT INTO transcripts (id, case_id, text, audio_filename, duration_seconds, created_at) "
                "VALUES (:id, :case_id, :text, :audio, :duration, :now)"
            ), {"id": _hex(), "case_id": case_id, "text": body, "now": f"2026-01-0{index + 1} 10:00:00",
                "audio": None if index == 2 else f"synthetic-{index}.wav",
                "duration": None if index == 2 else "12.5"})
        conn.execute(text(
            "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, raw_entities, "
            "created_at, updated_at) VALUES (:id, :case_id, '[\"Synthetic Person\"]', '[]', '[]', "
            "'synthetic incident', NULL, :now, :now)"
        ), {"id": _hex(), "case_id": case_id, "now": NOW})
        conn.execute(text(
            "INSERT INTO fir_drafts (id, case_id, content, status, created_at, updated_at) "
            "VALUES (:id, :case_id, 'synthetic draft', 'DRAFT', :now, :now)"
        ), {"id": _hex(), "case_id": case_id, "now": NOW})
    engine.dispose()
    return path


@pytest.fixture()
def conn(head):
    """Connection to a migrated database with one case and its version 1."""
    engine = connect(head)
    with engine.connect() as connection:
        connection.info["case"] = _insert_case(connection)
        connection.info["v1"] = _insert_version(connection, connection.info["case"])
        connection.commit()
        yield connection
        connection.rollback()
    engine.dispose()


def _rejected(connection, statement, params=None):
    with pytest.raises(IntegrityError) as raised:
        connection.execute(text(statement), params or {})
    connection.rollback()
    return str(raised.value.orig)


def _version_rejected(connection, *args, **kwargs):
    with pytest.raises(IntegrityError) as raised:
        _insert_version(connection, *args, **kwargs)
    connection.rollback()
    return str(raised.value.orig)


# --- Empty database to head ----------------------------------------------------

def test_empty_database_migrates_to_head(head):
    snapshot = schema(head)

    assert revision(head) == [HEAD]
    assert set(snapshot["tables"]) == (APP_TABLES | PEOPLE_TABLES | OFFICER_TABLES | SEGMENT_TABLES | REVIEW_TABLES
                                       | CASE_OFFICER_TABLES | {"alembic_version"})
    # The head schema also has the case_people trigger of 0005_case_people
    assert {name for kind, name in snapshot["objects"] if kind == "trigger"} == \
        TRIGGERS | PEOPLE_TRIGGERS | OFFICER_TRIGGERS | INTAKE_TRIGGERS | SEGMENT_TRIGGERS | REVIEW_TRIGGERS
    assert not [key for key in snapshot["objects"] if key[0] == "view"]


def test_transcripts_table_has_the_approved_columns_and_constraints(head):
    table = schema(head)["tables"]["transcripts"]

    assert [(c[0], c[1], c[2]) for c in table["columns"]] == [
        ("id", "NUMERIC", False),  # declared UUID; SQLite reflects it as NUMERIC
        ("case_id", "NUMERIC", False),
        ("version_number", "INTEGER", False),
        ("parent_version_id", "NUMERIC", True),
        ("origin", "VARCHAR(32)", False),
        ("text", "TEXT", False),
        ("audio_filename", "VARCHAR(255)", True),
        ("duration_seconds", "VARCHAR(50)", True),
        ("asr_metadata", "JSON", True),
        ("author_label", "VARCHAR(255)", True),
        ("identity_assurance", "VARCHAR(32)", True),
        ("correction_reason", "TEXT", True),
        ("created_at", "DATETIME", False),
    ]
    assert table["foreign_keys"] == [
        (("case_id",), "cases", ("id",), "CASCADE"),
        (("parent_version_id",), "transcripts", ("id",), "RESTRICT"),
    ]
    assert table["indexes"] == {
        "ix_transcripts_id": (("id",), False),
        "ix_transcripts_case_id": (("case_id",), False),
        "ix_transcripts_parent_version_id": (("parent_version_id",), False),
        # added by 0003: parent key of the provenance foreign keys
        "uq_transcripts_case_id_id": (("case_id", "id"), True),
    }
    assert table["unique"] == [("uq_transcripts_case_id_version_number", ("case_id", "version_number"))]
    assert [name for name, _ in table["checks"]] == sorted([
        "ck_transcripts_version_number_positive",
        "ck_transcripts_origin_valid",
        "ck_transcripts_correction_has_parent",
        "ck_transcripts_only_first_version_has_no_parent",
        "ck_transcripts_later_versions_are_corrections",
        "ck_transcripts_not_its_own_parent",
        "ck_transcripts_identity_assurance_valid",
        "ck_transcripts_identity_assurance_on_corrections_only",
        "ck_transcripts_author_fields_on_corrections_only",
        "ck_transcripts_asr_metadata_on_asr_original_only",
    ])


def test_declared_uuid_type_survives_the_rebuild(head):
    """The rebuild must not turn the declared UUID type into NUMERIC."""
    ddl = objects(head)[("table", "transcripts")]

    assert "id UUID NOT NULL" in ddl
    assert "case_id UUID NOT NULL" in ddl
    assert "parent_version_id UUID" in ddl
    assert "NUMERIC" not in ddl


def test_other_tables_are_exactly_as_in_the_baseline(tmp_path):
    """0002 changes only transcripts: every other object keeps its baseline DDL."""
    path = tmp_path / "at_0002.db"
    command.upgrade(config(path), TRANSCRIPT_VERSIONS)
    after = objects(path)

    unchanged = {key: ddl for key, ddl in BASELINE_DDL.items()
                 if key not in {("table", "transcripts"), ("index", "ix_transcripts_case_id")}}
    for key, ddl in unchanged.items():
        assert after[key] == ddl, key

    new = {key for key in set(after) - set(BASELINE_DDL) if "alembic_version" not in key[1]}
    assert new == {
        ("index", "ix_transcripts_parent_version_id"),
        ("trigger", "transcripts_reject_update"),
        ("trigger", "transcripts_reject_replace"),
        ("trigger", "transcripts_parent_is_previous_version"),
    }


def test_repeated_upgrade_to_head_changes_nothing(head):
    before = schema(head)

    command.upgrade(config(head), "head")

    assert schema(head) == before
    assert revision(head) == [HEAD]


# --- Legacy backfill -------------------------------------------------------------

def test_existing_rows_become_version_one_legacy_unversioned(legacy):
    command.upgrade(config(legacy), "head")

    rows = _transcripts(legacy).values()
    assert len(rows) == len(LEGACY_TEXTS)
    for row in rows:
        assert row["origin"] == "LEGACY_UNVERSIONED"
        assert row["version_number"] == 1
        assert row["parent_version_id"] is None


def test_legacy_rows_are_never_classified_as_asr_original(legacy):
    command.upgrade(config(legacy), "head")

    origins = {row["origin"] for row in _transcripts(legacy).values()}
    assert origins == {"LEGACY_UNVERSIONED"}
    assert "ASR_ORIGINAL" not in origins


def test_nothing_is_invented_for_legacy_rows(legacy):
    """No ASR metadata, no author, no identity, no reason."""
    command.upgrade(config(legacy), "head")

    for row in _transcripts(legacy).values():
        assert row["asr_metadata"] is None
        assert row["author_label"] is None
        assert row["identity_assurance"] is None
        assert row["correction_reason"] is None


def test_transcript_text_and_existing_values_are_preserved_exactly(legacy):
    before = _transcripts(legacy)

    command.upgrade(config(legacy), "head")

    after = _transcripts(legacy)
    assert set(after) == set(before)
    for transcript_id, old in before.items():
        new = after[transcript_id]
        for column in ("id", "case_id", "text", "audio_filename", "duration_seconds", "created_at"):
            assert new[column] == old[column], column
    assert sorted(row["text"] for row in after.values()) == sorted(LEGACY_TEXTS)


def test_rows_of_other_tables_are_untouched(legacy):
    """0002 itself; what 0003 does to these rows is in test_transcript_provenance.py."""
    before = {table: _rows(legacy, table) for table in ("cases", "entities", "fir_drafts")}

    command.upgrade(config(legacy), TRANSCRIPT_VERSIONS)

    assert {table: _rows(legacy, table) for table in before} == before


def test_fresh_and_upgraded_databases_have_the_same_schema(head, legacy):
    command.upgrade(config(legacy), "head")

    assert schema(legacy) == schema(head)


def test_adopted_existing_database_upgrades_to_head(tmp_path):
    """Unmanaged database -> stamped after verification -> head."""
    existing = tmp_path / "existing.db"
    build_legacy_database(existing)
    engine = connect(existing)
    with engine.begin() as connection:
        case_id = _insert_case(connection)
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, text, created_at) VALUES (:id, :case, 'legacy text', :now)"
        ), {"id": _hex(), "case": case_id, "now": NOW})
    engine.dispose()
    cfg = config(existing)
    cfg.attributes["baseline_verified"] = True
    command.stamp(cfg, BASELINE)

    command.upgrade(config(existing), "head")

    (row,) = _transcripts(existing).values()
    assert (row["text"], row["origin"], row["version_number"]) == ("legacy text", "LEGACY_UNVERSIONED", 1)
    assert revision(existing) == [HEAD]


def test_a_legacy_row_can_be_corrected_and_keeps_its_label(legacy):
    command.upgrade(config(legacy), "head")
    legacy_row = next(iter(_transcripts(legacy).values()))
    engine = connect(legacy)
    with engine.begin() as connection:
        _insert_version(connection, legacy_row["case_id"], version=2,
                        origin="HUMAN_CORRECTION", parent=legacy_row["id"])
    engine.dispose()

    after = _transcripts(legacy)
    assert after[legacy_row["id"]] == legacy_row
    assert after[legacy_row["id"]]["origin"] == "LEGACY_UNVERSIONED"


# --- Trigger ordering and migration failure ----------------------------------------

def test_triggers_are_created_after_the_backfill(legacy):
    """
    The backfill and rebuild run on existing rows, so the migration can only
    succeed if the update trigger does not exist yet at that point; and the
    trigger creation is the last statement of upgrade().
    """
    command.upgrade(config(legacy), "head")
    assert {name for kind, name in objects(legacy) if kind == "trigger"} == TRIGGERS | PEOPLE_TRIGGERS | OFFICER_TRIGGERS | INTAKE_TRIGGERS | SEGMENT_TRIGGERS | REVIEW_TRIGGERS

    source = pyinspect.getsource(_migration_module().upgrade)
    statements = [line.strip() for line in source.splitlines()
                  if line.strip() and not line.strip().startswith("#")]
    assert statements[-1] == "_create_triggers()"
    assert source.count("_create_triggers()") == 1
    for earlier in ("INSERT INTO", "op.drop_table", "op.rename_table", "op.create_index", "not_legacy"):
        assert source.index(earlier) < source.index("_create_triggers()")


def test_failure_at_the_last_step_rolls_everything_back(legacy, monkeypatch):
    before_schema, before_rows = schema(legacy), _transcripts(legacy)

    original = Operations.execute

    def failing(self, sqltext, *args, **kwargs):
        if "CREATE TRIGGER" in str(sqltext):
            raise RuntimeError("synthetic failure")
        return original(self, sqltext, *args, **kwargs)

    # Fails at the very last step: columns added, rows copied, old table
    # dropped, new table renamed and indexed, checks passed.
    monkeypatch.setattr(Operations, "execute", failing)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(config(legacy), "head")

    assert schema(legacy) == before_schema
    assert _transcripts(legacy) == before_rows
    assert revision(legacy) == [BASELINE]

    # ... and the same database migrates cleanly afterwards
    monkeypatch.undo()
    command.upgrade(config(legacy), "head")
    assert revision(legacy) == [HEAD]


def test_existing_foreign_key_violation_stops_the_migration_without_repair(legacy):
    """An orphan row is reported by count only and nothing is changed."""
    orphan_case = _hex()
    engine = connect(legacy, foreign_keys=False)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, text, created_at) VALUES (:id, :case, 'orphan text', :now)"
        ), {"id": _hex(), "case": orphan_case, "now": NOW})
    engine.dispose()
    before_schema, before_rows = schema(legacy), _transcripts(legacy)

    with pytest.raises(RuntimeError) as raised:
        command.upgrade(config(legacy), "head")

    message = str(raised.value)
    assert "1 violation(s)" in message
    assert orphan_case not in message and "orphan text" not in message
    assert schema(legacy) == before_schema
    assert _transcripts(legacy) == before_rows  # the orphan row is still there
    assert revision(legacy) == [BASELINE]


def test_two_transcripts_for_one_case_stop_the_migration(legacy):
    """All legacy rows become version 1; a second row per case would collide."""
    engine = connect(legacy)
    with engine.begin() as connection:
        connection.execute(text("DROP INDEX ix_transcripts_case_id"))
        case_id = connection.execute(text("SELECT case_id FROM transcripts LIMIT 1")).scalar()
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, text, created_at) VALUES (:id, :case, 'second row', :now)"
        ), {"id": _hex(), "case": case_id, "now": NOW})
    engine.dispose()
    before_rows = _transcripts(legacy)

    with pytest.raises(RuntimeError, match="more than one transcript row"):
        command.upgrade(config(legacy), "head")

    assert _transcripts(legacy) == before_rows
    assert revision(legacy) == [BASELINE]


def test_migration_refuses_other_database_dialects():
    source = pyinspect.getsource(_migration_module())

    assert pyinspect.getsource(_migration_module().upgrade).split("\n")[1].strip() == "_require_sqlite()"
    assert "_require_sqlite()" in pyinspect.getsource(_migration_module().downgrade)
    assert "import models" not in source and "from models" not in source


# --- Constraints: origin / parent / version combinations ------------------------------

def test_valid_correction_chain_is_accepted(conn):
    case, v1 = conn.info["case"], conn.info["v1"]

    v2 = _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1,
                         author_label="typed label", correction_reason="typed reason")
    _insert_version(conn, case, version=3, origin="HUMAN_CORRECTION", parent=v2)
    conn.commit()

    assert conn.execute(text("SELECT COUNT(*) FROM transcripts")).scalar() == 3


def test_human_correction_requires_a_parent(conn):
    message = _version_rejected(conn, conn.info["case"], version=2, origin="HUMAN_CORRECTION", parent=None)

    assert "ck_transcripts_correction_has_parent" in message or "CHECK constraint failed" in message


@pytest.mark.parametrize("label, kwargs", [
    ("version 1 with a parent", dict(version=1, origin="ASR_ORIGINAL", parent="V1", new_case=True)),
    ("human correction as version 1", dict(version=1, origin="HUMAN_CORRECTION", new_case=True)),
    ("ASR original as a later version", dict(version=2, origin="ASR_ORIGINAL", parent="V1")),
    ("legacy as a later version", dict(version=2, origin="LEGACY_UNVERSIONED", parent="V1")),
    ("later version without a parent", dict(version=2, origin="ASR_ORIGINAL")),
    ("unknown origin", dict(version=1, origin="MACHINE_GUESS", new_case=True)),
    ("lower-case origin", dict(version=1, origin="asr_original", new_case=True)),
    ("version zero", dict(version=0, origin="ASR_ORIGINAL", new_case=True)),
    ("negative version", dict(version=-1, origin="ASR_ORIGINAL", new_case=True)),
    ("correction without identity assurance",
     dict(version=2, origin="HUMAN_CORRECTION", parent="V1", identity_assurance=None)),
    ("correction claiming an authenticated identity",
     dict(version=2, origin="HUMAN_CORRECTION", parent="V1", identity_assurance="AUTHENTICATED_OFFICER")),
    ("identity assurance on an ASR row",
     dict(version=1, origin="ASR_ORIGINAL", new_case=True, identity_assurance="UNAUTHENTICATED")),
    ("author on an ASR row", dict(version=1, origin="ASR_ORIGINAL", new_case=True, author_label="someone")),
    ("author on a legacy row", dict(version=1, origin="LEGACY_UNVERSIONED", new_case=True, author_label="someone")),
    ("reason on a legacy row", dict(version=1, origin="LEGACY_UNVERSIONED", new_case=True, correction_reason="why")),
    ("ASR metadata on a legacy row",
     dict(version=1, origin="LEGACY_UNVERSIONED", new_case=True, asr_metadata='{"engine": "x"}')),
    ("ASR metadata on a correction",
     dict(version=2, origin="HUMAN_CORRECTION", parent="V1", asr_metadata='{"engine": "x"}')),
    ("missing origin", dict(version=1, origin=None, new_case=True)),
    ("missing version number", dict(version=None, origin="ASR_ORIGINAL", new_case=True)),
])
def test_malformed_origin_parent_version_combinations_are_rejected(conn, label, kwargs):
    kwargs = dict(kwargs)
    case = conn.info["case"]
    if kwargs.pop("new_case", False):
        case = _insert_case(conn)
        conn.commit()
    if kwargs.get("parent") == "V1":
        kwargs["parent"] = conn.info["v1"]

    _version_rejected(conn, case, **kwargs)

    count = conn.execute(text("SELECT COUNT(*) FROM transcripts WHERE case_id = :c"), {"c": case}).scalar()
    assert count == (1 if case == conn.info["case"] else 0), label


def test_asr_metadata_is_optional_and_allowed_on_asr_original(conn):
    case = _insert_case(conn)
    _insert_version(conn, case, version=1, origin="ASR_ORIGINAL", asr_metadata='{"engine": "synthetic"}')
    conn.commit()

    values = [row[0] for row in conn.execute(text("SELECT asr_metadata FROM transcripts ORDER BY created_at, id"))]
    assert None in values                       # the fixture's version 1 has none
    assert '{"engine": "synthetic"}' in values


def test_case_and_version_number_are_unique_together(conn):
    case, v1 = conn.info["case"], conn.info["v1"]
    _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    conn.commit()

    # The replace trigger answers first; the UNIQUE constraint is still
    # there behind it (see the schema test and the test below).
    message = _version_rejected(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    assert "an existing version cannot be replaced" in message

    # a second version 1 for the same case collides too
    _version_rejected(conn, case, version=1, origin="ASR_ORIGINAL")

    # the same version number in another case is fine
    other = _insert_case(conn)
    _insert_version(conn, other, version=1)
    conn.commit()


def test_unique_constraint_still_holds_without_the_replace_trigger(conn):
    """The trigger is an addition, not a substitute for the constraint."""
    case, v1 = conn.info["case"], conn.info["v1"]
    conn.execute(text("DROP TRIGGER transcripts_reject_replace"))

    message = _version_rejected(conn, case, version=1, origin="ASR_ORIGINAL")

    assert "UNIQUE constraint failed: transcripts.case_id, transcripts.version_number" in message


def test_parent_must_exist(conn):
    _version_rejected(conn, conn.info["case"], version=2, origin="HUMAN_CORRECTION", parent=_hex())


def test_parent_must_belong_to_the_same_case(conn):
    other_case = _insert_case(conn)
    conn.commit()

    message = _version_rejected(conn, other_case, version=2, origin="HUMAN_CORRECTION", parent=conn.info["v1"])

    assert "previous version of the same case" in message


def test_parent_must_be_the_previous_version(conn):
    case, v1 = conn.info["case"], conn.info["v1"]
    _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    conn.commit()

    # version 3 naming version 1 (skipping 2) would fork the history
    message = _version_rejected(conn, case, version=3, origin="HUMAN_CORRECTION", parent=v1)
    assert "previous version of the same case" in message

    # a gap in numbering is refused as well
    _version_rejected(conn, case, version=5, origin="HUMAN_CORRECTION", parent=v1)


def test_a_version_cannot_be_its_own_parent(conn):
    own_id = _hex()

    _version_rejected(conn, conn.info["case"], version=2, origin="HUMAN_CORRECTION", id=own_id, parent=own_id)


def test_parent_rule_holds_even_without_foreign_key_enforcement(head):
    """The same-case rule is a trigger, so it does not depend on the PRAGMA."""
    engine = connect(head, foreign_keys=False)
    with engine.connect() as connection:
        case_a, case_b = _insert_case(connection), _insert_case(connection)
        v1 = _insert_version(connection, case_a)
        connection.commit()
        _version_rejected(connection, case_b, version=2, origin="HUMAN_CORRECTION", parent=v1)
    engine.dispose()


# --- Immutability: update trigger -------------------------------------------------------

@pytest.mark.parametrize("assignment", [
    "text = 'changed'",
    "text = text",                      # even a no-op update is refused
    "origin = 'ASR_ORIGINAL'",
    "version_number = 9",
    "parent_version_id = NULL",
    "case_id = id",
    "asr_metadata = '{}'",
    "author_label = 'someone'",
    "audio_filename = 'other.wav'",
    "created_at = '2030-01-01 00:00:00'",
])
def test_update_trigger_rejects_every_change(conn, assignment):
    before = conn.execute(text("SELECT * FROM transcripts")).fetchall()

    message = _rejected(conn, f"UPDATE transcripts SET {assignment}")

    assert "transcript versions are immutable" in message
    assert conn.execute(text("SELECT * FROM transcripts")).fetchall() == before


def test_a_legacy_row_cannot_be_relabelled_as_asr_original(legacy):
    command.upgrade(config(legacy), "head")
    engine = connect(legacy)
    with engine.connect() as connection:
        message = _rejected(connection, "UPDATE transcripts SET origin = 'ASR_ORIGINAL'")
        origins = {row[0] for row in connection.execute(text("SELECT origin FROM transcripts"))}
    engine.dispose()

    assert "transcript versions are immutable" in message
    assert origins == {"LEGACY_UNVERSIONED"}


def test_update_is_rejected_without_foreign_key_enforcement_too(head):
    engine = connect(head, foreign_keys=False)
    with engine.connect() as connection:
        _insert_version(connection, _insert_case(connection))
        connection.commit()
        _rejected(connection, "UPDATE transcripts SET text = 'changed'")
    engine.dispose()


# --- Immutability: INSERT OR REPLACE ---------------------------------------------------------

_REPLACEMENT = (
    "{verb} transcripts (id, case_id, version_number, parent_version_id, origin, text, created_at) "
    "VALUES (:id, :case_id, :version, :parent, :origin, 'REPLACEMENT TEXT', :now)"
)
_REPLACING_VERBS = ["INSERT OR REPLACE INTO", "REPLACE INTO"]


def _all_rows(connection):
    return sorted(tuple(row) for row in connection.execute(text("SELECT * FROM transcripts")))


@pytest.mark.parametrize("verb", _REPLACING_VERBS)
def test_replacing_a_row_by_its_id_is_rejected(conn, verb):
    before = _all_rows(conn)

    message = _rejected(conn, _REPLACEMENT.format(verb=verb), {
        "id": conn.info["v1"], "case_id": conn.info["case"], "version": 1,
        "parent": None, "origin": "ASR_ORIGINAL", "now": NOW,
    })

    assert "an existing version cannot be replaced" in message
    assert _all_rows(conn) == before


@pytest.mark.parametrize("verb", _REPLACING_VERBS)
def test_replacing_a_row_by_its_id_under_another_case_is_rejected(conn, verb):
    """Reusing an existing id is refused even with a different case/version."""
    other_case = _insert_case(conn)
    conn.commit()
    before = _all_rows(conn)

    _rejected(conn, _REPLACEMENT.format(verb=verb), {
        "id": conn.info["v1"], "case_id": other_case, "version": 1,
        "parent": None, "origin": "ASR_ORIGINAL", "now": NOW,
    })

    assert _all_rows(conn) == before


@pytest.mark.parametrize("verb", _REPLACING_VERBS)
def test_replacing_a_row_by_case_and_version_is_rejected(conn, verb):
    """A new id, but the (case_id, version_number) of an existing version."""
    before = _all_rows(conn)

    message = _rejected(conn, _REPLACEMENT.format(verb=verb), {
        "id": _hex(), "case_id": conn.info["case"], "version": 1,
        "parent": None, "origin": "ASR_ORIGINAL", "now": NOW,
    })

    assert "an existing version cannot be replaced" in message
    assert _all_rows(conn) == before


@pytest.mark.parametrize("verb", _REPLACING_VERBS)
def test_replacing_a_correction_is_rejected(conn, verb):
    case, v1 = conn.info["case"], conn.info["v1"]
    v2 = _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    conn.commit()
    before = _all_rows(conn)

    for replacement_id in (v2, _hex()):
        with pytest.raises(IntegrityError):
            conn.execute(text(
                f"{verb} transcripts (id, case_id, version_number, parent_version_id, origin, "
                "identity_assurance, text, created_at) "
                "VALUES (:id, :case_id, 2, :parent, 'HUMAN_CORRECTION', 'UNAUTHENTICATED', "
                "'REPLACEMENT TEXT', :now)"
            ), {"id": replacement_id, "case_id": case, "parent": v1, "now": NOW})
        conn.rollback()

    assert _all_rows(conn) == before


def test_replacing_a_legacy_row_is_rejected(legacy):
    """A legacy transcript cannot be swapped for an 'ASR original'."""
    command.upgrade(config(legacy), "head")
    before = _transcripts(legacy)
    target = next(iter(before.values()))
    engine = connect(legacy)
    with engine.connect() as connection:
        _rejected(connection, _REPLACEMENT.format(verb="INSERT OR REPLACE INTO"), {
            "id": target["id"], "case_id": target["case_id"], "version": 1,
            "parent": None, "origin": "ASR_ORIGINAL", "now": NOW,
        })
    engine.dispose()

    assert _transcripts(legacy) == before


def test_upsert_onto_an_existing_row_is_rejected(conn):
    before = _all_rows(conn)

    _rejected(conn, (
        "INSERT INTO transcripts (id, case_id, version_number, origin, text, created_at) "
        "VALUES (:id, :case_id, 1, 'ASR_ORIGINAL', 'REPLACEMENT TEXT', :now) "
        "ON CONFLICT (id) DO UPDATE SET text = excluded.text"
    ), {"id": conn.info["v1"], "case_id": conn.info["case"], "now": NOW})

    assert _all_rows(conn) == before


def test_replace_is_rejected_without_foreign_key_enforcement_too(head):
    engine = connect(head, foreign_keys=False)
    with engine.connect() as connection:
        case = _insert_case(connection)
        v1 = _insert_version(connection, case)
        connection.commit()
        before = _all_rows(connection)
        _rejected(connection, _REPLACEMENT.format(verb="INSERT OR REPLACE INTO"), {
            "id": v1, "case_id": case, "version": 1, "parent": None, "origin": "ASR_ORIGINAL", "now": NOW,
        })
        assert _all_rows(connection) == before
    engine.dispose()


@pytest.mark.parametrize("verb", ["INSERT INTO", "INSERT OR REPLACE INTO"])
def test_genuinely_new_versions_are_still_inserted(conn, verb):
    """New case/version and new id: nothing to replace, so it goes in."""
    case, v1 = conn.info["case"], conn.info["v1"]
    other_case = _insert_case(conn)

    conn.execute(text(_REPLACEMENT.format(verb=verb)), {
        "id": _hex(), "case_id": other_case, "version": 1, "parent": None,
        "origin": "ASR_ORIGINAL", "now": NOW,
    })
    _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    conn.commit()

    assert conn.execute(text("SELECT COUNT(*) FROM transcripts")).scalar() == 3


def test_a_deleted_version_number_can_be_used_again(conn):
    """
    The replace trigger restricts replacement, not a later insertion. (A
    version is deleted only under its case's deletion permit,
    0012_transcript_segments.)
    """
    case, v1 = conn.info["case"], conn.info["v1"]
    v2 = _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    conn.commit()

    grant_deletion_permit(conn, case)
    conn.execute(text("DELETE FROM transcripts WHERE id = :id"), {"id": v2})
    _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    conn.commit()

    assert conn.execute(text("SELECT COUNT(*) FROM transcripts")).scalar() == 2


def test_the_only_delete_triggers_are_deliberate(head):
    # officers_reject_delete (0009_officer_auth) is a deliberate DELETE
    # trigger: officers are deactivated, never deleted, and nothing about a
    # case cascades to or from them. No trigger may stop a case's data from
    # being deleted.
    # The two from 0012_transcript_segments do not stop a case's deletion
    # either:
    # - transcript_segments_reject_delete refuses a segment's DELETE only
    #   while its version exists, and SQLite runs the ON DELETE CASCADE after
    #   the version is gone;
    # - transcripts_reject_delete refuses a version's DELETE only while its
    #   case exists without a deletion permit, which deleting the case grants
    #   (services/case_files.delete_case_and_files).
    # (Deletion of a case with versions and segments: test_asr_adapter.py,
    # test_transcript_segments_migration.py.)
    # The three from 0014_field_review do not stop a case's deletion either:
    # - field_decisions_reject_delete and fir_snapshots_reject_delete refuse a
    #   DELETE only while the case exists without a deletion permit, exactly
    #   like transcripts_reject_delete;
    # - audit_events_reject_delete refuses every DELETE, but audit events are
    #   not case data: they have no foreign key to the case and outlive it.
    # (Deletion of a case with decisions, a snapshot and audit events:
    # test_field_review_models.py.)
    deliberate = {"officers_reject_delete", "transcript_segments_reject_delete",
                  "transcripts_reject_delete", "field_decisions_reject_delete",
                  "fir_snapshots_reject_delete", "audit_events_reject_delete"}
    for (kind, name), ddl in objects(head).items():
        if kind == "trigger" and name not in deliberate:
            assert "DELETE" not in ddl.upper()
    segment_guard = objects(head)[("trigger", "transcript_segments_reject_delete")]
    assert "WHERE version.id = OLD.transcript_id" in segment_guard
    version_guard = objects(head)[("trigger", "transcripts_reject_delete")]
    assert "WHERE owner.id = OLD.case_id" in version_guard
    assert "WHERE permit.case_id = OLD.case_id" in version_guard
    for name in ("field_decisions_reject_delete", "fir_snapshots_reject_delete"):
        review_guard = objects(head)[("trigger", name)]
        assert "WHERE owner.id = OLD.case_id" in review_guard
        assert "WHERE permit.case_id = OLD.case_id" in review_guard
    # Audit events refer to the officer only, never to the case
    assert [fk[1] for fk in schema(head)["tables"]["audit_events"]["foreign_keys"]] == ["officers"]


# --- Deletion: RESTRICT, and nothing beyond it ---------------------------------------------

def test_a_version_referenced_by_a_correction_cannot_be_deleted(conn):
    """Even while its case is being deleted (a permit): RESTRICT still holds."""
    case, v1 = conn.info["case"], conn.info["v1"]
    _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    conn.commit()
    grant_deletion_permit(conn, case)

    message = _rejected(conn, "DELETE FROM transcripts WHERE id = :id", {"id": v1})

    assert "FOREIGN KEY constraint failed" in message
    assert conn.execute(text("SELECT COUNT(*) FROM transcripts")).scalar() == 2


def test_unreferenced_versions_are_deleted_newest_first_only_under_a_permit(conn):
    """While the case exists, only its deletion permit lets versions go (newest first)."""
    case, v1 = conn.info["case"], conn.info["v1"]
    v2 = _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    conn.commit()

    message = _rejected(conn, "DELETE FROM transcripts WHERE id = :id", {"id": v2})
    assert "cannot be deleted while its case exists" in message
    assert conn.execute(text("SELECT COUNT(*) FROM transcripts")).scalar() == 2

    grant_deletion_permit(conn, case)
    conn.execute(text("DELETE FROM transcripts WHERE id = :id"), {"id": v2})
    conn.execute(text("DELETE FROM transcripts WHERE id = :id"), {"id": v1})
    conn.commit()

    assert conn.execute(text("SELECT COUNT(*) FROM transcripts")).scalar() == 0


def test_deleting_a_correction_does_not_cascade_to_its_parent(conn):
    case, v1 = conn.info["case"], conn.info["v1"]
    v2 = _insert_version(conn, case, version=2, origin="HUMAN_CORRECTION", parent=v1)
    conn.commit()

    grant_deletion_permit(conn, case)
    conn.execute(text("DELETE FROM transcripts WHERE id = :id"), {"id": v2})
    conn.commit()

    assert [row[0] for row in conn.execute(text("SELECT id FROM transcripts"))] == [v1]


def test_deleting_a_single_version_case_cascades_as_before(conn):
    conn.execute(text("DELETE FROM cases WHERE id = :id"), {"id": conn.info["case"]})
    conn.commit()

    assert conn.execute(text("SELECT COUNT(*) FROM transcripts")).scalar() == 0


# --- Downgrade -----------------------------------------------------------------------------

def test_downgrade_restores_the_baseline_schema_and_keeps_the_rows(legacy):
    baseline_schema = schema(legacy)
    before = _transcripts(legacy)
    command.upgrade(config(legacy), "head")

    command.downgrade(config(legacy), BASELINE)

    assert revision(legacy) == [BASELINE]
    assert _transcripts(legacy) == before
    restored = schema(legacy)
    assert restored["tables"] == baseline_schema["tables"]
    assert {key for key in restored["objects"] if key[0] == "trigger"} == set()
    assert set(restored["objects"]) == set(baseline_schema["objects"])
    # identical DDL apart from the quoted name SQLite writes when renaming
    # (transcripts by 0002; entities and fir_drafts by 0003)
    normalised = {key: _unquoted(ddl) for key, ddl in restored["objects"].items()}
    assert normalised == baseline_schema["objects"]


def test_downgrade_then_upgrade_again(legacy):
    command.upgrade(config(legacy), "head")
    at_head = schema(legacy), _transcripts(legacy)

    command.downgrade(config(legacy), BASELINE)
    command.upgrade(config(legacy), "head")

    assert (schema(legacy), _transcripts(legacy)) == at_head


def test_downgrade_to_base_and_back_on_an_empty_database(head):
    before = schema(head)

    command.downgrade(config(head), "base")
    assert set(schema(head)["tables"]) == {"alembic_version"}

    command.upgrade(config(head), "head")
    assert schema(head) == before


@pytest.mark.parametrize("kind", ["asr_original", "correction"])
def test_downgrade_refuses_when_versioning_information_would_be_lost(legacy, kind):
    command.upgrade(config(legacy), "head")
    engine = connect(legacy)
    with engine.begin() as connection:
        if kind == "asr_original":
            _insert_version(connection, _insert_case(connection), version=1, origin="ASR_ORIGINAL")
        else:
            row = connection.execute(text("SELECT id, case_id FROM transcripts LIMIT 1")).one()
            _insert_version(connection, row.case_id, version=2, origin="HUMAN_CORRECTION", parent=row.id)
    engine.dispose()
    before = schema(legacy), _transcripts(legacy)

    with pytest.raises(RuntimeError, match="Refusing to downgrade"):
        command.downgrade(config(legacy), BASELINE)

    assert (schema(legacy), _transcripts(legacy)) == before
    assert revision(legacy) == [HEAD]


# --- SQLAlchemy model ------------------------------------------------------------------------

def _create_all(path):
    from database import Base
    from models import models  # noqa: F401

    engine = connect(path)
    Base.metadata.create_all(engine)
    return engine


def test_model_schema_is_identical_to_the_migrated_schema(head, tmp_path):
    """Tables, columns, types, keys, indexes, constraints, triggers and DDL."""
    reference = tmp_path / "reference.db"
    _create_all(reference).dispose()

    migrated = without_version_table(schema(head))
    modelled = schema(reference)

    assert migrated["tables"] == modelled["tables"]

    def clauses(ddl):
        # The two definitions may list the same constraints in a different order.
        return sorted(line.strip().rstrip(",").strip() for line in ddl.splitlines())

    assert set(migrated["objects"]) == set(modelled["objects"])
    for key, ddl in modelled["objects"].items():
        # SQLite quotes the name of a table that a migration rebuilt and renamed
        if key == ("table", "transcripts"):
            assert clauses(_unquoted(migrated["objects"][key])) == clauses(ddl)
        elif key in (("table", "cases"), ("table", "fir_drafts"), ("table", "entities")):
            # 0004_case_registration (cases), 0006_rejection_attribution
            # (fir_drafts) and 0013_extractor_version (entities) add columns
            # with ALTER TABLE ADD COLUMN (no
            # rebuild), which SQLite splices into the stored DDL without the
            # line breaks create_all() writes. Same text otherwise.
            assert " ".join(_unquoted(migrated["objects"][key]).split()) == " ".join(ddl.split()), key
        else:
            assert _unquoted(migrated["objects"][key]) == ddl, key


def test_autogenerate_finds_no_difference_from_the_models(head):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from database import Base
    from models import models  # noqa: F401

    engine = connect(head)
    try:
        with engine.connect() as connection:
            # Type comparison is off: SQLite reflects the declared type "UUID"
            # as NUMERIC, which autogenerate would report for any database.
            # Declared types are compared exactly by the DDL test above.
            context = MigrationContext.configure(connection, opts={"compare_type": False})
            diff = compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()
    assert diff == []


def test_trigger_definitions_in_model_and_migration_are_identical():
    from models import models

    migration = _migration_module()
    assert migration.TRIGGER_NO_UPDATE == models.TRANSCRIPT_TRIGGER_NO_UPDATE
    assert migration.TRIGGER_NO_REPLACE == models.TRANSCRIPT_TRIGGER_NO_REPLACE
    assert len(models.TRANSCRIPT_TRIGGERS) == len(TRIGGERS)
    assert migration.TRIGGER_PARENT_IS_PREVIOUS_VERSION == models.TRANSCRIPT_TRIGGER_PARENT_IS_PREVIOUS_VERSION


def test_origin_values_are_defined_once_and_match_the_database():
    from models.models import IdentityAssurance, TranscriptOrigin

    assert TranscriptOrigin.ALL == ("ASR_ORIGINAL", "HUMAN_CORRECTION", "LEGACY_UNVERSIONED")
    assert tuple(_migration_module().ORIGINS) == TranscriptOrigin.ALL
    assert IdentityAssurance.UNAUTHENTICATED == "UNAUTHENTICATED"


@pytest.fixture()
def session(head):
    """ORM session on a migrated database, with foreign keys enforced."""
    engine = connect(head)
    orm_session = sessionmaker(bind=engine, autoflush=False)()
    yield orm_session
    orm_session.close()
    engine.dispose()


def _orm_case_with_versions(session, count=3):
    from models.models import Case, IdentityAssurance, LanguageEnum, Transcript, TranscriptOrigin

    case = Case(language=LanguageEnum.ENGLISH)
    previous = Transcript(version_number=1, origin=TranscriptOrigin.ASR_ORIGINAL,
                          text="synthetic v1", asr_metadata={"engine": "synthetic"})
    case.transcripts.append(previous)
    for number in range(2, count + 1):
        previous = Transcript(
            version_number=number, origin=TranscriptOrigin.HUMAN_CORRECTION, parent=previous,
            identity_assurance=IdentityAssurance.UNAUTHENTICATED, text=f"synthetic v{number}",
        )
        case.transcripts.append(previous)
    session.add(case)
    session.commit()
    return case


def test_model_stores_a_version_chain_with_its_parents(session):
    case = _orm_case_with_versions(session)
    session.expire_all()

    versions = case.transcripts
    assert [v.version_number for v in versions] == [1, 2, 3]
    assert versions[0].parent is None and versions[0].parent_version_id is None
    assert versions[1].parent is versions[0]
    assert versions[2].parent is versions[1]
    assert case.transcript is versions[2]              # the current version
    assert versions[0].asr_metadata == {"engine": "synthetic"}
    assert versions[1].case is case


def test_model_writes_sql_null_for_absent_asr_metadata(session):
    """Python None must be SQL NULL, not the JSON text 'null'."""
    from models.models import Case, LanguageEnum, Transcript, TranscriptOrigin

    case = Case(language=LanguageEnum.ENGLISH)
    case.transcripts.append(Transcript(version_number=1, origin=TranscriptOrigin.LEGACY_UNVERSIONED,
                                       text="synthetic", asr_metadata=None))
    session.add(case)
    session.commit()

    assert session.execute(text("SELECT asr_metadata IS NULL FROM transcripts")).scalar() == 1


def test_model_has_no_default_origin_or_version(session):
    """Nothing becomes ASR_ORIGINAL (or anything else) by default."""
    from models.models import Case, LanguageEnum, Transcript

    case = Case(language=LanguageEnum.ENGLISH)
    case.transcripts.append(Transcript(text="synthetic"))
    session.add(case)

    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_orm_guard_rejects_changes_to_a_stored_version(session):
    from models.models import ImmutableTranscriptError, Transcript

    case = _orm_case_with_versions(session, count=1)
    case.transcripts[0].text = "changed"

    with pytest.raises(ImmutableTranscriptError):
        session.commit()
    session.rollback()

    assert session.query(Transcript).one().text == "synthetic v1"


def test_bulk_update_bypassing_the_orm_guard_is_stopped_by_the_trigger(session):
    from models.models import Transcript

    _orm_case_with_versions(session, count=1)

    with pytest.raises(IntegrityError):
        session.query(Transcript).update({"text": "changed"})
    session.rollback()

    assert session.query(Transcript).one().text == "synthetic v1"


def test_deleting_a_case_removes_all_of_its_versions(session):
    """
    Corrections are deleted before their parents, satisfying RESTRICT, under
    the case's deletion permit (what delete_case_and_files grants first).
    """
    from models.models import Case, Transcript

    doomed = _orm_case_with_versions(session, count=4)
    kept = _orm_case_with_versions(session, count=2)
    session.expire_all()

    grant_deletion_permit(session, doomed.id)
    session.delete(session.get(Case, doomed.id))
    session.commit()

    remaining = session.query(Transcript).all()
    assert {v.case_id for v in remaining} == {kept.id}
    assert len(remaining) == 2
    assert session.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    # The permit went with its case
    assert session.execute(text("SELECT COUNT(*) FROM transcript_deletion_permits")).scalar() == 0


def test_create_all_builds_the_triggers_too(tmp_path):
    """Databases still created by create_all() get the same safeguards."""
    path = tmp_path / "created.db"
    engine = _create_all(path)
    with engine.connect() as connection:
        _insert_version(connection, _insert_case(connection))
        connection.commit()
        _rejected(connection, "UPDATE transcripts SET text = 'changed'")
        _rejected(connection, (
            "INSERT OR REPLACE INTO transcripts (id, case_id, version_number, origin, text, created_at) "
            "SELECT id, case_id, version_number, origin, 'REPLACEMENT TEXT', created_at FROM transcripts"
        ))
        assert connection.execute(text("SELECT text FROM transcripts")).scalar() == "synthetic v1"
    engine.dispose()

    assert {name for kind, name in objects(path) if kind == "trigger"} == TRIGGERS | PEOPLE_TRIGGERS | OFFICER_TRIGGERS | INTAKE_TRIGGERS | SEGMENT_TRIGGERS | REVIEW_TRIGGERS


def test_trigger_ddl_is_identical_after_migration_and_after_create_all(head, tmp_path):
    path = tmp_path / "created.db"
    _create_all(path).dispose()

    def triggers(database):
        return {key: ddl for key, ddl in objects(database).items() if key[0] == "trigger"}

    assert set(name for _kind, name in triggers(head)) == TRIGGERS | PEOPLE_TRIGGERS | OFFICER_TRIGGERS | INTAKE_TRIGGERS | SEGMENT_TRIGGERS | REVIEW_TRIGGERS
    assert triggers(head) == triggers(path)


# --- Application wiring --------------------------------------------------------------------------

def test_application_connections_enforce_foreign_keys(client):
    from database import engine

    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_migrations_run_with_foreign_key_enforcement_off():
    source = (BACKEND_DIR / "migrations" / "env.py").read_text()

    assert 'PRAGMA foreign_keys=OFF' in source


def test_application_stores_new_transcripts_through_the_model(db, make_case):
    """A case created by the application path is a valid version 1."""
    from models.models import Transcript

    case = make_case()
    stored = db.query(Transcript).filter(Transcript.case_id == case.id).one()

    assert (stored.version_number, stored.parent_version_id) == (1, None)
    assert stored.origin == "ASR_ORIGINAL"


def test_transcript_text_cannot_be_overwritten_in_place(client, db, make_case):
    """The old text-only edit request changes nothing (see test_transcript_api.py)."""
    from models.models import Transcript

    case = make_case(text="Synthetic original.")

    response = client.put(f"/api/upload/transcript/{case.id}", data={"text": "Overwritten"})

    assert response.status_code == 422  # the version being corrected must be named
    db.expire_all()
    assert db.query(Transcript).filter(Transcript.case_id == case.id).one().text == "Synthetic original."
