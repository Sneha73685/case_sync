# M1 — Transcript Versioning Implementation Plan

> **Historical document: implemented.** Status note added 2026-11-20. This
> plan has since been implemented (migrations `0002_transcript_versions` and
> `0003_transcript_provenance`, the versioned transcript API of M1.3), and the
> schema has moved on to `0007_rejection_reason`. The "Status: Plan only"
> line below and all "Existing" descriptions record the repository as it was
> when the plan was written and are kept unchanged. For the current state see
> [`phase3_baseline.md`](phase3_baseline.md) and
> [`backend/migrations/README.md`](../../backend/migrations/README.md).

| | |
|---|---|
| Status | Plan only. Nothing in this document is implemented |
| Revision | 2 — owner decisions D-1 to D-8 incorporated; effective database configuration verified (section 3.5); Alembic strategy refined for the verified configuration |
| Date | 2026-11-15 |
| Branch inspected | `release/v1` (working tree as found; no Git command was run) |
| Authoritative references | `docs/architecture/iif_i_field_specification.md` (revision 3; sections 4.2, 4.3, 4.6, 4.7, 5.1, 9.1, ADR-FIR-001, 005, 011), `docs/architecture/implementation_gap_audit.md` (sections 2.4, 5 A to C, 6, 7.1, 9, 10 M1, 11, 12), `docs/asr-evaluation/fir_scenario_design_audit.md` (sections 2.3, 4 stages 2 to 4) |
| Owner decisions taken as given | Alembic is the migration framework; existing databases are preserved; fresh installs build the schema through migrations; schema changes are explicit and reviewable |

How to read this document: "Existing" describes what the repository does
today, with file and line references. "Proposed" describes what M1 would
change. Anything marked **UNVERIFIED** was not established by this
investigation.

Three kinds of statement are kept apart throughout:

- **APPROVED (D-n)**: decided by the owner. Recorded in the table below and
  in section 15.1. Not open for change during implementation.
- **Proposed**: an implementation detail chosen by this plan to carry out an
  approved decision. Reviewable in the normal way.
- **Open (Q-n)**: unresolved; listed in section 15.2.

What was and was not done for this plan:

- Read: backend models, database module, configuration, startup, all five
  route modules, the ASR and NER services, `case_files.py`, the schemas,
  `conftest.py`, the test inventory and selected test bodies, Docker and
  compose files, the batch scripts, README and `DATABASE_SETUP.md`, and the
  frontend's use of the transcript and entity APIs.
- Read-only schema metadata inspection of `backend/casesync.db` (section 3.4).
  No application row was selected.
- `backend/.env.example` (a template with placeholder values) was read for
  its `DATABASE_URL` line.
- Revision 2, with owner authorisation: `backend/.env` and
  `backend/.env.sample` were parsed by a script that reported only the
  dialect, the file's base name, and whether the path is relative. Their
  contents, the URL and all other values were never displayed and are not
  recorded here.
- Not run: tests, the application, migrations, Git. Not opened:
  `backend/uploads`, `backend/pdfs`, recordings. Nothing was installed or
  modified other than creating this file. No database service was started,
  stopped or connected to.

### Owner decisions and implementation readiness (revision 2)

**Approved decisions.**

| ID | Approved decision | Where it is carried out |
|---|---|---|
| D-1 | Extend the existing `transcripts` table. Each row is one immutable transcript version | 5.1, 5.2 |
| D-2 | Startup fails safely if the database was not initialised through migrations. Fresh installations use an explicit migration command | 4.1, 4.6 |
| D-3 | Every `HUMAN_CORRECTION` version identifies its exact parent version. The parent is mandatory for corrections | 5.2, 7, 9, 10 |
| D-4 | Transcript-row immutability is enforced by a database trigger in addition to application protections. The trigger is created only after backfills and transformations are complete. No new deletion restriction in M1 | 6, 11.1 |
| D-5 | SQLite foreign-key enforcement is enabled after checking for existing violations. If violations exist: stop and report. No silent repair or deletion | 4.7, 5.6 |
| D-6 | Available ASR execution metadata is preserved: engine, model, requested language, reported language, confidence, duration, word count, relevant sanitised request options. Never credentials or secrets | 5.4 |
| D-7 | An identical correction creates no version. The comparison is on the actual stored text, without destructive normalisation | 7 |
| D-8 | Pre-M1 transcript rows are classified `LEGACY_UNVERSIONED` and never assumed to be original ASR output | 11 |

**What the plan establishes.**

| # | Question | Answer | Section |
|---|---|---|---|
| 1 | Which database is the runtime database | SQLite, the file `backend/casesync.db`, configured by `backend/.env` (same value as the code default), when the backend is started from `backend/` as every documented start path does. Verified, not assumed | 3.5 |
| 2 | How it is preserved | Schema verified against the baseline, foreign-key check, verified file backup outside the repository, then stamp; a second backup before the M1 upgrade; rows are never deleted or rewritten by the migration | 4.2, 4.5, 4.7, 11 |
| 3 | How Alembic is introduced | Frozen `0001_baseline` equal to today's schema; `0002_transcript_versions` for M1; verify-then-stamp for existing databases; explicit command for fresh ones; startup checks the revision and never creates or migrates | 4 |
| 4 | How legacy transcripts are classified | Version 1, `LEGACY_UNVERSIONED`, no ASR metadata, no author; no code path can relabel them | 11 |
| 5 | How immutability is enforced | No route updates a row; ORM guard; database `BEFORE UPDATE` trigger created as the last migration step; tests | 6 |
| 6 | How corrected versions are created | Insert-only; the request must name the parent version, which must be the current head; identical text creates nothing; uniqueness constraint resolves races | 7, 10 |
| 7 | How extraction provenance is preserved | The version ID is captured before extraction runs and written with the results; never re-associated; pre-M1 entity rows stay "unknown" | 8 |

**Readiness.** Implementation can start (steps 1 and 2 of section 13).
There is no blocker for the code or for the verified runtime database. Two
items remain open and affect only *other* database installations, not the
start of work: Q-2a (Docker volume) and Q-2b (the stopped local PostgreSQL
installation). Details in section 15.5.

---

## 1. Objective and Scope

### 1.1 Objective

Make transcripts append-only and versioned, so that:

1. The original ASR output is stored once and can never be changed
   (ADR-FIR-001 layer A; spec 4.2 "Original transcript").
2. A human correction creates a new version; earlier versions stay readable
   (layer B; spec 4.2 "Corrected transcript").
3. Every entity extraction records the exact transcript version it read.
4. Schema changes reach both fresh and existing databases through Alembic.

### 1.2 In scope

- Alembic adoption: configuration, a baseline revision equal to today's
  schema, a baseline verification step, a startup revision check, and the
  retirement of `create_all()` from application startup.
- One schema migration for transcript versions and extraction provenance.
- Backend changes in `models/models.py`, `schemas/schemas.py`,
  `routes/upload.py`, `routes/ner.py`, `routes/review.py` (case detail
  only), `database.py`, `main.py`, and an additive change to the return
  value of `services/whisper_service.py`.
- Tests.

### 1.3 Out of scope

Frontend changes; the Item 12 working account (M3); the 73-field model,
field state, candidates and review records (M4, M5); authentication; ASR
engine replacement; NER logic or entity annotation changes; FIR template and
PDF changes; workflow guards such as blocking edits after approval (M2);
retention and deletion policy (ADR-FIR-011, open); staleness propagation to
field values, which do not exist yet (gap audit section 11).

---

## 2. Current Implementation

### 2.1 Models (`backend/models/models.py`)

| Model | Table | Relevant shape | Lines |
|---|---|---|---|
| `Case` | `cases` | `id`, `language`, `status`, timestamps. One-to-one relationships `transcript`, `entities`, `fir_draft`, each `uselist=False`, `cascade="all, delete-orphan"` | 38-96, relationships 76-93 |
| `Transcript` | `transcripts` | `id`, `case_id` (FK `cases.id`, `ondelete="CASCADE"`, **`unique=True`**), `text`, `audio_filename`, `duration_seconds` (a `String(50)`), `created_at`. No `updated_at`, no version, no author, no ASR metadata | 99-144; uniqueness at 112-118 |
| `Entity` | `entities` | `id`, `case_id` (unique), three JSON lists, `incident`, `raw_entities` JSON, `created_at`, `updated_at`. No reference to a transcript | 147-211 |
| `FIRDraft` | `fir_drafts` | Not changed by M1 | 214-276 |

Primary keys use `sqlalchemy.dialects.postgresql.UUID(as_uuid=True)`
(`models.py:17`). Timestamps use naive `datetime.utcnow`.

### 2.2 ASR return value, traced

1. `DeepgramService._build_params` sends `model=nova-2`, `smart_format`,
   `punctuate`, `diarize=false`, `utterances=true`, `mip_opt_out=true`, and
   either a fixed `language` or `detect_language=true`
   (`services/whisper_service.py:64-87`).
2. `_process_deepgram_response` returns a dict with `text`, `language`
   (reduced to `hi` or `en`), `confidence`, `duration`, `word_count`,
   `is_real`, `service` (`whisper_service.py:209-217`). The model name, the
   request parameters and the engine's own `detected_language` value
   (`whisper_service.py:235-236`) are **not** in the return value.
3. `upload_audio` keeps three of the seven keys: `text`, `language`,
   `duration` (`routes/upload.py:95-99`). `confidence`, `word_count`,
   `is_real` and `service` are dropped.
4. `Case` and `Transcript` are added and committed in one transaction
   (`upload.py:104-122`); on any exception the transaction is rolled back and
   the stored audio removed (`upload.py:135-143`).
5. The response carries `case_id`, `transcript`, `detected_language`,
   `audio_filename` (`upload.py:126-133`; `AudioUploadResponse`,
   `schemas.py:164-171`). No transcript ID is returned.
6. Downstream, the text is read back only through
   `db.query(Transcript).filter(Transcript.case_id == …).first()` at
   `upload.py:168`, `upload.py:200`, `ner.py:63` and `review.py:244`.
   `routes/fir.py`, `routes/pdf.py`, `fir_service.py` and `pdf_service.py`
   never read `Transcript`; the narrative reaches the draft through
   `Entity.incident`, which the extractor sets to its input text verbatim
   (`ner_service.py:267-275`).

### 2.3 Transcript update path

`PUT /api/upload/transcript/{case_id}` (`upload.py:176-210`) takes one form
field `text`, assigns `transcript.text = text` (`upload.py:206`) and commits.
There is no version, author, timestamp, status check or record of the
previous text. This is risk R-01 in the gap audit.

Because of this route, **an existing `transcripts` row cannot be proven to
hold the original ASR output**: any earlier call would have replaced the
text without trace. Section 11 handles this honestly rather than assuming.

### 2.4 Entity extraction path

`POST /api/ner/extract/{case_id}` (`ner.py:25-110`):

- Text source: `request.text` if supplied, otherwise the stored transcript
  (`ner.py:58-66`; `NERExtractionRequest.text`, `schemas.py:176-178`).
- `await ner_service.extract_entities(text, language)` (`ner.py:70-73`).
- The case's single `Entity` row is overwritten, or created
  (`ner.py:78-104`). Nothing records which text was processed.
- `raw_entities` holds per-entity `start`, `end`, `source`, `score`,
  `promoted` (`ner_service.py:299-384`): offsets into a text whose identity
  is not stored.
- `PUT /api/ner/entities/{case_id}` replaces lists without touching
  `raw_entities` (`ner.py:144-191`); `DELETE` removes the row
  (`ner.py:194-220`).

### 2.5 Frontend assumptions

| Use | Evidence | Depends on |
|---|---|---|
| Upload page stores `uploadResult.transcript` (a string) and calls `extractEntities(caseId)` with **no body** | `frontend/src/pages/Upload.jsx:115-132`; `frontend/src/api/api.js:102-104` | `AudioUploadResponse.transcript`; extraction with no body |
| Review page renders `transcript?.text` read-only | `frontend/src/pages/Review.jsx:335` | `CaseDetailResponse.transcript.text` |
| `updateTranscript(caseId, text)` sends form field `text` only | `api.js:87-93` | Exported; no page calls it |
| `getTranscript(caseId)` | `api.js:76-79` | Exported; no page was found calling it |

No frontend code reads `transcript.id`.

### 2.6 Existing tests relevant to M1

| Test | What it relies on |
|---|---|
| `tests/conftest.py:75-84` (`db` fixture) | Calls `init_db()`, that is `create_all()` |
| `tests/conftest.py:87-111` (`make_case`) | Constructs `Transcript(case_id=, text=, audio_filename=)` |
| `tests/test_case_deletion.py:59-90` | `Transcript` row count is 0 after deletion, 1 for the other case |
| `tests/test_case_deletion.py:165-190` | After upload, exactly `.one()` transcript with the uploaded filename; mocked ASR returns only `text`, `language`, `duration` |
| `tests/test_case_deletion.py:193` | Failed transcription leaves no case or audio |
| `tests/test_error_disclosure.py:120-143` | Monkeypatches `routes.upload.Transcript` to raise; expects rollback and cleanup |
| `tests/test_error_disclosure.py:145-158` | Extraction failure is generic |
| `tests/test_error_disclosure.py:269`, `:371-403`, `:405-423` | Enumerate routes, expected client errors and successful paths, including `GET /api/upload/transcript/not-a-uuid` and `POST /api/ner/extract/{id}` |
| `tests/test_error_disclosure.py:427-447` | Monkeypatches `main.init_db`; asserts the log line `Database initialisation failed: …` |
| `tests/test_startup_and_config.py:11-56` | Starts the app in a fresh interpreter against a **new, empty** SQLite file and expects `/health` to return 200 |
| `tests/test_privacy.py:224-240` | No route takes listed sensitive names (`text`, `transcript`, …) as URL parameters |
| `tests/test_privacy.py:269-278` | Extraction logs no complaint data |
| `tests/test_privacy.py:286` | Application code has no `print` statements |

No test exercises `PUT /api/upload/transcript/{id}` beyond invalid-ID
handling (gap audit, test coverage summary).

---

## 3. Current Database and Schema Initialization

### 3.1 Configuration and connection handling

- `Settings.DATABASE_URL` defaults to `sqlite:///./casesync.db`
  (`core/config.py:26`). It is overridden by the environment or by a `.env`
  file resolved **relative to the working directory** (`config.py:66-69`).
  The SQLite path is also relative to the working directory.
- `database.py:20-38` creates the engine at import time. SQLite gets
  `check_same_thread=False`; other URLs get `pool_size=10, max_overflow=20`.
  Both use `hide_parameters=True`.
- `SessionLocal` has `autocommit=False, autoflush=False` (`database.py:43-47`).
- Docker sets `DATABASE_URL=sqlite:////app/data/casesync.db` on a named
  volume (`backend/Dockerfile:38-40`; `docker-compose.yml:15,29`).
- Documentation offers PostgreSQL as an alternative (`DATABASE_SETUP.md`;
  `psycopg2-binary` in `requirements.txt`).

### 3.2 Every `create_all()` and `drop_all()` call

| Call | Location | Reached from |
|---|---|---|
| `Base.metadata.create_all(bind=engine)` | `database.py:82`, inside `init_db()` | `main.py:42` (application lifespan, every start); `tests/conftest.py:79` (`db` fixture); documented manual step `python -c "from database import init_db; init_db()"` (`README.md:187`) |
| `Base.metadata.drop_all(bind=engine)` | `database.py:91`, inside `drop_db()` | No caller found in `backend/` |

There is no other schema initialization. Alembic is not installed in
`backend/venv` and is not in `requirements.txt`; no `alembic.ini` or
migration directory exists.

### 3.3 Engine and SQLite-specific assumptions

| Point | Evidence | Consequence for M1 |
|---|---|---|
| Default and Docker engine is SQLite | `config.py:26`; compose | Migrations must work on SQLite first |
| Foreign keys are **not enforced** on SQLite | No `PRAGMA foreign_keys` and no connection event listener anywhere in `backend/` | `ON DELETE CASCADE` in the DDL does nothing on SQLite today; deletion works only through the ORM cascades at `models.py:76-93`. Enforcement is enabled in M1 after a violation check (APPROVED D-5; section 4.7) |
| UUIDs are stored as 32-character hex text on SQLite | `Uuid.bind_processor` in the installed SQLAlchemy 2.0.49 (`sqlalchemy/sql/sqltypes.py:3722-3734`); column type name `UUID` in the DDL below | Any migration that wrote UUIDs with raw SQL would have to match this format. The proposed migration writes no UUIDs (section 11) |
| Enums are stored as member **names** in `VARCHAR`, with no CHECK constraint | `language VARCHAR(7)`, `status VARCHAR(8)` in the DDL below | On PostgreSQL the same models create native enum types `languageenum` and `casestatusenum`. The baseline must reproduce both behaviours |
| SQLite cannot alter constraints in place | SQLite limitation | Alembic batch mode (table copy) is needed for some steps |
| SQLite DDL is not reliably transactional under the default Python driver behaviour | Known driver behaviour; **to be confirmed during implementation** | A failed migration may leave a partial schema. Recovery is by restoring the backup (section 4.5) |
| Journal mode `delete`, no WAL sidecar files | `PRAGMA journal_mode`; directory listing | A file copy taken while the application is stopped is a complete backup |
| SQLite library versions | 3.53.4 in the venv's Python 3.12.13. The container's version (`python:3.11-slim`) is **UNVERIFIED** | Batch mode does not depend on a recent SQLite version |

### 3.4 Existing database schema inspection (performed)

**File inspected:** `backend/casesync.db`, opened read-only
(`file:…?mode=ro`). Queries used: `sqlite_master`, `PRAGMA table_info`,
`foreign_key_list`, `index_list`, `journal_mode`, `user_version`,
`schema_version`. No application row was read. The file's size and
modification time were unchanged afterwards.

**Why this file:** it is the only database file in the repository tree, and
it sits at the path the code default, `.env.example:10` and `README.md:179`
all name when the backend is run from `backend/`.

**Status of this file:** revision 2 verified that it is the database the
local application resolves to (section 3.5). A Docker volume database, if
one exists, was not inspected.

**Result:** four tables, no `alembic_version` table, `user_version` 0.

```
cases       id UUID PK NOT NULL · language VARCHAR(7) NOT NULL · status VARCHAR(8) NOT NULL
            created_at DATETIME NOT NULL · updated_at DATETIME NOT NULL
            index ix_cases_id (id)

transcripts id UUID PK NOT NULL · case_id UUID NOT NULL · text TEXT NOT NULL
            audio_filename VARCHAR(255) · duration_seconds VARCHAR(50) · created_at DATETIME NOT NULL
            FK case_id -> cases(id) ON DELETE CASCADE
            index ix_transcripts_id (id) · UNIQUE index ix_transcripts_case_id (case_id)

entities    id UUID PK NOT NULL · case_id UUID NOT NULL · person_names JSON NOT NULL
            locations JSON NOT NULL · dates JSON NOT NULL · incident TEXT · raw_entities JSON
            created_at DATETIME NOT NULL · updated_at DATETIME NOT NULL
            FK case_id -> cases(id) ON DELETE CASCADE
            index ix_entities_id (id) · UNIQUE index ix_entities_case_id (case_id)

fir_drafts  id UUID PK NOT NULL · case_id UUID NOT NULL · content TEXT NOT NULL
            status VARCHAR(8) NOT NULL · officer_notes TEXT · reviewed_by VARCHAR(255)
            approved_by VARCHAR(255) · created_at DATETIME NOT NULL · updated_at DATETIME NOT NULL
            FK case_id -> cases(id) ON DELETE CASCADE
            index ix_fir_drafts_id (id) · UNIQUE index ix_fir_drafts_case_id (case_id)
```

No column defaults, no CHECK constraints, no triggers, no views, no extra
tables. **This matches `models.py` exactly** as SQLAlchemy would create it on
SQLite. Whether any table contains rows was deliberately not checked.

This finding describes one file on one day. It does not replace the
verification step in section 4.2, which must run against whichever database
is actually migrated, at the time it is migrated.

### 3.5 Effective database configuration (verified in revision 2)

**Method.** `backend/.env` was parsed by a script that printed only
sanitised facts (dialect, base name of the file, relative or absolute). The
process environment and the shell profile files were checked only for the
presence of a `DATABASE_URL` variable. Docker files were read. PostgreSQL
was checked with `pg_isready` and by the presence of its data directory;
nothing was started, stopped or connected to. No application row was read.

**How the application resolves its database.** pydantic-settings precedence:
process environment variable, then `.env` in the working directory
(`config.py:66-69`), then the code default (`config.py:26`).

**Result for the local (non-Docker) application.**

| Item | Finding |
|---|---|
| Dialect | SQLite |
| Database | File with base name `casesync.db`, relative path with no directory component; resolves to `backend/casesync.db` when the working directory is `backend/` |
| Configuration source | `backend/.env`, one active `DATABASE_URL` line. Its value is identical to the code default, so removing the line would not change the outcome |
| Location | Local file on this machine. Not Docker-hosted, not remote |
| Environment override | None found: `DATABASE_URL` is not set in the inspecting shell's environment or in the user's shell profile files. No IDE launch configuration exists in the repository. An override set only inside some other terminal session cannot be ruled out from here |
| Working directory | Every documented start path changes into `backend/` first (`README.md:156,192`; `start-casesync.bat:62`; `quick-start.bat:12`). Started from anywhere else, the application would find neither `.env` nor this file and would use a new `casesync.db` in that directory (the hazard in section 4) |
| Root `.env` | Absent |
| File metadata | 90112 bytes; last modified 2026-05-07. Consistent with no application write since that date. Informational only |

**Databases that exist but are not the configured one.**

| Installation | Finding | Configured for the local application? |
|---|---|---|
| I-1 `backend/casesync.db` (SQLite) | Exists; schema inspected (3.4) | **Yes. This is the runtime database** |
| I-2 Docker volume `backend_data` (SQLite at `/app/data/casesync.db`) | The compose file defines only `backend` and `frontend`; there is **no database service**. Inside the container `DATABASE_URL` is set by the image and by compose (`backend/Dockerfile:34`, `docker-compose.yml:15`) and therefore overrides any `.env`; `.env` is also excluded from the image (`backend/.dockerignore:9-10`). The Docker daemon was not running, so whether the volume exists or holds a database is **UNVERIFIED** (Q-2a) | Only when the application is run through Docker. A separate installation |
| I-3 Local PostgreSQL 16 (Homebrew) | Binaries installed; a data directory of major version 16 exists; the server was **not running** (`pg_isready`: no response). The `psycopg2` driver is installed and `DATABASE_SETUP.md` documents PostgreSQL. Whether the earlier `casesync` database still exists inside it, and whether it holds CaseSync tables, cannot be determined without starting and connecting to the server, which was not permitted. **UNVERIFIED** (Q-2b) | **No.** Nothing in the current configuration points at it |

`backend/.env.sample` also names SQLite with the same file name.

**Consequences.**

- M1 is implemented and migrated on SQLite first. I-1 is the database that
  must be preserved.
- I-2 and I-3 are separate installations. Neither is touched by migrating
  I-1. If either holds CaseSync data that must be kept, it gets its own
  independent run of the section 4.2 procedure (sections 4.8 and 4.9).
- PostgreSQL remains a documented option, so `0001_baseline` and `0002`
  stay dialect-neutral, but no PostgreSQL database is on the M1 critical
  path.

---

## 4. Alembic Adoption Strategy

The framework (Alembic), the preservation of existing databases and the
strict startup behaviour (D-2) are APPROVED. The layout, names and command
shapes below are proposed. Section 3.5 established that the runtime database
is a local SQLite file, so sections 4.1 to 4.7 are written for SQLite first;
4.8 and 4.9 cover the other installations.

**Layout.**

- `backend/alembic.ini`: script location and logging only. **No database
  URL in this file.**
- `backend/migrations/env.py` and `backend/migrations/versions/`. The
  directory must not be named `alembic`: the backend runs with `backend/` on
  the import path and uses top-level imports (`from database import …`), so
  a local `alembic/` directory would shadow the installed package.
- `env.py` takes the URL from `core.config.settings` (the same source as the
  application), sets `target_metadata = Base.metadata` after importing
  `models.models`, enables `render_as_batch` for SQLite and `compare_type`,
  and never logs the URL.
- `alembic` is added to `backend/requirements.txt` (runtime, because startup
  checks the revision and the container must be able to migrate). The
  minimum version must support SQLAlchemy 2.0 and the `check` command; the
  exact pin is chosen at implementation time.
- A small admin entry point (working name `backend/db_admin.py`) wraps the
  operations below so that verification cannot be skipped by accident.

**Revisions.**

| Revision | Content |
|---|---|
| `0001_baseline` | Creates exactly today's four-table schema. Written explicitly and then frozen; it does not import the models, so later model changes cannot alter it |
| `0002_transcript_versions` | The M1 change (sections 5 and 11) |

**Working-directory hazard.** Both `.env` and the default SQLite path
resolve relative to the working directory (section 3.1). Running a migration
command from the wrong directory would silently create and migrate a new,
empty `casesync.db` there while the real one stays untouched. The admin
entry point therefore (a) states the dialect and, for SQLite, the absolute
file path before doing anything, and (b) refuses to upgrade a SQLite file
that does not exist unless the fresh-install command is used.

### 4.1 Fresh Installations

1. `db_admin.py init-fresh` (which runs `alembic upgrade head`) on a
   database with **no tables**. `0001_baseline` creates the four tables;
   `0002` and later revisions follow. The result is recorded in
   `alembic_version`.
2. The command refuses if any table already exists.
3. Later releases: `alembic upgrade head` applies only the revisions not yet
   recorded.
4. The application then starts normally (section 4.6).

A fresh schema built this way must be identical to the model metadata. A
test asserts it (section 12, T-M3).

### 4.2 Existing Databases

An existing database has the tables but no `alembic_version`. The sequence
is fixed, and each step stops on failure:

1. **Identify.** Print dialect and location (for SQLite the absolute file
   path; for other dialects host class and database name, never the URL or
   credentials); the operator confirms it is the intended database.
2. **Classify.** Read schema metadata only:
   - `alembic_version` present → already managed; go to step 6.
   - No tables at all → this is a fresh install; use 4.1.
   - Otherwise → candidate for baselining; continue.
3. **Verify against the baseline** (4.3). Any difference stops the process
   (4.4).
   The same step then runs the **foreign-key integrity check** (4.7;
   APPROVED D-5). Any violation stops the process. Only the count is
   reported.
4. **Back up** (4.5), and verify the backup.
5. **Stamp**: `alembic stamp 0001_baseline`. This writes only the
   `alembic_version` table. It creates, alters and drops nothing else.
6. **Upgrade**: `alembic upgrade head`, which now runs `0002` against the
   existing data (section 11).
7. **Verify after**: the schema equals the model metadata (`alembic check`
   reports no difference), the migration's own row-count checks passed, the
   immutability trigger exists, and the foreign-key check still reports
   zero.

Each database installation (section 3.5: I-1, I-2, I-3) goes through this
sequence on its own. Passing on one says nothing about another.

Stamping is only ever offered by the tool after step 3 has passed in the
same invocation. The plan does not provide a bare "stamp" shortcut.

### 4.3 Initial Baseline

**How the baseline is authored.** `0001_baseline` is written to produce the
schema in section 3.4 on SQLite, and on PostgreSQL what `create_all()`
produces there (native `UUID` columns, enum types `languageenum` and
`casestatusenum` holding member names, column comments). It uses SQLAlchemy
types so one revision serves both dialects.

**How a database is verified against it.** The verification command:

1. Builds the baseline in a scratch database of the same dialect by running
   `0001_baseline` (for SQLite, an in-memory database; nothing is written to
   disk).
2. Reflects both the scratch database and the target database with the
   SQLAlchemy inspector.
3. Compares, and reports every difference in: table names; column names,
   declared types, nullability, defaults and primary keys; foreign keys
   (columns, target, `ON DELETE`); indexes (name, columns, uniqueness);
   unique and CHECK constraints; and, on SQLite, any trigger or view in
   `sqlite_master`.

It reads schema metadata only, never rows, and writes nothing to the target.

Comparing against a scratch build, not against a hand-kept description,
guarantees that "matches the baseline" means "matches what `0001` actually
creates".

**PostgreSQL.** The same comparison needs a scratch schema or database and
additionally compares enum types and their labels. A local PostgreSQL 16
installation exists but is not the configured database (section 3.5, I-3);
see 4.9.

### 4.4 Schema Drift

**At baselining.** If the target differs from the baseline in any way, the
tool prints the differences and exits without stamping. There is no
"stamp anyway" option. Expected categories and their handling:

| Difference | Handling |
|---|---|
| Missing table or column | Stop. A person decides whether a reviewed corrective migration is written, or the database is restored from a known state |
| Extra table, column, index, trigger | Stop. The extra object is either brought into the models and the baseline by an explicit, reviewed change, or removed by a person who has confirmed it is unused |
| Type, nullability, constraint or `ON DELETE` mismatch | Stop. Same as above |
| `alembic_version` holds an unknown revision | Stop. The database was migrated by code this checkout does not contain |

In every case the outcome is a reviewed, version-controlled change or an
explicit human decision; nothing is adjusted automatically.

**After adoption.** Three guards, none of which changes a database:

1. **Startup revision check** (4.6): the application refuses to start
   unless `alembic_version` equals the code's head revision.
2. **Model-versus-migration test** (T-M3): a database built by migrations
   must show no difference from `Base.metadata`. This catches a model edit
   made without a migration.
3. **`alembic check` in the upgrade procedure** (4.2 step 7).

The revision check proves which migrations ran, not that nobody altered the
schema by hand afterwards. Guard 3 covers that at upgrade time. Running a
full schema comparison at every start is possible but is not proposed for
M1.

### 4.5 Backup and Recovery

Required before any future migration is executed against a database that
may hold data. Not performed for this plan.

**SQLite.**

1. Stop the application (and the container, if used) so nothing writes.
2. Copy the database file to a location outside the repository working tree
   (or use SQLite's online backup command). A backup contains the same
   sensitive data as the original and needs the same protection; `*.db` is
   already ignored by Git (`.gitignore:51`) and by the image build
   (`backend/.dockerignore`), but a differently named copy inside the
   repository would not be.
3. Record the backup's size and SHA-256, and run an integrity check on the
   **copy**.
4. Keep the backup until the migrated application has been checked by a
   person. This plan sets no deletion time for backups.

**PostgreSQL.** A logical dump (`pg_dump`) taken with the application
stopped, restored once into a scratch database to prove it is usable.

**Recovery.**

- Primary method on SQLite: stop the application, set the migrated file
  aside (do not delete it), put the backup copy in its place, start the
  previous application version. `alembic_version` is inside the file, so the
  restored database is self-consistent.
- A failed migration on SQLite may leave a partially changed schema
  (section 3.3). The response is restoration, not repair by hand.
- `0002` gets a `downgrade()` that works only when it loses nothing: it
  refuses (raises) if any case has more than one transcript version or if
  any provenance column is populated. Otherwise the answer is the backup.
- Uploaded audio and PDFs are files outside the database and are not
  touched by any migration in M1, so they need no restore step.

### 4.6 create_all() Transition

**Finding.** `create_all()` creates missing tables and never alters existing
ones (gap audit 2.4 finding 4, R-15). Left in startup beside Alembic it
would be actively harmful: on an un-migrated database it would create any
*new* table from the models while leaving altered tables in their old
shape, producing a hybrid schema that no revision describes and that
`alembic_version` says nothing about. That is the silent masking of drift
the owner has ruled out.

**Proposal.**

| Location | Change |
|---|---|
| `main.py:39-53` (lifespan) | Replace `init_db()` with a read-only `check_schema_revision()`: compare the database's `alembic_version` with the code's head. On mismatch or absence, fail startup with a fixed message naming the admin command to run. Keep the existing safe-logging pattern (exception type and location only, `main.py:43-52`) |
| `database.py:73-83` (`init_db`) | Remove from the application. No development-only flag is proposed: a flag that re-enables `create_all()` is a standing way to bypass migrations |
| `tests/conftest.py:75-84` | Build the test database by running migrations to head, once per session, on the temporary SQLite file. Tests then run on the same schema production gets |
| `database.py:86-92` (`drop_db`) | No caller exists. Leave as is in M1, or remove under a separate approval; it is unrelated to versioning |
| `README.md:187`, `DATABASE_SETUP.md:16`, `setup-casesync.bat`, Docker start-up | Replace "tables are created automatically" with the explicit fresh-install command |

**Application start never migrates and never creates tables.** A fresh
install therefore needs one explicit command before first start. That is a
change for the batch-script and container workflows, which today rely on
automatic creation. The alternative (auto-initialise only when the database
has no tables at all) was considered and rejected by the owner: the strict
behaviour is APPROVED (D-2). The explicit command goes into the setup script
and the documented container procedure (4.8).

**Tests affected by this transition** are listed in section 12.3
(`test_startup_and_config.py:11`, `test_error_disclosure.py:427`).

### 4.7 SQLite foreign-key enforcement (APPROVED D-5)

**Existing.** Enforcement is off on every connection (section 3.3). The
schema already declares three foreign keys with `ON DELETE CASCADE`
(section 3.4); they have never been checked.

**Order (approved): check first, enforce afterwards.**

1. **Non-disclosing integrity check.** Part of the verification command
   (4.2 step 3), run again before the M1 upgrade (step 8 of section 13)
   and after it (4.2 step 7). It runs SQLite's `PRAGMA foreign_key_check`,
   which works whether or not enforcement is on and changes nothing.
   - The tool consumes the result internally and prints **only**: whether
     violations exist, the total count, and the count per child table and
     per foreign-key constraint. Table and constraint names are schema, not
     records.
   - It never prints, logs or writes row identifiers, key values, case IDs
     or any column content.
2. **If the count is not zero: stop.** No stamp, no upgrade, no enforcement.
   The tool repairs nothing and deletes nothing. The owner decides what
   happens next, and any correction is a separate, explicitly approved
   action.
3. **If the count is zero: enable enforcement** in the application, as part
   of step 4 of section 13.

**Proposed mechanism.**

- A connection event listener in `database.py` issues
  `PRAGMA foreign_keys=ON` on every new SQLite connection. It does nothing
  on other dialects.
- The startup check (4.6) additionally confirms that a connection reports
  enforcement on, and fails startup otherwise. A test covers it (T-F1).

**Effect on existing behaviour.** Enforcement applies to all foreign keys,
old and new. The three existing `ON DELETE CASCADE` clauses become active.
Case deletion already removes child rows through the ORM cascades
(`models.py:76-93`), so its outcome is the same; `tests/test_case_deletion.py`
must pass unmodified with enforcement on. Inserting a child row for a
missing case, which SQLite accepts today, will be refused, as PostgreSQL
already does.

**Migrations run with enforcement off.** This is required, not optional:

- Alembic's SQLite batch mode rebuilds a table by copy, drop and rename.
  With enforcement on, dropping a table performs an implicit delete, which
  would fire `ON DELETE` actions or fail on referencing rows.
- SQLite ignores a change to `PRAGMA foreign_keys` inside a transaction, so
  the migration environment sets it off on the connection **before** the
  migration transaction begins.
- Because of this, the check in point 1 is repeated after every migration
  (4.2 step 7), and `0002` ends with its own check. A non-zero result fails
  the migration.

The migration environment and the application therefore use different
connection settings on purpose. This is to be confirmed against Alembic's
documented batch-mode guidance during step 1 (15.4).

**PostgreSQL.** Foreign keys are always enforced; there is nothing to
enable. The equivalent pre-check there is unnecessary, because violations
cannot exist.

### 4.8 Docker installation (I-2)

Existing: the container starts `uvicorn` directly (`backend/Dockerfile:47`)
and today relies on `create_all()` for a new volume. The database is a
SQLite file on the named volume `backend_data`.

Proposed:

- The image contains the migrations and the admin entry point. Container
  start still only checks the revision (D-2).
- Fresh volume: one documented one-off command (a `docker compose run --rm`
  of the fresh-install command against the same volume) before the first
  `up`.
- Existing volume: the full 4.2 sequence, run as one-off commands in a
  container that mounts the volume, with the service stopped. The backup
  is a copy of the database file taken out of the volume to a protected
  location on the host.
- No automatic migration in the container entry point.

Whether an existing volume with data exists is Q-2a. If none exists, only
the fresh-volume path applies and nothing needs preserving.

### 4.9 PostgreSQL installation (I-3)

The local PostgreSQL 16 installation is not configured and was not running
(section 3.5). M1 does not start, connect to, migrate or modify it.

How the baseline strategy applies to a PostgreSQL database, if the owner
confirms one must be preserved (Q-2b) or one is adopted later:

- **Same revisions.** `0001_baseline` and `0002` are dialect-neutral. On
  PostgreSQL the baseline creates what `create_all()` created there: native
  `UUID` columns, the enum types `languageenum` and `casestatusenum`
  holding member names, and the foreign keys with `ON DELETE CASCADE`.
- **Same sequence** (4.2), run independently against that database:
  identify, classify, verify against a scratch build of `0001` in a
  separate scratch database or schema, back up with `pg_dump` and prove the
  dump restores, stamp, upgrade, verify.
- **Differences from SQLite.** The comparison also covers enum types and
  labels. DDL is transactional, so a failed migration rolls back completely.
  No batch mode. Foreign keys are already enforced, so 4.7 reduces to
  nothing. The immutability trigger is a trigger function plus a trigger.
- **A PostgreSQL database created by an older version of the models** may
  differ from the current baseline. Verification would report that and
  stop; it is then handled under 4.4, never stamped as is.
- **Testing.** T-M14 becomes mandatory before any real PostgreSQL database
  is migrated. It needs a disposable PostgreSQL test database, which the
  current suite does not have.

Until Q-2b is answered, the installation is left exactly as it is.

---

## 5. Proposed Transcript Data Model

### 5.1 Choice: extend `transcripts`; each row becomes one immutable version

**APPROVED (D-1): shape A.** The comparison is kept as the record of why.

| | A. Extend `transcripts` (approved) | B. Keep `transcripts` as a per-case header, add `transcript_versions` |
|---|---|---|
| New tables | None | One |
| Existing rows | Stay in place and become version 1 | Text must be copied to the new table, then `transcripts.text` dropped; until it is dropped a stale duplicate of the text exists |
| UUIDs written by the migration | None | One per existing row, in the dialect's storage format (section 3.3) |
| Matches spec 5.1 ("Transcript … 1..n versions") | Directly | With an extra entity the specification does not name |
| Cost | `Case.transcript` becomes a collection; every `.first()` lookup must ask for the head explicitly | Existing one-to-one lookups keep working, but for the header only |

Shape A is smaller and moves no data. A per-case header would only earn
its place if a case could have several recordings; today there is exactly
one, linked by the file name `<case_id><ext>` (`case_files.py:48-50`), and
no recording table exists.

### 5.2 `transcripts` after M1

One row is one transcript version. Rows are insert-only.

| Column | Type | Null | New? | Meaning |
|---|---|---|---|---|
| `id` | UUID | no | existing | **Stable identity of the version.** Never reused |
| `case_id` | UUID FK `cases.id` | no | existing; unique index replaced by a plain index | Owning case |
| `version_number` | Integer | no | new | 1, 2, 3 … within a case. Defines ordering |
| `parent_version_id` | UUID FK `transcripts.id` | yes | new | The exact version this one was made from. **Mandatory for every `HUMAN_CORRECTION`** (APPROVED D-3; enforced by constraint). NULL only for version 1 |
| `origin` | String, constrained | no | new | `ASR_ORIGINAL` (written only by upload), `HUMAN_CORRECTION` (written only by the correction route) or `LEGACY_UNVERSIONED` (written only by the migration; section 11) |
| `text` | Text | no | existing | The text of this version |
| `audio_filename` | String(255) | yes | existing | Uploaded file name. Set on version 1; NULL on corrections |
| `duration_seconds` | String(50) | yes | existing, type unchanged | Set on version 1; NULL on corrections |
| `asr_metadata` | JSON | yes | new | Allowlisted engine metadata for `ASR_ORIGINAL` rows (5.4). Always NULL on `HUMAN_CORRECTION` and `LEGACY_UNVERSIONED` rows |
| `author_label` | String(255) | yes | new | Free text typed by whoever made the correction. Not an identity |
| `identity_assurance` | String, constrained | yes | new | `UNAUTHENTICATED` for every human correction in M1; NULL for non-human rows. The term is the specification's (4.7) |
| `correction_reason` | Text | yes | new | Optional reason for a correction |
| `created_at` | DateTime | no | existing | Creation time, naive UTC as elsewhere in the models |

Constraints (all explicitly named):

| Constraint | Purpose |
|---|---|
| `UNIQUE (case_id, version_number)` | One row per version number; the database-level guard against concurrent corrections (section 10) |
| `CHECK (version_number >= 1)` | |
| `CHECK (origin IN ('ASR_ORIGINAL', 'HUMAN_CORRECTION', 'LEGACY_UNVERSIONED'))` | Closed set of origins |
| `CHECK (origin <> 'HUMAN_CORRECTION' OR parent_version_id IS NOT NULL)` | D-3, stated directly: a correction without a parent cannot be stored. (Also implied by the next two constraints; kept explicit so the rule survives any later change to them) |
| `CHECK ((version_number = 1) = (parent_version_id IS NULL))` | Only version 1 has no parent |
| `CHECK ((origin = 'HUMAN_CORRECTION') = (version_number > 1))` | Version 1 is never a human correction; later versions always are |
| `CHECK ((origin = 'HUMAN_CORRECTION') = (identity_assurance IS NOT NULL))` | Attribution fields belong to human rows only |
| `CHECK (asr_metadata IS NULL OR origin = 'ASR_ORIGINAL')` | Engine metadata only on the engine's output. A legacy row can never carry ASR metadata (D-8) |

`origin` and `identity_assurance` are plain strings with CHECK constraints,
not native PostgreSQL enum types, so that a later value (for example
`AUTHENTICATED_OFFICER`) is an ordinary constraint change.

Not expressible as a simple CHECK and therefore enforced in the service and
tested: the parent belongs to the same case, and the parent's number is
`version_number - 1`.

### 5.3 The twelve points

1. **Original identity and immutability.** The row with `version_number = 1`
   and `origin = 'ASR_ORIGINAL'`. Immutability: section 6.
2. **Corrected version identity.** Its own row and `id`.
3. **Numbering and ordering.** `version_number`, dense per case, assigned as
   head + 1 at insert. Ordering is by number, never by timestamp. The
   **current version** is the highest number; no pointer column is stored.
4. **Case, recording, transcript.** `case_id` links to the case. The
   recording is the case's single audio file, located by name
   (`case_files.py:48-50`); `audio_filename` and `duration_seconds` on
   version 1 are the only recording attributes held. M1 adds no recording
   table. A content hash of the audio was considered and left out (Q-4).
5. **Between versions.** `parent_version_id`, mandatory for corrections
   (D-3). M1 history is linear: the parent named by the request must be the
   current head (section 10), so no branches arise. Returning to earlier wording is done by submitting it as
   a new version.
6. **Actor attribution.** `author_label` (optional typed text) and
   `identity_assurance = 'UNAUTHENTICATED'`. No user table, no session, no
   claim of identity (ADR-FIR-005). An omitted label is stored as NULL, not
   as an invented name.
7. **Timestamps.** `created_at` per version. No `updated_at`, because rows
   are never updated.
8. **ASR metadata.** Section 5.4.
9. **Extraction provenance.** Section 5.5 and section 8.
10. **Foreign keys and deletion.** Section 5.6.
11. **Concurrency.** Section 10.
12. **API evolution.** Section 9.

### 5.4 `asr_metadata` (APPROVED D-6)

A single JSON object written once with version 1 of an `ASR_ORIGINAL`
transcript and never afterwards.

**Existing.** The service returns `text`, `language`, `confidence`,
`duration`, `word_count`, `is_real`, `service` (`whisper_service.py:209-217`).
The upload route keeps only text, language and duration
(`upload.py:95-99`). The model name and request options exist only inside
`_build_params` (`whisper_service.py:64-87`); the engine's own language
report is read and then reduced to `hi`/`en` (`:233-242`).

**Allowlist (proposed detail of D-6).** Only these keys can be stored.
Anything else is dropped, never stored "just in case".

| Stored key | Meaning | Source | Type and limit |
|---|---|---|---|
| `engine` | ASR engine name | Return value `service` (`:216`) | String, max 50 |
| `model` | Engine model | `_build_params` `model` (`:67`); needs an additive return key | String, max 100 |
| `requested_language` | Language the caller asked for; JSON null when auto-detection was requested | `language` argument of `transcribe` (`:90`); additive return key | String max 20, or null |
| `reported_language` | The engine's own language report, before the application reduces it | Engine metadata `detected_language` (`:235-236`); additive return key. Omitted when the engine reports none | String, max 20 |
| `confidence` | Engine confidence | Return value (`:212`) | Number |
| `duration_seconds` | Audio duration | Return value `duration` (`:213`) | Number |
| `word_count` | Words in the engine output | Return value (`:214`) | Integer |
| `request_options` | Sanitised request options: an object restricted to the option allowlist below | `_build_params` (`:66-85`); additive return key | Object; values boolean or string max 20 |

Option allowlist inside `request_options`: `smart_format`, `punctuate`,
`diarize`, `utterances`, `language`, `detect_language`, `mip_opt_out`. A new
request option is not stored until it is added to this list by a reviewed
change.

**Never stored**, whatever the service returns: the API key, the
`Authorization` header or any header, the API URL, the transcript text,
word-level or utterance-level output, the raw engine response, engine
request identifiers, file paths, and any key not on the allowlist.

**Mechanism (proposed).** One function builds the object by copying
allowlisted keys from the service result and checking type and length; it
does not filter a larger object by removing known-bad keys. The service's
additive keys are built from the same option names, never from the headers
dictionary. A value of the wrong type is dropped, not coerced.

**Rules.**

- A key is stored when the service supplies it and omitted when it does
  not. Existing tests mock the service with three keys only; upload must
  still succeed.
- The language the application derived (`hi`/`en`, including the script
  fallback at `:246-253`) is not duplicated here; it stays in
  `cases.language` (`upload.py:102`).
- `asr_metadata` is written only on `ASR_ORIGINAL` rows (constraint, 5.2).
  It is never reconstructed for legacy rows (D-8).
- The additive service keys (`model`, `requested_language`,
  `reported_language`, `request_options`) change no existing key of the
  return value.

### 5.5 `entities` after M1

| Column | Type | Null | Meaning |
|---|---|---|---|
| `source_transcript_id` | UUID FK `transcripts.id` | yes | The exact version the last extraction read. NULL means provenance is unknown (pre-M1 rows) |
| `extracted_at` | DateTime | yes | When that extraction ran. `updated_at` cannot serve, because human edits also change it |

Two columns on the existing row are the smallest model that satisfies
objective C, because the existing behaviour keeps one overwritten `Entity`
row per case (`ner.py:78-104`). A separate append-only extraction-run table
is the candidate model of M5 (gap audit 6.2 "Extracted candidate") and is
not introduced here. Extractor identity and version are likewise left to
M5; `raw_entities` already records a per-entity `source`.

### 5.6 Foreign keys, deletion and ORM mapping

- `Case.transcript` (`uselist=False`, `models.py:76-81`) becomes
  `Case.transcripts`, ordered by `version_number`, keeping
  `cascade="all, delete-orphan"`. Case deletion therefore still removes
  every version through the path `delete_case_and_files` uses today
  (`case_files.py:204-206`). No retention rule is added or changed
  (ADR-FIR-011 stays open).
- `transcripts.parent_version_id` and `entities.source_transcript_id` are
  plain foreign keys with no `ON DELETE` action (proposed). D-4 rules out
  new deletion restrictions in M1, and none is added: no delete trigger is
  created, and every deletion path the application has today (case deletion
  through the route and through `delete_case_and_files`) behaves as before
  and removes all versions with the case. The application has no path that
  deletes a single transcript version. The one thing these keys refuse is a
  direct, out-of-application delete of an individual version that another
  row still references, which would otherwise leave a dangling reference.
  This reading of D-4 is flagged for confirmation as Q-6.
- Both get ORM relationships (`Transcript.parent` with `remote_side`,
  `Entity.source_transcript`) so the unit of work deletes entities before
  transcripts and children before parents. This ordering matters as soon as
  foreign keys are enforced (PostgreSQL always; SQLite from M1, D-5)
  and is tested (T-V9). If ordering proves fragile, declaring the two new
  foreign keys deferrable is the fallback.
- A helper, working name `get_current_transcript(db, case_id)`, returns the
  highest-numbered version. The four existing `.first()` lookups
  (`upload.py:168`, `upload.py:200`, `ner.py:63`, `review.py:244`) must all
  use it: an unordered `.first()` on a multi-version case would return an
  arbitrary version without error.

---

## 6. Original Transcript Immutability

**Existing.** `update_transcript` overwrites the only copy
(`upload.py:206`).

**Proposed.** The rule is broader and simpler than "protect version 1":
**no `transcripts` row is ever updated.** It is enforced in layers.

| Layer | Mechanism | Stops |
|---|---|---|
| 1. Routes | No route assigns to a `Transcript` attribute after insert. `PUT /transcript` inserts a new row | The current defect |
| 2. ORM guard | A mapper-level `before_update` listener on `Transcript` that raises. Any flush containing a modified `Transcript` fails and the transaction rolls back | A future code path that mutates a loaded version |
| 3. Database trigger (APPROVED D-4) | `BEFORE UPDATE ON transcripts` raising an error (dialect-specific DDL for SQLite and PostgreSQL). Created as the **last** step of `0002`, after every backfill and table transformation (section 11.1). Update only: **no delete trigger** | Bulk `UPDATE` statements and raw SQL, which bypass the ORM guard |
| 4. Tests | Section 12, T-I1 to T-I4, including a sweep of every write route | Regressions |

Rules that follow from layer 3 (proposed):

- **Ordering.** The migration's own backfill is an `UPDATE` of existing
  rows, so the trigger cannot exist before it. It is created only after the
  backfill, the SQLite table rebuild and the post-checks have succeeded.
- **Later migrations.** Triggers are invisible to Alembic's comparison, and
  a SQLite batch rebuild of `transcripts` drops the trigger with the old
  table. Any future revision that must transform `transcripts` drops the
  trigger explicitly at its start and recreates it as its last step. The
  post-migration verification (4.2 step 7) and T-M13 fail if it is missing.
- **Downgrade** of `0002` drops the trigger first.
- **Deletion.** D-4 adds no deletion restriction. The trigger does not fire
  on `DELETE`; case deletion removes all versions as today (section 5.6).

What immutability does not claim: for rows that existed before M1, the
system preserves the text **as found at migration**. It cannot show that
this text is the engine's original output (section 2.3), and labels those
rows accordingly (section 11).

---

## 7. Corrected Transcript Versioning

**Approved rules.** A correction must name its exact parent version (D-3).
An identical correction creates no version, compared on the actual stored
text without destructive normalisation (D-7).

**Proposed behaviour of a correction**, in this order:

1. Resolve the case and its current head. No head → 404 as today.
2. The request must name the parent version (`base_version`, the version
   number the person was correcting). Missing → 422. Nothing is defaulted:
   the server never guesses a parent.
3. The named parent must be the current head. Otherwise → 409 (section 10).
4. The submitted text must not be blank (blank means empty or whitespace
   only). Blank → 422. This test only decides acceptance; it does not alter
   the text. (Today an empty text would pass the route and then fail
   response validation, since `TranscriptBase.text` has `min_length=1`,
   `schemas.py:61`.)
5. **Identity test (D-7).** The submitted text is compared with the parent's
   stored `text` by exact string equality: the same sequence of Unicode code
   points. No trimming, no case folding, no Unicode normalisation, no
   whitespace or line-ending conversion, on either side. If equal, no row
   is written and the existing head is returned with status 200; its
   `version_number` equals the `base_version` sent, which is how a client
   sees that nothing was created.
6. Otherwise insert a row: `version_number = head + 1`,
   `parent_version_id = head.id`, `origin = 'HUMAN_CORRECTION'`,
   `identity_assurance = 'UNAUTHENTICATED'`, `author_label` and
   `correction_reason` as supplied or NULL, `audio_filename`,
   `duration_seconds` and `asr_metadata` NULL.
7. Commit. A uniqueness violation becomes 409.

**The text is stored exactly as submitted.** Because the route does not
trim or normalise what it stores (as today, `upload.py:206`), "stored text"
and "submitted text" are compared like for like, and a correction that
differs only in whitespace, case or Unicode form is a different text and
does create a version. Treating such texts as equal would silently discard
a change the person made.

**Distinctions kept.**

- Original versus correction: `origin` and `version_number`. Version 1 is
  never `HUMAN_CORRECTION` (constraint).
- Human correction versus authenticated verification: every human row says
  `UNAUTHENTICATED`. Nothing in M1 can write another value. API wording uses
  "author label", never "officer".
- A correction changes the transcript only. It does not re-run extraction,
  change entities, alter the draft or change case status. The existing
  entity row keeps pointing at the version it was extracted from, which is
  now visibly not the current one (section 8).

**Not changed in M1.** Corrections remain possible at any case status,
including APPROVED, as today (R-14). Because nothing is destroyed any more,
the integrity risk is gone; whether to block is a workflow question for M2
(Q-5).

---

## 8. Extraction Provenance

**Existing.** No record of the text processed; request-supplied text can be
used and is stored nowhere (`ner.py:58-66`).

**Proposed.**

1. Extraction always runs on a **stored version**: the head by default, or
   a version named in the request (`transcript_version`, an integer).
   Unknown version → 404.
2. The version row is loaded and its `id` and `text` captured **before**
   `await ner_service.extract_entities(…)`. The `id` written afterwards is
   that captured value, never "the head at write time". A correction that
   lands during extraction therefore cannot attach the result to the newer
   version.
3. `source_transcript_id` and `extracted_at` are written in the same commit
   as the entity lists, on the same row, so they cannot disagree.
4. A request that supplies `text` is rejected with a 400 that explains that
   extraction runs on stored versions only (gap audit M1 scope: "no longer
   accepts unstored text"). It is not silently ignored, and it is not
   silently turned into a correction. The frontend sends no body
   (`api.js:102-104`), so it is unaffected.
5. Responses expose the provenance and whether it is current:
   `source_transcript_id`, `source_transcript_version`, `extracted_at`, and
   `source_is_current` (computed: is that version the head). After a
   correction, the existing entities report `source_is_current = false`
   until extraction is run again. Nothing re-associates them automatically.
6. Extraction against an older version is allowed. It overwrites the single
   entity row, as extraction does today, and names the older version.
7. `PUT /api/ner/entities/{id}` (human list edits) leaves the provenance
   columns untouched. The existing divergence between edited lists and
   `raw_entities` (R-06) is not addressed in M1.

`ner_service.extract_entities` and all extraction logic are unchanged. The
FIR draft and PDF gain no version reference in M1; that belongs to document
versions (specification 5.1 "FIR document").

---

## 9. API Changes

All changes are additive except the two marked **BREAKING**.

| Route | Today | Proposed | Compatibility |
|---|---|---|---|
| `POST /api/upload/audio` | Creates case and transcript; returns `case_id`, `transcript`, `detected_language`, `audio_filename` | Creates version 1 with `origin = ASR_ORIGINAL` and `asr_metadata`. Response adds `transcript_id` and `transcript_version` (always 1) | Existing keys unchanged |
| `GET /api/upload/transcript/{case_id}` | Returns the single row | Returns the **current** version. Optional query `version=<n>` returns a specific one. `audio_filename` and `duration_seconds` are always filled from version 1 so the values do not disappear after a correction. Adds `version_number`, `origin`, `parent_version_id`, `author_label`, `identity_assurance`, `correction_reason`, `asr_metadata`, `is_current` | Same keys present. `id` is now the version's ID and differs after a correction; no frontend code reads it |
| `GET /api/upload/transcript/{case_id}/versions` | — | New. All versions in ascending order, same shape | New |
| `PUT /api/upload/transcript/{case_id}` | Overwrites `text` | Creates a version. Form fields: `text` and `base_version` (both required, D-3); `author_label`, `reason` (optional). Returns the new version, or the unchanged head when the text is identical (D-7), status 200 | **BREAKING**: a `text`-only call now gets 422. The only in-repository caller is the unused helper `updateTranscript` (`api.js:87-93`); no page calls it (2.5). Other new outcomes: 409 on a stale parent or concurrent correction; 422 on blank text |
| `POST /api/ner/extract/{case_id}` | Optional body `{text}` | Optional body `{transcript_version}`. Records provenance | **BREAKING** for callers that send `text`: now 400. No caller in the repository does |
| `GET`/`PUT /api/ner/entities/{case_id}` | `EntityResponse` | Adds the four provenance fields of section 8 | Additive |
| `GET /api/review/case/{case_id}` | `transcript` is the single row | `transcript` is the current version, extended as above; `entities` extended as above | `transcript.text` still present (`Review.jsx:335`) |
| `DELETE /api/upload/audio/{id}`, `DELETE /api/review/case/{id}` | Cascade delete | Unchanged; all versions go with the case | Unchanged |
| `/api/fir/*`, `/api/pdf/*`, `/api/review/status`, `/api/review/edit` | — | Not touched | Unchanged |

Schema classes affected: `TranscriptResponse`, `AudioUploadResponse`,
`EntityResponse`, `NERExtractionRequest`, `CaseDetailResponse`
(`schemas.py:71-79, 103-111, 164-171, 176-178, 238-243`), plus one new list
response. The transcript response can no longer be produced by returning
the ORM row directly (`upload.py:173`, `:210`), because `audio_filename`,
`duration_seconds` and `is_current` are assembled.

Privacy conventions carry over: transcript text, author label and reason
travel in request bodies only; the version number in a query string is not
sensitive.

**Frontend.** No frontend change is needed for the pages to keep working,
and none is planned in M1. The frontend will not show versions or
provenance until later work. One consequence of D-3: the unused helper
`updateTranscript` in `api.js` sends `text` only and would receive 422 if
something started calling it. It is left untouched in M1 (frontend changes
are out of scope) and must be updated to send `base_version` when a
correction screen is built.

---

## 10. Transaction and Concurrency Behaviour

**Upload.** Unchanged in structure: case and version 1 in one transaction;
rollback and audio removal on failure (`upload.py:135-143`).

**Correction.** One insert, one commit.

- *Parent is mandatory (APPROVED D-3).* Every correction request carries
  `base_version`, the version number the person was looking at. A request
  without it is refused with 422 and nothing is written. The server never
  substitutes the current head for a missing value.
- *Stale-version protection.* If `base_version` is not the current head,
  the request fails with 409 and the response names the current head number
  (no text). Nothing is written. A parent that is known and current is thus
  recorded on every correction.
- *Concurrent corrections.* Two requests that both read head `n` both try
  to insert `n + 1`. `UNIQUE (case_id, version_number)` lets exactly one
  commit; the other gets an integrity error, is rolled back and returns
  409. This holds on SQLite and PostgreSQL and does not depend on
  application-level locking. (In a single-process deployment the route's
  read and write are not separated by an `await`, so interleaving is
  unlikely; the constraint is what makes it impossible.)

**Extraction.** There is an `await` between reading the transcript and
writing the entity row (`ner.py:70-73`), so a correction can complete in
between. This is harmless by construction (section 8, point 2): the result
is attached to the version that was read. Two simultaneous first
extractions for one case already collide on the unique `entities.case_id`
today; M1 maps that integrity error to 409 instead of the generic 500.

**Rollback.** Every write path rolls back on any exception before
responding, and reports through the existing `internal_error` helper, so no
exception text reaches the client. A failed correction leaves the head and
the version count unchanged; a failed extraction leaves the previous entity
row, including its provenance, unchanged.

---

## 11. Existing Data Compatibility

### 11.1 What `0002_transcript_versions` does

Order matters (D-4): every data change and table transformation comes
before the trigger. On SQLite the migration runs with foreign-key
enforcement off (section 4.7).

1. Pre-check: count `transcripts` and `entities` rows (counts only; used for
   the post-check).
2. Add the new `transcripts` columns as nullable.
3. **Backfill.** Set, on every existing row, `version_number = 1` and
   `origin = 'LEGACY_UNVERSIONED'`. These are constants; the migration
   reads no text and writes no UUID. `parent_version_id`, `asr_metadata`,
   `author_label`, `identity_assurance` and `correction_reason` stay NULL.
4. **Transform `transcripts`.** Make `version_number` and `origin`
   non-nullable; replace the unique index on `case_id` with a plain index;
   add the unique constraint, the CHECK constraints and the
   `parent_version_id` foreign key. On SQLite this is a batch (table copy)
   operation.
5. Add `source_transcript_id` and `extracted_at` to `entities`, both NULL
   for existing rows, with the foreign key (batch operation on SQLite).
6. **Post-check.** Row counts equal those of step 1; no row lacks a version
   number or origin; every pre-existing row is `LEGACY_UNVERSIONED` and
   none is `ASR_ORIGINAL`; every case has at most one transcript row; the
   foreign-key check reports zero violations (count only). Any failure
   raises, and the migration stops.
7. **Create the immutability trigger. Last step**, after all of the above
   has succeeded (APPROVED D-4). Nothing in the migration modifies
   `transcripts` after this point.

Nothing is deleted and no text is modified.

### 11.2 How existing data is represented afterwards

| Existing data | After M1 | Why |
|---|---|---|
| A case's transcript row | Version 1 of that case, same `id`, same text, same `audio_filename`, `duration_seconds`, `created_at` | Kept in place |
| Its origin | `LEGACY_UNVERSIONED`, not `ASR_ORIGINAL` | The old route could have overwritten the text without trace (section 2.3). Labelling it as the engine's original would assert something the data cannot support |
| Its ASR metadata | `asr_metadata` NULL | Never stored. Not reconstructed |
| Its author | NULL, `identity_assurance` NULL | Unknown |
| Existing entity rows | Unchanged, with `source_transcript_id` NULL and `extracted_at` NULL; API reports provenance as unknown | The text they were extracted from is not known: it may have been request-supplied or since overwritten. Pointing them at version 1 would invent provenance |
| FIR drafts, case status, files | Untouched | Out of scope |

**Guarantees for D-8** (legacy rows are never attributed to ASR):

- The migration writes `LEGACY_UNVERSIONED` to every pre-existing row and
  `ASR_ORIGINAL` to none; the post-check asserts it.
- `ASR_ORIGINAL` is written by exactly one code path, the upload route, at
  the moment the engine returns.
- No route, migration or later process changes `origin`. After `0002` the
  trigger makes that impossible below the application as well.
- A legacy row cannot hold `asr_metadata` (constraint, 5.2), and none is
  inferred from `cases.language`, `duration_seconds` or anything else.
- API responses return `origin` as stored. Documentation and field
  descriptions call such a row "legacy, origin unknown", never "original".
- A correction of a legacy row creates version 2 with the legacy row as
  parent; the legacy label stays on version 1.

From then on, the legacy version 1 is as immutable as any other, and a
correction to it creates version 2 with it as parent. A legacy case behaves
like a new one in every route; only the `origin` label and the missing
metadata differ.

The existing uniqueness of `transcripts.case_id` (section 3.4) means each
case has at most one row, so "at most one transcript per case" in the
post-check is expected to hold; it is checked rather than assumed.

---

## 12. Test Plan

No test was run for this plan. All tests use synthetic data and the
existing isolation in `conftest.py` (temporary database, no network, no
credentials).

### 12.1 New tests — transcript versioning

| ID | Test | Covers |
|---|---|---|
| T-I1 | After upload, version 1 exists with `origin = ASR_ORIGINAL`, number 1, no parent, and the uploaded text | Original preservation |
| T-I2 | After one and after several corrections, version 1's text, metadata and `created_at` are byte-for-byte unchanged | Original preservation |
| T-I3 | Sweep: call every state-changing route (`PUT transcript`, extract, entity update and delete, FIR generate, regenerate and edit, status changes, PDF routes) and assert no existing transcript row changed | Attempted modification through the API |
| T-I4 | Assigning to `text` (or any column) of a loaded `Transcript` and flushing raises, and the stored row is unchanged. A bulk ORM update and a raw SQL `UPDATE` both fail (trigger, D-4). A case can still be deleted with the trigger present | Attempted modification below the API |
| T-V1 | A correction returns a new version: number 2, parent = version 1's ID, `origin = HUMAN_CORRECTION`, `identity_assurance = UNAUTHENTICATED` | Correction creates a version |
| T-V2 | Three successive corrections give numbers 2, 3, 4, each with the previous as parent; the listing returns 1 to 4 in order | Numbering and ordering |
| T-V3 | Default read returns the highest version; `version=1` returns the original; unknown version → 404 | Current-version semantics |
| T-V4 | Author label and reason are stored when given and NULL when omitted; no default name is invented | Attribution |
| T-V5 | Versions of one case never appear under another case; a version's parent is in the same case | Case/transcript relationship |
| T-V6 | Each constraint in 5.2 rejects a violating row inserted directly (duplicate number, version 1 with a parent, human origin on version 1, a correction without a parent, an unknown origin, attribution on an ASR row, ASR metadata on a legacy or human row) | Constraints, D-3, D-8 |
| T-V7 | Blank text → 422, no version created. Text identical to the head → 200, head returned, version count unchanged. Texts differing only by a trailing space, by case, by line ending, or by Unicode composed/decomposed form each **do** create a version, stored exactly as submitted | Validation, D-7 |
| T-V8 | ASR metadata: every allowlisted key is stored when the service returns it; a service result with only `text`, `language`, `duration` stores without error; a result carrying extra keys (a fake credential, headers, raw response, text, an unlisted request option, a wrong-typed value) stores none of them | Metadata allowlist, D-6 |
| T-V9 | Deleting a case with four versions and an entity row that references version 3 removes everything and leaves other cases intact, with foreign keys enforced | Deletion and FK ordering |

### 12.2 New tests — provenance, concurrency, rollback

| ID | Test | Covers |
|---|---|---|
| T-P1 | Extraction with no body records the head's ID and `extracted_at`; response shows the version number and `source_is_current = true` | Provenance |
| T-P2 | After a correction, the entity row still names the old version and reports `source_is_current = false`; lists are unchanged | No silent re-association |
| T-P3 | Extraction with `transcript_version = 1` when the head is 3 processes version 1's text and records version 1 | Extraction against an older version |
| T-P4 | A correction committed while extraction is in progress (the mocked extractor inserts it mid-call): the entity row names the version that was read | Race between extraction and correction |
| T-P5 | A request body with `text` → 400; no entity row is created or changed | Unstored text refused |
| T-P6 | Human entity edit leaves provenance columns unchanged | Provenance stability |
| T-C1 | `base_version` equal to head succeeds; `base_version` behind head → 409, version count unchanged, response contains no transcript text; `base_version` missing → 422, nothing written | Mandatory parent (D-3), stale-version conflict |
| T-C2 | Two sessions both read head `n` and insert `n + 1`: one commits, the other gets 409 and leaves nothing behind | Concurrent correction |
| T-R1 | A failure injected at commit during a correction leaves the head and count unchanged and returns the generic error body | Rollback |
| T-R2 | A failure injected while writing extraction results leaves the earlier entity row and its provenance unchanged | Rollback |
| T-R3 | Upload failing after transcription leaves no case, no version and no audio (extends `test_error_disclosure.py:120`) | Rollback |

### 12.3 New tests — migrations

Each uses its own temporary SQLite file. None touches a real database.

| ID | Test | Covers |
|---|---|---|
| T-M1 | Empty database → upgrade to head → all expected tables, columns, constraints and `alembic_version` at head | Fresh database migration |
| T-M2 | A database built by `0001_baseline` alone is schema-identical to the frozen pre-M1 schema recorded in section 3.4 | Baseline correctness |
| T-M3 | A database at head shows no difference from `Base.metadata` | Model/migration drift guard |
| T-M4 | A pre-M1 database (baseline schema, synthetic rows: cases with and without entities) → verify → stamp → upgrade: row counts unchanged, text unchanged, every transcript is version 1 `LEGACY_UNVERSIONED`, entity provenance NULL, and the API serves those cases | Existing-data migration |
| T-M5 | Verification passes on an exact baseline schema | Baseline verification |
| T-M6 | Verification fails, names the difference and does **not** stamp, for each of: extra column, missing column, missing table, extra table, non-unique `case_id` index, changed nullability | Baseline verification, drift |
| T-M7 | Stamping writes only `alembic_version`: the schema of every other table is identical before and after | Stamp safety |
| T-M8 | The fresh-install command refuses a database that already has tables; the upgrade command refuses a non-existent SQLite file | Wrong-target protection |
| T-M9 | Application startup against (a) a database behind head, (b) an un-stamped pre-M1 database, (c) an empty database: fails with the fixed message, creates no table, exposes no URL | Startup check; no masked drift |
| T-M10 | `0002` with a failure injected after the column additions: the error surfaces; restoring the pre-migration copy yields a database that verifies as baseline and upgrades cleanly | Failure and recovery |
| T-M11 | `0002` post-check fails loudly when a pre-M1 fixture is given two transcript rows for one case (built with the unique index removed) | Migration self-check |
| T-M12 | `downgrade` of `0002` succeeds on a database with only version-1 rows and no provenance, and refuses when a correction exists | Downgrade safety |
| T-M13 | The trigger exists after `upgrade head` on a fresh and on a migrated database, and the migration with existing rows succeeds (proving the trigger was not created before the backfill) | Trigger presence and ordering, D-4 |
| T-M15 | Migrating a pre-M1 fixture yields no `ASR_ORIGINAL` row and no `asr_metadata`; the API returns `LEGACY_UNVERSIONED` for those cases; correcting one creates version 2 and leaves version 1's origin unchanged | Legacy classification, D-8 |
| T-F1 | Application connections on SQLite report foreign-key enforcement on; inserting a child row for a missing case is refused; startup fails if enforcement is off | Enforcement, D-5 |
| T-F2 | The integrity check on a fixture with orphan rows (built with enforcement off) reports the count, exits without stamping or upgrading, changes no row, and its output contains no row identifier or column value | Non-disclosing check, D-5 |
| T-F3 | Migrations run with enforcement off on SQLite; `0002` on a fixture with entity rows does not delete or alter them; the post-migration check reports zero | Batch-mode safety, 4.7 |
| T-M14 | Required before any PostgreSQL database is migrated (4.9; Q-2b): T-M1 and T-M3 on PostgreSQL | Second dialect. Needs a test database; **not available in the current suite** |

### 12.4 Existing tests

| Test | Action | Reason |
|---|---|---|
| `tests/test_case_deletion.py` (whole file) | **Retain unchanged**; it is the file-safety regression net. `:80`, `:88`, `:186` still hold with one version per case | Gap audit section 9 |
| `tests/test_fir_correctness.py`, `tests/test_ner_correctness.py`, `tests/test_docker_persistence.py` | Retain unchanged | Not touched by M1 |
| `tests/conftest.py:75-84` (`db`) | **Modify**: migrate to head instead of `init_db()` | 4.6 |
| `tests/conftest.py:87-111` (`make_case`) | **Modify**: create version 1 with explicit `version_number` and `origin`; optional extra versions | New required columns |
| `tests/test_startup_and_config.py:11-56` | **Modify**: migrate the temporary database before starting the app (the test's subject is starting without credentials, not schema creation). Its empty-database case moves to T-M9 | Startup no longer creates tables |
| `tests/test_error_disclosure.py:427-447` | **Modify**: patch the new startup check instead of `init_db`; the safe-logging assertions stay | 4.6 |
| `tests/test_error_disclosure.py:120-143` | Retain if the upload route still constructs `Transcript` by that module-level name; otherwise adjust the patch target | Monkeypatches `routes.upload.Transcript` |
| `tests/test_error_disclosure.py:269`, `:371-403`, `:405-423` | **Modify**: add the new routes and the new 400/409/422 outcomes to the enumerations | They list routes and expected errors |
| `tests/test_privacy.py:224-240` | **Modify**: add `author_label` and `reason` to the names that must never be URL parameters | New sensitive fields |
| `tests/test_privacy.py:286` | Retain; the admin entry point must satisfy it or be explicitly outside its scan (the test's scope is **UNVERIFIED**) | No `print` in application code |
| `tests/test_privacy.py:269-278` | Retain; extend to assert that corrections log no text, label or reason | Logging discipline |

---

## 13. Implementation Sequence

**Status update (M1.1 implemented, 2026-11-15).** The Alembic foundation
exists: dependency, `backend/alembic.ini`, `backend/migrations/` with
`0001_baseline`, and `backend/tests/test_migrations.py`. Procedures are in
`backend/migrations/README.md`. No database has been stamped or migrated.

By owner decision the order of steps 2 and 3 below is **reversed**: startup
keeps calling `create_all()` until the existing database has been adopted
(verified, backed up, stamped) at a separate owner-approved checkpoint; the
strict startup check follows only after that. The migration environment
itself refuses to upgrade or stamp an unmanaged existing database. The
verify-then-stamp command and the foreign-key check of step 1 are not yet
implemented; they belong to the adoption checkpoint.

**Status update (M1.2 implemented, 2026-11-15).** `0002_transcript_versions`,
the versioned `Transcript` model, the ORM guard, the two SQLite triggers and
foreign-key enforcement on application connections exist
(`backend/tests/test_transcript_versions.py`). Differences from the text
below, all recorded in `backend/migrations/README.md`:

- The table is rebuilt explicitly, not with Alembic batch mode, which would
  rewrite the declared `UUID` type as `NUMERIC`.
- "Parent is the previous version of the same case" is enforced by an
  insert trigger, not only in the service.
- `0002` is SQLite-only and refuses other dialects.
- The entity provenance columns (5.5) are **not** in `0002`; they belong to
  a later revision.
- The models now require the `0002` schema, so the existing database must
  be adopted and upgraded before this code is run against it.
- `PUT /api/upload/transcript/{case_id}` no longer overwrites (it returned
  501 until M1.3 replaced it with version creation, see below).

**Status update (M1.2.1 and M1.3 implemented, 2026-11-15).**
`backend/casesync.db` was adopted and upgraded to `0002_transcript_versions`
(reports `m1_2_1_*.md`). The versioned transcript API is implemented
(`m1_3_versioned_transcript_api_report.md`). Where this section differs
from sections 7 to 10 above, this section describes what exists.

*Operations (all under `/api/upload`).*

| Method and path | Purpose |
|---|---|
| `POST /audio` | Unchanged workflow. Stores the ASR output as version 1, `ASR_ORIGINAL`, no parent, no author, with allowlisted `asr_metadata`. Response adds `transcript_id`, `transcript_version` |
| `GET /transcript/{case_id}` | Current version. Optional query `version=<n>` (integer, 1 or more) returns that version; unknown version → 404 |
| `GET /transcript/{case_id}/versions` | Full history, ascending: `case_id`, `current_version`, `total`, `versions[]` |
| `PUT /transcript/{case_id}` | Stores a human correction as a new version (replaces the interim 501) |

`GET /api/review/case/{case_id}` returns the current version in
`transcript`. `POST /api/ner/extract/{case_id}` reads the current version
(lookup only; provenance is M1.4).

*Correction request* (form fields, in the body): `text` (required, stored
exactly as submitted), `base_version` (required integer, 1 or more: the
version being corrected), `author_label` (optional, at most 255
characters), `reason` (optional, at most 2000 characters). Fields such as
`identity_assurance`, `origin`, `version_number` or `parent_version_id` are
not accepted from the client; the server sets them.

*Transcript response.* The six original fields (`id`, `case_id`, `text`,
`audio_filename`, `duration_seconds`, `created_at`) plus `version_number`,
`origin`, `parent_version_id`, `is_current`, `author_label`,
`identity_assurance`, `correction_reason`, `asr_metadata`, and, on
correction responses, `version_created`. `audio_filename` and
`duration_seconds` are taken from version 1 on every version's response.

*Outcomes of a correction.*

| Situation | Status | Stored |
|---|---|---|
| New text, `base_version` is current | 200, the new version, `version_created` true | One new row: next number, parent = the current version, `HUMAN_CORRECTION`, `UNAUTHENTICATED` |
| Text exactly equal to the current text | 200, the unchanged current version, `version_created` false | Nothing |
| `base_version` is not the current version (behind or ahead) | 409, header `X-Current-Transcript-Version` | Nothing |
| A concurrent request stored the next version first | 409, same header | Nothing by the loser |
| `base_version` missing or not a positive integer; blank or missing `text`; over-long label or reason | 422 | Nothing |
| Case unknown or without a transcript | 404 | Nothing |
| Malformed case ID | 400 | Nothing |

*Rules.*

- **Current version** = highest `version_number` of the case, selected by
  `services/transcript_versions.get_current_transcript`. No route queries
  `Transcript` directly any more (a test enforces this).
- **Identical text** is plain string equality with the current version's
  stored text: no trimming, case folding, line-ending or Unicode
  normalisation. The check is against the current version only, so
  returning to earlier wording is a new version.
- **Conflict order:** a stale `base_version` is reported before the
  identity check.
- **Concurrency:** one insert, one commit. `UNIQUE (case_id,
  version_number)` and the database triggers allow exactly one of several
  competing corrections; the others get 409. Within one server process
  the correction handler runs without an `await` between its version check
  and its commit, so requests are handled one after another; the database
  constraint is what protects a multi-worker deployment.
- **Actor attribution:** every correction is `UNAUTHENTICATED`, set by the
  server. `author_label` is unverified free text and may be absent. Nothing
  in the API states or implies verification or an officer identity.
- **ASR metadata allowlist:** `engine`, `model`, `requested_language`,
  `reported_language`, `confidence`, `duration_seconds`, `word_count`,
  `request_options` (only `smart_format`, `punctuate`, `diarize`,
  `utterances`, `language`, `detect_language`, `mip_opt_out`). Anything
  else, and any value of the wrong type or length, is dropped.
- **Unchanged:** corrections are allowed at any case status (R-14, M2);
  entities and FIR drafts are not touched by a correction.

*Tests.* `backend/tests/test_transcript_api.py`, 78 tests. Full backend
suite: 364 passed.

*Concurrency coverage (corrected 2026-11-16).* Two distinct tests:

- The threaded API test (six requests through one test client) shows
  **sequential stale-version rejection** only. The handlers execute one
  after another on a single event loop, so it does not exercise
  database-level concurrency or the `IntegrityError` branch.
- The deterministic interleaving test uses an independent `SessionLocal`
  session and connection that commits a competing version between the
  first session's read and write. It exercises the real `IntegrityError`
  conflict-handling branch.

Truly simultaneous independent database writers are not tested.

*Audit findings (read-only review, 2026-11-16; none blocks M1.3; no code
changed).* Details in `m1_3_versioned_transcript_api_report.md`, section 7.

| # | Finding |
|---|---|
| A-1 | Non-finite ASR metadata floats (`NaN`, infinity) are not rejected by the allowlist; one would break later reads of that transcript |
| A-2 | Case deletion during a correction can produce a 500 instead of a 404; nothing is stored |
| A-3 | The blank-text 422 returns `detail` as a string, unlike standard validation errors (a list) |
| A-4 | The handling of an `IntegrityError` not explained by a newer version (re-raised, generic 500) has no dedicated test |
| A-5 | Truly simultaneous independent database writers remain untested |
| A-6 | Correction text has no explicit size limit |

*Not done:* entity provenance (M1.4), startup revision check, frontend
changes (the unused `updateTranscript` helper in `api.js` still sends
`text` only and would get 422), adoption of the Docker and PostgreSQL
installations.

Q-6 is answered by the owner: the foreign keys introduced for transcript
versioning use restrictive deletion, not cascading deletion (section 5.6
as proposed).

Each step is a separately reviewable change. Steps 1 to 3 change no
behaviour of the running application other than how the schema is managed.

| Step | Content | Files | Done when |
|---|---|---|---|
| 0 | Owner decisions D-1 to D-8 | — | **Done** (revision 2). Q-1 answered by section 3.5. Q-2a, Q-2b and Q-6 remain open and do not block steps 1 and 2 |
| 1 | Alembic scaffolding: dependency, `alembic.ini`, `migrations/env.py`, `0001_baseline`, admin entry point with identify, classify, verify and the non-disclosing foreign-key check | `requirements.txt`, new files | T-M1 (to baseline), T-M2, T-M5, T-M6, T-M7, T-M8, T-F2 pass |
| 2 | Startup revision check replaces `init_db()`; tests build their schema by migration; setup script, container procedure and docs updated | `main.py`, `database.py`, `tests/conftest.py`, two existing tests, `README.md`, `DATABASE_SETUP.md`, `setup-casesync.bat`, Docker start-up notes | T-M3, T-M9 pass; the existing suite passes with only the changes listed in 12.4 |
| 3 | **Operational gate:** for `backend/casesync.db` (I-1): verify, foreign-key check, back up and stamp at `0001_baseline`. No schema change yet. I-2 and I-3 only if Q-2a/Q-2b say they must be preserved, each independently | — (procedure of 4.2, steps 1 to 5) | The existing application runs on the stamped database |
| 4 | `0002_transcript_versions` (trigger last) and model changes; SQLite foreign-key enforcement in `database.py` and in the startup check; `get_current_transcript`; the ORM immutability guard; routes switched to the helper with behaviour otherwise as before | `models/models.py`, `database.py`, `main.py`, new revision, `routes/upload.py`, `routes/ner.py`, `routes/review.py` | T-M4, T-M10 to T-M13, T-M15, T-F1, T-F3, T-V6, T-I4 pass; `tests/test_case_deletion.py` passes unmodified with enforcement on |
| 5 | Upload writes version 1 with `ASR_ORIGINAL` and allowlisted metadata; additive service keys | `routes/upload.py`, `services/whisper_service.py`, `schemas/schemas.py` | T-I1, T-V8, T-R3 pass |
| 6 | Correction creates versions; read and list routes; stale and concurrency handling | `routes/upload.py`, `schemas/schemas.py` | T-I2, T-I3, T-V1 to T-V5, T-V7, T-V9, T-C1, T-C2, T-R1 pass |
| 7 | Extraction provenance; refusal of unstored text; provenance in responses | `routes/ner.py`, `routes/review.py`, `schemas/schemas.py` | T-P1 to T-P6, T-R2 pass |
| 8 | **Operational gate:** foreign-key check, fresh backup, then upgrade `backend/casesync.db` to head; post-verify including trigger presence and foreign-key check | — | 4.2 steps 6 and 7 pass |
| 9 | Documentation: mark "Original transcript preserved immutably" implemented in specification 9.1 and gap audit references, with file references | `docs/architecture/*` | Reviewed |

Steps 4 to 7 can ship together; they are listed separately so each can be
reviewed against its own tests.

---

## 14. Acceptance Criteria

M1 is complete when all of the following hold.

**Transcripts**

1. No API request and no ORM flush can change any column of an existing
   transcript row (T-I1 to T-I4).
2. Upload stores version 1 as `ASR_ORIGINAL` with every metadata key the
   service returns, and tolerates missing keys (T-I1, T-V8).
3. A correction creates version `n + 1` with its parent recorded, the
   origin `HUMAN_CORRECTION`, and `UNAUTHENTICATED` attribution; all earlier
   versions remain readable (T-V1 to T-V4). A correction without a named
   parent is refused, and none can be stored (T-C1, T-V6). A correction
   identical to the stored text creates nothing (T-V7).
4. Nothing in the data or the API describes a correction as verified, or
   its author as an officer or an authenticated user.
5. A stale or concurrent correction is refused with 409 and changes nothing
   (T-C1, T-C2).

**Provenance**

6. Every extraction performed after M1 records the ID of the stored version
   it processed, and that record does not change when later versions are
   created (T-P1 to T-P4).
7. Extraction cannot run on text that is not a stored version (T-P5).
8. Entities extracted before M1 are reported with unknown provenance, not
   an assumed one (T-M4).

**Migrations**

9. A fresh database reaches the complete schema through migrations alone,
   and that schema equals the models (T-M1, T-M3).
10. An existing database is stamped only after its schema has been verified
    against the baseline; a differing schema is reported and left untouched
    (T-M5 to T-M7).
11. Migrating an existing database preserves every row and every transcript
    text, and labels pre-M1 transcripts `LEGACY_UNVERSIONED` (T-M4).
12. Application startup performs no schema change and refuses to run on a
    database that is not at the code's head revision (T-M9).
13. On SQLite, foreign keys are enforced on every application connection,
    and enforcement was enabled only after a check that reported zero
    violations (T-F1, T-F2).
14. The immutability trigger exists on every migrated database, rejects
    updates, and does not prevent case deletion (T-M13, T-I4).
15. No pre-M1 transcript is labelled `ASR_ORIGINAL` or carries ASR
    metadata (T-M15).
16. `create_all()` is no longer reachable from application startup.
17. A backup and restore procedure exists, has been exercised in a test
    (T-M10), and was followed for the real database(s) (steps 3 and 8).

**Compatibility**

18. The frontend works unchanged: upload, automatic extraction and
    generation, review page, dashboard.
19. Existing tests pass, changed only as listed in 12.4;
    `tests/test_case_deletion.py` passes unmodified.
20. Case deletion removes all versions and leaves no orphan rows (T-V9).

**Scope**

21. No Item 12 account, field model, authentication, frontend, template,
    PDF, NER-logic or retention change is included.

---

## 15. Risks and Unresolved Questions

### 15.1 Approved decisions

All eight decisions raised in revision 1 are approved. None is open.

| ID | Approved | Rejected alternative | Proposed details that implement it (reviewable) |
|---|---|---|---|
| D-1 | Extend `transcripts`; one row per immutable version | Separate `transcript_versions` table | Columns and constraints of 5.2; `Case.transcripts`; `get_current_transcript` |
| D-2 | Startup fails unless the database was initialised through migrations; fresh installs use an explicit command | Auto-initialise an empty database at startup | `check_schema_revision()`; `db_admin.py init-fresh`; Docker one-off command (4.8) |
| D-3 | Parent version mandatory for every `HUMAN_CORRECTION` | Optional `base_version` defaulting to the head | Required form field `base_version`; 422 when missing; 409 when not the head; explicit CHECK constraint. Makes `PUT /transcript` a breaking change for `text`-only callers (section 9) |
| D-4 | Database trigger for immutability, created after all backfills and transformations; no new deletion restriction | ORM guard and tests only | `BEFORE UPDATE` trigger as the last step of `0002`; no delete trigger; drop-and-recreate rule for later revisions (section 6) |
| D-5 | Enable SQLite foreign-key enforcement after a violation check; stop and report on violations; no silent repair | Leave enforcement off | Count-only `foreign_key_check` in verification; connection listener; startup confirmation; migrations run with enforcement off and re-check afterwards (4.7) |
| D-6 | Preserve available ASR execution metadata; never credentials or secrets | Store only today's return keys | Allowlist of 5.4, built by copying permitted keys; four additive service keys |
| D-7 | Identical correction creates no version; exact stored-text comparison | Reject with 409, or create anyway; normalised comparison | Code-point equality with the parent's stored text; text stored as submitted (section 7) |
| D-8 | Pre-M1 rows are `LEGACY_UNVERSIONED` | Label them `ASR_ORIGINAL` | Constant backfill; post-check; constraint forbidding ASR metadata on them (section 11) |

### 15.2 Unresolved questions

| ID | Question | Status | Blocks |
|---|---|---|---|
| Q-1 | Is `backend/casesync.db` the database the application uses? | **Answered: yes** (section 3.5) | — |
| Q-2a | Does a Docker volume `backend_data` exist with a database that must be preserved? | Open. The Docker daemon was not running, so it could not be determined | Nothing in the code. If yes, that volume needs its own 4.2 run (4.8) before the M1 image is started against it |
| Q-2b | Does the stopped local PostgreSQL 16 installation still hold a `casesync` database with data that must be preserved, or is it retired? | Open. Could not be determined without starting and connecting to the server | Nothing on the SQLite path. If it must be preserved or will be used again: T-M14 and an independent 4.9 run first. If retired: no action; M1 leaves it untouched either way |
| Q-3 | Do the existing databases contain data that matters, or only development data? | Open. Not checked, by instruction. The plan assumes they matter | Nothing; affects only the care taken at steps 3 and 8 |
| Q-4 | Should version 1 also record a content hash of the audio file? | Open. Left out of M1 | Nothing. Cheap at upload time; impossible to add later for deleted recordings |
| Q-5 | Should corrections be refused once a case is APPROVED? | Deferred to M2 (R-14) | Nothing |
| Q-6 | Confirm the reading of "no new deletion restrictions" (D-4): the two new foreign keys have no `ON DELETE` action, so a direct out-of-application delete of a single referenced version is refused, while every existing deletion path is unchanged (5.6) | Open, minor | Nothing before step 4. The alternative is `ON DELETE CASCADE` on both keys, which would let such a delete silently remove later versions and entity rows |

### 15.3 Risks

| Risk | Likelihood / impact | Mitigation |
|---|---|---|
| A migration fails part-way on SQLite and leaves a partial schema | Low / high | Mandatory verified backup; restore procedure; T-M10. Whether SQLite DDL can be made transactional in `env.py` is to be confirmed during step 1 |
| Migration commands run from the wrong directory act on a new empty file | Medium / medium | Target is printed and confirmed; upgrade refuses a non-existent file (T-M8) |
| A database is baselined although it differs from the models | Low / high | Verification is a precondition of stamping, with no override (T-M6) |
| A code path keeps using an unordered `.first()` and reads an arbitrary version | Medium / high | One helper; the four call sites are listed in 5.6; T-V3 |
| Deletion order violates the new foreign keys once enforcement is on | Medium / medium | ORM relationships define the order; T-V9; deferrable keys as fallback |
| The trigger is lost in a later SQLite batch migration of `transcripts` | Medium / medium | T-M13; noted in section 6 as a rule for future revisions |
| Removing automatic table creation breaks the batch-script or container first run | High if undocumented / low | Setup script and docs updated in step 2; D-2; 4.8 |
| A SQLite batch rebuild runs with foreign-key enforcement on and cascades or fails | Low / high | Migration environment turns enforcement off before the transaction; T-F3; post-migration check (4.7) |
| Enabling enforcement exposes an existing violation | Unknown until checked / medium | Count-only check at gate 3 stops the process before anything changes (D-5) |
| The mandatory parent breaks a caller that sends `text` only | Low / low | No page calls the route; documented in section 9 |
| Another installation (Docker volume, PostgreSQL) is started with M1 code without its own verification | Low / medium | Strict startup refuses an un-stamped database and changes nothing (D-2); 4.8, 4.9 |
| Baseline behaviour on PostgreSQL (native enums, comments) differs from what `create_all()` produced | Unknown | Not on the M1 path (3.5); T-M14 before any PostgreSQL database is migrated (4.9) |
| The transcript `id` in API responses changes after a correction | Low / low | No frontend code reads it (2.5); documented in section 9 |
| Existing entity rows show unknown provenance indefinitely | Certain / low | Accurate by design; re-running extraction records it |

### 15.4 Unverified assumptions in this plan

- Whether the Docker volume exists or holds data (Q-2a), and whether the
  PostgreSQL installation holds a CaseSync database (Q-2b).
- That no terminal session other than the one inspected sets a
  `DATABASE_URL` environment variable.
- Whether the existing database has foreign-key violations. The check was
  not run for this plan; it runs at step 3.
- Alembic's recommended handling of SQLite foreign keys in batch mode
  (4.7), to be confirmed in step 1.
- Whether any table contains rows.
- The exact scope of `tests/test_privacy.py:286`.
- The SQLite version inside the container image.
- Alembic's behaviour was described from its documented design; no Alembic
  code was run, and it is not installed.
- That no caller outside this repository sends `text` to the extraction
  route, or calls `PUT /transcript` without `base_version`.

### 15.5 Implementation readiness

| Area | State |
|---|---|
| Owner decisions | Complete (15.1) |
| Runtime database identified | Yes: SQLite, `backend/casesync.db` (3.5) |
| Preservation procedure for it | Defined (4.2, 4.5, 4.7); not yet executed |
| Alembic strategy | Defined for SQLite; PostgreSQL path specified, not on the critical path |
| Data model, immutability, corrections, provenance | Defined (5 to 8, 10, 11) |
| Tests | Defined (12) |

**Blockers.** None for starting implementation.

**Conditions attached to later steps** (not blockers for steps 1 and 2):

1. Implementation needs authorisation that this planning task did not
   have: adding `alembic` to `requirements.txt`, changing application code
   and tests, creating migration files.
2. Step 3 stops if verification finds schema drift or the foreign-key check
   finds violations in `backend/casesync.db`. Neither is expected (the
   schema matched on inspection, 3.4), but the foreign-key check has not
   been run.
3. Steps 3 and 8 are operations on the real database and each needs the
   owner's explicit go-ahead and a verified backup.
4. Q-2a and Q-2b must be answered before M1 is declared complete for every
   installation. Until then, M1 code is safe to deploy only against I-1:
   strict startup refuses any database that has not been through the
   procedure, without changing it.
5. Q-6 should be confirmed before step 4.

---

## 16. Recommended Implementation Order

1. **Decide.** Done: D-1 to D-8 are approved and the runtime database is
   identified (3.5). Still to answer, without blocking the start: Q-2a,
   Q-2b, and Q-6 before step 4.
2. **Alembic first, with no schema change** (steps 1 to 3). Adopt the
   tooling, prove the baseline equals today's schema, switch startup and
   tests to migrations, and stamp `backend/casesync.db` after schema
   verification and the foreign-key check. This is reviewable
   and reversible on its own, and it retires the `create_all()` risk before
   any table is altered.
3. **Schema and model** (step 4), with the immutability guard, the trigger
   created last, and SQLite foreign-key enforcement, proven against a
   synthetic pre-M1 database before any real one is touched.
4. **Write paths in dependency order**: upload (step 5), then correction
   and reads (step 6), then extraction provenance (step 7). Each depends on
   the one before.
5. **Migrate the real database** (step 8) only after the full suite passes,
   with a fresh verified backup.
6. **Update the specification and audit** (step 9).

M2 (workflow integrity) is independent of M1 and can proceed in parallel.
M3 and M5 both need the version identity that M1 provides and should not
start before step 6 is merged.
