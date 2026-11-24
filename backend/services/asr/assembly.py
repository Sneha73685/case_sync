"""
From an engine's raw segments to a validated AsrTranscription (C8).

Shared by every adapter, so the guards, timestamps and character offsets
behave the same whichever engine produced the output.

Steps, in order:
1. Text: every word (or, without words, the segment text) is Unicode NFC
   normalised. Spacing is the engine's own; nothing else is changed.
2. Timestamps: clamped into [0, audio duration]; end >= start; start times
   never decrease (a word or segment starting before the previous one is
   moved to the previous start). Every adjustment is counted.
3. Guards (below). They never remove a segment that contains speech
   content. Every change is counted in the guard report, stored with
   revision 1, and flagged on the affected segment.
4. Text and offsets: the transcript is the segment texts joined by one
   space. Each segment and word records [char_start, char_end) into it;
   text[char_start:char_end] is exactly its text, by construction and by
   validate_transcription().

Guards
- Repetition: a run of at least REPETITION_MIN_RUN consecutive identical
  n-grams (1 <= n <= REPETITION_MAX_NGRAM words, compared case-folded and
  without punctuation) is the typical Whisper decoding loop. The run is cut
  back to its first REPETITION_KEEP occurrences, so the words themselves are
  still in the transcript; the segment is flagged ``repetition_trimmed``.
  Shorter runs ("नहीं नहीं नहीं", or a phrase said five times) are kept as
  they are. A segment identical to the one before it is only flagged
  (``repeats_previous_segment``), never dropped: people do repeat themselves.
- No speech: faster-whisper already skips a window whose no-speech
  probability is above ``no_speech_threshold`` *and* whose average log
  probability is below ``log_prob_threshold``. Anything it kept is kept
  here. A segment is only flagged: ``possible_no_speech`` (no-speech
  probability above the threshold), ``low_confidence`` (average log
  probability below the threshold) or ``high_compression`` (compression
  ratio above the threshold). The only segments dropped are those with no
  letter or digit at all (empty, or punctuation only): they hold no speech
  content to lose. If nothing with content remains, the result is
  ``asr_empty``.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from services.asr.base import AsrSegment, AsrTranscription, AsrWord, validate_transcription
from services.asr.errors import AsrEmptyError

# Repetition guard
REPETITION_MIN_RUN = 6     # consecutive repeats of one n-gram that count as a loop
REPETITION_KEEP = 3        # occurrences kept from such a run
REPETITION_MAX_NGRAM = 8   # longest n-gram (in words) checked

# Flag thresholds: faster-whisper's own defaults (ADR-001)
NO_SPEECH_THRESHOLD = 0.6
LOG_PROB_THRESHOLD = -1.0
COMPRESSION_RATIO_THRESHOLD = 2.4

GUARD_SETTINGS = {
    "repetition_min_run": REPETITION_MIN_RUN,
    "repetition_keep": REPETITION_KEEP,
    "repetition_max_ngram": REPETITION_MAX_NGRAM,
    "no_speech_threshold": NO_SPEECH_THRESHOLD,
    "log_prob_threshold": LOG_PROB_THRESHOLD,
    "compression_ratio_threshold": COMPRESSION_RATIO_THRESHOLD,
}

FLAG_REPETITION_TRIMMED = "repetition_trimmed"
FLAG_REPEATS_PREVIOUS = "repeats_previous_segment"
FLAG_POSSIBLE_NO_SPEECH = "possible_no_speech"
FLAG_LOW_CONFIDENCE = "low_confidence"
FLAG_HIGH_COMPRESSION = "high_compression"
FLAG_TIMESTAMPS_ADJUSTED = "timestamps_adjusted"


@dataclass
class RawWord:
    """A word as the engine reports it, with its own spacing (e.g. " शिकायत")."""
    text: str
    start: float
    end: float
    probability: Optional[float] = None


@dataclass
class RawSegment:
    text: str
    start: float
    end: float
    words: List[RawWord] = field(default_factory=list)
    avg_logprob: Optional[float] = None
    no_speech_prob: Optional[float] = None
    compression_ratio: Optional[float] = None


# --- Helpers ----------------------------------------------------------------------

_PUNCTUATION = re.compile(r"[\W_]+", re.UNICODE)


def _token_key(token: str) -> str:
    """Case-folded, without punctuation: "नहीं," and "नहीं" compare equal."""
    return _PUNCTUATION.sub("", unicodedata.normalize("NFC", token).casefold())


def has_content(text: str) -> bool:
    """True when ``text`` has at least one letter, mark or digit."""
    return any(unicodedata.category(char)[0] in "LMN" for char in text)


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _number(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if value == value and value not in (float("inf"), float("-inf")) else None


# --- Repetition ---------------------------------------------------------------------

def trim_repetition_loops(keys: Sequence[str]) -> Tuple[List[int], int]:
    """
    Indexes of the tokens to keep, and how many were removed. A run of at
    least REPETITION_MIN_RUN consecutive identical n-grams is cut back to its
    first REPETITION_KEEP occurrences. Shorter runs are untouched. Pure:
    used for words and, without words, for whitespace tokens.
    """
    count = len(keys)
    keep = [True] * count
    position = 0
    while position < count:
        trimmed = False
        for size in range(1, REPETITION_MAX_NGRAM + 1):
            if position + size * REPETITION_MIN_RUN > count:
                break
            gram = keys[position:position + size]
            if not any(gram):
                continue
            repeats = 1
            while keys[position + repeats * size:position + (repeats + 1) * size] == gram:
                repeats += 1
            if repeats >= REPETITION_MIN_RUN:
                for index in range(position + REPETITION_KEEP * size, position + repeats * size):
                    keep[index] = False
                position += repeats * size
                trimmed = True
                break
        if not trimmed:
            position += 1
    kept = [index for index in range(count) if keep[index]]
    return kept, count - len(kept)


# --- Assembly -----------------------------------------------------------------------

@dataclass
class _Piece:
    """One word of a segment, before offsets: its spacing and its content."""
    leading: str
    content: str
    start: float
    end: float
    probability: Optional[float]


def _pieces_from_words(words: Sequence[RawWord]) -> List[_Piece]:
    pieces = []
    for word in words:
        raw = unicodedata.normalize("NFC", word.text or "")
        content = raw.strip()
        if not content:
            continue
        leading = " " if raw[:1].isspace() else ""
        start = _number(word.start)
        end = _number(word.end)
        pieces.append(_Piece(leading, content, 0.0 if start is None else start,
                             0.0 if end is None else end, _number(word.probability)))
    return pieces


def assemble_transcription(
    raw_segments: Sequence[RawSegment],
    *,
    duration_seconds: float,
    language: str,
    engine: str,
    model: str,
    model_revision: Optional[str] = None,
    decoding: Optional[Dict[str, Any]] = None,
    engine_versions: Optional[Dict[str, str]] = None,
    reported_language: Optional[str] = None,
    confidence: Optional[float] = None,
    request_options: Optional[Dict[str, Any]] = None,
    extra_guard_report: Optional[Dict[str, Any]] = None,
) -> AsrTranscription:
    """The validated transcription of ``raw_segments``; AsrEmptyError when no speech remains."""
    duration = float(duration_seconds)
    report = {
        **GUARD_SETTINGS,
        "segments_from_engine": len(raw_segments),
        "segments_dropped_without_content": 0,
        "segments_repetition_trimmed": 0,
        "words_removed_by_repetition_guard": 0,
        "segments_flagged": 0,
        "timestamps_adjusted": 0,
    }

    staged = []  # (pieces or None, plain text, raw segment, flags)
    previous_key = None
    for raw in raw_segments:
        flags: List[str] = []
        pieces = _pieces_from_words(raw.words) if raw.words else None
        if pieces is not None:
            kept, removed = trim_repetition_loops([_token_key(p.content) for p in pieces])
            if removed:
                pieces = [pieces[index] for index in kept]
            text = None
        else:
            tokens = unicodedata.normalize("NFC", raw.text or "").split()
            kept, removed = trim_repetition_loops([_token_key(t) for t in tokens])
            text = " ".join(tokens[index] for index in kept)
        if removed:
            flags.append(FLAG_REPETITION_TRIMMED)
            report["segments_repetition_trimmed"] += 1
            report["words_removed_by_repetition_guard"] += removed

        content = " ".join(p.content for p in pieces) if pieces is not None else text
        if not content or not has_content(content):
            report["segments_dropped_without_content"] += 1
            continue

        key = " ".join(filter(None, (_token_key(t) for t in content.split())))
        if key and key == previous_key:
            flags.append(FLAG_REPEATS_PREVIOUS)
        previous_key = key

        no_speech = _number(raw.no_speech_prob)
        logprob = _number(raw.avg_logprob)
        compression = _number(raw.compression_ratio)
        if no_speech is not None and no_speech > NO_SPEECH_THRESHOLD:
            flags.append(FLAG_POSSIBLE_NO_SPEECH)
        if logprob is not None and logprob < LOG_PROB_THRESHOLD:
            flags.append(FLAG_LOW_CONFIDENCE)
        if compression is not None and compression > COMPRESSION_RATIO_THRESHOLD:
            flags.append(FLAG_HIGH_COMPRESSION)
        staged.append((pieces, text, raw, flags, (logprob, no_speech, compression)))

    if not staged:
        raise AsrEmptyError()

    # Text, offsets and timestamps
    parts: List[str] = []
    cursor = 0
    segments: List[AsrSegment] = []
    previous_segment_start = 0.0
    previous_word_start = 0.0
    for index, (pieces, text, raw, flags, (logprob, no_speech, compression)) in enumerate(staged):
        if index:
            parts.append(" ")
            cursor += 1
        segment_char_start = cursor
        adjusted = 0
        words: List[AsrWord] = []
        if pieces is not None:
            for position, piece in enumerate(pieces):
                if position and piece.leading:
                    parts.append(piece.leading)
                    cursor += len(piece.leading)
                start = _clamp(piece.start, 0.0, duration)
                end = _clamp(piece.end, 0.0, duration)
                if start < previous_word_start:
                    start = previous_word_start
                if end < start:
                    end = start
                if (start, end) != (piece.start, piece.end):
                    adjusted += 1
                previous_word_start = start
                words.append(AsrWord(text=piece.content, start=start, end=end,
                                     char_start=cursor, char_end=cursor + len(piece.content),
                                     probability=piece.probability))
                parts.append(piece.content)
                cursor += len(piece.content)
        else:
            parts.append(text)
            cursor += len(text)
        segment_text = "".join(parts)[segment_char_start:cursor]

        raw_start = _number(raw.start)
        raw_end = _number(raw.end)
        start = _clamp(0.0 if raw_start is None else raw_start, 0.0, duration)
        end = _clamp(0.0 if raw_end is None else raw_end, 0.0, duration)
        if (start, end) != (raw_start, raw_end):
            adjusted += 1  # missing or outside the recording
        if words:
            # The segment spans all of its words
            start = min(start, words[0].start)
            end = max(end, max(word.end for word in words))
        if start < previous_segment_start:
            adjusted += 1  # would start before the previous segment
            start = previous_segment_start
            if words and words[0].start < start:
                # Words never start before their segment
                words = [w if w.start >= start else AsrWord(
                    text=w.text, start=start, end=max(w.end, start), char_start=w.char_start,
                    char_end=w.char_end, probability=w.probability) for w in words]
        if end < start:
            end = start
        previous_segment_start = start
        if adjusted:
            report["timestamps_adjusted"] += adjusted
            flags = flags + [FLAG_TIMESTAMPS_ADJUSTED]
        if flags:
            report["segments_flagged"] += 1

        segments.append(AsrSegment(
            index=len(segments), text=segment_text, start=start, end=end,
            char_start=segment_char_start, char_end=cursor, words=tuple(words),
            avg_logprob=logprob, no_speech_prob=no_speech, compression_ratio=compression,
            flags=tuple(flags),
        ))

    if extra_guard_report:
        report.update(extra_guard_report)

    return validate_transcription(AsrTranscription(
        text="".join(parts), language=language, duration_seconds=duration,
        segments=tuple(segments), engine=engine, model=model, model_revision=model_revision,
        decoding=dict(decoding or {}), engine_versions=dict(engine_versions or {}),
        guards=report, reported_language=reported_language, confidence=confidence,
        request_options=request_options,
    ))
