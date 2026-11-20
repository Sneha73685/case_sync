"""
CaseSync Database Module
Handles SQLAlchemy engine, session management, and database dependencies.
"""

import logging
import os
import re
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from typing import Generator, Optional

from core.config import settings

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
VERSION_TABLE = "alembic_version"


# Create SQLAlchemy engine
# Different settings for SQLite vs PostgreSQL
if settings.DATABASE_URL.startswith("sqlite"):
    # SQLite settings
    engine = create_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
        echo=settings.DEBUG,  # Log SQL queries in debug mode
        hide_parameters=True,  # Never log bound values (transcripts, names)
        connect_args={"check_same_thread": False}  # Required for SQLite
    )
else:
    # PostgreSQL settings
    engine = create_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        echo=settings.DEBUG,  # Log SQL queries in debug mode
        hide_parameters=True  # Never log bound values (transcripts, names)
    )

if engine.dialect.name == "sqlite":
    # SQLite does not enforce foreign keys unless each connection asks for it.
    # Without this, ON DELETE RESTRICT on transcript versions would do nothing.
    @event.listens_for(engine, "connect")
    def _enforce_sqlite_foreign_keys(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


# SessionLocal class for creating database sessions
# autocommit=False: Manual transaction control
# autoflush=False: Manual flush control for better performance
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

# Base class for all ORM models
Base = declarative_base()


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency that provides a database session.
    Ensures proper cleanup after request completion.

    Usage in routes:
        @app.get("/items")
        def get_items(db: Session = Depends(get_db)):
            ...

    Yields:
        Session: SQLAlchemy database session
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class SchemaRevisionError(RuntimeError):
    """
    The database is not at the schema revision this code requires.

    Messages contain only fixed text, revision IDs and counts: never the
    database URL, a file path or a stored value other than a revision ID.
    """


def schema_error_message(error: BaseException) -> Optional[str]:
    """
    The text of a SchemaRevisionError, which is built safe to show; None for
    any other exception, whose message may hold a URL, host or user.
    """
    return str(error) if isinstance(error, SchemaRevisionError) else None


# What Alembic writes: revision IDs are short identifiers (VARCHAR(32)). A
# value of any other shape is reported as malformed and never echoed.
_REVISION_ID = re.compile(r"[A-Za-z0-9_]{1,32}")

_UPGRADE_HINT = (
    "Back up the database, then run `alembic upgrade head` from backend/ "
    "(see backend/migrations/README.md). Startup never migrates."
)


def _migration_scripts(alembic_ini: Path):
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(Config(str(alembic_ini)))


def _single_head(scripts) -> str:
    heads = scripts.get_heads()
    if len(heads) != 1:
        raise SchemaRevisionError(
            f"The migration scripts have {len(heads)} heads; exactly one is required. "
            "This build is inconsistent. The database was not opened."
        )
    return heads[0]


def migration_head(alembic_ini: Path = ALEMBIC_INI) -> str:
    """
    The single head revision of the migration scripts: the schema this code
    requires. Read from the scripts themselves, so it cannot go stale when a
    revision is added. Reads the revision files only; opens no database.
    """
    return _single_head(_migration_scripts(alembic_ini))


def _sqlite_file(url: URL) -> Optional[str]:
    """The file a SQLite URL names, or None for in-memory and non-SQLite URLs."""
    if url.get_backend_name() != "sqlite":
        return None
    database = url.database or ""
    if str(url.query.get("uri", "")).lower() in ("true", "1"):
        if url.query.get("mode") == "memory":
            return None
        database = database[len("file:"):] if database.startswith("file:") else database
    if database in ("", ":memory:"):
        return None
    return database


def verify_schema_revision(bind=None, alembic_ini: Path = ALEMBIC_INI) -> str:
    """
    Check, read-only, that the database is at the migration head.

    Returns the head revision. Raises SchemaRevisionError when the scripts
    have more than one head, the SQLite file does not exist, or the database
    has no, an empty, a malformed, an earlier or an unknown revision, or more
    than one revision row. Connection errors (unavailable, locked) propagate
    unchanged. Nothing is created, migrated or repaired: the check only
    reads, and a missing SQLite file is reported before any connection is
    opened, so none is created.
    """
    scripts = _migration_scripts(alembic_ini)
    head = _single_head(scripts)
    known = {script.revision for script in scripts.walk_revisions()}

    bind = engine if bind is None else bind
    sqlite_file = _sqlite_file(bind.url)
    if sqlite_file is not None and not os.path.exists(sqlite_file):
        raise SchemaRevisionError(
            "The database file does not exist (check DATABASE_URL and the working "
            "directory). A new installation is created with `alembic upgrade head` "
            "from backend/. Nothing was created."
        )

    with bind.connect() as connection:
        if not inspect(connection).has_table(VERSION_TABLE):
            raise SchemaRevisionError(
                "The database is not managed by Alembic (no alembic_version table). "
                "A new, empty database is set up with `alembic upgrade head`; a database "
                "holding data must be adopted first (backend/migrations/README.md)."
            )
        rows = [row[0] for row in connection.execute(text(f"SELECT version_num FROM {VERSION_TABLE}"))]

    if not rows:
        raise SchemaRevisionError(
            f"The alembic_version table is empty; the schema revision is unknown. "
            f"This code requires {head}."
        )
    if len(rows) > 1:
        raise SchemaRevisionError(
            f"The alembic_version table holds {len(rows)} rows; exactly one is expected. "
            f"This code requires {head}."
        )
    current = rows[0]
    if not isinstance(current, str) or not _REVISION_ID.fullmatch(current):
        raise SchemaRevisionError(
            f"The alembic_version table holds a malformed revision. This code requires {head}."
        )
    if current == head:
        return head
    if current in known:
        raise SchemaRevisionError(
            f"The database is at revision {current}; this code requires {head}. {_UPGRADE_HINT}"
        )
    raise SchemaRevisionError(
        f"The database is at revision {current}, which these migration scripts do not "
        f"contain (code older than the database, or a different database). This code "
        f"requires {head}. Nothing was changed."
    )


def drop_db() -> None:
    """
    Drop all database tables.
    Use with caution - only for development/testing.
    """
    Base.metadata.drop_all(bind=engine)
    logger.warning("Database tables dropped.")
