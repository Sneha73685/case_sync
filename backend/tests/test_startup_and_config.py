"""Startup without credentials, health endpoint, debug default."""

import json
import os
import subprocess
import sys

from conftest import BACKEND_DIR, REPO_DIR
from conftest import INTAKE_FORM


def test_app_imports_and_serves_health_without_deepgram_credentials(tmp_path):
    """Fresh interpreter, no DEEPGRAM_API_KEY, no .env: import + /health work."""
    from alembic import command
    from alembic.config import Config

    # Startup only verifies the schema revision; the database is built first,
    # explicitly, with the migrations (as a real installation is).
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 'startup.db'}")
    command.upgrade(cfg, "head")

    env = {
        k: v for k, v in os.environ.items()
        if k not in ("DEEPGRAM_API_KEY", "DEBUG")
    }
    env.update({
        "PYTHONPATH": str(BACKEND_DIR),
        "DATABASE_URL": f"sqlite:///{tmp_path / 'startup.db'}",
        "UPLOAD_DIR": str(tmp_path / "uploads"),
        "PDF_OUTPUT_DIR": str(tmp_path / "pdfs"),
        # Any outbound model/API request would fail instead of silently succeeding
        "HF_HUB_OFFLINE": "1",
        "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9",
    })
    script = """
import json, sys
import main
from fastapi.testclient import TestClient
from core.config import settings
from services.extraction.ner import pretrained_ner
with TestClient(main.app) as c:
    r = c.get('/health')
print(json.dumps({
    'status_code': r.status_code,
    'body': r.json(),
    'key_set': bool(settings.DEEPGRAM_API_KEY),
    'debug': settings.DEBUG,
    'ner_loaded': pretrained_ner.ner_pipeline is not None or pretrained_ner._model_load_attempted,
    'transformers_imported': 'transformers' in sys.modules,
}))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["status_code"] == 200
    assert out["body"]["status"] == "healthy"
    assert out["body"]["speech_service_configured"] is False
    assert out["key_set"] is False
    assert out["debug"] is False
    # Startup must not load the NER model (which would hit the network)
    assert out["ner_loaded"] is False
    assert out["transformers_imported"] is False


def test_health_endpoint_without_credentials(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert response.json()["speech_service_configured"] is False


def test_transcription_without_key_fails_with_clear_error():
    import asyncio
    import pytest
    from services.asr.deepgram import DeepgramNotConfiguredError, deepgram_service

    assert deepgram_service.is_configured() is False
    with pytest.raises(DeepgramNotConfiguredError, match="DEEPGRAM_API_KEY"):
        asyncio.run(deepgram_service.transcribe("synthetic.wav"))


def test_upload_without_key_returns_503_and_stores_nothing(client, caplog):
    import logging
    from core.config import settings

    before = set(os.listdir(settings.UPLOAD_DIR))
    with caplog.at_level(logging.DEBUG):
        response = client.post(
            "/api/upload/audio",
            data=INTAKE_FORM, files={"file": ("synthetic.wav", b"not real audio", "audio/wav")},
        )
    assert response.status_code == 503
    # Clear for the user, without internal configuration details ...
    assert response.json()["detail"] == (
        "Speech-to-text is not configured on the server, so audio cannot be transcribed."
    )
    assert "DEEPGRAM_API_KEY" not in response.text and "model" not in response.text
    # ... which stay in the server log for the operator (the default engine
    # is local; the test environment's model cache is empty)
    assert "the local speech-to-text model is not installed" in caplog.text
    assert set(os.listdir(settings.UPLOAD_DIR)) == before


def test_debug_disabled_by_default(monkeypatch):
    from core.config import Settings

    monkeypatch.delenv("DEBUG", raising=False)
    assert Settings(_env_file=None).DEBUG is False
    assert Settings.model_fields["DEBUG"].default is False


def test_debug_disabled_in_shipped_configuration():
    import yaml

    compose = yaml.safe_load((REPO_DIR / "docker-compose.yml").read_text())
    assert str(compose["services"]["backend"]["environment"]["DEBUG"]).lower() == "false"
    for template in (".env.example", ".env.sample"):
        lines = (BACKEND_DIR / template).read_text().splitlines()
        assert "DEBUG=false" in lines, template
