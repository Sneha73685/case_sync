"""
Migration 0012_transcript_segments: the transcript_segments table and its four
immutability triggers, the transcript_deletion_permits table and the
transcripts_reject_delete trigger (no version deleted while its case exists),
on a fresh database and on the upgrade from 0011 with existing data. Every database is a new SQLite file under pytest's tmp_path;
every row is synthetic.
"""

import importlib.util
import json
import uuid

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from migration_support import (
    BACKEND_DIR, HEAD, SEGMENT_TABLES, SEGMENT_TRIGGERS, TRANSCRIPT_SEGMENTS, UPLOAD_INTAKE,
    config, connect, grant_deletion_permit, objects, revision, schema, without_version_table,
)

NOW = "2026-01-01 00:00:00"
TEXT = "मेरा नाम सुनीता है। फ़ोन चोरी हो गया।"
FIRST = "मेरा नाम सुनीता है।"


def _migration_module():
    path = BACKEND_DIR / "migrations" / "versions" / "0012_transcript_segments.py"
    spec = importlib.util.spec_from_file_location("migration_0012", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _hex():
    return uuid.uuid4().hex


def _triggers(path):
    return {name for kind, name in objects(path) if kind == "trigger"}


def _insert_case_and_version(conn, segment_count=2):
    case_id, version_id = _hex(), _hex()
    conn.execute(text("INSERT INTO cases (id, language, status, created_at, updated_at) "
                      "VALUES (:id, 'HINDI', 'DRAFT', :now, :now)"), {"id": case_id, "now": NOW})
    conn.execute(text(
        "INSERT INTO transcripts (id, case_id, version_number, origin, text, asr_metadata, created_at) "
        "VALUES (:id, :case, 1, 'ASR_ORIGINAL', :text, :meta, :now)"),
        {"id": version_id, "case": case_id, "text": TEXT,
         "meta": json.dumps({"segment_count": segment_count}), "now": NOW})
    return case_id, version_id


def _insert_segment(conn, version_id, index=0, start=0.0, end=1.0, char_start=0, text_value=FIRST):
    conn.execute(text(
        "INSERT INTO transcript_segments (id, transcript_id, segment_index, start_seconds, "
        "end_seconds, char_start, char_end, text, words_json) "
        "VALUES (:id, :version, :index, :start, :end, :cs, :ce, :text, '[]')"),
        {"id": _hex(), "version": version_id, "index": index, "start": start, "end": end,
         "cs": char_start, "ce": char_start + len(text_value), "text": text_value})


def _segments(conn):
    return conn.execute(text(
        "SELECT transcript_id, segment_index, start_seconds, end_seconds, char_start, char_end, "
        "text, words_json FROM transcript_segments ORDER BY transcript_id, segment_index")).fetchall()


@pytest.fixture()
def at_0011(tmp_path):
    """A database at 0011 with a synthetic case and an ASR original version."""
    path = tmp_path / "at_0011.db"
    command.upgrade(config(path), UPLOAD_INTAKE)
    engine = connect(path)
    with engine.begin() as conn:
        _insert_case_and_version(conn)
    engine.dispose()
    return path


# --- Revision --------------------------------------------------------------------------

def test_revision_follows_0011_and_fits_the_version_table():
    module = _migration_module()
    assert module.revision == TRANSCRIPT_SEGMENTS
    # 0013_extractor_version follows it (test_extractor_version_migration.py)
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    assert script.get_revision("0013_extractor_version").down_revision == TRANSCRIPT_SEGMENTS
    assert module.down_revision == UPLOAD_INTAKE
    assert len(module.revision) <= 32


def test_migration_and_model_triggers_are_identical():
    from models.models import SEGMENT_TRIGGERS as MODEL_TRIGGERS, TRANSCRIPT_TRIGGER_NO_DELETE

    module = _migration_module()
    assert tuple(module.NEW_TRIGGERS.values()) == MODEL_TRIGGERS + (TRANSCRIPT_TRIGGER_NO_DELETE,)
    assert set(module.NEW_TRIGGERS) == SEGMENT_TRIGGERS
    assert "transcript_segments_reject_delete" in module.NEW_TRIGGERS
    assert "transcripts_reject_delete" in module.NEW_TRIGGERS


# --- Fresh database -------------------------------------------------------------------

def test_a_fresh_database_has_both_tables_and_all_five_triggers(tmp_path):
    path = tmp_path / "fresh.db"
    command.upgrade(config(path), "head")

    assert revision(path) == [HEAD]
    assert SEGMENT_TABLES == {"transcript_segments", "transcript_deletion_permits"}
    assert SEGMENT_TABLES <= set(schema(path)["tables"])
    assert SEGMENT_TRIGGERS <= _triggers(path) and len(SEGMENT_TRIGGERS) == 5


def test_fresh_migration_equals_create_all(tmp_path):
    from database import Base
    from models import models  # noqa: F401

    migrated = tmp_path / "migrated.db"
    command.upgrade(config(migrated), "head")
    created = tmp_path / "created.db"
    engine = connect(created)
    Base.metadata.create_all(engine)
    engine.dispose()

    def segment_objects(path):
        return {key: ddl for key, ddl in objects(path).items()
                if "segment" in key[1] or key[1] in SEGMENT_TABLES | SEGMENT_TRIGGERS}

    assert segment_objects(migrated) == segment_objects(created)
    assert ("trigger", "transcripts_reject_delete") in segment_objects(created)
    for table in SEGMENT_TABLES:
        assert without_version_table(schema(migrated))["tables"][table] == \
            schema(created)["tables"][table]


@pytest.mark.parametrize("database", ["fresh", "created"])
def test_deletion_is_refused_and_the_case_cascade_still_works(tmp_path, database):
    """On a migrated and on a create_all() database alike."""
    path = tmp_path / f"{database}.db"
    if database == "fresh":
        command.upgrade(config(path), "head")
    else:
        from database import Base
        from models import models  # noqa: F401
        engine = connect(path)
        Base.metadata.create_all(engine)
        engine.dispose()
    engine = connect(path)
    try:
        with engine.begin() as conn:
            case_id, version_id = _insert_case_and_version(conn)
            _insert_segment(conn, version_id)
        with engine.connect() as conn:
            before = _segments(conn)
            for statement in ("DELETE FROM transcript_segments",
                              "DELETE FROM transcript_segments WHERE segment_index = 0"):
                with pytest.raises(IntegrityError, match="cannot be deleted"):
                    conn.execute(text(statement))
                conn.rollback()
            assert _segments(conn) == before
            # Nor can the version be deleted while its case exists
            with pytest.raises(IntegrityError, match="cannot be deleted while its case exists"):
                conn.execute(text("DELETE FROM transcripts WHERE case_id = :id"), {"id": case_id})
            conn.rollback()
            assert _segments(conn) == before
        # Deleting the case cascades to its version and from there to its segments
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM cases WHERE id = :id"), {"id": case_id})
        with engine.connect() as conn:
            assert _segments(conn) == []
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    finally:
        engine.dispose()


def test_delete_then_reinsert_with_other_times_is_refused(tmp_path):
    path = tmp_path / "fresh.db"
    command.upgrade(config(path), "head")
    engine = connect(path)
    try:
        with engine.begin() as conn:
            _case_id, version_id = _insert_case_and_version(conn)
            _insert_segment(conn, version_id, index=0)
        with engine.connect() as conn:
            before = _segments(conn)
            with pytest.raises(IntegrityError, match="cannot be deleted"):
                conn.execute(text("DELETE FROM transcript_segments WHERE segment_index = 0"))
            conn.rollback()
            with pytest.raises(IntegrityError):  # segment 0 is still there
                _insert_segment(conn, version_id, index=0, start=99.0, end=99.5)
            conn.rollback()
            assert _segments(conn) == before
    finally:
        engine.dispose()


# --- Transcript versions: deleted only with their case ----------------------------------

VERSION_DELETE_REFUSED = "cannot be deleted while its case exists"


def _insert_correction(conn, case_id, parent_id, version=2):
    correction_id = _hex()
    conn.execute(text(
        "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
        "identity_assurance, created_at) VALUES (:id, :case, :version, :parent, "
        "'HUMAN_CORRECTION', :text, 'UNAUTHENTICATED', :now)"),
        {"id": correction_id, "case": case_id, "version": version, "parent": parent_id,
         "text": f"synthetic correction {version}", "now": NOW})
    return correction_id


def _counts(conn):
    return tuple(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
                 for table in ("cases", "transcripts", "transcript_segments",
                               "transcript_deletion_permits"))


@pytest.fixture()
def chain(tmp_path):
    """A fresh database with one case: revision 1 (one segment) and corrections 2 and 3."""
    path = tmp_path / "chain.db"
    command.upgrade(config(path), "head")
    engine = connect(path)
    with engine.begin() as conn:
        case_id, v1 = _insert_case_and_version(conn)
        _insert_segment(conn, v1)
        v2 = _insert_correction(conn, case_id, v1, 2)
        v3 = _insert_correction(conn, case_id, v2, 3)
    yield engine, case_id, (v1, v2, v3)
    engine.dispose()


@pytest.mark.parametrize("statement", [
    "DELETE FROM transcripts WHERE id = :v3",           # the newest, unreferenced version
    "DELETE FROM transcripts WHERE case_id = :case",
    "DELETE FROM transcripts",
])
def test_no_version_is_deleted_by_sql_while_its_case_exists(chain, statement):
    engine, case_id, (_v1, _v2, v3) = chain
    with engine.connect() as conn:
        before = _counts(conn)
        with pytest.raises(IntegrityError, match=VERSION_DELETE_REFUSED):
            conn.execute(text(statement), {"v3": v3, "case": case_id})
        conn.rollback()
        assert _counts(conn) == before == (1, 3, 1, 0)


def test_a_single_version_case_is_deleted_by_the_cascade_alone(tmp_path):
    path = tmp_path / "single.db"
    command.upgrade(config(path), "head")
    engine = connect(path)
    try:
        with engine.begin() as conn:
            case_id, v1 = _insert_case_and_version(conn)
            _insert_segment(conn, v1)
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM cases WHERE id = :id"), {"id": case_id})
        with engine.connect() as conn:
            assert _counts(conn) == (0, 0, 0, 0)
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    finally:
        engine.dispose()


def test_a_correction_chain_is_deleted_newest_first_under_a_permit(chain):
    """
    Why the permit exists: the cascade alone cannot remove a chain of corrections
    (parent_version_id is ON DELETE RESTRICT and the cascade's order is not
    newest first). Under a permit the versions go newest first, then the case,
    and the permit goes with it.
    """
    engine, case_id, (v1, v2, v3) = chain
    with engine.connect() as conn:
        with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
            conn.execute(text("DELETE FROM cases WHERE id = :id"), {"id": case_id})
        conn.rollback()
        assert _counts(conn) == (1, 3, 1, 0)

    with engine.begin() as conn:
        grant_deletion_permit(conn, case_id)
        for version in (v3, v2, v1):
            conn.execute(text("DELETE FROM transcripts WHERE id = :id"), {"id": version})
        conn.execute(text("DELETE FROM cases WHERE id = :id"), {"id": case_id})
    with engine.connect() as conn:
        assert _counts(conn) == (0, 0, 0, 0)  # segments by cascade; the permit with its case
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []


def test_a_permit_still_leaves_restrict_and_segment_guards_in_force(chain):
    """A permit lifts only the version guard: a referenced version and a segment stay protected."""
    engine, case_id, (v1, _v2, _v3) = chain
    with engine.connect() as conn:
        grant_deletion_permit(conn, case_id)
        with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
            conn.execute(text("DELETE FROM transcripts WHERE id = :id"), {"id": v1})
        conn.rollback()
        grant_deletion_permit(conn, case_id)
        with pytest.raises(IntegrityError, match="cannot be deleted"):
            conn.execute(text("DELETE FROM transcript_segments"))
        conn.rollback()
        assert _counts(conn) == (1, 3, 1, 0)


def test_a_permit_belongs_to_one_case_and_goes_with_it(chain):
    engine, case_id, _versions = chain
    with engine.begin() as conn:
        other_id, other_v1 = _insert_case_and_version(conn)
    with engine.connect() as conn:
        grant_deletion_permit(conn, case_id)
        with pytest.raises(IntegrityError, match=VERSION_DELETE_REFUSED):
            conn.execute(text("DELETE FROM transcripts WHERE id = :id"), {"id": other_v1})
        conn.rollback()
        with pytest.raises(IntegrityError):  # a permit only for an existing case
            grant_deletion_permit(conn, _hex())
        conn.rollback()
        assert _counts(conn) == (2, 4, 1, 0)


# --- Upgrade from 0011 ----------------------------------------------------------------

def test_upgrade_from_0011_keeps_every_row_and_adds_the_guarded_table(at_0011):
    engine = connect(at_0011)
    with engine.connect() as conn:
        before = {table: conn.execute(text(f"SELECT * FROM {table} ORDER BY id")).fetchall()
                  for table in ("cases", "transcripts")}
    engine.dispose()
    assert not (SEGMENT_TRIGGERS & _triggers(at_0011))

    command.upgrade(config(at_0011), TRANSCRIPT_SEGMENTS)

    assert revision(at_0011) == [TRANSCRIPT_SEGMENTS]
    assert SEGMENT_TRIGGERS <= _triggers(at_0011)
    engine = connect(at_0011)
    try:
        with engine.connect() as conn:
            after = {table: conn.execute(text(f"SELECT * FROM {table} ORDER BY id")).fetchall()
                     for table in ("cases", "transcripts")}
            assert after == before
            assert _segments(conn) == []  # nothing invented for existing versions
        # The guards work on the upgraded database: a segment of the existing
        # version can be added once (within its recorded count) and never deleted
        with engine.begin() as conn:
            version_id = conn.execute(text("SELECT id FROM transcripts")).scalar_one()
            _insert_segment(conn, version_id)
        with engine.connect() as conn:
            with pytest.raises(IntegrityError, match="cannot be deleted"):
                conn.execute(text("DELETE FROM transcript_segments"))
            conn.rollback()
            with pytest.raises(IntegrityError, match="immutable"):
                conn.execute(text("UPDATE transcript_segments SET start_seconds = 5"))
            conn.rollback()
    finally:
        engine.dispose()


def test_downgrade_to_0011_removes_the_table_and_triggers_when_nothing_is_lost(at_0011):
    snapshot_0011 = schema(at_0011)
    command.upgrade(config(at_0011), TRANSCRIPT_SEGMENTS)

    command.downgrade(config(at_0011), UPLOAD_INTAKE)

    assert revision(at_0011) == [UPLOAD_INTAKE]
    assert schema(at_0011) == snapshot_0011
    assert not (SEGMENT_TRIGGERS & _triggers(at_0011))


def test_after_the_upgrade_an_existing_version_is_protected(at_0011):
    """A version stored before 0012 gets the same protection; deleting its case still works."""
    command.upgrade(config(at_0011), TRANSCRIPT_SEGMENTS)
    engine = connect(at_0011)
    try:
        with engine.connect() as conn:
            with pytest.raises(IntegrityError, match=VERSION_DELETE_REFUSED):
                conn.execute(text("DELETE FROM transcripts"))
            conn.rollback()
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM cases"))
        with engine.connect() as conn:
            assert _counts(conn) == (0, 0, 0, 0)
    finally:
        engine.dispose()


def test_downgrade_removes_the_version_guard(at_0011):
    command.upgrade(config(at_0011), TRANSCRIPT_SEGMENTS)
    command.downgrade(config(at_0011), UPLOAD_INTAKE)

    assert "transcripts_reject_delete" not in _triggers(at_0011)
    assert "transcript_deletion_permits" not in schema(at_0011)["tables"]


def test_downgrade_is_refused_while_segments_exist(at_0011):
    command.upgrade(config(at_0011), TRANSCRIPT_SEGMENTS)
    engine = connect(at_0011)
    with engine.begin() as conn:
        version_id = conn.execute(text("SELECT id FROM transcripts")).scalar_one()
        _insert_segment(conn, version_id)
    engine.dispose()
    before = schema(at_0011)

    with pytest.raises(RuntimeError, match="Refusing to downgrade"):
        command.downgrade(config(at_0011), UPLOAD_INTAKE)

    assert revision(at_0011) == [TRANSCRIPT_SEGMENTS]
    assert schema(at_0011) == before


def test_repeated_upgrade_to_head_changes_nothing(at_0011):
    command.upgrade(config(at_0011), "head")
    before = schema(at_0011)
    command.upgrade(config(at_0011), "head")
    assert schema(at_0011) == before
