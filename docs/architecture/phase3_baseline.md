# CaseSync Phase 3 Baseline

| | |
|---|---|
| Date | 2026-11-20 |
| Baseline commit | `26df47c` (merge of PR #1, `release/v1` into `main`; its tree is identical to `release/v1` at `2f837e0`) |
| Branch | `phase-3`, created from `origin/main` at `26df47c` |
| Schema head | `0007_rejection_reason` at the baseline; `0008_approval_time` since D3 (section 8) |
| Status | Baseline for Phase 3. Describes the code as merged at `26df47c`. Phase 3 fixes made since are recorded in section 8 (D1, D3) |

## 1. Purpose and scope

This document fixes the starting point for Phase 3: what CaseSync does after the Phase 1 and Phase 2 work was merged, which defects are resolved, which are open, and the agreed Phase 3 defect sequence (D1–D8). It separates that sequence from broader architectural work that is **not** part of Phase 3.

Everything here was established by reading the source code at the baseline commit. No test suite was run to produce the baseline, and nothing in it is a test result, except the records of Phase 3 fixes in section 8, which state the test runs that validated them. Statements that could not be established by reading are marked **UNVERIFIED**.

It supersedes, as a description of the current code, the 2026-11-14 snapshot in [`implementation_gap_audit.md`](implementation_gap_audit.md), which is kept as a historical record. User-facing behaviour is documented in the [README](../../README.md); the migration history in [`backend/migrations/README.md`](../../backend/migrations/README.md).

CaseSync is an undergraduate academic prototype. Nothing here claims legal compliance, production readiness or security beyond what is stated.

## 2. Current architecture

```
Browser (React SPA)
   │  /api/*  (Vite dev proxy on :5173, or nginx on :80 in Docker)
   ▼
FastAPI backend (:8000) ── startup: read-only schema-revision check (refuses unless at head)
   ├─ routes/upload  ── services/whisper_service ──► Deepgram API (HTTPS, external)
   ├─ routes/ner     ── services/ner_service (dslim/bert-base-NER, lazy-loaded, + regex)
   ├─ routes/fir     ── services/fir_service (fixed EN/HI template)
   ├─ routes/review  ── services/case_status, entity_provenance
   ├─ routes/pdf     ── services/pdf_service (ReportLab + uharfbuzz + bundled Mukta)
   └─ routes/people  ── services/case_people
   │
   ├─ SQLite via SQLAlchemy (schema only through Alembic migrations)
   └─ Files: UPLOAD_DIR (audio), PDF_OUTPUT_DIR (generated PDFs)
```

- The server never creates tables or migrates. `verify_schema_revision()` (`database.py`) runs in the FastAPI lifespan and stops startup unless `alembic_version` holds exactly the single head revision.
- SQLite connections enforce foreign keys.
- Unhandled errors return a generic 500. Exception messages are never returned or logged; logs carry the error type and code location only (`main.py`, `core/errors.py`).
- Docker: `backend` (Python 3.11-slim, CPU-only torch) with volumes `backend_data` → `/app/data` (database, uploads, PDFs) and `hf_cache` → `/app/.hf_cache` (model cache). `frontend` is built with Node 20 and served by nginx, which proxies `/api/` with a 300 s read timeout. Migrations are a one-off `docker compose run --rm backend alembic upgrade head`.

## 3. Technology

| Area | Technology |
|---|---|
| Backend | Python 3.11+ (Docker: 3.11), FastAPI, SQLAlchemy 2, Alembic, Pydantic 2 / pydantic-settings |
| Speech-to-text | Deepgram REST API, model `nova-2`, `detect_language=true`, `mip_opt_out=true`, called with aiohttp (the `deepgram-sdk` package in `requirements.txt` is not imported) |
| Entity extraction | Hugging Face `transformers` pipeline with `dslim/bert-base-NER` (English), loaded lazily on first extraction, plus regular expressions; Hindi uses regex only |
| PDF | ReportLab ≥ 4.5 with uharfbuzz text shaping; bundled Mukta Regular/Bold (SIL OFL 1.1) |
| Database | SQLite only (migrations `0002`–`0008` are SQLite-only) |
| Frontend | React 18, React Router 6 (data router), Vite 6, Tailwind CSS 3, Zustand, axios |
| Tests | pytest (+ httpx) for the backend; Vitest 4, React Testing Library, jsdom for the frontend (Node 20+) |

## 4. Officer workflow (as implemented)

1. **Register** a case (`/cases/new`, `POST /api/review/cases`): police station and complainant name required; other registration fields optional. Case starts in DRAFT. Registration can be edited until an FIR draft exists (then 409). The audio-first route (`/upload`) remains as an alternative and creates a case with no registration.
2. **Attach the recording** (`POST /api/upload/audio/{case_id}`): one recording per case (409 for a second). Deepgram transcribes it; the result is stored as transcript version 1 (`ASR_ORIGINAL`) with allowlisted ASR metadata, and the detected language (hi/en) becomes the case language.
3. **Correct the transcript** (optional): each correction is a new immutable version naming its parent (`HUMAN_CORRECTION`); conflicting corrections are refused with 409.
4. **Extract information** (`POST /api/ner/extract`): always from the stored current version; the result records its source version. The officer may edit the lists.
5. **People** (optional): import extracted names, add people, assign roles, confirm against the current transcript version. Recorded only; not used in the draft.
6. **Generate the FIR draft** (`POST /api/fir/generate`): only from entities extracted from the current version (409 otherwise); refuses if a draft exists. For a registered case the frontend sends complainant name, complainant address and police station as overrides. `regenerate` replaces the draft (after a UI confirmation) and returns it to DRAFT.
7. **Edit** the draft text: changed text returns a REVIEWED/REJECTED draft to DRAFT and clears the reviewer.
8. **Review**: DRAFT → REVIEWED → APPROVED, or REVIEWED → REJECTED → DRAFT, or REVIEWED → DRAFT. Review and approval are refused (409) for a draft not generated from the current transcript version. Approval requires the draft itself to be REVIEWED. A rejection stores `rejected_by` and `rejection_reason`.
9. **Approved** cases are final: every change, including people, PDF regeneration/deletion and case deletion, is refused with 400.
10. **Download PDF** (`GET /api/pdf/generate`): renders the stored draft text at any status and stores a new file each time.

## 5. Database schema and migrations

Head: **`0008_approval_time`** (added by D3; `0007_rejection_reason` at the baseline).

| Table | Purpose |
|---|---|
| `cases` | Language, status, timestamps; 12 nullable registration columns (`0004`) |
| `transcripts` | Immutable versions: `version_number`, `origin` (`ASR_ORIGINAL`, `HUMAN_CORRECTION`, `LEGACY_UNVERSIONED`), `parent_version_id`, `asr_metadata`. Three triggers prevent update/replace and enforce the parent chain (`0002`) |
| `entities` | One row per case; extraction lists, `raw_entities`; provenance `source_transcript_id`, `extracted_at` (`0003`) |
| `fir_drafts` | One row per case; `content`, `status`, `officer_notes`, `reviewed_by`, `approved_by`, `rejected_by` (`0006`), `rejection_reason` (`0007`), `approved_at` (`0008`), provenance `source_transcript_id` (`0003`) |
| `case_people` | People of a case: origin `EXTRACTED`/`OFFICER_ADDED`, extraction source, confirmation (version, time, unverified label); trigger protects provenance (`0005`) |
| `case_person_roles` | Officer-assigned roles, unique per person and role (`0005`) |

| Revision | Change |
|---|---|
| `0001_baseline` | Original four tables (frozen) |
| `0002_transcript_versions` | Transcript versioning and triggers |
| `0003_transcript_provenance` | Provenance columns on `entities` and `fir_drafts` |
| `0004_case_registration` | Registration columns on `cases` |
| `0005_case_people` | `case_people`, `case_person_roles` |
| `0006_rejection_attribution` | `fir_drafts.rejected_by` |
| `0007_rejection_reason` | `fir_drafts.rejection_reason` |
| `0008_approval_time` | `fir_drafts.approved_at` (D3) |

Existing rows were never back-filled: NULL means "not recorded". Downgrade safety rules differ by revision. Most downgrades are refused, changing nothing, while the column or table they would drop holds data; `0002_transcript_versions` instead allows a downgrade only while every transcript is a version-1 `LEGACY_UNVERSIONED` row. See [`backend/migrations/README.md`](../../backend/migrations/README.md) for the exact rule of each revision.

## 6. API routers

| Prefix | Router | Responsibility |
|---|---|---|
| `/api/upload` | `routes/upload.py` | Audio upload (audio-first or attach to a case), transcript versions and corrections, DRAFT case deletion |
| `/api/ner` | `routes/ner.py` | Extraction from the current transcript version, entity read/edit/delete |
| `/api/fir` | `routes/fir.py` | Generate (409 if a draft exists), regenerate, read and edit the draft |
| `/api/review` | `routes/review.py` | Status changes, draft edit, registration create/patch, case list, case detail, stats, case deletion |
| `/api/pdf` | `routes/pdf.py` | PDF download (new file each time), preview info, regenerate, delete |
| `/api/people` | `routes/people.py` | People, roles, import, confirmation |
| `/health`, `/` | `main.py` | Health (incl. whether speech-to-text is configured), API info |

Endpoint-level detail is in the README ("API") and at `/docs`.

## 7. Implemented capabilities

Grouping follows the commit history: Phase 1 ends with `28a3a86` ("complete phase one stabilisation"); Phase 2 starts with `d0345ed` (case registration).

**Phase 1**
- Immutable transcript versions with correction API and version history (M1).
- Transcript provenance schema for entities and drafts (migration `0003_transcript_provenance`, `18605ce`). At the end of Phase 1 the columns existed but were not yet written by the routes.
- Alembic migrations and the adoption tool for existing databases (`adopt_database.py`).
- Workflow integrity: approved cases locked; changed draft text invalidates the review; generate never overwrites a draft; recovery of partly processed cases.
- PDF hardening: bundled Mukta + HarfBuzz shaping, escaped text, case-owned file names, no overwriting.
- Error disclosure and privacy hardening (generic errors, value-free logs, Deepgram opt-out of model improvement).

**Phase 2**
- Case registration without audio (backend `0004`, frontend form, registration-first navigation), and attaching the recording afterwards.
- Partial registration-to-draft mapping (three fields).
- Provenance recording and staleness checks (`91f0b0e`): extraction and draft generation write `source_transcript_id` (`routes/ner.py`, `routes/fir.py`); responses carry `is_stale`; `STALE_ENTITIES_MESSAGE` and `STALE_DRAFT_MESSAGE` and the associated 409 refusals for out-of-date generation, review and approval.
- Case people, roles and confirmation (`0005`, API, People panel).
- Transcript, entity and people panels on the case page.
- Migration-only schema: the startup schema-revision check replaced `create_all()` (`b21a87b`), and the Windows setup creates only a fresh local database (`setup_database.py`).
- Rejection attribution (`0006`) and rejection reason preservation (`0007`).
- Frontend test suite (Vitest) and chained officer-workflow tests.

## 8. Resolved defects

| ID | Defect | Resolution |
|---|---|---|
| **D2** | **Rejection reason preservation**: the reason given with a rejection was kept only in `officer_notes` and was lost when a later status change (e.g. approval) supplied notes | **RESOLVED.** Migration `0007_rejection_reason` adds `fir_drafts.rejection_reason`, written only by a rejection; the case page shows it. Implemented, tested and merged in PR #1 (`c28234f`, `ad44719`, `9fb4c3e`, `2f837e0`). Not a Phase 3 task |
| — | Rejecting officer recorded as the reviewer | Resolved by `0006_rejection_attribution` (`rejected_by`) |
| **D1** | **Timestamp correctness** (Phase 3): times shown 5 h 30 min early in India, because naive UTC from the API was read by the browser as local time; server-written times used the server's local clock without a label | **RESOLVED** on `phase-3` (2026-11-20). See *D1 resolution* below |
| **D3** | **Approved PDF status and approval attribution** (Phase 3): an approved draft's PDF showed no status, approver or approval time and still carried the template's DRAFT notice; no approval time was stored | **RESOLVED** on `phase-3` (2026-11-20). See *D3 resolution* below |

**D1 resolution.** One timestamp convention, with no database migration and no column type change:

- **Storage** stays naive UTC. `backend/core/timeutils.py` provides `utc_now()` (replacing the deprecated `datetime.utcnow()` with an identical value), used by the model defaults and the registration, extraction and confirmation routes, and `to_naive_utc()` for normalising an aware value to naive UTC (not currently needed by any writer; every writer uses `utc_now()`).
- **API:** every response instant is typed `schemas.UtcDatetime` and serialised as ISO 8601 UTC with `Z` (`2026-11-20T04:30:00Z`). A naive value is read as UTC, an aware value is converted to UTC; the instant is preserved. All 13 response `datetime` fields use it; `incident_date`/`incident_time` (`date`/`time`) do not.
- **Server-written text:** the draft generation line (English and Hindi templates), the PDF footer and the officer-note stamps of `PUT /api/review/edit` are UTC and end in `UTC`; PDF file names use a UTC stamp (`YYYYMMDD_HHMMSS`, same pattern as before). None depends on the server's timezone.
- **Frontend:** `frontend/src/utils/timestamps.js` parses `Z`, offset and legacy offset-less values (as UTC) and shows them in the viewer's browser timezone. It is used by the Dashboard (created/updated), the case page (Created), `RegistrationCard` (Registered), `TranscriptPanel` (Saved), `EntitiesPanel` (extraction time) and `PeoplePanel` (confirmation time, which no longer has a separate UTC-only display).
- **Not rewritten:** existing draft texts, officer notes and PDFs keep their original, unlabelled server-local times. Existing stored timestamps were always naive UTC (every writer since the initial commit used UTC), so they are read correctly without change.
- **Regression tests:** `backend/tests/test_timestamps.py` (40 tests: helpers; a check that every schema `datetime` field serialises as UTC; naive and aware serialisation; registration, case list and detail, transcript and versions, entities, FIR draft, review status and people endpoints; legacy rows; draft generation line, PDF footer, PDF file name and officer-note stamp with a fixed clock, each under process timezones UTC, Asia/Kolkata and America/New_York). Updated: `test_case_people.py` and `test_entity_provenance.py` (compare aware UTC instants and require `Z`), `test_case_deletion.py` (its frozen PDF clock now patches `utc_now`). Frontend: `src/utils/timestamps.test.js` and component assertions in the Dashboard, Review, TranscriptPanel, EntitiesPanel and PeoplePanel tests; fixtures follow the `Z` contract, with some legacy values kept on purpose. `npm run test:timezones` runs the suite with `TZ` set at process start to UTC, Asia/Kolkata and America/New_York.
- **Validation (2026-11-20, isolated test databases only):** backend 1029 passed, 0 failed, 0 skipped (989 before); frontend 550 passed, 0 failed under each of UTC, Asia/Kolkata, America/New_York and with no `TZ` set (512 before); production build succeeded. Mutation checks confirmed the tests detect the defect: reading offset-less values as local time fails 10 frontend tests, showing UTC instead of the viewer's zone fails 16, and dropping the `Z` from the API fails 14 backend tests.

**D3 resolution.** Migration `0008_approval_time`, the approval transition and the PDF; no frontend change:

- **Approval time:** migration `0008_approval_time` adds nullable `fir_drafts.approved_at` (plain `ADD COLUMN`, SQLite only, foreign-key/trigger/row-count checks before and after; downgrade refused while any draft holds an approval time). Existing rows stay NULL, approved drafts included; nothing is copied from `updated_at`, `created_at` or notes. `PUT /api/review/status` sets it with `utc_now()` (naive UTC, D1) only on the transition to APPROVED; APPROVED is final, so it is never replaced. `FIRDraftResponse.approved_at` is `Optional[UtcDatetime]` (`Z`, `format: date-time`, `null` when absent).
- **Approver:** unchanged: `approved_by` is the officer name typed with the approval, unverified free text, NULL when none was given (the API does not require it).
- **PDF:** `routes/pdf.py` passes the draft's own `status`, `approved_by` and `approved_at` to `pdf_service.generate_pdf` (new keyword-only arguments; existing callers unchanged). The service does not access the database. Only when the **draft** status is APPROVED (the case status is never used) does the PDF get a block right after the Case ID line: `Status: APPROVED`, `Approved by: <stored value or "Not recorded">`, `Approved at: <YYYY-MM-DD HH:MM:SS UTC or "Not recorded">`. English labels in both languages; the block uses the shaped Mukta body style (not the Helvetica canvas header/footer); the approver is escaped, not truncated. A missing time is never replaced by the current time.
- **Draft notice:** on approved drafts only, a line of the draft text equal, character for character, to one of the two template notice lines (`pdf_service.DRAFT_NOTICE_LINES`, kept in step with `fir_service.py` by a test) is not printed. Edited notices, notice text inside another line and every other line are printed. The stored text is not changed. The Hindi notice is `प्रारूप - ऑडियो प्रतिलेख से प्रणाली द्वारा निर्मित। अधिकारी द्वारा सत्यापन आवश्यक।`, as in the template.
- **Unapproved drafts** (DRAFT, REVIEWED, REJECTED): the document structure is identical to before D3, notice included, even if stale approval values are passed.
- **Read-only:** generating a PDF changes no stored value (status, attribution, `approved_at`, `updated_at`, text) of the case or draft.
- **Not done (D8):** file names, storage, `find_case_pdfs`, regenerate/delete, cleanup and retention are unchanged. PDFs generated before D3 are not rewritten; those of approved cases still show the notice. `backend/casesync.db` has not been migrated to `0008`; until it is (backup, rehearsal, `adopt_database.py upgrade`), the application refuses to start on it.
- **Regression tests:** `backend/tests/test_approval_time_migration.py` (21: revision, SQLite-only, add-column only, upgrade from 0007, nullable column, rows preserved with NULL, triggers, foreign keys, refusal and rollback paths, model match at head, downgrade with NULLs and re-upgrade, downgrade refused when a time is held, old-SQLite refusal, downgrade through 0007). `backend/tests/test_approved_pdf.py` (77: approval time lifecycle, `Z` serialisation and JSON Schema, historical NULL, other transitions and later requests leave it unchanged; English and Hindi approved blocks; "Not recorded" cases; no substitution from other fields; markup and Devanagari approvers; exact-match notice suppression and edited-notice variants; unapproved documents identical to before; route arguments; case/draft status disagreement in both directions; no stored value changed by PDF generation). Updated for the new head and column: `migration_support.py`, `test_migrations.py`, `test_case_people_migration.py`, `test_rejection_attribution_migration.py`, `test_rejection_reason_migration.py`, `test_transcript_provenance.py`, `test_draft_provenance.py`, `test_timestamps.py` (14 declared response instants, 17 in total).
- **Validation (2026-11-20, isolated test databases only):** backend 1127 passed, 0 failed, 0 skipped (1029 before). Frontend not run: no frontend file changed. Mutation checks confirmed the tests detect the defect: the route not passing the status fails 4 tests, deciding by the case status 2, matching the notice after stripping whitespace 2, setting `approved_at` on every transition 7, printing the current time for a missing approval time 3, and not escaping the approver 2.

Status of the risks listed in the 2026-11-14 gap audit, established by reading the code (not by running it):

| Gap-audit risk | Status at baseline |
|---|---|
| R-01 Original transcript overwritable | Resolved (immutable versions, triggers) |
| R-04 Approved draft overwritten by generate | Resolved (generate refuses existing drafts; approved cases locked) |
| R-12 Statement text interpreted as PDF markup | Resolved (text escaped; heading detection limited to template headings) |
| R-13 Devanagari font not applied | Font availability resolved (bundled Mukta + HarfBuzz). Output correctness: see D4 |
| R-14 Source data changeable after approval | Resolved |
| R-15 No migration mechanism | Resolved (Alembic) |
| R-20 Comma-split entity editing | Resolved (one value per line) |
| R-22 No frontend tests / workflow tests | Resolved |
| R-06 Entity provenance divergence | Largely addressed (provenance, staleness, client-supplied text refused) |
| R-16 ASR metadata discarded | Partly addressed (allowlisted metadata stored); language still reduced to hi/en |
| R-18 Misleading "Whisper"/"BERT" naming | Partly addressed (upload page and `/docs` description corrected); `whisper_service.py` file name, the `main.py` module docstring and the UI tagline remain |
| R-23 README inaccuracies | Addressed by the documentation synchronisation on `phase-3` |
| R-21 Mixed clocks | Resolved by D1 (section 8) |
| R-10 | Open, carried into D8 (D3 resolved the approval status and attribution shown on the PDF) |
| R-02, R-03, R-05, R-07, R-08, R-09, R-11, R-17, R-19 | Open; see sections 9 and 12 |

## 9. Outstanding defects: the Phase 3 sequence

Phase 3 addresses these defects. D2 is resolved (section 8) and is listed here only to keep the numbering. D1 and D3 have been resolved during Phase 3 (section 8); their original findings are kept below.

These IDs (D1–D8) are the Phase 3 defect sequence only. They are unrelated to the source-discrepancy IDs `D1`, `D2`, … in [`iif_i_field_specification.md`](iif_i_field_specification.md), to the deferred-item IDs `D-1`, `D-2`, … in [`implementation_gap_audit.md`](implementation_gap_audit.md), and to the owner-decision IDs `D-1` to `D-8` in [`m1_transcript_versioning_plan.md`](m1_transcript_versioning_plan.md).

| ID | Defect | Current behaviour (verified in code unless marked) |
|---|---|---|
| D1 | Timestamp correctness | **RESOLVED** (section 8). Finding at the baseline, kept for the record: Model timestamps are naive UTC (`datetime.utcnow`), serialised without a timezone marker; the frontend parses them with `new Date(...)`, which treats them as local time, so times are shown with the wrong offset outside UTC. Other timestamps use the server's local clock: the draft's generation timestamp (`fir_service.py`), the PDF footer and file-name timestamp (`pdf_service.py`), and the note timestamps appended by `PUT /api/review/edit` (`review.py`). The two clocks are mixed |
| D2 | Rejection reason preservation | **RESOLVED** (section 8) |
| D3 | Approved PDF status and approval attribution | **RESOLVED** (section 8). Finding at the baseline, kept for the record: `pdf_service.generate_pdf` receives the draft text, the case ID, the language and an optional `complainant_name` argument that is currently unused. No status, reviewer, approver or other officer information is passed to the PDF generator. A PDF of an approved case shows no status, reviewer or approver, and still carries the template's notice "DRAFT - SYSTEM-GENERATED FROM AUDIO TRANSCRIPT. REQUIRES OFFICER VERIFICATION." (Hindi equivalent), because that notice is part of the draft text |
| **D4** | **Hindi PDF text extraction and rendering correctness** | **IMPLEMENTED on `phase-3` (2026-11-21), awaiting production review; not yet resolved.** See *D4 implementation* below. Finding at the baseline, kept for the record: tests checked that fonts are embedded, that shaping is bound, and that specific glyph orderings and conjuncts are produced; no test extracted text from a generated Hindi PDF. The D4 investigation then found that ReportLab 4.5.0 writes PUA and visual-order text into ToUnicode, splits words wider than a line inside HarfBuzz clusters with unshaped widths, and re-shapes page continuations (crashing with `LayoutError` on 24 of 32 synthetic documents) |
| **D5** | **Font dependencies and fallback** | PDF generation calls `ensure_ready()` for every language: if `uharfbuzz` or a bundled font is missing, **all** PDFs, English included, are refused with 503; there is no fallback. Related observation: the backend Dockerfile installs `fonts-dejavu-core`, which nothing uses. (The unused `HINDI_FONT_PATH` setting is a configuration leftover tracked with R-19 in section 12, not part of D5) |
| **D6** | **Frontend/backend timeout ambiguity** | The browser waits 300 s for upload and extraction and 60 s for other calls (including FIR generation and PDF download). nginx proxies with a 300 s read timeout. The Deepgram call sets no explicit timeout (it relies on the aiohttp library default). Several equal or unrelated limits mean the browser can give up while the server still completes and stores the result; the client then cannot tell success from failure without reloading (the attach flow reloads the case for this reason) |
| **D7** | **Speech provider error handling** | `whisper_service.transcribe` turns every failure (HTTP error status from Deepgram, e.g. invalid key or rate limit; network error; timeout) into a generic `Exception`, which the upload routes report as HTTP 500 "Audio processing failed due to an internal error." Only a missing API key is distinguished (503). The provider's status and response are logged nowhere (the generic handler logs only the exception type and code location), so neither the officer nor the operator can tell a retryable failure from a configuration problem |
| **D8** | **PDF lifecycle and generated-file accumulation** | Every `GET /api/pdf/generate` writes a new PDF (unique name; never overwrites), including for approved cases. Files accumulate; nothing records which file was produced from which draft text or at which status. `regenerate` and `delete` clean up but are refused once approved. `GET /api/pdf/preview` reports only whether some PDF exists |

**D4 implementation (awaiting production review).** `backend/services/pdf_layout_compat.py`, installed atomically at the CaseSync shaping binding in `pdf_service.py`; details, failure behaviour and the upgrade procedure in [`pdf_layout_compat.md`](pdf_layout_compat.md):

- **Hooks:** cluster-safe long-word splitting with shaped advances and a mark/virama/ZWJ rule (C1); page/line continuations kept as shaped, never re-shaped (C2); source text restored before any shaping, passed to HarfBuzz as plain `str` (B); per-document private codes with a multi-codepoint UTF-16BE ToUnicode in blocks of at most 100 (A). Private codes live in one document context, removed after every document (success or failure), serialised by a process lock.
- **Dependencies:** `reportlab==4.5.0`, `uharfbuzz==0.57.0` exactly; Python 3.11+. 19 ReportLab source digests and signatures, call patterns, the shaping binding and HarfBuzz flags are checked before anything is patched.
- **Fail closed:** guard failure or a replaced attribute → existing HTTP 503 (reason code and versions in the server log only); text that cannot be laid out safely (cluster wider than a line, inline image/anchor in shaped text, RTL, mixed fonts in a word, a vowel sign with no consonant, PUA/surrogates/noncharacters/soft hyphen) → HTTP 422 with a fixed message; internal check failure → generic HTTP 500. No fallback to unhooked ReportLab.
- **Tests:** `tests/test_pdf_layout_compat.py` and `tests/test_pdf_layout_corpus.py` (223 tests) with the independent checker `tests/d4_pdf_tools.py` (own content-stream interpreter, subset-outline-to-Mukta glyph matching, fresh HarfBuzz comparison at 0.02 pt) on the 32-document synthetic corpus `tests/fixtures/d4c_test_inputs.json`; platform harness `tests/d4_validation.py`; Docker test image `backend/Dockerfile.d4-validation` (built on the unchanged production image). Updated: `test_pdf_rendering.py` (binding now read through the hook; exact pins).
- **Validation (2026-11-21, isolated test databases only):** backend 1350 passed, 0 failed on macOS arm64 (Python 3.11.15) and on Linux x86_64 and aarch64 in Docker (3.11.18) (1127 before D4). All ten D4 acceptance criteria re-proven on the corpus; results, extractor matrix, pixel comparison, mutation checks and performance in `pdf_layout_compat.md`.
- **Not done / open:** production approval; a larger, independently written Hindi corpus; real-world statements; fonts other than Mukta. Debian's Poppler 25.03 reorders reph syllables on extraction (no loss). The production Dockerfile does not build on linux/arm64 (pre-existing `torch==2.2.2+cpu` pin, outside D4; D5).

## 10. Phase 3 objectives and execution order

**Objective:** resolve D1 and D3–D8 without widening Phase 3 into the deferred work of section 12. D1 and D3 are resolved (section 8); D4 is implemented and awaits production review (section 9); D5–D8 remain.

**Order:** the agreed sequence is D1, D3, D4, D5, D6, D7, D8. Observed dependencies that may be relevant when planning (they are observations, not a change to the agreed order; any reordering is an owner decision):

- D3 and D8 both change what a PDF is and when it is produced. D3 (resolved) decided what an approved draft's PDF shows; D8 decides which files are kept, including approved cases' PDFs generated before D3, which still show the draft notice.
- D4 and D5 both concern PDF fonts and shaping; the dependency and fallback policy (D5) determines what D4 can verify.
- D1 (resolved) made the PDF footer, draft generation line and PDF file names UTC and labelled; D3 and D8 should keep that convention (`core/timeutils.py`).
- D6 and D7 both concern the transcription request: timeout values and the error categories reported to the officer.

Each defect should be handled as its own reviewable change, with the README and this document updated in the same change when behaviour changes.

## 11. Testing expectations

- **Backend:** `cd backend && python -m pytest`. The suite uses a temporary database and folders, built with `alembic upgrade head`. `tests/conftest.py` blocks outbound HTTP made through aiohttp (the client the speech-to-text service uses) and disables loading of the NER model; it does not block every possible network mechanism. Never point tests at `casesync.db`.
- **Frontend:** `cd frontend && npm test` (Node 20+); every API call is mocked. `npm run build` checks the production build.
- **ASR evaluation tools:** `python -m pytest docs/asr-evaluation/tests -p no:cacheprovider` (not collected by the backend `pytest.ini`).
- **Schema changes:** a new numbered revision (≤ 32-character ID), with its own `tests/test_*_migration.py` covering upgrade, data preservation, trigger preservation and downgrade refusal, following `0006`/`0007`. A real database is upgraded only with `adopt_database.py upgrade` after a fresh verified backup and a rehearsal on a copy.
- **Each defect fix** adds tests that fail before the fix and pass after it, and states the commands run and their actual results in its report. No result is reported that was not observed.
- D4 checks go beyond building the PDF: `tests/test_pdf_layout_corpus.py` verifies drawn glyphs, positions, ToUnicode and extracted text from the PDF bytes alone. Before any ReportLab or uharfbuzz upgrade, follow the re-validation procedure in [`pdf_layout_compat.md`](pdf_layout_compat.md).
- The manual scripts `backend/test_deepgram.py`, `test_simple.py` and `test_incident_extraction.py` are not tests and are not part of validation.

## 12. Deferred architectural work (not Phase 3)

These gaps are real and documented, but they are **outside Phase 3** unless the owner explicitly adds them:

| Area | Current state |
|---|---|
| Authentication and authorisation | None. Officer names (`reviewed_by`, `approved_by`, `rejected_by`, confirmation labels, registering officer) are unverified free text; `officer_name` is optional on status changes |
| Registration-to-FIR field mapping | Only complainant name, complainant address and police station reach the draft; see [`registration_to_fir_mapping.md`](registration_to_fir_mapping.md) |
| Integration of verified people/roles into FIR generation | People, roles and confirmations are recorded but not read by `fir_service.py` |
| Draft and entity history | Only transcripts are versioned; draft text, entity lists and notes are overwritten; regeneration discards edits (behind a confirmation) |
| Retention and deletion policy | Undefined; only DRAFT cases can be deleted, cascading to all their data and files |
| ASR accuracy evaluation | Not measured. Dataset tooling exists in `docs/asr-evaluation/`; its preparation steps are not done |
| PostgreSQL support | Not possible: migrations `0002`–`0008` are SQLite-only |

Also open and not part of Phase 3: transcript-derived statement used as the draft narrative (R-02), extracted values printed as candidates (R-03, R-07), legal-provision setting and FIR presentation (R-09), unused settings `NER_MODEL`, `HINDI_FONT_PATH`, `SUPPORTED_LANGUAGES` (no effect), `DEFAULT_LANGUAGE`, `ALLOWED_AUDIO_TYPES` (R-19), unused dependencies `deepgram-sdk` and `psycopg2-binary`, two differing `.env` templates, and `stop-casesync.bat` terminating all Python and Node processes.

## 13. Known limitations and verification caveats

- No authentication; not for use with real complaint data or on an uncontrolled network.
- Audio is sent to Deepgram (an external provider), with the model-improvement opt-out set.
- Entity extraction is English-model plus regex; Hindi relies on patterns only.
- Not a legally validated FIR format.
- **Caveats of this document:** the baseline was produced by reading code at `26df47c`; no tests were run for it, and test counts are not stated for it (the D1 and D3 records in section 8 state the runs that validated those fixes). Docker images were not built, the Windows scripts were not executed, and no PDF was rendered or inspected. The aiohttp default timeout referred to in D6 is a library default, not a value set in this repository. `docs/asr-evaluation/fir_scenario_design_audit.md`, cited by older architecture documents, is not tracked in the repository.
