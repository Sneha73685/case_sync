# CaseSync Database Setup

CaseSync uses **SQLite**. The schema is created and upgraded only with
Alembic migrations; the application never creates tables itself.

This file is a short summary. The canonical instructions are:

- [`README.md` → Setup → Database and migrations](README.md#database-and-migrations)
  for installation, Docker and the Windows helper scripts.
- [`backend/migrations/README.md`](backend/migrations/README.md) for the
  migration history (`0001_baseline` to `0007_rejection_reason`), adopting
  an existing database, the startup schema check and the rules for new
  revisions.

## Summary

Run every command from `backend/`: the default database path
(`sqlite:///./casesync.db`) and the `.env` file are resolved relative to the
working directory.

```bash
cd backend
alembic upgrade head          # creates casesync.db, or upgrades it to the newest revision
uvicorn main:app --reload --port 8000
```

- At startup the server checks, read-only, that the database is at the
  newest revision (currently `0007_rejection_reason`) and refuses to start
  otherwise, naming the command to run.
- Before running `alembic upgrade head` on a database that holds data, stop
  the application and make a verified backup stored outside the repository.
- A database created by an older version without Alembic (tables but no
  `alembic_version`) must be **adopted**, not deleted; see
  `backend/migrations/README.md`.
- Docker: `docker compose run --rm backend alembic upgrade head`, against the
  `backend_data` volume (see the README).

## SQLite troubleshooting

- **"Database schema check failed"** at startup: the database is missing or
  not at the newest revision. Back it up if it exists, then run
  `alembic upgrade head` from `backend/`.
- **A new, empty database appears somewhere unexpected**: a command was run
  from a folder other than `backend/`.
- **Database locked**: stop every process using the database (the backend
  server, any open database browser) and try again.

## PostgreSQL: not supported

PostgreSQL cannot currently be used. The migrations after the baseline
(`0002`–`0007`) are implemented for SQLite only, so a PostgreSQL database
cannot reach the revision the server requires, and the server refuses to
start on it. Earlier versions of this file contained PostgreSQL installation
steps; they were removed because following them cannot produce a working
installation. PostgreSQL support would need PostgreSQL versions of the
migrations, which do not exist (see `docs/architecture/phase3_baseline.md`,
deferred architectural work).
