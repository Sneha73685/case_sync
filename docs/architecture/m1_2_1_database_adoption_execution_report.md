# M1.2.1 — Existing Database Adoption, Checkpoint B (Execution)

> **Historical report.** Note added 2026-11-20. This records the adoption
> carried out on 2026-11-15 and is kept as written. The local database has
> since been upgraded further, to `0007_rejection_reason`; that history is in
> [`backend/migrations/README.md`](../../backend/migrations/README.md). Current
> state: [`phase3_baseline.md`](phase3_baseline.md).

| | |
|---|---|
| Date | 2026-11-15 |
| Target | `backend/casesync.db` (local SQLite) |
| Authorisation | Owner-approved: stamp at `0001_baseline`, upgrade to `0002_transcript_versions` |
| Result | **Completed.** The database is at revision `0002_transcript_versions`; all checks passed |
| Preparation | `docs/architecture/m1_2_1_database_adoption_report.md` (Checkpoint A) |

This report contains schema metadata, checksums and aggregate counts only.
No transcript text, identifier or other application record appears in it.

## 1. Precondition verification (before any change)

| Check | Result |
|---|---|
| Target exists | Yes |
| Target SHA-256 equals the reviewed value `7ea2b1fd…dd53c7e24` | Yes |
| Backup exists: `~/CaseSync-Backups/casesync-pre-adoption-20261115-225553.db` | Yes |
| Backup SHA-256 equals `11e98fdf…200187eb` | Yes |
| Backup: `integrity_check` | `ok` |
| Backup: `foreign_key_check` | 0 violations |
| Backup: schema | Exactly `0001_baseline` |
| Target: `integrity_check` | `ok` |
| Target: `foreign_key_check` | 0 violations |
| Target: schema versus a fresh build of `0001_baseline` | No differences; no unexpected objects |
| Target: `alembic_version` table | Absent (not stamped, not partially migrated) |
| Sidecar files (`-wal`, `-shm`, `-journal`); processes holding the file | None |
| Target content equals backup content (per-table row digests, see section 7) | Yes, all four tables |

**Rehearsal.** Before the real run, the complete procedure (stamp, upgrade,
verification) was run on a temporary copy of the target in a private
scratch directory. It succeeded and preserved content. The copy was deleted
afterwards. The backup file was only read.

## 2. Support code added

`backend/adopt_database.py` (with `backend/tests/test_adopt_database.py`,
19 tests on disposable databases). It names the database explicitly, never
taking it from application settings, and provides:

- `verify`: integrity, foreign keys and exact schema comparison against a
  fresh build of `0001_baseline`.
- `stamp`: refuses unless the file's checksum is the reviewed one, the
  backup is itself a sound baseline database, and the target verifies at
  that moment. Only then does it set `baseline_verified` and stamp. The
  verification hook in `migrations/env.py` was not changed or weakened.
- `upgrade`: `alembic upgrade head` through the existing migration
  environment, followed by integrity checks and an exact schema comparison
  against a fresh build of head.

No migration SQL was reproduced by hand, and `create_all()` was not run
against the target.

## 3. Stamping result

`python adopt_database.py stamp … --expect-sha256 … --backup …` succeeded.

| Check after stamping | Result |
|---|---|
| `alembic_version` | `0001_baseline` |
| Objects added | The `alembic_version` table only |
| Four original tables and seven named indexes | Present, definitions unchanged (no differences versus the baseline) |
| `integrity_check` / `foreign_key_check` | `ok` / 0 violations |
| Content (row digests of all four tables) | Unchanged |

## 4. Upgrade result

`python adopt_database.py upgrade …` ran `0002_transcript_versions` in the
existing migration environment (single transaction, foreign-key enforcement
off during the rebuild, the migration's own pre- and post-checks active).
It completed without error.

**Final Alembic revision: `0002_transcript_versions`.**

## 5. Schema verification

| Check | Result |
|---|---|
| Tables | `cases`, `transcripts`, `entities`, `fir_drafts`, `alembic_version` |
| Target schema versus a fresh database built by the migrations to head | No differences (every object's DDL, columns, foreign keys, indexes) |
| Target schema versus the current SQLAlchemy models (`create_all()` on a scratch file) | Same objects; same columns, foreign keys and indexes for every table; identical trigger DDL |
| `cases`, `entities`, `fir_drafts` | DDL and indexes identical to the baseline |

`transcripts` columns after the upgrade: `id` UUID NOT NULL, `case_id` UUID
NOT NULL, `version_number` INTEGER NOT NULL, `parent_version_id` UUID,
`origin` VARCHAR(32) NOT NULL, `text` TEXT NOT NULL, `audio_filename`
VARCHAR(255), `duration_seconds` VARCHAR(50), `asr_metadata` JSON,
`author_label` VARCHAR(255), `identity_assurance` VARCHAR(32),
`correction_reason` TEXT, `created_at` DATETIME NOT NULL. The declared
`UUID` type was preserved.

Constraints present: `uq_transcripts_case_id_version_number`,
`fk_transcripts_parent_version_id` (`ON DELETE RESTRICT`), the existing
`case_id` foreign key (`ON DELETE CASCADE`), and the ten CHECK constraints
(`ck_transcripts_version_number_positive`, `…_origin_valid`,
`…_correction_has_parent`, `…_only_first_version_has_no_parent`,
`…_later_versions_are_corrections`, `…_not_its_own_parent`,
`…_identity_assurance_valid`, `…_identity_assurance_on_corrections_only`,
`…_author_fields_on_corrections_only`,
`…_asr_metadata_on_asr_original_only`).

Indexes on `transcripts`: `ix_transcripts_id`, `ix_transcripts_case_id`
(now non-unique), `ix_transcripts_parent_version_id`.

## 6. Trigger, foreign-key and integrity verification

| Check | Result |
|---|---|
| `transcripts_reject_update` | Present |
| `transcripts_reject_replace` | Present |
| `transcripts_parent_is_previous_version` | Present |
| Other triggers; any DELETE trigger | None |
| `PRAGMA foreign_key_check` | 0 violations |
| `PRAGMA integrity_check` | `ok` |
| Foreign-key enforcement on an application connection to this database (`database.py` engine, read-only query) | `PRAGMA foreign_keys` = 1 |

The triggers were verified by presence and by their DDL being identical to
the tested definitions. They were not exercised against the real database,
because doing so would mean attempting writes on real rows; their behaviour
is covered by the test suite on disposable databases.

## 7. Legacy classification and content preservation (aggregates only)

| Table | Rows before | Rows after |
|---|---|---|
| `cases` | 3 | 3 |
| `transcripts` | 3 | 3 |
| `entities` | 3 | 3 |
| `fir_drafts` | 3 | 3 |

Transcript classification after the upgrade:

| `origin` | `version_number` | parent | ASR metadata | author label | identity assurance | reason | rows |
|---|---|---|---|---|---|---|---|
| `LEGACY_UNVERSIONED` | 1 | none | none | none | none | none | 3 |

No row is `ASR_ORIGINAL` or `HUMAN_CORRECTION`. No metadata or authorship
was invented.

**Content preservation.** For each table a SHA-256 digest was computed over
all rows in identifier order (value and storage type of every pre-existing
column), without displaying any value. For `transcripts` the digest covers
`id`, `case_id`, `text`, `audio_filename`, `duration_seconds` and
`created_at`. The digests of the migrated target equal those taken before
the change and those of the backup, for all four tables. Transcript text
and identifiers are therefore unchanged.

## 8. File state

| File | SHA-256 | Size | Modified |
|---|---|---|---|
| `backend/casesync.db` before | `7ea2b1fd112c468b71c9a811d3c16b4baa45c1823123f2517467382dd53c7e24` | 90112 | 2026-05-07 00:20:34 |
| `backend/casesync.db` after stamping | `c461aef7329114f0cc198a400585136574588d054d236c61ebdecaaf920dbb07` | — | — |
| `backend/casesync.db` final | `0016bde2de387de006027b9375617302f1575132d52d60288b3408e454f3f4ad` | 118784 | 2026-11-15 23:09:52 |
| Backup (unchanged) | `11e98fdf397091b1852c0709630e1490b547dd544773eaf835e7ef74200187eb` | 90112 | 2026-11-15 22:55 |

No sidecar file remains. The final checksum was taken after all
verification, and again after the regression run: unchanged.

## 9. Regression test results

Full backend suite, on its own disposable test database (the suite never
opens `backend/casesync.db`, and asserts this for every test):

| Passed | Failed | Skipped | Errors |
|---|---|---|---|
| 286 | 0 | 0 | 0 |

498 warnings, all pre-existing deprecation notices and none from the
migration work: `datetime.utcnow()` (SQLAlchemy column defaults in the
models), `declarative_base()` (SQLAlchemy 2.0), class-based Pydantic
`Config`, and a pytest/anyio plugin notice.

No application operation that creates, edits or deletes a real case was
performed. The application was not started against the real database.

## 10. Limitations and warnings

1. **Rollback path.** `0002` can be downgraded only while every transcript
   is a version-1 legacy row. Once the application stores a new transcript,
   the only way back is the backup, which would lose anything stored since.
   The backup should be kept until the migrated application has been
   checked by a person. No retention period is set for it.
2. **The backup is pre-migration.** It matches the old code, not the
   current code. Restoring it means repeating the adoption.
3. **Startup still calls `create_all()`** and does not check the revision.
   On this database it changes nothing (all tables exist). The strict
   startup check remains a separate, later step.
4. **Application not exercised on real data.** Schema, integrity and
   content were verified; the running application was not pointed at this
   database. The routes still assume one transcript per case, which holds.
5. **`PUT /api/upload/transcript/{case_id}` returns 501** until the
   correction API (M1.3) exists.
6. **File permissions.** `backend/casesync.db` is world-readable
   (`-rw-r--r--`), as it was before. Not changed.
7. **Other installations untouched and still unadopted:** the Docker
   `backend_data` volume and the local PostgreSQL installation. Neither was
   accessed. PostgreSQL cannot run `0002` (SQLite-only).
8. **Configuration.** `.env` was not opened; the target was named by
   explicit path. That this file is the application's effective database
   rests on the earlier configuration check.
9. **Small data set.** Three rows per table. The procedure was verified on
   this database and on synthetic test data only.

## 11. Final state

`backend/casesync.db` is managed by Alembic at `0002_transcript_versions`,
with all existing transcripts classified `LEGACY_UNVERSIONED` version 1,
content unchanged, three immutability triggers in place, and integrity and
foreign-key checks clean. M1.3 was not started.
