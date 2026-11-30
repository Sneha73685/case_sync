"""
Typed speech-to-text errors (services/asr/errors.py) and the Deepgram
adapter's explicit request timeout (services/asr/deepgram.py, formerly
services/whisper_service.py). Route-level tests select the Deepgram adapter
explicitly (ASR_ENGINE=deepgram, ENABLE_EXTERNAL_ASR=true): it is off by default.

The HTTP session is always a fake: no request leaves the test process, and
the API key is synthetic. Every provider body below deliberately contains
the key, a header and provider text, so that any leak would be visible.
"""

import ast
import asyncio
import importlib
import logging
import uuid
from pathlib import Path

import aiohttp
import pytest
from conftest import INTAKE_FORM

from core.config import Settings, settings
# The Deepgram adapter module (the optional external engine)
asr_module = importlib.import_module("services.asr.deepgram")
from asr_fakes import install_fake_asr
from services.asr.deepgram import (
    ASR_ERROR_CLASSES, ASR_ERROR_CODES, AsrAuthError, AsrEmptyError, AsrError, AsrNetworkError,
    AsrNotConfiguredError, AsrProviderError, AsrRateLimitedError, AsrTimeoutError,
    DeepgramNotConfiguredError, error_for_status, deepgram_service as whisper_service,
)

KEY = "dg-synthetic-secret-key-0123456789"
LEAKY_BODY = (
    f'{{"err_code":"INVALID_AUTH","err_msg":"Invalid credentials: Token {KEY}",'
    f'"request_id":"synthetic-request-id","Authorization":"Token {KEY}"}}'
)
FORBIDDEN = (KEY, "Authorization", "Token ", "INVALID_AUTH", "err_msg", "synthetic-request-id",
             "api.deepgram.com", "synthetic statement words")

GOOD_PAYLOAD = {
    "metadata": {"duration": 4.2, "detected_language": "en"},
    "results": {"channels": [{"alternatives": [
        {"transcript": "  synthetic statement words  ", "confidence": 0.93}]}]},
}


class FakeResponse:
    def __init__(self, status=200, payload=None, json_error=None):
        self.status = status
        self._payload = payload
        self._json_error = json_error
        self.body_read = False

    async def json(self):
        if self._json_error is not None:
            raise self._json_error
        return self._payload

    async def text(self):
        self.body_read = True
        return LEAKY_BODY

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class Recorder:
    """Builds the fake aiohttp.ClientSession and records how it was used."""

    def __init__(self, response=None, post_error=None):
        self.response = response or FakeResponse(payload=GOOD_PAYLOAD)
        self.post_error = post_error
        self.session_kwargs = None
        self.posts = []

    def session_class(self):
        recorder = self

        class FakeSession:
            def __init__(self, *args, **kwargs):
                recorder.session_kwargs = kwargs

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def post(self, url, headers=None, params=None, data=None):
                recorder.posts.append({"url": url, "headers": headers, "params": params})
                if recorder.post_error is not None:
                    raise recorder.post_error
                return recorder.response

        return FakeSession


@pytest.fixture()
def audio(tmp_path):
    path = tmp_path / "synthetic.wav"
    path.write_bytes(b"synthetic audio bytes")
    return path


@pytest.fixture()
def fake(monkeypatch):
    """
    Select and enable the Deepgram adapter with a synthetic key, and install a
    fake session; returns a function to set it up.
    """
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", KEY)
    monkeypatch.setattr(settings, "ASR_ENGINE", "deepgram")
    monkeypatch.setattr(settings, "ENABLE_EXTERNAL_ASR", True)

    def install(**kwargs):
        recorder = Recorder(**kwargs)
        monkeypatch.setattr(aiohttp, "ClientSession", recorder.session_class())
        return recorder

    return install


def _transcribe(audio_path, language=None):
    return asyncio.run(whisper_service.transcribe(str(audio_path), language=language))


def _assert_safe(error):
    """Nothing sensitive in anything a caller could print, log or return."""
    texts = [str(error), repr(error), " ".join(map(str, error.args)), repr(vars(error))]
    for text in texts:
        for fragment in FORBIDDEN:
            assert fragment not in text, (fragment, text)
    assert error.__cause__ is None
    assert error.__suppress_context__ or error.__context__ is None
    assert error.args == (type(error).message,)


# ============================================================ the error types

def test_there_is_one_class_per_code_and_nine_codes():
    assert ASR_ERROR_CODES == ("asr_not_configured", "asr_auth", "asr_rate_limited", "asr_provider",
                               "asr_timeout", "asr_network", "asr_empty",
                               "asr_model_unavailable", "asr_engine")
    assert len(set(ASR_ERROR_CODES)) == len(ASR_ERROR_CLASSES) == 9
    for cls in ASR_ERROR_CLASSES:
        assert issubclass(cls, AsrError)
        assert cls().code == cls.code
        assert str(cls()) == cls.message and cls.message.strip()


def test_retryable_flags():
    retryable = {cls.code for cls in ASR_ERROR_CLASSES if cls.retryable}
    assert retryable == {"asr_rate_limited", "asr_provider", "asr_timeout", "asr_network", "asr_engine"}


def test_the_old_not_configured_name_still_works():
    assert DeepgramNotConfiguredError is AsrNotConfiguredError
    assert issubclass(AsrNotConfiguredError, RuntimeError)


@pytest.mark.parametrize("cause", ["not an identifier", "x; rm -rf", f"Token {KEY}", 42, None])
def test_diagnostics_hold_only_a_type_name_and_an_integer_status(cause):
    error = AsrNetworkError(http_status="500", cause=cause)
    assert error.http_status is None and error.cause is None
    assert AsrNetworkError(http_status=503, cause="ClientOSError").cause == "ClientOSError"


# ============================================================ configuration

def test_missing_configuration_is_asr_not_configured_and_nothing_is_sent(monkeypatch, audio):
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "   ")
    recorder = Recorder()
    monkeypatch.setattr(aiohttp, "ClientSession", recorder.session_class())

    with pytest.raises(AsrNotConfiguredError) as raised:
        _transcribe(audio)

    assert raised.value.code == "asr_not_configured"
    assert "DEEPGRAM_API_KEY" in str(raised.value)  # the setting's name, never a value
    assert recorder.posts == [] and recorder.session_kwargs is None


# ============================================================ HTTP status mapping

@pytest.mark.parametrize("status, expected", [
    (401, AsrAuthError), (403, AsrAuthError),
    (429, AsrRateLimitedError),
    (500, AsrProviderError), (502, AsrProviderError), (503, AsrProviderError),
    (504, AsrProviderError), (599, AsrProviderError),
    (400, AsrProviderError), (404, AsrProviderError), (408, AsrProviderError),
    (413, AsrProviderError), (302, AsrProviderError), (201, AsrProviderError),
])
def test_http_statuses_map_to_typed_errors(fake, audio, status, expected):
    recorder = fake(response=FakeResponse(status=status, payload={"err_msg": LEAKY_BODY}))

    with pytest.raises(AsrError) as raised:
        _transcribe(audio)

    assert type(raised.value) is expected
    assert raised.value.http_status == status
    assert recorder.response.body_read is False  # the provider's body is never read
    _assert_safe(raised.value)


def test_error_for_status_is_the_same_mapping():
    assert [type(error_for_status(s)) for s in (401, 403, 429, 500, 418)] == [
        AsrAuthError, AsrAuthError, AsrRateLimitedError, AsrProviderError, AsrProviderError]


# ============================================================ timeouts and network

TIMEOUTS = [asyncio.TimeoutError(), TimeoutError("synthetic"), aiohttp.ServerTimeoutError(f"Token {KEY}")]
for _name in ("ConnectionTimeoutError", "SocketTimeoutError"):  # aiohttp 3.10+
    if hasattr(aiohttp, _name):
        TIMEOUTS.append(getattr(aiohttp, _name)(f"Token {KEY}"))


@pytest.mark.parametrize("error", TIMEOUTS, ids=lambda e: type(e).__name__)
def test_timeouts_are_asr_timeout_even_when_they_are_also_client_errors(fake, audio, error):
    fake(post_error=error)

    with pytest.raises(AsrTimeoutError) as raised:
        _transcribe(audio)

    assert raised.value.cause == type(error).__name__
    _assert_safe(raised.value)


def test_a_timeout_while_reading_the_answer_is_asr_timeout(fake, audio):
    fake(response=FakeResponse(json_error=asyncio.TimeoutError()))
    with pytest.raises(AsrTimeoutError):
        _transcribe(audio)


NETWORK = [
    aiohttp.ClientConnectionError(f"Cannot connect to host api.deepgram.com Token {KEY}"),
    aiohttp.ServerDisconnectedError(f"Token {KEY}"),
    aiohttp.ClientOSError(f"Token {KEY}"),
    aiohttp.ClientPayloadError(f"Token {KEY}"),
    aiohttp.ClientError(f"Token {KEY}"),
]


@pytest.mark.parametrize("error", NETWORK, ids=lambda e: type(e).__name__)
def test_connection_errors_are_asr_network(fake, audio, error):
    fake(post_error=error)

    with pytest.raises(AsrNetworkError) as raised:
        _transcribe(audio)

    assert raised.value.cause == type(error).__name__
    _assert_safe(raised.value)


def test_an_unrelated_failure_is_not_disguised_as_a_provider_error(fake, audio):
    """A programming error is not an ASR outcome: it propagates as it is."""
    fake(post_error=KeyError("synthetic"))
    with pytest.raises(KeyError):
        _transcribe(audio)


# ============================================================ response content

@pytest.mark.parametrize("payload", [
    {}, [], "text", None,
    {"results": {}},
    {"results": {"channels": []}},
    {"results": {"channels": ["not a dict"]}},
    {"results": {"channels": [{}]}},
    {"results": {"channels": [{"alternatives": []}]}},
    {"results": {"channels": [{"alternatives": ["not a dict"]}]}},
    {"results": {"channels": [{"alternatives": [{"transcript": 42}]}]}},
])
def test_malformed_answers_are_asr_provider(fake, audio, payload):
    fake(response=FakeResponse(payload=payload))
    with pytest.raises(AsrProviderError) as raised:
        _transcribe(audio)
    assert raised.value.http_status == 200
    _assert_safe(raised.value)


@pytest.mark.parametrize("json_error", [
    aiohttp.ContentTypeError(None, (), message=f"Token {KEY}"),
    ValueError(f"Expecting value Token {KEY}"),
], ids=["ContentTypeError", "ValueError"])
def test_an_answer_that_is_not_json_is_asr_provider(fake, audio, json_error):
    fake(response=FakeResponse(json_error=json_error))
    with pytest.raises(AsrProviderError) as raised:
        _transcribe(audio)
    assert raised.value.cause == type(json_error).__name__
    _assert_safe(raised.value)


@pytest.mark.parametrize("transcript", ["", "   \n\t ", None])
def test_a_well_formed_answer_without_words_is_asr_empty(fake, audio, transcript):
    alternative = {"confidence": 0.0} if transcript is None else {"transcript": transcript}
    fake(response=FakeResponse(payload={"metadata": {"duration": 3.0},
                                        "results": {"channels": [{"alternatives": [alternative]}]}}))
    with pytest.raises(AsrEmptyError) as raised:
        _transcribe(audio)
    assert raised.value.code == "asr_empty" and raised.value.retryable is False


# ============================================================ success is unchanged

def test_a_successful_transcription_keeps_its_format_and_metadata(fake, audio):
    """The service's result is unchanged, plus the sanitised timed utterances (C8)."""
    recorder = fake()

    result = _transcribe(audio)

    assert result == {
        "text": "synthetic statement words",
        "language": "en",
        "confidence": 0.93,
        "duration": 4.2,
        "word_count": 3,
        "is_real": True,
        "service": "deepgram",
        "reported_language": "en",
        "model": "nova-2",
        "requested_language": None,
        "request_options": recorder.posts[0]["params"],
        "utterances": [],  # this payload has none
    }
    assert result["request_options"]["mip_opt_out"] == "true"
    assert result["request_options"]["detect_language"] == "true"
    assert recorder.posts[0]["headers"]["Authorization"] == f"Token {KEY}"
    assert KEY not in str(result)


def test_non_numeric_metadata_does_not_turn_success_into_an_error(fake, audio):
    payload = {"metadata": {"duration": "n/a"},
               "results": {"channels": [{"alternatives": [{"transcript": "words", "confidence": None}]}]}}
    fake(response=FakeResponse(payload=payload))
    result = _transcribe(audio)
    assert (result["text"], result["duration"], result["confidence"]) == ("words", "n/a", None)


def test_local_file_problems_are_not_asr_errors(fake, tmp_path):
    with pytest.raises(FileNotFoundError):
        _transcribe(tmp_path / "missing.wav")
    other = tmp_path / "synthetic.txt"
    other.write_bytes(b"x")
    with pytest.raises(ValueError):
        _transcribe(other)


# ============================================================ timeout configuration

def test_the_session_gets_an_explicit_timeout_from_the_settings(fake, audio, monkeypatch):
    monkeypatch.setattr(settings, "DEEPGRAM_TIMEOUT_SECONDS", 12.5)
    monkeypatch.setattr(settings, "DEEPGRAM_CONNECT_TIMEOUT_SECONDS", 3.0)
    recorder = fake()

    _transcribe(audio)

    timeout = recorder.session_kwargs["timeout"]
    assert isinstance(timeout, aiohttp.ClientTimeout)
    assert (timeout.total, timeout.sock_connect) == (12.5, 3.0)


def test_default_timeouts_stay_below_the_upload_wait_of_the_browser_and_nginx():
    defaults = Settings.model_fields
    assert defaults["DEEPGRAM_TIMEOUT_SECONDS"].default == 240.0
    assert defaults["DEEPGRAM_CONNECT_TIMEOUT_SECONDS"].default == 15.0
    # frontend LONG_OPERATION_TIMEOUT and nginx proxy_read_timeout are 300 s
    assert defaults["DEEPGRAM_TIMEOUT_SECONDS"].default < 300


@pytest.mark.parametrize("name, value", [
    ("DEEPGRAM_TIMEOUT_SECONDS", 0), ("DEEPGRAM_TIMEOUT_SECONDS", -1),
    ("DEEPGRAM_TIMEOUT_SECONDS", 3601), ("DEEPGRAM_CONNECT_TIMEOUT_SECONDS", 0),
])
def test_invalid_timeouts_are_refused_by_the_settings(name, value, monkeypatch):
    monkeypatch.setenv(name, str(value))
    with pytest.raises(Exception, match=name):
        Settings(_env_file=None)


def test_timeouts_can_be_set_from_the_environment(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_TIMEOUT_SECONDS", "90")
    monkeypatch.setenv("DEEPGRAM_CONNECT_TIMEOUT_SECONDS", "5.5")
    configured = Settings(_env_file=None)
    assert (configured.DEEPGRAM_TIMEOUT_SECONDS, configured.DEEPGRAM_CONNECT_TIMEOUT_SECONDS) == (90.0, 5.5)


# ============================================================ callers keep their behaviour

@pytest.mark.parametrize("failure", [
    AsrTimeoutError(), AsrAuthError(http_status=401), AsrEmptyError(), AsrNetworkError(),
], ids=lambda e: e.code)
def test_upload_failures_are_recorded_as_their_code_with_a_fixed_message(
        client, fake, monkeypatch, caplog, failure):
    """
    Transcription runs in the background: the upload answers 202, and the
    typed error becomes the case's processing_error_code, shown with the
    pipeline's fixed message. Neither the provider-oriented error message
    nor any key reaches the answers or the log.
    """
    from services.pipeline import PROCESSING_ERROR_MESSAGES

    async def failing(path, language=None):
        raise failure

    monkeypatch.setattr(whisper_service, "transcribe", failing)
    with caplog.at_level(logging.DEBUG):
        response = client.post("/api/upload/audio",
                               data=INTAKE_FORM, files={"file": ("statement.wav", b"synthetic audio", "audio/wav")})

    assert response.status_code == 202
    case_id = response.json()["case_id"]
    status = client.get(f"/api/cases/{case_id}/processing").json()
    assert (status["processing_status"], status["processing_error_code"]) == ("failed", failure.code)
    assert status["processing_error_message"] == PROCESSING_ERROR_MESSAGES[failure.code]
    logs = "\n".join(record.getMessage() for record in caplog.records)
    assert f"failed: {failure.code}" in logs
    assert failure.message not in logs and KEY not in logs
    assert (Path(settings.UPLOAD_DIR) / f"{case_id}.wav").exists()  # kept for a retry
    client.delete(f"/api/review/case/{case_id}")


def test_a_real_timeout_through_the_upload_route_is_asr_timeout(client, fake, db, caplog):
    from models.models import Case, Transcript

    fake(post_error=asyncio.TimeoutError())

    with caplog.at_level(logging.DEBUG):
        response = client.post("/api/upload/audio",
                               data=INTAKE_FORM, files={"file": ("statement.wav", b"synthetic audio", "audio/wav")})

    assert response.status_code == 202
    db.expire_all()
    case = db.query(Case).filter(Case.id == uuid.UUID(response.json()["case_id"])).one()
    assert (case.processing_status, case.processing_error_code) == ("failed", "asr_timeout")
    assert db.query(Transcript).filter(Transcript.case_id == case.id).count() == 0
    logs = "\n".join(record.getMessage() for record in caplog.records)
    assert KEY not in logs
    client.delete(f"/api/review/case/{case.id}")


@pytest.mark.parametrize("enabled, key", [(True, ""), (False, KEY)],
                         ids=["enabled_without_key", "key_but_not_enabled"])
def test_upload_still_refuses_with_503_when_not_configured(client, monkeypatch, enabled, key):
    """Deepgram selected needs both ENABLE_EXTERNAL_ASR and a key; it never falls back."""
    monkeypatch.setattr(settings, "ASR_ENGINE", "deepgram")
    monkeypatch.setattr(settings, "ENABLE_EXTERNAL_ASR", enabled)
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", key)
    response = client.post("/api/upload/audio",
                           data=INTAKE_FORM, files={"file": ("statement.wav", b"synthetic audio", "audio/wav")})
    assert response.status_code == 503


# ============================================================ structure

def test_the_service_never_builds_anything_from_a_caught_exception_but_its_type():
    """Every `except ... as name` in the service uses the exception only through type(...)."""
    source = Path(asr_module.__file__).read_text()
    tree = ast.parse(source)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    uses = []
    for handler in [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler) and n.name]:
        for node in ast.walk(handler):
            if isinstance(node, ast.Name) and node.id == handler.name:
                parent = parents[node]
                uses.append(isinstance(parent, ast.Call) and getattr(parent.func, "id", None) == "type")
    assert uses and all(uses)
    assert "response.text()" not in source  # the provider's body is never read
