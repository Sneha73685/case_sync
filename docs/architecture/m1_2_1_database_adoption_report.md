# M1.2.1 — Existing Database Adoption, Checkpoint A (Preparation)

> **Historical report, superseded.** Note added 2026-11-20. This records the
> preparation of 2026-11-15 and is kept as written. The adoption it prepared
> was completed (Checkpoint B,
> [`m1_2_1_database_adoption_execution_report.md`](m1_2_1_database_adoption_execution_report.md)).
> Current state: [`phase3_baseline.md`](phase3_baseline.md).

| | |
|---|---|
| Date | 2026-11-15 |
| Scope | Preparation only: read-only inspection, integrity checks, baseline comparison, verified backup |
| Target | `backend/casesync.db` |
| Result | **READY FOR OWNER REVIEW** |
| Not done | No stamp, no migration, no change of any kind to the target. Checkpoint B was not started |

This report contains schema metadata and aggregate results only. No
application record, transcript, case detail, entity, FIR content or personal
information was read for display, and none appears here.

## 1. Target database identification

| Item | Finding |
|---|---|
| Path | `backend/casesync.db` (repository-relative) |
| Dialect | SQLite |
| Why this is the effective local database | Established in the earlier configuration check (plan section 3.5): the backend's configuration resolves to a SQLite file of this name relative to `backend/`, the same as the code default. `backend/.env` was **not opened** for this checkpoint; its modification time (2026-05-07) is unchanged since before that check, so the earlier finding still applies. No `DATABASE_URL` environment variable was set in the inspecting shell |
| Other installations | The Docker `backend_data` volume and the local PostgreSQL installation were not accessed. PostgreSQL was not running |
| Processes holding the file open | None found at inspection time |

## 2. Original database metadata (before)

| Item | Value |
|---|---|
| Size | 90112 bytes (22 pages of 4096 bytes) |
| Modification time | 2026-05-07 00:20:34 (local) |
| SHA-256 | `7ea2b1fd112c468b71c9a811d3c16b4baa45c1823123f2517467382dd53c7e24` |
| Journal mode | `delete` |
| Sidecar files (`-wal`, `-shm`, `-journal`) | None |
| `PRAGMA integrity_check` | `ok` |
| `alembic_version` table | Absent (unmanaged database, as expected) |
| `user_version` | 0 |
| File permissions | `-rw-r--r--` (see limitations) |

All access used read-only SQLite connections (`file:…?mode=ro`).

## 3. Schema inspection

Sources: `sqlite_master`, `PRAGMA table_info`, `foreign_key_list`,
`index_list`, `index_info`.

Objects: 4 tables, 11 indexes (7 named, 4 automatic primary-key indexes), no
triggers, no views.

| Table | Columns (declared type; `*` = NOT NULL) |
|---|---|
| `cases` | `id` UUID* (PK), `language` VARCHAR(7)*, `status` VARCHAR(8)*, `created_at` DATETIME*, `updated_at` DATETIME* |
| `transcripts` | `id` UUID* (PK), `case_id` UUID*, `text` TEXT*, `audio_filename` VARCHAR(255), `duration_seconds` VARCHAR(50), `created_at` DATETIME* |
| `entities` | `id` UUID* (PK), `case_id` UUID*, `person_names` JSON*, `locations` JSON*, `dates` JSON*, `incident` TEXT, `raw_entities` JSON, `created_at` DATETIME*, `updated_at` DATETIME* |
| `fir_drafts` | `id` UUID* (PK), `case_id` UUID*, `content` TEXT*, `status` VARCHAR(8)*, `officer_notes` TEXT, `reviewed_by` VARCHAR(255), `approved_by` VARCHAR(255), `created_at` DATETIME*, `updated_at` DATETIME* |

No column has a default. Foreign keys: `transcripts.case_id`,
`entities.case_id` and `fir_drafts.case_id` each reference `cases(id)` with
`ON DELETE CASCADE`. Named indexes: `ix_<table>_id` (non-unique) on every
table; `ix_<table>_case_id` (UNIQUE) on the three child tables.

## 4. Baseline compatibility

**Method.** A disposable reference database was built in a temporary
directory outside the repository by running the frozen `0001_baseline`
migration (and nothing later) against an empty SQLite file. The target and
the reference were then compared, excluding the reference's
`alembic_version` table:

- every `sqlite_master` entry: object type, name and exact DDL text;
- `table_info` per table: column order, names, declared types, nullability,
  defaults, primary keys;
- `foreign_key_list` per table: columns, referenced table and column,
  `ON DELETE` / `ON UPDATE` actions;
- `index_list` and `index_info`: index names, uniqueness, origin, columns.

**Result: no differences.** The target's schema is identical to what
`0001_baseline` creates, down to the DDL text. No data was compared.

## 5. Foreign-key integrity

`PRAGMA foreign_key_check` on the target: **no violations (count 0)**.

Foreign-key enforcement has never been on for this database, so this is the
first time these relationships were checked. Nothing was repaired; nothing
needed repair.

## 6. Backup

| Item | Value |
|---|---|
| Location | `~/CaseSync-Backups/casesync-pre-adoption-20261115-225553.db` (outside the repository) |
| Method | SQLite online backup API, from a read-only connection to the source. The application was not stopped or touched |
| Overwrite protection | The file was created exclusively (creation fails if the name exists). The existing folder `~/CaseSync-Backups/c1-baseline-20261111` was not touched |
| Permissions | Directory `0700`, file `0600` (owner only) |
| Size | 90112 bytes |
| SHA-256 | `11e98fdf397091b1852c0709630e1490b547dd544773eaf835e7ef74200187eb` |

**Independent verification** (backup reopened read-only):

| Check | Result |
|---|---|
| Exists, non-empty, restrictive permissions | Yes |
| `PRAGMA integrity_check` | `ok` |
| `PRAGMA foreign_key_check` | 0 violations |
| Schema versus the original | No differences (same comparison as section 4) |
| Schema versus `0001_baseline` | No differences |
| Table and schema-object counts | 4 tables, 11 indexes in both |
| Page size and page count | 4096 and 22 in both |

**Why the backup's checksum differs from the original's.** The two files
have the same length and differ in exactly 4 bytes, at offsets 27, 43, 95
and 99. All four lie inside SQLite's 100-byte file header, in the
change-counter, schema-cookie, "version valid for" and library-version
fields, which the backup API rewrites. Every byte after the header, which
is where all tables and rows are stored, is identical. The backup is
therefore a complete copy of the content but not a byte-for-byte copy of
the file. Row counts were not queried; the byte comparison makes that
unnecessary.

## 7. Original database unchanged

| Item | Before | After inspection and backup |
|---|---|---|
| SHA-256 | `7ea2b1fd…dd53c7e24` | identical |
| Size | 90112 | 90112 |
| Modification time | 2026-05-07 00:20:34 | identical (compared to the nanosecond) |
| Sidecar files | None | None |

The checksums match, so the original file is byte-for-byte unchanged.

## 8. Limitations

1. **Configuration not re-read.** `.env` was not opened in this checkpoint;
   identification relies on the earlier authorised check plus unchanged
   file metadata. An override set only in some other terminal session
   cannot be ruled out from here.
2. **Point in time.** The file has not been written since 2026-05-07, and
   no process had it open. If the application is run against it before
   Checkpoint B, these results and the backup become stale and the
   preparation must be repeated. Note that the current code cannot use
   this database for transcripts until it is migrated (the models expect
   the `0002` schema), and that application start-up still runs
   `create_all()`, which would not alter existing tables here.
3. **Content was verified by bytes, not by reading it.** Whether the
   database contains any rows was deliberately not checked.
4. **Schema-level compatibility only.** A matching schema says nothing
   about the values stored. `0002_transcript_versions` runs its own checks
   when executed (foreign keys, one transcript per case, exact copy) and
   rolls back if any fails.
5. **The original file is world-readable** (`-rw-r--r--`). This was
   observed, not changed. The backup is owner-only.
6. **The backup holds the same sensitive content as the original** and
   needs the same care. No retention period is set for it.
7. **Other installations** (Docker volume, PostgreSQL) were not examined
   and are not covered by this report.
8. **Verify-then-stamp command.** The repository still has no command that
   performs verification and stamping together; this checkpoint performed
   the verification with a one-off script kept outside the repository.

## 9. Preparation decision

**READY FOR OWNER REVIEW.**

- Schema identical to `0001_baseline`.
- Zero foreign-key violations; integrity check `ok`.
- Verified backup exists outside the repository.
- Original database byte-for-byte unchanged.

Nothing was stamped or migrated. Checkpoint B (stamping `0001_baseline`,
then upgrading to head) requires separate owner approval, and should be
preceded by confirming that the original's SHA-256 still equals the value
in section 2.
