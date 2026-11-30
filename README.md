# CaseSync - AI-Assisted FIR Drafting

## Overview

CaseSync helps police personnel prepare a First Information Report (FIR) draft from a recorded complaint. An audio recording is transcribed, names, places and dates are picked out of the transcript as suggestions, and a structured draft is produced from a fixed template. An officer then decides each IIF-I field against its transcript evidence, approves the fields (which stores an immutable, hashed snapshot of the FIR) and downloads the approved FIR as a PDF printed from that snapshot.

The system produces drafts. It does not register or approve an FIR by itself: review and approval are explicit actions by a person, and information that is missing from the complaint is marked as missing in the draft, never filled in.

This is an undergraduate project under development. Read [Current limitations](#current-limitations) before relying on any part of it.

## What works today

- **Officer sign-in**: every page and every API route except sign-in requires a signed-in officer. Officers are created by an administrator with `backend/manage_officers.py` (there is no self-registration). Reviews, approvals and rejections record the signed-in officer, never a typed name (see [Authentication](#authentication)).
- **Case registration**: register a case from a form (police station, complainant, incident details) without audio, then attach the complaint recording to it. Registration details can be corrected until an FIR draft exists.
- **Audio upload and background processing**: upload a recording (WAV, MP3, M4A, WebM, OGG, FLAC or MP4, up to 50 MB; the interface and the API accept the same seven extensions). The upload is checked and stored, and answered at once (HTTP 202); the recording is then transcribed and the information extracted, in the background, one case at a time. Transcription uses the hosted Deepgram API, in the language the officer declared at upload. It is opt-in and off by default: until an operator sets `ENABLE_EXTERNAL_ASR=true` and `DEEPGRAM_API_KEY`, uploads are refused and no recording leaves the server (see [Configuration](#configuration)) (see [Background processing](#background-processing)). A failed run can be retried.
- **Entity suggestions**: person names, locations and dates/times are extracted from the transcript. The officer can correct the lists.
- **People of a case**: on the case page the officer can import the extracted person names, add people by name, rename people they added, assign roles (complainant, victim, accused, suspect, witness, other), confirm a person against the current transcript version, and remove people. These records are kept for the case but are **not used to generate the FIR draft** (see [People and roles](#people-and-roles)).
- **Template-based FIR draft**: generated in English or Hindi from a fixed template. Values that are absent or unconfirmed are printed as explicit markers such as `[Not found in complaint]` or `[Unresolved - officer to confirm]`.
- **Review workflow**: DRAFT, REVIEWED, APPROVED, REJECTED, enforced by the server (see [Review workflow](#review-workflow)).
- **Recovery of partly processed cases**: if extraction or draft generation did not complete, the case page offers the missing step again without a new upload.
- **PDF download** of the draft, in English and Hindi.
- **Dashboard**: case list with status and language filters, counts per status, deletion of draft cases. Each case shows whether it was registered or created by the audio-first upload, the complainant and police station where recorded, and how far it has got.
- **Field review and approval (C12)**: under `/api/fields`, the officer reviews the extracted information one IIF-I field at a time. Each field shows its AI candidates with their exact transcript evidence, and the officer records a decision (accept, edit, not stated, choose, manual, reconfirm). Decisions are append-only. Approval is refused while required fields or decisions needing review remain. Approving stores an immutable, SHA-256-hashed snapshot of the approved fields and sets the case to APPROVED. Decisions, re-extraction, approvals, refused approvals, role changes and case-officer changes are audited. This is the only way a case is approved, and the case page uses it (Field review and approval). The PDF of an approved case is printed from its verified snapshot. See [docs/architecture/field_review_approval.md](docs/architecture/field_review_approval.md).
- **Case officers**: a case is visible only to its owner (the officer who created it) and the officers the owner assigned; to anyone else it does not exist. See [Case officers and access](#case-officers-and-access).
- **Transcript versions**: the original transcript is never changed. On the case page, "Correct transcript" opens an editor that saves the correction as a new version, and "Show version history" lists every version. Saving a correction does not extract information again or regenerate the draft.

## Technology

### Backend

- **Python 3.11+**, **FastAPI**
- **SQLite** through **SQLAlchemy**, schema managed by **Alembic** migrations
- **Speech-to-text**: the **Deepgram API** (hosted service, model `nova-2`, called over HTTPS with `mip_opt_out=true`), used only when explicitly enabled (opt-in). A local **Faster-Whisper** adapter exists but is deferred: never a default or fallback, used only with an explicit `ASR_ENGINE=faster_whisper`. See [`docs/architecture/local_asr_adapter.md`](docs/architecture/local_asr_adapter.md) and [`docs/architecture/adr/001_asr_runtime.md`](docs/architecture/adr/001_asr_runtime.md)
- **Entity extraction**: the pre-trained English model `dslim/bert-base-NER` (Hugging Face `transformers`) at a pinned revision, read from the local Hugging Face cache only, plus regular-expression patterns. The model is English only; Hindi text is covered by the patterns alone. The `NER_MODEL` setting is not used by the code. See [Entity model (NER)](#entity-model-ner).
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
│   ├── manage_officers.py       # Creates and manages officers (the only way to add one)
│   ├── core/                    # Settings, error handling, UTC time helpers (timeutils.py),
│   │                            #   password hashing (security.py), sessions and sign-in (auth.py)
│   ├── models/models.py         # The application tables, officers and sessions, field review and audit tables
│   ├── schemas/schemas.py       # Request and response schemas
│   ├── routes/                  # auth, cases, upload, ner, fir, review, pdf, people, fields
│   ├── services/
│   │   ├── asr/                 # Speech-to-text adapters: deepgram.py (default, opt-in), local_whisper.py (deferred)
│   │   ├── extraction/          # Entity extraction: service.py (entry point), rules.py (patterns), ner.py (NER model)
│   │   ├── assemble.py          # IIF-I field assembly from the stored extraction
│   │   ├── verify.py            # Evidence verification against the transcript
│   │   ├── field_review.py      # Field decisions, approval and the approved snapshot
│   │   ├── audit.py             # Append-only audit events
│   │   ├── fir_service.py       # FIR templates
│   │   ├── pdf_service.py       # PDF rendering
│   │   ├── pdf_layout_compat.py # Hindi line breaking and text extraction (ReportLab hooks)
│   │   ├── case_status.py       # Approved-case and review rules
│   │   ├── case_access.py       # Case officers: who may reach a case (owner, assigned)
│   │   ├── snapshot_document.py # The approved FIR text, from the verified snapshot (PDF input)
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
│       ├── pages/               # Login, Upload, Register, Dashboard, Review (+ *.test.jsx)
│       ├── components/          # TranscriptPanel, EntitiesPanel, PeoplePanel, FieldReviewPanel (field
│       │                        #   review and approval), registration fields and card, AttachRecording,
│       │                        #   unsaved-changes guard
│       ├── utils/fieldReview.js # Field review: decisions offered, request bodies, readiness display
│       ├── utils/registration.js # Registration validation and request bodies (mirrors the backend)
│       ├── utils/entityProvenance.js # Display of extraction provenance and staleness
│       ├── utils/timestamps.js  # Parsing and display of server timestamps (see Timestamps)
│       ├── utils/authRedirect.js # Safe return path after sign-in
│       ├── store/useStore.js    # Client state
│       ├── store/useAuth.js     # Signed-in officer and session state
│       └── test/                # Test setup and helpers (Vitest)
├── docs/
│   ├── architecture/            # Specification, audits, plans; phase3_baseline.md is the current baseline;
│   │                            #   field_review_approval.md describes C12 field review and approval
│   └── asr-evaluation/          # ASR evaluation dataset protocol, tools and their tests
├── docker-compose.yml
└── *.bat                        # Windows helper scripts
```

## Setup

### Prerequisites

- Python 3.11 or higher (the PDF layout support, `services/pdf_layout_compat.py`, refuses older versions)
- Node.js 20 or higher (the frontend test runner, Vitest 4, requires Node 20, 22 or 24+; the Docker build uses Node 20)
- For audio transcription: a Deepgram API key **and** the explicit opt-in `ENABLE_EXTERNAL_ASR=true` (see [Configuration](#configuration)). Without both the application starts, but audio upload is refused with 503 ("Speech-to-text is not configured on the server") and no recording is sent anywhere.
- For model-assisted entity extraction: the entity model (about 434 MB), provisioned once per machine while online with `python provision_models.py` (see [Entity model (NER)](#entity-model-ner)). Without it the application starts and extraction uses the regular-expression patterns alone.
- FFmpeg, which provides the two executables `ffprobe` (checks every uploaded recording) and `ffmpeg` (converts accepted recordings for transcription). Install it with the system package manager (for example `brew install ffmpeg` on macOS, `apt-get install ffmpeg` on Debian/Ubuntu) so both are on `PATH`, or point `FFPROBE_PATH` and `FFMPEG_PATH` at them. Without them the application starts, but uploads are refused and processing fails (see [Recordings](#recordings-intake-conversion-and-storage)). The Docker image includes them.

### Backend

```bash
cd backend
python -m venv venv
source venv/bin/activate        # Linux/macOS
# venv\Scripts\activate         # Windows

pip install -r requirements.txt -c constraints.txt   # exact versions: see Dependency versions below
python provision_models.py            # the entity model, once, while online (Entity model (NER) below)

cp .env.example .env
# transcription is off by default; to opt in, set ENABLE_EXTERNAL_ASR=true and DEEPGRAM_API_KEY
```

#### Dependency versions

`backend/requirements.txt` (runtime) and `backend/requirements-dev.txt` (tests) list the direct dependencies. `backend/constraints.txt` is the committed lock: the exact version of every package they install, dependencies included. The backend image (`backend/Dockerfile`), CI (`.github/workflows/backend-ci.yml`) and the commands above all install with `-c constraints.txt`, so they get the same versions. Both the image and CI use Python 3.11.18. The lock is validated on Python 3.11 only.

- **torch** is CPU-only. On Linux it comes from the PyTorch CPU index (`2.6.0+cpu`), installed before the rest exactly as the Dockerfile does. On macOS and Windows the PyPI wheel (`2.6.0`) is already CPU-only, so the commands above are enough.
- **To change a version**, edit `constraints.txt` (and the range in `requirements*.txt` if it no longer allows it). Then rebuild the image, check that `pip check` and the full test suite pass in it, and re-check the entity model offline ([Entity model (NER)](#entity-model-ner)). `reportlab` and `uharfbuzz` must not change without re-validating `services/pdf_layout_compat.py`.
- `requirements-asr.txt` (the deferred local engine, not used in Docker or CI) is not covered by the lock.

Create the database with Alembic (run from `backend/`):

```bash
alembic upgrade head
```

This creates the tables and records the schema revision. Create the first officer (you are asked for the password twice; it is never passed on the command line):

```bash
python manage_officers.py create --badge MH-1234 --name "A. Sharma" --station "Central P.S."
```

Start the server:

```bash
uvicorn main:app --reload --port 8000
```

Keep the `.env` file out of version control and do not enable `DEBUG` outside local debugging (it logs SQL statements).

#### Entity model (NER)

- **Model and revision.** `dslim/bert-base-NER` at the immutable Hub commit `d1a3e8f13f8c3566299d95fcfc9a8d2382a9affc` (`ENGLISH_MODEL` and `ENGLISH_MODEL_REVISION` in `backend/services/extraction/ner.py`). The model and its tokenizer are both loaded from that one cache snapshot; the moving `main` branch is never used.
- **Validated stack.** Python 3.11.18, PyTorch 2.6.0+cpu, Transformers 5.24.1, NumPy 1.26.4 (the production image, `backend/Dockerfile`). Transformers 5 disables PyTorch below 2.6, and the model then cannot load.
- **Provisioning** (once per machine or Docker volume, online), from `backend/`:

  ```bash
  python provision_models.py           # download the pinned revision if needed, then verify it
  python provision_models.py --check   # verify only; never contacts the Hub (exit status 1 on failure)
  ```

  The Hub must report the pinned commit before anything is downloaded. Only the six files the application loads are downloaded (`config.json`, `model.safetensors`, `vocab.txt`, `tokenizer_config.json`, `special_tokens_map.json`, `added_tokens.json`), and each is checked against the size and SHA-256 recorded in `provision_models.py`. Rerunning is safe: a verified cache is not downloaded again, missing files are added, and nothing else in the cache is changed or deleted. A file that differs from the pinned revision fails the check and is not replaced; delete that model's folder (`models--dslim--bert-base-NER`) and provision again. `HF_HUB_OFFLINE=1` makes provisioning refuse to run.
- **Cache location.** The default Hugging Face cache: `HF_HUB_CACHE`, else `$HF_HOME/hub`, else `~/.cache/huggingface/hub`. In Docker it is `/app/.hf_cache/hub` (`HF_HOME=/app/.hf_cache`), the `hf_cache` volume, shared by provisioning and the application. The local speech-to-text model uses the same cache by default.
- **At run time** the model is loaded on the first extraction, from the local cache only: the application never downloads it and never contacts the Hub for it (no retry delay without a network), and it can run from a read-only cache. No global offline setting is needed or set.
- **Integrity before loading.** On the first extraction the six files are checked against the same sizes and SHA-256 values as provisioning (`ENGLISH_MODEL_MANIFEST` in `ner.py`), once per process, before the model is built. Altered weights are therefore never used: without this check a model whose weights were changed in place loaded silently and returned different entities (found by the Compose validation). Under amd64 emulation the first extraction, including the check, took about 3 s.
- **Without the model** (not provisioned, incomplete, altered, or only another revision cached) loading fails at once, the log reports `NER model could not be loaded (<error type>). Using rule-based extraction only.`, and every extraction uses the patterns alone until the model is provisioned and the backend restarted. Another cached revision is never used instead. Run `python provision_models.py --check` after installing or deploying to confirm the model is in place.
- **Status.** `GET /health` reports the model under `entity_model` without loading it or contacting the Hub (see [System](#system)). A missing model never makes the application unhealthy or not ready.
- **Size.** About 434 MB on disk (`model.safetensors` is 433 MB). The weights are not in Git and not in the Docker image; with `huggingface_hub` 2.5 the cache also holds small lock, log and file-listing entries.

#### Database and migrations

- **SQLite only.** The migrations after the baseline (`0002`–`0014`) are implemented for SQLite only; PostgreSQL cannot currently reach the required revision (see `DATABASE_SETUP.md`).
- **The server never creates tables and never runs migrations.** At startup it checks, read-only, that the database is at the newest migration revision in the code (currently `0014_field_review`), and refuses to start otherwise: when the database file does not exist, has no Alembic version table, or is at an older or unknown revision. The message names the revision required and the command to run.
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
- Interactive API documentation: http://localhost:8000/docs, served only when `DEBUG=true` (with `DEBUG` off, `/docs`, `/redoc` and `/openapi.json` return 404)

Sign in with a badge ID and password created with `manage_officers.py` (see [Authentication](#authentication)).

The development server forwards `/api` requests to `http://localhost:8000` (`frontend/vite.config.js`). The backend must run on port 8000 for the application to work.

### Windows helper scripts

`setup-casesync.bat` deletes and recreates `backend\venv`, installs dependencies, creates `backend\.env` from `backend\.env.sample` if it does not exist yet (note: the manual setup above uses `.env.example`; the two templates differ, see [Configuration](#configuration)), and runs `backend\setup_database.py`, which creates the database with `alembic upgrade head` only when `DATABASE_URL` is the default local `backend\casesync.db` and that file does not exist yet (an existing database is left unchanged; upgrade it by hand after a backup; an external database, or a configuration that cannot be checked safely, is never migrated by the script and must be prepared by hand). `start-casesync.bat` and `quick-start.bat` start both servers (backend on port 8000, with `python main.py`). The start scripts do not run Alembic: if the database is missing or not at the newest revision, the backend refuses to start (see the note above).

> **Warning: `stop-casesync.bat` is not limited to CaseSync.** It runs `taskkill /f /im python.exe` and `taskkill /f /im node.exe`, which force-terminate **every** Python and Node.js process on the machine, including unrelated ones (other projects, editors' language servers, notebooks). Save your work elsewhere first, or close the two CaseSync windows by hand instead.

### Docker

**Two separate models, configured separately.** In Docker:

| | Speech-to-text (audio → transcript) | Entity model (NER: transcript → fields) |
|---|---|---|
| Runs | Hosted: the **Deepgram API** (`nova-2`, called over HTTPS with `mip_opt_out=true`) | Locally: `dslim/bert-base-NER` at a pinned commit, inside the backend container |
| Set up with | `ENABLE_EXTERNAL_ASR=true` **and** `DEEPGRAM_API_KEY` in the top-level `.env` (opt-in) | `docker compose run --rm backend python provision_models.py`, once per `hf_cache` volume |
| Downloads anything into the image or a volume | No | Yes, about 434 MB into `hf_cache` (provisioning only) |
| Without it | The backend starts and is ready; audio upload is refused with **503** (`Speech-to-text is not configured on the server, so audio cannot be transcribed.`), storing nothing | The backend starts; extraction uses the patterns alone |

`provision_models.py` does **not** set up speech-to-text, and a Deepgram key does **not** provide the entity model.

**Configuring Deepgram (opt-in).** The backend uses Deepgram (`ASR_ENGINE=deepgram`), but external transcription is **off by default** (`ENABLE_EXTERNAL_ASR` defaults to `false`), so no recording leaves the server until an operator opts in. The image has no local speech-to-text engine. The key is never part of an image, the compose file or the repository. Both settings are read from the environment when the containers are created:

```bash
cp .env.example .env      # top-level .env beside docker-compose.yml; ignored by Git
# edit .env, setting BOTH:
#   ENABLE_EXTERNAL_ASR=true
#   DEEPGRAM_API_KEY=<your key>   (create one at https://console.deepgram.com/)
docker compose up -d backend      # recreates the container with the settings; no rebuild needed
```

- The key is **optional for startup and required for transcription**. A key alone does **not** enable transcription: both `ENABLE_EXTERNAL_ASR=true` and the key are needed. Until then, `/health` reports `"speech_service": "deepgram"` and `"speech_service_configured": false`, uploads are refused with 503 and no request is made to Deepgram. With both, `speech_service_configured` is `true`; the key itself is never returned, logged or stored.
- The key is checked only when a recording is transcribed, never at startup. A wrong or revoked key fails that case with `asr_auth`. The recording is kept, so the case can be retried after the key is fixed.
- To opt out again, set `ENABLE_EXTERNAL_ASR=false` (or remove it) and run `docker compose up -d backend`. The key can stay. Uploads are then refused with 503, and any case still queued fails with `asr_not_configured` without being sent.
- The model (`nova-2`) and request options are fixed in `backend/services/asr/deepgram.py`. They are not settings. The configurable Deepgram settings are listed under [Configuration](#configuration).
- The key is an ordinary container environment variable, so anyone who can run `docker inspect` on the host can read it. Limit Docker access on the server accordingly.
- Recordings leave the machine. Use Deepgram only for recordings whose consent covers an external provider (see [Current limitations](#current-limitations), "Transcription").

Build the images, then create the database on the `backend_data` volume with an explicit one-off command, then start:

```bash
docker compose build
docker compose run --rm backend alembic upgrade head
docker compose run --rm backend python provision_models.py
docker compose run --rm -it backend python manage_officers.py create --badge MH-1234 --name "A. Sharma" --station "Central P.S."
docker compose up -d
```

The officer command needs `-it`: the password is typed at an interactive prompt. `provision_models.py` puts the pinned entity model into the `hf_cache` volume (online, once per volume; see [Entity model (NER)](#entity-model-ner)); without it extraction uses the patterns alone. Check a volume without contacting the Hub with `docker compose run --rm backend python provision_models.py --check`.

The application is then served on http://localhost (nginx, which forwards `/api/` to the backend) with the API also published on port 8000. The container never migrates by itself: after an update that adds a migration, the backend refuses to start until `docker compose run --rm backend alembic upgrade head` has been run again (back up the volume's `casesync.db` first). A volume whose database was created at startup by an earlier version (tables, but no Alembic version table) must be adopted first, as described in `backend/migrations/README.md`.

Docker volumes (`docker-compose.yml`):

| Volume | Mounted at | Holds |
|---|---|---|
| `backend_data` | `/app/data` | `casesync.db`, `uploads/` and `pdfs/` (the compose file sets `DATABASE_URL`, `UPLOAD_DIR` and `PDF_OUTPUT_DIR` to paths under `/app/data`). This is the only application-data volume; back it up before migrating |
| `hf_cache` | `/app/.hf_cache` | The Hugging Face model cache: the pinned entity model, put there once by `provision_models.py` and kept across rebuilds and container recreation (the application only reads it). No case data |

Never mount a volume over `/app` itself: it would hide the code in the image.

**Model cache lifecycle (validated with the real Compose file).** On a fresh `hf_cache` volume (`docker compose -p <name>` with a new project name, so the default project's volumes were never touched):

- `provision_models.py --check` fails (`LocalEntryNotFoundError`); the backend starts, `/health` is `healthy` with `entity_model.status` `unavailable`, `/health/ready` is 200, and extraction uses the patterns alone.
- `docker compose run --rm backend python provision_models.py` downloads only the pinned commit (about 414 MB on the volume) and verifies the six hashes; the application, started with `docker compose up -d backend`, reads the same volume at `/app/.hf_cache/hub`.
- After `docker compose up -d --force-recreate backend` (new container, same volume) the model is still there; startup makes no Hub request (no download or retry in the log), `entity_model.status` is `available`, the first extraction loads it from the volume (`loaded`), and the volume is unchanged.
- Provisioning again is a no-op ("verified (already provisioned)"); other models and other revisions on the volume are unchanged.
- With the volume mounted read-only and no network, the application starts, signs in and extracts with the model, and writes nothing to the cache.
- Copies of the volume with a missing file, an incomplete snapshot, altered weights (header or data) or only another revision: `--check` fails, naming the problem; the application stays healthy and ready, reports `failed` with `model_not_provisioned` or `model_integrity_failed`, uses the patterns alone, and never opens another revision.

Provisioning, not the application, writes Hugging Face bookkeeping into the cache: `.locks/`, `xet/` logs, `.agent_harnesses.json`, `CACHEDIR.TAG` and the commit's file listing (`trees/<commit>.json`). At run time the cache is only read, so it can be mounted read-only.

The backend image installs the Debian `ffmpeg` package (`backend/Dockerfile`), which provides both `ffprobe` and `ffmpeg` on `PATH`; the build fails if either is missing, so `FFPROBE_PATH` and `FFMPEG_PATH` are left unset. To check a built image: `docker compose run --rm backend sh -c 'ffprobe -version && ffmpeg -version'`. The `backend_data` volume holds `uploads/` and must be on a filesystem that supports hard links (Docker's local volumes do; see [Filesystem requirements](#filesystem-requirements)).

nginx (`frontend/nginx.conf`) accepts request bodies up to `client_max_body_size 51M` on `/api/`: the backend's 50 MiB upload limit plus 1 MiB for the multipart framing. See [Upload size limits](#upload-size-limits) before changing either.

### Tests

```bash
cd backend
pip install -r requirements-dev.txt -c constraints.txt
python -m pytest
```

The tests use a temporary database and temporary folders, never `casesync.db`, `uploads/` or `pdfs/`, and make no network calls.

**The ordinary run is rules-only for entities.** An autouse fixture in `tests/conftest.py` disables the entity model for every test, so the suite neither needs nor loads it; tests that exercise model output use fakes. `tests/test_provision_models.py` checks provisioning against a synthetic cache, without a network or the model.

**Real-model entity tests (opt-in).** Tests marked `slow` run only with `--run-slow`. With the entity model provisioned (`python provision_models.py`), from `backend/`:

```bash
python -m pytest --run-slow tests/test_extraction_ner.py tests/test_ner_golden_integration.py tests/test_model_readiness.py
```

They (and the real-model readiness test in `tests/test_model_readiness.py`) load the real model at the pinned revision, with every network connection refused, check the cached files against the pinned hashes, and fail (never skip) when the model is missing or altered. `tests/test_ner_golden_integration.py` runs the ten C11 golden transcripts (`tests/test_assemble.py`) through the real extraction, evidence verification and field assembly, and compares each with the validated model-enabled output: the expected FIR values, all 51 fields (values, evidence and candidates), every model entity (group, exact transcript slice and offsets, score within 1e-4, promotion, place role, supersession), the superseded rule entries, and `person_names`, `locations` and `dates` in order. `--run-slow` alone also runs the real speech-to-text test, which needs that model too.

**Workflow, failure-path and approval-security tests (ordinary CI, no model, no network):**

- `tests/test_e2e_fir_workflow.py`: one case from registration to the immutable snapshot through the HTTP API: a real WAV through the real ffprobe check and ffmpeg conversion, processing that fails once with `asr_timeout` and succeeds on retry, transcript v1, extraction and assembly, field decisions, a transcript correction (v2), re-extraction, a decision needing review and its reconfirmation, approval readiness, a refused stale hash, approval, the hash-checked snapshot, the audit trail (one event per decision, the re-extraction, the refusals and the approval; no transcript text or identity in the audit details) and immutability afterwards. The only mocked boundary is the speech-to-text engine (`tests/asr_fakes.py`); extraction runs on the patterns (the model is disabled by `tests/conftest.py`). Needs FFmpeg, like the other real-audio tests.
- `tests/test_e2e_fir_workflow.py` continues (M5) past the snapshot: the approved PDF rendered from the snapshot and retrieved (its stored file is the downloaded one; its text carries the snapshot hash and the approved values), and a second officer for whom the case does not exist until an operator assigns it, who then reads the approved case and PDF but cannot change anything. A second test shows the legacy draft route refusing approval.
- `tests/test_approval_route_security.py`: every mutating route refuses a case approved through C12 (also after its status column has been altered in the database), the snapshot, decisions and audit events refuse SQL updates and deletes, the legacy draft route refuses approval whatever the draft's state and keeps its other transitions, the models refuse any approval without a snapshot, a case approved before M5 stays final but gets no PDF, and a PDF failure does not reverse an approval. The two invariants M4 recorded as strict `xfail`s (every APPROVED case has a snapshot and an approval event; the PDF of a field-approved case is rendered from its snapshot) are plain tests now.
- `tests/test_snapshot_pdf.py`: the PDF route's choice of source (draft marked as a draft; approved case from its verified snapshot; refused without a valid snapshot), snapshot data used even when the draft differs or is altered behind the lock, a hash mismatch refused, repeated generation identical apart from the renderer's generation time, and a rendering failure that keeps the approval and the snapshot.
- `tests/test_case_access.py`: owner, assigned and unassigned officers on every case route (an outsider gets exactly the answer of an unknown case), case list and counts, approval and PDF by an outsider, assignment, removal and transfer (owner only, audited, ids only), access after a transfer, and the operator's `assign-case`. `tests/test_case_officers_migration.py` covers migration 0015.
- `tests/test_model_readiness.py`: the `/health` entity-model status and `/health/ready` in every model state (provisioned, loaded, absent, incomplete, another revision, altered files, load failure, missing `transformers`, read-only cache), on a synthetic cache; model loading itself is faked there.

The failure paths of upload, speech-to-text, processing, extraction, evidence, field review, approval and audit are covered by the existing suites, for example `test_upload_intake.py`, `test_asr_errors.py`, `test_pipeline.py`, `test_processing_api.py`, `test_verify.py`, `test_fields_api.py`, `test_field_approval.py`, `test_field_approval_remediation.py`, `test_field_review_models.py`, `test_audit.py`, `test_workflow_rules.py` and `test_error_disclosure.py`.

**Audio tests need FFmpeg.** The tests that run the real `ffprobe` and `ffmpeg` on generated recordings (in `tests/test_audio_service.py`, `tests/test_upload_intake.py` and `tests/test_audio_conversion_pipeline.py`) are **skipped**, not failed, when the tools are not on `PATH` ("ffmpeg/ffprobe not installed" in `pytest -rs` output). A test run without FFmpeg therefore passes without checking real audio handling. Install FFmpeg first and confirm with `python -m pytest -rs` that none of these tests is reported as skipped.

**Continuous integration (GitHub Actions).** `.github/workflows/backend-ci.yml` runs the complete backend suite on every push to `main` or `phase-3` and on every pull request into them. On Ubuntu 24.04 with Python 3.11 (the version of the production image) it:

1. installs FFmpeg from Ubuntu's packages and checks that `ffmpeg` and `ffprobe` are on `PATH` and run (`-version`), so the audio tests run against the real tools;
2. installs CPU-only `torch` (as `backend/Dockerfile` does), then `requirements-dev.txt`, which includes `requirements.txt` and the packages needed only for testing;
3. runs `python -m pytest -rs` in `backend/` with the project's `pytest.ini`, with no tests excluded;
4. fails if any audio test was skipped because `ffmpeg` or `ffprobe` was not found.

There are no deployment or release steps. Frontend tests are not part of this workflow.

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
- **Manual scripts** `backend/test_deepgram.py`, `backend/test_simple.py` and `backend/test_incident_extraction.py` are developer scripts run directly with `python`, not automated tests, and are excluded from pytest. `test_deepgram.py` sends an audio file to the real Deepgram API (it needs `DEEPGRAM_API_KEY`); `test_simple.py` only checks the Deepgram configuration; `test_incident_extraction.py` runs the entity extraction service, which uses the provisioned entity model (patterns alone without it).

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
2. **Attach the recording** on the case page ("Attach recording"). It is transcribed in the language declared at upload, and its information is then extracted automatically, in the background; the case language (FIR template) is then set from it (Hindi for `hi` and `mixed`, English for `en`). A case has one recording, which cannot be replaced. If the upload fails, the case page is reloaded first, so a recording that was stored despite a lost answer is shown rather than reported as failed.
3. Check the extracted information, then **Generate FIR draft** with the button on the case page. For a registered case, the complainant's name and address and the police station from the registration are used in the draft (see the limitations).
4. Review, approve and download as described below.

The registration is shown on the case page and can be edited ("Edit") until an FIR draft exists. After that, and once a case is approved, it is read-only.

### Audio-first workflow

Registration is the default; the audio-first workflow remains available. **Upload Audio** (`/upload`): choose or drop an audio file, choose the recording language, confirm consent and press **Upload recording**. The recording is opened as a new case, transcribed and its information extracted in the background; check both on the case page, then start **Generate FIR draft** there yourself. The recording is transcribed in the language declared at upload; it is not detected automatically. The case has no registration details; the dashboard marks it "Audio upload", and none are inferred or filled in later. Cases created this way before registration existed open and work as before.

### Case page

- Shows the registration (registered cases only), the transcript, the extracted entities (editable lists), the people of the case and the FIR draft.
- If extraction or draft generation did not complete, an "Extract information" or "Generate FIR draft" button appears. The stored transcript is used; nothing is uploaded again.
- **Out-of-date information is shown and blocked, never silently used.** Extracted information and the FIR draft each record the transcript version they were made from. After a transcript correction they are marked as not from the current version: the draft cannot be generated from such entities, and such a draft cannot be marked reviewed or approved, until the information is extracted again and the draft regenerated (see [Stale data and 409 responses](#stale-data-and-409-responses)).
- **Field review and approval** (the panel above the FIR draft, `frontend/src/components/FieldReviewPanel.jsx`) shows the 51 IIF-I fields under their FIR sections: each field's extraction status (extracted, inferred, conflicting, not stated, not assessed, officer entry), its AI candidates with the exact transcript text and position (and the recording time when known), the officer's own registration or role values, warnings and the current decision (who, when, on which transcript version; marked "Needs review" when it rests on an earlier transcript or a changed officer value). Mentions found in the transcript but assigned to no field are listed separately.
  - **Decide** opens the decision for one field: accept the AI or the officer's value, choose between conflicting candidates, edit the value, enter a value where there is no candidate, mark it not stated by the informant (only for the fields the extraction assesses), or reconfirm a decision against the corrected transcript (the officer picks where the current transcript says it). A reason is asked for where the server requires one, and a telephone number needs the confirmation that it belongs to the informant. Nothing is decided without the officer pressing "Record decision"; no AI value is ever accepted automatically.
  - Every decision is sent with the transcript version and the field's revision the officer saw. If the field changed meanwhile (another decision, or a transcript correction), the server refuses it (409): the panel reloads the fields, shows the field as it now is and says so. Nothing is retried or overwritten.
  - **Extract fields again** (after a confirmation that explains it) re-extracts from the current transcript through the audited field route. Decisions and their history are kept; candidates may change, and decisions resting on an earlier transcript are marked as needing review.
  - The readiness box shows the required fields decided (of how many), the missing required fields, unresolved conflicts, decisions needing review, and why approval is blocked, all as the server reports them.
  - **Review and approve…** asks the server for its approval preview, then shows the values to be approved and the server's content hash. Approval needs an explicit tick ("I have reviewed every value …") and sends exactly the server's hash; the result (snapshot ID, hash, approver, time) is shown and the case becomes final. The page never computes the hash and never treats its own checks as authoritative: a refusal (fields changed, not ready) is shown and the fields reloaded.
- "Edit FIR" opens the template draft as text. "Save Changes" stores it. If saving fails, the text stays in the editor. While there are unsaved changes (including an open field decision), the status buttons and field approval are disabled. Leaving the page with unsaved changes asks for confirmation first.
- The draft's own buttons are "Mark as Reviewed", "Return to Draft" and "Reject FIR". The draft is never approved: the panel says "Approve the FIR in field review." Once the case is approved, the draft can be neither edited nor reviewed.
- "Download draft PDF" (a case that is not approved) prints the draft, headed "NOT AN APPROVED FIR - DRAFT FOR OFFICER REVIEW ONLY". "Download approved FIR (PDF)" (an approved case, also one without a draft) prints the approved snapshot. Each download creates a new PDF file; see [PDF output and fonts](#pdf-output-and-fonts).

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

The template FIR draft:

```
DRAFT ──review──▶ REVIEWED
  ▲                  │
  │                  ├──reject──▶ REJECTED ──return──▶ DRAFT
  └──────return──────┘
```

The case:

```
any status ──field approval (POST /api/fields/{id}/approve:
             readiness + reviewed hash + snapshot + audit event)──▶ APPROVED (final)
```

- **A case is approved only by field approval.** `PUT /api/review/status/{case_id}` refuses APPROVED (400, "A case is approved only through field review ... Nothing was changed."), whatever the draft's state; its DRAFT, REVIEWED and REJECTED transitions are unchanged. The draft's review is a review of the template text, not an approval.
- **Changing the draft text invalidates the review.** Saving different text, or regenerating the draft, returns a REVIEWED or REJECTED draft to DRAFT and clears the reviewer's name; it must be reviewed again. Saving unchanged text or only notes does not.
- **The officer is the signed-in officer.** A review or rejection (and, before M5, an approval) records the officer of the session that made it: their ID (`reviewed_by_officer_id`, `approved_by_officer_id`, `rejected_by_officer_id`) and their label "Name (BADGE)" in `reviewed_by`, `approved_by` and `rejected_by`. An `officer_name` sent in the request is ignored. Names recorded before sign-in existed are kept unchanged, with no officer ID, and the case page marks them "Not verified (recorded before officer sign-in)".
- Returning a draft to DRAFT clears the reviewer (name and ID). `approved_by`, `approved_at` and `approved_by_officer_id` of a draft are no longer written by any route: they hold only approvals made through the draft route before M5 (`approved_at` is NULL, "Not recorded", for those made before it was recorded, and none is inferred from another time).
- A rejection records the rejecting officer separately (`rejected_by`) and keeps the reviewer's name. The rejecting officer stays recorded after the draft is edited, reviewed again or approved; a later rejection replaces it. The case page shows a rejected draft's rejecting officer as "Rejected by" ("Not recorded" for rejections made before this was recorded), and an earlier rejection of a draft that has since been edited, reviewed again or approved as "Previously rejected by". The reviewer and the rejecting officer are always shown separately; the reviewer is never shown as the rejecting officer.
- The notes given with a rejection are stored as its rejection reason (`rejection_reason`), separately from the general officer notes, so a later note (for example an approval note) no longer replaces them. Only a rejection writes it: a later rejection replaces it, and one given without a reason leaves it empty. The case page shows it as "Rejection reason" while the draft is rejected ("Not recorded" when none was given) and as "Previous rejection reason" after the draft is edited, reviewed again or approved. Rejections made before this was stored have no recorded reason.
- **An approved case is final.** No request can change its transcript, entities, people, draft or status, regenerate or delete its stored PDFs, or delete the case; such requests are refused with HTTP 400 and the message "This case is approved and can no longer be changed." Reading the case and downloading its PDF remain possible; downloading a PDF never approves a draft or changes any stored value. Downloading the PDF of an approved case renders and stores a **new** PDF file each time (from the unchanged snapshot); existing PDF files are never overwritten.
- Only DRAFT cases can be deleted.

Every officer of a case (its owner and the officers assigned to it, see [Case officers and access](#case-officers-and-access)) can decide its fields, approve it, and review or reject its draft; there are no further roles, and the officer who decided the fields may also approve (see limitations).

### Approval routes and the FIR snapshot

One route sets a case to APPROVED (verified by `tests/test_approval_route_security.py`):

| Route | What approval checks and stores |
|---|---|
| `POST /api/fields/{case_id}/approve` (C12) | Every required field decided, no decision needing review, the previewed `content_sha256` (rechecked inside the write transaction); stores the immutable snapshot, the APPROVED status and the `approval.approved` audit event in one transaction (or nothing). Refusals are audited (`approval.refused`); a second approval is refused (400) |
| `PUT /api/review/status/{case_id}` to APPROVED | **Refused** (400) since M5, before the draft is read; nothing is written. The route keeps its DRAFT / REVIEWED / REJECTED transitions of the template draft |

- **The invariant is enforced in the models, not only the routes** (`models.APPROVAL_INVARIANT`, a `before_flush` check on every session): a flush that sets a case to APPROVED without its snapshot in the same flush (or already stored), or that sets an FIR draft to APPROVED, is refused (`ApprovalInvariantError`) and nothing is written. So no other code path can approve a case without C12.
- **The frontend approves only through `/api/fields`** (`FieldReviewPanel.jsx`); `updateCaseStatus` is used for the draft's other transitions only.
- **Cases approved through the draft route before M5** (case and/or draft APPROVED, no snapshot) are left as they are: final like any other approved case, no field approval possible, and no PDF (see below). No existing record is changed or backfilled.
- **No route can change a case approved through C12.** Every mutating route answers 400, also when the case's status column has been altered directly in the database: the snapshot alone makes a case final. The legacy status route did not check this: with the status column changed to DRAFT it reviewed and approved the draft of a case that had a snapshot. It now refuses any case that is final by its draft or its snapshot; an APPROVED case keeps its previous answer (invalid transition).
- **The PDF of an approved case is rendered from its snapshot, never from the draft** (see [Approved FIR PDF](#pdf-output-and-fonts)). A case approved without a valid snapshot is refused (409); nothing falls back to the draft. A PDF failure never changes an approval.
- **The snapshot and the audit trail cannot be changed through the application** (no route writes them) **nor through SQL**: triggers refuse updates and deletes of snapshots, field decisions and audit events while the case exists.

## Case officers and access

Case-level authorisation (M5; `backend/services/case_access.py`, table `case_officers`, migration `0015_case_officers`):

- **Owner.** The officer who creates a case (registration, or audio-first upload) is its owner, recorded with the case in the same transaction. A case has at most one owner.
- **Assigned officers.** The owner can assign other active officers by badge ID (`POST /api/cases/{case_id}/officers`), remove them (`DELETE /api/cases/{case_id}/officers/{officer_id}`) and transfer the ownership (`POST /api/cases/{case_id}/owner`; the previous owner no longer works on the case unless assigned again). Any other officer of the case gets 403. The owner cannot be removed, only replaced. An approved case's officers are not changed through the API (400). `GET /api/cases/{case_id}/officers` lists them.
- **Who can do what.** Only the owner and the assigned officers can see a case or act on it, with every case route: list it, read it, attach or stream its recording, read or correct its transcript, extract and re-extract, edit entities and people, generate, edit, review or reject the draft, decide fields, read readiness and the hash preview, approve, read the snapshot and download its PDF. Every officer of the case may decide fields and approve.
- **Everyone else.** To any other officer the case does not exist: every route with `{case_id}` answers 404 "Case not found", byte for byte the answer for an unknown case, before the route reads anything else (a router dependency in `main.py`). The case list and the dashboard counts contain only the officer's own cases. The frontend shows only what the server returns; nothing depends on hiding buttons.
- **Audit.** Assignment, removal and transfer are audited (`case.officer_assigned`, `case.officer_unassigned`, `case.owner_transferred`) with officer ids only (never names or badge IDs). Creating a case is not an audited change: the owner row records who and when.
- **Administration.** There is no administrator role in the API. An operator with access to the database uses `manage_officers.py assign-case`, which makes an active officer the owner of one case (`--case`) or of every case without an owner (`--all-unowned`); `--authorised-by` names the active officer who authorised it, recorded as the actor of the audit event (`via: operator`). It also works for an approved case (handing over a case whose owner has left).
- **Existing cases.** Migration 0015 assigns nobody: which officer is responsible for an older case is not recorded reliably (the registering officer is free text, and reviewers are not owners). **After upgrading, existing cases are not visible to anyone until an operator assigns them**, for example: `python manage_officers.py assign-case --all-unowned --owner MH-1234 --authorised-by MH-0001`. Their data is not changed.

## Authentication

- **Officers** are created, deactivated and given new passwords only with `backend/manage_officers.py`, run from `backend/` against the configured database. There is no registration, password-reset or password-change page or endpoint. Officers are never deleted; deactivating one ends all of their sessions at once. The tool refuses to run unless the database is at the newest migration revision; it never creates or migrates a database.

  ```bash
  python manage_officers.py create --badge MH-1234 --name "A. Sharma" --station "Central P.S."
  python manage_officers.py set-password --badge MH-1234   # ends the officer's sessions
  python manage_officers.py deactivate --badge MH-1234     # ends the officer's sessions
  python manage_officers.py activate --badge MH-1234
  python manage_officers.py list                           # never shows passwords or hashes
  python manage_officers.py assign-case --case <case id> --owner MH-1234 --authorised-by MH-0001
  ```

  Passwords are typed twice at an interactive prompt (not echoed): at least 12 characters, not the badge ID. They are never accepted as arguments, environment variables or piped input. Badge IDs are stored in upper case (A-Z, 0-9, `/ . _ -`, at most 32 characters) and matched case-insensitively at sign-in.
- **Passwords** are stored only as scrypt hashes (N = 2^16, r = 8, p = 1, 16-byte random salt), using the Python standard library, and compared in constant time.
- **Sessions** are stored in the database. The browser receives a random token in an `HttpOnly`, `SameSite=Strict` cookie with path `/api`; only the token's SHA-256 hash is stored. A session ends at sign-out, after `SESSION_IDLE_MINUTES` (default 30) without a request, `SESSION_MAX_HOURS` (default 12) after sign-in, or when the officer is deactivated.
- **Failed sign-ins** all receive the same message, whether the badge is unknown, the password wrong, the officer inactive or the account locked; an unknown badge costs the same password check. After 5 consecutive wrong passwords an account is locked for 15 minutes; a successful sign-in resets the count.
- **Every API route** under `/api` requires a signed-in officer except `POST /api/auth/login`, and every case route also an officer of that case (see [Case officers and access](#case-officers-and-access)); `/health` and `/` are public. A `POST`, `PUT`, `PATCH` or `DELETE` to `/api` is refused with 403 unless its `Origin` header is one of `CORS_ORIGINS`.
- **In the browser**, every page except `/login` requires a signed-in officer. The page an officer was sent away from is reopened after sign-in (only paths inside the application are followed). When the server reports that the session has ended, the officer is returned to the sign-in page and the case data held in the page is discarded; unsaved edits on the page are lost.
- **HTTPS is mandatory outside localhost development.** The password and the session cookie travel in every sign-in and request; over plain HTTP anyone on the network can read them. Behind HTTPS set `SESSION_COOKIE_SECURE=true` so that the cookie is never sent unencrypted, and set `CORS_ORIGINS` to the exact HTTPS origin of the frontend. The provided Docker setup serves plain HTTP on port 80 and is suitable for a single machine only.

## Background processing

A recording is processed in the background after the upload has been answered (HTTP 202), by `backend/services/pipeline.py`:

```
queued ──▶ transcribing ──▶ extracting ──▶ ready
                │                │
                └──────▶ failed ◀┘   (processing_error_code)
```

- **One case at a time.** One lock in the server process serialises runs; a case waiting for it stays `queued`. This assumes a single server process (one uvicorn worker), as every start script and the Docker setup use.
- **Transcription** stores transcript version 1 (`ASR_ORIGINAL`, no author: machine output) together with the language the engine was told to use (from the declared language, never auto-detected); an existing version 1 is never replaced. **Extraction** then runs the existing entity extraction automatically and stores the result linked to that version, exactly as "Extract information" does. The results are suggestions for the officer; no FIR draft is generated.
- **Conversion** comes first, within the `transcribing` stage: the original recording is converted to a 16 kHz mono WAV copy, and that copy is what is sent for transcription (see [Recordings](#recordings-intake-conversion-and-storage)).
- **Failures** set `failed` with a stable code: `asr_not_configured`, `asr_auth`, `asr_rate_limited`, `asr_provider`, `asr_timeout`, `asr_network`, `asr_empty`, `asr_model_unavailable` and `asr_engine` (deferred local engine only), `audio_missing`, `audio_conversion_failed`, `audio_conversion_timeout`, `audio_tools_unavailable`, `extraction_failed`, `interrupted`, `internal`. Each has a fixed message (`GET /api/cases/{id}/processing`); no provider text or exception detail is stored or shown. A failed stage stores nothing of its own, and the recording is kept for a retry.
- **Retry** (`POST /api/cases/{id}/retry`) resumes where the case stands: extraction if it has version 1, otherwise transcription. A case whose recording was lost before it was transcribed (`audio_missing`) can be given its recording again.
- **Restart**: the server does not resume interrupted runs. At startup, every case left `queued`, `transcribing` or `extracting` is marked `failed` / `interrupted` (nothing else about it changes), so it can be retried.
- **While a case is queued or being processed**, the following are refused with 409: deleting the case (both routes), correcting its transcript, extracting or editing/deleting its information, generating or regenerating its FIR draft, and attaching another recording. Reading stays possible.

## Recordings: intake, conversion and storage

Both upload routes (`POST /api/upload/audio` and `POST /api/upload/audio/{case_id}`) check a recording completely before anything is stored or any case is created or changed (`backend/services/audio.py`, `backend/routes/upload.py`). A refused upload stores nothing.

**Every upload must carry:**

- `consent=true`: the officer's confirmation that the complainant consented to the recording. Stored with the signed-in officer and the server time. Missing or any other value: 422.
- `declared_language`: `hi`, `en` or `mixed`, the officer's statement of the recording's language. Stored separately from the language that speech-to-text detects. Missing or any other value: 422.

**Accepted recordings:**

| Check | Rule | Refusal |
|---|---|---|
| Extension | `.wav`, `.mp3`, `.m4a`, `.webm`, `.ogg`, `.flac`, `.mp4` | 400 |
| Size | At most `MAX_UPLOAD_SIZE` bytes (default 52428800, 50 MiB). Counted while the upload is read, which stops as soon as the limit is passed; the file is never held in memory | 413 |
| Content | `ffprobe` must read it as the container its extension names (a `.mp3` must really be MP3; `.m4a` and `.mp4` accept the same MP4 container), with an audio stream that is not damaged or truncated | 422 |
| Duration | More than 0 and at most `MAX_AUDIO_DURATION_SECONDS` (default 600 s, ten minutes), measured from the audio actually present, not only the file header | 422 |

ffprobe runs on local files only, restricted to the accepted containers, so a file cannot make it open other files or network addresses. Each run is limited to 30 seconds (fixed, not configurable); a run that takes longer is refused with 503.

**Storage.** An upload is first written to a private temporary file (`.incoming-<random>.tmp`, owner-only permissions) in `UPLOAD_DIR`. Once accepted, it receives its final name `<case_id><ext>` in the same folder through a hard link, which never replaces an existing file (a second, concurrent upload for the same case is refused with 409), and the temporary name is removed. Its SHA-256 and measured duration are stored on the case.

**Conversion.** Before transcription, the background pipeline converts the original with `ffmpeg` to a 16 kHz, mono, 16-bit PCM WAV copy, `<case_id>.16k.wav`, in `UPLOAD_DIR` (`backend/services/pipeline.py`). Only the first audio stream is used, and the recording's metadata (which may carry device or personal details) is not copied. The copy is written to a temporary file (`.converting-<random>.tmp`) in the same folder, checked to be a complete 16 kHz mono WAV, and only then moved into place; a failed, timed-out or interrupted conversion leaves no partial file. A valid copy at least as new as the original is reused, so a retry does not convert again.

**Retention.** The original recording is never changed, converted in place or removed by processing, including when processing fails; it is kept for a retry. The original and its converted copy are both deleted only when a DRAFT case is deleted, together with its PDFs.

**When ffprobe or ffmpeg is unavailable**, the application still starts, and fails safely without storing anything partial:

- Without a runnable `ffprobe`, every upload is refused with **503** ("The server cannot check audio files at the moment, so the recording was not accepted"). Nothing is stored.
- Without a runnable `ffmpeg`, uploads are accepted, but processing fails with **`audio_tools_unavailable`**. The original recording is kept; install FFmpeg and use Retry.

**Processing failure codes from conversion** (shown with a fixed message on the case page and by `GET /api/cases/{id}/processing`; the original recording is kept in every case):

| Code | Meaning | What to do |
|---|---|---|
| `audio_conversion_failed` | ffmpeg ended with an error, or its output was not a complete 16 kHz mono WAV. Usually a recording that passed the upload check but cannot be decoded completely | Retry once; if it fails again, the recording itself is probably unreadable. The server log has only ffmpeg's exit status (its messages quote the file path and are not logged) |
| `audio_conversion_timeout` | The conversion took longer than `AUDIO_CONVERSION_TIMEOUT_SECONDS` (default 300) and ffmpeg was stopped | Retry. Converting ten minutes of audio normally takes seconds; repeated timeouts point to an overloaded server or storage |
| `audio_tools_unavailable` | `ffmpeg` was not found on `PATH`, or `FFMPEG_PATH` does not point at a runnable program | Install FFmpeg or correct `FFMPEG_PATH`, restart the backend if needed, then Retry |

### Upload size limits

Two limits apply, and they must stay aligned:

| Limit | Where | Value | Applies to |
|---|---|---|---|
| `MAX_UPLOAD_SIZE` | Backend setting (`backend/core/config.py`; `docker-compose.yml` sets it explicitly) | 52428800 bytes (50 MiB) | The recording file itself. **This is the enforcing limit**: larger files are refused with 413 and a JSON message, and nothing is stored |
| `client_max_body_size` | nginx, `location /api/` in `frontend/nginx.conf` (Docker setup only) | `51M` (51 MiB) | The whole HTTP request body: the file plus the multipart framing (boundary lines, part headers and the `consent` and `declared_language` fields, together well under 1 KiB) |

The nginx limit is set 1 MiB above `MAX_UPLOAD_SIZE` so that every file the backend accepts passes the proxy, while larger bodies are refused by nginx with its own 413 page before they reach the backend. The frontend also refuses files over 50 MiB before sending them. To change the upload limit, change `MAX_UPLOAD_SIZE` and set `client_max_body_size` to the new value plus 1 MiB; never set the nginx limit below `MAX_UPLOAD_SIZE` plus the framing, or uploads near the limit are refused by nginx. The development setup (Vite proxy) has no proxy limit.

### Filesystem requirements

Uploaded recordings are put in place with a **hard link** (`os.link`), not a copy or a rename: that is the only way to give the accepted file its final name atomically while guaranteeing that an existing recording is never replaced. Generated PDFs are named the same way in `PDF_OUTPUT_DIR`. The temporary file and the final name are always in the same folder, so the link never crosses filesystems as long as that folder is a single directory on one filesystem.

- **Which paths:** `UPLOAD_DIR` (the temporary upload, the recording, the converted copy and its temporary file) and `PDF_OUTPUT_DIR`. In Docker both are under `/app/data`, the `backend_data` volume.
- **Requirement:** each must be a local directory on a filesystem that supports hard links and atomic rename within a directory: for example ext4, XFS, Btrfs, APFS or NTFS, and Docker's local volumes. Filesystems without hard links (FAT32, exFAT, many SMB/CIFS shares and some FUSE or cloud-storage mounts) do not work.
- **Symptom when it is not met:** every upload that passes the checks fails with **500**; the server log reports an internal error at the placement step. The temporary file is removed and no case is created or changed, so nothing is half-stored; uploads keep failing until storage is fixed.
- **Check before deployment:** run a hard-link test in the configured folder as the user the server runs as, for example `cd "$UPLOAD_DIR" && touch .link-test && ln .link-test .link-test2 && rm .link-test .link-test2` (in Docker: `docker compose run --rm backend sh -c 'cd /app/data/uploads && touch .link-test && ln .link-test .link-test2 && rm .link-test .link-test2 && echo ok'`). Also check that the folder is writable and has room for 50 MiB per upload plus its converted copy (about 1.8 MiB per minute of audio, so up to about 18.3 MiB for ten minutes).
- **Avoiding cross-filesystem problems:** keep `UPLOAD_DIR` a plain directory on one filesystem. Do not mount a different volume or share over only part of it, do not make individual files in it symbolic links to another disk, and if the storage is moved, move the whole folder and point `UPLOAD_DIR` at it.

## API

All routes are under `/api` and, except sign-in, require a signed-in officer (401 otherwise). The complete, generated reference is at http://localhost:8000/docs when `DEBUG=true`.

### Authentication

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/auth/login` | Sign in (`badge_id`, `password`). Sets the session cookie and returns the officer (`id`, `badge_id`, `name`, `police_station`); 401 with one generic message on any failure |
| POST | `/api/auth/logout` | End the current session and clear the cookie |
| GET | `/api/auth/me` | The signed-in officer; 401 without a valid session |

### Upload and transcript

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/upload/audio` | Upload a recording; creates the case, queues it and answers **202** with `case_id` and `processing_status` (audio-first workflow). Transcription and extraction run in the background |
| POST | `/api/upload/audio/{case_id}` | Attach the recording of a registered case; queues it and answers **202**. 409 if the case already has a recording (also for the loser of two simultaneous uploads) or is being processed; 400 if approved |
| GET | `/api/upload/transcript/{case_id}` | Current transcript (`?version=n` for an earlier one) |
| GET | `/api/upload/transcript/{case_id}/versions` | Version history |
| PUT | `/api/upload/transcript/{case_id}` | Store a correction as a new version (form fields `text`, `base_version`) |
| DELETE | `/api/upload/audio/{case_id}` | Delete a DRAFT case and its files |

### Processing

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/cases/{case_id}/processing` | `processing_status` (`queued`, `transcribing`, `extracting`, `ready`, `failed`, or null), `processing_error_code` and its fixed `processing_error_message` (only while failed), `processing_attempts`, `processing_updated_at` |
| POST | `/api/cases/{case_id}/retry` | Queue a failed case again (**202**): extraction only if it has transcript version 1, otherwise transcription of the stored recording. 409 unless failed; 409 with the `audio_missing` message when there is neither a transcript nor a recording; 400 if approved |
| GET | `/api/cases/{case_id}/officers` | The case's owner and assigned officers, and whether the signed-in officer may change them (`can_manage`) |
| POST | `/api/cases/{case_id}/officers` | Assign an active officer (`badge_id`). 201; owner only (403); 409 already assigned; 422 no active officer with that badge; 400 if approved. Audited |
| DELETE | `/api/cases/{case_id}/officers/{officer_id}` | Remove an assigned officer. Owner only (403); 404 not assigned; 409 the owner; 400 if approved. Audited |
| POST | `/api/cases/{case_id}/owner` | Transfer the ownership (`badge_id`); the previous owner loses access. Owner only (403); 409 already the owner; 422 no active officer; 400 if approved. Audited |

Every route with `{case_id}` answers 404 "Case not found" to an officer who does not work on the case, exactly as for an unknown case.

### Field review (C12)

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/fields/{case_id}` | The fields by FIR section with status, candidates (with `candidate_id` and evidence), officer values, the current decision and its validity, `revision`, unassigned mentions and approval readiness (with the preview `content_sha256`) |
| POST | `/api/fields/{case_id}/decisions` | One decision (`field_id`, `action`, `source_transcript_id`, `expected_revision`, and per action `candidate_id`, `source`, `value`, `evidence`, `reason`, `phone_owner_confirmed`). 201; 409 field decided meanwhile, transcript or candidate changed; 422 invalid; 400 approved |
| POST | `/api/fields/{case_id}/reextract` | Extract again from the current transcript (audited); decisions are kept |
| GET | `/api/fields/{case_id}/approval` | Readiness and the `content_sha256` approval would store; nothing written |
| POST | `/api/fields/{case_id}/approve` | Approve (`content_sha256` from the preview). 201 with `snapshot_id`; 409 changed since the preview; 422 not ready (`detail` lists the blocking fields); 400 already approved |
| GET | `/api/fields/{case_id}/snapshot` | The stored snapshot after its integrity check; 404 without one |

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
| PUT | `/api/review/status/{case_id}` | Change the draft's status to DRAFT, REVIEWED or REJECTED (`status`, optional `notes`). APPROVED is refused (400): approval is field approval. The officer recorded is the signed-in officer; an `officer_name` field is ignored |
| PUT | `/api/review/edit/{case_id}` | Edit the draft text (same review rules as `PUT /api/fir/draft`; differs only in notes: `officer_notes` sent here are appended with a timestamp, whereas `PUT /api/fir/draft` replaces them) |
| POST | `/api/review/cases` | Register a case without audio (JSON; `complainant_name` and `police_station` required). Returns 201 with the case; the signed-in officer is its owner |
| PATCH | `/api/review/case/{case_id}` | Change registration fields (only those sent; `null` clears an optional one). 409 once an FIR draft exists; 400 if approved |
| GET | `/api/review/cases` | The signed-in officer's cases (owner or assigned) (`status`, `language`, `skip`, `limit`), with `has_transcript` and `has_fir_draft` per case |
| GET | `/api/review/case/{case_id}` | Case with transcript, entities and draft |
| GET | `/api/review/stats` | Counts per status and language of the signed-in officer's cases |
| DELETE | `/api/review/case/{case_id}` | Delete a DRAFT case and its files |

### PDF

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/pdf/generate/{case_id}` | Render, store as a **new** PDF file and download: for an approved case its verified snapshot (`X-CaseSync-Document: approved-snapshot`, `X-CaseSync-Snapshot-Id`), 409 without a valid snapshot; otherwise the draft, headed as a draft (`X-CaseSync-Document: draft`), 404 without a draft. Earlier PDFs are kept, never overwritten. Changes nothing stored (see [PDF output and fonts](#pdf-output-and-fonts)) |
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
| `PUT /api/review/status/{case_id}` to REVIEWED | The draft is stale |
| `POST /api/people/{case_id}/import`, `.../confirm` | The extraction is stale, or the transcript changes before the change is stored |

Other 409 responses include attaching a recording to a case that already has one, changing the registration once an FIR draft exists, and the People conflicts listed above (a role already held, renaming an extracted person).

### System

`GET /health` (liveness) reports that the server is running, the selected speech-to-text engine (`speech_service`) and whether it is ready (`speech_service_configured`), and the entity model (`entity_model`). `GET /health/ready` (readiness) answers 200 `{"status": "ready", "database": "ok"}` when the database answers and is at the schema revision the code requires (the read-only startup check), and 503 `{"status": "not_ready", "database": "unavailable"}` otherwise; only the error type is logged. Optional capabilities never affect either answer. `GET /` returns the application name, version and links to `/health` and, when `DEBUG` is true, `/docs`. All three are public.

`entity_model` is read-only: reading it never loads the model, never contacts the Hub, never hashes the files and never changes what the next extraction does. It returns no path and no error text:

| Key | Meaning |
|---|---|
| `capability`, `model_id`, `pinned_revision` | `entity_model`, `dslim/bert-base-NER`, the pinned commit |
| `status` | `available` (provisioned, not loaded yet: the next extraction loads it), `loaded`, `unavailable` (not provisioned: the next extraction uses the patterns alone), `failed` (a load was attempted and failed: the patterns alone until the backend is restarted) |
| `provisioned` | the pinned snapshot with all six files is in the local cache (presence only; `provision_models.py --check` and the check before loading verify the hashes) |
| `load_attempted`, `loaded` | whether a load was attempted, and whether the model is loaded |
| `fallback_active` | extraction uses, or will use, the patterns alone |
| `diagnostic_code` | `null`, `model_not_provisioned`, `model_integrity_failed` (files differ from the pinned revision), `model_load_failed` or `transformers_unavailable` |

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
| `field_decisions` | Officer decisions on the IIF-I fields of a case (C12, `0014_field_review`), append-only: one row per decision, numbered 1, 2, 3 … per field, with the evidence, transcript version and extractor version it was decided against |
| `fir_snapshots` | The approved field snapshot of a case (C12): at most one per case, canonical JSON with its SHA-256, the approving officer and time; never changed |
| `case_officers` | Who may work on a case (0015): its owner (at most one) and the officers assigned to it, who assigned them and when. Deleted with the case |
| `audit_events` | Audited actions (C12), append-only. No foreign key to the case, so the history outlives it; only whitelisted metadata is stored (see [Current limitations](#current-limitations)) |

The provenance columns are filled in for extractions and drafts made since provenance was recorded; older rows keep NULL ("not recorded"). Schema changes are made only through Alembic migrations (`backend/migrations/README.md`). The newest revision in the code is `0014_field_review`; the server starts only on a database at that revision. A database that has not yet been upgraded must be backed up and migrated with `alembic upgrade head` before the server will start on it. Whether another installation is at this revision depends on whether it has been migrated; nothing here implies it has. The field review tables are described in [`docs/architecture/field_review_approval.md`](docs/architecture/field_review_approval.md).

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

Settings are read from environment variables or from a `.env` file in the folder the server is started from, normally `backend/.env` (`backend/core/config.py`). Every setting has a default. Audio transcription is off by default: it needs the opt-in `ENABLE_EXTERNAL_ASR=true` and `DEEPGRAM_API_KEY` (see [Docker](#docker) for the Docker setup). Unknown keys in `.env` are ignored.

| Setting | Used for |
|---|---|
| `ASR_ENGINE` | Speech-to-text engine: `deepgram` (default; the selected provider, ADR-001) or `faster_whisper` (the deferred local engine, only when set explicitly; not in the Docker image). Deepgram transcribes only together with `ENABLE_EXTERNAL_ASR=true` and `DEEPGRAM_API_KEY`; otherwise uploads are refused with 503, no request is made, and there is no fallback to another engine |
| `ENABLE_EXTERNAL_ASR` | The opt-in for sending recordings to Deepgram: must be `true` for any transcription request. Default `false` in the application, `docker-compose.yml` and every `.env` example. Enable only for recordings whose consent covers an external provider |
| `ASR_MODEL_REPO`, `ASR_MODEL_REVISION` | Deferred local engine only. The local model and its pinned commit. Defaults `mobiuslabsgmbh/faster-whisper-large-v3-turbo` and `0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf` |
| `ASR_MODEL_CACHE_DIR` | Deferred local engine only. Where the local model is read from. Default empty: the standard Hugging Face cache (`HF_HUB_CACHE` / `HF_HOME`, else `~/.cache/huggingface/hub`) |
| `ASR_CPU_THREADS` | Deferred local engine only. CPU threads for the local engine. Default 4; 1 ≤ value ≤ 64 |
| `DEEPGRAM_API_KEY` | Deepgram engine only. Optional for startup (it is read only when a recording is transcribed), required for transcription together with `ENABLE_EXTERNAL_ASR=true`: a key alone enables nothing, and without it uploads are refused with 503. Any non-empty value counts as configured, so leave it empty rather than a placeholder. Docker: set it in the top-level `.env` ([Docker](#docker)), never in the compose file or image |
| `DEEPGRAM_API_URL` | Optional; Deepgram engine only. Default `https://api.deepgram.com/v1/listen` |
| `DEEPGRAM_TIMEOUT_SECONDS` | Optional; Deepgram engine only. Limit on the whole transcription request (connect, send the audio, transcribe, answer). Default 240, kept below the 300 s the browser and nginx wait for an upload; 0 < value ≤ 3600 |
| `DEEPGRAM_CONNECT_TIMEOUT_SECONDS` | Optional; Deepgram engine only. Limit on opening the connection to Deepgram. Default 15; 0 < value ≤ 300 |
| `SUPPORTED_LANGUAGES` | Deepgram engine only: the languages Deepgram is asked to use. A requested language not in this list is replaced by Deepgram's own language detection. Default `["en", "hi"]`, which covers every language the pipeline requests. Not read by the local engine |
| `DATABASE_URL` | Default `sqlite:///./casesync.db` (relative to the folder the server is started from). Also used by Alembic |
| `CORS_ORIGINS` | Frontend origins allowed by CORS, and the only `Origin` values accepted on state-changing API requests (others get 403). Default `http://localhost:5173` and `http://localhost:5174` (development); Docker sets `http://localhost`. Outside localhost, the exact HTTPS origin of the frontend |
| `SESSION_IDLE_MINUTES` | Minutes without a request after which a session ends. Default 30 |
| `SESSION_MAX_HOURS` | Hours after sign-in after which a session ends regardless of activity. Default 12 |
| `SESSION_COOKIE_SECURE` | Send the session cookie only over HTTPS. Default `false` for localhost development; must be `true` anywhere else, where HTTPS is mandatory |
| `UPLOAD_DIR`, `PDF_OUTPUT_DIR` | Storage folders. Default `backend/uploads` and `backend/pdfs` (resolved from the code location, not the working directory) |
| `MAX_UPLOAD_SIZE` | Largest accepted recording file, in bytes. Default `52428800` (50 MiB); larger uploads are refused with 413 and nothing is stored. Behind nginx, keep `client_max_body_size` 1 MiB above it (see [Upload size limits](#upload-size-limits)) |
| `MAX_AUDIO_DURATION_SECONDS` | Longest accepted recording, in seconds, measured by ffprobe at upload. Default `600` (ten minutes); must be greater than 0. Longer recordings are refused with 422 |
| `FFPROBE_PATH` | Path of the `ffprobe` executable that checks uploads. Default empty: `ffprobe` is looked up on `PATH` each time an upload is checked. If it is missing, or this path is not a runnable program, uploads are refused with 503; the server still starts |
| `FFMPEG_PATH` | Path of the `ffmpeg` executable that converts accepted recordings to 16 kHz mono WAV in the background. Default empty: `ffmpeg` is looked up on `PATH` for each conversion. If it is missing, or this path is not a runnable program, processing fails with `audio_tools_unavailable`; the server still starts |
| `AUDIO_CONVERSION_TIMEOUT_SECONDS` | Upper limit on one conversion, after which ffmpeg is stopped and processing fails with `audio_conversion_timeout`. Default `300`; 0 < value ≤ 3600 |
| `FIR_LEGAL_REFERENCE_EN`, `FIR_LEGAL_REFERENCE_HI` | Legal provision printed under the FIR title. Unset by default: the draft then shows "[Legal provision - to be confirmed by officer]" |
| `DEBUG` | Debug-level logging and SQL statement logging, and serves `/docs`, `/redoc` and `/openapi.json`; leave off |
| `APP_NAME`, `APP_VERSION` | Shown in `/health`, `/` and the API documentation |

Settings that exist but currently have **no effect**:

| Setting | Why |
|---|---|
| `NER_MODEL` | Never used to choose the model: the model `dslim/bert-base-NER` is fixed in `services/extraction/ner.py` (the Docker compose value `bert-base-multilingual-cased` is therefore also ignored) |
| `DEFAULT_LANGUAGE`, `ALLOWED_AUDIO_TYPES`, `HINDI_FONT_PATH` | Not read anywhere. Uploads are checked by file extension; PDFs use the bundled fonts |

Two templates exist, `backend/.env.example` (used by the manual setup above) and `backend/.env.sample` (copied by `setup-casesync.bat`). They list different settings: `.env.example` omits `UPLOAD_DIR` and `PDF_OUTPUT_DIR`, and neither lists `FIR_LEGAL_REFERENCE_EN`/`_HI`. Settings missing from a template simply take their defaults.

## PDF output and fonts

All document text is set in Mukta (Regular and Bold), which covers Devanagari and Latin, with HarfBuzz text shaping so that Hindi vowel signs and conjuncts are drawn correctly. The fonts are bundled in `backend/services/fonts/` under the SIL Open Font License 1.1 (`OFL.txt` in that folder; Copyright (c) 2014, Girish Dalvi, Ek Type); nothing depends on fonts installed on the machine.

If a font file or the `uharfbuzz` package is missing, PDF download is refused with HTTP 503 and the server log says what to install. There is no fallback to a font that cannot render Hindi.

**Long words, page breaks and copied text (D4).** `backend/services/pdf_layout_compat.py` replaces three private ReportLab functions so that a word wider than a line is broken only between complete syllables (HarfBuzz clusters) with its shaped glyph positions kept, page continuations are never shaped a second time, and text copied or extracted from a PDF is the original Unicode text (no private-use characters, vowel signs in logical order). It works only with **ReportLab 4.5.0 and uharfbuzz 0.57.0 exactly** (pinned in `requirements.txt`) on Python 3.11+; with any other version, or if its checks fail, PDF download is refused with HTTP 503 rather than produced without the fix. Text it cannot lay out safely (for example a single syllable wider than a line, a vowel sign with no consonant, right-to-left script, or private-use characters) is refused with HTTP 422 and a fixed message, and no file is written. **Do not upgrade ReportLab or uharfbuzz without re-validating the hooks**: see [docs/architecture/pdf_layout_compat.md](docs/architecture/pdf_layout_compat.md). This is validated on a synthetic corpus; it is not a production approval.

**PDF files.** PDFs are stored in `PDF_OUTPUT_DIR`, each named with the full case ID, a timestamp and a random token. Every `GET /api/pdf/generate/{case_id}` (the "Download PDF" button) renders the stored draft and stores it as a **new** file; an existing PDF is never overwritten. Repeated downloads therefore accumulate files, also for approved cases. `POST /api/pdf/regenerate/{case_id}` and `DELETE /api/pdf/{case_id}` remove a case's earlier PDFs and are refused for approved cases. Deleting a DRAFT case removes its PDFs.

**Draft and approved PDF (M5).** `routes/pdf.py` chooses the document; the D4 renderer (`services/pdf_service.generate_pdf`, its layout and compatibility layer) is unchanged:

- **A case that is not approved** gets its FIR draft. Its first line is "NOT AN APPROVED FIR - DRAFT FOR OFFICER REVIEW ONLY (draft status: ...)", whatever the draft text says (an officer may have edited the template's own draft notice away), and it has no approval block.
- **A case approved through field approval** gets its snapshot. The snapshot is read with the same integrity check as `GET /api/fields/{case_id}/snapshot` (payload hash, canonical form, case, transcript, extractor and catalogue, and every evidence quote against its stored transcript version). `services/snapshot_document.py` turns the verified payload into text: a title, the snapshot ID and content SHA-256, the transcript version, extractor and catalogue, then every one of the 51 fields in catalogue order under its FIR section, with its decided value, "Not stated by the informant" or "Not decided". Nothing comes from the draft, the entities or any other table. The text goes to the D4 renderer with status APPROVED, the approver's label and the snapshot's approval time, so the PDF has the approval block below. The same snapshot always gives the same text: repeated PDFs differ only in the renderer's generation time in the footer. Changing the draft afterwards (refused by every route; tested by changing it behind the lock) does not change the approved PDF.
- **An approved case without a valid snapshot** (approved through the draft route before M5, or a snapshot that fails its check) is refused with 409 and a fixed message; nothing is rendered and nothing is changed. The draft is never printed in its place.
- **A rendering failure** (503, 422 or 500 as before) leaves the approval and the snapshot as they are; only the error type and location are logged, never text. No export record exists, so none can be left behind.

The response says which document it is (`X-CaseSync-Document`: `approved-snapshot` or `draft`; for the approved PDF also `X-CaseSync-Snapshot-Id` and `X-CaseSync-Content-SHA256`).

**Approval block.** The PDF of an approved case (status APPROVED passed to the renderer) has an approval block right after the Case ID line:

```
Status: APPROVED
Approved by: <approved_by as stored, or "Not recorded">
Approved at: <YYYY-MM-DD HH:MM:SS UTC, or "Not recorded">
```

- The labels are English in both English and Hindi PDFs (like "Case ID:" and the footer); the approver is printed exactly as stored, in the same Mukta font, so a Devanagari name renders, and as text, never as markup. "Not recorded" is shown when a value is missing; no other field (reviewer, rejecting officer, notes, other times) is ever used in its place.
- The approver is the officer who approved the fields (the snapshot's `approved_by_officer_id`), printed as "Name (BADGE)".
- The template's draft notice ("DRAFT - SYSTEM-GENERATED FROM AUDIO TRANSCRIPT. REQUIRES OFFICER VERIFICATION." and its Hindi equivalent) is part of the stored draft text and is printed on draft PDFs. The renderer's rule that omits it on an approved document is unchanged, but the approved document is the snapshot text, which never contains it. The stored draft text is never changed.
- DRAFT, REVIEWED and REJECTED drafts give the draft document as before: notice included, no approval block.
- Generating a PDF reads the snapshot or the draft and changes nothing: not the status, approver, approval time, `updated_at` or text.
- PDF files generated before this change are not rewritten; those of approved cases still show the draft notice. What to do with stored PDF files is planned work (Phase 3, D8).

## Current limitations

- **Authorisation is per case, without roles.** Only a case's owner and assigned officers can reach it, but every one of them can do everything with it: decide fields, approve, review or reject the draft, delete a DRAFT case; the officer who decided the fields may also approve (no separation of duties). There is no supervisor or administrator role in the application: administration is `manage_officers.py`. Existing cases need an operator assignment after migration 0015. Passwords are managed only from the command line. Transcript-correction authors, person confirmations and the registering officer are still free text, not linked to the signed-in officer. HTTPS is not provided: do not expose the application beyond localhost without it (see [Authentication](#authentication)), and do not use it with real complaint data.
- **The audit trail is partial.** The append-only `audit_events` table (C12) records, with the signed-in officer, the following:
  - every field decision (`field.accept`, `field.edit`, `field.not_stated`, `field.choose`, `field.manual`, `field.reconfirm`);
  - re-extraction through `POST /api/fields/{case_id}/reextract` (`extraction.rerun`);
  - field approval (`approval.approved`);
  - case-officer changes (`case.officer_assigned`, `case.officer_unassigned`, `case.owner_transferred`);
  - refused field approvals of three kinds: not ready, hash mismatch and extraction not usable (`approval.refused`);
  - role assignment and removal (`person.role_assigned`, `person.role_removed`), including the roles of a deleted person.

  Nothing else writes an audit event:
  - The FIR-draft review and rejection (and approvals made through the draft before M5) record the officer on the draft itself (`reviewed_by`, `approved_by`, `rejected_by` and their officer IDs), not as audit events. Draft approval is refused now and writes nothing.
  - Adding, importing, renaming and confirming a person, and deleting the person record itself, are not audited.
  - Neither are registration changes, transcript corrections, extraction through `POST /api/ner/extract`, draft edits, case deletion and PDF generation.

  Audit metadata is a strict whitelist of identifiers, counts, versions and hashes. It never stores field values, transcript text, evidence quotes, reason text, names or Aadhaar-like numbers. See [`docs/architecture/field_review_approval.md`](docs/architecture/field_review_approval.md), section 7.
- **Transcription.** Transcription uses the hosted Deepgram API and is off by default. Once an operator opts in (`ENABLE_EXTERNAL_ASR=true` and `DEEPGRAM_API_KEY`), every uploaded recording is sent to Deepgram. The request opts out of Deepgram's model-improvement programme, but the audio leaves the machine; use it only for synthetic data or recordings whose consent covers an external provider. Transcription accuracy for real Hindi and English complaints has not been established in this project.
- **Entity extraction is basic.** The model is English only and Hindi relies on patterns, so names and places are often missed, especially in Hindi. Extracted values are suggestions. The extraction does not determine the roles of persons (complainant, accused, witness).
- **People and roles are not used in the draft.** Officers can record people, roles and confirmations in the People panel, but draft generation does not read them. The draft lists accused, witness and property details as unresolved and shows extracted names as complainant candidates (unless a registered complainant name is used, see below).
- **Registration reaches the draft only partly.** Generating a draft for a registered case uses its complainant name, complainant address and police station, the only values the generate endpoint accepts. District, incident date, time, place and description, phone, official FIR number and registering officer are not yet used: the draft still shows extraction candidates or "unavailable" for them, and the incident statement comes from the transcript, not from the officer's description. This is planned work, recorded in `docs/architecture/registration_to_fir_mapping.md`.
- **Registration is not a verified record.** The registering officer is free text, not linked to the signed-in officer. Registration cannot be changed once an FIR draft exists.
- **Older generated text keeps its old times.** Draft texts, officer notes and PDFs produced before the UTC convention (see [Timestamps](#timestamps)) contain server-local times without a timezone label. They are left unchanged.
- **Hindi PDFs.** Hindi rendering was checked by eye on generated pages of synthetic FIRs (vowel signs, conjuncts, punctuation, mixed Hindi-English text, numbers, wrapping). It has not been reviewed by an independent Hindi reader or tried with real statements.
- **PDF status.** The approved PDF is printed from the snapshot and lists the 51 IIF-I fields; it is not the narrative template and is not a legally validated FIR layout. Draft PDFs are headed as drafts. Cases approved through the draft route before M5 get no PDF (no snapshot); PDF files generated before M5 are not rewritten or removed. Each download creates a new PDF file, and nothing records which file was produced at which status.
- **Processing is followed by polling.** The case page asks the server for the processing status every 2 seconds while a case is queued or being processed, shows the current stage, and reloads the case when it is ready (text being typed on the page is kept). A failure is shown with its fixed message and a Retry button; the dashboard shows a processing badge beside the review status. The API reports each speech-to-text failure as a stable code (see [Background processing](#background-processing)): with Deepgram `asr_auth` for HTTP 401/403, `asr_rate_limited` for 429, `asr_provider` for 5xx and any other unexpected status or response, `asr_timeout`, `asr_network` or `asr_empty`. Deepgram's response body is never read, logged or returned. After 5 failed status checks in a row the page stops asking and offers "Check again".
- **Timeouts.** An upload is answered as soon as the recording is stored; transcription runs in the background. The Deepgram request is limited to `DEEPGRAM_TIMEOUT_SECONDS` (default 240 s, then `asr_timeout`). A manual "Extract information" still runs within the request, and the browser waits up to 5 minutes for it; if it gives up, the server may still finish and store the result.
- **Corrections do not update the draft automatically.** After correcting entities or the transcript, the draft changes only when the officer uses "Regenerate FIR draft" on the case page, after a confirmation; this replaces the draft text, including manual edits. A draft made from an earlier transcript version cannot be reviewed or approved until the information has been extracted again and the draft regenerated.
- **No in-browser recording** in the interface.
- **Not a legally validated FIR format.** No claim of legal compliance or production-grade security is made.

## Troubleshooting

- **Every request fails in the browser**: the backend is not running on port 8000.
- **Backend stops at startup with "Database schema check failed"**: the database is missing or not at the newest migration revision; the message says which. Back up `casesync.db` if it exists, then run `alembic upgrade head` in `backend/` (Docker: `docker compose run --rm backend alembic upgrade head`). Start the backend from `backend/`: the default database path is relative to the working directory.
- **"Speech-to-text is not configured"** (upload refused with 503): the selected engine is not ready; the server log says why, and `GET /health` shows the engine and `speech_service_configured`. Set both `ENABLE_EXTERNAL_ASR=true` and `DEEPGRAM_API_KEY` in `backend/.env`, then restart; a key alone is not enough. In Docker, set both in the top-level `.env` and run `docker compose up -d backend` ([Docker](#docker)). (Only with the deferred `ASR_ENGINE=faster_whisper`: install `requirements-asr.txt` and the model, [`docs/architecture/local_asr_adapter.md`](docs/architecture/local_asr_adapter.md).)
- **Upload refused with "The server cannot check audio files at the moment"** (503): `ffprobe` is not installed or not on `PATH`, or `FFPROBE_PATH` is wrong. Install FFmpeg (see [Prerequisites](#prerequisites)); `ffprobe -version` must work for the user the server runs as.
- **Processing fails with `audio_tools_unavailable`**: the same for `ffmpeg` (or `FFMPEG_PATH`). The recording is kept: install FFmpeg, then use Retry on the case page.
- **Processing fails with `audio_conversion_failed` or `audio_conversion_timeout`**: see [Recordings](#recordings-intake-conversion-and-storage). Retry once; the original recording is never lost.
- **Every upload fails with 500** while the audio checks pass: the upload folder probably does not support hard links (see [Filesystem requirements](#filesystem-requirements)).
- **Upload refused with an nginx "413 Request Entity Too Large" page** (Docker): the request is larger than nginx's `client_max_body_size`. If the file is within `MAX_UPLOAD_SIZE`, the two limits are out of step (see [Upload size limits](#upload-size-limits)).
- **First extraction is slower**: the entity model is loaded from the local cache the first time it is used.
- **Entities come from the patterns only** (log: `NER model could not be loaded (...)`): the entity model is not provisioned, or not at the pinned revision. Run `python provision_models.py` from `backend/` (in Docker: `docker compose run --rm backend python provision_models.py`) while online, then restart the backend.
- **PDF download fails with 503**: run `pip install -r requirements.txt` in the backend environment (the `uharfbuzz` package is missing) or restore `backend/services/fonts/`.
- **Delete button missing**: only DRAFT cases can be deleted.
- **No "Approve FIR" on the draft**: approval is in "Field review and approval" ("Review and approve…"), enabled when the server reports every required field decided; the readiness box says what is missing.
- **A case is missing from the dashboard** (or opens as "Case not found"): it belongs to another officer, or it was created before case ownership existed and has no owner yet. An operator assigns it with `manage_officers.py assign-case`.
- **Approved PDF refused (409)**: the case was approved before field approval existed (no snapshot), or its snapshot failed its integrity check (the server log names the snapshot id).
