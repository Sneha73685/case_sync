"""
No HTTP 500 response exposes exception text - on any route, in any mode.

Every failure is injected with a synthetic exception whose message contains a
fake secret, a fake path, a fake database URL and fake complaint data.
"""

import ast
import logging
import os
from pathlib import Path
from uuid import uuid4

import pytest

from conftest import BACKEND_DIR
from conftest import INTAKE_FORM
from core.config import settings

SECRET_MESSAGE = (
    "exploded-detail-text /srv/private/casesync/uploads/recording.wav password=hunter2 "
    "postgresql://admin:S3cretPw@db.internal:5432/casesync "
    "complainant Zubeida Marfatia token=dg-live-0000"
)
SECRET_FRAGMENTS = (
    "exploded-detail-text", "/srv/private", "recording.wav", "hunter2", "postgresql://", "S3cretPw",
    "db.internal", "Zubeida", "Marfatia", "dg-live-0000",
    "Traceback", "File \"", "RuntimeError",
)


class SyntheticFailure(RuntimeError):
    pass


def boom(*args, **kwargs):
    raise SyntheticFailure(SECRET_MESSAGE)


async def async_boom(*args, **kwargs):
    raise SyntheticFailure(SECRET_MESSAGE)


# Loggers of the HTTP test client itself (Starlette's TestClient is built on
# httpx, or on httpx2 in newer releases). They log the request line of the
# test's own request and are not application output. Every other logger is
# checked.
HTTP_CLIENT_LOGGERS = frozenset({"httpx", "httpx2"})


def app_logs(caplog) -> str:
    """Everything the application logged (the HTTP test client's own logger excluded)."""
    assert all(record.exc_info is None for record in caplog.records if record.name not in HTTP_CLIENT_LOGGERS)
    return "\n".join(
        f"{record.levelname} {record.name} {record.getMessage()}"
        for record in caplog.records if record.name not in HTTP_CLIENT_LOGGERS
    )


def error_records(caplog):
    return [r for r in caplog.records if r.levelno >= logging.ERROR and r.name not in HTTP_CLIENT_LOGGERS]


def assert_generic_500(response, caplog, expected_detail):
    assert response.status_code == 500
    assert response.json() == {"detail": expected_detail}
    for fragment in SECRET_FRAGMENTS + ("SyntheticFailure",):
        assert fragment not in response.text, fragment

    logs = app_logs(caplog)
    for fragment in SECRET_FRAGMENTS:
        assert fragment not in logs, fragment
    # Logged exactly once, with type and code location but no message
    assert len(error_records(caplog)) == 1, logs
    assert "SyntheticFailure at " in logs
    assert "test_error_disclosure.py" in logs


def assert_isolation_active():
    """The autouse network and model-download blocks from conftest are in force."""
    import aiohttp
    from services.ner_service import ner_service

    with pytest.raises(AssertionError, match="Network access attempted"):
        aiohttp.ClientSession()
    assert ner_service.ner_pipeline is None
    assert ner_service._model_load_attempted is True


@pytest.fixture(params=[False, True], ids=["debug_off", "debug_on"])
def debug(request, monkeypatch):
    monkeypatch.setattr(settings, "DEBUG", request.param)
    return request.param


@pytest.fixture()
def fir_case(client, make_case):
    case = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    return case


# ---------------------------------------------------------------- audio processing

def assert_background_failure_disclosed_nothing(client, response, caplog):
    """
    Processing runs in the background: the upload answers 202 and the failure
    is recorded on the case as a stable code with a fixed message. Neither
    answer nor the logs carry the exception text; the log names the type and
    code location once.
    """
    from services.pipeline import PROCESSING_ERROR_MESSAGES

    assert response.status_code == 202
    status = client.get(f"/api/cases/{response.json()['case_id']}/processing")
    assert status.status_code == 200
    assert (status.json()["processing_status"], status.json()["processing_error_code"]) == (
        "failed", "internal")
    assert status.json()["processing_error_message"] == PROCESSING_ERROR_MESSAGES["internal"]
    for fragment in SECRET_FRAGMENTS + ("SyntheticFailure",):
        assert fragment not in response.text + status.text, fragment

    logs = app_logs(caplog)
    for fragment in SECRET_FRAGMENTS:
        assert fragment not in logs, fragment
    assert len(error_records(caplog)) == 1, logs
    assert "SyntheticFailure at " in logs
    assert "test_error_disclosure.py" in logs


def test_audio_processing_failure_is_generic(client, db, monkeypatch, caplog, debug):
    from models.models import Case
    from services.whisper_service import whisper_service

    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(whisper_service, "transcribe", async_boom)
    cases_before = db.query(Case).count()

    with caplog.at_level(logging.DEBUG):
        response = client.post(
            "/api/upload/audio",
            data=INTAKE_FORM, files={"file": ("synthetic.wav", b"synthetic audio bytes", "audio/wav")},
        )

    assert_background_failure_disclosed_nothing(client, response, caplog)
    assert "dg-synthetic-key-not-real" not in response.text + app_logs(caplog)
    # The failed case and its recording are kept, for a retry
    db.expire_all()
    assert db.query(Case).count() == cases_before + 1
    client.delete(f"/api/review/case/{response.json()['case_id']}")


def test_audio_database_failure_is_generic_and_cleans_up(client, monkeypatch, caplog, debug):
    """Failure after transcription (while storing it) - upstream text must not leak either."""
    import services.pipeline as pipeline
    from services.whisper_service import whisper_service

    async def fake_transcribe(path, language=None):
        return {"text": "Zubeida Marfatia synthetic transcript", "language": "en", "duration": 1.0}

    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(whisper_service, "transcribe", fake_transcribe)
    monkeypatch.setattr(pipeline, "new_original_transcript", boom)

    with caplog.at_level(logging.DEBUG):
        response = client.post(
            "/api/upload/audio",
            data=INTAKE_FORM, files={"file": ("synthetic.wav", b"synthetic audio bytes", "audio/wav")},
        )

    assert_background_failure_disclosed_nothing(client, response, caplog)
    transcript = client.get(f"/api/upload/transcript/{response.json()['case_id']}")
    assert transcript.status_code == 404  # nothing of the result was stored
    client.delete(f"/api/review/case/{response.json()['case_id']}")


# ---------------------------------------------------------------- entity extraction

def test_entity_extraction_failure_is_generic(client, make_case, monkeypatch, caplog, debug):
    from services.ner_service import ner_service

    case = make_case(text="Zubeida Marfatia synthetic transcript")
    monkeypatch.setattr(ner_service, "extract_entities", async_boom)

    with caplog.at_level(logging.DEBUG):
        response = client.post(f"/api/ner/extract/{case.id}")

    assert_generic_500(response, caplog, "Entity extraction failed due to an internal error.")


# ---------------------------------------------------------------- FIR generation

def test_fir_generation_failure_is_generic(client, db, make_case, monkeypatch, caplog, debug):
    """First generation: the failure is generic and no draft is stored."""
    from models.models import FIRDraft
    from services.fir_service import fir_service

    case = make_case(entities={"incident": "Synthetic incident."})
    monkeypatch.setattr(fir_service, "generate_fir_draft", boom)

    with caplog.at_level(logging.DEBUG):
        response = client.post(f"/api/fir/generate/{case.id}")

    assert_generic_500(response, caplog, "FIR generation failed due to an internal error.")
    assert db.query(FIRDraft).filter(FIRDraft.case_id == case.id).count() == 0


def test_fir_regeneration_failure_is_generic(client, db, fir_case, monkeypatch, caplog, debug):
    """Regeneration: the failure is generic and the existing draft is kept."""
    from models.models import FIRDraft
    from services.fir_service import fir_service

    original = db.query(FIRDraft).filter(FIRDraft.case_id == fir_case.id).one().content
    monkeypatch.setattr(fir_service, "generate_fir_draft", boom)

    with caplog.at_level(logging.DEBUG):
        response = client.post(f"/api/fir/regenerate/{fir_case.id}")

    assert_generic_500(response, caplog, "FIR generation failed due to an internal error.")
    db.expire_all()
    assert db.query(FIRDraft).filter(FIRDraft.case_id == fir_case.id).one().content == original


# ---------------------------------------------------------------- PDF generation

@pytest.mark.parametrize("method,route", [("get", "/api/pdf/generate/{id}"), ("post", "/api/pdf/regenerate/{id}")])
def test_pdf_generation_failure_is_generic(client, fir_case, monkeypatch, caplog, debug, method, route):
    from services.pdf_service import pdf_service

    monkeypatch.setattr(pdf_service, "generate_pdf", boom)

    with caplog.at_level(logging.DEBUG):
        response = getattr(client, method)(route.format(id=fir_case.id))

    assert_generic_500(response, caplog, "PDF generation failed due to an internal error.")


def test_pdf_missing_after_generation_and_failed_delete_are_generic(client, fir_case, monkeypatch, debug):
    from services.pdf_service import pdf_service

    hidden = "/srv/private/casesync/pdfs/hidden-location.pdf"
    # Scoped patch: only this one is reverted. monkeypatch.undo() would also
    # lift the autouse network/model blocks for the rest of the test.
    with monkeypatch.context() as patch:
        patch.setattr(pdf_service, "generate_pdf", lambda **kwargs: hidden)
        response = client.get(f"/api/pdf/generate/{fir_case.id}")
    assert response.status_code == 500
    assert response.json() == {"detail": "PDF file not found after generation"}
    assert "/srv/private" not in response.text

    assert settings.DEBUG is debug
    assert_isolation_active()
    path = Path(pdf_service.generate_pdf("Synthetic FIR", str(fir_case.id), "en"))
    monkeypatch.setattr(pdf_service, "delete_pdf", lambda p: False)
    response = client.delete(f"/api/pdf/{fir_case.id}")
    assert response.status_code == 500
    assert response.json() == {"detail": "Failed to delete PDF"}
    assert str(path.parent) not in response.text
    assert_isolation_active()
    path.unlink()


# ---------------------------------------------------------------- case deletion

@pytest.mark.parametrize("endpoint", ["/api/review/case/{id}", "/api/upload/audio/{id}"])
def test_case_deletion_failure_is_generic_and_restores_files(client, db, make_case, monkeypatch, caplog, debug, endpoint):
    from database import SessionLocal, get_db
    from main import app
    from models.models import Case

    case = make_case()
    case_id = case.id
    audio = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
    audio.write_bytes(b"synthetic audio bytes")

    def failing_session():
        session = SessionLocal()
        session.commit = boom
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = failing_session
    try:
        with caplog.at_level(logging.DEBUG):
            response = client.delete(endpoint.format(id=case_id))
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 500
    assert response.json() == {"detail": "Case was not deleted: database error. No data was changed."}
    logs = app_logs(caplog)
    for fragment in SECRET_FRAGMENTS:
        assert fragment not in response.text and fragment not in logs, fragment
    assert len(error_records(caplog)) == 1
    # Rollback and file restore still happened
    assert audio.exists()
    db.expire_all()
    assert db.query(Case).filter(Case.id == case_id).first() is not None
    audio.unlink()


# ---------------------------------------------------------------- every route

HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})


def all_api_routes():
    """
    Every (method, path) the application serves under /api/, including routes
    hidden from the documentation with include_in_schema=False.

    Newer FastAPI keeps an included router as a single nested entry in
    app.routes; fastapi.routing.iter_route_contexts (the helper FastAPI's own
    OpenAPI generator uses) resolves those to routes with their full path.
    Older FastAPI has no such helper because app.routes is already flat.
    """
    import fastapi.routing
    from main import app

    flatten = getattr(fastapi.routing, "iter_route_contexts", None)
    routes = set()
    for route in (flatten(app.routes) if flatten else app.routes):
        path = getattr(route, "path", None) or ""
        if path.startswith("/api/"):
            for method in (getattr(route, "methods", None) or set()) - {"HEAD", "OPTIONS"}:
                routes.add((method, path))

    # Independent cross-check through the public OpenAPI schema, so that a
    # future change in FastAPI's route representation cannot silently shrink
    # the list. The schema alone is not used as the source because it omits
    # include_in_schema=False routes.
    documented = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items() if path.startswith("/api/")
        for method in operations if method.upper() in HTTP_METHODS
    }
    assert documented <= routes, sorted(documented - routes)
    return sorted(routes)


def test_every_route_returns_only_the_generic_body_on_an_unexpected_failure(caplog, debug):
    """
    Break the database dependency of every API route in turn. Whatever the
    route, the response must be the generic body and nothing may be passed on
    to the ASGI server (which would log the full traceback).
    """
    from database import get_db
    from fastapi.testclient import TestClient
    from main import app

    routes = all_api_routes()
    assert len(routes) >= 20

    def broken_database():
        raise SyntheticFailure(SECRET_MESSAGE)

    # From an allowed frontend origin, so that state-changing requests reach
    # their route (and its database dependency) instead of the Origin check.
    strict_client = TestClient(app, raise_server_exceptions=True,
                               headers={"Origin": "http://localhost:5173"})
    app.dependency_overrides[get_db] = broken_database
    try:
        for method, path in routes:
            caplog.clear()
            with caplog.at_level(logging.DEBUG):
                response = strict_client.request(
                    method, path.format(case_id=uuid4(), person_id=uuid4(), role="WITNESS"),
                    json={"content": "x", "status": "REVIEWED"},
                )
            label = f"{method} {path}"
            assert response.status_code == 500, label
            assert response.json() == {
                "success": False,
                "message": "An internal server error occurred.",
                "detail": None,
            }, label
            logs = app_logs(caplog)
            for fragment in SECRET_FRAGMENTS:
                assert fragment not in response.text, f"{label}: {fragment}"
                assert fragment not in logs, f"{label}: {fragment}"
            assert len(error_records(caplog)) == 1, label
            assert f"Unhandled SyntheticFailure on {method} " in logs, label
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_no_handler_builds_a_response_from_an_exception_object():
    """
    Structural check of the real response paths (not a text search): inside
    every `except ... as <name>` block of the application, no response,
    HTTPException or return value may be built from the caught exception,
    and it may not be passed to a logger except through type(...).
    """
    sources = [BACKEND_DIR / "main.py", BACKEND_DIR / "database.py"]
    for folder in ("core", "routes", "services"):
        sources += sorted((BACKEND_DIR / folder).glob("*.py"))

    # schema_error_message (database.py) returns the text of a SchemaRevisionError
    # only, built from fixed text, revision IDs and counts; None for anything else.
    # _intake_http_error (routes/upload.py) answers with an AudioIntakeError's
    # status, and its message, which is fixed text per class plus sizes or
    # durations (services/audio.py): never a path, ffprobe output or str(error).
    allowed_wrappers = {"type", "internal_error", "describe_error_location", "_safe_error_response", "_restore",
                        "schema_error_message", "_intake_http_error"}
    handlers_seen = 0
    violations = []

    for path in sources:
        tree = ast.parse(path.read_text())
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        for handler in [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler) and n.name]:
            handlers_seen += 1
            for node in ast.walk(handler):
                if not (isinstance(node, ast.Name) and node.id == handler.name):
                    continue
                # Walk up to the nearest enclosing call and see what consumes the exception
                parent = parents[node]
                while not isinstance(parent, (ast.Call, ast.ExceptHandler)):
                    parent = parents[parent]
                consumer = None
                if isinstance(parent, ast.Call):
                    function = parent.func
                    consumer = function.id if isinstance(function, ast.Name) else getattr(function, "attr", None)
                if consumer not in allowed_wrappers:
                    violations.append(f"{path.name}:{node.lineno} exception used via {consumer}")

    assert handlers_seen >= 8  # the scan really covered the handlers
    # The only tolerated uses are in the speech service, which re-raises
    # internal exceptions (never responses) that the upload route then hides.
    tolerated = [v for v in violations if v.startswith("whisper_service.py")]
    assert violations == tolerated, violations


def test_no_route_passes_dynamic_exception_text_as_detail():
    """Every HTTPException in the route/service layer with a 5xx status has a constant detail."""
    checked = 0
    for folder in ("routes", "services"):
        for path in sorted((BACKEND_DIR / folder).glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "HTTPException"):
                    continue
                keywords = {k.arg: k.value for k in node.keywords}
                status = keywords.get("status_code")
                if isinstance(status, ast.Constant) and status.value >= 500:
                    checked += 1
                    assert isinstance(keywords["detail"], ast.Constant), f"{path.name}:{node.lineno}"
    assert checked >= 5


# ---------------------------------------------------------------- expected errors unchanged

def test_expected_client_errors_keep_their_status_codes_and_messages(client, make_case, monkeypatch):
    unknown = uuid4()

    for method, path in [
        ("get", "/api/upload/transcript/not-a-uuid"), ("post", "/api/ner/extract/not-a-uuid"),
        ("post", "/api/fir/generate/not-a-uuid"), ("get", "/api/pdf/generate/not-a-uuid"),
        ("get", "/api/review/case/not-a-uuid"), ("delete", "/api/review/case/not-a-uuid"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 400, path
        assert response.json() == {"detail": "Invalid case ID format"}

    assert client.post(f"/api/ner/extract/{unknown}").json() == {"detail": "Case not found"}
    assert client.post(f"/api/fir/generate/{unknown}").status_code == 404
    assert client.get(f"/api/pdf/generate/{unknown}").status_code == 404
    assert client.get(f"/api/review/case/{unknown}").status_code == 404

    case = make_case()
    response = client.post(f"/api/fir/generate/{case.id}")
    assert response.status_code == 404
    assert response.json() == {"detail": "Entities not found. Please run entity extraction first."}

    response = client.post("/api/upload/audio", data=INTAKE_FORM, files={"file": ("notes.txt", b"x", "text/plain")})
    assert response.status_code == 400
    assert response.json()["detail"].startswith("Unsupported file format. Allowed:")

    # Speech-to-text not configured: refused (503) before anything is read
    response = client.post("/api/upload/audio", data=INTAKE_FORM, files={"file": ("a.wav", b"12345", "audio/wav")})
    assert response.status_code == 503

    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE", 4)
    response = client.post("/api/upload/audio", data=INTAKE_FORM, files={"file": ("a.wav", b"12345", "audio/wav")})
    assert response.status_code == 413 and response.json()["detail"].startswith("File too large")

    assert client.put(f"/api/review/status/{case.id}", json={"status": "NOT_A_STATUS"}).status_code == 422
    assert client.post("/api/upload/audio").status_code == 422


def test_successful_routes_are_unchanged(client, make_case):
    case = make_case(text="My name is Asha Verma. My bag was taken in Delhi.")

    extracted = client.post(f"/api/ner/extract/{case.id}")
    assert extracted.status_code == 200 and extracted.json()["entities"]["person_names"] == ["Asha Verma"]

    generated = client.post(f"/api/fir/generate/{case.id}")
    assert generated.status_code == 200 and generated.json()["success"] is True

    pdf = client.get(f"/api/pdf/generate/{case.id}")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    assert f"FIR_{case.id}_" in pdf.headers["content-disposition"]

    assert client.get(f"/api/pdf/preview/{case.id}").json()["message"] == "PDF already exists"
    assert client.delete(f"/api/pdf/{case.id}").status_code == 200
    assert client.delete(f"/api/review/case/{case.id}").status_code == 200


# ---------------------------------------------------------------- startup

def test_startup_database_failure_does_not_expose_the_error_message(monkeypatch, caplog):
    import traceback

    import main
    from fastapi.testclient import TestClient

    # An unexpected error (not a SchemaRevisionError) during the startup
    # schema check: only its type and location may be logged.
    monkeypatch.setattr(main, "verify_schema_revision", boom)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(RuntimeError) as raised:
            with TestClient(main.app):
                pass

    # What the server would print for the failed startup
    printed = "".join(traceback.format_exception(raised.value))
    assert "Database schema check failed" in printed
    logs = app_logs(caplog)
    for fragment in SECRET_FRAGMENTS[:-3]:
        assert fragment not in printed, fragment
        assert fragment not in logs, fragment
    assert "Database schema check failed: SyntheticFailure at " in logs
