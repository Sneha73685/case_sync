# CaseSync - AI-Assisted FIR Drafting

## Overview

CaseSync helps police personnel prepare a First Information Report (FIR) draft from a recorded complaint. An audio recording is transcribed, names, places and dates are picked out of the transcript as suggestions, and a structured draft is produced from a fixed template. An officer then checks and edits the draft, marks it reviewed, approves it and downloads it as a PDF.

The system produces drafts. It does not register or approve an FIR by itself: review and approval are explicit actions by a person, and information that is missing from the complaint is marked as missing in the draft, never filled in.

This is an undergraduate project under development. Read [Current limitations](#current-limitations) before relying on any part of it.

## What works today

- **Case registration**: register a case from a form (police station, complainant, incident details) without audio, then attach the complaint recording to it. Registration details can be corrected until an FIR draft exists.
- **Audio upload and transcription**: upload a recording (WAV, MP3, M4A, WebM, OGG, FLAC or MP4, up to 50 MB; the interface and the API accept the same seven extensions). It is transcribed by the Deepgram API (model `nova-2`) with automatic Hindi/English detection.
- **Entity suggestions**: person names, locations and dates/times are extracted from the transcript. The officer can correct the lists.
- **People of a case**: on the case page the officer can import the extracted person names, add people by name, rename people they added, assign roles (complainant, victim, accused, suspect, witness, other), confirm a person against the current transcript version, and remove people. These records are kept for the case but are **not used to generate the FIR draft** (see [People and roles](#people-and-roles)).
- **Template-based FIR draft**: generated in English or Hindi from a fixed template. Values that are absent or unconfirmed are printed as explicit markers such as `[Not found in complaint]` or `[Unresolved - officer to confirm]`.
- **Review workflow**: DRAFT, REVIEWED, APPROVED, REJECTED, enforced by the server (see [Review workflow](#review-workflow)).
- **Recovery of partly processed cases**: if extraction or draft generation did not complete, the case page offers the missing step again without a new upload.
- **PDF download** of the draft, in English and Hindi.
- **Dashboard**: case list with status and language filters, counts per status, deletion of draft cases. Each case shows whether it was registered or created by the audio-first upload, the complainant and police station where recorded, and how far it has got.
- **Transcript versions**: the original transcript is never changed. On the case page, "Correct transcript" opens an editor that saves the correction as a new version, and "Show version history" lists every version. Saving a correction does not extract information again or regenerate the draft.

## Technology

### Backend

- **Python 3.10+**, **FastAPI**
- **SQLite** through **SQLAlchemy**, schema managed by **Alembic** migrations
- **Deepgram API** (external service) for speech-to-text, called over HTTPS
- **Entity extraction**: the pre-trained English model `dslim/bert-base-NER` (Hugging Face `transformers`) plus regular-expression patterns. The model is English only; Hindi text is covered by the patterns alone. The `NER_MODEL` setting is not used by the code.
- **ReportLab** with **uharfbuzz** (HarfBuzz text shaping) and the bundled **Mukta** fonts for PDFs

### Frontend

- **React 18**, **Vite**, **Tailwind CSS**, **Zustand**, **axios**

## Project structure

```
case_sync/
├── backend/
│   ├── main.py                  # FastAPI application
│   ├── database.py              # Engine and sessions
│   ├── alembic.ini, migrations/ # Schema migrations (see migrations/README.md)
│   ├── adopt_database.py        # Brings an existing database under Alembic
│   ├── setup_database.py        # Creates a fresh local database (called by setup-casesync.bat)
│   ├── core/                    # Settings, error handling, UTC time helpers (timeutils.py)
│   ├── models/models.py         # The six tables
│   ├── schemas/schemas.py       # Request and response schemas
│   ├── routes/                  # upload, ner, fir, review, pdf, people
│   ├── services/
│   │   ├── whisper_service.py   # Deepgram speech-to-text client (the file name is historical)
│   │   ├── ner_service.py       # Entity extraction
│   │   ├── fir_service.py       # FIR templates
│   │   ├── pdf_service.py       # PDF rendering
│   │   ├── case_status.py       # Approved-case and review rules
│   │   ├── case_files.py        # Audio and PDF files of a case
│   │   ├── case_people.py       # People of a case: import, responses
│   │   ├── entity_provenance.py # Transcript-version provenance and staleness checks
│   │   ├── transcript_versions.py
│   │   └── fonts/               # Mukta fonts and their licence (OFL.txt)
│   ├── tests/                   # Automated tests (pytest)
│   ├── test_*.py                # Manual scripts, not part of the automated suite (see Tests)
│   ├── uploads/                 # Uploaded audio (not in Git)
│   └── pdfs/                    # Generated PDFs (not in Git)
├── frontend/
│   └── src/
│       ├── App.jsx              # Routing and layout
│       ├── api/api.js           # API client
│       ├── pages/               # Upload, Register, Dashboard, Review (+ *.test.jsx)
│       ├── components/          # TranscriptPanel, EntitiesPanel, PeoplePanel, registration fields and card,
│       │                        #   AttachRecording, unsaved-changes guard
│       ├── utils/registration.js # Registration validation and request bodies (mirrors the backend)
│       ├── utils/entityProvenance.js # Display of extraction provenance and staleness
│       ├── utils/timestamps.js  # Parsing and display of server timestamps (see Timestamps)
│       ├── store/useStore.js    # Client state
│       └── test/                # Test setup and helpers (Vitest)
├── docs/
│   ├── architecture/            # Specification, audits, plans; phase3_baseline.md is the current baseline
│   └── asr-evaluation/          # ASR evaluation dataset protocol, tools and their tests
├── docker-compose.yml
└── *.bat                        # Windows helper scripts
```

## Setup

### Prerequisites

- Python 3.10 or higher
- Node.js 20 or higher (the frontend test runner, Vitest 4, requires Node 20, 22 or 24+; the Docker build uses Node 20)
- A Deepgram API key (https://console.deepgram.com/). Without one the application starts, but audio upload is refused with a clear message.

### Backend

```bash
cd backend
python -m venv venv
source venv/bin/activate        # Linux/macOS
# venv\Scripts\activate         # Windows

pip install -r requirements.txt

cp .env.example .env
# edit .env and set DEEPGRAM_API_KEY
```

Create the database with Alembic (run from `backend/`):

```bash
alembic upgrade head
```

This creates the tables and records the schema revision. Start the server:

```bash
uvicorn main:app --reload --port 8000
```

Keep the `.env` file out of version control and do not enable `DEBUG` outside local debugging (it logs SQL statements).

#### Database and migrations

- **SQLite only.** The migrations after the baseline (`0002`–`0008`) are implemented for SQLite only; PostgreSQL cannot currently reach the required revision (see `DATABASE_SETUP.md`).
- **The server never creates tables and never runs migrations.** At startup it checks, read-only, that the database is at the newest migration revision (currently `0008_approval_time`), and refuses to start otherwise: when the database file does not exist, has no Alembic version table, or is at an older or unknown revision. The message names the revision required and the command to run.
- **After an update that adds a migration**, back up `casesync.db` and run `alembic upgrade head` again from `backend/`.
- **A database created by an earlier version without Alembic** is adopted with the procedure in [`backend/migrations/README.md`](backend/migrations/README.md), never by deleting it.

The full migration history, the adoption procedure and the startup check are documented in [`backend/migrations/README.md`](backend/migrations/README.md).

### Frontend

```bash
cd frontend
npm install
npm run dev
```

### Access

- Application: http://localhost:5173
- Backend API: http://localhost:8000
- Interactive API documentation: http://localhost:8000/docs

The development server forwards `/api` requests to `http://localhost:8000` (`frontend/vite.config.js`). The backend must run on port 8000 for the application to work.

### Windows helper scripts

`setup-casesync.bat` deletes and recreates `backend\venv`, installs dependencies, creates `backend\.env` from `backend\.env.sample` if it does not exist yet (note: the manual setup above uses `.env.example`; the two templates differ, see [Configuration](#configuration)), and runs `backend\setup_database.py`, which creates the database with `alembic upgrade head` only when `DATABASE_URL` is the default local `backend\casesync.db` and that file does not exist yet (an existing database is left unchanged; upgrade it by hand after a backup; an external database, or a configuration that cannot be checked safely, is never migrated by the script and must be prepared by hand). `start-casesync.bat` and `quick-start.bat` start both servers (backend on port 8000, with `python main.py`). The start scripts do not run Alembic: if the database is missing or not at the newest revision, the backend refuses to start (see the note above).

> **Warning: `stop-casesync.bat` is not limited to CaseSync.** It runs `taskkill /f /im python.exe` and `taskkill /f /im node.exe`, which force-terminate **every** Python and Node.js process on the machine, including unrelated ones (other projects, editors' language servers, notebooks). Save your work elsewhere first, or close the two CaseSync windows by hand instead.

### Docker

Set `DEEPGRAM_API_KEY` in the environment first. Build the images, then create the database on the `backend_data` volume with an explicit one-off command, then start:

```bash
docker compose build
docker compose run --rm backend alembic upgrade head
docker compose up -d
```

The application is then served on http://localhost (nginx, which forwards `/api/` to the backend) with the API also published on port 8000. The container never migrates by itself: after an update that adds a migration, the backend refuses to start until `docker compose run --rm backend alembic upgrade head` has been run again (back up the volume's `casesync.db` first). A volume whose database was created at startup by an earlier version (tables, but no Alembic version table) must be adopted first, as described in `backend/migrations/README.md`.

Docker volumes (`docker-compose.yml`):

| Volume | Mounted at | Holds |
|---|---|---|
| `backend_data` | `/app/data` | `casesync.db`, `uploads/` and `pdfs/` (the compose file sets `DATABASE_URL`, `UPLOAD_DIR` and `PDF_OUTPUT_DIR` to paths under `/app/data`). This is the only application-data volume; back it up before migrating |
| `hf_cache` | `/app/.hf_cache` | The Hugging Face model cache, so the entity model is downloaded once (on the first extraction) and kept across rebuilds. No case data |

Never mount a volume over `/app` itself: it would hide the code in the image.

### Tests

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a temporary database and temporary folders, never `casesync.db`, `uploads/` or `pdfs/`, and make no network calls.

Frontend tests (Vitest, React Testing Library, jsdom). Every API call is mocked, so neither the backend nor speech-to-text is needed:

```bash
cd frontend
npm test            # run once
npm run test:watch  # re-run on changes
npm run build       # check the production build
npm run test:timezones  # the whole suite under TZ=UTC, Asia/Kolkata and America/New_York
```

Timestamps are shown in the viewer's timezone, so the frontend tests are written to pass in any timezone; `test:timezones` checks that by setting `TZ` when each test process starts.

Two further sets of scripts are **not** part of the standard commands above:

- **ASR evaluation tools** (`docs/asr-evaluation/`) have their own tests, which `backend/pytest.ini` does not collect. Run them separately, as described in [`docs/asr-evaluation/README.md`](docs/asr-evaluation/README.md): `python -m pytest docs/asr-evaluation/tests -p no:cacheprovider` from the repository root, with the backend environment active.
- **Manual scripts** `backend/test_deepgram.py`, `backend/test_simple.py` and `backend/test_incident_extraction.py` are developer scripts run directly with `python`, not automated tests, and are excluded from pytest. `test_deepgram.py` sends an audio file to the real Deepgram API (it needs `DEEPGRAM_API_KEY`); `test_simple.py` only checks the speech-to-text configuration; `test_incident_extraction.py` runs the entity extraction service, which may download the entity model on first use.

## Using the application

| Route | Page |
|---|---|
| `/dashboard` | Dashboard |
| `/` | Opens registration (`/cases/new`) |
| `/cases/new` | Register a case (header: **New Case**; also the logo) |
| `/upload` | Audio-first upload (header: **Upload Audio**) |
| `/review/{case_id}` | Case page |

### Registration workflow

1. **New Case** (`/cases/new`): enter the police station and the complainant's name (required) and whatever else is known: district, an official FIR number if one has already been issued (CaseSync never generates one), the registering officer as free text, phone, address, and the date, time, place and description of the incident. The statement language chosen here is provisional. "Register case" creates the case in DRAFT and opens its case page. Leaving the form with unsaved entries asks for confirmation.
2. **Attach the recording** on the case page ("Attach and transcribe"). It is transcribed and nothing more; the detected language replaces the provisional one. A case has one recording, which cannot be replaced. If the upload fails, the case page is reloaded first, so a recording that was stored despite a lost answer is shown rather than reported as failed.
3. **Extract information**, then **Generate FIR draft**, with the buttons on the case page. For a registered case, the complainant's name and address and the police station from the registration are used in the draft (see the limitations).
4. Review, approve and download as described below.

The registration is shown on the case page and can be edited ("Edit") until an FIR draft exists. After that, and once a case is approved, it is read-only.

### Audio-first workflow

Registration is the default; the audio-first workflow remains available. **Upload Audio** (`/upload`): choose or drop an audio file and press "Upload and Transcribe". The recording is transcribed, opened as a new case, and nothing more is done: check the transcript on the case page, then start **Extract information** and **Generate FIR draft** there yourself. The language is detected automatically. The case has no registration details; the dashboard marks it "Audio upload", and none are inferred or filled in later. Cases created this way before registration existed open and work as before.

### Case page

- Shows the registration (registered cases only), the transcript, the extracted entities (editable lists), the people of the case and the FIR draft.
- If extraction or draft generation did not complete, an "Extract information" or "Generate FIR draft" button appears. The stored transcript is used; nothing is uploaded again.
- **Out-of-date information is shown and blocked, never silently used.** Extracted information and the FIR draft each record the transcript version they were made from. After a transcript correction they are marked as not from the current version: the draft cannot be generated from such entities, and such a draft cannot be marked reviewed or approved, until the information is extracted again and the draft regenerated (see [Stale data and 409 responses](#stale-data-and-409-responses)).
- "Edit FIR" opens the draft as text. "Save Changes" stores it. If saving fails, the text stays in the editor. While there are unsaved changes, the status buttons are disabled. Leaving the page with unsaved changes (to the draft or to the registration) asks for confirmation first.
- Enter the officer name, then "Mark as Reviewed", and then "Approve FIR" or "Reject FIR".
- "Download PDF" produces a PDF of the draft as currently stored (each download creates a new PDF file; see [PDF output and fonts](#pdf-output-and-fonts)). The PDF of an approved draft shows its approval status, approver and approval time instead of the template's draft notice; every other PDF is the draft document.

### People and roles

The People panel on the case page records who is involved in a case. Every change is made only by an explicit officer action:

- **Import extracted names**: creates one person per person name in the stored extraction (origin "AI-extracted"). The server reads its own stored extraction; nothing is sent from the browser. Import is refused (409) if the extraction is not from the current transcript version. Names that the officer typed or changed in the entity lists are not imported as extracted people (they are counted as unverified); add them as people instead. Importing again for the same transcript version creates nothing.
- **Add a person** by name (origin "officer-added").
- **Rename** a person an officer added. The names of extracted people cannot be changed (409). Renaming clears that person's confirmation; roles are kept.
- **Assign or remove roles**: Complainant, Victim, Accused, Suspect, Witness, Other. A person can hold several roles. Nothing assigns a role automatically.
- **Confirm** a person against the transcript version currently shown. The server records the version and the time (UTC); an optional label is stored as unverified free text. A confirmation is an officer's statement that the person was checked, not identity verification and not a legal determination. After a transcript correction the confirmation is kept but shown as not current. Assigning a role does not confirm anyone.
- **Remove** a person (after a confirmation prompt), together with their roles.

Once a case is approved, people can still be viewed but not changed: every change is refused with HTTP 400.

**People and roles do not reach the FIR draft.** Draft generation does not read the people, roles or confirmations of a case. Assigning someone the Complainant or Accused role does not put that person into the draft; the draft's complainant and accused fields are filled only as described under [Current limitations](#current-limitations). The panel states this on the case page.

### Dashboard

Lists cases with status and language filters and deletes cases that are still in DRAFT. Each row shows the internal Case ID (first eight characters), the official FIR number separately if one was entered, the source ("Registered" when `registered_at` is set, otherwise "Audio upload"), complainant and police station ("—" when not recorded), and progress: "Awaiting recording", "Transcribed" or "FIR draft ready".

## Review workflow

```
DRAFT ──review──▶ REVIEWED ──approve──▶ APPROVED (final)
  ▲                  │
  │                  ├──reject──▶ REJECTED ──return──▶ DRAFT
  └──────return──────┘
```

- A draft can be approved only from REVIEWED.
- **Changing the draft text invalidates the review.** Saving different text, or regenerating the draft, returns a REVIEWED or REJECTED draft to DRAFT and clears the reviewer's name; it must be reviewed again. Saving unchanged text or only notes does not.
- Returning a draft to DRAFT clears the reviewer's name. Approval keeps it and records the approver (`approved_by`, the officer name typed with the approval) and the server time of the approval (`approved_at`, UTC). Only the transition to APPROVED writes `approved_at`; drafts approved before it was recorded have none ("Not recorded"), and none is inferred from another time.
- A rejection records the rejecting officer separately (`rejected_by`) and keeps the reviewer's name. The rejecting officer stays recorded after the draft is edited, reviewed again or approved; a later rejection replaces it. The case page shows a rejected draft's rejecting officer as "Rejected by" ("Not recorded" when the rejection named nobody, as for rejections made before this was recorded), and an earlier rejection of a draft that has since been edited, reviewed again or approved as "Previously rejected by". The reviewer and the rejecting officer are always shown separately; the reviewer is never shown as the rejecting officer.
- The notes given with a rejection are stored as its rejection reason (`rejection_reason`), separately from the general officer notes, so a later note (for example an approval note) no longer replaces them. Only a rejection writes it: a later rejection replaces it, and one given without a reason leaves it empty. The case page shows it as "Rejection reason" while the draft is rejected ("Not recorded" when none was given) and as "Previous rejection reason" after the draft is edited, reviewed again or approved. Rejections made before this was stored have no recorded reason.
- **An approved case is final.** No request can change its transcript, entities, people, draft or status, regenerate or delete its stored PDFs, or delete the case; such requests are refused with HTTP 400 and the message "This case is approved and can no longer be changed." Reading the case and downloading its PDF remain possible; downloading a PDF never approves a draft or changes any stored value. Note that downloading the PDF of an approved case still renders and stores a **new** PDF file each time (from the unchanged approved draft text); existing PDF files are never overwritten.
- Only DRAFT cases can be deleted.

The officer name is typed text, not a verified identity (see limitations).

## API

All routes are under `/api`. The complete, generated reference is at http://localhost:8000/docs.

### Upload and transcript

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/upload/audio` | Upload a recording; creates the case and its original transcript (audio-first workflow) |
| POST | `/api/upload/audio/{case_id}` | Attach the recording of a registered case and transcribe it. 409 if the case already has a recording; 400 if approved |
| GET | `/api/upload/transcript/{case_id}` | Current transcript (`?version=n` for an earlier one) |
| GET | `/api/upload/transcript/{case_id}/versions` | Version history |
| PUT | `/api/upload/transcript/{case_id}` | Store a correction as a new version (form fields `text`, `base_version`) |
| DELETE | `/api/upload/audio/{case_id}` | Delete a DRAFT case and its files |

### Entities

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/ner/extract/{case_id}` | Extract entities from the current transcript (replaces stored entities) |
| GET | `/api/ner/entities/{case_id}` | Stored entities |
| PUT | `/api/ner/entities/{case_id}` | Correct entities |
| DELETE | `/api/ner/entities/{case_id}` | Delete entities |

### FIR draft

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/fir/generate/{case_id}` | Generate the first draft. Refused with 409 if a draft already exists: an existing draft is never overwritten by this route |
| POST | `/api/fir/regenerate/{case_id}` | Deliberately replace the draft (discarding edits); the new draft is in DRAFT |
| GET | `/api/fir/draft/{case_id}` | Stored draft |
| PUT | `/api/fir/draft/{case_id}` | Edit the draft text |

### Review

| Method | Route | Purpose |
|---|---|---|
| PUT | `/api/review/status/{case_id}` | Change status (`status`, optional `officer_name`, `notes`) |
| PUT | `/api/review/edit/{case_id}` | Edit the draft text (same review rules as `PUT /api/fir/draft`; differs only in notes: `officer_notes` sent here are appended with a timestamp, whereas `PUT /api/fir/draft` replaces them) |
| POST | `/api/review/cases` | Register a case without audio (JSON; `complainant_name` and `police_station` required). Returns 201 with the case |
| PATCH | `/api/review/case/{case_id}` | Change registration fields (only those sent; `null` clears an optional one). 409 once an FIR draft exists; 400 if approved |
| GET | `/api/review/cases` | Case list (`status`, `language`, `skip`, `limit`), with `has_transcript` and `has_fir_draft` per case |
| GET | `/api/review/case/{case_id}` | Case with transcript, entities and draft |
| GET | `/api/review/stats` | Counts per status and language |
| DELETE | `/api/review/case/{case_id}` | Delete a DRAFT case and its files |

### PDF

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/pdf/generate/{case_id}` | Render the stored draft, store it as a **new** PDF file and download it. Allowed at any status, including APPROVED; earlier PDFs are kept, never overwritten. An approved draft's PDF carries the approval block (see [PDF output and fonts](#pdf-output-and-fonts)). Changes nothing stored |
| GET | `/api/pdf/preview/{case_id}` | Whether a PDF has been generated |
| POST | `/api/pdf/regenerate/{case_id}` | Generate a new PDF, then delete the case's earlier PDFs. 400 if approved |
| DELETE | `/api/pdf/{case_id}` | Delete the stored PDFs of a case. 400 if approved |

### People

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/people/{case_id}` | People of the case, with roles, origin, extraction staleness and confirmation state |
| POST | `/api/people/{case_id}` | Add an officer-entered person (`name` only). 201 |
| POST | `/api/people/{case_id}/import` | Create extracted people from the stored extraction. 404 without entities; 409 if the extraction is not from the current transcript version |
| GET | `/api/people/{case_id}/{person_id}` | One person |
| PUT | `/api/people/{case_id}/{person_id}` | Rename an officer-added person (409 for an extracted person) |
| DELETE | `/api/people/{case_id}/{person_id}` | Remove a person and their roles |
| POST | `/api/people/{case_id}/{person_id}/roles` | Assign a role (`COMPLAINANT`, `VICTIM`, `ACCUSED`, `SUSPECT`, `WITNESS`, `OTHER`). 201; 409 if already held |
| DELETE | `/api/people/{case_id}/{person_id}/roles/{role}` | Remove a role (404 if not held) |
| POST | `/api/people/{case_id}/{person_id}/confirm` | Confirm the person against the current transcript version (optional `confirmed_by_label`). 409 if the transcript changes meanwhile |

Every change to people is refused with 400 once the case is approved.

### Stale data and 409 responses

Entities and drafts record the transcript version they were derived from (`source_transcript_id`); responses include `is_stale`, which is true when that is not the current version or is unknown (NULL, for rows made before provenance was recorded). The server refuses, with 409 and nothing changed:

| Request | Refused when |
|---|---|
| `PUT /api/upload/transcript/{case_id}` | `base_version` is not the current version (another correction was saved first). The `X-Current-Transcript-Version` header gives the current number |
| `POST /api/ner/extract/{case_id}` | The transcript is corrected while extraction runs, or another extraction for the case was stored at the same time. (Sending transcript text in the request is refused with 422: extraction reads only the stored current version) |
| `POST /api/fir/generate`, `POST /api/fir/regenerate` | The stored entities are stale. `generate` also returns 409 if a draft already exists |
| `PUT /api/review/status/{case_id}` to REVIEWED or APPROVED | The draft is stale |
| `POST /api/people/{case_id}/import`, `.../confirm` | The extraction is stale, or the transcript changes before the change is stored |

Other 409 responses include attaching a recording to a case that already has one, changing the registration once an FIR draft exists, and the People conflicts listed above (a role already held, renaming an extracted person).

### System

`GET /health` reports that the server is running and whether speech-to-text is configured. `GET /` returns the application name, version and links to `/docs` and `/health`.

## Database

SQLite file `backend/casesync.db`. Main tables:

| Table | Content |
|---|---|
| `cases` | One row per case: language, status, timestamps, and the registration fields (all NULL for a case created by audio upload; `registered_at` is set only by registration) |
| `transcripts` | Transcript versions of a case. Version 1 is the speech-to-text output; every later version is a human correction that names the version it was made from. Rows are never updated |
| `entities` | One row per case: person names, locations, dates/times, the incident statement, raw extraction output, and the transcript version it was extracted from (`source_transcript_id`, `extracted_at`) |
| `fir_drafts` | One row per case: draft text (`content`), `status`, `officer_notes` (general notes: appended with a timestamp by `PUT /api/review/edit`, replaced by notes sent with `PUT /api/fir/draft` or with a status change), `reviewed_by`, `approved_by`, `rejected_by`, `rejection_reason` (the reason given with the most recent rejection; written only by a rejection), `approved_at` (server time of the approval, UTC; NULL when not approved or approved before it was recorded), and the transcript version it was generated from (`source_transcript_id`) |
| `case_people` | People of a case: name, origin (`EXTRACTED` or `OFFICER_ADDED`), the transcript version an extracted person came from, and the officer confirmation (version, time, optional unverified label) |
| `case_person_roles` | Roles assigned to a person by an officer (one row per role) |

The provenance columns are filled in for extractions and drafts made since provenance was recorded; older rows keep NULL ("not recorded"). Schema changes are made only through Alembic migrations (`backend/migrations/README.md`). The current revision is `0008_approval_time`; the server starts only on a database at that revision.

Uploaded audio is stored in `backend/uploads/` and generated PDFs in `backend/pdfs/`, named after the case ID.

## Timestamps

One convention applies everywhere (`backend/core/timeutils.py`, `frontend/src/utils/timestamps.js`):

| Where | Convention |
|---|---|
| Database | Every `DateTime` column (`created_at`, `updated_at`, `registered_at`, `extracted_at`, `confirmed_at`, and `approved_at`, added by migration `0008_approval_time`) holds **naive UTC**. The convention itself needed no column type change |
| API | Every instant is ISO 8601 **UTC with a `Z` suffix**, e.g. `2026-11-20T04:30:00Z`. A stored naive value is returned as UTC, never shifted |
| Interface | Times are shown in the **viewer's browser timezone** (in India, `2026-11-20T04:30:00Z` appears as "20 Nov 2026, 10:00 am"). A value without an offset, from an older response, is read as UTC |
| Text the server writes | The draft's generation line, the PDF footer, the approval time on an approved draft's PDF and the stamps added to officer notes by `PUT /api/review/edit` are UTC and say so, e.g. `2026-11-20 04:30:00 UTC` |
| PDF file names | The timestamp in the file name is UTC |
| Incident date and time | Officer-entered wall-clock values (`incident_date`, `incident_time`), not instants: stored and shown exactly as entered, never converted |

None of this depends on the server's own timezone. Draft texts, officer notes and PDFs produced before this convention keep their original, unlabelled server-local times; they are not rewritten.

## Configuration

Settings are read from environment variables or from a `.env` file in the folder the server is started from, normally `backend/.env` (`backend/core/config.py`). Every setting has a default; only `DEEPGRAM_API_KEY` must be set for transcription to work. Unknown keys in `.env` are ignored.

| Setting | Used for |
|---|---|
| `DEEPGRAM_API_KEY` | Required for transcription. Without it the server starts, but audio upload is refused with 503 |
| `DEEPGRAM_API_URL` | Deepgram endpoint. Default `https://api.deepgram.com/v1/listen` |
| `DATABASE_URL` | Default `sqlite:///./casesync.db` (relative to the folder the server is started from). Also used by Alembic |
| `CORS_ORIGINS` | Allowed frontend origins. Default `http://localhost:5173`, `http://localhost:3000` |
| `UPLOAD_DIR`, `PDF_OUTPUT_DIR` | Storage folders. Default `backend/uploads` and `backend/pdfs` (resolved from the code location, not the working directory) |
| `MAX_UPLOAD_SIZE` | Upload limit in bytes. Default 50 MB |
| `FIR_LEGAL_REFERENCE_EN`, `FIR_LEGAL_REFERENCE_HI` | Legal provision printed under the FIR title. Unset by default: the draft then shows "[Legal provision - to be confirmed by officer]" |
| `DEBUG` | Debug-level logging and SQL statement logging; leave off |
| `APP_NAME`, `APP_VERSION` | Shown in `/health`, `/` and the API documentation |

Settings that exist but currently have **no effect**:

| Setting | Why |
|---|---|
| `NER_MODEL` | Read into the entity service but never used to choose the model: the model `dslim/bert-base-NER` is fixed in `ner_service.py` (the Docker compose value `bert-base-multilingual-cased` is therefore also ignored) |
| `SUPPORTED_LANGUAGES` | Applies only when a language is passed to the transcription call; the upload routes never pass one, so the language is always auto-detected |
| `DEFAULT_LANGUAGE`, `ALLOWED_AUDIO_TYPES`, `HINDI_FONT_PATH` | Not read anywhere. Uploads are checked by file extension; PDFs use the bundled fonts |

Two templates exist, `backend/.env.example` (used by the manual setup above) and `backend/.env.sample` (copied by `setup-casesync.bat`). They list different settings: `.env.example` omits `UPLOAD_DIR` and `PDF_OUTPUT_DIR`, and neither lists `FIR_LEGAL_REFERENCE_EN`/`_HI`. Settings missing from a template simply take their defaults.

## PDF output and fonts

All document text is set in Mukta (Regular and Bold), which covers Devanagari and Latin, with HarfBuzz text shaping so that Hindi vowel signs and conjuncts are drawn correctly. The fonts are bundled in `backend/services/fonts/` under the SIL Open Font License 1.1 (`OFL.txt` in that folder; Copyright (c) 2014, Girish Dalvi, Ek Type); nothing depends on fonts installed on the machine.

If a font file or the `uharfbuzz` package is missing, PDF download is refused with HTTP 503 and the server log says what to install. There is no fallback to a font that cannot render Hindi.

**PDF files.** PDFs are stored in `PDF_OUTPUT_DIR`, each named with the full case ID, a timestamp and a random token. Every `GET /api/pdf/generate/{case_id}` (the "Download PDF" button) renders the stored draft and stores it as a **new** file; an existing PDF is never overwritten. Repeated downloads therefore accumulate files, also for approved cases. `POST /api/pdf/regenerate/{case_id}` and `DELETE /api/pdf/{case_id}` remove a case's earlier PDFs and are refused for approved cases. Deleting a DRAFT case removes its PDFs.

**Approved drafts.** Whether a PDF is the approved document is decided by the FIR draft's own status, never by the case status. For a draft whose status is APPROVED, the PDF has an approval block right after the Case ID line:

```
Status: APPROVED
Approved by: <approved_by as stored, or "Not recorded">
Approved at: <YYYY-MM-DD HH:MM:SS UTC, or "Not recorded">
```

- The labels are English in both English and Hindi PDFs (like "Case ID:" and the footer); the approver is printed exactly as stored, in the same Mukta font, so a Devanagari name renders, and as text, never as markup. "Not recorded" is shown when a value is missing; no other field (reviewer, rejecting officer, notes, other times) is ever used in its place.
- The approver is the officer name typed at approval: unverified free text, not an authenticated identity.
- The template's draft notice ("DRAFT - SYSTEM-GENERATED FROM AUDIO TRANSCRIPT. REQUIRES OFFICER VERIFICATION." and its Hindi equivalent) is part of the stored draft text. On an approved draft's PDF a line that is **exactly** one of those two template lines is not printed; a notice an officer edited is printed as written. The stored draft text is never changed.
- DRAFT, REVIEWED and REJECTED drafts give the draft document as before: notice included, no approval block.
- Generating a PDF reads the draft and changes nothing: not the status, approver, approval time, `updated_at` or text.
- PDF files generated before this change are not rewritten; those of approved cases still show the draft notice. What to do with stored PDF files is planned work (Phase 3, D8).

## Current limitations

- **No authentication.** There is no login. Anyone who can reach the server can read, change, approve and delete cases, and the officer name on a review or approval is whatever was typed. Do not expose the application to a network you do not control, and do not use it with real complaint data.
- **Transcription uses an external provider.** Recordings are sent to Deepgram for transcription. The request opts out of Deepgram's model-improvement programme, but the audio leaves the machine. Transcription accuracy for Hindi and English has not been measured in this project.
- **Entity extraction is basic.** The model is English only and Hindi relies on patterns, so names and places are often missed, especially in Hindi. Extracted values are suggestions. The extraction does not determine the roles of persons (complainant, accused, witness).
- **People and roles are not used in the draft.** Officers can record people, roles and confirmations in the People panel, but draft generation does not read them. The draft lists accused, witness and property details as unresolved and shows extracted names as complainant candidates (unless a registered complainant name is used, see below).
- **Registration reaches the draft only partly.** Generating a draft for a registered case uses its complainant name, complainant address and police station, the only values the generate endpoint accepts. District, incident date, time, place and description, phone, official FIR number and registering officer are not yet used: the draft still shows extraction candidates or "unavailable" for them, and the incident statement comes from the transcript, not from the officer's description. This is planned work, recorded in `docs/architecture/registration_to_fir_mapping.md`.
- **Registration is not a verified record.** The registering officer is free text, and nobody is authenticated. Registration cannot be changed once an FIR draft exists.
- **Older generated text keeps its old times.** Draft texts, officer notes and PDFs produced before the UTC convention (see [Timestamps](#timestamps)) contain server-local times without a timezone label. They are left unchanged.
- **Hindi PDFs.** Hindi rendering was checked by eye on generated pages of synthetic FIRs (vowel signs, conjuncts, punctuation, mixed Hindi-English text, numbers, wrapping). It has not been reviewed by an independent Hindi reader or tried with real statements.
- **PDF status.** A PDF can be downloaded at any status and does not show the status, the reviewer or the approver; the template's "DRAFT" notice is part of the draft text. Each download creates a new PDF file, and nothing records which file was produced at which status.
- **Errors from the speech-to-text provider are not distinguished.** A rejected key, a rate limit, a network failure or a provider timeout all reach the browser as the same HTTP 500 "Audio processing failed due to an internal error." The server log records only the error type and code location, not the provider's response, so the log does not say which of these happened either.
- **Timeouts.** The browser waits up to 5 minutes for an upload or extraction. If it gives up, the server may still finish and store the result; the case page reloads before reporting a failed attachment, but the outcome can be unclear until the case is reloaded.
- **Corrections do not update the draft automatically.** After correcting entities or the transcript, the draft changes only when the officer uses "Regenerate FIR draft" on the case page, after a confirmation; this replaces the draft text, including manual edits. A draft made from an earlier transcript version cannot be reviewed or approved until the information has been extracted again and the draft regenerated.
- **No in-browser recording** in the interface.
- **Not a legally validated FIR format.** No claim of legal compliance or production-grade security is made.

## Troubleshooting

- **Every request fails in the browser**: the backend is not running on port 8000.
- **Backend stops at startup with "Database schema check failed"**: the database is missing or not at the newest migration revision; the message says which. Back up `casesync.db` if it exists, then run `alembic upgrade head` in `backend/` (Docker: `docker compose run --rm backend alembic upgrade head`). Start the backend from `backend/`: the default database path is relative to the working directory.
- **"Speech-to-text is not configured"**: set `DEEPGRAM_API_KEY` in `backend/.env` and restart the backend.
- **First extraction is slow**: the entity model is downloaded and loaded the first time it is used.
- **PDF download fails with 503**: run `pip install -r requirements.txt` in the backend environment (the `uharfbuzz` package is missing) or restore `backend/services/fonts/`.
- **Delete button missing**: only DRAFT cases can be deleted.
- **Approve button missing**: the draft must be REVIEWED first; editing the text returns it to DRAFT.
