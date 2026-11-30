"""
Shared test setup for the CaseSync backend.

Isolation guarantees (established before any application module is imported):
- No credentials: DEEPGRAM_API_KEY is empty and the working directory is a
  temporary folder, so the developer's .env file is never read.
- No real data: the database, upload and PDF directories all point into a
  temporary folder. The real casesync.db / uploads/ are never opened.
- No network: aiohttp sessions and the NER model download are blocked.
- No speech model: the local ASR adapter looks for its model in an empty
  cache folder under the temporary folder, and the Hugging Face Hub is
  offline, so no test loads or downloads a model. Tests that transcribe
  install the fake adapter (tests/asr_fakes.py). The real-model test is
  marked ``slow`` and runs only with --run-slow (tests/test_asr_real_model.py;
  the cached English NER model: tests/test_extraction_ner.py).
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
os.environ["ASR_MODEL_CACHE_DIR"] = str(TEST_ROOT / "empty-model-cache")
# The application default engine (Deepgram), disabled: no test sends audio out
os.environ.pop("ASR_ENGINE", None)
os.environ["ENABLE_EXTERNAL_ASR"] = "false"
os.environ["HF_HUB_OFFLINE"] = "1"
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
    from services.extraction.ner import pretrained_ner

    # Hard stop if the app is somehow pointed at real data
    assert Path(settings.UPLOAD_DIR).is_relative_to(TEST_ROOT)
    assert Path(settings.PDF_OUTPUT_DIR).is_relative_to(TEST_ROOT)
    assert str(TEST_ROOT) in settings.DATABASE_URL
    assert settings.DEEPGRAM_API_KEY == ""
    assert Path(settings.ASR_MODEL_CACHE_DIR).is_relative_to(TEST_ROOT)
    assert settings.ENABLE_EXTERNAL_ASR is False

    monkeypatch.setattr(aiohttp, "ClientSession", _NetworkBlocked)
    # Regex-only extraction: never download/load the transformer model
    monkeypatch.setattr(pretrained_ner, "ner_pipeline", None)
    monkeypatch.setattr(pretrained_ner, "_model_load_attempted", True)
    yield


@pytest.fixture(autouse=True)
def _fresh_processing_lock(monkeypatch):
    """
    A new processing lock for every test (services/pipeline.PROCESSING_LOCK).
    asyncio binds a lock to the event loop that first waits on it, and test
    clients and asyncio.run() each use their own loop; the server has one.
    """
    import asyncio

    from services import pipeline

    monkeypatch.setattr(pipeline, "PROCESSING_LOCK", asyncio.Lock())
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


# A frontend origin from the default CORS_ORIGINS: state-changing API
# requests without an allowed Origin header are refused (core/auth.py).
TEST_ORIGIN = "http://localhost:5173"

# The synthetic officer every authenticated test client signs in as. The
# password exists only in this test run's temporary database.
TEST_OFFICER_BADGE = "TEST-0001"
TEST_OFFICER_NAME = "Test Officer"
TEST_OFFICER_STATION = "Test Station"
TEST_OFFICER_PASSWORD = "synthetic-test-password-1"
TEST_OFFICER_LABEL = f"{TEST_OFFICER_NAME} ({TEST_OFFICER_BADGE})"

# The officer's declarations every accepted upload must carry (C7): consent
# and the declared language of the recording.
INTAKE_FORM = {"consent": "true", "declared_language": "en"}

# What the stubbed audio check reports for every upload (see
# _stub_audio_check): a valid 4.2 s mono WAV.
STUB_PROBE_DURATION = 4.2


def pytest_addoption(parser):
    parser.addoption(
        "--run-slow", action="store_true", default=False,
        help="also run tests marked slow (the real local ASR and NER models; need them cached)",
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-slow"):
        return
    skip = pytest.mark.skip(reason="slow: run with --run-slow (real local model; needs it cached)")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "slow: needs a real local model (ASR or NER, cached); skipped unless --run-slow",
    )
    config.addinivalue_line(
        "markers",
        "real_audio_check: run the upload routes' real ffprobe check instead of the stub",
    )
    config.addinivalue_line(
        "markers",
        "real_audio_conversion: run the pipeline's real ffmpeg conversion instead of the stub",
    )


def write_converted_wav(path, frames=1600):
    """A valid 16 kHz mono 16-bit WAV of silence (0.1 s by default)."""
    import wave

    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16000)
        writer.writeframes(b"\x00\x00" * frames)


@pytest.fixture(autouse=True)
def conversions(request, monkeypatch):
    """
    The synthetic recordings of most tests are not real audio, so the
    pipeline's ffmpeg conversion (services/pipeline.convert_to_wav) is
    replaced by a stub that writes a valid 16 kHz mono WAV of silence at the
    target path. The pipeline's own logic (reuse of a valid copy, the
    original left untouched, failure codes) still runs. Returns the list of
    (source, output) conversions made. Tests marked ``real_audio_conversion``
    use the real ffmpeg.
    """
    calls = []
    if request.node.get_closest_marker("real_audio_conversion"):
        yield calls
        return

    from services import pipeline

    async def fake_convert(source, output, **kwargs):
        if not os.path.isfile(source):
            raise FileNotFoundError("recording not found")
        calls.append((source, output))
        write_converted_wav(output)
        return output

    monkeypatch.setattr(pipeline, "convert_to_wav", fake_convert)
    yield calls


@pytest.fixture(autouse=True)
def _stub_audio_check(request, monkeypatch):
    """
    Most tests upload synthetic bytes that are not real audio. The upload
    routes' ffprobe step (routes/upload.py: resolve_ffprobe, probe_audio) is
    replaced by a stub that accepts them as a 4.2 s WAV, like the faked
    speech-to-text. Streaming, the size limit, SHA-256 and every other check
    still run. Tests marked ``real_audio_check`` use the real ffprobe.
    """
    if request.node.get_closest_marker("real_audio_check"):
        yield
        return

    from routes import upload
    from services.audio import AudioProbe

    probe = AudioProbe(duration_seconds=STUB_PROBE_DURATION, codec="pcm_s16le",
                       sample_rate=16000, channels=1, format_name="wav")
    monkeypatch.setattr(upload, "resolve_ffprobe", lambda: "/stub/ffprobe")
    monkeypatch.setattr(upload, "probe_audio", lambda path, **kwargs: probe)
    yield


def create_officer(badge, password, name="Synthetic Officer", station="Synthetic Station",
                   active=True):
    """Insert a synthetic officer into the temporary test database; returns its id."""
    from core.security import hash_password
    from core.timeutils import utc_now
    from database import SessionLocal
    from models.models import Officer

    with SessionLocal() as session:
        now = utc_now()
        officer = Officer(
            badge_id=badge, name=name, police_station=station,
            password_hash=hash_password(password), is_active=active,
            failed_login_count=0, created_at=now, updated_at=now,
        )
        session.add(officer)
        session.commit()
        return officer.id


@pytest.fixture(scope="session")
def test_officer_id(_schema_at_head):
    """The id of the synthetic officer the authenticated client signs in as."""
    return create_officer(TEST_OFFICER_BADGE, TEST_OFFICER_PASSWORD,
                          name=TEST_OFFICER_NAME, station=TEST_OFFICER_STATION)


def sign_in(test_client, badge=TEST_OFFICER_BADGE, password=TEST_OFFICER_PASSWORD):
    response = test_client.post("/api/auth/login", json={"badge_id": badge, "password": password})
    assert response.status_code == 200, response.text
    return response


@pytest.fixture(scope="session", autouse=True)
def _cases_made_by_tests_are_owned_by_the_test_officer(test_officer_id):
    """
    Case-level authorisation (services/case_access.py): only a case's owner
    and assigned officers can reach it. A case a test inserts directly
    (make_case, db.add(Case(...))) rather than through the API is given the
    test officer as its owner, as if the test officer had created it; a
    case created through the API gets its owner from the route. Tests of
    authorisation itself remove or change these rows explicitly.
    """
    import uuid as _uuid

    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from core.timeutils import utc_now
    from models.models import CASE_OFFICER_OWNER, Case, CaseOfficer

    from database import engine as test_engine

    def give_owner(session, _context, _instances):
        new_cases = [obj for obj in session.new if isinstance(obj, Case)]
        if not new_cases:
            return
        # Only the test database has the test officer (migration tests use their own)
        bind = session.get_bind()
        if str(getattr(bind, "url", None)) != str(test_engine.url):
            return
        owned = {obj.case_id for obj in session.new if isinstance(obj, CaseOfficer)}
        for case in new_cases:
            if case.id is None:
                case.id = _uuid.uuid4()
            if case.id not in owned:
                session.add(CaseOfficer(case_id=case.id, officer_id=test_officer_id,
                                        role=CASE_OFFICER_OWNER,
                                        assigned_by_officer_id=test_officer_id,
                                        assigned_at=utc_now()))

    event.listen(Session, "before_flush", give_owner)
    yield
    event.remove(Session, "before_flush", give_owner)


def assign_officer(case_id, badge):
    """Assign the officer with ``badge`` to the case (directly in the test database)."""
    from core.timeutils import utc_now
    from database import SessionLocal
    from models.models import CASE_OFFICER_ASSIGNED, CaseOfficer, Officer

    with SessionLocal() as session:
        officer = session.query(Officer).filter(Officer.badge_id == badge).one()
        session.add(CaseOfficer(case_id=case_id, officer_id=officer.id, role=CASE_OFFICER_ASSIGNED,
                                assigned_by_officer_id=officer.id, assigned_at=utc_now()))
        session.commit()


def legacy_approve(case_id, *, draft=True, approved_by=None, approved_by_officer_id=None,
                   approved_at=None):
    """
    Mark a case APPROVED as an approval made before field approval (M5)
    left it: the case (and, with ``draft``, its FIR draft) APPROVED, with no
    snapshot and no audit event. No route can do this any more, and the
    models refuse it (models.APPROVAL_INVARIANT), so it is written with SQL,
    as such rows exist in an older database.
    """
    from sqlalchemy import text

    from database import SessionLocal

    hex_id = case_id.hex if hasattr(case_id, "hex") else str(case_id).replace("-", "")
    with SessionLocal() as session:
        session.execute(text("UPDATE cases SET status = 'APPROVED' WHERE id = :id"), {"id": hex_id})
        if draft:
            session.execute(text(
                "UPDATE fir_drafts SET status = 'APPROVED', approved_by = :by, "
                "approved_by_officer_id = :by_id, approved_at = :at WHERE case_id = :id"),
                {"id": hex_id, "by": approved_by,
                 "by_id": approved_by_officer_id.hex if approved_by_officer_id else None,
                 "at": approved_at})
        session.commit()


@pytest.fixture(scope="session")
def client(_schema_at_head, test_officer_id):
    """A test client signed in as the synthetic test officer."""
    from main import app

    with TestClient(app, raise_server_exceptions=False,
                    headers={"Origin": TEST_ORIGIN}) as test_client:
        sign_in(test_client)
        yield test_client


def officer_label(badge, name=None):
    """The label the server records for an officer created by officer_client."""
    return f"{name or 'Officer ' + badge} ({badge})"


@pytest.fixture(scope="session")
def officer_client(_schema_at_head):
    """
    ``officer_client(badge, name=None)``: a test client signed in as another
    synthetic officer (created on first use, then reused for the session),
    for tests in which several officers act on one case. Its recorded label
    is ``officer_label(badge, name)``.
    """
    import contextlib

    from main import app

    clients = {}
    with contextlib.ExitStack() as stack:
        def _client(badge, name=None):
            if badge not in clients:
                create_officer(badge, TEST_OFFICER_PASSWORD, name=name or f"Officer {badge}")
                test_client = stack.enter_context(TestClient(
                    app, raise_server_exceptions=False, headers={"Origin": TEST_ORIGIN}))
                sign_in(test_client, badge)
                clients[badge] = test_client
            return clients[badge]

        yield _client


@pytest.fixture()
def anon_client(_schema_at_head):
    """A test client with an allowed Origin but no session."""
    from main import app

    with TestClient(app, raise_server_exceptions=False,
                    headers={"Origin": TEST_ORIGIN}) as test_client:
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
