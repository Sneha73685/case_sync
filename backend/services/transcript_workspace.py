"""
Transcript Workspace (C9)
Timed segments of every transcript version, segment-wise corrections,
extraction staleness and byte ranges of the stored recording.

Nothing here stores or changes a transcript version or a segment: a
correction is stored by services.transcript_versions.create_correction,
and the database triggers keep every stored version and segment immutable.

Segments of a version
- ASR_ORIGINAL: the stored segments (0012_transcript_segments), exactly as
  stored. ``derived`` is false.
- HUMAN_CORRECTION: corrections store text only (segments may belong to an
  ASR_ORIGINAL version alone). Their segments are DERIVED on every read:
  the segments of the parent version are carried through the difference
  between the parent's text and the correction's text, version by version
  from version 1. Times always come from version 1 (they are times in the
  recording, which no correction changes); character offsets are recomputed
  into the version's own text, so ``text == version.text[char_start:char_end]``
  holds for every derived segment, the segments are in order and never
  overlap, and every non-whitespace character of the version lies in a
  segment. The derivation reads immutable rows only, so it gives the same
  result every time. ``derived`` is true.

  Text alone cannot always say which of two neighbouring segments a word
  added at their boundary belongs to ("A" + "B" -> "A x B" is the same text
  whether "x" was added to A or to B); such a word is shown with one of
  the two. Its words carry no per-word times (``words`` is empty).
- LEGACY_UNVERSIONED, or a version 1 without stored segments: no segments.
  The workspace shows the plain text.
"""

import re
from difflib import SequenceMatcher
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy.orm import Session

from models.models import (
    CasePerson, Entity, FIRDraft, PersonOrigin, Transcript, TranscriptOrigin, TranscriptSegment,
)
from services.transcript_versions import get_current_transcript, list_transcript_versions

SEGMENT_TEXT_MAX_LENGTH = 10000


class Segment(NamedTuple):
    index: int          # the index of the version-1 segment it descends from
    start: float        # seconds in the recording
    end: float
    char_start: int     # offsets into the version's own text
    char_end: int
    text: str
    flags: Optional[List[str]] = None


# --- Derivation -------------------------------------------------------------

_TOKEN = re.compile(r"\s+|\S+")


def _token_bounds(text: str) -> List[int]:
    """Start offset of every whitespace / non-whitespace run, plus len(text)."""
    return [m.start() for m in _TOKEN.finditer(text)] + [len(text)]


def _char_blocks(old: str, new: str) -> List[Tuple[str, int, int, int, int]]:
    """
    (tag, old_start, old_end, new_start, new_end) in characters, covering
    both texts in order. Compared token by token (word / whitespace runs),
    which keeps the comparison fast and edits whole words.
    """
    a, b = _token_bounds(old), _token_bounds(new)
    tokens_a = [old[a[i]:a[i + 1]] for i in range(len(a) - 1)]
    tokens_b = [new[b[j]:b[j + 1]] for j in range(len(b) - 1)]
    # Whitespace runs never anchor a match on their own (they would pair
    # unrelated words); they still extend a match of words next to them.
    matcher = SequenceMatcher(str.isspace, tokens_a, tokens_b, autojunk=False)
    return [(tag, a[i1], a[i2], b[j1], b[j2]) for tag, i1, i2, j1, j2 in matcher.get_opcodes()]


_WHITESPACE = re.compile(r"\s+")


def _map_offset(blocks, new: str, position: int, side: str) -> int:
    """
    Where ``position`` of the old text lies in the new text.

    - Inside an unchanged block it moves with the block.
    - At the start of a changed block (text inserted or replaced exactly
      here) it maps to the start of the block's new text; text left between
      two segments is handed to a neighbour by _cover() below.
    - Inside a changed block (a segment boundary that the change spans) it
      maps to the whitespace run of the new text nearest to the same
      relative position in the block: a segment end to the start of that
      run, a segment start to its end. Without whitespace the whole new
      text stays with the earlier segment.
    """
    for tag, o1, o2, n1, n2 in blocks:
        if tag == "equal" and o1 <= position <= o2:
            return n1 + (position - o1)
        if tag != "equal" and position == o1:
            return n1
        if tag != "equal" and o1 < position < o2:
            runs = [(n1 + m.start(), n1 + m.end()) for m in _WHITESPACE.finditer(new[n1:n2])]
            if not runs:
                return n2
            target = n1 + (position - o1) * (n2 - n1) / (o2 - o1)
            run_start, run_end = min(
                runs, key=lambda run: min(abs(run[0] - target), abs(run[1] - target)))
            return run_end if side == "start" else run_start
    return blocks[-1][4] if blocks else 0


def _strip_span(text: str, start: int, end: int) -> Tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _cover(text: str, spans: List[List[int]]) -> None:
    """
    Make ``spans`` ordered and non-overlapping, and give every
    non-whitespace character outside all spans to the nearest earlier span
    (text before the first span goes to the first span).
    """
    previous_end = 0
    for span in spans:
        span[0] = max(span[0], previous_end)
        span[1] = max(span[1], span[0])
        previous_end = span[1]
    if not spans:
        return
    for k, span in enumerate(spans):
        following = spans[k + 1][0] if k + 1 < len(spans) else len(text)
        gap = text[span[1]:following]
        if gap.strip():
            span[1] += len(gap.rstrip())
    lead = text[:spans[0][0]]
    if lead.strip():
        spans[0][0] = len(lead) - len(lead.lstrip())


def carry_segments(parent_text: str, parent: Sequence[Segment], child_text: str) -> List[Segment]:
    """The segments of ``parent`` carried into ``child_text`` (see module docstring)."""
    if not parent:
        return []
    blocks = _char_blocks(parent_text, child_text)
    spans = [[_map_offset(blocks, child_text, s.char_start, "start"),
              _map_offset(blocks, child_text, s.char_end, "end")]
             for s in parent]
    _cover(child_text, spans)
    carried = []
    for segment, (start, end) in zip(parent, spans):
        start, end = _strip_span(child_text, start, end)
        if end <= start:
            continue  # all of its text was removed
        carried.append(segment._replace(char_start=start, char_end=end,
                                        text=child_text[start:end]))
    return carried


def _stored_segments(version: Transcript) -> List[Segment]:
    return [
        Segment(index=s.segment_index, start=s.start_seconds, end=s.end_seconds,
                char_start=s.char_start, char_end=s.char_end, text=s.text,
                flags=list(s.flags) if s.flags else None)
        for s in version.segments
    ]


def segments_by_version(versions: Sequence[Transcript]) -> Dict[int, List[Segment]]:
    """
    Segments of every version of one case, keyed by version number.
    ``versions`` are all versions of the case, oldest first.
    """
    result: Dict[int, List[Segment]] = {}
    by_id = {v.id: v for v in versions}
    for version in versions:
        if version.origin == TranscriptOrigin.HUMAN_CORRECTION:
            parent = by_id.get(version.parent_version_id)
            parent_segments = result.get(parent.version_number, []) if parent else []
            result[version.version_number] = (
                carry_segments(parent.text, parent_segments, version.text) if parent else [])
        elif version.origin == TranscriptOrigin.ASR_ORIGINAL:
            result[version.version_number] = _stored_segments(version)
        else:
            result[version.version_number] = []
    return result


def version_segments(db: Session, case_id: UUID, version_number: int) -> Optional[List[Segment]]:
    """The segments of one version; None when the version does not exist."""
    versions = [v for v in list_transcript_versions(db, case_id)
                if v.version_number <= version_number]
    if not versions or versions[-1].version_number != version_number:
        return None
    return segments_by_version(versions)[version_number]


# --- Segment-wise corrections ----------------------------------------------

def segment_edit_problem(segments: Sequence[Segment],
                         edits: Sequence[Tuple[int, str]]) -> Optional[str]:
    """
    Why ``edits`` cannot be applied to a version with ``segments`` (a
    message safe to show), or None when they can.
    """
    if not segments:
        return "This transcript version has no timed segments to edit."
    known = {s.index for s in segments}
    seen = set()
    for index, new_text in edits:
        if index not in known:
            return f"Segment {index} is not a segment of this version."
        if index in seen:
            return f"Segment {index} is edited more than once."
        seen.add(index)
        if not new_text.strip():
            return f"The text of segment {index} must not be blank."
        if len(new_text) > SEGMENT_TEXT_MAX_LENGTH:
            return (f"The text of segment {index} is longer than "
                    f"{SEGMENT_TEXT_MAX_LENGTH} characters.")
    return None


def splice_segment_edits(text: str, segments: Sequence[Segment],
                         edits: Sequence[Tuple[int, str]]) -> str:
    """
    ``text`` with the text of each edited segment replaced. ``edits`` are
    (segment index, new text) pairs, already accepted by
    segment_edit_problem(); every other character of ``text`` (other
    segments and the spaces between them) is kept exactly.
    """
    problem = segment_edit_problem(segments, edits)
    if problem is not None:
        raise ValueError(problem)
    by_index = {s.index: s for s in segments}
    for index, new_text in sorted(edits, key=lambda e: by_index[e[0]].char_start, reverse=True):
        segment = by_index[index]
        text = text[:segment.char_start] + new_text + text[segment.char_end:]
    return text


# --- Extraction staleness ----------------------------------------------------

class SourceState(NamedTuple):
    exists: bool
    source_version: Optional[int]   # None: no result, or its source is unknown
    stale: bool                     # made from a known, older version


def _state(versions_by_id: Dict[UUID, int], current_id: UUID, present: bool,
           source_ids: Sequence[Optional[UUID]]) -> SourceState:
    if not present:
        return SourceState(False, None, False)
    known = [i for i in source_ids if i is not None]
    stale = any(i != current_id for i in known)
    numbers = [versions_by_id.get(i) for i in known]
    numbers = [n for n in numbers if n is not None]
    return SourceState(True, min(numbers) if numbers else None, stale)


def extraction_staleness(db: Session, case_id: UUID) -> Optional[Dict]:
    """
    Whether the case's extraction results or FIR draft were made from a
    transcript version other than the current one. Decided by the stored
    transcript version identifiers (source_transcript_id /
    extracted_from_transcript_id) compared with the current version's id:
    never by time or by text. A result whose source is unknown (NULL,
    from before provenance was recorded) is not reported as stale here.
    None when the case has no transcript.
    """
    current = get_current_transcript(db, case_id)
    if current is None:
        return None
    versions_by_id = dict(
        db.query(Transcript.id, Transcript.version_number)
        .filter(Transcript.case_id == case_id).all())

    entity = db.query(Entity).filter(Entity.case_id == case_id).first()
    draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_id).first()
    people = [row[0] for row in db.query(CasePerson.extracted_from_transcript_id).filter(
        CasePerson.case_id == case_id,
        CasePerson.origin == PersonOrigin.EXTRACTED.value).all()]

    parts = {
        "entities": _state(versions_by_id, current.id, entity is not None,
                           [entity.source_transcript_id] if entity else []),
        "fir_draft": _state(versions_by_id, current.id, draft is not None,
                            [draft.source_transcript_id] if draft else []),
        "people": _state(versions_by_id, current.id, bool(people), people),
    }
    return {
        "current_version": current.version_number,
        "stale": any(part.stale for part in parts.values()),
        **{name: part._asdict() for name, part in parts.items()},
    }


# --- Byte ranges of the stored recording ------------------------------------

class RangeNotSatisfiable(Exception):
    """The Range header asks only for bytes beyond the end of the file (HTTP 416)."""


_RANGE = re.compile(r"\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*")


def parse_byte_range(header: Optional[str], size: int) -> Optional[Tuple[int, int]]:
    """
    The (first, last) byte positions, inclusive, requested by a Range header
    (RFC 9110 section 14), or None to answer with the whole file.

    - None is returned for a missing header, a unit other than bytes, a
      syntactically invalid range and a request for several ranges: a
      server may ignore any Range header (RFC 9110 14.2), and answering
      with the complete file (200) is always correct.
    - RangeNotSatisfiable is raised when the single range starts at or
      beyond the end of the file, or is a zero-length suffix ("-0"), or the
      file is empty: the answer is 416 with "Content-Range: bytes */size".
    """
    if header is None:
        return None
    match = _RANGE.fullmatch(header)
    if match is None:
        return None
    first, last = match.groups()
    if first == "" and last == "":
        return None
    if first == "":
        suffix = int(last)
        if suffix == 0 or size == 0:
            raise RangeNotSatisfiable()
        return max(size - suffix, 0), size - 1
    start = int(first)
    end = int(last) if last != "" else size - 1
    if last != "" and end < start:
        return None  # invalid: ignored
    if start >= size:
        raise RangeNotSatisfiable()
    return start, min(end, size - 1)
