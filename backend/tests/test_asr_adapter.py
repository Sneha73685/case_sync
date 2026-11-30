"""
C8: the ASR adapter contract, the local Faster-Whisper adapter (with a fake
model), language forcing, timestamps, character offsets, the repetition and
no-speech guards, and the immutability of revision 1 and its segments.

No real model is loaded and nothing is downloaded: the local adapter is
given a fake WhisperModel, and the Deepgram adapter a fake HTTP session.
The real model runs only in tests/test_asr_real_model.py (--run-slow).
Every text and recording here is synthetic.
"""

import ast
import asyncio
import random
import threading
import time
import unicodedata
import uuid
from pathlib import Path

import aiohttp
import pytest
from sqlalchemy import text as sql
from sqlalchemy.exc import IntegrityError

from asr_fakes import FakeAsrAdapter, fake_transcription, install_fake_asr
from conftest import INTAKE_FORM, write_converted_wav
from core.config import settings
from database import SessionLocal
from models.models import (
    Case, ImmutableTranscriptSegmentError, LanguageEnum, Transcript, TranscriptDeletionPermit,
    TranscriptOrigin, TranscriptSegment,
)
from services import asr
from services.asr import asr_language_for
from services.asr.assembly import (
    FLAG_HIGH_COMPRESSION, FLAG_LOW_CONFIDENCE, FLAG_POSSIBLE_NO_SPEECH, FLAG_REPEATS_PREVIOUS,
    FLAG_REPETITION_TRIMMED, FLAG_TIMESTAMPS_ADJUSTED, REPETITION_KEEP, REPETITION_MIN_RUN,
    RawSegment, RawWord, assemble_transcription, trim_repetition_loops,
)
from services.asr.base import AsrSegment, AsrTranscription, AsrWord, validate_transcription
from services.asr.deepgram import DeepgramAdapter
from services.asr.errors import (
    AsrEmptyError, AsrEngineError, AsrModelUnavailableError, AsrNotConfiguredError,
)
from services.asr.local_whisper import DECODING, MODEL_REPO, MODEL_REVISION, FasterWhisperAdapter
from services.case_files import delete_case_and_files
from services.extraction import extraction_service
from services.pipeline import mark_queued, process_case, transcription_language
from services.transcript_versions import build_asr_metadata, new_original_transcript

BACKEND_DIR = Path(__file__).resolve().parents[1]
HINDI = "मेरा नाम सुनीता वर्मा है। मेरा फ़ोन शांति नगर में चोरी हो गया।"
SECRET = "synthetic-secret-statement-zq81"
# A Hugging Face cache snapshot directory: its name is the commit that is recorded
FAKE_SNAPSHOT = f"/fake/models--synthetic/snapshots/{MODEL_REVISION}"


def assemble(raw, duration=10.0, language="hi"):
    return assemble_transcription(raw, duration_seconds=duration, language=language,
                                  engine="test", model="test-model")


def words(*items):
    """RawWords from (text, start, end); a leading space is added to all but the first."""
    return [RawWord(text=(" " if i else "") + t, start=s, end=e, probability=0.9)
            for i, (t, s, e) in enumerate(items)]


def timed(tokens, start=0.0, step=0.3):
    return words(*[(t, start + i * step, start + (i + 1) * step) for i, t in enumerate(tokens)])


def assert_offsets_exact(result):
    for segment in result.segments:
        assert result.text[segment.char_start:segment.char_end] == segment.text
        for word in segment.words:
            assert result.text[word.char_start:word.char_end] == word.text


# ============================================================ fake model for the local adapter

class FakeWord:
    def __init__(self, word, start, end, probability=0.9):
        self.word, self.start, self.end, self.probability = word, start, end, probability


class FakeSegment:
    def __init__(self, text, start, end, words, avg_logprob=-0.2, no_speech_prob=0.01,
                 compression_ratio=1.3):
        self.text, self.start, self.end, self.words = text, start, end, words
        self.avg_logprob, self.no_speech_prob = avg_logprob, no_speech_prob
        self.compression_ratio = compression_ratio


class FakeInfo:
    language = "hi"
    duration_after_vad = 2.5


def fake_segments(text=HINDI, step=0.25):
    clock, segments = 0.0, []
    for sentence in [s + "।" for s in text.split("।") if s.strip()]:
        tokens = sentence.split()
        ws = []
        for token in tokens:
            ws.append(FakeWord(" " + token, clock, clock + step))
            clock += step
        segments.append(FakeSegment(" " + " ".join(tokens), ws[0].start, ws[-1].end, ws))
    return segments


class FakeWhisperModel:
    """Records how it was built and called; answers with ``segments``."""
    created = []

    def __init__(self, path, **options):
        self.path, self.options, self.calls = path, options, []
        self.segments = fake_segments()
        FakeWhisperModel.created.append(self)

    def transcribe(self, audio, **kwargs):
        self.calls.append((audio, kwargs))
        return iter(self.segments), FakeInfo()


@pytest.fixture()
def wav(tmp_path):
    """A valid 16 kHz mono PCM16 WAV of 5 s silence (the pipeline's conversion format)."""
    path = tmp_path / "case.16k.wav"
    write_converted_wav(path, frames=16000 * 5)
    return path


@pytest.fixture()
def local():
    FakeWhisperModel.created.clear()
    return FasterWhisperAdapter(model_factory=FakeWhisperModel, locate_model=lambda: FAKE_SNAPSHOT)


# ============================================================ the contract, for every adapter

class _FakeDeepgramResponse:
    status = 200

    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _deepgram_payload():
    utterances, clock = [], 0.0
    for sentence in ("My name is Asha Verma.", "It happened near Lakeview Market."):
        ws = []
        for token in sentence.split():
            ws.append({"word": token.strip(".").lower(), "punctuated_word": token,
                       "start": clock, "end": clock + 0.3, "confidence": 0.9})
            clock += 0.3
        utterances.append({"transcript": sentence, "start": ws[0]["start"], "end": ws[-1]["end"],
                           "words": ws, "id": "synthetic"})
    return {"metadata": {"duration": clock + 0.5, "detected_language": "en"},
            "results": {"channels": [{"alternatives": [{"transcript": " ".join(
                u["transcript"] for u in utterances), "confidence": 0.9}]}],
                "utterances": utterances}}


@pytest.fixture(params=["fake", "local", "deepgram"])
def adapter(request, monkeypatch, wav):
    if request.param == "fake":
        return FakeAsrAdapter(text=HINDI)
    if request.param == "local":
        return FasterWhisperAdapter(model_factory=FakeWhisperModel, locate_model=lambda: FAKE_SNAPSHOT)
    payload = _deepgram_payload()

    class Session:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def post(self, url, headers=None, params=None, data=None):
            return _FakeDeepgramResponse(payload)

    monkeypatch.setattr(settings, "ENABLE_EXTERNAL_ASR", True)
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(aiohttp, "ClientSession", Session)
    return DeepgramAdapter()


@pytest.mark.parametrize("language", ["hi", "en"])
def test_every_adapter_returns_a_valid_transcription_in_the_forced_language(adapter, wav, language):
    assert adapter.is_ready() is True
    adapter.ensure_ready()

    result = asyncio.run(adapter.transcribe(str(wav), language=language))

    assert isinstance(result, AsrTranscription)
    assert validate_transcription(result) is result
    assert result.language == language
    assert result.engine == adapter.engine and result.model
    assert result.segments and all(segment.words for segment in result.segments)
    assert_offsets_exact(result)
    assert 0 <= result.segments[0].start and result.segments[-1].end <= result.duration_seconds


def test_every_adapters_stored_metadata_holds_no_text(adapter, wav):
    result = asyncio.run(adapter.transcribe(str(wav), language="hi"))

    metadata = build_asr_metadata(result.provenance())

    assert metadata["engine"] == adapter.engine and metadata["segment_count"] == len(result.segments)
    for segment in result.segments:
        for word in segment.words:
            assert word.text not in str(metadata)


# ============================================================ language

@pytest.mark.parametrize("declared, forced", [("hi", "hi"), ("en", "en"), ("mixed", "hi")])
def test_declared_language_is_mapped_to_the_forced_language(declared, forced):
    assert asr_language_for(declared) == forced


@pytest.mark.parametrize("declared", ["", "auto", "HI", "hinglish", None, "en-IN"])
def test_anything_else_is_refused_never_guessed(declared):
    with pytest.raises(ValueError):
        asr_language_for(declared)


@pytest.mark.parametrize("declared, stored, expected", [
    ("hi", "en", ("hi", "declared")), ("en", "hi", ("en", "declared")),
    ("mixed", "en", ("hi", "declared")),
    # recorded before declarations existed: the case's own language
    (None, "hi", ("hi", "case_language")), (None, "en", ("en", "case_language")),
    (None, None, ("en", "case_language")),
])
def test_the_pipeline_language_comes_from_the_declaration(declared, stored, expected):
    assert transcription_language(declared, stored) == expected


@pytest.mark.parametrize("declared, forced, case_language", [
    ("hi", "hi", LanguageEnum.HINDI), ("en", "en", LanguageEnum.ENGLISH),
    ("mixed", "hi", LanguageEnum.HINDI),
])
def test_upload_forces_the_declared_language_end_to_end(client, db, monkeypatch, declared, forced,
                                                        case_language):
    fake = install_fake_asr(monkeypatch, text=HINDI)

    response = client.post("/api/upload/audio", data={**INTAKE_FORM, "declared_language": declared},
                           files={"file": ("statement.wav", b"synthetic audio", "audio/wav")})

    assert response.status_code == 202
    case_id = uuid.UUID(response.json()["case_id"])
    assert [language for _path, language in fake.calls] == [forced]
    db.expire_all()
    v1 = db.query(Transcript).filter(Transcript.case_id == case_id).one()
    assert v1.asr_metadata["requested_language"] == forced
    assert (v1.asr_metadata["declared_language"], v1.asr_metadata["language_source"]) == (
        declared, "declared")
    assert db.get(Case, case_id).language == case_language
    client.delete(f"/api/review/case/{case_id}")


def test_the_local_adapter_passes_the_forced_language_and_never_detects(local, wav):
    for language in ("hi", "en"):
        local.transcribe_sync(str(wav), language)
    calls = FakeWhisperModel.created[0].calls
    assert [kwargs["language"] for _audio, kwargs in calls] == ["hi", "en"]
    with pytest.raises(ValueError):
        local.transcribe_sync(str(wav), "mixed")  # the mapping happens before the adapter


# Mixed-language recordings: a product decision for this release (ADR-001;
# docs/architecture/local_asr_adapter.md, "Language"). declared_language
# "mixed" is transcribed in Hindi and the case gets the Hindi FIR template.
# This does not claim the recording is only Hindi.
HINGLISH = "Mera naam Asha Verma hai. Mera phone Lakeview Market mein chori ho gaya."
HINDI_TEMPLATE_TITLE = "प्रथम सूचना रिपोर्ट"
ENGLISH_TEMPLATE_TITLE = "FIRST INFORMATION REPORT"


@pytest.mark.parametrize("declared, case_language, title", [
    ("mixed", "hi", HINDI_TEMPLATE_TITLE),
    ("hi", "hi", HINDI_TEMPLATE_TITLE),
    ("en", "en", ENGLISH_TEMPLATE_TITLE),
])
def test_a_mixed_language_case_gets_the_hindi_fir_template(client, new_queued_case, monkeypatch,
                                                         declared, case_language, title):
    # Latin-script Hinglish text: the template follows the declaration, not the script
    install_fake_asr(monkeypatch, text=HINGLISH)
    case_id = new_queued_case(declared_language=declared)
    assert asyncio.run(process_case(case_id)) == "ready"

    response = client.post(f"/api/fir/generate/{case_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["language"] == case_language
    assert title in body["fir_content"]
    other = ENGLISH_TEMPLATE_TITLE if title == HINDI_TEMPLATE_TITLE else HINDI_TEMPLATE_TITLE
    assert other not in body["fir_content"]


# ============================================================ the local adapter

def test_decoding_settings_are_the_adr_settings(local, wav):
    local.transcribe_sync(str(wav), "hi")

    (_audio, kwargs), = FakeWhisperModel.created[0].calls
    assert kwargs["condition_on_previous_text"] is False
    assert kwargs["vad_filter"] is True
    assert kwargs["word_timestamps"] is True
    assert (kwargs["task"], kwargs["beam_size"]) == ("transcribe", 5)
    assert kwargs["no_speech_threshold"] == 0.6 and kwargs["log_prob_threshold"] == -1.0
    assert kwargs["compression_ratio_threshold"] == 2.4
    assert kwargs == {"language": "hi", **DECODING}
    model = FakeWhisperModel.created[0]
    assert model.options == {"device": "cpu", "compute_type": "int8", "cpu_threads": 4, "num_workers": 1}


def test_model_name_revision_and_settings_are_recorded(local, wav):
    result = local.transcribe_sync(str(wav), "hi")
    metadata = build_asr_metadata(result.provenance())

    assert metadata["engine"] == "faster-whisper"
    assert metadata["model"] == "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
    assert metadata["model_revision"] == "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
    decoding = metadata["decoding"]
    assert decoding["condition_on_previous_text"] is False and decoding["vad_filter"] is True
    assert decoding["word_timestamps"] is True and decoding["beam_size"] == 5
    assert (decoding["device"], decoding["compute_type"]) == ("cpu", "int8")
    assert decoding["temperature"] == [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
    assert metadata["guards"]["duration_after_vad_seconds"] == 2.5
    assert metadata["reported_language"] == "hi"


def test_the_wav_is_read_directly_never_by_faster_whispers_decoder(local, wav):
    """ADR-001: faster-whisper 1.2.1's decode_audio crashes with PyAV >= 15 (metadata_errors)."""
    import numpy as np

    local.transcribe_sync(str(wav), "hi")

    (audio, _kwargs), = FakeWhisperModel.created[0].calls
    assert isinstance(audio, np.ndarray) and audio.dtype == np.float32
    assert audio.shape == (16000 * 5,) and float(np.abs(audio).max()) < 1.0
    source = (BACKEND_DIR / "services" / "asr" / "local_whisper.py").read_text()
    names = {node.id for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Name)}
    attributes = {node.attr for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Attribute)}
    assert "decode_audio" not in names | attributes


@pytest.mark.parametrize("rate, channels, width", [(44100, 1, 2), (16000, 2, 2), (16000, 1, 1)])
def test_any_other_wav_format_is_an_engine_error(local, tmp_path, rate, channels, width):
    import wave
    path = tmp_path / "other.wav"
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(width)
        writer.setframerate(rate)
        writer.writeframes(b"\x00" * width * channels * rate)

    with pytest.raises(AsrEngineError):
        local.transcribe_sync(str(path), "hi")
    assert FakeWhisperModel.created == []  # nothing was loaded for it


def test_a_missing_recording_is_a_file_not_found(local, tmp_path):
    with pytest.raises(FileNotFoundError):
        local.transcribe_sync(str(tmp_path / "missing.wav"), "hi")


def test_the_model_is_loaded_lazily_once_and_reused(local, wav):
    assert local.is_ready() is True
    assert FakeWhisperModel.created == [] and local.load_count == 0  # readiness loads nothing

    first = local.transcribe_sync(str(wav), "hi")
    second = asyncio.run(local.transcribe(str(wav), language="hi"))

    assert local.load_count == 1 and len(FakeWhisperModel.created) == 1
    assert len(FakeWhisperModel.created[0].calls) == 2
    assert FakeWhisperModel.created[0].path == FAKE_SNAPSHOT
    assert first.text == second.text  # same input, same output


def test_concurrent_first_use_loads_one_model(wav):
    class SlowModel(FakeWhisperModel):
        def __init__(self, path, **options):
            time.sleep(0.2)
            super().__init__(path, **options)

    FakeWhisperModel.created.clear()
    adapter = FasterWhisperAdapter(model_factory=SlowModel, locate_model=lambda: FAKE_SNAPSHOT)
    threads = [threading.Thread(target=adapter.get_model) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert adapter.load_count == 1 and len(FakeWhisperModel.created) == 1


def test_an_uncached_model_is_unavailable_and_nothing_is_downloaded(tmp_path, monkeypatch):
    """The real offline cache lookup (or a missing faster-whisper package): never a download."""
    def no_network(*args, **kwargs):
        raise AssertionError("network access attempted")

    import socket
    monkeypatch.setattr(socket.socket, "connect", no_network)
    adapter = FasterWhisperAdapter(cache_dir=str(tmp_path / "empty-cache"))

    assert adapter.is_ready() is False
    with pytest.raises(AsrModelUnavailableError) as raised:
        adapter.ensure_ready()
    assert raised.value.code == "asr_model_unavailable" and raised.value.retryable is False
    with pytest.raises(AsrModelUnavailableError):
        adapter.get_model()
    assert adapter.load_count == 0


def test_an_engine_failure_is_a_typed_error_without_its_message(local, wav, caplog):
    class Broken(FakeWhisperModel):
        def transcribe(self, audio, **kwargs):
            raise RuntimeError(f"engine exploded near {SECRET}")

    adapter = FasterWhisperAdapter(model_factory=Broken, locate_model=lambda: FAKE_SNAPSHOT)
    with pytest.raises(AsrEngineError) as raised:
        adapter.transcribe_sync(str(wav), "hi")

    assert raised.value.cause == "RuntimeError" and raised.value.__cause__ is None
    assert SECRET not in str(raised.value) and SECRET not in caplog.text


def test_the_local_adapter_never_logs_transcript_text(local, wav, caplog):
    import logging
    with caplog.at_level(logging.DEBUG):
        result = local.transcribe_sync(str(wav), "hi")
    assert "Local transcription finished" in caplog.text
    for segment in result.segments:
        assert segment.text not in caplog.text


def test_local_adapter_handlers_use_exceptions_only_through_their_type():
    """As for the Deepgram adapter: no message of a caught exception is ever kept."""
    source = (BACKEND_DIR / "services" / "asr" / "local_whisper.py").read_text()
    tree = ast.parse(source)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    uses = []
    for handler in [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler) and n.name]:
        for node in ast.walk(handler):
            if isinstance(node, ast.Name) and node.id == handler.name:
                parent = parents[node]
                uses.append(isinstance(parent, ast.Call) and getattr(parent.func, "id", None) == "type")
    assert uses and all(uses)


# ============================================================ model revision provenance

OTHER_COMMIT = "1" * 40


def _offline_only(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("network access attempted")

    import socket
    monkeypatch.setattr(socket.socket, "connect", no_network)


def _synthetic_hf_cache(root, commit=MODEL_REVISION, ref="main"):
    """The layout of a Hugging Face cache holding the model at ``commit`` (no weights)."""
    repo = root / ("models--" + MODEL_REPO.replace("/", "--"))
    snapshot = repo / "snapshots" / commit
    snapshot.mkdir(parents=True)
    (snapshot / "config.json").write_text("{}")
    if ref is not None:
        (repo / "refs").mkdir()
        (repo / "refs" / ref).write_text(commit)
    return root


def test_the_recorded_revision_is_the_commit_of_the_snapshot_used(local, wav):
    result = local.transcribe_sync(str(wav), "hi")

    assert local.resolved_revision == MODEL_REVISION == result.model_revision
    assert build_asr_metadata(result.provenance())["model_revision"] == MODEL_REVISION


def test_a_configured_branch_is_recorded_as_the_resolved_commit_never_as_the_branch(wav):
    FakeWhisperModel.created.clear()
    adapter = FasterWhisperAdapter(
        model_revision="main", model_factory=FakeWhisperModel,
        locate_model=lambda: f"/fake/models--synthetic/snapshots/{OTHER_COMMIT}")

    adapter.ensure_ready()
    result = adapter.transcribe_sync(str(wav), "hi")

    metadata = build_asr_metadata(result.provenance())
    assert metadata["model_revision"] == OTHER_COMMIT
    assert "main" not in str(metadata["model_revision"])


@pytest.mark.parametrize("revision", ["main", "v1.0", MODEL_REVISION])
@pytest.mark.parametrize("location", [
    "/fake/model/dir",                                   # not a cache snapshot
    "/fake/models--synthetic/snapshots/main",            # a branch name, not a commit
    f"/fake/models--synthetic/snapshots/{MODEL_REVISION[:12]}",  # a short commit
    f"/fake/models--synthetic/snapshots/{MODEL_REVISION.upper()}",
    f"/fake/models--synthetic/elsewhere/{MODEL_REVISION}",  # a commit name outside snapshots/
])
def test_an_unresolvable_revision_is_model_unavailable_and_nothing_is_loaded(wav, revision, location):
    FakeWhisperModel.created.clear()
    adapter = FasterWhisperAdapter(model_revision=revision, model_factory=FakeWhisperModel,
                                   locate_model=lambda: location)

    assert adapter.is_ready() is False
    with pytest.raises(AsrModelUnavailableError) as raised:
        adapter.ensure_ready()
    assert raised.value.cause == "UnresolvedModelRevision" and raised.value.retryable is False
    with pytest.raises(AsrModelUnavailableError):
        adapter.transcribe_sync(str(wav), "hi")
    assert adapter.load_count == 0 and FakeWhisperModel.created == []
    assert adapter.resolved_revision is None


def test_a_snapshot_other_than_the_configured_commit_is_model_unavailable(wav):
    FakeWhisperModel.created.clear()
    adapter = FasterWhisperAdapter(
        model_revision=MODEL_REVISION, model_factory=FakeWhisperModel,
        locate_model=lambda: f"/fake/models--synthetic/snapshots/{OTHER_COMMIT}")

    assert adapter.is_ready() is False
    with pytest.raises(AsrModelUnavailableError) as raised:
        adapter.ensure_ready()
    assert raised.value.cause == "ModelRevisionMismatch"
    with pytest.raises(AsrModelUnavailableError):
        adapter.transcribe_sync(str(wav), "hi")
    assert adapter.load_count == 0 and FakeWhisperModel.created == []


@pytest.mark.parametrize("configured", ["main", MODEL_REVISION])
def test_the_offline_cache_lookup_resolves_the_cached_commit(tmp_path, wav, monkeypatch, configured):
    """The real huggingface_hub lookup (local_files_only) on a synthetic cache: no download."""
    _offline_only(monkeypatch)
    cache = _synthetic_hf_cache(tmp_path / "hf-cache")
    FakeWhisperModel.created.clear()
    adapter = FasterWhisperAdapter(model_revision=configured, cache_dir=str(cache),
                                   model_factory=FakeWhisperModel)

    assert adapter.is_ready() is True
    assert adapter.load_count == 0  # readiness never loads the model
    result = adapter.transcribe_sync(str(wav), "hi")

    assert FakeWhisperModel.created[0].path.endswith(f"snapshots/{MODEL_REVISION}")
    assert result.model_revision == MODEL_REVISION
    assert build_asr_metadata(result.provenance())["model_revision"] == MODEL_REVISION


def test_a_branch_missing_from_the_offline_cache_is_unavailable(tmp_path, monkeypatch):
    _offline_only(monkeypatch)
    cache = _synthetic_hf_cache(tmp_path / "hf-cache", ref=None)  # snapshot, but no refs/main
    adapter = FasterWhisperAdapter(model_revision="main", cache_dir=str(cache),
                                   model_factory=FakeWhisperModel)

    assert adapter.is_ready() is False
    with pytest.raises(AsrModelUnavailableError):
        adapter.ensure_ready()
    assert adapter.load_count == 0


# ============================================================ the Deepgram adapter: edge cases

DEEPGRAM_TEXT = "My name is Asha Verma. It happened near Lakeview Market."


def deepgram_adapter(monkeypatch, payload, requests):
    """The real DeepgramAdapter over a fake HTTP session; ``requests`` receives each request's params."""
    class Session:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def post(self, url, headers=None, params=None, data=None):
            requests.append(dict(params))
            return _FakeDeepgramResponse(payload)

    monkeypatch.setattr(settings, "ENABLE_EXTERNAL_ASR", True)
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(aiohttp, "ClientSession", Session)
    return DeepgramAdapter()


def _payload_without_utterances(duration=7.5, utterances="absent"):
    results = {"channels": [{"alternatives": [{"transcript": DEEPGRAM_TEXT, "confidence": 0.9}]}]}
    if utterances != "absent":
        results["utterances"] = utterances
    metadata = {"detected_language": "en"}
    if duration != "absent":
        metadata["duration"] = duration
    return {"metadata": metadata, "results": results}


@pytest.mark.parametrize("utterances", [
    "absent", None, [], "not-a-list",
    # every utterance unusable: dropped, as if there were none
    [{"transcript": 5, "start": 0.0, "end": 1.0}, {"transcript": "x", "start": "0", "end": 1.0},
     "not-a-dict"],
])
def test_without_utterances_the_whole_transcript_is_one_segment_without_words(monkeypatch, wav,
                                                                              utterances):
    requests = []
    adapter = deepgram_adapter(monkeypatch, _payload_without_utterances(utterances=utterances),
                               requests)

    result = asyncio.run(adapter.transcribe(str(wav), language="en"))

    assert validate_transcription(result) is result
    assert result.text == DEEPGRAM_TEXT and result.duration_seconds == 7.5
    assert len(result.segments) == 1
    segment = result.segments[0]
    assert (segment.text, segment.start, segment.end) == (DEEPGRAM_TEXT, 0.0, 7.5)
    assert (segment.char_start, segment.char_end, segment.words) == (0, len(DEEPGRAM_TEXT), ())
    assert result.word_count == len(DEEPGRAM_TEXT.split())  # counted from the text
    assert (result.engine, result.model, result.model_revision) == ("deepgram", "nova-2", None)
    assert result.request_options == requests[0]
    assert len(requests) == 1


@pytest.mark.parametrize("duration", [
    0, 0.0, -3.0, None, "absent", "7.5", True, float("nan"), float("inf"), float("-inf"),
])
def test_an_invalid_duration_without_utterances_falls_back_to_a_minimal_duration(monkeypatch, wav,
                                                                                 duration):
    adapter = deepgram_adapter(monkeypatch, _payload_without_utterances(duration=duration), [])

    result = asyncio.run(adapter.transcribe(str(wav), language="en"))

    assert validate_transcription(result) is result
    assert result.duration_seconds == 0.001
    assert [(s.text, s.start, s.end) for s in result.segments] == [(DEEPGRAM_TEXT, 0.0, 0.0)]


@pytest.mark.parametrize("duration", [
    0, -3.0, None, "absent", "7.5", True, float("nan"), float("inf"), float("-inf"),
])
def test_an_invalid_duration_is_taken_from_the_utterances(monkeypatch, wav, duration):
    payload = _deepgram_payload()
    last_end = payload["results"]["utterances"][-1]["end"]
    if duration == "absent":
        del payload["metadata"]["duration"]
    else:
        payload["metadata"]["duration"] = duration
    adapter = deepgram_adapter(monkeypatch, payload, [])

    result = asyncio.run(adapter.transcribe(str(wav), language="en"))

    assert validate_transcription(result) is result
    assert result.duration_seconds == last_end
    assert len(result.segments) == 2 and result.segments[-1].end == last_end


def test_a_valid_duration_is_kept(monkeypatch, wav):
    payload = _deepgram_payload()
    adapter = deepgram_adapter(monkeypatch, payload, [])

    result = asyncio.run(adapter.transcribe(str(wav), language="en"))

    assert result.duration_seconds == payload["metadata"]["duration"]


@pytest.mark.parametrize("declared, request_language", [
    ("mixed", "hi"), ("hi", "hi"), ("en", "en-IN"),
])
def test_the_declared_language_reaches_the_deepgram_request(monkeypatch, wav, declared,
                                                            request_language):
    """mixed -> hi (ADR-001): Deepgram is asked for Hindi, never to detect the language."""
    requests = []
    adapter = deepgram_adapter(monkeypatch, _deepgram_payload(), requests)

    result = asyncio.run(adapter.transcribe(str(wav), language=asr_language_for(declared)))

    assert len(requests) == 1
    assert requests[0]["language"] == request_language
    assert "detect_language" not in requests[0]
    assert result.language == asr_language_for(declared)
    assert result.request_options["language"] == request_language


def test_mixed_through_the_pipeline_sends_hindi_to_deepgram(new_queued_case, monkeypatch):
    requests = []
    deepgram_adapter(monkeypatch, _deepgram_payload(), requests)
    monkeypatch.setattr(settings, "ASR_ENGINE", "deepgram")
    case_id = new_queued_case(declared_language="mixed")

    assert asyncio.run(process_case(case_id)) == "ready"

    assert [r["language"] for r in requests] == ["hi"]
    with SessionLocal() as session:
        v1 = session.query(Transcript).filter(Transcript.case_id == case_id).one()
        assert v1.asr_metadata["engine"] == "deepgram"
        assert v1.asr_metadata["requested_language"] == "hi"
        assert v1.asr_metadata["declared_language"] == "mixed"
        assert session.get(Case, case_id).language == LanguageEnum.HINDI


# ============================================================ adapter selection

def test_the_default_adapter_is_deepgram_disabled_and_reused():
    """ADR-001: Deepgram is the default engine, opt-in (off until enabled)."""
    first = asr.get_asr_adapter()
    assert isinstance(first, DeepgramAdapter) and first.engine == "deepgram"
    assert asr.get_asr_adapter() is first
    assert first.is_ready() is False  # ENABLE_EXTERNAL_ASR is false by default


def test_the_deferred_local_engine_is_used_only_when_selected_explicitly(monkeypatch):
    monkeypatch.setattr(settings, "ASR_ENGINE", "faster_whisper")
    adapter = asr.get_asr_adapter()
    assert isinstance(adapter, FasterWhisperAdapter) and adapter.engine == "faster-whisper"
    assert adapter.cache_dir == settings.ASR_MODEL_CACHE_DIR  # the tests' empty cache
    assert adapter.is_ready() is False  # no model in the test environment


@pytest.mark.parametrize("enabled", [False, True])
def test_deepgram_never_falls_back_to_the_local_engine(monkeypatch, enabled):
    monkeypatch.setattr(settings, "ENABLE_EXTERNAL_ASR", enabled)
    assert isinstance(asr.get_asr_adapter(), DeepgramAdapter)


@pytest.mark.parametrize("enabled, key, ready", [
    (False, "", False), (False, "dg-synthetic-key-not-real", False), (True, "", False),
    (True, "dg-synthetic-key-not-real", True),
])
def test_deepgram_is_off_unless_enabled_and_configured(monkeypatch, enabled, key, ready):
    monkeypatch.setattr(settings, "ASR_ENGINE", "deepgram")
    monkeypatch.setattr(settings, "ENABLE_EXTERNAL_ASR", enabled)
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", key)

    adapter = asr.get_asr_adapter()

    assert isinstance(adapter, DeepgramAdapter)
    assert adapter.is_ready() is ready
    if not ready:
        with pytest.raises(AsrNotConfiguredError):
            adapter.ensure_ready()
        with pytest.raises(AsrNotConfiguredError):
            asyncio.run(adapter.transcribe("never-read.wav", language="hi"))


def test_deepgram_is_the_default_engine_and_external_asr_is_off_by_default():
    from core.config import Settings
    fields = Settings.model_fields
    assert fields["ASR_ENGINE"].default == "deepgram"
    assert fields["ENABLE_EXTERNAL_ASR"].default is False
    assert fields["DEEPGRAM_API_KEY"].default == ""


def test_health_reports_deepgram_not_configured(client):
    body = client.get("/health").json()
    assert (body["speech_service"], body["speech_service_configured"]) == ("deepgram", False)


def test_upload_is_refused_while_external_asr_is_disabled(client):
    response = client.post("/api/upload/audio", data=INTAKE_FORM,
                           files={"file": ("statement.wav", b"synthetic audio", "audio/wav")})
    assert response.status_code == 503


class _CountingSession:
    """Stands in for aiohttp.ClientSession: counts every attempt to open one."""
    opened = 0

    def __init__(self, *args, **kwargs):
        type(self).opened += 1
        raise AssertionError("A Deepgram request was attempted")


def test_an_api_key_alone_does_not_enable_deepgram(client, monkeypatch):
    """A key without ENABLE_EXTERNAL_ASR=true: health says not configured, the
    upload is refused with 503 storing nothing, and no request is ever made."""
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(_CountingSession, "opened", 0)
    monkeypatch.setattr(aiohttp, "ClientSession", _CountingSession)
    before = set(Path(settings.UPLOAD_DIR).iterdir())

    assert client.get("/health").json()["speech_service_configured"] is False
    response = client.post("/api/upload/audio", data=INTAKE_FORM,
                           files={"file": ("statement.wav", b"synthetic audio", "audio/wav")})

    assert response.status_code == 503
    assert "dg-synthetic-key-not-real" not in response.text
    assert set(Path(settings.UPLOAD_DIR).iterdir()) == before
    with pytest.raises(AsrNotConfiguredError):
        asyncio.run(asr.get_asr_adapter().transcribe("never-read.wav", language="hi"))
    assert _CountingSession.opened == 0


def test_disabling_external_asr_stops_a_queued_case_without_any_request(new_queued_case, monkeypatch):
    """A case queued while Deepgram was enabled, processed after it was
    disabled: it fails with asr_not_configured and nothing is sent."""
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(_CountingSession, "opened", 0)
    monkeypatch.setattr(aiohttp, "ClientSession", _CountingSession)
    case_id = new_queued_case(declared_language="hi")

    assert asyncio.run(process_case(case_id)) == "failed"

    assert _CountingSession.opened == 0
    with SessionLocal() as session:
        assert session.get(Case, case_id).processing_error_code == "asr_not_configured"
        assert session.query(Transcript).filter(Transcript.case_id == case_id).count() == 0


def test_enabled_deepgram_with_a_key_transcribes_with_mip_opt_out_and_nova_2(new_queued_case, monkeypatch):
    requests = []
    deepgram_adapter(monkeypatch, _deepgram_payload(), requests)  # enables it, with a synthetic key
    case_id = new_queued_case(declared_language="en")

    assert asyncio.run(process_case(case_id)) == "ready"

    assert len(requests) == 1
    assert requests[0]["mip_opt_out"] == "true" and requests[0]["model"] == "nova-2"
    with SessionLocal() as session:
        v1 = session.query(Transcript).filter(Transcript.case_id == case_id).one()
        assert (v1.asr_metadata["engine"], v1.asr_metadata["model"]) == ("deepgram", "nova-2")
        assert v1.asr_metadata["request_options"]["mip_opt_out"] == "true"


# ============================================================ timestamps

def test_timestamps_are_clamped_into_the_audio_and_never_go_back():
    raw = [
        RawSegment(" a b c", -0.5, 2.0, words(("a", -0.5, 0.4), ("b", 0.3, 0.2), ("c", 0.1, 0.9))),
        RawSegment(" d e", 0.5, 12.0, words(("d", 1.0, 1.5), ("e", 9.5, 12.0))),
    ]

    result = assemble(raw, duration=10.0)

    all_words = [w for s in result.segments for w in s.words]
    assert [w.text for w in all_words] == ["a", "b", "c", "d", "e"]
    starts = [w.start for w in all_words]
    assert starts == sorted(starts)
    assert all(0.0 <= w.start <= w.end <= 10.0 for w in all_words)
    segment_starts = [s.start for s in result.segments]
    assert segment_starts == sorted(segment_starts)
    assert all(0.0 <= s.start <= s.end <= 10.0 for s in result.segments)
    for segment in result.segments:
        assert all(segment.start <= w.start and w.end <= segment.end for w in segment.words)
    assert all(FLAG_TIMESTAMPS_ADJUSTED in s.flags for s in result.segments)
    assert result.guards["timestamps_adjusted"] >= 4


def test_well_formed_timestamps_are_kept_exactly():
    raw = [RawSegment(" a b", 1.0, 2.0, words(("a", 1.0, 1.4), ("b", 1.5, 2.0))),
           RawSegment(" c", 2.5, 3.0, words(("c", 2.5, 3.0)))]

    result = assemble(raw, duration=3.0)

    assert [(w.start, w.end) for s in result.segments for w in s.words] == [
        (1.0, 1.4), (1.5, 2.0), (2.5, 3.0)]
    assert [(s.start, s.end) for s in result.segments] == [(1.0, 2.0), (2.5, 3.0)]
    assert result.guards["timestamps_adjusted"] == 0 and not any(s.flags for s in result.segments)


def test_a_segment_ending_at_the_audio_end_is_inside_the_duration():
    raw = [RawSegment(" end", 4.0, 5.0, words(("end", 4.0, 5.0)))]
    result = assemble(raw, duration=5.0)
    assert result.segments[-1].end == result.duration_seconds == 5.0


@pytest.mark.parametrize("broken", ["word_after_end", "word_before_segment", "starts_go_back",
                                    "negative", "bad_offset", "gap_in_text"])
def test_validation_rejects_any_violation(broken):
    good = assemble([RawSegment(" a b", 0.0, 1.0, words(("a", 0.0, 0.5), ("b", 0.5, 1.0))),
                     RawSegment(" c", 1.0, 2.0, words(("c", 1.0, 2.0)))], duration=2.0)
    s0, s1 = good.segments
    a, b = s0.words
    if broken == "word_after_end":
        s1 = AsrSegment(1, "c", 1.0, 2.0, 4, 5, (AsrWord("c", 1.0, 2.5, 4, 5),))
    elif broken == "word_before_segment":
        s1 = AsrSegment(1, "c", 1.0, 2.0, 4, 5, (AsrWord("c", 0.9, 2.0, 4, 5),))
    elif broken == "starts_go_back":
        s0 = AsrSegment(0, "a b", 0.0, 1.0, 0, 3, (b, a))
    elif broken == "negative":
        s0 = AsrSegment(0, "a b", -0.1, 1.0, 0, 3, (a, b))
    elif broken == "bad_offset":
        s0 = AsrSegment(0, "a b", 0.0, 1.0, 0, 3, (AsrWord("a", 0.0, 0.5, 1, 2), b))
    else:
        s1 = AsrSegment(1, "c", 1.0, 2.0, 5, 6, s1.words)
    bad = AsrTranscription(text=good.text, language="hi", duration_seconds=2.0, segments=(s0, s1),
                           engine="test", model="test-model")
    with pytest.raises(AsrEngineError):
        validate_transcription(bad)


# ============================================================ character offsets

def test_devanagari_offsets_slice_exactly():
    tokens = HINDI.split()
    result = assemble([RawSegment(" " + HINDI, 0.0, 10.0, timed(tokens))])

    assert result.text == HINDI
    assert [w.text for w in result.segments[0].words] == tokens
    assert_offsets_exact(result)


def test_text_is_nfc_normalised_and_offsets_follow_it():
    # न + nukta composes to ऩ (U+0929) under NFC. (Most nukta letters, such
    # as फ़, are composition exclusions: NFC keeps them decomposed.)
    decomposed = "\u0928\u093c\u093e"
    assert unicodedata.normalize("NFC", decomposed) == "\u0929\u093e" != decomposed
    result = assemble([RawSegment(" मेरा " + decomposed, 0, 1, timed(["मेरा", decomposed]))])

    assert unicodedata.is_normalized("NFC", result.text)
    assert result.text == unicodedata.normalize("NFC", "मेरा " + decomposed)
    assert_offsets_exact(result)


def test_the_engines_own_spacing_is_kept():
    """A word without a leading space continues the previous one (e.g. "don" + "'t")."""
    raw = [RawSegment(" I don't know.", 0, 2, [
        RawWord(" I", 0.0, 0.2), RawWord(" don", 0.2, 0.5), RawWord("'t", 0.5, 0.6),
        RawWord(" know.", 0.6, 1.0), RawWord("   ", 1.0, 1.0)])]

    result = assemble(raw, language="en")

    assert result.text == "I don't know."
    assert [w.text for w in result.segments[0].words] == ["I", "don", "'t", "know."]
    assert_offsets_exact(result)


def test_segments_are_joined_by_one_space_and_offsets_cover_the_text():
    result = assemble([RawSegment(" पहला।", 0, 1, timed(["पहला।"])),
                       RawSegment(" दूसरा वाक्य।", 1, 2, timed(["दूसरा", "वाक्य।"], start=1.0))])

    assert result.text == "पहला। दूसरा वाक्य।"
    assert [(s.char_start, s.char_end) for s in result.segments] == [(0, 5), (6, 18)]
    assert_offsets_exact(result)


def test_offsets_hold_for_random_segments_property():
    """Property check (seeded): any engine output gives exact slices."""
    alphabet = list("कखगघचछजझटठडढतथदधनपफबभमयरलवशसह") + list("ािीुूेैोौंँ़्") + list("abcXYZ0129") \
        + list(".,।?!'\"-")
    rng = random.Random(20261124)
    for _ in range(300):
        raw, clock = [], 0.0
        for _segment in range(rng.randint(1, 5)):
            ws = []
            for position in range(rng.randint(1, 8)):
                token = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 6)))
                spacing = "" if position and rng.random() < 0.1 else " "
                if rng.random() < 0.05:
                    token = " "  # an empty word: dropped
                ws.append(RawWord(spacing + token, clock, clock + rng.random()))
                clock += rng.random()
            raw.append(RawSegment("".join(w.text for w in ws), ws[0].start, ws[-1].end, ws))
        try:
            result = assemble(raw, duration=clock + 1)
        except AsrEmptyError:
            continue
        assert_offsets_exact(result)
        assert validate_transcription(result) is result


def test_stored_segments_and_words_slice_the_stored_text(db):
    case = Case(language=LanguageEnum.HINDI)
    db.add(case)
    db.flush()
    version = new_original_transcript(case.id, fake_transcription(HINDI, "hi"), "synthetic.wav",
                                      declared_language="hi")
    db.add(version)
    db.commit()

    db.expire_all()
    stored = db.get(Transcript, version.id)
    assert stored.segments and stored.asr_metadata["segment_count"] == len(stored.segments)
    for segment in stored.segments:
        assert stored.text[segment.char_start:segment.char_end] == segment.text
        for word in segment.words_json:
            assert stored.text[word["char_start"]:word["char_end"]] == word["text"]
            assert segment.start_seconds <= word["start"] <= word["end"] <= segment.end_seconds
    delete_case_and_files(db, db.get(Case, case.id))


# ============================================================ no speech

@pytest.mark.parametrize("raw", [
    [],
    [RawSegment("", 0, 1)],
    [RawSegment(" ...", 0, 1, words(("...", 0, 1))), RawSegment(" ।", 1, 2, words(("।", 1, 2)))],
    [RawSegment("   ", 0, 1, [RawWord("  ", 0, 1)])],
], ids=["no_segments", "empty_text", "punctuation_only", "whitespace_words"])
def test_no_speech_content_is_asr_empty(raw):
    with pytest.raises(AsrEmptyError) as raised:
        assemble(raw)
    assert raised.value.code == "asr_empty"


def test_only_segments_without_content_are_dropped_and_they_are_counted():
    raw = [RawSegment(" ...", 0, 1, words(("...", 0, 1))),
           RawSegment(" नमस्ते", 1, 2, words(("नमस्ते", 1, 2)))]

    result = assemble(raw)

    assert result.text == "नमस्ते"
    assert result.guards["segments_dropped_without_content"] == 1
    assert result.guards["segments_from_engine"] == 2


def test_doubtful_segments_are_flagged_never_dropped():
    raw = [
        RawSegment(" मदद", 0, 1, words(("मदद", 0, 1)), avg_logprob=-0.3, no_speech_prob=0.9),
        RawSegment(" कीजिए", 1, 2, words(("कीजिए", 1, 2)), avg_logprob=-1.6, no_speech_prob=0.1),
        RawSegment(" अभी", 2, 3, words(("अभी", 2, 3)), compression_ratio=2.9),
    ]

    result = assemble(raw)

    assert result.text == "मदद कीजिए अभी"
    assert [s.flags for s in result.segments] == [
        (FLAG_POSSIBLE_NO_SPEECH,), (FLAG_LOW_CONFIDENCE,), (FLAG_HIGH_COMPRESSION,)]
    assert result.guards["segments_flagged"] == 3


def test_no_speech_through_the_pipeline_is_asr_empty_and_stores_nothing(new_queued_case, monkeypatch):
    async def silent(path, language):
        raise AsrEmptyError()

    install_fake_asr(monkeypatch, silent)
    case_id = new_queued_case()

    assert asyncio.run(process_case(case_id)) == "failed"

    with SessionLocal() as session:
        case = session.get(Case, case_id)
        assert (case.processing_status, case.processing_error_code) == ("failed", "asr_empty")
        assert session.query(Transcript).filter(Transcript.case_id == case_id).count() == 0


# ============================================================ repetition

def test_a_long_single_word_loop_is_cut_back_and_counted():
    kept, removed = trim_repetition_loops(["धन्यवाद"] * 20)
    assert kept == [0, 1, 2] and removed == 17


@pytest.mark.parametrize("count", [2, 3, REPETITION_MIN_RUN - 1])
def test_ordinary_repetition_is_kept(count):
    keys = ["मैं", "बोली"] + ["नहीं"] * count + ["छोड़ो"]
    assert trim_repetition_loops(keys) == (list(range(len(keys))), 0)


def test_a_run_at_the_threshold_is_trimmed():
    kept, removed = trim_repetition_loops(["x"] * REPETITION_MIN_RUN + ["end"])
    assert removed == REPETITION_MIN_RUN - REPETITION_KEEP
    assert kept == [0, 1, 2, REPETITION_MIN_RUN]


def test_a_multi_word_loop_keeps_whole_phrases():
    keys = ["उसने", "कहा"] + ["मदद", "करो"] * 8 + ["फिर"]
    kept, removed = trim_repetition_loops(keys)
    assert [keys[i] for i in kept] == ["उसने", "कहा"] + ["मदद", "करो"] * REPETITION_KEEP + ["फिर"]
    assert removed == 2 * (8 - REPETITION_KEEP)


def test_the_guard_trims_words_text_and_offsets_together():
    tokens = ["मेरा", "बैग"] + ["धन्यवाद।"] * 12 + ["अंत"]
    raw = [RawSegment(" " + " ".join(tokens), 0, 8, timed(tokens), compression_ratio=4.0)]

    result = assemble(raw)

    segment, = result.segments
    assert segment.text == "मेरा बैग धन्यवाद। धन्यवाद। धन्यवाद। अंत"
    assert [w.text for w in segment.words] == segment.text.split()
    assert FLAG_REPETITION_TRIMMED in segment.flags and FLAG_HIGH_COMPRESSION in segment.flags
    assert result.guards["segments_repetition_trimmed"] == 1
    assert result.guards["words_removed_by_repetition_guard"] == 9
    assert_offsets_exact(result)


def test_a_loop_without_word_timestamps_is_trimmed_on_its_tokens():
    raw = [RawSegment(" " + " ".join(["हाँ"] * 10), 0, 5)]
    result = assemble(raw)
    assert result.text == "हाँ हाँ हाँ"
    assert result.segments[0].words == ()


def test_a_repeated_segment_is_flagged_not_dropped():
    raw = [RawSegment(" वो भाग गया।", 0, 1, timed(["वो", "भाग", "गया।"])),
           RawSegment(" वो भाग गया।", 1, 2, timed(["वो", "भाग", "गया।"], start=1.0))]

    result = assemble(raw)

    assert result.text == "वो भाग गया। वो भाग गया।"
    assert [s.flags for s in result.segments] == [(), (FLAG_REPEATS_PREVIOUS,)]


# ============================================================ revision 1 and its segments are immutable

@pytest.fixture()
def new_queued_case(monkeypatch):
    created = []

    def make(declared_language="hi"):
        with SessionLocal() as session:
            case = Case(language=LanguageEnum.ENGLISH, declared_language=declared_language)
            session.add(case)
            session.flush()
            mark_queued(case)
            session.commit()
            case_id = case.id
        path = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic audio bytes")
        created.append(case_id)
        return case_id

    async def extract(text, language="en"):
        return {"person_names": [], "locations": [], "dates": [], "incident": text, "raw_entities": []}

    monkeypatch.setattr(extraction_service, "extract_entities", extract)
    yield make
    from services.case_files import delete_case_and_files
    with SessionLocal() as session:
        for case_id in created:
            case = session.get(Case, case_id)
            if case is not None:
                delete_case_and_files(session, case)


@pytest.fixture()
def processed(new_queued_case, monkeypatch):
    """A case processed by the pipeline with the fake adapter: (case_id, version 1 id)."""
    install_fake_asr(monkeypatch, text=HINDI)
    case_id = new_queued_case()
    assert asyncio.run(process_case(case_id)) == "ready"
    with SessionLocal() as session:
        v1 = session.query(Transcript).filter(Transcript.case_id == case_id).one()
        return case_id, v1.id


def _rows(version_id):
    """Version 1's text, metadata and every stored value of its segments, read afresh."""
    with SessionLocal() as session:
        version = session.get(Transcript, version_id)
        segments = session.query(TranscriptSegment).filter(
            TranscriptSegment.transcript_id == version_id).order_by(TranscriptSegment.segment_index)
        return version.text, dict(version.asr_metadata), [
            (s.id, s.segment_index, s.start_seconds, s.end_seconds, s.char_start, s.char_end,
             s.text, s.words_json, s.avg_logprob, s.no_speech_prob, s.compression_ratio, s.flags)
            for s in segments]


def test_revision_1_is_stored_with_its_segments(processed):
    case_id, version_id = processed
    text, metadata, segments = _rows(version_id)

    assert text == HINDI
    assert metadata["segment_count"] == len(segments) == 2
    assert [row[6] for row in segments] == [text[row[4]:row[5]] for row in segments]


def test_the_orm_refuses_to_change_a_segment(processed):
    _case_id, version_id = processed
    with SessionLocal() as session:
        segment = session.query(TranscriptSegment).filter(
            TranscriptSegment.transcript_id == version_id).first()
        segment.text = "changed"
        with pytest.raises(ImmutableTranscriptSegmentError):
            session.commit()


@pytest.mark.parametrize("statement", [
    "UPDATE transcript_segments SET text = 'changed'",
    "UPDATE transcript_segments SET start_seconds = start_seconds + 1",
    "UPDATE transcript_segments SET words_json = '[]'",
    "INSERT OR REPLACE INTO transcript_segments (id, transcript_id, segment_index, start_seconds, "
    "end_seconds, char_start, char_end, text, words_json) SELECT id, transcript_id, segment_index, "
    "start_seconds, end_seconds, char_start, char_end, text, '[]' FROM transcript_segments",
    "REPLACE INTO transcript_segments (id, transcript_id, segment_index, start_seconds, "
    "end_seconds, char_start, char_end, text, words_json) SELECT id, transcript_id, segment_index, "
    "0, 0, char_start, char_end, text, words_json FROM transcript_segments",
], ids=["text", "times", "words", "insert_or_replace", "replace"])
def test_the_database_refuses_to_change_a_segment(processed, statement):
    _case_id, version_id = processed
    before = _rows(version_id)
    with SessionLocal() as session:
        with pytest.raises(IntegrityError, match="immutable"):
            session.execute(sql(statement))
        session.rollback()
    assert _rows(version_id) == before


def _extra_segment(version_id, index, char_start=0, char_end=4, text=None):
    with SessionLocal() as session:
        version = session.get(Transcript, version_id)
        session.add(TranscriptSegment(
            transcript_id=version_id, segment_index=index, start_seconds=0.0, end_seconds=0.1,
            char_start=char_start, char_end=char_end,
            text=version.text[char_start:char_end] if text is None else text, words_json=[]))
        session.commit()


def test_no_segment_can_be_added_to_a_stored_version(processed):
    _case_id, version_id = processed
    before = _rows(version_id)
    count = before[1]["segment_count"]

    for index in (count, count + 5):
        with pytest.raises(IntegrityError, match="segment count"):
            _extra_segment(version_id, index)
    with pytest.raises(IntegrityError):
        _extra_segment(version_id, 0)  # an existing index
    assert _rows(version_id) == before


def test_a_segment_must_match_the_versions_text(db):
    case = Case(language=LanguageEnum.HINDI)
    db.add(case)
    db.flush()
    version = Transcript(case_id=case.id, version_number=1, origin=TranscriptOrigin.ASR_ORIGINAL,
                         text=HINDI, asr_metadata={"segment_count": 2})
    db.add(version)
    db.commit()

    with pytest.raises(IntegrityError, match="match its text"):
        _extra_segment(version.id, 0, 0, 4, text="गलत")
    with pytest.raises(IntegrityError, match="match its text"):
        _extra_segment(version.id, 0, 1, 5, text=HINDI[0:4])  # right text, wrong offsets
    _extra_segment(version.id, 0, 0, 4)  # exact: accepted
    delete_case_and_files(db, db.get(Case, case.id))


def test_segments_only_belong_to_asr_original_versions(processed, client):
    case_id, version_id = processed
    response = client.put(f"/api/upload/transcript/{case_id}",
                          data={"text": HINDI + " सुधार", "base_version": 1,
                                "reason": "Synthetic correction reason"})
    assert response.status_code == 200
    correction_id = uuid.UUID(response.json()["id"])

    with pytest.raises(IntegrityError, match="ASR_ORIGINAL"):
        _extra_segment(correction_id, 0)


def test_a_correction_leaves_revision_1_and_its_segments_byte_identical(processed, client):
    case_id, version_id = processed
    before = _rows(version_id)

    response = client.put(f"/api/upload/transcript/{case_id}",
                          data={"text": "मेरा नाम सुनीता है।", "base_version": 1,
                                "reason": "synthetic correction"})

    assert response.status_code == 200 and response.json()["version_number"] == 2
    assert _rows(version_id) == before
    with SessionLocal() as session:
        # none for revision 2: the case's segments are still those of revision 1
        # (counted for this case only: other tests' cases share the database)
        case_segments = (session.query(TranscriptSegment)
                         .join(Transcript, TranscriptSegment.transcript_id == Transcript.id)
                         .filter(Transcript.case_id == uuid.UUID(str(case_id))))
        assert case_segments.count() == len(before[2])


def test_reprocessing_never_replaces_revision_1_or_its_segments(processed, monkeypatch):
    case_id, version_id = processed
    before = _rows(version_id)
    fake = install_fake_asr(monkeypatch, text="पूरी तरह अलग पाठ।")
    with SessionLocal() as session:
        mark_queued(session.get(Case, case_id))
        session.commit()

    assert asyncio.run(process_case(case_id)) == "ready"

    assert fake.calls == []  # resumed at extraction: no second transcription
    assert _rows(version_id) == before


# --- deletion (release review B1) ---------------------------------------------------

SEGMENTS = TranscriptSegment.__table__


def _sql_delete(version_id, index=None):
    """A plain SQL DELETE statement (no ORM unit of work) for a version's segments."""
    statement = SEGMENTS.delete().where(SEGMENTS.c.transcript_id == version_id)
    return statement if index is None else statement.where(SEGMENTS.c.segment_index == index)


@pytest.mark.parametrize("index", [None, 1], ids=["all_segments", "one_segment"])
def test_direct_sql_deletion_of_a_segment_is_refused(processed, index):
    _case_id, version_id = processed
    before = _rows(version_id)
    with SessionLocal() as session:
        with pytest.raises(IntegrityError, match="cannot be deleted"):
            session.execute(_sql_delete(version_id, index))
        session.rollback()
        with pytest.raises(IntegrityError, match="cannot be deleted"):
            session.execute(sql("DELETE FROM transcript_segments"))  # unconditioned, raw text
        session.rollback()
    assert _rows(version_id) == before


def test_orm_deletion_of_a_segment_is_refused(processed):
    _case_id, version_id = processed
    before = _rows(version_id)
    with SessionLocal() as session:
        segment = session.query(TranscriptSegment).filter(
            TranscriptSegment.transcript_id == version_id).first()
        session.delete(segment)
        with pytest.raises(IntegrityError, match="cannot be deleted"):
            session.commit()
        session.rollback()
    assert _rows(version_id) == before


@pytest.mark.parametrize("how", ["remove_one", "clear_all"])
def test_orm_orphan_removal_never_deletes_or_unlinks_a_segment(processed, how):
    """No delete-orphan cascade: removing from the list is an un-link (UPDATE), which is refused."""
    _case_id, version_id = processed
    before = _rows(version_id)
    with SessionLocal() as session:
        version = session.get(Transcript, version_id)
        if how == "remove_one":
            version.segments.remove(version.segments[0])
        else:
            version.segments = []
        with pytest.raises((ImmutableTranscriptSegmentError, IntegrityError)):
            session.commit()
        session.rollback()
    assert _rows(version_id) == before


def test_the_segments_relationship_never_cascades_deletes_in_the_orm():
    relation = Transcript.segments.property
    assert not relation.cascade.delete and not relation.cascade.delete_orphan
    assert relation.passive_deletes == "all"


def test_delete_then_reinsert_with_other_times_and_words_is_refused(processed):
    """The release-review reproduction: delete segment 1, re-insert it with altered timing."""
    _case_id, version_id = processed
    before = _rows(version_id)
    original = before[2][1]  # (id, index, start, end, char_start, char_end, text, words, ...)
    with SessionLocal() as session:
        with pytest.raises(IntegrityError, match="cannot be deleted"):
            session.execute(_sql_delete(version_id, 1))
        session.rollback()

    with SessionLocal() as session:
        session.add(TranscriptSegment(
            transcript_id=version_id, segment_index=1, start_seconds=99.0, end_seconds=99.5,
            char_start=original[4], char_end=original[5], text=original[6], words_json=[]))
        with pytest.raises(IntegrityError):  # the original segment 1 is still there
            session.commit()
        session.rollback()
    assert _rows(version_id) == before


def test_deleting_the_case_deletes_its_segments(processed, client):
    case_id, version_id = processed
    assert client.delete(f"/api/review/case/{case_id}").status_code == 200
    with SessionLocal() as session:
        assert session.query(TranscriptSegment).filter(
            TranscriptSegment.transcript_id == version_id).count() == 0
        assert session.get(Transcript, version_id) is None


def test_deleting_a_case_with_its_segments_loaded_in_the_session_works(processed):
    """The ORM deletes the versions; the database cascade, not the ORM, removes the segments."""
    from services.case_files import delete_case_and_files

    case_id, version_id = processed
    with SessionLocal() as session:
        case = session.get(Case, case_id)
        loaded = [segment for version in case.transcripts for segment in version.segments]
        assert loaded  # loaded in this session before the delete
        delete_case_and_files(session, case)
    with SessionLocal() as session:
        assert session.get(Case, case_id) is None
        assert session.query(TranscriptSegment).filter(
            TranscriptSegment.transcript_id == version_id).count() == 0
        remaining = session.execute(sql(
            "SELECT count(*) FROM transcript_segments WHERE transcript_id NOT IN "
            "(SELECT id FROM transcripts)")).scalar()
        assert remaining == 0  # no orphans


# ============================================================ versions are deleted only with their case

TRANSCRIPTS = Transcript.__table__
VERSION_DELETE_REFUSED = "cannot be deleted while its case exists"


def _case_state(case_id):
    """Whether the case exists, its versions (number, text, origin), its segment count and the
    number of deletion permits, read afresh."""
    with SessionLocal() as session:
        versions = [(v.version_number, v.text, v.origin) for v in session.query(Transcript)
                    .filter(Transcript.case_id == case_id).order_by(Transcript.version_number)]
        segments = session.query(TranscriptSegment).join(Transcript).filter(
            Transcript.case_id == case_id).count()
        permits = session.query(TranscriptDeletionPermit).count()
        return session.get(Case, case_id) is not None, versions, segments, permits


@pytest.fixture()
def corrected(processed, client):
    """A processed case whose revision 1 (with its segments) has one correction: (case_id, v1 id)."""
    case_id, version_id = processed
    response = client.put(f"/api/upload/transcript/{case_id}",
                          data={"text": HINDI + " सुधार", "base_version": 1,
                                "reason": "Synthetic correction reason"})
    assert response.status_code == 200 and response.json()["version_number"] == 2
    return case_id, version_id


@pytest.mark.parametrize("statement", ["revision_1", "all_of_the_case", "unconditioned"])
def test_direct_sql_deletion_of_revision_1_is_refused_while_its_case_exists(processed, statement):
    """The release-review reproduction: DELETE FROM transcripts, the case left in place."""
    case_id, version_id = processed
    before = _case_state(case_id)
    assert before[2] > 0  # revision 1 has segments
    statements = {
        "revision_1": TRANSCRIPTS.delete().where(TRANSCRIPTS.c.id == version_id),
        "all_of_the_case": TRANSCRIPTS.delete().where(TRANSCRIPTS.c.case_id == case_id),
        "unconditioned": sql("DELETE FROM transcripts"),
    }
    with SessionLocal() as session:
        with pytest.raises(IntegrityError, match=VERSION_DELETE_REFUSED):
            session.execute(statements[statement])
        session.rollback()
    assert _case_state(case_id) == before


def test_direct_sql_deletion_of_the_newest_correction_is_refused(corrected):
    """Not only revision 1: no version is deleted while its case exists, even an unreferenced one."""
    case_id, _version_id = corrected
    before = _case_state(case_id)
    with SessionLocal() as session:
        with pytest.raises(IntegrityError, match=VERSION_DELETE_REFUSED):
            session.execute(TRANSCRIPTS.delete().where(
                TRANSCRIPTS.c.case_id == case_id, TRANSCRIPTS.c.version_number == 2))
        session.rollback()
    assert _case_state(case_id) == before and len(before[1]) == 2


@pytest.mark.parametrize("which", [1, 2])
def test_orm_deletion_of_a_version_is_refused_while_its_case_exists(corrected, which):
    case_id, _version_id = corrected
    before = _case_state(case_id)
    with SessionLocal() as session:
        session.delete(session.query(Transcript).filter(
            Transcript.case_id == case_id, Transcript.version_number == which).one())
        with pytest.raises(IntegrityError, match=VERSION_DELETE_REFUSED):
            session.commit()
        session.rollback()
    assert _case_state(case_id) == before


@pytest.mark.parametrize("how", ["remove_newest", "clear_all"])
def test_orm_orphan_removal_of_a_version_is_refused(corrected, how):
    """Case.transcripts has delete-orphan: removing a version from the list issues a DELETE, refused."""
    case_id, _version_id = corrected
    before = _case_state(case_id)
    with SessionLocal() as session:
        case = session.get(Case, case_id)
        if how == "remove_newest":
            case.transcripts.remove(case.transcripts[-1])
        else:
            case.transcripts = []
        with pytest.raises(IntegrityError, match=VERSION_DELETE_REFUSED):
            session.commit()
        session.rollback()
    assert _case_state(case_id) == before


def test_a_permit_for_one_case_never_opens_another_cases_versions(processed, new_queued_case):
    case_id, _version_id = processed
    other_id = new_queued_case()
    assert asyncio.run(process_case(other_id)) == "ready"
    before = _case_state(other_id)
    with SessionLocal() as session:
        session.execute(TranscriptDeletionPermit.__table__.insert().values(case_id=case_id))
        with pytest.raises(IntegrityError, match=VERSION_DELETE_REFUSED):
            session.execute(TRANSCRIPTS.delete().where(TRANSCRIPTS.c.case_id == other_id))
        session.rollback()
    assert _case_state(other_id) == before
    assert _case_state(case_id)[3] == 0  # the permit was rolled back


@pytest.mark.parametrize("loaded", [True, False], ids=["loaded", "unloaded"])
def test_deleting_a_case_with_corrections_and_segments_works(corrected, loaded):
    """The application's deletion: versions newest first under a permit, segments by the cascade."""
    case_id, version_id = corrected
    with SessionLocal() as session:
        case = session.get(Case, case_id)
        if loaded:
            versions = list(case.transcripts)
            assert len(versions) == 2 and [s for v in versions for s in v.segments]
        delete_case_and_files(session, case)

    assert _case_state(case_id) == (False, [], 0, 0)  # and no permit is left behind
    with SessionLocal() as session:
        assert session.query(TranscriptSegment).filter(
            TranscriptSegment.transcript_id == version_id).count() == 0
        assert session.execute(sql("PRAGMA foreign_key_check")).fetchall() == []


def test_deleting_a_case_through_the_api_with_corrections_works(corrected, client):
    case_id, _version_id = corrected
    assert client.delete(f"/api/review/case/{case_id}").status_code == 200
    assert _case_state(case_id) == (False, [], 0, 0)


def test_a_failed_case_deletion_leaves_no_permit_and_the_versions_protected(processed, monkeypatch):
    case_id, version_id = processed
    before = _case_state(case_id)
    with SessionLocal() as session:
        case = session.get(Case, case_id)

        def failing_delete(instance):
            raise RuntimeError("synthetic")

        monkeypatch.setattr(session, "delete", failing_delete)
        with pytest.raises(Exception) as raised:
            delete_case_and_files(session, case)
        assert getattr(raised.value, "status_code", None) == 500
    assert _case_state(case_id) == before and before[3] == 0
    with SessionLocal() as session:  # the rolled-back permit opens nothing
        with pytest.raises(IntegrityError, match=VERSION_DELETE_REFUSED):
            session.execute(TRANSCRIPTS.delete().where(TRANSCRIPTS.c.id == version_id))
        session.rollback()


def test_only_case_deletion_writes_a_deletion_permit():
    """The permit is granted by services/case_files.py and by nothing else in the application."""
    writers = []
    for folder in ("services", "routes", "core"):
        for path in sorted((BACKEND_DIR / folder).rglob("*.py")):
            source = path.read_text()
            if "TranscriptDeletionPermit" in source or "transcript_deletion_permits" in source:
                writers.append(path.relative_to(BACKEND_DIR).as_posix())
    assert writers == ["services/case_files.py"]
