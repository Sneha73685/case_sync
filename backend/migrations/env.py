"""
Alembic migration environment for CaseSync.

- The database URL comes from the application settings unless the caller set
  one on the Alembic config (the migration tests do, to target a disposable
  database). The URL is never logged.
- A database that already has tables but no ``alembic_version`` table is an
  existing installation that has not been adopted. This environment refuses
  to touch it: see "Existing installations" in migrations/README.md.
- Nothing here runs at application startup.
"""

from alembic import context
from alembic.util import CommandError
from sqlalchemy import create_engine, event, inspect, pool

from core.config import settings
from database import Base
from models import models  # noqa: F401  (registers the tables on Base.metadata)

config = context.config
target_metadata = Base.metadata

VERSION_TABLE = "alembic_version"


def _database_url() -> str:
    return config.get_main_option("sqlalchemy.url") or settings.DATABASE_URL


def _refuse_unadopted_database(connection) -> None:
    """
    Stop before anything is written to an existing, unmanaged database.

    Running the baseline against it would fail on the first existing table,
    and stamping it without verification would record a schema nobody
    checked. The only way past this check is the ``baseline_verified``
    attribute, which cannot be set from the command line: it is reserved for
    the verify-then-stamp adoption step.
    """
    tables = set(inspect(connection).get_table_names())
    if not tables or VERSION_TABLE in tables:
        return
    if config.attributes.get("baseline_verified") is True:
        return
    raise CommandError(
        "This database already contains tables but is not managed by Alembic. "
        "It must be verified against the baseline and backed up before it is "
        "stamped. Nothing was changed. See backend/migrations/README.md."
    )


def run_migrations_online() -> None:
    engine = create_engine(
        _database_url(), poolclass=pool.NullPool, hide_parameters=True
    )
    is_sqlite = engine.dialect.name == "sqlite"

    if is_sqlite:
        # pysqlite commits DDL as it goes unless it is told to leave
        # transaction control alone. With these two hooks a migration runs in
        # one real transaction, so a failed migration leaves no partial schema.
        @event.listens_for(engine, "connect")
        def _manual_transactions(dbapi_connection, _record):
            dbapi_connection.isolation_level = None
            # Migrations rebuild tables (create, copy, drop, rename). With
            # enforcement on, dropping a table would fire ON DELETE actions.
            # Revisions check integrity themselves before and after.
            dbapi_connection.execute("PRAGMA foreign_keys=OFF")

        @event.listens_for(engine, "begin")
        def _emit_begin(connection):
            connection.exec_driver_sql("BEGIN")

    try:
        with engine.connect() as connection:
            _refuse_unadopted_database(connection)
            connection.rollback()  # end the read-only inspection transaction
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                version_table=VERSION_TABLE,
                render_as_batch=is_sqlite,
                transactional_ddl=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise CommandError("Offline (--sql) mode is not supported for CaseSync migrations.")

run_migrations_online()
