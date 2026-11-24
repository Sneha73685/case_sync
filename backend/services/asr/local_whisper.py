"""
Local Faster-Whisper adapter: CaseSync's speech-to-text engine (C8, ADR-001).

- Engine and model: faster-whisper 1.2.1 (CTranslate2), large-v3-turbo,
  ``mobiuslabsgmbh/faster-whisper-large-v3-turbo`` at a pinned commit, int8 on
  CPU. Resolved from the local Hugging Face cache only (local_files_only):
  nothing is ever downloaded at run time, so it works offline. The model is
  installed once per machine (docs/architecture/local_asr_adapter.md).
- Model revision provenance: the revision stored with a transcript is the
  immutable commit of the cached snapshot actually used (the
  ``snapshots/<commit>`` directory the cache lookup returns), never the
  configured value as such. A configured branch or tag (e.g. ``main``) is
  resolved, offline, to that commit; a configured commit must be the one
  found. When no 40-character commit can be resolved, or it differs from the
  configured commit, the model is reported unavailable
  (AsrModelUnavailableError) rather than a revision being guessed.
- Lazy, shared model: the model is loaded on the first transcription, under
  a lock, and the loaded instance is reused for every later one. Readiness
  (is_ready / ensure_ready) only checks that the package and the cached model
  exist; it never loads the model.
- Input: the pipeline's 16 kHz mono PCM16 WAV, read with the standard
  library and passed as float32 samples. faster-whisper's own decoder
  (decode_audio) is never called: in 1.2.1 it passes ``metadata_errors=`` to
  ``av.open()``, which PyAV 15+ rejects with a TypeError (ADR-001, "Dependency
  note: PyAV").
- Decoding (DECODING below, blueprint E.4): language forced, beam 5,
  condition_on_previous_text=False, Silero VAD on (faster-whisper defaults),
  word timestamps, faster-whisper's own repetition/no-speech thresholds and
  temperature fallback, passed explicitly so that the stored settings are the
  ones used. CaseSync's own guards follow in services/asr/assembly.py.
- Transcription is CPU-bound and blocking: it runs in a worker thread.
- Nothing here logs transcript text, file names or paths.
"""

import asyncio
import importlib.util
import logging
import os
import re
import threading
import wave
from importlib import metadata
from typing import Any, Callable, Dict, List, Optional, Tuple

from services.asr.assembly import RawSegment, RawWord, assemble_transcription
from services.asr.base import AsrAdapter, AsrTranscription
from services.asr.errors import AsrEmptyError, AsrEngineError, AsrError, AsrModelUnavailableError

logger = logging.getLogger(__name__)

ENGINE = "faster-whisper"

# ADR-001, "Configuration for C8"
MODEL_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
MODEL_REVISION = "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
DEVICE = "cpu"
COMPUTE_TYPE = "int8"
NUM_WORKERS = 1

DECODING: Dict[str, Any] = {
    "task": "transcribe",
    "beam_size": 5,
    "condition_on_previous_text": False,
    "vad_filter": True,
    "word_timestamps": True,
    "temperature": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
    "compression_ratio_threshold": 2.4,
    "log_prob_threshold": -1.0,
    "no_speech_threshold": 0.6,
}

# A Hugging Face commit id: the only revision recorded as immutable
COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")

# The pipeline's conversion target (services/audio.py)
SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2


def read_pcm16_wav(path: str) -> Tuple[Any, float]:
    """
    A 16 kHz mono signed 16-bit PCM WAV as (float32 samples in [-1, 1),
    duration in seconds). Raises AsrEngineError for any other format.
    """
    import numpy as np

    try:
        with wave.open(path, "rb") as reader:
            if (reader.getframerate(), reader.getnchannels(), reader.getsampwidth(),
                    reader.getcomptype()) != (SAMPLE_RATE, CHANNELS, SAMPLE_WIDTH, "NONE"):
                raise AsrEngineError(cause="UnsupportedWavFormat")
            frames = reader.getnframes()
            data = reader.readframes(frames)
    except (wave.Error, EOFError) as error:
        raise AsrEngineError(cause=type(error).__name__) from None
    if frames <= 0 or len(data) != frames * SAMPLE_WIDTH * CHANNELS:
        raise AsrEngineError(cause="TruncatedWav")
    samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    return samples, frames / float(SAMPLE_RATE)


def is_commit(revision: Optional[str]) -> bool:
    """True for a full 40-character lowercase hex commit id (immutable)."""
    return isinstance(revision, str) and COMMIT_PATTERN.fullmatch(revision) is not None


def snapshot_commit(model_path: str) -> Optional[str]:
    """
    The commit of a Hugging Face cache snapshot directory
    (``.../snapshots/<commit>``), or None when ``model_path`` is not one.
    """
    path = os.path.normpath(str(model_path))
    name, parent = os.path.basename(path), os.path.basename(os.path.dirname(path))
    return name if parent == "snapshots" and is_commit(name) else None


def _package_version(name: str) -> Optional[str]:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


class FasterWhisperAdapter(AsrAdapter):
    """
    ``model_factory(model_path, **options)`` and ``locate_model()`` exist for
    tests; by default they are faster_whisper.WhisperModel and the offline
    Hugging Face cache lookup. ``locate_model()`` returns the snapshot
    directory, whose name is the commit that is recorded.
    """

    engine = ENGINE

    def __init__(
        self,
        *,
        model_repo: str = MODEL_REPO,
        model_revision: str = MODEL_REVISION,
        cache_dir: Optional[str] = None,
        cpu_threads: int = 4,
        model_factory: Optional[Callable[..., Any]] = None,
        locate_model: Optional[Callable[[], str]] = None,
    ):
        self.model_repo = model_repo
        self.model_revision = model_revision
        self.cache_dir = cache_dir or None
        self.cpu_threads = cpu_threads
        self._model_factory = model_factory
        self._locate_model = locate_model
        self._model = None
        # The immutable commit of the loaded model (set with the model)
        self.resolved_revision: Optional[str] = None
        self._model_lock = threading.Lock()
        self.load_count = 0  # how many times a model was constructed (tests)

    # --- Readiness -------------------------------------------------------------

    def _engine_installed(self) -> bool:
        return self._model_factory is not None or importlib.util.find_spec("faster_whisper") is not None

    def model_path(self) -> str:
        """The cached model directory; AsrModelUnavailableError if it is not cached. Never downloads."""
        if self._locate_model is not None:
            return self._locate_model()
        try:
            from huggingface_hub import snapshot_download
            return snapshot_download(self.model_repo, revision=self.model_revision,
                                     cache_dir=self.cache_dir, local_files_only=True)
        except ImportError:
            raise AsrModelUnavailableError(cause="ImportError") from None
        except Exception as error:  # LocalEntryNotFoundError and the like
            raise AsrModelUnavailableError(cause=type(error).__name__) from None

    def locate(self) -> Tuple[str, str]:
        """
        (cached model directory, its immutable commit). Never downloads.
        AsrModelUnavailableError when the model is not cached, when the
        directory's commit cannot be resolved, or when it is not the
        configured commit.
        """
        path = self.model_path()
        commit = snapshot_commit(path)
        if commit is None:
            logger.error("Local ASR model revision could not be resolved to an immutable commit")
            raise AsrModelUnavailableError(cause="UnresolvedModelRevision")
        if is_commit(self.model_revision) and commit != self.model_revision:
            logger.error("Local ASR model snapshot is not the configured commit")
            raise AsrModelUnavailableError(cause="ModelRevisionMismatch")
        return path, commit

    def is_ready(self) -> bool:
        try:
            self.ensure_ready()
        except AsrError:
            return False
        return True

    def ensure_ready(self) -> None:
        if self._model is not None:
            return
        if not self._engine_installed():
            raise AsrModelUnavailableError(cause="ImportError")
        self.locate()

    # --- Model -------------------------------------------------------------------

    def _create_model(self, path: str):
        factory = self._model_factory
        if factory is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                raise AsrModelUnavailableError(cause="ImportError") from None
            factory = WhisperModel
        return factory(path, device=DEVICE, compute_type=COMPUTE_TYPE,
                       cpu_threads=self.cpu_threads, num_workers=NUM_WORKERS)

    def get_model(self):
        """The loaded model: created on first use, then reused."""
        with self._model_lock:
            if self._model is None:
                path, commit = self.locate()
                try:
                    self._model = self._create_model(path)
                except AsrError:
                    raise
                except Exception as error:
                    logger.error("Loading the local ASR model failed: %s", type(error).__name__)
                    raise AsrEngineError(cause=type(error).__name__) from None
                self.resolved_revision = commit
                self.load_count += 1
                logger.info("Local ASR model loaded (%s@%s, %s, %s)",
                            self.model_repo, commit, DEVICE, COMPUTE_TYPE)
            return self._model

    # --- Transcription ---------------------------------------------------------------

    def settings_record(self) -> Dict[str, Any]:
        """The decoding and runtime settings stored with revision 1."""
        return {
            **DECODING,
            "vad_parameters": "default",
            "device": DEVICE,
            "compute_type": COMPUTE_TYPE,
            "cpu_threads": self.cpu_threads,
            "num_workers": NUM_WORKERS,
            "audio_input": "pcm16_wav_16k_mono_float32",
        }

    def engine_versions(self) -> Dict[str, str]:
        versions = {name: _package_version(name) for name in ("faster-whisper", "ctranslate2")}
        return {name: value for name, value in versions.items() if value}

    async def transcribe(self, audio_path: str, *, language: str) -> AsrTranscription:
        return await asyncio.to_thread(self.transcribe_sync, audio_path, language)

    def transcribe_sync(self, audio_path: str, language: str) -> AsrTranscription:
        if language not in ("hi", "en"):
            raise ValueError("language must be hi or en")
        samples, duration = read_pcm16_wav(audio_path)  # FileNotFoundError passes through
        model = self.get_model()
        try:
            segments, info = model.transcribe(samples, language=language, **DECODING)
            raw = _raw_segments(segments)  # the generator does the decoding
        except AsrError:
            raise
        except Exception as error:
            logger.error("Local transcription failed: %s", type(error).__name__)
            raise AsrEngineError(cause=type(error).__name__) from None

        try:
            result = assemble_transcription(
                raw, duration_seconds=duration, language=language, engine=self.engine,
                model=self.model_repo, model_revision=self.resolved_revision,
                decoding=self.settings_record(), engine_versions=self.engine_versions(),
                reported_language=getattr(info, "language", None),
                extra_guard_report=_vad_report(info),
            )
        except AsrEmptyError:
            logger.info("Local transcription found no speech (duration=%.1fs)", duration)
            raise
        logger.info("Local transcription finished: duration=%.1fs segments=%d words=%d",
                    duration, len(result.segments), result.word_count)
        return result


def _raw_segments(segments) -> List[RawSegment]:
    raw = []
    for segment in segments:
        raw.append(RawSegment(
            text=segment.text or "", start=segment.start, end=segment.end,
            words=[RawWord(text=w.word, start=w.start, end=w.end, probability=w.probability)
                   for w in (segment.words or [])],
            avg_logprob=segment.avg_logprob, no_speech_prob=segment.no_speech_prob,
            compression_ratio=segment.compression_ratio,
        ))
    return raw


def _vad_report(info) -> Dict[str, Any]:
    after = getattr(info, "duration_after_vad", None)
    if isinstance(after, (int, float)) and not isinstance(after, bool) and after == after:
        return {"duration_after_vad_seconds": round(float(after), 3)}
    return {}
