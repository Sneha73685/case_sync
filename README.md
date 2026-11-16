# CaseSync - AI-Assisted FIR Drafting

## Overview

CaseSync helps police personnel prepare a First Information Report (FIR) draft from a recorded complaint. An audio recording is transcribed, names, places and dates are picked out of the transcript as suggestions, and a structured draft is produced from a fixed template. An officer then checks and edits the draft, marks it reviewed, approves it and downloads it as a PDF.

The system produces drafts. It does not register or approve an FIR by itself: review and approval are explicit actions by a person, and information that is missing from the complaint is marked as missing in the draft, never filled in.

This is an undergraduate project under development. Read [Current limitations](#current-limitations) before relying on any part of it.

## What works today

- **Audio upload and transcription**: upload a recording (WAV, MP3, M4A, WebM, OGG; the API also accepts FLAC and MP4, up to 50 MB). It is transcribed by the Deepgram API with automatic Hindi/English detection.
- **Entity suggestions**: person names, locations and dates/times are extracted from the transcript. The officer can correct the lists.
- **Template-based FIR draft**: generated in English or Hindi from a fixed template. Values that are absent or unconfirmed are printed as explicit markers such as `[Not found in complaint]` or `[Unresolved - officer to confirm]`.
- **Review workflow**: DRAFT, REVIEWED, APPROVED, REJECTED, enforced by the server (see [Review workflow](#review-workflow)).
- **Recovery of partly processed cases**: if extraction or draft generation did not complete, the case page offers the missing step again without a new upload.
- **PDF download** of the draft, in English and Hindi.
- **Dashboard**: case list with status and language filters, counts per status, deletion of draft cases.
- **Transcript versions**: the original transcript is never changed; a correction is stored as a new version (API only, see limitations).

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
│   ├── core/                    # Settings and error handling
│   ├── models/models.py         # The four tables
│   ├── schemas/schemas.py       # Request and response schemas
│   ├── routes/                  # upload, ner, fir, review, pdf
│   ├── services/
│   │   ├── whisper_service.py   # Deepgram speech-to-text client (the file name is historical)
│   │   ├── ner_service.py       # Entity extraction
│   │   ├── fir_service.py       # FIR templates
│   │   ├── pdf_service.py       # PDF rendering
│   │   ├── case_status.py       # Approved-case and review rules
│   │   ├── case_files.py        # Audio and PDF files of a case
│   │   ├── transcript_versions.py
│   │   └── fonts/               # Mukta fonts and their licence (OFL.txt)
│   ├── tests/                   # Automated tests (pytest)
│   ├── uploads/                 # Uploaded audio (not in Git)
│   └── pdfs/                    # Generated PDFs (not in Git)
├── frontend/
│   └── src/
│       ├── App.jsx              # Routing and layout
│       ├── api/api.js           # API client
│       ├── pages/               # Upload, Dashboard, Review
│       └── store/useStore.js    # Client state
├── docs/                        # Project and evaluation documents
├── docker-compose.yml
└── *.bat                        # Windows helper scripts
```

## Setup

### Prerequisites

- Python 3.10 or higher
- Node.js 18 or higher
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

If the server is started on a database that does not exist yet without running `alembic upgrade head` first, it still creates the tables, but that database is then not tracked by Alembic and must be adopted before any later migration. See `backend/migrations/README.md`. An existing database from an earlier version is upgraded with the procedure described there, never by deleting it.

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

`setup-casesync.bat` installs dependencies and creates `backend\.env` from the sample; `start-casesync.bat` and `quick-start.bat` start both servers (backend on port 8000); `stop-casesync.bat` stops them. They do not run Alembic: on a new machine the database is created by the server at first start (see the note above).

### Docker

`docker compose up --build` builds both images; the application is then served on http://localhost with the API on port 8000. Set `DEEPGRAM_API_KEY` in the environment first. The database in the Docker volume is created by the server at first start and is not tracked by Alembic.

### Tests

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a temporary database and temporary folders, never `casesync.db`, `uploads/` or `pdfs/`, and make no network calls. The frontend has no automated tests; `npm run build` checks that it compiles.

## Using the application

1. **New Case**: choose or drop an audio file and press "Process Audio & Generate FIR". The recording is transcribed, entities are extracted and the first draft is generated. The language is detected automatically; there is no language selector.
2. **Case page**: shows the transcript, the extracted entities (editable lists) and the FIR draft.
   - If extraction or draft generation did not complete, an "Extract information" or "Generate FIR draft" button appears. The stored transcript is used; nothing is uploaded again.
   - "Edit FIR" opens the draft as text. "Save Changes" stores it. If saving fails, the text stays in the editor. While there are unsaved changes, the status buttons are disabled. Leaving the page with unsaved changes asks for confirmation first.
   - Enter the officer name, then "Mark as Reviewed", and then "Approve FIR" or "Reject FIR".
   - "Download PDF" produces a PDF of the draft as currently stored.
3. **Dashboard**: lists cases, filters by status and language, and deletes cases that are still in DRAFT.

## Review workflow

```
DRAFT ──review──▶ REVIEWED ──approve──▶ APPROVED (final)
  ▲                  │
  │                  ├──reject──▶ REJECTED ──return──▶ DRAFT
  └──────return──────┘
```

- A draft can be approved only from REVIEWED.
- **Changing the draft text invalidates the review.** Saving different text, or regenerating the draft, returns a REVIEWED or REJECTED draft to DRAFT and clears the reviewer's name; it must be reviewed again. Saving unchanged text or only notes does not.
- Returning a draft to DRAFT clears the reviewer's name. Approval keeps it and records the approver.
- **An approved case is final.** No request can change its transcript, entities, draft, status or stored PDFs, or delete it; such requests are refused with HTTP 400 and the message "This case is approved and can no longer be changed." Reading the case and downloading its PDF remain possible.
- Only DRAFT cases can be deleted.

The officer name is typed text, not a verified identity (see limitations).

## API

All routes are under `/api`. The complete, generated reference is at http://localhost:8000/docs.

### Upload and transcript

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/upload/audio` | Upload a recording; creates the case and its original transcript |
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
| PUT | `/api/review/edit/{case_id}` | Edit the draft text (same rules as `PUT /api/fir/draft`) |
| GET | `/api/review/cases` | Case list (`status`, `language`, `skip`, `limit`) |
| GET | `/api/review/case/{case_id}` | Case with transcript, entities and draft |
| GET | `/api/review/stats` | Counts per status and language |
| DELETE | `/api/review/case/{case_id}` | Delete a DRAFT case and its files |

### PDF

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/pdf/generate/{case_id}` | Generate and download the PDF of the stored draft |
| GET | `/api/pdf/preview/{case_id}` | Whether a PDF has been generated |
| POST | `/api/pdf/regenerate/{case_id}` | Replace the stored PDFs of a case |
| DELETE | `/api/pdf/{case_id}` | Delete the stored PDFs of a case |

`GET /health` reports that the server is running and whether speech-to-text is configured.

## Database

SQLite file `backend/casesync.db`, four tables:

| Table | Content |
|---|---|
| `cases` | One row per case: language, status, timestamps |
| `transcripts` | Transcript versions of a case. Version 1 is the speech-to-text output; every later version is a human correction that names the version it was made from. Rows are never updated |
| `entities` | One row per case: person names, locations, dates/times, the incident statement, raw extraction output |
| `fir_drafts` | One row per case: draft text, status, officer notes, reviewer and approver names |

`entities` and `fir_drafts` also have columns for the transcript version they were derived from. The application does not fill them yet. Schema changes are made only through Alembic migrations (`backend/migrations/README.md`). The current revision is `0003_transcript_provenance`.

Uploaded audio is stored in `backend/uploads/` and generated PDFs in `backend/pdfs/`, named after the case ID.

## Configuration

Settings are read from environment variables or `backend/.env` (`backend/core/config.py`):

| Setting | Meaning |
|---|---|
| `DEEPGRAM_API_KEY` | Required for transcription |
| `DATABASE_URL` | Default `sqlite:///./casesync.db` (relative to the folder the server is started from) |
| `CORS_ORIGINS` | Allowed frontend origins |
| `UPLOAD_DIR`, `PDF_OUTPUT_DIR` | Storage folders |
| `MAX_UPLOAD_SIZE` | Default 50 MB |
| `FIR_LEGAL_REFERENCE_EN`, `FIR_LEGAL_REFERENCE_HI` | Legal provision printed under the FIR title. Unset by default: the draft then shows "[Legal provision - to be confirmed by officer]" |
| `DEBUG` | Verbose logging; leave off |

## PDF output and fonts

All document text is set in Mukta (Regular and Bold), which covers Devanagari and Latin, with HarfBuzz text shaping so that Hindi vowel signs and conjuncts are drawn correctly. The fonts are bundled in `backend/services/fonts/` under the SIL Open Font License 1.1 (`OFL.txt` in that folder; Copyright (c) 2014, Girish Dalvi, Ek Type); nothing depends on fonts installed on the machine.

If a font file or the `uharfbuzz` package is missing, PDF download is refused with HTTP 503 and the server log says what to install. There is no fallback to a font that cannot render Hindi.

## Current limitations

- **No authentication.** There is no login. Anyone who can reach the server can read, change, approve and delete cases, and the officer name on a review or approval is whatever was typed. Do not expose the application to a network you do not control, and do not use it with real complaint data.
- **Transcription uses an external provider.** Recordings are sent to Deepgram for transcription. The request opts out of Deepgram's model-improvement programme, but the audio leaves the machine. Transcription accuracy for Hindi and English has not been measured in this project.
- **Entity extraction is basic.** The model is English only and Hindi relies on patterns, so names and places are often missed, especially in Hindi. Extracted values are suggestions. The roles of persons (complainant, accused, witness) are not determined; the draft lists them as unresolved.
- **No case registration form.** A case is created by uploading audio. Complainant details, police station, FIR number and officer details can only be typed into the draft text.
- **Hindi PDFs.** Hindi rendering was checked by eye on generated pages of synthetic FIRs (vowel signs, conjuncts, punctuation, mixed Hindi-English text, numbers, wrapping). It has not been reviewed by an independent Hindi reader or tried with real statements.
- **PDF status.** A PDF can be downloaded at any status and does not show the status, the reviewer or the approver; the template's "DRAFT" notice is part of the draft text.
- **Corrections do not update the draft automatically.** After correcting entities, the draft changes only if it is regenerated through the API (which discards manual edits); the case page has no regenerate button.
- **No transcript editor or in-browser recording** in the interface. Transcript correction exists in the API only.
- **Not a legally validated FIR format.** No claim of legal compliance or production-grade security is made.

## Troubleshooting

- **Every request fails in the browser**: the backend is not running on port 8000.
- **"Speech-to-text is not configured"**: set `DEEPGRAM_API_KEY` in `backend/.env` and restart the backend.
- **First extraction is slow**: the entity model is downloaded and loaded the first time it is used.
- **PDF download fails with 503**: run `pip install -r requirements.txt` in the backend environment (the `uharfbuzz` package is missing) or restore `backend/services/fonts/`.
- **Delete button missing**: only DRAFT cases can be deleted.
- **Approve button missing**: the draft must be REVIEWED first; editing the text returns it to DRAFT.
