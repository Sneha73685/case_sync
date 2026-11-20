"""
Startup schema check: the application verifies, read-only, that the database
is at the migration head, and never creates tables or migrates.

Every database here is a disposable file under tmp_path, built by the
migrations with an explicit URL (migration_support.config refuses any path in
the repository).
"""

import hashlib
import logging
import sqlite3
import traceback
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

import database
from conftest import BACKEND_DIR
from database import (
    SchemaRevisionError, migration_head, schema_error_message, verify_schema_revision,
)
from migration_support import HEAD, REGISTRATION, build_legacy_database, config, url

# Stands in for a secret in a database location: it must never be shown.
MARKER = "S3cretPw-db.internal"


# ---------------------------------------------------------------- helpers

def at_revision(path: Path, revision: str) -> Path:
    command.upgrade(config(path), revision)
    return path


def execute(path: Path, sql: str) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute(sql)
        con.commit()
    finally:
        con.close()


def engine_for(target, **connect_args):
    """Engine on a disposable database that records every statement it runs."""
    target_url = target if isinstance(target, str) else url(target)
    engine = create_engine(target_url, poolclass=NullPool, connect_args=connect_args)
    engine.statements = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record(_conn, _cursor, statement, *_args):
        engine.statements.append(statement)

    return engine


def fingerprint(path: Path):
    data = path.read_bytes()
    stat = path.stat()
    sidecars = sorted(s for s in ("-wal", "-shm", "-journal") if Path(f"{path}{s}").exists())
    return hashlib.sha256(data).hexdigest(), stat.st_size, stat.st_mtime_ns, sidecars


def check(path: Path, **connect_args):
    """Run the check; assert it only read and changed nothing. Returns (result or error)."""
    before = fingerprint(path)
    engine = engine_for(path, **connect_args)
    try:
        try:
            result = verify_schema_revision(engine)
        except Exception as error:  # noqa: BLE001 - returned for the caller to assert on
            result = error
    finally:
        engine.dispose()
    assert fingerprint(path) == before, "the check modified the database"
    for statement in engine.statements:
        assert statement.lstrip().upper().startswith(("SELECT", "PRAGMA")), statement
    return result


def refused(path: Path, **connect_args) -> str:
    result = check(path, **connect_args)
    assert isinstance(result, SchemaRevisionError), repr(result)
    return str(result)


# ---------------------------------------------------------------- head

def test_head_comes_from_the_migration_scripts():
    scripts = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    assert migration_head() == scripts.get_heads()[0] == HEAD


def test_database_at_head_passes(tmp_path):
    assert check(at_revision(tmp_path / "head.db", "head")) == HEAD


def test_multiple_heads_are_a_configuration_error_and_no_database_is_opened(tmp_path):
    versions = tmp_path / "scripts" / "versions"
    versions.mkdir(parents=True)
    for name, parent in (("a1", None), ("b1", "a1"), ("c1", "a1")):
        (versions / f"{name}.py").write_text(
            f"revision = {name!r}\ndown_revision = {parent!r}\n"
            "branch_labels = None\ndepends_on = None\n"
            "def upgrade():\n    pass\n\ndef downgrade():\n    pass\n"
        )
    ini = tmp_path / "alembic.ini"
    ini.write_text("[alembic]\nscript_location = %(here)s/scripts\n")

    class Untouchable:
        def __getattr__(self, name):
            raise AssertionError("the database must not be touched")

    with pytest.raises(SchemaRevisionError, match="have 2 heads; exactly one is required"):
        verify_schema_revision(Untouchable(), alembic_ini=ini)
    with pytest.raises(SchemaRevisionError, match="have 2 heads"):
        migration_head(ini)


# ---------------------------------------------------------------- refused states

def test_previous_revision_is_refused(tmp_path):
    message = refused(at_revision(tmp_path / "behind.db", REGISTRATION))
    assert f"at revision {REGISTRATION}; this code requires {HEAD}" in message
    assert "alembic upgrade head" in message
    assert "never migrates" in message


def test_database_without_alembic_version_is_refused(tmp_path):
    path = tmp_path / "legacy.db"
    build_legacy_database(path)  # baseline tables, as create_all() used to build them
    assert "not managed by Alembic" in refused(path)


def test_new_empty_database_file_is_refused_and_left_empty(tmp_path):
    path = tmp_path / "empty.db"
    path.touch()
    assert "not managed by Alembic" in refused(path)
    assert path.stat().st_size == 0


def test_empty_revision_table_is_refused(tmp_path):
    path = at_revision(tmp_path / "empty-rev.db", "head")
    execute(path, "DELETE FROM alembic_version")
    message = refused(path)
    assert "alembic_version table is empty" in message
    assert HEAD in message


def test_multiple_revision_rows_are_refused(tmp_path):
    path = at_revision(tmp_path / "two-rows.db", "head")
    execute(path, f"INSERT INTO alembic_version (version_num) VALUES ('{REGISTRATION}')")
    assert "holds 2 rows; exactly one is expected" in refused(path)


def test_unknown_revision_is_refused(tmp_path):
    path = at_revision(tmp_path / "unknown.db", "head")
    execute(path, "UPDATE alembic_version SET version_num = 'zzzz_unknown'")
    message = refused(path)
    assert "at revision zzzz_unknown, which these migration scripts do not contain" in message
    assert HEAD in message


@pytest.mark.parametrize("value", ["", "has spaces", "x" * 33, f"0005; {MARKER}"])
def test_malformed_revision_is_refused_without_echoing_it(tmp_path, value):
    path = at_revision(tmp_path / "malformed.db", "head")
    con = sqlite3.connect(path)
    con.execute("UPDATE alembic_version SET version_num = ?", (value,))
    con.commit()
    con.close()
    message = refused(path)
    assert "malformed revision" in message
    if value:
        assert value not in message


@pytest.mark.parametrize("form", ["plain", "uri"])
def test_missing_sqlite_file_is_refused_before_connecting_and_not_created(tmp_path, form):
    path = tmp_path / MARKER / "missing.db"
    target = (f"sqlite:///{path}" if form == "plain"
              else f"sqlite:///file:{path}?mode=rwc&uri=true")
    engine = engine_for(target)
    connects = []
    event.listen(engine, "connect", lambda *_: connects.append(1))
    with pytest.raises(SchemaRevisionError, match="database file does not exist") as raised:
        verify_schema_revision(engine)
    engine.dispose()
    assert not path.exists() and not path.parent.exists()
    assert connects == []
    assert MARKER not in str(raised.value) and str(tmp_path) not in str(raised.value)


# ---------------------------------------------------------------- unavailable, locked

def test_locked_database_propagates_the_connection_error_and_changes_nothing(tmp_path):
    path = at_revision(tmp_path / "locked.db", "head")
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        result = check(path, timeout=0.1)
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert isinstance(result, OperationalError), repr(result)
    assert check(path) == HEAD  # untouched once the lock is gone


def test_unavailable_database_propagates_the_connection_error(tmp_path):
    directory = tmp_path / "not-a-file.db"
    directory.mkdir()  # exists, but cannot be opened as a database
    engine = engine_for(directory)
    with pytest.raises(OperationalError):
        verify_schema_revision(engine)
    engine.dispose()
    assert list(directory.iterdir()) == []


# ---------------------------------------------------------------- application startup

def _start(monkeypatch, caplog, target_engine):
    """Start the application with its engine replaced; return (error, printed, logs)."""
    import main

    monkeypatch.setattr(database, "engine", target_engine)
    with caplog.at_level(logging.DEBUG):
        try:
            with TestClient(main.app) as client:
                assert client.get("/health").status_code == 200
            error = None
        except RuntimeError as exc:
            error = exc
    printed = "".join(traceback.format_exception(error)) if error else ""
    logs = "\n".join(record.getMessage() for record in caplog.records)
    return error, printed, logs


def test_startup_succeeds_on_a_database_at_head(tmp_path, monkeypatch, caplog):
    path = at_revision(tmp_path / "head.db", "head")
    before = fingerprint(path)
    error, _, logs = _start(monkeypatch, caplog, engine_for(path))
    assert error is None
    assert f"Database schema is at revision {HEAD}." in logs
    assert fingerprint(path) == before


def test_startup_refuses_a_database_behind_head(tmp_path, monkeypatch, caplog):
    folder = tmp_path / MARKER
    folder.mkdir()
    path = at_revision(folder / "behind.db", REGISTRATION)
    before = fingerprint(path)
    error, printed, logs = _start(monkeypatch, caplog, engine_for(path))
    assert error is not None
    expected = f"Database schema check failed: The database is at revision {REGISTRATION}; this code requires {HEAD}."
    assert expected in printed
    assert expected in logs
    for text in (printed, logs):
        assert MARKER not in text and "sqlite:" not in text and str(tmp_path) not in text
    assert fingerprint(path) == before


def test_startup_refuses_a_missing_database_without_creating_it(tmp_path, monkeypatch, caplog):
    path = tmp_path / MARKER / "casesync.db"
    error, printed, logs = _start(monkeypatch, caplog, engine_for(path))
    assert error is not None and "database file does not exist" in printed
    assert not path.parent.exists()
    assert MARKER not in printed and MARKER not in logs


def test_startup_redacts_unexpected_connection_errors(tmp_path, monkeypatch, caplog):
    directory = tmp_path / MARKER
    directory.mkdir()
    error, printed, logs = _start(monkeypatch, caplog, engine_for(directory))
    assert error is not None
    assert "Database schema check failed; see the application log." in printed
    assert "Database schema check failed: OperationalError at " in logs
    for text in (printed, logs):
        assert MARKER not in text and "sqlite:" not in text and "unable to open" not in text


def test_only_schema_revision_errors_have_a_message_to_show():
    assert schema_error_message(SchemaRevisionError("fixed text")) == "fixed text"
    assert schema_error_message(RuntimeError(f"postgresql://user:{MARKER}@host/db")) is None
    assert schema_error_message(OperationalError("SELECT 1", {}, Exception(MARKER))) is None


def test_startup_never_creates_tables(tmp_path, monkeypatch, caplog):
    import main

    def forbidden(*_args, **_kwargs):
        raise AssertionError("create_all() must not be called at startup")

    monkeypatch.setattr(MetaData, "create_all", forbidden)
    path = at_revision(tmp_path / "head.db", "head")
    error, _, _ = _start(monkeypatch, caplog, engine_for(path))
    assert error is None
    assert not hasattr(database, "init_db")
    source = Path(main.__file__).read_text()
    assert "create_all" not in source and "init_db" not in source
