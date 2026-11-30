"""
Case People: staleness, confirmation currency and API representation.

Rules (the only place they are decided):
- An EXTRACTED person is stale unless ``extracted_from_transcript_id`` is
  the current transcript version of its case. Extraction staleness does
  not apply to OFFICER_ADDED people: they are never reported stale.
- A confirmation is current only when ``confirmed_against_transcript_id``
  is the current transcript version. NULL is unconfirmed; an older version
  is a stale confirmation, which is kept, never erased.
- Roles are independent of both.

Only stored values are used. No transcript text is returned (the source
version's text is read only to check that a span lies in it).

EXTRACTED means produced by the AI extraction: a name is imported as an
EXTRACTED person only when an AI-produced person-name span in the stored
``raw_entities`` backs it (``ai_backed_names``). A ``person_names`` entry an
officer typed or changed (PUT /api/ner/entities edits ``person_names`` but
never ``raw_entities``) is not backed and is reported as unverified.
"""

from collections import Counter
from typing import Any, List, Optional, Tuple
from uuid import UUID

from sqlalchemy.orm import Session, selectinload

from models.models import CasePerson, IdentityAssurance, PersonOrigin, PersonRole, Transcript
from schemas.schemas import PersonResponse

_ROLE_ORDER = {role.value: index for index, role in enumerate(PersonRole)}


def current_transcript_id(db: Session, case_id: UUID) -> Optional[UUID]:
    """Id of the current (highest-numbered) transcript version, without its text."""
    return (
        db.query(Transcript.id)
        .filter(Transcript.case_id == case_id)
        .order_by(Transcript.version_number.desc())
        .limit(1)
        .scalar()
    )


def person_response(person: CasePerson, current_id: Optional[UUID]) -> PersonResponse:
    """API representation, given the current transcript version id of the case."""
    extracted = person.origin == PersonOrigin.EXTRACTED.value
    source = person.extracted_from_transcript_id
    confirmed_against = person.confirmed_against_transcript_id
    return PersonResponse(
        id=person.id,
        case_id=person.case_id,
        name=person.name,
        origin=person.origin,
        extracted_from_transcript_id=source,
        roles=sorted((r.role for r in person.roles), key=_ROLE_ORDER.__getitem__),
        confirmed_against_transcript_id=confirmed_against,
        confirmed_at=person.confirmed_at,
        confirmed_by_label=person.confirmed_by_label,
        confirmed_by_identity_assurance=(
            IdentityAssurance.UNAUTHENTICATED if confirmed_against is not None else None),
        is_confirmation_current=(
            confirmed_against is not None and current_id is not None
            and confirmed_against == current_id),
        is_stale=extracted and (source is None or current_id is None or source != current_id),
        created_at=person.created_at,
        updated_at=person.updated_at,
    )


def people_query(db: Session, case_id: UUID):
    """People of a case, oldest first, with their roles loaded in one more query."""
    return (
        db.query(CasePerson)
        .options(selectinload(CasePerson.roles))
        .filter(CasePerson.case_id == case_id)
        .order_by(CasePerson.created_at, CasePerson.id)
    )


# The model entity types the extraction service promotes into person_names
# (services/extraction/ner.py, MODEL_TYPE_CATEGORY).
MODEL_PERSON_TYPES = frozenset({"PER", "PERSON", "B-PER", "I-PER"})


def _is_ai_person_span(span: Any, transcript_text: str) -> bool:
    """
    True for a span the extraction service itself produced as a person name,
    lying exactly in ``transcript_text``:

    - regex output: ``source`` "regex" and ``entity_group`` "PER";
    - model output: ``source`` "model", ``promoted`` exactly True, and a
      person type in ``entity_group`` (or ``entity``), as the service reads it.

    Model output that was not promoted (low confidence, a fragment, another
    type), any other source, and any span whose offsets do not locate
    exactly its word in the text do not qualify.
    """
    if not isinstance(span, dict):
        return False
    word, start, end = span.get("word"), span.get("start"), span.get("end")
    if not isinstance(word, str) or not word:
        return False
    if type(start) is not int or type(end) is not int:  # excludes bool
        return False
    if not (0 <= start < end <= len(transcript_text)) or transcript_text[start:end] != word:
        return False
    source = span.get("source")
    if source == "regex":
        return span.get("entity_group") == "PER"
    if source == "model":
        entity_type = span.get("entity_group", span.get("entity", ""))
        return span.get("promoted") is True and entity_type in MODEL_PERSON_TYPES
    return False


def ai_backed_names(raw_entities: Any, transcript_text: str) -> Counter:
    """
    The person names the AI extraction produced, as a multiset that backs
    ``person_names`` entries.

    The extraction service lists each name it produces once (it
    de-duplicates names, whether one or several spans found them), so each
    distinct backed name can back ONE entry. A second equal entry cannot
    have come from the extraction: it is not backed. Matching is exact
    string equality with the span text: no trimming or case folding.
    """
    spans = raw_entities if isinstance(raw_entities, list) else []
    return Counter({word: 1 for word in {
        span["word"] for span in spans if _is_ai_person_span(span, transcript_text)}})


def classify_extracted_names(entries: Any, raw_entities: Any, transcript_text: str,
                             clean) -> Tuple[List[str], int, int]:
    """
    Split stored ``person_names`` entries, in order, into names to import as
    EXTRACTED, the number skipped (not a usable name: ``clean`` raises
    ValueError) and the number unverified (usable, but not backed by an
    AI-produced span, or its backing already used by an earlier equal entry).
    """
    available = ai_backed_names(raw_entities, transcript_text)
    names, skipped, unverified = [], 0, 0
    for entry in entries if isinstance(entries, list) else []:
        try:
            name = clean(entry)
        except ValueError:
            skipped += 1
            continue
        if available[entry] > 0:
            available[entry] -= 1
            names.append(name)
        else:
            unverified += 1
    return names, skipped, unverified
