"""
Verified adoption of an existing database (adopt_database.py).

Disposable SQLite files under pytest's temporary directory only.
"""

import shutil

import pytest
from sqlalchemy import text

import adopt_database
from adopt_database import AdoptionError
from migration_support import (
    BASELINE, TRANSCRIPT_VERSIONS, build_legacy_database, connect, revision, schema,
    without_version_table,
)

NOW = "2026-01-01 00:00:00"
CASE = "0000000000000000000000000000000a"


@pytest.fixture()
def existing(tmp_path):
    """An unmanaged pre-versioning database with one synthetic case."""
    path = tmp_path / "existing.db"
    build_legacy_database(path)
    engine = connect(path)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO cases (id, language, status, created_at, updated_at) "
            "VALUES (:id, 'ENGLISH', 'DRAFT', :now, :now)"), {"id": CASE, "now": NOW})
        conn.execute(text(
            "INSERT INTO transcripts (id, case_id, text, created_at) "
            "VALUES ('0000000000000000000000000000000b', :id, 'synthetic text', :now)"),
            {"id": CASE, "now": NOW})
    engine.dispose()
    return path


@pytest.fixture()
def backup(existing, tmp_path):
    path = tmp_path / "backup.db"
    shutil.copyfile(existing, path)
    return path


def _execute(path, statement, foreign_keys=True):
    engine = connect(path, foreign_keys=foreign_keys)
    with engine.begin() as conn:
        conn.execute(text(statement))
    engine.dispose()


def _stamp(existing, backup):
    adopt_database.stamp(existing, adopt_database.sha256(existing), backup)


def test_verify_accepts_an_exact_baseline_database(existing):
    adopt_database.verify(existing)

    assert revision(existing) is None  # verification changes nothing


def test_stamp_writes_only_the_version_table(existing, backup):
    before = schema(existing)
    backup_checksum = adopt_database.sha256(backup)

    _stamp(existing, backup)

    assert revision(existing) == [BASELINE]
    assert without_version_table(schema(existing)) == before
    assert adopt_database.sha256(backup) == backup_checksum  # the backup is only read


def test_stamp_then_upgrade_reaches_head_and_keeps_the_row(existing, backup):
    _stamp(existing, backup)

    adopt_database.upgrade(existing)

    assert revision(existing) == [TRANSCRIPT_VERSIONS]
    engine = connect(existing)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT text, origin, version_number FROM transcripts")).one()
    engine.dispose()
    assert tuple(row) == ("synthetic text", "LEGACY_UNVERSIONED", 1)


@pytest.mark.parametrize("drift, expected", [
    ("ALTER TABLE cases ADD COLUMN extra TEXT", "definition of table cases differs"),
    ("CREATE TABLE stray (id INTEGER)", "unexpected table stray"),
    ("DROP INDEX ix_entities_case_id", "missing index ix_entities_case_id"),
    ("DROP TABLE fir_drafts", "missing table fir_drafts"),
    ("CREATE TRIGGER stray AFTER INSERT ON cases BEGIN SELECT 1; END", "unexpected trigger stray"),
    ("CREATE INDEX stray_ix ON cases (status)", "unexpected index stray_ix"),
])
def test_schema_drift_is_reported_and_never_stamped(existing, backup, drift, expected):
    _execute(existing, drift)
    before = schema(existing)

    with pytest.raises(AdoptionError) as raised:
        _stamp(existing, backup)

    assert expected in str(raised.value)
    assert schema(existing) == before
    assert revision(existing) is None


def test_foreign_key_violation_stops_adoption_and_reports_only_a_count(existing, backup):
    _execute(existing, (
        "INSERT INTO transcripts (id, case_id, text, created_at) VALUES "
        f"('0000000000000000000000000000000c', '000000000000000000000000000000ff', 'orphan text', '{NOW}')"
    ), foreign_keys=False)

    with pytest.raises(AdoptionError) as raised:
        _stamp(existing, backup)

    message = str(raised.value)
    assert "foreign_key_check found 1 violation(s)" in message
    assert "orphan text" not in message and "000000000000000000000000000000ff" not in message
    assert revision(existing) is None


def test_changed_database_is_refused(existing, backup):
    reviewed = adopt_database.sha256(existing)
    _execute(existing, f"INSERT INTO cases (id, language, status, created_at, updated_at) "
                       f"VALUES ('0000000000000000000000000000000d', 'HINDI', 'DRAFT', '{NOW}', '{NOW}')")

    with pytest.raises(AdoptionError, match="checksum differs"):
        adopt_database.stamp(existing, reviewed, backup)

    assert revision(existing) is None


@pytest.mark.parametrize("problem", ["missing", "empty", "same file", "wrong schema"])
def test_unsound_backup_is_refused(existing, backup, tmp_path, problem):
    if problem == "missing":
        backup = tmp_path / "absent.db"
    elif problem == "empty":
        backup.write_bytes(b"")
    elif problem == "same file":
        backup = existing
    else:
        _execute(backup, "DROP TABLE entities")

    with pytest.raises(AdoptionError):
        _stamp(existing, backup)

    assert revision(existing) is None


def test_already_managed_database_is_not_stamped_again(existing, backup):
    _stamp(existing, backup)

    with pytest.raises(AdoptionError, match="already has an alembic_version table"):
        _stamp(existing, backup)


def test_upgrade_refuses_an_unmanaged_database(existing):
    before = schema(existing)

    with pytest.raises(AdoptionError, match="not managed by Alembic"):
        adopt_database.upgrade(existing)

    assert schema(existing) == before


def test_command_line_reports_failure_without_revealing_the_location(existing, capsys):
    _execute(existing, "CREATE TABLE stray (id INTEGER)")

    assert adopt_database.main(["verify", str(existing)]) == 1

    output = capsys.readouterr()
    assert "unexpected table stray" in output.err
    assert str(existing) not in output.err + output.out


def test_command_line_verify_succeeds(existing, capsys):
    assert adopt_database.main(["verify", str(existing)]) == 0
    assert "OK" in capsys.readouterr().out
