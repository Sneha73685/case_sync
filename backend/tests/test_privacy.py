"""Deepgram privacy opt-out and log hygiene."""

import asyncio
import logging
import re

import pytest

from conftest import BACKEND_DIR, REPO_DIR

FAKE_KEY = "dg-synthetic-key-0000-not-real"
SECRET_TRANSCRIPT = "Zubeida Marfatia lost her wallet near Quillon Bazaar"

DEEPGRAM_PAYLOAD = {
    "metadata": {"duration": 4.2, "detected_language": "en"},
    "results": {"channels": [{"alternatives": [
        {"transcript": SECRET_TRANSCRIPT, "confidence": 0.93}
    ]}]},
}


class FakeResponse:
    status = 200

    async def json(self):
        return DEEPGRAM_PAYLOAD

    async def text(self):
        return ""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    calls = []

    def __init__(self, *args, **kwargs):
        # The service passes its explicit request timeout (timeout=...)
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def post(self, url, headers=None, params=None, data=None):
        FakeSession.calls.append({"url": url, "headers": headers, "params": params})
        return FakeResponse()


def test_mip_opt_out_enabled_in_request_parameters():
    from services.asr.deepgram import deepgram_service

    for language in (None, "en", "hi"):
        assert deepgram_service._build_params(language)["mip_opt_out"] == "true"


def test_transcribe_sends_opt_out_and_logs_no_sensitive_data(monkeypatch, caplog, tmp_path):
    from core.config import settings
    import sys
    import services.asr.deepgram  # noqa: F401
    module = sys.modules["services.asr.deepgram"]

    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", FAKE_KEY)
    monkeypatch.setattr(module.aiohttp, "ClientSession", FakeSession)
    FakeSession.calls.clear()

    audio = tmp_path / "synthetic.wav"
    audio.write_bytes(b"RIFF synthetic bytes, not a recording")

    with caplog.at_level(logging.DEBUG):
        result = asyncio.run(module.deepgram_service.transcribe(str(audio)))

    assert result["text"] == SECRET_TRANSCRIPT
    assert len(FakeSession.calls) == 1
    assert FakeSession.calls[0]["params"]["mip_opt_out"] == "true"
    assert FakeSession.calls[0]["headers"]["Authorization"] == f"Token {FAKE_KEY}"

    logged = caplog.text
    assert "Transcription successful" in logged  # operational info is kept
    assert FAKE_KEY not in logged
    assert SECRET_TRANSCRIPT not in logged
    for word in ("Zubeida", "Marfatia", "Quillon"):
        assert word not in logged


@pytest.mark.parametrize("debug", [False, True])
def test_unhandled_error_never_exposes_exception_content(monkeypatch, caplog, debug):
    """Same guarantees with DEBUG off and on: nothing sensitive in response or logs."""
    from core.config import settings
    from database import get_db
    from fastapi.testclient import TestClient
    from main import app

    secret = "complainant Zubeida Marfatia password=hunter2 postgresql://user:pw@db/x"

    def broken_dependency():
        raise RuntimeError(secret)

    monkeypatch.setattr(settings, "DEBUG", debug)
    app.dependency_overrides[get_db] = broken_dependency
    try:
        # raise_server_exceptions=True: the test would fail if the error were
        # passed on to the ASGI server (which logs full tracebacks).
        with caplog.at_level(logging.DEBUG):
            response = TestClient(app, raise_server_exceptions=True).get(
                "/api/review/stats?note=query-secret-value"
            )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 500
    assert response.json() == {
        "success": False,
        "message": "An internal server error occurred.",
        "detail": None,
    }
    for leaked in ("Zubeida", "hunter2", "postgresql://", "Traceback", "RuntimeError", "File \""):
        assert leaked not in response.text, leaked

    # Application-side log output (the HTTP test client's own log line is not
    # part of the application and is excluded; the client logs as "httpx" or,
    # with newer Starlette, "httpx2")
    logged = "\n".join(
        f"{record.name} {record.getMessage()} {record.exc_text or ''}"
        for record in caplog.records if record.name not in ("httpx", "httpx2")
    )
    assert all(record.exc_info is None for record in caplog.records)
    for leaked in ("Zubeida", "Marfatia", "hunter2", "postgresql://", "user:pw", "query-secret-value", "Traceback"):
        assert leaked not in logged, leaked

    # Diagnostics are still useful: type, route and code location
    assert "Unhandled RuntimeError on GET /api/review/stats at " in logged
    assert "test_privacy.py" in logged and "in broken_dependency" in logged


def test_exception_handler_fallback_is_equally_safe(caplog):
    import asyncio
    import json
    from main import app, global_exception_handler
    from starlette.requests import Request

    request = Request({"type": "http", "method": "GET", "path": "/x", "query_string": b"q=query-secret", "headers": [], "app": app})
    with caplog.at_level(logging.DEBUG):
        response = asyncio.run(global_exception_handler(request, ValueError("hunter2 secret")))

    assert response.status_code == 500
    assert json.loads(response.body)["detail"] is None
    assert "hunter2" not in response.body.decode() and "hunter2" not in caplog.text
    assert "query-secret" not in caplog.text
    assert "Unhandled ValueError on GET /x" in caplog.text


# ---------------------------------------------------------------- request URLs

FIR_TEXT = "Edited FIR: Zubeida Marfatia reports loss near Quillon Bazaar"
NOTE_TEXT = "Officer note: verified with Marfatia by phone"


def test_fir_edit_accepts_content_and_notes_in_the_request_body(client, db, make_case, caplog):
    from models.models import FIRDraft

    case = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200

    with caplog.at_level(logging.DEBUG):
        response = client.put(
            f"/api/review/edit/{case.id}",
            json={"content": FIR_TEXT, "officer_notes": NOTE_TEXT},
        )

    assert response.status_code == 200
    assert response.json()["content"] == FIR_TEXT
    assert str(response.request.url).endswith(f"/api/review/edit/{case.id}")  # nothing in the URL
    db.expire_all()
    draft = db.query(FIRDraft).filter(FIRDraft.case_id == case.id).one()
    assert draft.content == FIR_TEXT
    assert NOTE_TEXT in draft.officer_notes

    for word in ("Zubeida", "Marfatia", "Quillon", "verified"):
        assert word not in caplog.text  # request bodies are not logged


def test_fir_edit_rejects_content_sent_in_the_url(client, db, make_case):
    from models.models import FIRDraft

    case = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    original = db.query(FIRDraft).filter(FIRDraft.case_id == case.id).one().content

    response = client.put(
        f"/api/review/edit/{case.id}",
        params={"content": FIR_TEXT, "officer_notes": NOTE_TEXT},
    )

    assert response.status_code == 422
    db.expire_all()
    assert db.query(FIRDraft).filter(FIRDraft.case_id == case.id).one().content == original


def test_fir_edit_body_is_validated(client, make_case):
    case = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    url = f"/api/review/edit/{case.id}"

    assert client.put(url, json={}).status_code == 422                       # content required
    assert client.put(url, json={"content": ""}).status_code == 422          # not empty
    assert client.put(url, json={"content": "x", "extra": 1}).status_code == 422
    assert client.put(url, json={"content": "Body only"}).status_code == 200


def test_fir_edit_still_refuses_approved_drafts(client, db, make_case):
    from models.models import CaseStatusEnum, FIRDraft

    case = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    # SQL: the models never approve a draft (models.APPROVAL_INVARIANT)
    from sqlalchemy import text
    db.execute(text("UPDATE fir_drafts SET status = 'APPROVED' WHERE case_id = :id"), {"id": case.id.hex})
    db.commit()

    assert client.put(f"/api/review/edit/{case.id}", json={"content": "x"}).status_code == 400


def test_no_endpoint_takes_sensitive_text_as_a_url_parameter(client):
    """FIR content, notes, transcripts and names must travel in bodies only."""
    sensitive = {
        "content", "officer_notes", "notes", "text", "transcript", "incident",
        "complainant_name", "complainant_address", "officer_name", "person_names",
        "author_label", "reason", "correction_reason",
    }
    schema = client.app.openapi()
    checked = 0
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            for parameter in operation.get("parameters", []):
                checked += 1
                assert parameter["name"] not in sensitive, f"{method.upper()} {path}: {parameter['name']} in {parameter['in']}"
    assert checked > 10  # the scan really covered the API

    edit = schema["paths"]["/api/review/edit/{case_id}"]["put"]
    assert [p["name"] for p in edit["parameters"]] == ["case_id"]
    assert "requestBody" in edit


def test_proxy_and_server_configuration_do_not_log_request_bodies():
    nginx = (REPO_DIR / "frontend" / "nginx.conf").read_text()
    assert "$request_body" not in nginx
    assert "log_format" not in nginx  # default format: request line only, no body

    # Uvicorn is started with its default access log (request line only)
    dockerfile = (BACKEND_DIR / "Dockerfile").read_text()
    assert "--log-config" not in dockerfile and "trace" not in dockerfile.lower()


def test_manual_script_never_prints_the_database_url():
    code = (BACKEND_DIR / "test_simple.py").read_text()
    for line in code.splitlines():
        if "print(" in line and "DATABASE_URL" in line:
            # only the scheme (text before the first ':') may be shown
            assert "settings.DATABASE_URL.split(':', 1)[0]" in line, line.strip()

    # The expression used keeps nothing but the database type
    url = "postgresql+psycopg2://casesync_user:S3cretPw@db.internal:5432/casesync"
    shown = url.split(':', 1)[0].split('+', 1)[0]
    assert shown == "postgresql"
    for secret in ("S3cretPw", "casesync_user", "db.internal"):
        assert secret not in shown


def test_entity_extraction_and_fir_generation_log_no_complaint_data(client, make_case, caplog):
    case = make_case(text=f"My name is Zubeida Marfatia. {SECRET_TRANSCRIPT} on 3 March 2026.")

    with caplog.at_level(logging.DEBUG):
        assert client.post(f"/api/ner/extract/{case.id}").status_code == 200
        assert client.post(f"/api/fir/generate/{case.id}").status_code == 200

    for word in ("Zubeida", "Marfatia", "Quillon", "wallet"):
        assert word not in caplog.text


def test_sql_logging_never_includes_bound_values():
    from database import engine

    assert engine.hide_parameters is True


def test_application_code_has_no_print_statements_or_key_logging():
    """Application modules log through `logging`; nothing prints raw data."""
    sources = [BACKEND_DIR / "main.py", BACKEND_DIR / "database.py"]
    for folder in ("core", "routes", "services", "models", "schemas"):
        sources += sorted((BACKEND_DIR / folder).glob("*.py"))

    for path in sources:
        code = path.read_text()
        assert not re.search(r"^\s*print\(", code, re.MULTILINE), path.name
        for line in code.splitlines():
            if "logger." in line:
                # the setting's *value* must never be passed to a logger
                assert "settings.DEEPGRAM_API_KEY" not in line, f"{path.name}: {line.strip()}"
                assert "api_key" not in line.lower().replace("deepgram_api_key is not configured", ""), f"{path.name}: {line.strip()}"
                assert "transcript_text" not in line, f"{path.name}: {line.strip()}"

    # The legacy manual scripts must not echo any part of the key either
    for script in ("test_simple.py", "test_deepgram.py"):
        code = (BACKEND_DIR / script).read_text()
        assert not re.search(r"print\(.*DEEPGRAM_API_KEY\[", code), script
