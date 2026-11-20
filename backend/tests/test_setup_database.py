"""
setup_database.py (used by setup-casesync.bat) migrates only a fresh default
local SQLite database, and never prints the database URL.

Every test uses a temporary folder as the "backend" directory; the real
backend/casesync.db is never touched.
"""

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect

import setup_database as sd

SECRET = "s3cr3t-token-value"


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///./casesync.db",
        "sqlite:///casesync.db",
        "sqlite+pysqlite:///./casesync.db",
        "sqlite:///./sub/../casesync.db",
    ],
)
def test_default_local_sqlite_is_local(tmp_path, url):
    assert sd.classify(url, tmp_path) == sd.LOCAL


def test_absolute_path_to_the_local_file_is_local(tmp_path):
    assert sd.classify(f"sqlite:///{tmp_path / 'casesync.db'}", tmp_path) == sd.LOCAL


@pytest.mark.parametrize(
    "url",
    [
        f"postgresql://user:{SECRET}@db.example:5432/casesync",
        f"postgresql+psycopg2://user:{SECRET}@localhost/casesync",
        f"mysql://user:{SECRET}@localhost/casesync",
        "sqlite:///./other.db",
        "sqlite:///../casesync.db",
        "sqlite:////elsewhere/casesync.db",
    ],
)
def test_any_other_database_is_external(tmp_path, url):
    assert sd.classify(url, tmp_path) == sd.EXTERNAL


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not a url",
        "sqlite://",
        "sqlite:///:memory:",
        "sqlite:///file:casesync.db?mode=memory&uri=true",
        "sqlite:///./casesync.db?mode=ro",
        "sqlite+aiosqlite:///./casesync.db",
    ],
)
def test_unclear_configurations_are_unknown(tmp_path, url):
    assert sd.classify(url, tmp_path) == sd.UNKNOWN


def _source(url):
    return lambda _backend_dir: url


def _head_revision():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(Config(str(sd.BACKEND_DIR / "alembic.ini"))).get_current_head()


def test_fresh_local_database_is_created_at_head(tmp_path, capsys):
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.CREATED
    db = tmp_path / "casesync.db"
    tables = set(inspect(create_engine(f"sqlite:///{db}")).get_table_names())
    assert "alembic_version" in tables and len(tables) > 1
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    assert con.execute("SELECT version_num FROM alembic_version").fetchall() == [(_head_revision(),)]
    con.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["casesync.db"]  # no staging left
    assert db.stat().st_nlink == 1  # the staging hard link was removed


def test_existing_local_database_is_left_unchanged(tmp_path):
    db = tmp_path / "casesync.db"
    sqlite3.connect(db).execute("CREATE TABLE keep (x)").connection.commit()
    before = db.read_bytes()
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.EXISTING
    assert db.read_bytes() == before


@pytest.mark.parametrize("sidecar", ["casesync.db-wal", "casesync.db-journal"])
def test_leftover_sqlite_sidecar_counts_as_existing(tmp_path, sidecar):
    (tmp_path / sidecar).write_bytes(b"")
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.EXISTING
    assert not (tmp_path / "casesync.db").exists()


def test_dangling_symlink_counts_as_existing(tmp_path):
    (tmp_path / "casesync.db").symlink_to(tmp_path / "missing" / "target.db")
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.EXISTING
    assert not (tmp_path / "missing").exists()


def test_external_database_is_never_migrated_and_not_revealed(tmp_path, capsys, monkeypatch):
    def _no_build(_target):
        raise AssertionError("must not migrate")

    monkeypatch.setattr(sd, "_build", _no_build)
    url = f"postgresql://user:{SECRET}@db.example/casesync"
    assert sd.main(tmp_path, _source(url)) == sd.EXTERNAL
    out = capsys.readouterr()
    assert SECRET not in out.out + out.err and "db.example" not in out.out + out.err
    assert list(tmp_path.iterdir()) == []


def test_other_sqlite_file_is_external_even_when_the_local_file_is_missing(tmp_path):
    other = tmp_path / "elsewhere.db"
    assert sd.main(tmp_path, _source(f"sqlite:///{other}")) == sd.EXTERNAL
    assert list(tmp_path.iterdir()) == []


def test_unreadable_configuration_is_refused(tmp_path, capsys):
    def _broken(_backend_dir):
        raise ValueError(SECRET)

    assert sd.main(tmp_path, _broken) == sd.UNKNOWN
    assert SECRET not in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


def test_failed_migration_moves_nothing_into_place(tmp_path, monkeypatch, capsys):
    from alembic import command

    def _fail(cfg, _rev):
        Path(cfg.get_main_option("sqlalchemy.url")[len("sqlite:///"):]).write_bytes(b"x")
        raise RuntimeError(SECRET)

    monkeypatch.setattr(command, "upgrade", _fail)
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.FAILED
    assert list(tmp_path.iterdir()) == []
    assert SECRET not in capsys.readouterr().out


def test_configured_url_reads_dotenv_like_the_application(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    (tmp_path / ".env").write_text(f"DATABASE_URL=postgresql://u:{SECRET}@h/db\n")
    assert sd.classify(sd.configured_url(tmp_path), tmp_path) == sd.EXTERNAL


def test_environment_variable_overrides_dotenv(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("DATABASE_URL=sqlite:///./casesync.db\n")
    monkeypatch.setenv("DATABASE_URL", f"postgresql://u:{SECRET}@h/db")
    assert sd.classify(sd.configured_url(tmp_path), tmp_path) == sd.EXTERNAL


def test_setup_script_delegates_to_the_guarded_helper():
    bat = (sd.BACKEND_DIR.parent / "setup-casesync.bat").read_text(encoding="utf-8")
    assert "python setup_database.py" in bat
    assert not any(line.strip().startswith("alembic ") for line in bat.splitlines())
    assert "DATABASE_URL%" not in bat and "%DATABASE_URL" not in bat


# --- Installing the migrated file: atomic, never overwrites -----------------

FOREIGN = b"someone else's database - must survive byte for byte"


def _assert_failed_cleanly(tmp_path, capsys, expected_names):
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(expected_names)
    assert not any(p.name.startswith(".casesync.db.setup-") for p in tmp_path.iterdir())
    assert "Creating the database failed" in capsys.readouterr().out


def test_destination_appearing_during_migration_is_not_overwritten(tmp_path, monkeypatch, capsys):
    from alembic import command

    real_upgrade = command.upgrade
    target = tmp_path / "casesync.db"

    def _upgrade_then_race(cfg, rev):
        real_upgrade(cfg, rev)
        target.write_bytes(FOREIGN)

    monkeypatch.setattr(command, "upgrade", _upgrade_then_race)
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.FAILED
    assert target.read_bytes() == FOREIGN
    _assert_failed_cleanly(tmp_path, capsys, ["casesync.db"])


def test_destination_appearing_just_before_installation_is_not_overwritten(tmp_path, monkeypatch, capsys):
    # The file appears after the last existence check, at the install itself:
    # only the atomic no-overwrite operation can protect it.
    real_link = sd.os.link
    target = tmp_path / "casesync.db"

    def _race_then_link(src, dst, *args, **kwargs):
        target.write_bytes(FOREIGN)
        return real_link(src, dst, *args, **kwargs)

    monkeypatch.setattr(sd.os, "link", _race_then_link)
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.FAILED
    assert target.read_bytes() == FOREIGN
    _assert_failed_cleanly(tmp_path, capsys, ["casesync.db"])


def test_dangling_symlink_appearing_before_installation_is_not_followed(tmp_path, monkeypatch, capsys):
    real_link = sd.os.link
    target = tmp_path / "casesync.db"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    def _race_then_link(src, dst, *args, **kwargs):
        target.symlink_to(elsewhere / "target.db")
        return real_link(src, dst, *args, **kwargs)

    monkeypatch.setattr(sd.os, "link", _race_then_link)
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.FAILED
    assert target.is_symlink() and list(elsewhere.iterdir()) == []
    _assert_failed_cleanly(tmp_path, capsys, ["casesync.db", "elsewhere"])


def test_install_never_falls_back_to_rename_on_posix(tmp_path, monkeypatch, capsys):
    def _no_hard_links(*_args, **_kwargs):
        raise PermissionError("hard links not supported")

    def _no_rename(*_args, **_kwargs):
        raise AssertionError("rename can overwrite on POSIX and must not be used")

    monkeypatch.setattr(sd, "_RENAME_NEVER_REPLACES", False)
    monkeypatch.setattr(sd.os, "link", _no_hard_links)
    monkeypatch.setattr(sd.os, "rename", _no_rename)
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.FAILED
    _assert_failed_cleanly(tmp_path, capsys, [])


def test_windows_without_hard_links_installs_by_non_replacing_rename(tmp_path, monkeypatch):
    def _no_hard_links(*_args, **_kwargs):
        raise PermissionError("hard links not supported")

    monkeypatch.setattr(sd, "_RENAME_NEVER_REPLACES", True)
    monkeypatch.setattr(sd.os, "link", _no_hard_links)
    assert sd.main(tmp_path, _source("sqlite:///./casesync.db")) == sd.CREATED
    assert sorted(p.name for p in tmp_path.iterdir()) == ["casesync.db"]


def test_existing_destination_makes_install_raise_without_change(tmp_path):
    staging, target = tmp_path / ".staging", tmp_path / "casesync.db"
    staging.write_bytes(b"new")
    target.write_bytes(FOREIGN)
    with pytest.raises(FileExistsError):
        sd._install(staging, target)
    assert target.read_bytes() == FOREIGN and staging.read_bytes() == b"new"
