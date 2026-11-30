"""
Speech-to-text adapters (C8; decision in docs/architecture/adr/001_asr_runtime.md).

    get_asr_adapter()  ->  DeepgramAdapter        (default, ASR_ENGINE=deepgram;
                                                   transcribes only with
                                                   ENABLE_EXTERNAL_ASR=true and
                                                   DEEPGRAM_API_KEY)
                       ->  FasterWhisperAdapter   (deferred; only with an explicit
                                                   ASR_ENGINE=faster_whisper)

The pipeline and the upload route call ``asr.get_asr_adapter()`` (looked up
on this module at call time, so tests can install a fake adapter). The
adapter for the current settings is created once and reused, so the local
model is loaded once per process and stays resident.

Deepgram without ENABLE_EXTERNAL_ASR=true (or without a key) does not fall
back to anything: the Deepgram adapter reports itself not configured
(``asr_not_configured``), uploads are refused with 503, and no request is
ever made. The local engine is never chosen implicitly.
"""

import threading
from typing import Optional, Tuple

from core.config import settings
from services.asr.base import (  # noqa: F401  (the package's public names)
    ASR_LANGUAGES, DECLARED_TO_ASR_LANGUAGE, AsrAdapter, AsrSegment, AsrTranscription, AsrWord,
    asr_language_for, validate_transcription,
)
from services.asr.errors import (  # noqa: F401
    ASR_ERROR_CLASSES, ASR_ERROR_CODES, AsrEmptyError, AsrEngineError, AsrError,
    AsrModelUnavailableError, AsrNotConfiguredError,
)

LOCAL_ENGINE = "faster_whisper"
EXTERNAL_ENGINE = "deepgram"
ASR_ENGINES = (LOCAL_ENGINE, EXTERNAL_ENGINE)

_lock = threading.Lock()
_cached: Optional[Tuple[tuple, AsrAdapter]] = None


def _settings_key() -> tuple:
    return (settings.ASR_ENGINE, settings.ASR_MODEL_REPO, settings.ASR_MODEL_REVISION,
            settings.ASR_MODEL_CACHE_DIR, settings.ASR_CPU_THREADS)


def _build() -> AsrAdapter:
    if settings.ASR_ENGINE != LOCAL_ENGINE:
        from services.asr.deepgram import DeepgramAdapter
        return DeepgramAdapter()
    # Deferred engine: only ever reached by an explicit ASR_ENGINE=faster_whisper
    from services.asr.local_whisper import FasterWhisperAdapter
    return FasterWhisperAdapter(
        model_repo=settings.ASR_MODEL_REPO, model_revision=settings.ASR_MODEL_REVISION,
        cache_dir=settings.ASR_MODEL_CACHE_DIR or None, cpu_threads=settings.ASR_CPU_THREADS,
    )


def get_asr_adapter() -> AsrAdapter:
    """The adapter for the current settings: created on first use, then reused."""
    global _cached
    key = _settings_key()
    with _lock:
        if _cached is None or _cached[0] != key:
            _cached = (key, _build())
        return _cached[1]
