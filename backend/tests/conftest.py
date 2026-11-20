"""
Shared test setup for the CaseSync backend.

Isolation guarantees (established before any application module is imported):
- No credentials: DEEPGRAM_API_KEY is empty and the working directory is a
  temporary folder, so the developer's .env file is never read.
- No real data: the database, upload and PDF directories all point into a
  temporary folder. The real casesync.db / uploads/ are never opened.
- No network: aiohttp sessions and the NER model download are blocked.
"""

import os
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent
TEST_ROOT = Path(tempfile.mkdtemp(prefix="casesync-tests-"))

os.environ["DEEPGRAM_API_KEY"] = ""
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_ROOT / 'test.db'}"
os.environ["UPLOAD_DIR"] = str(TEST_ROOT / "uploads")
os.environ["PDF_OUTPUT_DIR"] = str(TEST_ROOT / "pdfs")
os.environ.pop("DEBUG", None)
sys.path.insert(0, str(BACKEND_DIR))

# The app loads ".env" relative to the working directory when settings are
# first imported. Import them from the empty temp folder so the developer's
# real .env (and the secrets in it) is never read by the test run.
_original_cwd = os.getcwd()
os.chdir(TEST_ROOT)
try:
    import core.config  # noqa: E402,F401
finally:
    os.chdir(_original_cwd)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


class _NetworkBlocked:
    def __init__(self, *args, **kwargs):
        raise AssertionError("Network access attempted during tests")


@pytest.fixture(autouse=True)
def _isolation(monkeypatch):
    """Block outbound HTTP and the NER model download for every test."""
    import aiohttp
    from core.config import settings
    from services.ner_service import ner_service

    # Hard stop if the app is somehow pointed at real data
    assert Path(settings.UPLOAD_DIR).is_relative_to(TEST_ROOT)
    assert Path(settings.PDF_OUTPUT_DIR).is_relative_to(TEST_ROOT)
    assert str(TEST_ROOT) in settings.DATABASE_URL
    assert settings.DEEPGRAM_API_KEY == ""

    monkeypatch.setattr(aiohttp, "ClientSession", _NetworkBlocked)
    # Regex-only extraction: never download/load the transformer model
    monkeypatch.setattr(ner_service, "ner_pipeline", None)
    monkeypatch.setattr(ner_service, "_model_load_attempted", True)
    yield


TEST_DATABASE_URL = f"sqlite:///{TEST_ROOT / 'test.db'}"


@pytest.fixture(scope="session", autouse=True)
def _schema_at_head():
    """
    Build the temporary test database with the migrations, as a real
    installation is built: startup only verifies the revision and never
    creates tables. The URL is explicit and points into TEST_ROOT.
    """
    from alembic import command
    from alembic.config import Config

    assert TEST_DATABASE_URL == os.environ["DATABASE_URL"]
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(scope="session")
def client(_schema_at_head):
    from main import app

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture()
def db(_schema_at_head):
    from database import SessionLocal

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def make_case(db):
    """
    Create a synthetic case with transcript (and optionally entities).

    Entities are recorded as extracted from the case's transcript (version
    1), as the extraction route stores them. ``legacy_entities=True`` stores
    them with unknown (NULL) provenance instead, like rows that existed
    before provenance was recorded.
    """
    from datetime import datetime, timezone

    from models.models import Case, Entity, LanguageEnum, Transcript, TranscriptOrigin

    def _make(language="en", entities=None, text="Synthetic transcript.", case_id=None,
              legacy_entities=False):
        case = Case(language=LanguageEnum(language))
        if case_id is not None:
            case.id = case_id
        db.add(case)
        db.flush()
        transcript = Transcript(
            case_id=case.id, version_number=1, origin=TranscriptOrigin.ASR_ORIGINAL,
            text=text, audio_filename="synthetic.wav",
        )
        db.add(transcript)
        db.flush()
        if entities is not None:
            provenance = {} if legacy_entities else {
                "source_transcript_id": transcript.id,
                "extracted_at": datetime.now(timezone.utc).replace(tzinfo=None),
            }
            db.add(Entity(
                case_id=case.id,
                person_names=entities.get("person_names", []),
                locations=entities.get("locations", []),
                dates=entities.get("dates", []),
                incident=entities.get("incident", ""),
                raw_entities=[],
                **provenance,
            ))
        db.commit()
        return case

    return _make
