# CaseSync Database Setup Guide

## Current Status: Fixed! ✅

The application has been configured to use SQLite by default for easier development. No PostgreSQL setup required!

## Quick Start (Recommended)

The app is configured with an SQLite database. Create it with the migrations, then run the backend (both from `backend/`):

```bash
cd backend
alembic upgrade head
uvicorn main:app --reload
```

`alembic upgrade head` creates `casesync.db` in the backend directory and records its schema revision. The server never creates tables itself: it checks at startup that the database is at the newest revision and refuses to start otherwise, naming the command to run. Run `alembic upgrade head` again (after backing up `casesync.db`) when an update adds a migration. See `backend/migrations/README.md`.

## Alternative: PostgreSQL Setup

> **Not currently usable.** The migrations after the baseline
> (`0002`–`0005`) are implemented for SQLite only, so a PostgreSQL database
> cannot reach the revision the server requires, and the server refuses to
> start on it. The steps below are kept for reference.

If you prefer PostgreSQL, follow these steps:

### Option 1: Install PostgreSQL and Create Database

1. **Install PostgreSQL:**
   - Download from: https://www.postgresql.org/download/windows/
   - During installation, remember the password you set for the `postgres` user

2. **Create the database:**

   ```sql
   -- Connect to PostgreSQL as postgres user
   psql -U postgres -h localhost

   -- Create the database
   CREATE DATABASE casesync;

   -- Exit
   \q
   ```

3. **Update .env file:**
   ```env
   # Replace with your PostgreSQL password
   DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/casesync
   ```

### Option 2: Use Docker PostgreSQL

```bash
# Start PostgreSQL in Docker
docker run --name casesync-postgres -e POSTGRES_DB=casesync -e POSTGRES_PASSWORD=postgres -p 5432:5432 -d postgres:13

# Update .env file
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/casesync
```

### Option 3: Reset PostgreSQL Password

If you have PostgreSQL installed but forgot the password:

```bash
# Stop PostgreSQL service
net stop postgresql-x64-13

# Start in single-user mode (run as Administrator)
postgres --single -D "C:\Program Files\PostgreSQL\13\data" postgres

# In single-user mode:
ALTER USER postgres PASSWORD 'newpassword';

# Exit and restart service
net start postgresql-x64-13
```

## Switching Between Databases

### Current: SQLite (Default)

```env
DATABASE_URL=sqlite:///./casesync.db
```

### Switch to PostgreSQL

```env
DATABASE_URL=postgresql://postgres:your_password@localhost:5432/casesync
```

A different `DATABASE_URL` names a different database: run `alembic upgrade head` against it before starting the application (PostgreSQL: see the note above).

## Troubleshooting

### SQLite Issues

- **Permission errors**: Run terminal as Administrator
- **Database locked**: Close all connections and restart the app

### PostgreSQL Issues

- **Connection refused**: Ensure PostgreSQL service is running
- **Password errors**: Reset password using instructions above
- **Database doesn't exist**: Create it using `CREATE DATABASE casesync;`
- **Port conflicts**: Change port in DATABASE_URL if 5432 is taken

## Database Features

SQLite supports all CaseSync features (PostgreSQL currently does not; see the note above):

- ✅ Case management
- ✅ Audio transcription storage
- ✅ Entity extraction
- ✅ FIR draft generation
- ✅ Review workflow
- ✅ PDF export

**Note**: PostgreSQL support needs PostgreSQL versions of the migrations, which do not exist yet.
