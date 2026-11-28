"""
C8 real-model test: the local Faster-Whisper adapter on the synthetic Lekha
fixture, through the real pipeline, offline. Opt-in.

    cd backend
    HF_HUB_OFFLINE=1 python -m pytest tests/test_asr_real_model.py --run-slow -v -s

- Skipped unless --run-slow. Ordinary test runs and CI never load or
  download a model.
- Needs the pinned model already in the Hugging Face cache (installed once
  while online; docs/architecture/local_asr_adapter.md). The test never
  downloads it: the Hub is offline (HF_HUB_OFFLINE=1, set by conftest), the
  model is resolved with local_files_only, and every socket connection is
  refused for the duration of the test. A missing model is a failure, with
  the install command, not a skip: the test was asked for.
- The cache is the default Hugging Face cache (or HF_HUB_CACHE / HF_HOME);
  CASESYNC_ASR_MODEL_CACHE_DIR overrides it.
- Input: backend/tests/fixtures/asr/hi_synthetic_complaint.wav, synthetic
  macOS "Lekha" speech (123.3 s), checked against its recorded SHA-256. It is
  synthetic test data: the character error rate bound below is a regression
  check on clean text-to-speech, not an accuracy claim for real speech.
- Takes about 75 s on the development Mac (Apple M5).
- Prints only metrics, never transcript text.

Acceptance (plan C8): with no network, the ~2-minute Hindi fixture yields
monotonic segments inside the audio duration, in Devanagari; revision 1 is
stored with its segments and is never modified by a correction.
"""

import asyncio
import hashlib
import os
import shutil
import socket
import time
import unicodedata
from pathlib import Path

import pytest

from core.config import settings
from database import SessionLocal
from models.models import Case, LanguageEnum, Transcript, TranscriptSegment
from services import asr
from services.asr.local_whisper import MODEL_REPO, MODEL_REVISION, FasterWhisperAdapter
from services.case_files import delete_case_and_files
from services.extraction.ner import pretrained_ner
from services.pipeline import mark_queued, process_case
from services.transcript_versions import create_correction

pytestmark = [pytest.mark.slow, pytest.mark.real_audio_conversion]

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "asr"
WAV = FIXTURE_DIR / "hi_synthetic_complaint.wav"
REFERENCE = FIXTURE_DIR / "hi_synthetic_complaint.txt"
WAV_SHA256 = "1d55c43ee7ad4207106a57d77b2a7df34f12c03a4d0f9ca31517a4b13442a815"
DURATION = 123.307
# Regression bound on the synthetic fixture (C3 measured 6.4% CER for this
# configuration); see the module docstring.
MAX_SYNTHETIC_CER = 0.15

INSTALL_HINT = (
    "The local ASR model is not in the Hugging Face cache. Install it once while online:\n"
    f"  python -c \"from huggingface_hub import snapshot_download; "
    f"snapshot_download('{MODEL_REPO}', revision='{MODEL_REVISION}')\"\n"
    "and install backend/requirements-asr.txt."
)


def _refuse_network(*args, **kwargs):
    raise OSError("network access is blocked in the offline ASR test")


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower()
    text = "".join(" " if unicodedata.category(c)[0] in "PS" else c for c in text)
    return " ".join(text.split())


def _cer(reference: str, hypothesis: str) -> float:
    """Character error rate: Levenshtein distance / reference length (after _normalise)."""
    ref, hyp = _normalise(reference), _normalise(hypothesis)
    previous = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        current = [i]
        for j, h in enumerate(hyp, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (r != h)))
        previous = current
    return previous[-1] / max(len(ref), 1)


def _devanagari_share(text: str) -> float:
    letters = [c for c in text if unicodedata.category(c)[0] in "LM"]
    return sum(1 for c in letters if "ऀ" <= c <= "ॿ") / max(len(letters), 1)


@pytest.fixture(scope="module")
def offline():
    """Every socket connection is refused for the whole module."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, "connect", _refuse_network)
        patch.setattr(socket.socket, "connect_ex", _refuse_network)
        patch.setattr(socket, "create_connection", _refuse_network)
        patch.setattr(socket, "getaddrinfo", _refuse_network)
        yield


@pytest.fixture(scope="module")
def real_adapter(offline):
    assert os.environ.get("HF_HUB_OFFLINE") == "1"
    assert hashlib.sha256(WAV.read_bytes()).hexdigest() == WAV_SHA256, "fixture changed"
    if shutil.which(settings.FFMPEG_PATH or "ffmpeg") is None:
        pytest.fail("ffmpeg is needed: the pipeline converts the recording before transcription")
    adapter = FasterWhisperAdapter(
        cache_dir=os.environ.get("CASESYNC_ASR_MODEL_CACHE_DIR") or None,
        cpu_threads=settings.ASR_CPU_THREADS,
    )
    if not adapter.is_ready():
        pytest.fail(INSTALL_HINT)
    return adapter


@pytest.fixture(scope="module")
def processed(real_adapter):
    """The fixture uploaded as a declared-Hindi case and processed by the real pipeline, once."""
    with SessionLocal() as session:
        case = Case(language=LanguageEnum.ENGLISH, declared_language="hi")
        session.add(case)
        session.flush()
        mark_queued(case)
        session.commit()
        case_id = case.id
    Path(settings.UPLOAD_DIR).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(WAV, Path(settings.UPLOAD_DIR) / f"{case_id}.wav")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(asr, "get_asr_adapter", lambda: real_adapter)
        # Module scope runs before conftest's per-test isolation: keep the
        # extraction regex-only here too (the NER model is not under test)
        patch.setattr(pretrained_ner, "ner_pipeline", None)
        patch.setattr(pretrained_ner, "_model_load_attempted", True)
        started = time.perf_counter()
        status = asyncio.run(process_case(case_id))
        seconds = time.perf_counter() - started

    yield {"case_id": case_id, "status": status, "seconds": seconds}

    with SessionLocal() as session:
        case = session.get(Case, case_id)
        if case is not None:
            delete_case_and_files(session, case)


def _version_1(case_id):
    with SessionLocal() as session:
        version = session.query(Transcript).filter(
            Transcript.case_id == case_id, Transcript.version_number == 1).one()
        segments = session.query(TranscriptSegment).filter(
            TranscriptSegment.transcript_id == version.id).order_by(TranscriptSegment.segment_index).all()
        return {
            "id": version.id, "text": version.text, "metadata": dict(version.asr_metadata),
            "segments": [(s.id, s.segment_index, s.start_seconds, s.end_seconds, s.char_start,
                          s.char_end, s.text, s.words_json, s.flags) for s in segments],
        }


def test_the_fixture_is_transcribed_offline_into_revision_1(processed, real_adapter):
    assert processed["status"] == "ready"
    v1 = _version_1(processed["case_id"])
    metadata = v1["metadata"]

    assert (metadata["engine"], metadata["model"], metadata["model_revision"]) == (
        "faster-whisper", MODEL_REPO, MODEL_REVISION)
    assert metadata["requested_language"] == "hi" and metadata["declared_language"] == "hi"
    decoding = metadata["decoding"]
    assert (decoding["device"], decoding["compute_type"]) == ("cpu", "int8")
    assert decoding["condition_on_previous_text"] is False
    assert decoding["vad_filter"] is True and decoding["word_timestamps"] is True
    assert metadata["engine_versions"]["faster-whisper"] == "1.2.1"
    assert real_adapter.load_count == 1
    print(f"\nreal-model run: {processed['seconds']:.1f} s for {DURATION} s of audio, "
          f"{metadata['segment_count']} segments, {metadata['word_count']} words, "
          f"guards {metadata['guards']}")


def test_segments_and_words_are_monotonic_and_inside_the_audio(processed):
    v1 = _version_1(processed["case_id"])
    segments = v1["segments"]
    duration = float(v1["metadata"]["duration_seconds"])

    assert abs(duration - DURATION) < 0.01
    assert len(segments) == v1["metadata"]["segment_count"] > 1
    starts = [s[2] for s in segments]
    assert starts == sorted(starts)
    words = [w for s in segments for w in s[7]]
    assert len(words) == v1["metadata"]["word_count"] > 100
    word_starts = [w["start"] for w in words]
    assert word_starts == sorted(word_starts)
    for _id, _index, start, end, *_rest, segment_words, _flags in segments:
        assert 0.0 <= start <= end <= duration
        for word in segment_words:
            assert start <= word["start"] <= word["end"] <= end
    # The speech runs to the end of the clip; the last segment is near it
    assert segments[-1][3] > duration - 5


def test_offsets_slice_the_stored_text_exactly(processed):
    v1 = _version_1(processed["case_id"])
    text = v1["text"]
    for _id, _index, _start, _end, char_start, char_end, segment_text, words, _flags in v1["segments"]:
        assert text[char_start:char_end] == segment_text
        for word in words:
            assert text[word["char_start"]:word["char_end"]] == word["text"]


def test_the_transcript_is_devanagari_and_close_to_the_synthetic_script(processed):
    text = _version_1(processed["case_id"])["text"]
    share = _devanagari_share(text)
    cer = _cer(REFERENCE.read_text(encoding="utf-8"), text)
    print(f"\nDevanagari share {share:.3f}; synthetic CER {cer:.3f} (regression check only)")
    assert share >= 0.95
    assert cer <= MAX_SYNTHETIC_CER


def test_revision_1_is_never_modified_by_a_correction(processed):
    case_id = processed["case_id"]
    before = _version_1(case_id)

    with SessionLocal() as session:
        outcome = create_correction(session, case_id, before["text"] + " (सुधार)", 1,
                                    author_label="Synthetic Officer",
                                    correction_reason="synthetic real-model test")
    assert outcome.status == "created" and outcome.version.version_number == 2

    assert _version_1(case_id) == before
