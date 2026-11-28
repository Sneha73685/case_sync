"""
Evidence verification (C11).

Three independent checks used by field assembly (services/assemble.py):

1. verify_span(): is a candidate's quote really in the transcript, and
   where? Exact match at its offsets first, then the same after Unicode NFC
   normalisation, then a RapidFuzz search (score >= FUZZY_THRESHOLD) near
   the offsets to re-anchor it. Whatever matched, the evidence returned is
   ALWAYS an exact slice of the original transcript:

       evidence['quote'] == text[evidence['start']:evidence['end']]

   No evidence (None) when nothing reaches the threshold, when the span
   would be empty, when the fuzzy search finds more than one plausible
   passage (ambiguous: none is chosen), or when the span overlaps an
   Aadhaar-like number anywhere in the transcript (protected_spans(): the
   C10 detection run on the WHOLE transcript, so a quote holding only part
   of such a number is refused too).

2. recompute_*(): the field value is recomputed from the verified evidence
   by re-running the parsers on the transcript, never copied from the
   stored extraction. Range checks reject impossible values; a value that
   fails one is not repaired. For a fuzzy re-anchored span,
   meaning_kept() also requires that value to be the candidate's own value
   (read from the candidate's quote alone): re-anchoring may move a span,
   never change what it says.

3. audio_time(): where the evidence lies in the recording, from the
   existing timestamps only: word times for the ASR original (version 1),
   segment times for a corrected version, None when there are neither.
   No time is interpolated.

Nothing here reads or writes the database.
"""

import re
import unicodedata
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from rapidfuzz import fuzz

from services.complaint_values import _is_total, location_role, normalize_temporal
from services.extraction import rules

FUZZY_THRESHOLD = 90
# How far either side of the recorded offsets the fuzzy search looks
FUZZY_WINDOW = 40

Span = Tuple[int, int]


def nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value or "")


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or unicodedata.category(ch).startswith("M")


# ===================================================================== Aadhaar protection

def protected_spans(text: str) -> List[Span]:
    """
    [start, end) of every Aadhaar-like number in the WHOLE transcript, by
    the C10 rule (rules.find_aadhaar_numbers): the same numbers C10 masks,
    judged in their context (a keyword before them, the digit groups
    around them). The transcript itself is not changed.
    """
    return [(a['start'], a['end']) for a in rules.find_aadhaar_numbers(text or "")]


def overlaps_protected(start: int, end: int, protected: Sequence[Span]) -> bool:
    return any(s < end and start < e for s, e in protected)


def _trim(text: str, start: int, end: int) -> Span:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _evidence(text: str, start: int, end: int, match: str, score: float,
              protected: Sequence[Span]) -> Optional[Dict[str, Any]]:
    start, end = _trim(text, start, end)
    if start >= end:
        return None
    quote = text[start:end]
    # Touching any part of an Aadhaar-like number of the transcript, or
    # holding one by itself: never quoted
    if overlaps_protected(start, end, protected) or rules.contains_aadhaar(quote):
        return None
    return {'quote': quote, 'start': start, 'end': end, 'match': match, 'score': score}


# ===================================================================== span verification

def _fuzzy_passages(text: str, target: str, lo: int, hi: int, limit: int = 2) -> List[Tuple[int, int, float]]:
    """
    Up to ``limit`` separate whole-word passages of text[lo:hi] that score
    at least FUZZY_THRESHOLD against ``target``. The best passage is found
    first, then the text either side of it is searched again, so a second
    plausible passage (a repeated or near-identical phrase) is found too.
    """
    found: List[Tuple[int, int, float]] = []
    pending = [(lo, hi)]
    while pending and len(found) < limit:
        a, b = pending.pop()
        if b - a < len(target):
            continue
        alignment = fuzz.partial_ratio_alignment(target, text[a:b])
        if alignment is None or alignment.score < FUZZY_THRESHOLD:
            continue  # nothing in text[a:b] reaches the threshold
        s, e = a + alignment.dest_start, a + alignment.dest_end
        # Never cut a word in two: widen to whole words, then score the result
        while s > 0 and _is_word_char(text[s - 1]) and _is_word_char(text[s]):
            s -= 1
        while e < len(text) and _is_word_char(text[e]) and _is_word_char(text[e - 1]):
            e += 1
        s, e = _trim(text, s, e)
        if s < e:
            score = fuzz.ratio(target, nfc(text[s:e]))
            if score >= FUZZY_THRESHOLD:
                found.append((s, e, score))
        pending.extend([(a, s), (e, b)])
    return found


def verify_span(text: str, quote: Any, start: Any = None, end: Any = None, *,
                protected: Optional[Sequence[Span]] = None) -> Optional[Dict[str, Any]]:
    """
    Evidence for ``quote`` in ``text`` near [start, end), or None.
    ``match`` is 'exact', 'nfc' or 'fuzzy'; ``score`` is 100 for the first
    two and the RapidFuzz score of the final slice for 'fuzzy'. A fuzzy
    search that finds two or more plausible passages is ambiguous: None.
    ``protected`` is protected_spans(text), computed here when not given.
    """
    if not isinstance(text, str) or not isinstance(quote, str) or not quote.strip():
        return None
    if protected is None:
        protected = protected_spans(text)
    valid = (type(start) is int and type(end) is int and 0 <= start < end <= len(text))

    if valid and text[start:end] == quote:
        return _evidence(text, start, end, 'exact', 100.0, protected)
    if valid and nfc(text[start:end]) == nfc(quote):
        return _evidence(text, start, end, 'nfc', 100.0, protected)

    # Fuzzy re-anchoring: near the offsets when there are any, else anywhere
    lo = max(0, start - FUZZY_WINDOW) if valid else 0
    hi = min(len(text), end + FUZZY_WINDOW) if valid else len(text)
    passages = _fuzzy_passages(text, nfc(quote), lo, hi)
    if len(passages) != 1:
        return None  # nothing plausible, or ambiguous
    s, e, score = passages[0]
    return _evidence(text, s, e, 'fuzzy', score, protected)


# ===================================================================== re-anchored meaning

def _digits(value: str) -> str:
    return rules._ascii_digits(value or "")


def _same_text(a: str, b: str) -> bool:
    """Equal after NFC, case folding and collapsing whitespace."""
    def key(value):
        return " ".join(nfc(value).casefold().split())
    return key(a) == key(b)


def candidate_value(kind: str, quote: str) -> Any:
    """
    The value the candidate's own quote states, read from the quote alone
    (never from the stored extraction): 'phone' its normalized number,
    'date'/'time' its normalized reading, 'amount' its number. None when
    the quote alone does not state one. 'text' has no value of its own.
    """
    quote = (quote or "").strip()
    if kind == 'phone':
        found = [m for m in rules.find_phone_numbers(quote) if m['start'] == 0 and m['end'] == len(quote)]
        return found[0]['normalized'] if found else None
    if kind in ('date', 'time'):
        reading = normalize_temporal(quote)
        return reading['normalized'] if reading and reading['kind'] == kind else None
    if kind == 'amount':
        value = rules._roman_value(quote)  # digits, Devanagari and romanised number words
        return None if value is None else (int(value) if float(value).is_integer() else value)
    return None


def meaning_kept(kind: str, candidate_quote: str, evidence_quote: str, value: Any) -> bool:
    """
    True when a re-anchored span still says what the candidate said.
    ``value`` is the value recomputed from the evidence; ``kind`` is 'text'
    (names, places, relative-date words: the words must be the same after
    NFC, case and spacing), 'phone', 'date', 'time' or 'amount' (the
    candidate's own value must equal ``value``). Every kind also needs the
    same digits in the same order, so no digit can change in re-anchoring.
    """
    if not isinstance(candidate_quote, str) or _digits(candidate_quote) != _digits(evidence_quote):
        return False
    if kind == 'text':
        return _same_text(candidate_quote, evidence_quote)
    if kind in ('phone', 'date', 'time', 'amount'):
        own = candidate_value(kind, candidate_quote)
        return own is not None and own == value
    return False


# ===================================================================== recompute + range checks
# Each returns {'value': ..., 'warnings': [...]} for a supported value, or
# {'value': None, 'rejected': reason} when the evidence does not support one.

def _rejected(reason: str) -> Dict[str, Any]:
    return {'value': None, 'rejected': reason}


def recompute_self_identified_name(text: str, start: int, end: int) -> Dict[str, Any]:
    """A name only where the self-identification rule finds it now."""
    spans = {(m['start'], m['end']) for m in rules.find_complainant_names(text)}
    if (start, end) not in spans:
        return _rejected('not_self_identified')
    return {'value': text[start:end], 'warnings': []}


def recompute_phone(text: str, start: int, end: int) -> Dict[str, Any]:
    """The number read again from the quote; it must have 10 national digits."""
    quote = text[start:end]
    found = [m for m in rules.find_phone_numbers(quote) if m['start'] == 0 and m['end'] == len(quote)]
    if not found:
        return _rejected('not_a_phone_number')
    normalized = found[0]['normalized']
    national = normalized[3:] if normalized.startswith('+91') else normalized.lstrip('0')
    if not re.fullmatch(r"[0-9]{10}", national):
        return _rejected('phone_not_10_digits')
    # Whose number it is is never established by the transcript alone
    return {'value': normalized, 'warnings': ['phone_owner_unconfirmed']}


def recompute_place(text: str, start: int, end: int, role: str) -> Dict[str, Any]:
    """A place only when the words around it now give it exactly ``role``."""
    if location_role(text, start, end) != role:
        return _rejected('role_not_explicit')
    return {'value': text[start:end], 'warnings': []}


def _upload_warnings(value: date, upload_date: Optional[date]) -> List[str]:
    return ['after_upload_date'] if upload_date is not None and value > upload_date else []


def recompute_date(text: str, start: int, end: int, upload_date: Optional[date] = None) -> Dict[str, Any]:
    """An absolute calendar date read again from the quote (ISO 8601)."""
    reading = normalize_temporal(text[start:end])
    if reading is None or reading['kind'] != 'date':
        return _rejected('not_a_date')
    if reading['normalized'] is None:
        return _rejected(reading['review'] or 'unreadable_date')
    try:
        value = date.fromisoformat(reading['normalized'])
    except ValueError:
        return _rejected('invalid_date')
    return {'value': value.isoformat(), 'warnings': _upload_warnings(value, upload_date)}


def recompute_time(text: str, start: int, end: int) -> Dict[str, Any]:
    """A clock time read again from the quote (24-hour HH:MM, 00:00 to 23:59)."""
    reading = normalize_temporal(text[start:end])
    if reading is None or reading['kind'] != 'time':
        return _rejected('not_a_time')
    if reading['normalized'] is None:
        return _rejected(reading['review'] or 'unreadable_time')
    match = re.fullmatch(r"([0-9]{2}):([0-9]{2})", reading['normalized'])
    if not match or not (0 <= int(match[1]) <= 23 and 0 <= int(match[2]) <= 59):
        return _rejected('invalid_time')
    return {'value': reading['normalized'], 'warnings': []}


def recompute_relative_date(text: str, start: int, end: int, recording_date: Optional[date],
                            upload_date: Optional[date] = None) -> Dict[str, Any]:
    """A relative date inferred again, only against an explicit recording date."""
    if recording_date is None:
        return _rejected('no_recording_date')
    inference = rules.resolve_relative(text, start, end, recording_date)
    if inference['inferred_date'] is None:
        return _rejected(inference['inference_review'] or 'not_inferred')
    value = date.fromisoformat(inference['inferred_date'])
    warnings = _upload_warnings(value, upload_date)
    if inference['inference_review']:
        warnings.append(inference['inference_review'])
    return {'value': value.isoformat(), 'warnings': warnings}


def recompute_total_amount(text: str, start: int, end: int) -> Dict[str, Any]:
    """An amount the informant states as a total, read again (rupees, > 0)."""
    found = [m for m in rules.find_amounts(text) if (m['start'], m['end']) == (start, end)]
    if not found:
        return _rejected('not_an_amount')
    if not _is_total(text, {'start': start, 'end': end}):
        return _rejected('not_a_stated_total')
    value = found[0]['normalized']
    if value is None:
        return _rejected(found[0]['review'] or 'unclear_number')
    if not value > 0:
        return _rejected('amount_not_positive')
    return {'value': value, 'warnings': ['approximate'] if found[0]['approximate'] else []}


# ===================================================================== audio times

def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def audio_time(start: int, end: int, *, words: Optional[Iterable[Dict[str, Any]]] = None,
               segments: Optional[Sequence[Any]] = None) -> Optional[Dict[str, Any]]:
    """
    Recording time of text[start:end]: from the words overlapping it
    (``precision`` 'word'; ASR original only), else from the segments
    overlapping it (``precision`` 'segment'), else None. ``words`` are
    words_json entries {char_start, char_end, start, end}; ``segments``
    have char_start, char_end, start, end attributes.
    """
    hits = [w for w in (words or [])
            if isinstance(w, dict) and type(w.get('char_start')) is int and type(w.get('char_end')) is int
            and w['char_start'] < end and start < w['char_end']
            and _number(w.get('start')) and _number(w.get('end'))]
    if hits:
        return {'start': min(w['start'] for w in hits), 'end': max(w['end'] for w in hits),
                'precision': 'word'}
    hits = [s for s in (segments or []) if s.char_start < end and start < s.char_end]
    if hits:
        return {'start': min(s.start for s in hits), 'end': max(s.end for s in hits),
                'precision': 'segment'}
    return None


def to_date(value: Optional[datetime]) -> Optional[date]:
    return value.date() if isinstance(value, datetime) else None
