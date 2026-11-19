"""
Create a fresh local CaseSync database during first-time setup.

Called by setup-casesync.bat from backend/ with the virtual environment
active. It automates exactly one case and refuses every other one:

    The effective DATABASE_URL (environment variable, then backend/.env, then
    the default -- the same resolution the application uses) names the
    default local SQLite file backend/casesync.db, and nothing exists at that
    path yet.

In that case the schema is built with ``alembic upgrade head`` against an
explicitly named staging file (never the configured URL). Only after every
migration succeeded is it installed as casesync.db, by an atomic operation
that fails if anything exists at that path: nothing is ever overwritten.

Anything else is left untouched:
- an existing local database (upgrade it by hand after a backup),
- any other database, including another SQLite file (never migrated here),
- a configuration that cannot be classified safely.

The database URL is never printed. Output is ASCII so that it is safe on any
Windows console code page.

Exit codes:
    0  created a new local database
    1  creating the database failed (nothing was moved into place)
    3  an existing local database was found and left unchanged
    4  an external database is configured; not migrated
    5  the configuration could not be classified safely; not migrated
"""

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
LOCAL_DB_NAME = "casesync.db"
SQLITE_SIDECARS = ("-journal", "-wal", "-shm")

CREATED, FAILED, EXISTING, EXTERNAL, UNKNOWN = 0, 1, 3, 4, 5
LOCAL = "local"

# On Windows os.rename never replaces an existing destination (it raises
# FileExistsError). On POSIX it silently does, so it is never used there.
_RENAME_NEVER_REPLACES = os.name == "nt"


def _same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def classify(url: str, backend_dir: Path = BACKEND_DIR):
    """
    Return LOCAL if ``url`` names backend_dir/casesync.db as a plain SQLite
    file, EXTERNAL if it names any other database, UNKNOWN if unsure.
    Nothing is connected to; the URL is only parsed.
    """
    from sqlalchemy.engine import make_url

    try:
        parsed = make_url(url)
    except Exception:
        return UNKNOWN
    if parsed.get_backend_name() != "sqlite":
        return EXTERNAL
    if parsed.drivername not in ("sqlite", "sqlite+pysqlite"):
        return UNKNOWN
    if parsed.query or parsed.username or parsed.password or parsed.host or parsed.port:
        return UNKNOWN
    database = parsed.database
    if not database or database == ":memory:" or database.startswith("file:"):
        return UNKNOWN
    path = Path(database)
    if not path.is_absolute():
        # The application and Alembic both run from backend/.
        path = backend_dir / path
    if _same_path(path, backend_dir / LOCAL_DB_NAME):
        return LOCAL
    return EXTERNAL


def configured_url(backend_dir: Path = BACKEND_DIR) -> str:
    """The effective DATABASE_URL, resolved exactly as the application does."""
    previous = os.getcwd()
    os.chdir(backend_dir)  # settings read ".env" relative to the working directory
    try:
        from core.config import Settings

        return Settings().DATABASE_URL
    finally:
        os.chdir(previous)


def _anything_at(target: Path) -> bool:
    candidates = [target] + [Path(str(target) + s) for s in SQLITE_SIDECARS]
    return any(os.path.lexists(p) for p in candidates)  # lexists: dangling links too


def _install(staging: Path, target: Path) -> None:
    """
    Make ``staging`` appear at ``target`` atomically, or fail.

    A hard link is created atomically and fails with FileExistsError if
    anything -- a file, a directory, a symlink, even a dangling one -- is at
    ``target``; it is supported on NTFS, APFS and the usual Linux file
    systems. Where hard links are unsupported (e.g. FAT/exFAT), Windows falls
    back to os.rename, which is also atomic and never replaces. POSIX has no
    such fallback: the install fails instead. The staging name is removed by
    the caller.
    """
    try:
        os.link(staging, target)  # src is our own regular file
    except FileExistsError:
        raise
    except OSError:
        if not _RENAME_NEVER_REPLACES:
            raise
        os.rename(staging, target)


def _build(target: Path) -> None:
    from alembic import command
    from alembic.config import Config

    staging = target.with_name(f".{target.name}.setup-{os.getpid()}")
    if _anything_at(staging):
        raise RuntimeError("A staging file from an earlier attempt is in the way.")
    try:
        cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{staging}".replace("%", "%%"))
        command.upgrade(cfg, "head")
        if _anything_at(target):
            raise RuntimeError("A database appeared at the target path during setup.")
        _install(staging, target)
    finally:
        # Only the staging file this run created is removed, never the target.
        # After a successful hard link this removes the extra name only.
        for p in [staging] + [Path(str(staging) + s) for s in SQLITE_SIDECARS]:
            if os.path.lexists(p):
                os.remove(p)


def main(backend_dir: Path = BACKEND_DIR, url_source=configured_url) -> int:
    try:
        kind = classify(url_source(backend_dir), backend_dir)
    except Exception:
        kind = UNKNOWN

    if kind == EXTERNAL:
        print("An external database is configured (DATABASE_URL in the environment")
        print("or backend\\.env). Setup does not migrate it. To prepare it by hand,")
        print("back it up, then run 'alembic upgrade head' in backend\\ with the")
        print("virtual environment active. See backend\\migrations\\README.md.")
        return EXTERNAL
    if kind != LOCAL:
        print("The database configuration could not be checked safely, so no")
        print("migration was run. Check DATABASE_URL in the environment and in")
        print("backend\\.env, then follow backend\\migrations\\README.md by hand.")
        return UNKNOWN

    target = backend_dir / LOCAL_DB_NAME
    if _anything_at(target):
        print("An existing local database was found and left unchanged.")
        print("If the backend refuses to start because the database is at an older")
        print("revision: stop the application, back up backend\\casesync.db, then run")
        print("'alembic upgrade head' in backend\\ with the virtual environment active.")
        return EXISTING

    try:
        _build(target)
    except Exception as exc:
        print(f"Creating the database failed ({type(exc).__name__}). Nothing was")
        print("moved into place. See backend\\migrations\\README.md.")
        return FAILED
    print("Created backend\\casesync.db at the newest schema revision.")
    return CREATED


if __name__ == "__main__":
    sys.exit(main())
