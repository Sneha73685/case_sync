# M1.3 — Versioned Transcript APIs: Implementation Report

> **Historical report.** Note added 2026-11-20. This records the M1.3
> implementation of 2026-11-15; its file list and test results (including the
> suite size) describe that point in time and are kept as written. The code
> and the test suite have grown since. Current state:
> [`phase3_baseline.md`](phase3_baseline.md).

| | |
|---|---|
| Date | 2026-11-15 |
| Branch | `release/v1` (no Git command was run; nothing committed) |
| Result | Implemented and tested. Full backend suite: **364 passed, 0 failed, 0 skipped** |
| Schema | No migration added. `0001_baseline` and `0002_transcript_versions` were not altered |
| Real database | Not connected to or modified. SHA-256 before and after: `0016bde2de387de006027b9375617302f1575132d52d60288b3408e454f3f4ad` |

## 1. Files changed

| File | Change |
|---|---|
| `backend/services/transcript_versions.py` | **New.** Current-version and history lookups, the ASR metadata allowlist, the response builder, and `create_correction` |
| `backend/routes/upload.py` | Upload stores allowlisted `asr_metadata` and returns the version identity; `GET /transcript/{case_id}` is version-aware; new `GET /transcript/{case_id}/versions`; `PUT /transcript/{case_id}` creates a version (replaces the interim 501) |
| `backend/routes/review.py` | Case detail returns the current version |
| `backend/routes/ner.py` | One line: the stored-transcript lookup now selects the current version. Extraction logic untouched |
| `backend/schemas/schemas.py` | `TranscriptResponse` gains optional version fields; new `TranscriptVersionListResponse`; `AudioUploadResponse` gains `transcript_id`, `transcript_version` |
| `backend/services/whisper_service.py` | Four additive keys in the transcription result: `model`, `requested_language`, `reported_language`, `request_options`. No existing key changed |
| `backend/tests/test_transcript_api.py` | **New.** 78 tests |
| `backend/tests/test_transcript_versions.py` | One M1.2 test updated: the old text-only edit request now returns 422 instead of 501 (still changes nothing) |
| `backend/tests/test_privacy.py` | `author_label`, `reason`, `correction_reason` added to the names that must never be URL parameters |
| `docs/architecture/m1_transcript_versioning_plan.md` | Implemented contract recorded in section 13 |

Not changed: models, migrations, `database.py`, `main.py`, FIR and PDF
code, the NER service, the frontend, configuration.

## 2. What was found (Phase 1)

| Question | Finding |
|---|---|
| Original creation | `upload_audio` created version 1 as `ASR_ORIGINAL` (since M1.2) but stored no ASR metadata |
| Retrieval | `get_transcript` and the case-detail route returned an unordered `.first()` |
| Correction endpoint | `PUT /transcript/{case_id}` returned 501 |
| Unordered first-transcript lookups | Four: `routes/upload.py` (get and put), `routes/review.py` (case detail), `routes/ner.py` (extraction). `routes/fir.py` and `routes/pdf.py` do not read transcripts. `Case.transcript` (ORM property) already returned the highest version |
| Conventions | Path `case_id` as string validated to UUID (400 on failure); `HTTPException` with a constant string `detail`; form fields for transcript text; unexpected failures through `internal_error`; rollback before responding |
| Constraints (verified in `0002` and the model) | `origin` ∈ {`ASR_ORIGINAL`, `HUMAN_CORRECTION`, `LEGACY_UNVERSIONED`}; `identity_assurance` is NULL or `UNAUTHENTICATED`, and non-NULL exactly on corrections; `author_label` (≤ 255) and `correction_reason` only on corrections; `asr_metadata` only on `ASR_ORIGINAL`; `UNIQUE (case_id, version_number)`; parent must be the previous version of the same case; no update, no replace |

A project rule shaped one design choice: existing tests forbid building a
response from a caught exception object. The correction service therefore
reports "stale" as a return value, not as an exception carrying the
current version.

## 3. API implementation summary

All paths are under `/api/upload`.

### `POST /audio` — original transcript (workflow unchanged)

Stores version 1: `origin = ASR_ORIGINAL`, no parent, no author label, no
identity assurance, and `asr_metadata` built from an allowlist. This is the
only code path that writes `ASR_ORIGINAL`. Each upload creates a new case,
so it cannot overwrite an existing transcript; the database triggers would
refuse it in any case. Response: existing fields plus `transcript_id` and
`transcript_version`.

**ASR metadata allowlist.** Built by copying permitted keys, never by
filtering a larger object:

| Stored key | From the service result | Accepted |
|---|---|---|
| `engine` | `service` | text ≤ 50 |
| `model` | `model` | text ≤ 100 |
| `requested_language` | `requested_language` | text ≤ 20, or null (auto-detect) |
| `reported_language` | `reported_language` | text ≤ 20 |
| `confidence` | `confidence` | number |
| `duration_seconds` | `duration` | number |
| `word_count` | `word_count` | integer |
| `request_options` | `request_options` | only `smart_format`, `punctuate`, `diarize`, `utterances`, `language`, `detect_language`, `mip_opt_out`; boolean or text ≤ 20 |

Anything else is dropped, as is a value of the wrong type or length (not
converted). Credentials, headers, URLs, the transcript text, word-level
output, the raw engine response and request identifiers are never stored.

### `GET /transcript/{case_id}` — current or specific version

Returns the current version; `?version=<n>` returns that version. Unknown
version → 404; `version` below 1 → 422.

### `GET /transcript/{case_id}/versions` — history

```
{ "case_id": …, "current_version": 3, "total": 3,
  "versions": [ <version 1>, <version 2>, <version 3> ] }
```

Ascending by `version_number`. Each entry has the full transcript response
below, so origin, parent, timestamp, attribution and `is_current` are
explicit for every version.

### `PUT /transcript/{case_id}` — human correction

Form fields (request body):

| Field | Required | Rule |
|---|---|---|
| `text` | yes | Not blank. Stored exactly as submitted |
| `base_version` | yes | Integer ≥ 1: the version the correction was based on |
| `author_label` | no | ≤ 255 characters. Free text, not an identity. Blank → not stored |
| `reason` | no | ≤ 2000 characters. Blank → not stored |

The server sets `version_number` (current + 1), `parent_version_id` (the
current version), `origin = HUMAN_CORRECTION` and `identity_assurance =
UNAUTHENTICATED`. None of these can be supplied by the client; extra form
fields are ignored.

| Situation | Response | Stored |
|---|---|---|
| New text on the current version | 200, new version, `version_created: true` | One new row |
| Text exactly equal to the current text | 200, unchanged current version, `version_created: false` | Nothing |
| `base_version` not current (behind or ahead) | 409, header `X-Current-Transcript-Version: <n>`, fixed message | Nothing |
| Lost a race with another correction | 409, same header | Nothing |
| Missing/invalid `base_version`, blank or missing `text`, over-long label/reason | 422 | Nothing |
| No transcript for the case | 404 `Transcript not found` | Nothing |
| Malformed case ID | 400 `Invalid case ID format` | Nothing |
| Unexpected failure | 500, generic message | Nothing (rolled back) |

### Transcript response

Original fields, unchanged: `id`, `case_id`, `text`, `audio_filename`,
`duration_seconds`, `created_at`.

Added: `version_number`, `origin`, `parent_version_id`, `is_current`,
`author_label`, `identity_assurance`, `correction_reason`, `asr_metadata`,
`version_created` (set on correction responses only).

`audio_filename` and `duration_seconds` are stored on version 1 only and
are repeated on every version's response, so those fields do not go empty
after a correction.

### Other routes

- `GET /api/review/case/{case_id}`: `transcript` is the current version,
  with the same added fields.
- `POST /api/ner/extract/{case_id}`: reads the current version's text.

## 4. Database interaction and transaction behaviour

- **Current version** is always `ORDER BY version_number DESC LIMIT 1` for
  the case (`get_current_transcript`). No route queries `Transcript`
  directly; a test fails if one does.
- **A correction is one INSERT and one COMMIT.** No existing row is
  touched. The ORM guard and the update trigger would reject it otherwise.
- **Order of checks:** transcript exists → `base_version` is current →
  text differs from the current text → insert.
- **Identity** is `text == current.text` on the strings as received and as
  stored. No trimming or normalisation on either side.
- **Concurrency.** Two requests that both read version *n* both try to
  insert *n + 1*. `UNIQUE (case_id, version_number)`, fronted by the
  `transcripts_reject_replace` trigger, lets exactly one commit. The other
  gets an integrity error, rolls back, re-reads the current version and
  returns 409. An integrity error that is *not* explained by a newer
  version is not disguised as a conflict: it surfaces as a generic 500.
  Within one server process this race does not normally arise at all: the
  correction handler has no `await` between its version check and its
  commit, so requests on one event loop run it one after another. The
  database constraint is what protects a deployment with several worker
  processes. How far this is tested is set out in section 5.
- **Rollback.** Every failure path rolls back before responding; errors go
  through `internal_error`, so no exception text reaches the client or the
  log.
- **Reads change nothing** (tested by comparing stored rows before and
  after).
- **Deletion** is unchanged: deleting a case removes all versions.

## 5. Test coverage and results

`backend/tests/test_transcript_api.py`: 78 tests, all passing, on the
suite's disposable database with a fake speech service.

| Required item | Covered by |
|---|---|
| 1–3 Original creation, version 1, parentless | `test_upload_creates_the_original_as_version_one`, `…no_author_and_no_identity_assurance`, `…second_upload_never_touches…` |
| 4 ASR metadata allowlisting | `…stores_the_allowlisted_asr_metadata`, `…never_stores_anything_off_the_allowlist`, `…minimal_service_result…`, `…returns_none_when_nothing_is_permitted`, `test_speech_service_reports_execution_metadata_without_credentials`, `test_history_exposes_only_allowlisted_asr_metadata` |
| 5–7 Correction creates v2, parent link, origin, unauthenticated | `test_correction_creates_version_two`, `…linked_to_its_parent`, `…recorded_as_unauthenticated`, `…client_cannot_supply_identity_origin_or_version_claims`, `…no_response_field_claims_verification` |
| 8–9 Immutability of original and earlier corrections | `test_original_is_unchanged_by_corrections`, `…earlier_correction_is_unchanged…` |
| 10 Version 3 from version 2 | `test_version_three_is_made_from_version_two` |
| 11 Ordered history | `test_history_lists_every_version_in_ascending_order` and three more |
| 12 Current-version selection | `test_transcript_endpoint_returns_the_current_version`, `…specific_version…`, `…does_not_depend_on_insertion_or_storage_order` |
| 13–14 Legacy retrieval, never relabelled | three legacy tests |
| 15 Missing expected version | `test_missing_expected_version_is_rejected`, `…invalid_expected_version…` (5 values) |
| 16 Stale 409 | `test_stale_version_is_rejected_with_409_and_stores_nothing`, `…ahead_of_the_current_one…`, `…conflict_response_contains_no_transcript_text` |
| 17 Identical correction | six tests, including whitespace, case and Unicode-form variants that *do* create a version |
| 18–19 Cross-case and invalid relationships | `…another_cases_version_number…`, `…parent_from_another_case_is_rejected_by_the_database`, six invalid combinations |
| 20 Concurrency | Two distinct tests with different coverage; see "Concurrency tests" below |
| 21 Response compatibility | `test_existing_transcript_fields_are_unchanged`, `…case_detail_keeps_its_structure`, `…other_read_only_endpoints_are_unaffected`, `…upload_response_keeps_its_existing_fields` |
| 22 Nonexistent cases and transcripts | `test_unknown_case_returns_404_everywhere`, `…malformed_case_id…`, `…case_without_a_transcript` |
| Former unordered lookups | transcript, case detail and extraction each tested after corrections; static check that no route queries `Transcript` |

Also covered: text stored exactly as submitted; blank and over-long input;
no transcript text, label or reason in logs or in conflict responses;
generic 500 on database failure; deletion of a corrected case; the OpenAPI
description of the new operations.

### Concurrency tests (corrected 2026-11-16)

An earlier version of this report described the threaded test as "six real
threads against the API", implying database-level concurrency. That was an
overstatement. The two tests cover different things:

| Test | What it does | What it demonstrates | What it does not demonstrate |
|---|---|---|---|
| `test_simultaneous_corrections_produce_exactly_one_new_version` | Six threads each send a correction based on version 1 through the single test client. Result: one 200, five 409 | **Sequential stale-version rejection.** All six requests go through one test-client event loop, and the handler has no `await` between its initial version check and its commit, so the handlers execute one after another. The first stores version 2; each of the others is refused by the up-front `base_version` check | Simultaneous database-level concurrency. The `IntegrityError` branch is not reached. Despite its name, this is not a race test |
| `test_correction_lost_to_a_concurrent_request_is_reported_as_stale` | Deterministic interleaving. A second, independent `SessionLocal` session on its own connection commits a competing version 2 *between* the first session's read of version 1 and its write | **The actual conflict-handling branch.** The first session's insert is refused by the database (`UNIQUE (case_id, version_number)` / `transcripts_reject_replace`), raising `IntegrityError`; the code rolls back, re-reads the current version and reports "stale" with nothing stored | Truly simultaneous writers: the interleaving is forced at one chosen point, in one thread |

Together they show that a stale request is refused and that the database
refuses a competing version when the application check has already been
passed. Neither test runs independent database writers at the same time.

**Full backend suite: 364 passed, 0 failed, 0 skipped** (286 before this
milestone). Warnings are the existing library deprecation notices. The
threaded test was repeated six times without a failure; given the above,
that repetition shows stability of the sequential behaviour, not of a
race.

## 6. Compatibility assessment

| Consumer | Effect |
|---|---|
| Upload page (`POST /audio`) | None. Existing response fields unchanged; two added |
| Review page (`GET /api/review/case/{id}`, reads `transcript.text`) | None. `transcript.text` is now the current version's text |
| `GET /transcript/{case_id}` | Same six fields; nine added. `id` is the version's ID and therefore differs after a correction; no frontend code reads it |
| Entities, FIR draft, PDF, status, stats, case list | Unchanged |
| `PUT /transcript/{case_id}` with `text` only | **Breaking by owner decision** (parent version is mandatory): returns 422. Before M1.2 it overwrote the text; between M1.2 and M1.3 it returned 501. The only in-repository caller is the unused helper `updateTranscript` in `frontend/src/api/api.js`; no page calls it |
| Existing data | Legacy transcripts read and correct normally and keep `LEGACY_UNVERSIONED` |

No frontend file was changed.

## 7. Known limitations and unresolved decisions

1. **No authentication.** Every correction is `UNAUTHENTICATED`.
   `author_label` is unverified free text and may be omitted, so a
   correction can be entirely anonymous. Whether a label should be
   required is an owner decision; the approved decisions did not require
   it.
2. **Corrections are allowed at any case status**, including APPROVED, as
   before. Blocking is a workflow rule for M2.
3. **A correction does not refresh anything downstream.** Entities and the
   FIR draft stay as they were; nothing yet records which version they were
   derived from. That is M1.4.
4. **Extraction still accepts request-supplied text** (`ner.py`), which is
   stored nowhere. Left untouched because the extraction pipeline belongs
   to M1.4.
5. **The frontend cannot make corrections yet.** `updateTranscript` in
   `api.js` must send `base_version` when a correction screen is built.
6. **Conflict detail is a fixed message.** The current version number is in
   the `X-Current-Transcript-Version` header, not in the body, because the
   project's rules keep error details constant. If the frontend is served
   from another origin, that header must be listed in CORS exposed headers
   to be readable from browser code; not configured here.
7. **Text size is not capped** for corrections (as before for the old
   endpoint).
8. **History returns full text for every version** in one response; no
   pagination. Fine at the current scale.
9. **`reported_language` and the other new metadata** come from the real
   speech service only when it runs; this was verified with a fake HTTP
   session, never against the real service.
10. **Carried forward, unchanged:** startup still uses `create_all()` and
    does not check the Alembic revision; the Docker and PostgreSQL
    installations are not adopted; `0002` is SQLite-only.

### Audit findings (read-only review, 2026-11-16)

None blocks M1.3. No code or test was changed in response; these are
recorded for follow-up.

| # | Finding | Detail | Effect |
|---|---|---|---|
| A-1 | Non-finite ASR metadata floats are not rejected | `_permitted` in `services/transcript_versions.py` accepts `NaN` and infinity for `confidence` and `duration_seconds` | Such a value would be stored and would then fail JSON serialization on every later read of that transcript (500). Not expected from the engine; unguarded and untested |
| A-2 | Case deletion during a correction can produce a 500 | If the case is deleted between the correction's read and its insert, the insert fails on the foreign key, the re-read finds no transcript, and the error is re-raised | 500 where 404 would be accurate. Nothing is stored; no data is affected |
| A-3 | Blank-text 422 has a different shape from standard validation errors | The blank-text check returns `detail` as a string; FastAPI's own validation errors (missing `base_version`, over-long label) return `detail` as a list | A client parsing 422 bodies must handle both shapes |
| A-4 | Unexplained `IntegrityError` handling has no dedicated test | In `create_correction`, an `IntegrityError` that is not explained by a newer version is re-raised and becomes a generic 500. The branch is reached by A-2 but by no test | Behaviour is as designed but unverified |
| A-5 | Truly simultaneous independent database writers remain untested | See "Concurrency tests" in section 5 | Protection for multi-worker deployments rests on the database constraint and trigger, which are tested individually (M1.2) and through one forced interleaving, not under real parallel load |
| A-6 | Very large correction text has no explicit size limit | `text` is accepted at any length (as the previous endpoint did); only `author_label` and `reason` are capped | Request size is bounded only by the server and proxy defaults |

Also noted by the review, already listed above or belonging to M1.4:
extraction accepts request-supplied text and records no source version
(items 3 and 4); the static "no unordered lookup" test matches only
`query(Transcript)` in `routes/`; the stored metadata allowlist is not
re-applied when a row is serialized; `X-Current-Transcript-Version` needs
no CORS change for the current same-origin deployments (item 6).

## 8. Boundaries observed

No connection to `backend/casesync.db`; the adoption backup was not
opened; no migration, stamp or ASR run; no real recording or participant
data; `.env` and `backend/uploads` not accessed; Docker and PostgreSQL
untouched; no authentication added; no Git command, commit or push.
