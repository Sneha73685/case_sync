"""
The ASR adapter contract (C8).

An adapter turns the pipeline's normalised 16 kHz mono WAV into an
``AsrTranscription``: the transcript text, its timestamped segments and
words, each with character offsets into that text, and the provenance that
is stored on transcript revision 1 (engine, model, model revision, decoding
settings, guard report).

Every adapter is given the language to transcribe in; none auto-detects.
The language comes from the officer's declaration at upload
(``asr_language_for``): hi -> hi, en -> en, mixed -> hi (ADR-001).

Invariants of every AsrTranscription (checked by ``validate_transcription``
and by the contract tests that every adapter must pass):
- ``text`` is non-empty, and every segment's and word's
  ``text[char_start:char_end]`` is exactly its own text;
- segments are in order, do not overlap in characters, and their character
  ranges are separated by exactly one space;
- every timestamp lies in [0, duration_seconds]; start <= end; segment and
  word start times never decrease;
- every word lies inside its segment, in characters and in time.
"""

import abc
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from services.asr.errors import AsrEngineError

# Declared language (cases.declared_language) -> language the engine is forced to.
# "mixed" -> "hi" is a product decision for this release: a mixed-language
# recording is transcribed in Hindi and its case gets the Hindi FIR template
# (cases.language follows the forced language). It does not claim the
# recording is only Hindi; the declaration itself is kept as "mixed"
# (docs/architecture/local_asr_adapter.md, "Mixed-language recordings").
DECLARED_TO_ASR_LANGUAGE = {"hi": "hi", "en": "en", "mixed": "hi"}
ASR_LANGUAGES = ("hi", "en")


def asr_language_for(declared_language: str) -> str:
    """
    The language an adapter must transcribe in, from the officer's
    declaration: ``hi`` -> ``hi``, ``en`` -> ``en``, ``mixed`` -> ``hi``.
    Raises ValueError for anything else (never guesses).
    """
    try:
        return DECLARED_TO_ASR_LANGUAGE[declared_language]
    except (KeyError, TypeError):
        raise ValueError("declared language must be one of hi, en, mixed") from None


@dataclass(frozen=True)
class AsrWord:
    text: str
    start: float
    end: float
    char_start: int
    char_end: int
    probability: Optional[float] = None

    def as_json(self) -> Dict[str, Any]:
        return {
            "text": self.text, "start": self.start, "end": self.end,
            "char_start": self.char_start, "char_end": self.char_end,
            "probability": self.probability,
        }


@dataclass(frozen=True)
class AsrSegment:
    index: int
    text: str
    start: float
    end: float
    char_start: int
    char_end: int
    words: Tuple[AsrWord, ...] = ()
    avg_logprob: Optional[float] = None
    no_speech_prob: Optional[float] = None
    compression_ratio: Optional[float] = None
    # Guard flags (services/asr/assembly.py): never a reason to drop speech
    flags: Tuple[str, ...] = ()


@dataclass(frozen=True)
class AsrTranscription:
    text: str
    language: str                    # the forced language: "hi" or "en"
    duration_seconds: float          # of the audio that was transcribed
    segments: Tuple[AsrSegment, ...]
    engine: str                      # "faster-whisper", "deepgram", "fake"
    model: str                       # model repository / name
    model_revision: Optional[str] = None
    decoding: Dict[str, Any] = field(default_factory=dict)
    engine_versions: Dict[str, str] = field(default_factory=dict)
    guards: Dict[str, Any] = field(default_factory=dict)
    reported_language: Optional[str] = None
    confidence: Optional[float] = None
    request_options: Optional[Dict[str, Any]] = None  # external adapters only

    @property
    def word_count(self) -> int:
        words = sum(len(segment.words) for segment in self.segments)
        return words if words else len(self.text.split())

    def provenance(self) -> Dict[str, Any]:
        """
        The source values for the stored ASR metadata. The stored object is
        built from this by services.transcript_versions.build_asr_metadata,
        which copies only allowlisted keys: never the text or the words.
        """
        values = {
            "service": self.engine,
            "model": self.model,
            "model_revision": self.model_revision,
            "requested_language": self.language,
            "reported_language": self.reported_language,
            "confidence": self.confidence,
            "duration": self.duration_seconds,
            "word_count": self.word_count,
            "segment_count": len(self.segments),
            "decoding": self.decoding,
            "engine_versions": self.engine_versions,
            "guards": self.guards,
        }
        if self.request_options is not None:
            values["request_options"] = self.request_options
        return values


class AsrAdapter(abc.ABC):
    """
    One speech-to-text engine. ``transcribe`` is given the path of the
    pipeline's 16 kHz mono PCM16 WAV and the forced language, and returns a
    valid AsrTranscription or raises an AsrError subclass. Adapters never
    download anything and never log transcript text.
    """

    #: Short engine name, stored as asr_metadata.engine
    engine: str = "unknown"

    @abc.abstractmethod
    def is_ready(self) -> bool:
        """True when transcription can run now (cheap; loads no model)."""

    @abc.abstractmethod
    def ensure_ready(self) -> None:
        """Raise the AsrError that explains why transcription cannot run."""

    @abc.abstractmethod
    async def transcribe(self, audio_path: str, *, language: str) -> AsrTranscription:
        """Transcribe ``audio_path`` in ``language`` ("hi" or "en")."""


# --- Validation -----------------------------------------------------------------

TIME_TOLERANCE = 1e-6


def validate_transcription(result: AsrTranscription) -> AsrTranscription:
    """
    Check the invariants listed in the module docstring. Raises AsrEngineError
    (never with any text in it) when one does not hold; returns ``result``.
    """
    try:
        _check(result)
    except AssertionError:
        raise AsrEngineError(cause="InvalidTranscription") from None
    return result


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check(result: AsrTranscription) -> None:
    assert isinstance(result, AsrTranscription)
    assert result.language in ASR_LANGUAGES
    assert _finite(result.duration_seconds) and result.duration_seconds > 0
    assert isinstance(result.text, str) and result.text.strip()
    assert result.segments
    duration = result.duration_seconds + TIME_TOLERANCE
    previous_segment = None
    previous_word = None
    for expected_index, segment in enumerate(result.segments):
        assert segment.index == expected_index
        assert segment.text and segment.text == segment.text.strip()
        assert result.text[segment.char_start:segment.char_end] == segment.text
        if previous_segment is None:
            assert segment.char_start == 0
        else:
            assert segment.char_start == previous_segment.char_end + 1
            assert result.text[previous_segment.char_end] == " "
            assert segment.start >= previous_segment.start
        assert _finite(segment.start) and _finite(segment.end)
        assert 0 <= segment.start <= segment.end <= duration
        for word in segment.words:
            assert word.text and word.text == word.text.strip()
            assert result.text[word.char_start:word.char_end] == word.text
            assert segment.char_start <= word.char_start < word.char_end <= segment.char_end
            assert _finite(word.start) and _finite(word.end)
            assert segment.start <= word.start <= word.end <= segment.end
            if previous_word is not None:
                assert word.start >= previous_word.start
                assert word.char_start >= previous_word.char_end
            previous_word = word
        previous_segment = segment
    assert previous_segment.char_end == len(result.text)
