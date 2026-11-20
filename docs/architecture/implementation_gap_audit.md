# CaseSync Implementation Gap Audit

> **Status note (2026-11-20): historical snapshot.** This audit describes the
> repository as of 2026-11-14. It predates most of the Phase 1 and all of
> the Phase 2 work, which was later merged (PR #1, merge commit `26df47c`). It is kept unchanged
> as the record of that baseline. Several risks it lists have since been
> resolved and others remain open; the current status of each, the agreed
> Phase 3 defect sequence (D1–D8) and the deferred architectural work are in
> [`phase3_baseline.md`](phase3_baseline.md). Where the two differ about the
> current code, `phase3_baseline.md` applies.
>
> This audit cites `docs/asr-evaluation/fir_scenario_design_audit.md` as a
> supporting reference. That file is not tracked in the repository.

Audit date: 2026-11-14
Branch examined: `release/v1` (working tree as found; no Git command was run)
Architecture reference: `docs/architecture/iif_i_field_specification.md`,
revision 3 (73 fields, ADR-FIR-001 to ADR-FIR-012)
Supporting reference: `docs/asr-evaluation/fir_scenario_design_audit.md`

This is a read-only audit. No application code, test, dependency,
configuration or dataset was changed, nothing was executed, and nothing was
installed. It makes no claim about legal compliance and none about police
authorization. "Officer" below means the authenticated role that exists only
in the proposed architecture; the application today has unauthenticated
human operators only.

Status vocabulary: **IMPLEMENTED**, **PARTIALLY IMPLEMENTED**, **NOT
IMPLEMENTED**, **NOT VERIFIED** (could not be established by reading).

Evidence is cited as `path:line`. Paths are relative to the repository root.

---

## 1. Executive Summary

**Maturity.** The application is a working single-pass pipeline: upload an
audio file, transcribe it with a cloud ASR service, extract three flat lists
of entities, fill a text template, let a person edit the text, set a status
flag, export a PDF. It has been carefully hardened in three areas, which are
real assets: nothing is invented in the generated text, extracted values are
verbatim spans with offsets, and PDF and case file handling is atomic and
ownership-safe. Each of these is covered by tests.

Against the approved architecture it is at the starting line. The
architecture is built on structured, versioned, attributable data. The
implementation stores one mutable text per transcript, one mutable row of
lists per case, and one mutable text per draft. **None of the proposed
conceptual entities beyond `Case` exists**, and no field of the 73 is stored
as a field.

**Most consequential gaps**

1. **The original transcript can be destroyed.** `PUT
   /api/upload/transcript/{case_id}` replaces `Transcript.text` in place
   (`backend/routes/upload.py:206`). There is no version, author, time or
   status check. ADR-FIR-001 layers A and B do not exist.
2. **The ASR transcript becomes the narrative automatically.** The
   "incident" is the whole transcript
   (`backend/services/ner_service.py:267-275`) and is printed into the draft
   with no human step (`backend/services/fir_service.py:285,319`). The upload
   page chains upload, extraction and generation without pause
   (`frontend/src/pages/Upload.jsx:109-140`). This is the opposite of
   ADR-FIR-001 layer C.
3. **AI-extracted values render without human acceptance.** Extracted
   names, places, dates and a phone number are printed in the draft as
   "Mentioned in statement: …" (`fir_service.py:405-416`) and reach the PDF
   at any status (`backend/routes/pdf.py:26-88`). ADR-FIR-012 forbids this.
4. **There is no field-level state, provenance or review record.** Status
   exists only as marker strings inside the text
   (`fir_service.py:342-376`) and as one case-level flag
   (`backend/models/models.py:30-35`). ADR-FIR-003 and ADR-FIR-004 have no
   data to stand on.
5. **Nothing has history.** Draft text, entity lists and the transcript are
   overwritten by every edit and by regeneration
   (`backend/routes/fir.py:94-98,196`; `backend/routes/ner.py:80-86,176-186`;
   `backend/routes/review.py:160`).
6. **"Approved" is an unauthenticated flag that can be silently undone.**
   Any caller can set it, with or without a name
   (`review.py:86-90`), and `POST /api/fir/generate/{case_id}` overwrites an
   approved draft and resets it to DRAFT (`fir.py:94-98,114-115`).
7. **The document presents itself as an FIR.** Title "FIRST INFORMATION
   REPORT" (`fir_service.py:53`; `backend/services/pdf_service.py:259`),
   page footer "CONFIDENTIAL - For Official Use Only"
   (`pdf_service.py:375`), and a configuration path that can print a legal
   provision under the title (`backend/core/config.py:57-58`). ADR-FIR-002
   requires "CaseSync FIR Draft — Academic Prototype" and no statutory
   sub-title.
8. **The form structure is a 12-item layout with no cited source**, not the
   15 items and attachment of the specification (`fir_service.py:46-148`).
   Of the 73 specified fields, 23 have any counterpart at all, all as
   template placeholders or blank lines; 50 have none (section 8.2).

**What can be kept.** The no-invention rules and their tests; span-grounded
extraction; the PDF atomic write and case-file ownership logic; the error
and privacy hardening; the FastAPI/SQLAlchemy/React structure. The roadmap
in section 10 builds on these.

**Recommended first step.** Transcript versioning: make the original ASR
output immutable and turn corrections into versions (section 11).

---

## 2. Audit Method

### 2.1 Areas and files inspected

| Area | Files read | Extent |
|---|---|---|
| Architecture | `docs/architecture/iif_i_field_specification.md` | Full (revision 3) |
| Supporting audit | `docs/asr-evaluation/fir_scenario_design_audit.md` | Full |
| Data model | `backend/models/models.py`, `backend/database.py`, `backend/schemas/schemas.py` | Full |
| Routes | `backend/routes/upload.py`, `ner.py`, `fir.py`, `review.py`, `pdf.py`; `backend/main.py` | Full |
| Services | `backend/services/whisper_service.py`, `ner_service.py`, `fir_service.py`, `pdf_service.py`, `case_files.py` | Full |
| Configuration | `backend/core/config.py`; `backend/requirements.txt`, `requirements-dev.txt`; `frontend/package.json` (dependency lines) | Full / partial |
| Frontend | `frontend/src/pages/Review.jsx` (full); `Upload.jsx` (lines 95-234 and searches); `frontend/src/api/api.js`, `store/useStore.js`, `App.jsx`, `pages/Dashboard.jsx` (by search for calls, routes and state) | Mixed |
| Tests | Names and line numbers of every test in `backend/tests/*.py`; body of `test_fir_correctness.py:105-142`; searches for status, route and approval usage | Inventory plus samples |

### 2.2 How findings were established

- Each workflow was followed from the frontend call to the route, the
  service, the model and the generated output.
- A capability is called IMPLEMENTED only where the code that performs it
  was read. Names, comments and docstrings were not taken as evidence. Two
  examples of why: the file `whisper_service.py` contains a Deepgram client
  (`whisper_service.py:29-162`), and the NER docstring names a multilingual
  model while the code loads an English one
  (`ner_service.py:10-13` against `ner_service.py:101-106`).
- The supporting audit's findings were re-checked against the code. All
  that were re-checked still hold. Additions and corrections are in 2.4.

### 2.3 Limitations

- **Nothing was run.** No test, server, PDF generation or extraction was
  executed. Run-time statements are from reading.
- Not opened, as instructed: `.env` files, credentials, databases,
  `backend/uploads`, `backend/pdfs`, recordings, participant data,
  `node_modules`, `backend/venv`.
- `README.md`, `DATABASE_SETUP.md`, Docker files and `nginx.conf` were not
  re-read; README mismatches reported by the supporting audit are carried
  as NOT VERIFIED.
- Test bodies were sampled, not read in full. Coverage statements are based
  on test names, the routes they call and the samples read.
- No Git command was run, so nothing is said about history or uncommitted
  changes.

### 2.4 Findings that add to or refine the supporting audit

| # | Finding | Evidence |
|---|---|---|
| 1 | The ASR service returns `confidence`, `word_count` and `service`, and requests utterance data from the engine; the upload route keeps only text, language and duration. No engine or model identifier is stored | `whisper_service.py:66-71,209-217`; `upload.py:97-99,113-118` |
| 2 | Extraction can run on arbitrary text supplied in the request body instead of the stored transcript. Offsets recorded in `raw_entities` then refer to text that is stored nowhere | `ner.py:58-66`; `schemas.py:176-178` |
| 3 | `DELETE /api/ner/entities/{case_id}` removes all extracted entities with no status check | `ner.py:194-220` |
| 4 | The schema is created with `create_all` only. New tables would be created on start; changes to existing tables would not be applied to an existing database. No migration tool is in the dependencies | `database.py:82`; `requirements.txt` |
| 5 | The PDF route passes the first extracted person name to the PDF service as `complainant_name`; the service accepts the parameter and never uses it | `pdf.py:58-71`; `pdf_service.py:139-204` |
| 6 | An existing test asserts that `GET /api/pdf/generate` succeeds for an approved case, so repeated PDF creation after approval is tested behaviour, not an oversight | `backend/tests/test_case_deletion.py:448-467` |
| 7 | The container image installs DejaVu fonts, which are not in the PDF service's font search list | `backend/Dockerfile:13`; `pdf_service.py:55-65` |
| 8 | There is no audio recording in the browser; the workflow starts from a file chosen by the user | `Upload.jsx:43-60,331` (no `MediaRecorder` or `getUserMedia` anywhere in `frontend/src`) |

---

## 3. Current Architecture

This section describes only what exists.

### 3.1 Frontend

React 18 single-page application built with Vite, Tailwind, `axios`,
`zustand` and `react-router-dom` (`frontend/package.json:13-17,29-30`).
Three routes (`frontend/src/App.jsx:210-212`): `/` upload, `/dashboard`
case list, `/review/:caseId` review. There is no login route and no
credential handling in `frontend/src`. There are no frontend tests.

- **Upload** (`Upload.jsx`): file selection with type and 50 MB checks
  (`:43-60`); one button runs upload → extract → generate in sequence and
  navigates to review (`:102-156`). A collapsible guide gives eight example
  sentences to say (`:168-225`).
- **Review** (`Review.jsx`): read-only transcript (`:326-337`); three
  entity lists editable as comma-separated text (`:46-120,340-386`);
  free-text "Officer Name" and "Notes" (`:389-422`); the draft as one
  block of text with a single textarea editor (`:463-479`); status buttons
  (`:486-516`); a PDF download button shown at every status (`:562-580`).
- **Dashboard** (`Dashboard.jsx`): case list with status filter, counts,
  deletion of DRAFT cases (`:135-166`).
- **State** (`store/useStore.js`): one in-memory store holding the current
  case, transcript, entities and draft. Nothing in it distinguishes an AI
  value from a human value.

### 3.2 API layer

FastAPI application (`backend/main.py:62-86`) with five routers and no
dependency other than the database session (`main.py:153-181`). CORS allows
configured origins with credentials (`main.py:89-95`). Unhandled errors are
reduced to a generic body (`main.py:98-149`).

| Prefix | Routes | File |
|---|---|---|
| `/api/upload` | `POST /audio`; `GET`, `PUT /transcript/{id}`; `DELETE /audio/{id}` | `routes/upload.py:28,146,176,213` |
| `/api/ner` | `POST /extract/{id}`; `GET`, `PUT`, `DELETE /entities/{id}` | `routes/ner.py:25,113,144,194` |
| `/api/fir` | `POST /generate/{id}`; `GET`, `PUT /draft/{id}`; `POST /regenerate/{id}` | `routes/fir.py:25,126,157,207` |
| `/api/review` | `PUT /status/{id}`; `PUT /edit/{id}`; `GET /cases`; `GET`, `DELETE /case/{id}`; `GET /stats` | `routes/review.py:26,117,173,219,256,287` |
| `/api/pdf` | `GET /generate/{id}`; `GET /preview/{id}`; `POST /regenerate/{id}`; `DELETE /{id}` | `routes/pdf.py:26,91,156,202` |

### 3.3 Data model

Four tables, created by `Base.metadata.create_all` (`database.py:82`).
SQLite by default (`config.py:26`); PostgreSQL supported
(`database.py:29-38`).

| Table | Shape | Evidence |
|---|---|---|
| `cases` | `id`, `language` (`hi`/`en`), `status` (DRAFT, REVIEWED, APPROVED, REJECTED), timestamps. One-to-one to each table below, cascade delete | `models.py:24-35,38-96` |
| `transcripts` | One row per case (`case_id` unique); `text`; `audio_filename` (the uploaded name); `duration_seconds` as a string; `created_at` only | `models.py:99-144` |
| `entities` | One row per case; three JSON lists of strings (`person_names`, `locations`, `dates`); `incident` text; `raw_entities` JSON | `models.py:147-211` |
| `fir_drafts` | One row per case; `content` text; `status`; `officer_notes`; `reviewed_by`, `approved_by` free-text strings | `models.py:214-276` |

Files are linked to a case by filename only: audio as `<case_id><ext>`,
PDFs as `FIR_<case_id>_<timestamp>_<token>.pdf`
(`backend/services/case_files.py:48-66`).

### 3.4 Services and the ASR/NER pipeline

- **ASR** (`whisper_service.py`): a Deepgram REST client, model `nova-2`,
  language auto-detection, privacy opt-out flag (`:64-87`). Returns text,
  language, confidence, duration, word count (`:209-217`). Language is
  reduced to `hi` or `en` (`:222-253`). Requires a network key; without one
  upload is refused before anything is stored (`upload.py:71-80`).
- **Upload** (`upload.py:28-143`): stores the audio, calls ASR, creates a
  `Case` and a `Transcript` in one transaction, removes the audio on any
  failure.
- **NER** (`ner_service.py`): optional `dslim/bert-base-NER` pipeline,
  loaded lazily and hard-coded (`:86-114`); regex patterns for English and
  Hindi names, places and dates (`:175-265`). Model output is promoted only
  when it is a whole-word span scoring at least 0.6 (`:51,349-369`). Every
  value is recorded in `raw_entities` with `start`, `end`, `source`,
  `score`, `promoted` (`:153-173,344-366`). The "incident" is the input text
  verbatim (`:267-275`).
- **Extraction route** (`ner.py:25-110`): runs NER on the stored transcript
  or on request-supplied text and overwrites the case's `Entity` row.

### 3.5 FIR generation

`FIRService.generate_fir_draft` (`fir_service.py:254-340`) selects an
English or Hindi string template by case language (`:274`) and fills 23
placeholders by string formatting. Extracted values are printed as
unconfirmed candidates (`:405-416`); values not derived from speech print a
marker (`:342-376`). No model is involved. The route stores the result in
`fir_drafts.content` and sets DRAFT (`fir.py:91-115`).

### 3.6 Document generation

`PDFService` (`pdf_service.py`) re-flows `fir_drafts.content` line by line
onto A4 with ReportLab (`:248-333`), adding its own title (`:259-260`), a
case ID line (`:264`), a page header and footer (`:359-377`) and a
generation notice (`:328`). Lines are classed as headings by keyword
(`:335-344`). Files are written to a temporary name and linked atomically
to a unique final name (`:166-246`).

### 3.7 Workflow and approval

One status per case, mirrored on the draft. Transitions: DRAFT → REVIEWED;
REVIEWED → DRAFT, APPROVED, REJECTED; REJECTED → DRAFT; APPROVED → none
(`review.py:67-72`). A transition stores an optional free-text name in
`reviewed_by` or `approved_by` (`review.py:86-90`). Editing the draft text
is refused when APPROVED (`fir.py:189-193`; `review.py:150-154`). Deletion
is allowed for DRAFT cases only (`review.py:313-317`; `upload.py:240-244`).
There is no authentication or authorization anywhere in the backend or
frontend.

---

## 4. Architecture-to-Implementation Mapping

"Spec" references are to sections of the field specification.

### 4.1 Decisions (ADRs)

| Architecture Requirement | Current Implementation | Status | Gap | Evidence |
|---|---|---|---|---|
| ADR-FIR-001 layer A: original ASR transcript immutable, with recording reference and engine metadata | One mutable `text` column; uploaded filename and duration kept; no engine, model, confidence or language-detection record | NOT IMPLEMENTED | No immutability; metadata returned by the ASR service is discarded | `models.py:119-133`; `upload.py:97-99,113-118`; `whisper_service.py:209-217` |
| ADR-FIR-001 layer B: corrections create versions, attributable to author and time | `update_transcript` overwrites; no author, no time (`Transcript` has no `updated_at`), no status check; no UI calls it | NOT IMPLEMENTED | No versions, no history, no attribution | `upload.py:176-210`; `models.py:134-138`; `api.js:87-91` |
| ADR-FIR-001 layer C: separate human-reviewed Item 12 working account with own history and transcript traceability | Narrative is the transcript, copied automatically into the draft | NOT IMPLEMENTED; current behaviour contradicts the decision | No account object, no human step, no link to a transcript version | `ner_service.py:267-275`; `fir.py:63-68`; `fir_service.py:285,319` |
| ADR-FIR-002: identity "CaseSync FIR Draft — Academic Prototype"; not presented as a registered FIR; no statutory sub-title | Title "FIRST INFORMATION REPORT" in template and PDF; a draft banner line; legal reference printed only if configured, otherwise a marker; PDF footer "CONFIDENTIAL - For Official Use Only" | PARTIALLY IMPLEMENTED | Wrong title; "official use" wording; a configuration path can still print a legal provision; the marker "[Legal provision - to be confirmed by officer]" itself occupies the sub-title position | `fir_service.py:53-58,378-389`; `pdf_service.py:259,366,375`; `config.py:57-58` |
| ADR-FIR-003: two-axis field status; provenance separate; AI never sets VERIFIED | Four marker strings inside the draft text; no status data. No VERIFIED concept exists, so the AI cannot set it | NOT IMPLEMENTED | No field records to carry state | `fir_service.py:342-376` |
| ADR-FIR-004: document workflow state separate from field state | Only a workflow state exists (`CaseStatusEnum`), duplicated on case and draft | PARTIALLY IMPLEMENTED (workflow half only) | No field state; duplication of status across two tables | `models.py:30-35,57-62,239-244`; `review.py:80-84` |
| ADR-FIR-005: unauthenticated review distinct from authenticated officer verification; typed name is not identity | No authentication. A free-text name is stored, optionally. UI and API wording say "Officer", "approved and finalized" | NOT IMPLEMENTED (distinction not represented); wording overstates | No identity-assurance record; labels imply officer approval | `review.py:86-90,100-105`; `schemas.py:209-213`; `Review.jsx:389-407,509-514`; `main.py:75,174` |
| ADR-FIR-006: explicit missing/not-applicable status in review UI; blank in rendered draft | Missing values print bracketed marker text in the draft and the PDF; UI shows the same text | NOT IMPLEMENTED; rendering contradicts the decision | Markers are rendered content, not interface status | `fir_service.py:292-293,301-328,346-364` |
| ADR-FIR-007: relative dates resolved only against an entered and confirmed reference date | Relative dates are not recognised at all | NOT IMPLEMENTED | No reference-date concept. No violation today, because nothing is resolved | `ner_service.py:203-210,248-253` |
| ADR-FIR-008: bilingual labels; statement content in original language, no automatic translation | One monolingual template per case language. Statement text is not translated or rewritten | PARTIALLY IMPLEMENTED | Labels are not bilingual. The no-translation half holds | `fir_service.py:46-252,274`; `ner_service.py:267-275` |
| ADR-FIR-009: attachment as three tables, 19 columns | No attachment | NOT IMPLEMENTED | Whole attachment absent | `fir_service.py:96-97` (one free-text accused slot) |
| ADR-FIR-010: character limits (open) | Only `min_length=1` on draft content and transcript text; `String(255)` on names | NOT IMPLEMENTED (and undecided) | Blocked on the open decision | `schemas.py:61,84,126,150,158`; `models.py:250-259` |
| ADR-FIR-011: retention and cascading deletion (open) | Cascade delete of the three child rows; file staging and removal; DRAFT-only deletion | PARTIALLY IMPLEMENTED for today's four tables | No retention design; new entities must join the cascade | `models.py:76-93`; `case_files.py:169-242`; `review.py:313-317` |
| ADR-FIR-012: human-entered values may render; AI values only after recorded human acceptance; document states no field is officer-verified | Every extracted candidate renders immediately as "Mentioned in statement: …"; no acceptance record; banner says "REQUIRES OFFICER VERIFICATION" but is editable text | NOT IMPLEMENTED; current behaviour contradicts the decision | No acceptance concept; no fixed statement on the document | `fir_service.py:57-58,405-416`; `pdf.py:26-88` |

### 4.2 Conceptual entities (spec section 5)

| Architecture Requirement | Current Implementation | Status | Gap | Evidence |
|---|---|---|---|---|
| Case | `cases` table | IMPLEMENTED | Language limited to `hi`/`en`; mixed speech is filed as one of them and that choice selects the template | `models.py:24-27,38-96`; `upload.py:102`; `whisper_service.py:222-253` |
| Transcript (versioned) | `transcripts`, one mutable row | PARTIALLY IMPLEMENTED | No versions (4.1) | `models.py:99-144` |
| Item 12 working account | None | NOT IMPLEMENTED | 4.1 | — |
| Informant | Template placeholders for name, address, contact number | NOT IMPLEMENTED as an entity | 7 of 10 item-6 blanks have no counterpart; no role assignment | `fir_service.py:81-85,312-314` |
| Victim; Witness | No victim concept. A template item "12. WITNESSES (if any)" that always prints a marker | NOT IMPLEMENTED | No records; the witness item is not on the specified form | `fir_service.py:114-115,324` |
| Occurrence | Two placeholders: one date slot, one time slot, filled with all extracted dates and all extracted times | NOT IMPLEMENTED as an entity | No day, range, period, precision or spoken form | `fir_service.py:67-69,287-288,307-308` |
| Accused; Accused physical description | One free-text slot, always a marker | NOT IMPLEMENTED | No records; no attachment | `fir_service.py:96-97,318` |
| Property | One free-text slot, always a marker; extraction deliberately removed and tested as removed | NOT IMPLEMENTED | No records, no values, no total | `fir_service.py:107-108,320-323`; `tests/test_fir_correctness.py:256,271` |
| Reporting details; Police station details; Registration details | Placeholders for district, police station, FIR number, report date/time, type of information, direction, beat, registering officer, rank; all print a marker unless supplied by API parameters the UI never sends | NOT IMPLEMENTED as entities | No input path in the UI; `district` has no API path; General Diary, year, FIR date, outside-limits fields absent | `fir_service.py:304-317,325-326`; `fir.py:71-78`; `schemas.py:190-195`; `Upload.jsx:136` |
| Legal classification | None. No acts or sections are generated, which is the required behaviour for AI | NOT IMPLEMENTED (no human-entry field) | Item 2 absent | `fir_service.py:15-17`; `tests/test_fir_correctness.py:89` |
| Investigation action | Blank lines "INVESTIGATION OFFICER" and "ACTION TAKEN" | NOT IMPLEMENTED | Four alternatives, I.O. rank/number, refusal, transfer, inquest reference, court despatch absent | `fir_service.py:136-139` |
| Extracted entity (candidate with span, extractor, score, status) | `raw_entities` JSON items with `entity_group`, `word`, `start`, `end`, `score`, `source`, `promoted` | PARTIALLY IMPLEMENTED | Not tied to a transcript version; no extractor version; three types only; no candidate lifecycle; diverges from the lists after an edit | `ner_service.py:153-173,344-366`; `ner.py:176-186` |
| Field value with revisions | None | NOT IMPLEMENTED | — | `models.py` (no such table) |
| Field provenance | Only inside `raw_entities` for extracted items; none for human edits | PARTIALLY IMPLEMENTED | No human-entry provenance, no origin on any rendered value | `models.py:190-194` |
| Review record with identity assurance | Two name strings and a notes field that is overwritten on status change | NOT IMPLEMENTED | No record per act, no assurance level, no scope | `models.py:245-259`; `review.py:86-93` |
| FIR document versions | One draft row per case; PDF files unrelated to any content revision | NOT IMPLEMENTED | A PDF cannot be traced to the content it was rendered from | `models.py:227-233`; `pdf_service.py:206-246` |

### 4.3 Field groups (spec section 3)

| Architecture Requirement | Current Implementation | Status | Gap | Evidence |
|---|---|---|---|---|
| Item 1 (5 fields): district, PS, year, FIR no., date | Placeholders for district, P.S., FIR no.; marker text | PARTIALLY IMPLEMENTED (layout only) | Year and date absent; no entry path; no VR-NOAI enforcement needed today because nothing fills them from speech | `fir_service.py:61-64,304-306` |
| Item 2 (3 fields): acts and sections | Absent | NOT IMPLEMENTED | — | — |
| Item 3(a) (6 fields): day, date from/to, time period, time from/to | One date slot and one time slot receiving all candidates | PARTIALLY IMPLEMENTED | Four of six absent; candidates not assigned; times split by a string heuristic | `fir_service.py:287-288,400-403` |
| Item 3(b), 3(c) (4 fields) | Report date and time placeholders; no General Diary | PARTIALLY IMPLEMENTED (layout only) | — | `fir_service.py:71-73,309-310` |
| Item 4: type of information | Placeholder, marker | PARTIALLY IMPLEMENTED (layout only) | No enumeration; "Electronic" not represented | `fir_service.py:75,311` |
| Item 5 (5 fields) | Direction, address, beat placeholders | PARTIALLY IMPLEMENTED | Address receives the same list as the informant's address; outside-limits fields absent | `fir_service.py:91-94,313,316` |
| Item 6 (10 fields) | Name, address, contact number | PARTIALLY IMPLEMENTED | Seven absent; name receives every person name; phone is the first 10-digit run with no span and no owner | `fir_service.py:290,312-314,418-432` |
| Items 7, 9: repeating accused and property entries | Single slots, marker | NOT IMPLEMENTED | No repetition, no structure | `fir_service.py:318,323` |
| Items 8, 10, 11, 15 | Absent | NOT IMPLEMENTED | — | — |
| Item 12: F.I.R. contents | Present as template item 10, verbatim transcript | PARTIALLY IMPLEMENTED; contradicts ADR-FIR-001 | 4.1 | `fir_service.py:99-101,319` |
| Item 13 (12 fields) and 14 | Blank lines; a complainant declaration and date line that the specified form does not have | PARTIALLY IMPLEMENTED (blank lines only) | Alternatives, read-over statement, officer number absent; unsourced declaration present | `fir_service.py:121-142` |
| Attachment (19 fields) | Absent | NOT IMPLEMENTED | — | — |

### 4.4 Cross-cutting rules (spec sections 4, 6, 7, 8)

| Architecture Requirement | Current Implementation | Status | Gap | Evidence |
|---|---|---|---|---|
| No fact is invented | Enforced in generator and extractor, with tests | IMPLEMENTED | Must not regress | `fir_service.py:6-17`; `ner_service.py:64-71`; `tests/test_fir_correctness.py:30-101`; `tests/test_ner_correctness.py:12-34` |
| VR-SPAN: AI value is a verbatim span | Enforced for model and regex output | IMPLEMENTED for the three types extracted | Phone number has no span; spans are not version-anchored | `ner_service.py:277-297,334-347`; `fir_service.py:418-432` |
| Class B and C fields never take AI values | No class B or C field is filled from speech | IMPLEMENTED in effect | Not enforced on data, because there is no field data; a spoken station name can enter `locations` and print under addresses | `fir_service.py:304-311,315-317`; `ner_service.py:194-200` |
| AI does not determine legal sections, FIR numbers, jurisdiction, GD, registration, action | None generated; tests forbid it | IMPLEMENTED | Must not regress | `tests/test_fir_correctness.py:69,89,144` |
| Role resolution (informant, victim, accused, witness) | None; all names offered as complainant candidates | NOT IMPLEMENTED | — | `fir_service.py:279-282,312`; `tests/test_fir_correctness.py:137` |
| Separate informant address and place of occurrence | Same list in both | NOT IMPLEMENTED | Cross-field assignment error by construction | `fir_service.py:313,316` |
| Human corrections preserved beside the original | All edits overwrite | NOT IMPLEMENTED | — | `fir.py:196`; `review.py:160`; `ner.py:176-186` |
| Distinguish AI-extracted, human-entered, human-accepted in the interface | Not possible; the store and API carry plain strings | NOT IMPLEMENTED | — | `schemas.py:89-119`; `Review.jsx:347-368` |
| Edge cases 8.1 to 8.17 | 8.3 (no "unknown" written automatically) and 8.15 (nothing invented about witnesses) hold by absence; the rest have no supporting data | NOT IMPLEMENTED except by absence | — | `fir_service.py:318,324` |

---

## 5. Critical Workflow Gap Analysis

### A. Recording to original transcript

- **Current behaviour.** The user selects an existing audio file; there is
  no in-browser recording (`Upload.jsx:43-60`). `upload_audio` validates
  extension and size, stores the file as `<case_id><ext>`, calls the cloud
  ASR, and creates `Case` and `Transcript` in one transaction
  (`upload.py:44-133`). On failure the audio is removed and the transaction
  rolled back (`upload.py:135-143`). Stored: text, uploaded filename,
  duration as a string, creation time.
- **Target behaviour.** The engine output is stored once as transcript
  version 1, immutable, with the recording reference and engine metadata
  where available (spec 4.2, 4.6 layer A).
- **Missing components.** Immutability; engine and model identifiers;
  confidence; the detected-language value as reported; any marker that this
  row is the original.
- **Data-integrity risks.** The original can be replaced later (workflow
  B). Metadata that the service already returns is lost at
  `upload.py:97-99`. Mixed-language speech is forced to `hi` or `en`
  (`whisper_service.py:222-253`), and that value later selects the template.
- **Dependencies.** None. This is the root of the dependency graph.

### B. Original transcript to corrected transcript

- **Current behaviour.** `PUT /api/upload/transcript/{case_id}` takes form
  text and assigns it to `transcript.text` (`upload.py:176-210`). No page
  calls it (`api.js:87-91` is exported and unused). The review page shows
  the transcript read-only (`Review.jsx:326-337`). Replacing the text does
  not re-run extraction or touch the draft.
- **Target behaviour.** A correction creates a new version that points to
  its parent and records author and time where supported; every version
  stays readable; values anchored to an older version are marked stale
  (spec 4.2, 4.3).
- **Missing components.** A version record; parent link; author, time and
  reason; a "current version" notion; staleness propagation; a correction
  UI showing original and corrected text together.
- **Data-integrity risks.** Critical. One request destroys the only copy of
  the engine output, at any case status including APPROVED. Existing
  `raw_entities` offsets then point into text that no longer exists.
- **Dependencies.** A. A decision on how schema changes are applied
  (section 12).

### C. Corrected transcript to entity extraction

- **Current behaviour.** `extract_entities` reads `transcript.text`, or
  text supplied in the request body, runs NER and overwrites the case's
  single `Entity` row (`ner.py:57-104`). Spans are offsets into whichever
  text was used; that text's identity is not recorded.
- **Target behaviour.** Extraction runs on a named transcript version and
  produces candidates, each with version, span, extractor identity and
  version, method and score (spec 4.2). Class A fields only. Candidates for
  persons, addresses and numbers are unassigned until a role is assigned.
- **Missing components.** Version anchoring; extractor version; candidate
  records; extractors for most class A fields (parentage, date of birth,
  occupation, delay reasons, property, accused description, relative
  dates); span for the phone number, which is found later by a different
  module (`fir_service.py:290,418-432`).
- **Data-integrity risks.** Re-extraction silently discards human edits to
  the lists (`ner.py:80-86`). Request-supplied text yields provenance
  against unstored text (`ner.py:58-60`). The configured model has no date
  label and is English-only (`ner_service.py:101-106`), so Hindi coverage
  is regex-only.
- **Dependencies.** B (versions to anchor to). The field model (workflow F)
  for candidates to attach to.

### D. Entity extraction to human review

- **Current behaviour.** The review page lists names, locations and
  dates/times and lets the user replace each list by editing
  comma-separated text (`Review.jsx:46-120,235-247`). `update_entities`
  assigns the new lists (`ner.py:176-186`) and leaves `raw_entities`
  unchanged. Editing entities does not change the draft; the regenerate
  route exists (`fir.py:207-239`) but no UI control calls it.
- **Target behaviour.** Per-field review: each candidate is shown with its
  source words and can be accepted, corrected, assigned to a field or role,
  or rejected. Each act is a review record with identity assurance
  `UNAUTHENTICATED` (spec 4.7). The interface shows availability state
  explicitly (ADR-FIR-006) and distinguishes AI-extracted, human-entered
  and human-accepted values (ADR-FIR-012).
- **Missing components.** Field-level data; acceptance; role assignment;
  review records; origin display; forms for the class B and C fields that
  only a human may enter; reference-date entry (ADR-FIR-007).
- **Data-integrity risks.** After an edit the lists and their provenance
  disagree. A value containing a comma is split in two
  (`Review.jsx:51-54`). A human correction is indistinguishable from an
  extracted value.
- **Dependencies.** C and F.

### E. Human review to Item 12 working account

- **Current behaviour.** There is no such step. The transcript is the
  narrative (`ner_service.py:267-275` → `fir.py:67` →
  `fir_service.py:285,319`). A human can change the narrative only by
  editing the whole draft text.
- **Target behaviour.** A human explicitly creates the working account,
  optionally starting from a transcript version they select; each revision
  records the version(s) it was prepared from; the account has its own
  history and stays in the statement's language (ADR-FIR-001, ADR-FIR-008).
- **Missing components.** The account object, its revisions and its
  transcript links; create/edit UI; the rule that item 12 renders only from
  the account.
- **Data-integrity risks.** Critical with respect to the decision: an
  unreviewed ASR transcript is rendered as the document's narrative, and
  ASR errors appear in a document titled as an FIR.
- **Dependencies.** B only. This can be built before the structured field
  model.

### F. Structured field data to FIR draft

- **Current behaviour.** There is no structured field data.
  `generate_fir_draft` formats strings into a text template
  (`fir_service.py:301-340`); the result is stored as one text
  (`fir.py:94-111`).
- **Target behaviour.** The draft is a rendering of field values. A value
  renders only if it is human-entered, or AI-originated and explicitly
  accepted by a human (ADR-FIR-012). Missing and not-applicable blanks are
  empty (ADR-FIR-006). Labels are bilingual (ADR-FIR-008). The document
  identifies itself as an academic prototype and says no field has had
  authenticated officer verification.
- **Missing components.** A registry of the 73 field IDs; field values with
  revisions, two-axis state and provenance; repeating entities; a render
  model; rendering eligibility.
- **Data-integrity risks.** Today the same location list fills two
  different fields and every name is offered as the complainant
  (`fir_service.py:312-316`). Unaccepted AI values are rendered.
- **Dependencies.** B, C, D, E.

### G. FIR draft to PDF

- **Current behaviour.** `GET /api/pdf/generate/{case_id}` renders the
  current draft text at any status and returns a new uniquely named file
  each time (`pdf.py:26-88`; `pdf_service.py:139-246`). The PDF adds its
  own title and footers and classifies lines as headings by keyword
  (`pdf_service.py:259-260,335-344,366-375`).
- **Target behaviour.** The PDF is rendered from the same render model as
  the draft, in the form's layout with bilingual labels and the three-table
  attachment, and is recorded as a document version tied to the revisions
  it shows (spec 5.1, 5.2 rule 9).
- **Missing components.** Layout renderer; attachment tables; document
  version record; the fixed prototype statement; working Devanagari font
  selection.
- **Data-integrity risks.** A PDF cannot be traced to the content it shows.
  A line of the narrative that contains a heading keyword is drawn as a
  heading and is not escaped (`pdf_service.py:299-310`), so statement text
  is interpreted as ReportLab markup. Hindi styling is built before any
  Devanagari font is registered (`pdf_service.py:43-45,120-128`): NOT
  VERIFIED at run time.
- **Dependencies.** F.

### H. Draft revision and regeneration

- **Current behaviour.** `update_fir_draft` and `edit_fir_content`
  overwrite `content` unless APPROVED (`fir.py:189-196`;
  `review.py:150-160`). `regenerate_fir` refuses when APPROVED
  (`fir.py:232-236`) and then calls `generate_fir`. `generate_fir` itself
  has no such check: it overwrites the draft, sets it to DRAFT and sets the
  case to DRAFT (`fir.py:94-98,113-115`). PDF regeneration replaces earlier
  PDFs after the new one is complete, and is refused when APPROVED
  (`pdf.py:136-199`).
- **Target behaviour.** Nothing is overwritten. Regenerating a rendering
  never discards human work, because human work lives in field values and
  the account, not in the rendered text (spec 5.2 rule 7).
- **Missing components.** Revision history; a draft that is derived, not
  edited as free text; consistent guards.
- **Data-integrity risks.** High. Regeneration discards every manual edit
  to the draft text with no trace. The unguarded generate route undoes an
  approval. No test covers either (section 9).
- **Dependencies.** F. The guard on `generate_fir` is independent and can
  be fixed at any time.

### I. Review and approval workflow

- **Current behaviour.** `update_case_status` checks the transition table
  and sets the status on case and draft (`review.py:67-84`). The name is
  optional on the server and is stored only for REVIEWED and APPROVED
  (`review.py:86-90`); the browser asks for it (`Review.jsx:203-206`).
  Notes replace earlier notes (`review.py:92-93`). There are no
  preconditions: a draft with every marker unresolved can be approved.
- **Target behaviour.** Workflow state stays separate from field state
  (ADR-FIR-004). Review by an unauthenticated person is recorded as such
  and is never described as officer verification or approval
  (ADR-FIR-005). The rules relating field states to workflow transitions
  are an open remainder of ADR-FIR-004.
- **Missing components.** Review records; identity assurance; honest
  labels; any link between field state and workflow.
- **Data-integrity risks.** High. "FIR has been approved and finalized"
  (`review.py:102`) and "Approve FIR" (`Review.jsx:509-514`) describe an
  act by an unidentified caller. A reviewer's name is not kept on
  rejection. Entity, transcript and entity-deletion routes work after
  approval (`ner.py:144-220`; `upload.py:176-210`).
- **Dependencies.** None for relabelling and guards. Authentication for
  anything beyond unauthenticated review.

---

## 6. Data Model Gap Analysis

No schema or migration is proposed here; this maps what exists to what the
specification's conceptual model needs.

### 6.1 Existing entities

| Existing | Verdict | Reason |
|---|---|---|
| `Case` (`models.py:38-96`) | Retain | Fits as the container. Its `status` is the workflow state of ADR-FIR-004 |
| `Transcript` (`models.py:99-144`) | Modify, or retain as the case-level record and add versions beside it | One mutable row cannot be layers A and B. `duration_seconds` is a string; there is no engine metadata and no `updated_at` |
| `Entity` (`models.py:147-211`) | Supersede over time | One row of three lists cannot hold roles, repeated persons, property, per-value state or history. `raw_entities` is the one part whose shape (span, source, score) carries forward into candidates |
| `FIRDraft` (`models.py:214-276`) | Modify role | In the target, a draft is a rendering of field values, not the place where facts live. `reviewed_by` and `approved_by` are unverified text and should not be read as identity. `status` duplicates `Case.status` |

### 6.2 New entities required

| Conceptual entity (spec 5.1) | Relationship and cardinality | Versioning | Provenance | Review record | State |
|---|---|---|---|---|---|
| Transcript version | Case 1 → 1..n; each version → 0..1 parent | Append-only; version 1 immutable | Engine metadata on version 1; author, time, reason on later versions | Not required | None |
| Item 12 working account, with revisions | Case 1 → 0..1 account → 1..n revisions; revision n..m transcript versions | Own revision history | Author and time per revision; origin is always human | A review act may reference a revision | Availability and verification of `IIF1.12.FIR_CONTENTS` |
| Field value, with revisions | Case 1 → 1 per field instance; repeating groups hold one per record | Append-only revisions | One provenance record per revision: origin (`AI_EXTRACTED`, `AI_SUGGESTED`, `HUMAN_ENTERED`, `SYSTEM_GENERATED`), and for AI values the span and extractor | Acceptance is a review record against one revision | Two axes on the field (spec 6.2) |
| Extracted candidate | Transcript version 1 → 0..n | Immutable once written | Span, extractor identity and version, method, score | — | Candidate status: unassigned, promoted, discarded |
| Person mention and role assignment | Case 1 → 0..n persons; person 1 → 0..n role assignments (informant, victim, accused, witness, other) | Assignments are revisable, history kept | As field values | As field values | As field values |
| Informant | Case 1 → 1 | Via field values | — | — | — |
| Victim; Witness | Case 1 → 0..n each | Via field values | — | — | No form position (spec 3.12) |
| Occurrence | Case 1 → 1 | Via field values | Spoken form and precision kept with each date and time | — | — |
| Accused, with physical description | Case 1 → 0..n accused → 0..1 description row (18 descriptive columns) | Via field values | — | — | Category set by a human only |
| Property item | Case 1 → 0..n | Via field values | — | — | — |
| Reporting, police station, registration, legal classification, investigation action | Case 1 → 1 each (legal classification 0..n rows) | Via field values | Origin must not be AI (VR-NOAI) | — | `OFFICER_ENTRY_REQUIRED` until entered |
| Review record | Case 1 → 0..n; each references a field revision, an account revision, a section or the document | Append-only | Reviewer text, identity assurance (`UNAUTHENTICATED` today), time | Is the record | Does not move the verification axis when unauthenticated |
| Reference date (ADR-FIR-007) | Case 1 → 0..1, human-entered and confirmed | Revisable, history kept | Human origin | — | — |
| Document version | Case 1 → 0..n | Append-only | The field and account revisions rendered, layout version, file reference | — | Workflow state stays on the case |

### 6.3 Requirements that cut across entities

- **Field-state persistence.** Availability, verification and the UNCLEAR
  reason are stored per field, not derived from text. The combinations in
  spec 6.3 are enforced on write. VERIFIED is not settable while there is
  no authentication.
- **Provenance persistence.** Origin is stored per revision and is
  independent of state. Human acceptance of an AI value is a review
  record; it does not change the value's origin.
- **Versioning.** Transcript versions, account revisions, field revisions,
  role assignments, review records and document versions are append-only
  for the life of a case. How long a case lives, and what deletion
  removes, is ADR-FIR-011 (open).
- **Cascade.** Today deletion relies on ORM cascades declared on `Case`
  (`models.py:76-93`) and on filename matching for files
  (`case_files.py:118-131`). Every new entity must be reachable from that
  cascade, or deletion will leave orphans.
- **Schema evolution.** `create_all` (`database.py:82`) creates missing
  tables and never alters existing ones. Purely additive tables are cheap;
  changes to `transcripts`, `entities` or `fir_drafts` need a decision on
  migrations (section 12).
- **Field registry.** The 73 field IDs, their class, type, cardinality and
  AI eligibility (spec section 3) need a single machine-readable source
  that backend validation, the review UI and the renderer all read. None
  exists.

---

## 7. API and Frontend Gap Analysis

Existing routes are extended where that is safe. New routes are proposed
only where no existing route has the right meaning.

### 7.1 API capabilities

| Capability | Purpose | Similar implementation today | Missing behaviour | Dependencies |
|---|---|---|---|---|
| Read transcript versions | Show original and corrections | `GET /api/upload/transcript/{id}` returns the single row (`upload.py:146-173`) | Version list, a selected version, version metadata. The existing route can return the current version unchanged for compatibility | Transcript versions |
| Correct transcript | Create layer B | `PUT /api/upload/transcript/{id}` (`upload.py:176-210`) | Create a version instead of overwriting; record author text and time; return the new version; never alter version 1 | Transcript versions |
| Extract on a version | Anchor candidates | `POST /api/ner/extract/{id}` (`ner.py:25-110`) | Record the version used; stop accepting unstored request text, or store it as a version first; do not discard human work on re-run | Transcript versions; candidates |
| Read fields | One structured view of the 73 fields with state, origin and review status | `GET /api/review/case/{id}` returns transcript, entities and draft text (`review.py:219-253`) | Field values, states, provenance; can be added to this response or served beside it | Field model |
| Enter or correct a field value | Human entry, including class B and C fields | `PUT /api/ner/entities/{id}` replaces whole lists (`ner.py:144-191`); three optional parameters on generate (`schemas.py:190-195`) | Per-field write creating a revision with human origin; class and type validation; VR-NOAI | Field model |
| Accept, reject or assign a candidate | The recorded human acceptance of ADR-FIR-012; role and field assignment | None | Review record against a specific revision; role assignment for persons, addresses, numbers | Field model; candidates |
| Set availability explicitly | NOT_PROVIDED and NOT_APPLICABLE by a human (ADR-FIR-006) | None | State change with a review record; AI may not set NOT_APPLICABLE | Field model |
| Manage repeating records | Accused, description rows, property items, acts and sections | None | Create, order, remove (as a recorded act, not a silent delete) | Field model |
| Reference date | Enter and confirm the date for resolving relative expressions (ADR-FIR-007) | None | Human entry and confirmation; suggestions only after it exists | Field model |
| Item 12 working account | Create and revise layer C | `PUT /api/fir/draft/{id}` and `PUT /api/review/edit/{id}` edit the whole draft text (`fir.py:157-204`; `review.py:117-170`) | Separate account with revisions and transcript links; explicit creation | Transcript versions |
| Render draft | Produce the draft view from field values | `POST /api/fir/generate/{id}` (`fir.py:25-123`) | Render from fields with eligibility rules; never overwrite human work; refuse or version when the case is past DRAFT | Field model; account |
| Workflow transition | Record a review act and move workflow state | `PUT /api/review/status/{id}` (`review.py:26-114`) | Review record with identity assurance; wording that does not claim officer approval; guards made consistent across routes | None for relabelling |
| PDF | Render a document version | `GET /api/pdf/generate/{id}` and related (`pdf.py`) | Record what was rendered; layout renderer. File safety behaviour must stay as it is | Render model |
| History | Read revisions and review records | None | Read-only listing per field, account and transcript | All of the above |

Two existing duplicates should be reduced, not multiplied: draft text can be
edited through both `PUT /api/fir/draft/{id}` and `PUT /api/review/edit/{id}`
with different note handling (`fir.py:198-199` against `review.py:162-165`).

### 7.2 Frontend workflows

| Interaction | Exists today | Missing | Dependencies |
|---|---|---|---|
| Upload and transcribe | Yes (`Upload.jsx:102-156`) | The automatic chain into extraction and generation hides every review point; language shown is a forced `hi`/`en` | None |
| View original and corrected transcript | Read-only single text (`Review.jsx:326-337`) | Version selector; correction editor; original always visible | Transcript versions API |
| Review candidates | Three editable lists (`Review.jsx:340-386`) | Per-candidate source words, accept/reject/assign, role assignment | Field and candidate APIs |
| See field origin and review status | No | Visual distinction of AI-extracted, AI-suggested, human-entered, human-accepted (ADR-FIR-012) | Field API |
| See missing and not-applicable status | Only as bracketed text inside the draft | Explicit status per field (ADR-FIR-006) | Field API |
| Enter police-record and legal/procedural fields | No form; typing into the draft text | Structured forms for items 1, 2, 3(b), 3(c), 4, 5(a), 5(c), 11, 13, 15 | Field API |
| Enter repeating records | No | Accused, description, property editors | Field API |
| Prepare Item 12 working account | No | Editor with transcript beside it and version links | Account API |
| Reference date | No | Entry and confirmation control | Field API |
| Draft view | Text block and textarea (`Review.jsx:463-479`) | Form-shaped, bilingual, read-only rendering derived from fields | Render API |
| Workflow controls | "Mark as Reviewed", "Approve FIR", "Reject FIR" with a typed "Officer Name" (`Review.jsx:389-407,486-516`) | Wording that says the reviewer is unauthenticated; no claim of officer approval | None |
| PDF download | Available at every status (`Review.jsx:562-580`) | Prototype statement on the document; clear draft labelling | Render model |
| Recording guide | Eight prompts (`Upload.jsx:168-225`) | Does not match item 6 (spec 9.3 point 2). Whether to keep, change or drop it is a product question, and the ASR corpus design advises against using its sentences as prompts | None |

---

## 8. Document Generation Gap Analysis

### 8.1 Structure

| Specification | Current generator | Evidence |
|---|---|---|
| Title "CaseSync FIR Draft — Academic Prototype"; no statutory sub-title (ADR-FIR-002) | "FIRST INFORMATION REPORT", then a configurable legal reference or a marker in the sub-title position; PDF adds "FIRST INFORMATION REPORT (FIR)" | `fir_service.py:53-54`; `pdf_service.py:259` |
| 15 items and an attachment | 12 items in a different order with different content | `fir_service.py:60-142` |
| Bilingual labels on one form (ADR-FIR-008) | English or Hindi, by case language | `fir_service.py:274` |
| Statement that no field has undergone authenticated officer verification (ADR-FIR-012) | A banner "DRAFT - SYSTEM-GENERATED FROM AUDIO TRANSCRIPT. REQUIRES OFFICER VERIFICATION." that is ordinary editable text; absent from the PDF's own header and footer | `fir_service.py:57-58`; `pdf_service.py:359-377` |

### 8.2 Missing fields

No counterpart of any kind: item 1 year and date; all of item 2; day,
date-to, time period and time-to in 3(a); 3(c) General Diary; 5(c); item 6
father's/husband's name, date/year of birth, nationality, passport (three
blanks), occupation; items 8, 10, 11, 15; in item 13 the I.O. rank and
number, refusal reason, transfer station and district, read-over statement
and officer number; all 19 attachment columns. That is 50 of the 73
fields. The remaining 23 have a placeholder or a blank line (the count of
fields marked PART in section 3 of the specification); none has a
structured value. Item 13's "ACTION TAKEN" is one blank line, with none of
the four printed alternatives.

### 8.3 Incorrect mappings

| Issue | Evidence |
|---|---|
| Every extracted location is printed as both the complainant's address and the place of occurrence | `fir_service.py:313,316` |
| Every extracted person name is printed as a complainant-name candidate | `fir_service.py:312` |
| The first 10-digit run anywhere in the statement is printed as the complainant's contact number | `fir_service.py:290,314,418-432` |
| All dates go to one occurrence-date slot and all times to one time slot; a reporting date said aloud is offered as an occurrence date | `fir_service.py:287-288,307-308` |
| A "WITNESSES" item and a complainant declaration with a date line, neither of which is on the specified form | `fir_service.py:114-126` |
| `STATION` repeats the police station in a police-use block that the specified form does not have in that shape | `fir_service.py:132-134` |

### 8.4 Item 12

The narrative is the whole transcript, inserted automatically
(`fir_service.py:285,319`), under the template's own item 10. Under
ADR-FIR-001 item 12 must render only a human-prepared working account, and
must be empty until one exists.

### 8.5 Attachment

Nothing exists. The target is three tables with columns 1 to 7, 8 to 13 and
14 to 19, one row per accused for whom at least one particular is stated
(spec 2.17, 3.10; ADR-FIR-009). The current PDF builder has no table
rendering in use; `Table` and `TableStyle` are imported and unused
(`pdf_service.py:19-22`).

### 8.6 Rendering eligibility

Today every extracted value renders. The target rule (spec 6.3 rule 5,
interim): a PROVIDED value renders when its origin is human entry, or when
it is AI-originated and a review record shows explicit human acceptance of
that revision. Everything else leaves the blank empty. Bracketed marker
text does not appear in the rendered document (ADR-FIR-006).

### 8.7 Existing safety and correctness behaviour that must not regress

| Behaviour | Evidence | Tests |
|---|---|---|
| PDF written to a temporary name and linked atomically to a unique final name; an existing PDF is never truncated or overwritten | `pdf_service.py:161-246` | `tests/test_case_deletion.py:625-930` |
| File ownership by complete case UUID; legacy prefix files never attributed | `case_files.py:76-115` | `tests/test_case_deletion.py:218-390` |
| Regeneration removes old PDFs only after the new one is complete; refused for approved cases | `pdf.py:136-199` | `tests/test_case_deletion.py:394-530,730` |
| Case deletion stages files, deletes rows, restores on failure | `case_files.py:169-242` | `tests/test_case_deletion.py:59-165,539-563` |
| Nothing invented; no random identifiers; no default station; no legal conclusion | `fir_service.py:292-328` | `tests/test_fir_correctness.py:30-101,144` |
| Extracted values are exact source spans; uncertain model output not promoted | `ner_service.py:277-369` | `tests/test_ner_correctness.py:34-182` |
| Generic error bodies; no complaint text in logs or URLs | `main.py:98-149`; `core/errors.py` | `tests/test_error_disclosure.py`; `tests/test_privacy.py` |
| Body text is HTML-escaped before being given to ReportLab | `pdf_service.py:312-314,346-357` | NOT VERIFIED (no test found by name) |

Known defects in the current PDF builder that a new renderer should not
inherit: keyword heading detection and unescaped heading lines
(`pdf_service.py:299-310,335-344`); style creation before font registration
(`pdf_service.py:43-45`); a font search list that omits the fonts the
container installs (`pdf_service.py:55-65`; `backend/Dockerfile:13`).

---

## 9. Data Integrity and Safety Risks

Severity reflects consequence for the integrity of case data and for what
the output implies, within an academic prototype using fictional data.

### Critical

| ID | Risk | Evidence | Consequence |
|---|---|---|---|
| R-01 | The original transcript can be overwritten, at any status, with no record | `upload.py:176-210` | The only copy of the engine output is lost; extraction provenance becomes meaningless; ADR-FIR-001 cannot be met while this route behaves this way |
| R-02 | The ASR transcript is rendered as the narrative with no human step | `ner_service.py:267-275`; `fir_service.py:285,319`; `Upload.jsx:109-140` | Recognition errors appear in the draft and PDF as the account; contradicts ADR-FIR-001 |
| R-03 | AI-extracted values render in the draft and PDF without human acceptance | `fir_service.py:405-416`; `pdf.py:26-88` | Contradicts ADR-FIR-012; values of unresolved role are printed under specific headings |
| R-04 | An approved draft is overwritten and reset to DRAFT by the generate route | `fir.py:94-98,113-115` | The application's only "final" state can be undone silently by one request; no test covers it |

### High

| ID | Risk | Evidence | Consequence |
|---|---|---|---|
| R-05 | No history for draft text, entity lists or notes; regeneration discards manual edits | `fir.py:196`; `review.py:92-93,160`; `ner.py:80-86,176-186` | Human corrections cannot be shown, audited or recovered |
| R-06 | Entity lists and their provenance diverge after an edit; extraction can run on unstored text | `ner.py:58-60,176-186` | A displayed value may have no source, or a source that points elsewhere |
| R-07 | Cross-field assignment by construction: one location list in two fields; all names as complainant; first phone number as the complainant's | `fir_service.py:290,312-316` | A third party's name, address or number is printed against the complainant |
| R-08 | Approval is an unauthenticated flag presented as officer approval; the name is optional | `review.py:86-90,100-105`; `schemas.py:209-213`; `Review.jsx:509-514` | Output and interface imply an identity and authority that do not exist; contradicts ADR-FIR-005 |
| R-09 | The document presents itself as an FIR for official use, and can carry a configured legal provision | `fir_service.py:53`; `pdf_service.py:259,375`; `config.py:57-58` | Contradicts ADR-FIR-002 |
| R-10 | A PDF can be produced at any status, any number of times, and is not tied to a content revision | `pdf.py:26-88`; `tests/test_case_deletion.py:448-467` | Several differing PDFs of one case can exist with nothing recording which content each shows |

### Medium

| ID | Risk | Evidence | Consequence |
|---|---|---|---|
| R-11 | No separation of informant, victim and witness; no structure for multiple accused or properties | `models.py:147-211`; `fir_service.py:312-324` | The specification's central data cannot be represented |
| R-12 | Statement text can be drawn as a heading and passed to ReportLab unescaped | `pdf_service.py:299-310,335-344` | Misformatted narrative; statement content interpreted as markup; possible generation failure. NOT VERIFIED at run time |
| R-13 | Devanagari font probably not applied; installed container fonts not searched | `pdf_service.py:43-65,120-128`; `backend/Dockerfile:13` | Hindi PDFs may not render legibly. NOT VERIFIED at run time |
| R-14 | Entity edit, entity deletion and transcript edit are not blocked after approval | `ner.py:144-220`; `upload.py:176-210` | Source data of an approved case can change |
| R-15 | No schema migration mechanism | `database.py:82` | Changes to existing tables will not reach an existing database |
| R-16 | ASR metadata discarded; language forced to two values that also select the template | `upload.py:97-102`; `whisper_service.py:222-253` | Layer A metadata unavailable; mixed-language cases misfiled |
| R-17 | Deletion semantics are narrow and retention is undefined | `review.py:313-317`; `case_files.py:169-242` | New versioned data has no defined lifetime (ADR-FIR-011 open) |

### Low

| ID | Risk | Evidence | Consequence |
|---|---|---|---|
| R-18 | Names and text say "Whisper" and "multilingual BERT" for a Deepgram client and an English model | `whisper_service.py:295-301`; `main.py:72-73`; `ner_service.py:10-13`; `Upload.jsx:491` | Misleading to maintainers and users |
| R-19 | Unused settings `NER_MODEL` and `HINDI_FONT_PATH` | `config.py:46,64`; `ner_service.py:83,101-106` | Configuration that does nothing |
| R-20 | Comma-separated entity editing splits values containing commas | `Review.jsx:51-54` | Addresses are broken apart |
| R-21 | Mixed clocks: UTC in models, local time in generator and notes | `models.py:63-73`; `fir_service.py:277`; `review.py:164` | Inconsistent timestamps once history exists |
| R-22 | No frontend tests; workflow transitions have no dedicated backend test | `frontend/` (no test files); `tests/` inventory | Regressions in review flow would go unnoticed |
| R-23 | README inaccuracies reported by the supporting audit | NOT VERIFIED in this audit | Documentation debt |

### Test coverage summary

| Behaviour | Covered? | Evidence |
|---|---|---|
| No invention in generation; legal reference handling | Yes | `tests/test_fir_correctness.py:30-271` |
| Span-grounded extraction | Yes | `tests/test_ner_correctness.py:12-182` |
| PDF file safety, ownership, regeneration | Yes, extensively | `tests/test_case_deletion.py:218-930` |
| Case deletion and file cleanup | Yes | `tests/test_case_deletion.py:59-165` |
| Error disclosure and privacy | Yes | `tests/test_error_disclosure.py`; `tests/test_privacy.py` |
| Draft edit refused when approved | Yes, one route | `tests/test_privacy.py:212` |
| Status transition table | Not found (one invalid-value test only) | `tests/test_error_disclosure.py:401` |
| Generate route against an approved draft | Not found | — |
| Transcript update, entity update, entity deletion | Not found, beyond invalid-ID handling | `tests/test_error_disclosure.py:375` |
| Any frontend behaviour | No | — |

Tests that will need to change when the architecture is implemented:

- `tests/test_fir_correctness.py` almost throughout. It asserts on the
  current template's labels and markers (for example `:105-107` the banner
  text, `:125-134` label lookups such as "5. NAME OF COMPLAINANT:",
  `:129` the transcript appearing verbatim in the draft, `:137-141`
  candidates printed in the draft). The intentions (nothing invented, no
  legal reference assumed) carry over; the assertions do not.
- `tests/test_ner_correctness.py:61` (incident is the verbatim transcript),
  once the narrative is no longer derived by the extractor.
- `tests/test_privacy.py:224-240`, which lists parameter names that must
  not travel in URLs; new field names must be added.
- `tests/test_error_disclosure.py:269,405`, which enumerate routes and
  successful paths.
- `tests/conftest.py:87-111` (`make_case`), which builds the current model
  shape.
- `tests/test_case_deletion.py` should pass unchanged; it is the regression
  net for file safety.

---

## 10. Implementation Roadmap

Milestones are ordered by dependency. Each is sized to be reviewed on its
own. None requires authentication. Nothing here redefines an ADR.

### Dependency overview

```
M1 Transcript versions ──┬─> M3 Item 12 working account ──┐
                         └─> M5 Candidates and roles ─────┤
M2 Workflow integrity (independent)                       ├─> M7 Structured draft ─> M8 PDF layout ─> M9 Integration
M4 Field model, state, provenance ─> M5 ─> M6 Review UI ──┘
```

### 10.1 Essential academic prototype capabilities

#### M1 — Transcript versioning (ADR-FIR-001 layers A and B)

- **Objective.** The original ASR output is immutable; corrections are
  versions.
- **Scope.** Version records with parent link, author text, time, reason;
  ASR metadata captured on version 1; `PUT /api/upload/transcript/{id}`
  creates a version; read routes return the current version by default and
  can list versions; extraction records which version it used and no longer
  accepts unstored text.
- **Files likely affected.** `backend/models/models.py`,
  `backend/schemas/schemas.py`, `backend/routes/upload.py`,
  `backend/routes/ner.py`, `backend/routes/review.py` (case detail),
  `backend/services/case_files.py` only if deletion needs it,
  `backend/tests/conftest.py`, new tests.
- **Dependencies.** Decision on schema evolution (section 12, O-1).
- **Deliverables.** Model, routes, tests, a short note in the specification
  section 9 marking the capability implemented.
- **Acceptance criteria.** No route can change version 1. A correction
  yields a new version whose parent is recorded. Entity provenance names a
  version. Case deletion removes all versions. Existing tests pass, or
  change only where they construct a `Transcript`.
- **Tests required.** Version 1 immutability through every route;
  correction creates a version; version listing; extraction on a chosen
  version; deletion cascade; ASR metadata stored when the service returns
  it and absent without error when it does not.
- **Risks.** Schema change on existing databases; keeping the current
  response shape so the frontend keeps working.

#### M2 — Workflow integrity and honest labelling (ADR-FIR-002, ADR-FIR-005)

- **Objective.** Remove silent state reversal and wording that overstates
  identity or status.
- **Scope.** Guard `generate_fir` and the entity and transcript write
  routes consistently with the existing approved-state rule; reword API
  messages and UI labels so that review is described as unauthenticated;
  title the draft and PDF "CaseSync FIR Draft — Academic Prototype"; remove
  "For Official Use Only"; add the fixed statement that no field has
  undergone authenticated officer verification; decide the fate of the
  `FIR_LEGAL_REFERENCE_*` settings (section 12, O-3).
- **Files likely affected.** `backend/routes/fir.py`, `ner.py`,
  `upload.py`, `review.py`; `backend/services/fir_service.py`,
  `pdf_service.py`; `frontend/src/pages/Review.jsx`, `Upload.jsx`,
  `Dashboard.jsx`; `backend/tests/test_fir_correctness.py` and new tests.
- **Dependencies.** None.
- **Deliverables.** Guards, labels, tests for the transition table and the
  guards.
- **Acceptance criteria.** No request moves an approved case back to DRAFT
  except through the documented transition table. No text in API, UI or
  document describes an unauthenticated act as officer approval or
  verification. Document title and statement are present and are not part
  of the editable text.
- **Tests required.** Generate on an approved case; writes after approval;
  full transition table; document title and statement in text and PDF.
- **Risks.** `test_fir_correctness.py` legal-reference tests depend on the
  current sub-title behaviour.

#### M3 — Item 12 working account (ADR-FIR-001 layer C)

- **Objective.** Item 12 comes only from a human-prepared account.
- **Scope.** Account and revisions with transcript-version links; explicit
  create and edit; the draft narrative reads the account and is empty when
  none exists; remove the automatic transcript-to-narrative path; editor in
  the review page beside the transcript.
- **Files likely affected.** `models.py`, `schemas.py`, a new route module
  or `routes/fir.py`, `fir_service.py`, `ner_service.py` (stop treating the
  incident as narrative), `Review.jsx`, `api.js`, tests.
- **Dependencies.** M1.
- **Deliverables.** Account API and UI; updated generator input.
- **Acceptance criteria.** With no account, item 12 is empty. Creating or
  editing an account never changes a transcript version, and the reverse.
  Each account revision lists the transcript version(s) used. No code path
  writes account text without a human request. Text is stored exactly as
  entered, in its original language.
- **Tests required.** Empty-by-default; explicit creation; revision
  history; traceability; no automatic population after upload, extraction
  or generation.
- **Risks.** `test_fir_correctness.py:129` and
  `test_ner_correctness.py:61` encode the current behaviour.

#### M4 — Field model, state and provenance (ADR-FIR-003, ADR-FIR-004)

- **Objective.** Fields exist as data.
- **Scope.** A machine-readable registry of the 73 field IDs from the
  specification; field values with append-only revisions; the two axes with
  the allowed combinations of spec 6.3; origin per revision; review records
  with identity assurance; repeating groups (acts and sections, accused,
  description rows, property items); VR-NOAI on class B and C fields;
  VERIFIED not settable. Backend only.
- **Files likely affected.** `models.py`, `schemas.py`, new service and
  route modules, tests.
- **Dependencies.** O-1. Independent of M1 to M3 in code, but candidate
  spans need M1.
- **Deliverables.** Registry, model, read and write API, tests.
- **Acceptance criteria.** Every forbidden state pair is rejected. An AI
  origin on a class B or C field is rejected. No API path sets VERIFIED.
  Every write creates a revision; nothing is updated in place.
- **Tests required.** State matrix (twelve pairs); class rules; revision
  append-only; review record creation; repeating-group cardinality.
- **Risks.** Largest design surface; length limits are undecided
  (ADR-FIR-010), so validation must not hard-code limits as requirements.

#### M5 — Extraction as candidates; role and field assignment

- **Objective.** Extraction feeds fields without deciding them.
- **Scope.** Candidates anchored to a transcript version; mapping of
  existing PER, LOC and date output to candidates; phone number as a
  candidate with a span; no automatic assignment of persons, addresses or
  numbers to roles; staleness when a new transcript version is created.
  New extractors only where a rule can be written without guessing.
- **Files likely affected.** `ner_service.py`, `routes/ner.py`,
  `fir_service.py` (remove `_extract_phone` use), tests.
- **Dependencies.** M1, M4.
- **Acceptance criteria.** Every candidate names a version and span. No
  candidate populates a class B or C field. No field is PROVIDED by
  extraction where the role is unresolved; it is UNCLEAR with a reason.
- **Tests required.** Anchoring; staleness; role-unresolved state; phone
  span; existing span-grounding tests still pass.
- **Risks.** Temptation to add heuristics that assign roles. The
  specification allows suggestions only, shown as such.

#### M6 — Human review workflow and entry forms (ADR-FIR-006, 007, 012)

- **Objective.** A person can review, accept, correct, enter and mark
  fields, and can see what each value is.
- **Scope.** Per-field accept, reject, assign and edit; forms for class B
  and C fields; explicit NOT_PROVIDED and NOT_APPLICABLE; reference-date
  entry and confirmation; repeating-record editors; visible origin and
  review status; history view. Replaces the comma-separated lists.
- **Files likely affected.** `frontend/src/pages/Review.jsx` (likely split
  into components), `api.js`, `store/useStore.js`, review routes, tests.
- **Dependencies.** M4, M5.
- **Acceptance criteria.** An AI value cannot become renderable without a
  recorded acceptance. A relative date is not resolved until a reference
  date has been entered and confirmed. The interface never labels the user
  an officer or a value verified.
- **Tests required.** Backend tests for acceptance and reference-date
  rules; frontend tests need a test runner, which the project does not have
  (section 12, O-5).
- **Risks.** Largest frontend change; no existing frontend test safety net.

#### M7 — Structured draft generation

- **Objective.** The draft is a rendering of field values in the specified
  item order.
- **Scope.** A render model built from fields, the account and the
  eligibility rule; bilingual labels from the registry; empty blanks for
  missing and not-applicable fields; retirement of the 12-item string
  templates and of free-text draft editing as the place where facts are
  recorded.
- **Files likely affected.** `fir_service.py`, `routes/fir.py`,
  `routes/review.py`, `Review.jsx`, `test_fir_correctness.py` (rewritten to
  the same intentions).
- **Dependencies.** M3, M4, M6. Hindi label verification (S-1) before
  labels are treated as final.
- **Acceptance criteria.** All 15 items and the attachment appear. No
  unaccepted AI value and no marker text appears. Regenerating changes
  nothing that a human entered.
- **Tests required.** Eligibility matrix; blank rendering; label presence
  in both languages; no-invention tests carried over.
- **Risks.** Deciding what happens to existing free-text drafts.

#### M8 — PDF rendering of the form layout

- **Objective.** A PDF of the same render model, safely produced.
- **Scope.** Layout with bilingual labels; three attachment tables;
  Devanagari font selection that works in the container; document version
  records; removal of keyword heading detection. Reuse the existing atomic
  write and ownership code unchanged.
- **Files likely affected.** `pdf_service.py`, `routes/pdf.py`,
  `backend/Dockerfile` (fonts), tests.
- **Dependencies.** M7. O-4 (PDF availability by workflow state).
- **Acceptance criteria.** PDF content equals the render model. Statement
  text is never interpreted as markup. Every existing test in
  `test_case_deletion.py` passes unchanged.
- **Tests required.** Text extraction from a generated PDF against the
  render model; Hindi rendering check; escaping; document version record.
- **Risks.** ReportLab complex-script shaping for Devanagari is NOT
  VERIFIED and may need a different approach.

#### M9 — Integration, regression and documentation

- **Objective.** One coherent path from upload to PDF, with the old paths
  removed and the documentation true.
- **Scope.** End-to-end tests on synthetic data; removal of superseded
  routes and of `Entity` list editing; correction of README and API
  descriptions; update of the specification's section 9; mapping of the ASR
  evaluation entity categories to field IDs (spec 9.3 point 5) as
  documentation only.
- **Dependencies.** M1 to M8.
- **Acceptance criteria.** The specification's acceptance criteria 18 to 20
  hold in the running application. No document or interface text claims
  verification, approval by an officer, or registration.

### 10.2 Future authentication-dependent capabilities

Not part of the roadmap above, and not prerequisites for it.

| Capability | Why it needs authentication |
|---|---|
| VERIFIED on the verification axis | Defined as authenticated officer verification (spec 6.2) |
| `V-ENT`: class B and C entry counting as verification | Requires an identified officer (spec 4.1 rule 4) |
| Review records with identity assurance `AUTHENTICATED_OFFICER` | Same |
| The target rendering rule (only VERIFIED renders) | Replaces the interim rule of ADR-FIR-012 |
| Any wording such as "approved by an officer" | ADR-FIR-005 |
| Authorization by role (who may transition workflow, delete, export) | No roles exist |

### 10.3 Open questions that block specific decisions

| Question | Blocks | Does not block |
|---|---|---|
| Schema evolution mechanism (O-1) | M1 design detail, M4 | Audit and planning |
| ADR-FIR-010 character limits | Final validation limits in M4 and M6 | Building the model with limits configurable and unset |
| ADR-FIR-011 retention and deletion | Lifetime of versions and history; deletion of non-DRAFT cases | M1 to M8, if new data simply follows today's case cascade |
| ADR-FIR-004 open remainder (field state versus workflow transitions) | Any gating of REVIEWED or APPROVED on field states | Everything else |
| Q-SRC-12 Hindi label verification | Final labels in M7 and M8 | English labels and structure |
| Q-SRC-02, Q-SRC-03 (item 3(a) meanings) | Final labels and input types for those blanks | Holding conventions already in the specification |

---

## 11. Recommended First Implementation Milestone

**M1 — Transcript versioning.**

**Why first.**

- It removes the one defect that destroys source data (R-01).
- Everything else in the architecture refers to a transcript version:
  candidate spans, staleness, the Item 12 account's traceability, document
  versions. Building any of those first would mean building them on a
  mutable text and redoing them.
- It depends on no open question about the form, the law or the
  interface. The only decision it needs is how the schema change is
  applied.
- It is small: one model area, two routes that write, two that read, and
  tests. It changes no document output and no review screen.

**What it includes.**

1. Transcript version records: version number, parent, text, author text
   as typed (recorded as unauthenticated), time, optional reason.
2. Version 1 created at upload with the ASR metadata the service already
   returns: service name, model, confidence, detected language, duration.
3. `PUT /api/upload/transcript/{id}` creates a new version and never
   alters an existing one.
4. Read routes return the current version by default, keeping today's
   response shape, and can list versions and return a chosen one.
5. Extraction records the transcript version it ran on, and no longer runs
   on text that is not a stored version.
6. Case deletion removes all versions.
7. Tests for all of the above.

**What it explicitly excludes.**

- Any transcript correction user interface.
- The Item 12 working account (M3).
- Any field model, state, provenance or review record (M4).
- Any change to extraction logic, the FIR template, the PDF or the
  workflow.
- Staleness propagation to field values, which do not exist yet. Only the
  version reference on entities is recorded.
- Authentication, and any claim about who the author of a correction is.
- Retention rules (ADR-FIR-011).

**How we will know it is complete.**

- A test shows that no API request can change the text of version 1.
- A test shows that a correction creates version n+1 with its parent
  recorded and leaves all earlier versions readable.
- A test shows that stored entity provenance names the version it came
  from.
- The existing suite passes, with changes limited to fixtures that
  construct a `Transcript`.
- The frontend works unchanged against the default read routes.
- Section 9 of the specification is updated to mark "Original transcript
  preserved immutably" as implemented, with file references.

---

## 12. Open Questions and Dependencies

Only questions that remain after reading the specification and the code.
Questions already recorded in the specification's section 11 are referenced
by ID, not restated.

### Requiring an owner decision

| ID | Question | Why it matters |
|---|---|---|
| O-1 | How are schema changes applied: adopt a migration tool (a new dependency), or declare that prototype databases are recreated on change? | `create_all` never alters existing tables (`database.py:82`). Needed before M1 |
| O-2 | What happens to existing cases, entity rows and free-text drafts when the structured model arrives: migrate, keep read-only, or discard as development data? | Shapes M4 and M7. This audit did not open any database, so whether real data exists is NOT VERIFIED |
| O-3 | Should the `FIR_LEGAL_REFERENCE_EN/_HI` settings be removed, given ADR-FIR-002? | They can still put a legal provision on the document (`config.py:57-58`) |
| O-4 | At which workflow states may a PDF be produced? | Today any state, and an existing test asserts it for approved cases (`test_case_deletion.py:448-467`) |
| O-5 | Is a frontend test runner to be added? | No frontend tests exist; M6 is the largest UI change |
| O-6 | Is the in-app recording guide kept, rewritten or removed? | It does not match item 6 and conflicts with the ASR corpus guidance on unscripted speech |
| O-7 | Is in-browser recording in scope, or does the workflow continue to start from a file? | The stated workflow begins with recording; the application begins with a file (`Upload.jsx:43-60`) |
| O-8 | Should the existing workflow state names (REVIEWED, APPROVED) be kept with honest labels, or renamed? | ADR-FIR-005 forbids implying officer approval; renaming touches stored data and tests |
| — | ADR-FIR-004 open remainder; ADR-FIR-010; ADR-FIR-011 | As recorded in the specification |

### Requiring source verification

| ID | Question |
|---|---|
| S-1 | Q-SRC-12: confirmation of the Hindi label transcription, needed before bilingual labels are final |
| S-2 | Q-SRC-01, 02, 03, 07, 09, 10, 11: as recorded; they affect labels and input types, not the data model's shape |

### Requiring legal or procedural clarification

All of Q-LEG-01 to Q-LEG-11 remain as recorded in the specification. None
blocks M1 to M8, because the roadmap uses the holding conventions and makes
no field mandatory. Q-LEG-11 (storing personal data of accused persons)
should be answered before any use with non-fictional data; the roadmap
assumes fictional data throughout.

### Can be deferred

| ID | Question |
|---|---|
| D-1 | Authentication mechanism and officer identity (ADR-FIR-005 open remainder) |
| D-2 | Replacing the NER model, or adding a multilingual or local one |
| D-3 | Local ASR engines; the benchmark is a separate workstream |
| D-4 | Renaming `whisper_service.py` and related labels |
| D-5 | Run-time confirmation of Hindi PDF rendering, until M8 |
| D-6 | README corrections, until M9 |

---

## 13. Final Assessment

The application is a careful, well-tested prototype of a narrow pipeline.
Its strongest properties are the ones the architecture also depends on: it
does not invent facts, it grounds extracted values in the source text, and
it handles files safely. Those should be protected through every milestone.

It does not yet implement the approved architecture. There is no versioned
transcript, no Item 12 working account, no field data, no state or
provenance model, no review record, no role separation and no form-shaped
document. Three current behaviours actively contradict approved decisions:
the transcript is copied into the narrative automatically (ADR-FIR-001),
unaccepted AI values are rendered (ADR-FIR-012), and the document is titled
and worded as an FIR for official use (ADR-FIR-002). An approval flag set
by an unidentified caller is presented as officer approval and can be
undone by regeneration (ADR-FIR-005).

None of this needs authentication to fix, and none is blocked by an open
legal or source-reading question. The work is ordered by one dependency
above all: everything refers to a transcript version.

**Recommended next step.** Take the owner decision on schema evolution
(O-1), then implement M1, transcript versioning, on its own and review it
before starting anything else. M2, the workflow guards and honest labels,
is independent and can follow immediately or run alongside.
