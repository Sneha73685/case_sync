# Database migrations (Alembic)

Schema changes to the CaseSync database are made through the revisions in
`versions/`. This directory is named `migrations`, not `alembic`, because a
local `alembic/` folder would shadow the installed Alembic package.

| File | Purpose |
|---|---|
| `../alembic.ini` | Script location only. Contains no database URL |
| `env.py` | Migration environment. Takes the URL from `core.config.settings`, the same source as the application |
| `versions/0001_baseline.py` | The four-table schema (`cases`, `transcripts`, `entities`, `fir_drafts`) exactly as `create_all()` produced it before migrations were introduced. **Frozen: never edit it** |
| `versions/0002_transcript_versions.py` | Turns each `transcripts` row into one immutable version (M1.2). SQLite only |
| `versions/0003_entity_and_draft_transcript_provenance.py` | Revision `0003_transcript_provenance`: lets `entities` and `fir_drafts` record the transcript version they were derived from (M1.4). SQLite only |
| `versions/0004_case_registration.py` | Adds nullable registration columns to `cases`, so a case can be registered without audio (Phase 2.1). SQLite only |
| `versions/0005_case_people.py` | Adds `case_people` and `case_person_roles`: extracted and officer-added people, officer-assigned roles and confirmation against a transcript version (Phase 2.3). SQLite only |
| `versions/0006_rejection_attribution.py` | Adds nullable `fir_drafts.rejected_by`: the officer named in the most recent rejection, recorded separately from the reviewer. SQLite only |
| `versions/0007_rejection_reason.py` | Adds nullable `fir_drafts.rejection_reason`: the reason given with the most recent rejection, stored separately from `officer_notes`. SQLite only |
| `versions/0008_approval_time.py` | Adds nullable `fir_drafts.approved_at`: the server time (UTC) at which a draft was approved. SQLite only |
| `versions/0009_officer_auth.py` | Adds `officers` and `officer_sessions` (officer sign-in, C5) and the nullable authenticated-officer columns of `fir_drafts`. SQLite only |
| `versions/0010_processing_status.py` | Adds four nullable processing columns to `cases` (C6, background processing): status, error code, time of the latest change, attempts. SQLite only |
| `versions/0011_upload_intake.py` | Adds five nullable upload intake columns to `cases` (C7, hardened upload intake): declared language, recording consent time and officer, SHA-256 and duration of the original upload; two officer-reference triggers. SQLite only |

Run every command from `backend/`. The database URL and the `.env` file are
both resolved relative to the working directory, so a command run from
anywhere else would act on a different (new, empty) database.

## Current status

- Revisions `0001_baseline`, `0002_transcript_versions`,
  `0003_transcript_provenance`, `0004_case_registration`, `0005_case_people`,
  `0006_rejection_attribution`, `0007_rejection_reason`,
  `0008_approval_time`, `0009_officer_auth`, `0010_processing_status` and
  `0011_upload_intake` exist and are tested
  (`tests/test_migrations.py`, `tests/test_transcript_versions.py`,
  `tests/test_transcript_provenance.py`,
  `tests/test_case_registration_migration.py`,
  `tests/test_case_people_migration.py`,
  `tests/test_rejection_attribution_migration.py`,
  `tests/test_rejection_reason_migration.py`,
  `tests/test_approval_time_migration.py`,
  `tests/test_officer_auth_migration.py`,
  `tests/test_processing_status_migration.py`,
  `tests/test_upload_intake_migration.py`), on disposable databases only.
- **`backend/casesync.db` was last recorded at `0008_approval_time`; the
  head is now `0011_upload_intake`.** The application refuses to start
  on it until it is upgraded with `adopt_database.py upgrade`, after a fresh
  verified backup and a rehearsal on a copy, as for the earlier revisions.
  C5 (`0009_officer_auth`), C6 (`0010_processing_status`) and C7
  (`0011_upload_intake`) were developed and tested on disposable databases only; `casesync.db` was not opened or
  upgraded. After the upgrade, create
  the first officer with `python manage_officers.py create` (no officer
  exists after the migration). Its history: it was
  adopted (verified against the baseline, backed up and stamped at
  `0001_baseline`) and upgraded to `0002_transcript_versions` on 2026-11-15
  (`docs/architecture/m1_2_1_database_adoption_execution_report.md`), later
  upgraded to `0003_transcript_provenance`, and on 2026-11-18 upgraded to
  `0005_case_people` (through `0004_case_registration`) with
  `adopt_database.py upgrade`, after a fresh verified backup and a rehearsal
  on a copy. On 2026-11-19 it was upgraded from `0005_case_people` to
  `0006_rejection_attribution` with `adopt_database.py upgrade`, after a
  fresh backup made with SQLite's backup API and verified (integrity,
  foreign keys, revision, schema and row counts identical to the source),
  stored outside the repository.
  The migration and its post-migration verification succeeded: integrity
  and foreign keys sound, the four triggers present, row counts and every
  existing row unchanged, and `rejected_by` NULL for every existing draft.
  On 2026-11-20 it was upgraded from `0006_rejection_attribution` to
  `0007_rejection_reason` with `adopt_database.py upgrade`, after a fresh
  backup made through a read-only SQLite connection, independently
  verified against the source and stored outside the repository,
  and after the upgrade rehearsal and the downgrade-refusal check had passed
  on disposable copies. The migration and its post-migration verification
  succeeded: `integrity_check` ok, `foreign_key_check` with no violations,
  the four triggers present, application row counts and existing row data
  (fingerprints) unchanged, and `rejection_reason` a nullable `TEXT` column,
  NULL for all three existing drafts. No earlier rejection reason was
  recovered or inferred.
  On 2026-11-20 it was upgraded from `0007_rejection_reason` to
  `0008_approval_time` with `adopt_database.py upgrade`, after a fresh
  backup made with SQLite's backup API through a read-only connection,
  verified (integrity, foreign keys, revision, schema, row counts and row
  data identical to the source) and stored outside the repository, where
  it remains, and after the upgrade rehearsal and the downgrade checks
  (downgrade with only NULL times; refusal while a time is held) had passed
  on disposable copies. The migration and its post-migration verification
  succeeded: `integrity_check` ok, `foreign_key_check` with no violations,
  the four triggers and every index unchanged, `fir_drafts` the only
  changed table, application row counts and existing row data
  (fingerprints) unchanged, and `approved_at` a nullable `DATETIME`
  column, NULL for all three existing drafts. No approval time was
  inferred.
  Each time its existing rows were preserved.
  No other installation (Docker volume, PostgreSQL) has been touched; each
  still needs its own adoption.
- **The models describe the `0011` schema, and startup enforces it.** The
  application starts only on a database at the head revision (see "Startup
  schema check" below). A database at an earlier revision, or without
  `alembic_version`, is refused with a message naming what to do.
- **Provenance is recorded for new rows only.** `0003` added
  `entities.source_transcript_id`, `entities.extracted_at` and
  `fir_drafts.source_transcript_id`. Extraction and FIR generation now
  fill them in; rows stored before that keep NULL. NULL means "not
  recorded", and nothing fills it in afterwards by assumption.
- The application never calls `create_all()` and never runs migrations.
  Every schema, including a new one, is built with `alembic upgrade head`.
- Application connections to SQLite now enforce foreign keys
  (`database.py`). Migrations run with enforcement off and check integrity
  themselves.

## Transcript versions (`0002_transcript_versions`)

- Every row of `transcripts` is one version: `version_number` (1, 2, ...),
  `origin` (`ASR_ORIGINAL`, `HUMAN_CORRECTION`, `LEGACY_UNVERSIONED`) and,
  for corrections, `parent_version_id`.
- Rows that exist when the migration runs become version 1 with origin
  `LEGACY_UNVERSIONED`. They are never labelled `ASR_ORIGINAL`, and no ASR
  metadata or author is invented for them. Text is copied unchanged.
- The migration stops, changing nothing, if the foreign-key check finds a
  violation (it reports only the count) or if a case has more than one
  transcript row. It repairs and deletes nothing.
- Three triggers are created as the last step: `transcripts_reject_update`
  (no row can be updated), `transcripts_reject_replace` (an insert that
  collides with an existing version's `id` or `(case_id, version_number)`
  is aborted before SQLite resolves the conflict, so `INSERT OR REPLACE`
  and `REPLACE INTO` cannot swap a row out) and
  `transcripts_parent_is_previous_version` (a
  correction's parent must be the previous version of the same case). There
  is no delete trigger. `parent_version_id` uses `ON DELETE RESTRICT`: a
  version that a later correction refers to cannot be deleted on its own.
  Deleting a case through the application still removes all its versions.
- **Any later revision that rebuilds `transcripts` must drop all three
  triggers first and recreate them as its last step**, and must not use Alembic batch
  mode with reflection (it would turn the declared `UUID` type into
  `NUMERIC`). Use `0002` as the pattern.
- Downgrade to the baseline is allowed only while every transcript is a
  version-1 `LEGACY_UNVERSIONED` row; otherwise restore from a backup.
- Limits of the triggers: they protect against changing or replacing a
  row, not against someone with direct database access who drops a trigger
  or deletes an unreferenced version and inserts a different one in its
  place (deletion is deliberately not restricted).

## Transcript provenance (`0003_transcript_provenance`)

- `entities` gains `source_transcript_id` and `extracted_at`; `fir_drafts`
  gains `source_transcript_id`. They say which transcript version an
  extraction read, or a draft was generated from. `extracted_at` is the UTC
  time the extraction finished and its result was prepared for storage,
  not the commit time.
- Rows that exist when the migration runs keep NULL in the new columns:
  what they were derived from is not known, and nothing is invented.
  Every existing value is copied unchanged.
- A source must be a version of the same case: both tables have a
  composite foreign key `(case_id, source_transcript_id)` to
  `transcripts (case_id, id)`, with `ON DELETE RESTRICT`. The unique index
  `uq_transcripts_case_id_id` is the parent key of those foreign keys. On
  `entities`, a CHECK keeps the two provenance columns NULL together or
  set together.
- `transcripts` is not rebuilt. Its three triggers are checked before and
  after, and the migration stops if any is missing.
- The models declare `Entity.source_transcript` and
  `FIRDraft.source_transcript` in one direction only. They are required:
  without them the session deletes transcript versions before the rows
  that refer to them and case deletion fails. Do not add a reverse
  relationship on `Transcript`; it would make the session set the
  provenance to NULL when a version is deleted.
- Provenance is written in the two places that store an extraction result
  and a generated draft (`routes/ner.py`, `routes/fir.py`). Rows from before
  that keep NULL.
- Downgrade to `0002` is refused, changing nothing, while any entity or
  draft row carries provenance; otherwise restore from a backup.
- The revision ID is shorter than the file name because Alembic stores it
  in a `VARCHAR(32)` column.

## Case registration (`0004_case_registration`)

- `cases` gains twelve nullable columns, appended in this order:
  `official_fir_number`, `police_station`, `district`, `complainant_name`,
  `complainant_address`, `complainant_phone`, `incident_date`,
  `incident_time`, `incident_location`, `incident_description`,
  `registering_officer_label`, `registered_at`. No defaults, no CHECK, no
  unique constraint (an official FIR number is unique only per station and
  year, which the application does not model).
- Each column is added with a plain `ALTER TABLE ... ADD COLUMN`. `cases` is
  **not rebuilt**: its rows, ids and index, the foreign keys that refer to
  it, and the tables `transcripts`, `entities` and `fir_drafts` (triggers,
  composite foreign keys, indexes) are untouched. Foreign keys, row counts
  and the three transcript triggers are checked before and after.
- Existing rows keep every value; the new columns are NULL. NULL means "not
  recorded": a case created from an audio upload has no registration data,
  and nothing is inferred for it. `registered_at` is set only by the
  registration endpoint.
- Because the columns were added rather than the table rebuilt, SQLite
  stores the `CREATE TABLE cases` text with the new columns on one line.
  The schema is otherwise identical to what `create_all()` builds
  (`tests/test_transcript_versions.py` compares both).
- Downgrade to `0003` drops the columns with `ALTER TABLE ... DROP COLUMN`
  (SQLite 3.35 or later). It is refused, changing nothing, while any case
  holds registration data, and on an older SQLite (no table rebuild is
  attempted). Otherwise restore from a backup.

## Case people (`0005_case_people`)

- New table `case_people`: `id`, `case_id`, `name`, `origin`
  (`EXTRACTED` or `OFFICER_ADDED`), `extracted_from_transcript_id`,
  `confirmed_against_transcript_id`, `confirmed_at`, `confirmed_by_label`,
  `created_at`, `updated_at`. `case_id` references `cases` with
  `ON DELETE CASCADE`. Both transcript references are composite foreign
  keys `(case_id, <id>)` to `transcripts (case_id, id)` with
  `ON DELETE RESTRICT` (the `0003` pattern), so they can only name a
  version of the same case.
- CHECKs: origin is one of the two values; an extraction source is present
  exactly when the origin is `EXTRACTED`; the name is 1-255 characters with
  no surrounding spaces; the confirmation version and time are NULL
  together or set together; a label exists only with a confirmation.
- Trigger `case_people_reject_provenance_update`: a person's case, origin
  and extraction source, and an extracted person's name, cannot be updated.
  The model creates the identical trigger for `create_all()`.
- New table `case_person_roles`: `id`, `person_id` (`ON DELETE CASCADE`),
  `role` (CHECK: `COMPLAINANT`, `VICTIM`, `ACCUSED`, `SUSPECT`, `WITNESS`,
  `OTHER`), `created_at`; UNIQUE `(person_id, role)`.
- No existing table is changed and no row is created: there is no
  backfill, and no person is inferred from stored extractions. Foreign
  keys, row counts and the three transcript triggers are checked before and
  after.
- Downgrade to `0004` drops both tables and the trigger. It is refused,
  changing nothing, while either table holds any row; otherwise restore
  from a backup.

## Rejection attribution (`0006_rejection_attribution`)

- `fir_drafts` gains one nullable column, `rejected_by` (`VARCHAR(255)`),
  added with a plain `ALTER TABLE ... ADD COLUMN` (no table rebuild). It
  names the officer in the most recent rejection, separately from
  `reviewed_by` (the review that was rejected) and `approved_by`.
- Existing rows keep every value and get NULL: who rejected an earlier
  draft was never stored, and `reviewed_by` is not copied into it.
- Foreign keys, row counts and the four triggers (three on `transcripts`,
  one on `case_people`) are checked before and after.
- Downgrade to `0005` drops the column with `ALTER TABLE ... DROP COLUMN`
  (SQLite 3.35 or later). It is refused, changing nothing, while any draft
  names a rejecting officer, and on an older SQLite. Otherwise restore from
  a backup.

## Rejection reason (`0007_rejection_reason`)

- `fir_drafts` gains one nullable column, `rejection_reason` (`TEXT`), added
  with a plain `ALTER TABLE ... ADD COLUMN` (no table rebuild). It holds the
  reason given with the most recent rejection. Before, the reason was kept
  only in `officer_notes`, which a later status change with notes replaced.
- Existing rows keep every value and get NULL: `officer_notes` is not
  copied, because whether existing notes were a rejection reason cannot be
  told.
- Foreign keys, row counts and the four triggers are checked before and
  after.
- Downgrade to `0006` drops the column with `ALTER TABLE ... DROP COLUMN`
  (SQLite 3.35 or later). It is refused, changing nothing, while any draft
  holds a rejection reason, and on an older SQLite.

## Approval time (`0008_approval_time`)

- `fir_drafts` gains one nullable column, `approved_at` (`DATETIME`, naive
  UTC like every other time column), added with a plain `ALTER TABLE ... ADD
  COLUMN` (no table rebuild). The application writes it only on the
  transition of a draft to APPROVED (`routes/review.py`), with
  `core.timeutils.utc_now()`; APPROVED is final, so it is never replaced.
- Existing rows keep every value and get NULL, including drafts that are
  already APPROVED: no approval time was ever stored, and `updated_at`,
  `created_at` and `officer_notes` do not record one, so nothing is copied.
  Such approvals show "Not recorded".
- Foreign keys, row counts and the four triggers are checked before and
  after.
- Downgrade to `0007` drops the column with `ALTER TABLE ... DROP COLUMN`
  (SQLite 3.35 or later). It is refused, changing nothing, while any draft
  holds an approval time, and on an older SQLite.


## Officer authentication (`0009_officer_auth`)

- New table `officers`: badge ID (unique, stored trimmed and upper case,
  CHECK), name, police station, scrypt password hash (CHECK on its
  `scrypt$` prefix; never a password), active flag, failed sign-in count,
  lockout time and created/updated/last-sign-in times. Officers are created
  only with `manage_officers.py` and are never deleted (trigger
  `officers_reject_delete`); they are deactivated instead.
- New table `officer_sessions`: one row per signed-in session, holding only
  the SHA-256 hash of the session token (unique, CHECK: 64 lower-case hex
  characters), the officer (foreign key, `ON DELETE RESTRICT`), and the
  creation, last-request and absolute expiry times.
- `fir_drafts` gains three nullable columns, `reviewed_by_officer_id`,
  `approved_by_officer_id` and `rejected_by_officer_id`, added with plain
  `ALTER TABLE ... ADD COLUMN` (no table rebuild). Because SQLite cannot add
  a foreign key to an existing table without rebuilding it, the triggers
  `fir_drafts_officer_reference_insert` and
  `fir_drafts_officer_reference_update` refuse any value that does not name
  an existing officer.
- Existing rows keep every value. The new draft columns are NULL: the
  free-text `reviewed_by`, `approved_by` and `rejected_by` labels recorded
  before sign-in existed are kept as unverified history, and no officer is
  inferred from them. No officer is created.
- The immutable `transcripts` table and its triggers are not touched;
  foreign keys, row counts of the six existing tables and the four existing
  triggers are checked before and after.
- Downgrade to `0008` drops the three triggers, the three columns
  (`ALTER TABLE ... DROP COLUMN`, SQLite 3.35 or later) and the two tables.
  It is refused, changing nothing, while any officer or session exists or
  any draft holds an officer reference, and on an older SQLite.
## Processing status (`0010_processing_status`)

- `cases` gains four nullable columns, added with plain `ALTER TABLE ...
  ADD COLUMN` (no table rebuild):
  - `processing_status` (`VARCHAR(16)`): `queued`, `transcribing`,
    `extracting`, `ready` or `failed`. A column CHECK,
    `ck_cases_processing_status_valid`, refuses any other non-NULL value.
    It is added with an explicit statement because Alembic's `add_column`
    does not render column constraints; the text is identical to what
    `create_all()` writes for the model.
  - `processing_error_code` (`VARCHAR(64)`): code of the latest failure.
  - `processing_updated_at` (`DATETIME`, naive UTC): time of the latest
    status change.
  - `processing_attempts` (`INTEGER`): how many times processing started.
- This is the state of background processing (C6), separate from
  `cases.status`, the review workflow, which is not touched. The columns are
  written by `services/pipeline.py` (and its callers: the upload routes, the
  retry endpoint and the startup recovery).
- Existing rows keep every value and get NULL in all four columns ("not
  recorded"), including cases that already have a transcript or entities:
  nothing is inferred.
- Foreign keys, row counts of the eight application tables and the seven
  triggers are checked before and after.
- Downgrade to `0009` drops the four columns with `ALTER TABLE ... DROP
  COLUMN` (SQLite 3.35 or later). It is refused, changing nothing, while any
  case holds a value in any of them (a stored `processing_attempts` of 0
  counts), and on an older SQLite.

## Upload intake (`0011_upload_intake`)

- `cases` gains five nullable columns, added with plain `ALTER TABLE ...
  ADD COLUMN` (no table rebuild). The four constrained ones are added with
  explicit statements whose text is identical to what `create_all()` writes
  for the model:
  - `declared_language` (`VARCHAR(8)`): `hi`, `en` or `mixed`, as declared
    by the officer at upload (CHECK `ck_cases_declared_language_valid`).
    Separate from `cases.language`, the detected language that selects the
    FIR template, which is not touched.
  - `recording_consent_at` (`DATETIME`, naive UTC): when the officer
    confirmed the complainant's consent to the recording.
  - `recording_consent_by` (`UUID`): the signed-in officer who confirmed
    it, set from the session, never from the request. CHECK
    `ck_cases_recording_consent_paired`: it and `recording_consent_at` are
    both NULL or both set.
  - `audio_sha256` (`VARCHAR(64)`): SHA-256 of the original upload as
    accepted; 64 lower-case hex characters (CHECK
    `ck_cases_audio_sha256_valid`).
  - `audio_duration_seconds` (`FLOAT`): duration of the original upload
    measured by ffprobe; positive (CHECK
    `ck_cases_audio_duration_positive`). The 10-minute limit is
    application policy and is not in the schema.
- Triggers `cases_consent_officer_reference_insert` and
  `cases_consent_officer_reference_update`: a non-NULL
  `recording_consent_by` must name an existing officer (a foreign key would
  need a rebuild of `cases`).
- Existing rows keep every value and get NULL in all five columns: no
  consent, declared language, hash or duration is invented.
- Foreign keys, row counts of the eight application tables and the
  triggers are checked before and after.
- Downgrade to `0010` drops the two triggers and then the five columns in
  reverse order (`ALTER TABLE ... DROP COLUMN`, SQLite 3.35 or later). It is
  refused, changing nothing, while any case holds a value in any of them,
  and on an older SQLite.

## Fresh installations

A fresh installation has no database file yet (or an empty database).

```
cd backend
alembic upgrade head
```

This creates the tables and triggers and records the revision in
`alembic_version`.
Running it again changes nothing. Start the application afterwards as usual.

This command is required: the application does not create tables. Started
without it, it refuses to start (the database file does not exist, or has
no `alembic_version`), and creates nothing.

With Docker, run the same command once in the backend container, against the
database on the `backend_data` volume, before the first start:

```
docker compose build
docker compose run --rm backend alembic upgrade head
docker compose up -d
```

There is no automatic migration entrypoint. After an update that adds a
revision, the application refuses to start until the same one-off command
has been run (back up the volume's `casesync.db` first). A volume whose
database was created by an earlier version at startup (tables, but no
`alembic_version`) must be adopted first (below).

## Existing installations (adoption)

An existing database has the tables but no `alembic_version` table.
`alembic upgrade` and `alembic stamp` both **refuse** such a database and
change nothing. This is deliberate: stamping records "this database has the
baseline schema", which must be proven first.

Each installation is adopted separately (local SQLite file, Docker volume,
any PostgreSQL database). Procedure, each step stopping on failure:

1. **Identify the installation.** Confirm which database the command will
   act on (dialect and location), and that it is the intended one.
2. **Verify its schema against the baseline.** Build `0001_baseline` in a
   scratch database of the same dialect and compare schema metadata only
   (tables, columns, types, nullability, keys, foreign keys with their
   `ON DELETE`, indexes, triggers). No application rows are read.
3. **Stop if any difference is found.** Drift is resolved by an explicit,
   reviewed change, never by stamping anyway.
4. **Back up and verify the backup.** With the application stopped, copy the
   database to a protected location outside the repository; record its size
   and SHA-256 and run an integrity check on the copy.
5. **Obtain owner approval** for this installation.
6. **Stamp the baseline.** This writes only the `alembic_version` table; no
   existing table is created, altered or dropped.
7. **Verify the stamped database.** Revision is `0001_baseline`; every other
   table is identical to before.
8. **Upgrade to head** (`alembic upgrade head`), after a fresh verified
   backup and with the application stopped. Then start the application.

`adopt_database.py` performs steps 2, 3, 6 and 7 in one invocation, so the
stamp cannot happen without the checks, and step 8 with its own
verification. The database is always named explicitly:

```
cd backend
python adopt_database.py verify  <database file>
python adopt_database.py stamp   <database file> --expect-sha256 <hex> --backup <backup file>
python adopt_database.py upgrade <database file>
```

`stamp` refuses unless the file's checksum is the reviewed one, the backup
exists and is itself a sound baseline database, and the database verifies
against the baseline at that moment. It reports schema differences and
counts only, never rows. The migration environment allows stamping an
unmanaged database only when the calling code sets
`config.attributes["baseline_verified"] = True`, which this tool does after
all checks have passed and which cannot be done from the `alembic` command
line.

## Startup schema check

Application startup (`main.py`, lifespan) calls
`verify_schema_revision()` (`database.py`). It replaced `init_db()` /
`create_all()`, which created missing tables and never altered existing
ones, and so could leave an un-migrated database in a hybrid state that no
revision describes.

- The required revision is the single head of the scripts in `versions/`,
  read with Alembic's `ScriptDirectory` from `alembic.ini` (no hard-coded
  value; nothing to update when a revision is added). More than one head
  is a configuration error, reported before the database is opened.
- For a file-based SQLite URL, a database file that does not exist is
  refused before connecting, so no empty file is created.
- Then it reads `alembic_version` on the application's engine (read-only
  SELECT and PRAGMA queries only), and starts only if the table holds exactly one row equal
  to the head. It refuses, naming the required revision and what to do, when
  the table is missing, empty, holds several rows or a malformed value, or
  names an earlier revision or one these scripts do not contain.
- It never creates, migrates or repairs anything. Connection errors
  (database unavailable or locked) stop startup too.
- These refusals (`SchemaRevisionError`) are logged and shown with their
  text, which holds only fixed text, revision IDs and counts. Any other
  error is logged as type and code location only, never its message, which
  may contain the URL.

The test suite builds its temporary database with `alembic upgrade head`
(`tests/conftest.py`); `tests/test_schema_revision_check.py` covers each case.
`drop_db()` (`drop_all()`) is unchanged and has no caller.

## Rules for new revisions

- One revision per reviewed schema change; revision IDs continue the
  sequence (`0002_...`, `0003_...`) and are at most 32 characters.
- Review autogenerated operations before accepting them. On SQLite,
  autogenerate reports the `UUID` columns as changed type (SQLite reflects
  them as `NUMERIC`); that report is an artefact, not a change.
- On SQLite a migration runs in one transaction: if it fails, nothing of it
  remains. Take a verified backup before migrating a database with data
  regardless.
- Downgrading below the baseline drops all tables and is refused while any
  of them contains data.
