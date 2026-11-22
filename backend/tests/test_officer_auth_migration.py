"""
Migration 0009_officer_auth: officers, officer_sessions and the authenticated
officer columns of fir_drafts.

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
    APPROVAL_TIME, BACKEND_DIR, HEAD, OFFICER_AUTH, OFFICER_TABLES, OFFICER_TRIGGERS,
    PROCESSING_STATUS, config,
    connect, objects, revision, schema,
)

CREATED = datetime(2026, 1, 1, 9, 0, 0)
UPDATED = datetime(2026, 1, 2, 10, 30, 0)
APPROVED_AT = datetime(2026, 1, 3, 11, 0, 0)
EXISTING_TABLES = ("cases", "transcripts", "entities", "fir_drafts", "case_people", "case_person_roles")
EXISTING_TRIGGERS = {
    "case_people_reject_provenance_update",
    "transcripts_parent_is_previous_version",
    "transcripts_reject_replace",
    "transcripts_reject_update",
}
NEW_COLUMNS = ["reviewed_by_officer_id", "approved_by_officer_id", "rejected_by_officer_id"]
SCRYPT_LIKE = "scrypt$65536$8$1$c2FsdHNhbHRzYWx0c2FsdA==$a2V5"  # format only; matches no password


def _hex():
    return uuid.uuid4().hex


def _migration_module():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    return script.get_revision(OFFICER_AUTH).module


def _rows(path, table):
    engine = connect(path)
    try:
        with engine.connect() as connection:
            return sorted(tuple(row) for row in connection.execute(text(f"SELECT * FROM {table}")))
    finally:
        engine.dispose()


def _all_rows(path):
    return {table: _rows(path, table) for table in EXISTING_TABLES}


def _execute(path, statement, params=None):
    engine = connect(path)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), params or {})
    finally:
        engine.dispose()


def _triggers(path):
    return {name for kind, name in objects(path) if kind == "trigger"}


def _insert_officer(path, badge="MIG-1", active=1):
    officer_id = _hex()
    _execute(path, (
        "INSERT INTO officers (id, badge_id, name, police_station, password_hash, is_active, "
        "failed_login_count, created_at, updated_at) VALUES "
        "(:id, :badge, 'Synthetic Officer', 'Synthetic Station', :hash, :active, 0, :now, :now)"),
        {"id": officer_id, "badge": badge, "hash": SCRYPT_LIKE, "active": active, "now": CREATED})
    return officer_id


@pytest.fixture()
def at_0008(tmp_path):
    """
    A database at 0008 holding synthetic data of every kind, including drafts
    whose free-text officer labels (reviewer, approver, rejecter) were never
    authenticated, and an approved draft with an approval time.
    """
    path = tmp_path / "at_0008.db"
    command.upgrade(config(path), APPROVAL_TIME)
    engine = connect(path)
    with engine.begin() as connection:
        approved, rejected = _hex(), _hex()
        for case_id, status in ((approved, "APPROVED"), (rejected, "REJECTED")):
            connection.execute(text(
                "INSERT INTO cases (id, language, status, created_at, updated_at) "
                "VALUES (:id, 'ENGLISH', :status, :created, :updated)"),
                {"id": case_id, "status": status, "created": CREATED, "updated": UPDATED})
        a1, r1, r2 = _hex(), _hex(), _hex()
        connection.execute(text(
            "INSERT INTO transcripts (id, case_id, version_number, parent_version_id, origin, text, "
            "identity_assurance, created_at) VALUES "
            "(:a1, :approved, 1, NULL, 'ASR_ORIGINAL', 'synthetic a1', NULL, :now), "
            "(:r1, :rejected, 1, NULL, 'ASR_ORIGINAL', 'synthetic r1', NULL, :now), "
            "(:r2, :rejected, 2, :r1, 'HUMAN_CORRECTION', 'synthetic r2', 'UNAUTHENTICATED', :now)"
        ), {"a1": a1, "r1": r1, "r2": r2, "approved": approved, "rejected": rejected, "now": CREATED})
        connection.execute(text(
            "INSERT INTO entities (id, case_id, person_names, locations, dates, incident, "
            "raw_entities, created_at, updated_at, source_transcript_id, extracted_at) VALUES "
            "(:id, :case, '[\"Synthetic Person\"]', '[]', '[]', 'synthetic', NULL, :now, :now, :r2, :now)"
        ), {"id": _hex(), "case": rejected, "now": CREATED, "r2": r2})
        connection.execute(text(
            "INSERT INTO fir_drafts (id, case_id, content, status, officer_notes, reviewed_by, "
            "approved_by, created_at, updated_at, source_transcript_id, rejected_by, "
            "rejection_reason, approved_at) VALUES "
            "(:a, :approved, 'synthetic draft 1', 'APPROVED', 'Approved: synthetic.', "
            "'Historical Reviewer', 'Historical Approver', :created, :updated, :a1, NULL, NULL, :at), "
            "(:b, :rejected, 'synthetic draft 2', 'REJECTED', 'Rejected: synthetic.', "
            "'Historical Reviewer', NULL, :created, :updated, :r2, 'Historical Rejecter', "
            "'Synthetic reason.', NULL)"
        ), {"a": _hex(), "b": _hex(), "approved": approved, "rejected": rejected,
            "created": CREATED, "updated": UPDATED, "a1": a1, "r2": r2, "at": APPROVED_AT})
        person = _hex()
        connection.execute(text(
            "INSERT INTO case_people (id, case_id, name, origin, extracted_from_transcript_id, "
            "confirmed_against_transcript_id, confirmed_at, confirmed_by_label, created_at, "
            "updated_at) VALUES (:id, :case, 'Synthetic Person', 'EXTRACTED', :r2, :r2, :now, "
            "'Synthetic Desk', :now, :now)"
        ), {"id": person, "case": rejected, "r2": r2, "now": CREATED})
        connection.execute(text(
            "INSERT INTO case_person_roles (id, person_id, role, created_at) "
            "VALUES (:id, :person, 'WITNESS', :now)"), {"id": _hex(), "person": person, "now": CREATED})
    engine.dispose()
    return path


# --- Revision ------------------------------------------------------------------------

def test_revision_follows_0008_and_fits_the_version_table():
    module = _migration_module()
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    assert module.revision == OFFICER_AUTH == "0009_officer_auth"
    assert module.down_revision == APPROVAL_TIME
    # 0010_processing_status follows it (test_processing_status_migration.py)
    assert script.get_revision(PROCESSING_STATUS).down_revision == OFFICER_AUTH
    assert script.get_heads() == [HEAD]
    assert len(module.revision) <= 32  # alembic_version.version_num is VARCHAR(32)


def test_revision_does_not_import_the_models():
    source = pyinspect.getsource(_migration_module())
    assert "import models" not in source and "from models" not in source


def test_trigger_definitions_are_identical_in_model_and_migration():
    from models.models import OFFICER_TRIGGERS as MODEL_TRIGGERS

    assert _migration_module().NEW_TRIGGERS == MODEL_TRIGGERS
    assert set(MODEL_TRIGGERS) == OFFICER_TRIGGERS


# --- Upgrade -------------------------------------------------------------------------

def test_upgrade_preserves_every_existing_row_and_invents_no_officer(at_0008):
    before = _all_rows(at_0008)
    before_schema = schema(at_0008)

    command.upgrade(config(at_0008), OFFICER_AUTH)

    after = _all_rows(at_0008)
    for table in EXISTING_TABLES:
        if table != "fir_drafts":
            assert after[table] == before[table], table
    # Draft rows keep every value, including the free-text labels, and gain
    # three NULL officer references: no officer is inferred from a label.
    assert [row[:-3] for row in after["fir_drafts"]] == before["fir_drafts"]
    assert [row[-3:] for row in after["fir_drafts"]] == [(None, None, None)] * 2
    labels = {row[5:7] + (row[10],) for row in after["fir_drafts"]}
    assert labels == {("Historical Reviewer", "Historical Approver", None),
                      ("Historical Reviewer", None, "Historical Rejecter")}
    assert _rows(at_0008, "officers") == [] and _rows(at_0008, "officer_sessions") == []

    # Every other table is untouched, apart from the added columns of fir_drafts
    after_schema = schema(at_0008)
    for table in EXISTING_TABLES:
        if table != "fir_drafts":
            assert after_schema["tables"][table] == before_schema["tables"][table], table
    columns = [c[0] for c in after_schema["tables"]["fir_drafts"]["columns"]]
    assert columns[-3:] == NEW_COLUMNS
    assert after_schema["tables"]["fir_drafts"]["columns"][:-3] == \
        before_schema["tables"]["fir_drafts"]["columns"]
    assert OFFICER_TABLES <= set(after_schema["tables"])
    assert _triggers(at_0008) == EXISTING_TRIGGERS | OFFICER_TRIGGERS
    assert revision(at_0008) == [OFFICER_AUTH]


def test_upgrade_keeps_foreign_keys_and_transcript_immutability(at_0008):
    command.upgrade(config(at_0008), OFFICER_AUTH)
    engine = connect(at_0008)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            with pytest.raises(IntegrityError, match="immutable"):
                connection.execute(text("UPDATE transcripts SET text = 'changed'"))
    finally:
        engine.dispose()


def test_repeated_upgrade_to_head_changes_nothing(at_0008):
    command.upgrade(config(at_0008), "head")
    before = schema(at_0008), _all_rows(at_0008)

    command.upgrade(config(at_0008), "head")

    assert (schema(at_0008), _all_rows(at_0008)) == before


def test_failure_part_way_rolls_the_upgrade_back(at_0008, monkeypatch):
    before = schema(at_0008), _all_rows(at_0008), revision(at_0008)
    original = Operations.add_column

    def add_then_fail(self, table_name, column, **kwargs):
        original(self, table_name, column, **kwargs)
        raise RuntimeError("synthetic failure")  # after the first column was added

    monkeypatch.setattr(Operations, "add_column", add_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(config(at_0008), OFFICER_AUTH)

    assert (schema(at_0008), _all_rows(at_0008), revision(at_0008)) == before


# --- Integrity at 0009 ---------------------------------------------------------------

@pytest.fixture()
def at_0009(at_0008):
    command.upgrade(config(at_0008), OFFICER_AUTH)
    return at_0008


def test_a_draft_officer_reference_must_name_an_existing_officer(at_0009):
    officer = _insert_officer(at_0009)
    for column in NEW_COLUMNS:
        with pytest.raises(IntegrityError, match="must name an existing officer"):
            _execute(at_0009, f"UPDATE fir_drafts SET {column} = :id", {"id": _hex()})
        _execute(at_0009, f"UPDATE fir_drafts SET {column} = :id", {"id": officer})
        _execute(at_0009, f"UPDATE fir_drafts SET {column} = NULL")


def test_an_inserted_draft_cannot_reference_a_missing_officer(at_0009):
    case_id = _hex()
    _execute(at_0009, "INSERT INTO cases (id, language, status, created_at, updated_at) "
                      "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now)", {"id": case_id, "now": CREATED})
    with pytest.raises(IntegrityError, match="must name an existing officer"):
        _execute(at_0009, (
            "INSERT INTO fir_drafts (id, case_id, content, status, created_at, updated_at, "
            "approved_by_officer_id) VALUES (:id, :case, 'x', 'DRAFT', :now, :now, :officer)"),
            {"id": _hex(), "case": case_id, "now": CREATED, "officer": _hex()})


def test_officers_cannot_be_deleted(at_0009):
    _insert_officer(at_0009)
    with pytest.raises(IntegrityError, match="never deleted"):
        _execute(at_0009, "DELETE FROM officers")
    assert len(_rows(at_0009, "officers")) == 1


def test_a_session_must_belong_to_an_existing_officer(at_0009):
    with pytest.raises(IntegrityError):
        _execute(at_0009, (
            "INSERT INTO officer_sessions (id, officer_id, token_hash, created_at, last_seen_at, "
            "expires_at) VALUES (:id, :officer, :hash, :now, :now, :later)"),
            {"id": _hex(), "officer": _hex(), "hash": "a" * 64, "now": CREATED,
             "later": CREATED + timedelta(hours=12)})


@pytest.mark.parametrize("badge", ["lower-case", " PADDED", "SPACE INSIDE", "", "X" * 33, "ÄBC"])
def test_badge_ids_are_stored_only_in_their_normal_form(at_0009, badge):
    with pytest.raises(IntegrityError, match="ck_officers_badge_id_valid"):
        _insert_officer(at_0009, badge=badge)


def test_badge_ids_are_unique(at_0009):
    _insert_officer(at_0009, badge="MIG-1")
    with pytest.raises(IntegrityError, match="UNIQUE"):
        _insert_officer(at_0009, badge="MIG-1")


def test_only_scrypt_hashes_and_hex_token_hashes_are_stored(at_0009):
    with pytest.raises(IntegrityError, match="ck_officers_password_hash_format"):
        _execute(at_0009, (
            "INSERT INTO officers (id, badge_id, name, police_station, password_hash, is_active, "
            "failed_login_count, created_at, updated_at) VALUES "
            "(:id, 'MIG-2', 'N', 'S', 'plain-text-password', 1, 0, :now, :now)"),
            {"id": _hex(), "now": CREATED})
    officer = _insert_officer(at_0009)
    with pytest.raises(IntegrityError, match="ck_officer_sessions_token_hash_valid"):
        _execute(at_0009, (
            "INSERT INTO officer_sessions (id, officer_id, token_hash, created_at, last_seen_at, "
            "expires_at) VALUES (:id, :officer, 'raw-token-not-a-hash', :now, :now, :later)"),
            {"id": _hex(), "officer": officer, "now": CREATED,
             "later": CREATED + timedelta(hours=12)})


# --- Downgrade -----------------------------------------------------------------------

def test_downgrade_without_officers_restores_0008_and_upgrades_again(at_0008, tmp_path):
    rows_at_0008 = _all_rows(at_0008)
    reference = tmp_path / "reference.db"
    command.upgrade(config(reference), APPROVAL_TIME)

    command.upgrade(config(at_0008), OFFICER_AUTH)
    command.downgrade(config(at_0008), APPROVAL_TIME)

    assert revision(at_0008) == [APPROVAL_TIME]
    assert _all_rows(at_0008) == rows_at_0008
    assert schema(at_0008)["tables"] == schema(reference)["tables"]
    assert _triggers(at_0008) == _triggers(reference) == EXISTING_TRIGGERS

    command.upgrade(config(at_0008), OFFICER_AUTH)
    assert revision(at_0008) == [OFFICER_AUTH]


def test_downgrade_refuses_and_changes_nothing_while_an_officer_exists(at_0009):
    _insert_officer(at_0009)
    before = schema(at_0009), _all_rows(at_0009), _rows(at_0009, "officers")

    with pytest.raises(RuntimeError, match=r"Refusing to downgrade: 1 officer\(s\)"):
        command.downgrade(config(at_0009), APPROVAL_TIME)

    assert (schema(at_0009), _all_rows(at_0009), _rows(at_0009, "officers")) == before
    assert revision(at_0009) == [OFFICER_AUTH]


def test_downgrade_refuses_while_a_draft_holds_an_authenticated_reference(at_0009):
    officer = _insert_officer(at_0009)
    _execute(at_0009, "UPDATE fir_drafts SET approved_by_officer_id = :id WHERE status = 'APPROVED'",
             {"id": officer})
    _execute(at_0009, (
        "INSERT INTO officer_sessions (id, officer_id, token_hash, created_at, last_seen_at, "
        "expires_at) VALUES (:id, :officer, :hash, :now, :now, :later)"),
        {"id": _hex(), "officer": officer, "hash": "b" * 64, "now": CREATED,
         "later": CREATED + timedelta(hours=12)})
    before = schema(at_0009), _all_rows(at_0009)

    with pytest.raises(RuntimeError, match=r"1 session\(s\) and 1 draft\(s\)"):
        command.downgrade(config(at_0009), APPROVAL_TIME)

    assert (schema(at_0009), _all_rows(at_0009)) == before
    assert revision(at_0009) == [OFFICER_AUTH]


def test_downgrade_refuses_on_sqlite_without_drop_column(at_0009, monkeypatch):
    before = schema(at_0009), _all_rows(at_0009)

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
    with pytest.raises(RuntimeError, match="cannot drop columns"):
        command.downgrade(config(at_0009), APPROVAL_TIME)

    assert (schema(at_0009), _all_rows(at_0009)) == before
    assert revision(at_0009) == [OFFICER_AUTH]


def test_failure_part_way_rolls_the_downgrade_back(at_0009, monkeypatch):
    before = schema(at_0009), _all_rows(at_0009), revision(at_0009)
    original = Operations.drop_column

    def drop_then_fail(self, table_name, column_name, **kwargs):
        original(self, table_name, column_name, **kwargs)
        raise RuntimeError("synthetic failure")  # after a column was dropped

    monkeypatch.setattr(Operations, "drop_column", drop_then_fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.downgrade(config(at_0009), APPROVAL_TIME)

    assert (schema(at_0009), _all_rows(at_0009), revision(at_0009)) == before
