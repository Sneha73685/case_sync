CaseSync - Windows Batch Files
==============================

These batch files automate setting up and running CaseSync on Windows.
The main README.md (section "Setup") is the canonical guide; this file only
describes the scripts.

REQUIREMENTS
------------
- Python 3.10+
- Node.js 20+ recommended. The Vite development server also runs on Node 18,
  but the frontend test tooling (Vitest 4) requires Node 20, 22 or 24+.
- A Deepgram API key (https://console.deepgram.com/). Without one the
  application starts, but audio upload is refused.

THE SCRIPTS
-----------

setup-casesync.bat  (run once, first time)
   1. Checks that Python and Node.js are installed.
   2. Creates backend\venv. NOTE: an existing backend\venv is DELETED and
      recreated.
   3. Installs the backend packages (requirements.txt) and the frontend
      packages (npm install).
   4. Creates backend\.env from backend\.env.sample, only if backend\.env
      does not exist yet. Edit it and set DEEPGRAM_API_KEY.
   5. Creates the database by running backend\setup_database.py, which runs
      the Alembic migrations ("alembic upgrade head"). It does this only when
      DATABASE_URL is the default local backend\casesync.db and that file
      does not exist yet:
        - an existing local database is left unchanged (upgrade it by hand
          after a backup, see below);
        - an external database, or a configuration that cannot be checked
          safely, is never migrated by the script: prepare it by hand.

start-casesync.bat  (normal start)
   - Starts the backend (python main.py, port 8000) and the frontend
     (npm run dev, port 5173) in two windows, runs npm install if
     frontend\node_modules is missing, and opens the browser.

quick-start.bat
   - Starts the same two servers in minimised windows with minimal output,
     and opens the browser. Unlike start-casesync.bat it does not run
     npm install, so frontend\node_modules must already exist.

stop-casesync.bat
   *** WARNING: NOT LIMITED TO CASESYNC ***
   - Runs "taskkill /f /im python.exe" and "taskkill /f /im node.exe".
     This force-terminates EVERY Python and Node.js process on the machine,
     including unrelated ones (other projects, notebooks, editor language
     servers), without asking. Unsaved work in those programs is lost.
   - It then also closes the "CaseSync Backend" / "CaseSync Frontend"
     windows and reports whether ports 8000 and 5173 are free.
   - Safer alternative: close the two CaseSync windows by hand.

DATABASE AND STARTUP SCHEMA CHECK
---------------------------------
- The backend never creates tables and never migrates. At startup it checks
  that the database is at the newest migration revision and REFUSES TO START
  otherwise ("Database schema check failed"), naming the command to run.
- The start scripts do not run migrations. After an update that adds a
  migration: stop CaseSync, back up backend\casesync.db, then run
      cd backend
      venv\Scripts\activate
      alembic upgrade head
- A database created by an older CaseSync without Alembic must be adopted,
  not deleted: see backend\migrations\README.md.

SERVICE URLS
------------
- Application:        http://localhost:5173
- Backend API:        http://localhost:8000
- API documentation:  http://localhost:8000/docs
- Health check:       http://localhost:8000/health

TROUBLESHOOTING
---------------
- Backend window shows "Database schema check failed": see "Database and
  startup schema check" above.
- Port 8000 or 5173 already in use: close the CaseSync windows, or stop the
  process using the port. Use stop-casesync.bat only if you accept that it
  stops all Python and Node.js processes.
- Missing dependencies: run setup-casesync.bat again (it recreates the venv;
  an existing backend\.env and database are left unchanged).
- "Speech-to-text is not configured": set DEEPGRAM_API_KEY in backend\.env
  and restart the backend.
- Frontend will not start: check that Node.js is installed (20+ recommended)
  and that frontend\node_modules exists (run npm install in frontend, or use
  start-casesync.bat, which installs it when missing).
