# M1.2.1 — Application Compatibility Check (read-only)

> **Historical report, superseded.** Note added 2026-11-20. This records a
> check made on 2026-11-15 against revision `0002_transcript_versions`. Its
> findings are kept as written. Since then startup no longer calls
> `init_db()`/`create_all()` (it verifies the schema revision instead) and the
> schema is at `0007_rejection_reason`. Current state:
> [`phase3_baseline.md`](phase3_baseline.md).

| | |
|---|---|
| Date | 2026-11-15 |
| Target | `backend/casesync.db` at revision `0002_transcript_versions` |
| Result | **Compatible.** The current backend starts and serves every read-only endpoint against the migrated database. No blocker found |
| Changes made | None to the database, the backup, code or configuration |

This report contains status codes, field names, value types and aggregate
counts only. No transcript text, identifier or personal information was
displayed or recorded.

## 1. Method

The real application object (`main.app`) was started in-process with
FastAPI's test client, which runs the actual startup path (`lifespan` →
`init_db()` → `create_all()`), the real routers, schemas and models. Only
`GET` requests were sent.

Two runs, each in its own process:

- **Run A — read-only connection.** The database was opened with SQLite's
  `mode=ro`, so any attempted write or schema change would have failed with
  an error.
- **Run B — normal connection.** The plain file URL, as the application
  opens it in normal use.

In both runs every SQL statement the application issued was recorded by its
verb only (never its parameters). Case identifiers needed for per-case
requests were taken in-process from the application's own case-list
response and never printed.

Safeguards: no speech-to-text key was set, and the process was started
outside `backend/` so `.env` was not read. The database was named by
explicit path. Endpoints that can write were not called, including the two
`GET` PDF routes (`/api/pdf/generate`, `/api/pdf/preview`), which create
files.

## 2. Startup

| Item | Result |
|---|---|
| Application startup | Succeeded in both runs |
| `init_db()` / `create_all()` | Ran; found all tables present; created nothing |
| Shutdown | Clean |
| Errors | None |
| Output on stderr | None |

## 3. Database connection and model compatibility

| Item | Result |
|---|---|
| Dialect | SQLite |
| Connection | Opened in both modes |
| Foreign-key enforcement on the application connection | On (`PRAGMA foreign_keys` = 1) |
| Tables seen | `alembic_version`, `cases`, `entities`, `fir_drafts`, `transcripts` |
| Triggers seen | `transcripts_reject_update`, `transcripts_reject_replace`, `transcripts_parent_is_previous_version` |
| ORM load of every `Transcript`, `Case`, `Entity`, `FIRDraft` row | Succeeded; 3 rows each |
| Identifier columns | Load as `UUID` objects |
| `Case.transcripts` / `Case.transcript` / `Transcript.case` | Consistent for every case: one version, and the current-version property returns it |
| Session state after the reads | Nothing pending (no new, changed or deleted objects) |

## 4. Alembic revision detection

| Item | Value |
|---|---|
| Revision recorded in the database | `0002_transcript_versions` |
| Head revision in the code | `0002_transcript_versions` |
| Match | Yes |

The application itself does not read the revision at startup yet (see
section 9).

## 5. Read-only endpoint results

Identical in both runs.

| Endpoint | Status | Response |
|---|---|---|
| `GET /health` | 200 | `status`, `app_name`, `version`, `speech_service`, `speech_service_configured` |
| `GET /` | 200 | `message`, `version`, `documentation`, `health` |
| `GET /openapi.json` | 200 | Schema generated |
| `GET /api/review/stats` | 200 | Seven integer counters |
| `GET /api/review/cases` | 200 | `cases` (3 items: `id`, `language`, `status`, `created_at`, `updated_at`), `total` |
| `GET /api/review/case/{id}` | 200 for all 3 cases | `case`, `transcript`, `entities`, `fir_draft`, each fully populated |
| `GET /api/upload/transcript/{id}` | 200 for all 3 cases | `id`, `case_id`, `text`, `audio_filename`, `duration_seconds`, `created_at` |
| `GET /api/ner/entities/{id}` | 200 for all 3 cases | `id`, `case_id`, `person_names`, `locations`, `dates`, `incident`, `raw_entities`, `created_at`, `updated_at` |
| `GET /api/fir/draft/{id}` | 200 for all 3 cases | `id`, `case_id`, `content`, `status`, `officer_notes`, `reviewed_by`, `approved_by`, `created_at`, `updated_at` |
| `GET /api/review/case/<unknown id>` | 404 | Handled normally |

Response serialization is unchanged from before versioning: the same field
names as the existing response schemas, with no validation error. The new
transcript columns (`version_number`, `origin` and the others) are not yet
exposed by the API; that is M1.3.

## 6. Legacy transcript compatibility

| Check | Result |
|---|---|
| Transcripts in the database | 3 |
| Classification | All `LEGACY_UNVERSIONED`, version 1 |
| Parent | None, on all 3 (column and relationship) |
| ASR metadata, author label, identity assurance, reason | None, on all 3 |
| Retrieved through the transcript endpoint | 3 of 3 returned 200 with non-empty text and the matching case identifier |
| Retrieved through the case-detail endpoint | 3 of 3 |

A legacy transcript reads through the ORM and through both API routes
exactly as a transcript did before the migration.

## 7. No schema creation or modification

| Evidence | Result |
|---|---|
| Run A on a read-only connection | Completed with no error, so startup and all requests needed no write |
| SQL statements issued (both runs) | 47 `SELECT`, 5 `PRAGMA`; **no** `INSERT`, `UPDATE`, `DELETE`, `CREATE`, `ALTER` or `DROP` |
| Sidecar files after the runs | None |

## 8. Database checksum

| | SHA-256 | Size | Modified |
|---|---|---|---|
| Before | `0016bde2de387de006027b9375617302f1575132d52d60288b3408e454f3f4ad` | 118784 | 2026-11-15 23:09:52 |
| After run A | identical | | |
| After run B | identical | 118784 | 2026-11-15 23:09:52 |
| After the regression suite | identical | | |

The database is byte-for-byte unchanged. The backup was not opened; its
checksum is still `11e98fdf397091b1852c0709630e1490b547dd544773eaf835e7ef74200187eb`.

Regression suite (disposable test database): 286 passed, 0 failed, 0
skipped.

## 9. Startup warnings and notes

1. **Hindi font not found** (logged at startup by the PDF service: "Hindi
   font not found… install Noto Sans Devanagari"). Not related to the
   database or the migration; it affects Hindi PDF rendering on this
   machine and existed before.
2. **Misleading log line.** Startup logs "Database tables created
   successfully" although nothing was created; the message comes from
   `init_db()` and is printed unconditionally.
3. **Deprecation warnings** from libraries (`datetime.utcnow()`,
   `declarative_base()`, Pydantic class-based config), unchanged.
4. No error was logged.

## 10. Limits of this check

- **Reads only.** Upload, extraction, FIR generation, review status
  changes, edits, PDF generation and deletion were not exercised against
  the real database. They are covered by the regression suite on
  disposable databases with the same schema.
- **In-process, not a running server.** The application was started through
  the test client, not `uvicorn`, and with the working directory outside
  `backend/`. The real `.env` and a real server process were not used, so
  configuration-specific behaviour (for example a different database path
  in `.env`) is not covered here beyond the earlier configuration check.
- **Frontend not exercised.**
- **Triggers not fired** on the real database (that would require write
  attempts).

## 11. Remaining blockers

None for using the application with the migrated database, and none for
starting M1.3.

Open items carried forward, not blockers:

- Startup still uses `create_all()` and does not check the Alembic
  revision.
- `PUT /api/upload/transcript/{case_id}` returns 501 until the correction
  API exists.
- Routes use an unordered "first transcript" lookup, which is correct only
  while each case has one version; M1.3 must replace it.
- The Docker volume and the PostgreSQL installation remain unadopted and
  untouched.
- `backend/casesync.db` is world-readable.
