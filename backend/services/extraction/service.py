"""
The extraction service (C10): rules (services/extraction/rules.py) plus the
pretrained NER adapter (services/extraction/ner.py). Replaces
services/ner_service.py with the same result contract:

    {person_names, locations, dates, incident, raw_entities}

plus ``extractor_version`` (EXTRACTOR_VERSION below), stored with the result
as entities.extractor_version (C11.1) and nowhere else.

stored by services/entity_store.store_extraction. It extracts only: it
never approves, registers, assembles FIR fields or verifies evidence
(C11), and it never changes the transcript.

- Every value of person_names, locations and dates is the word of a
  mention in raw_entities, and every mention satisfies the offset
  convention of rules.py (``text[start:end] == word``; an Aadhaar-like
  number is masked instead).
- Phone numbers, vehicle registrations, amounts and Aadhaar-like numbers
  appear in raw_entities only.
- Low-confidence model output is recorded but not promoted.
- Overlapping place matches become one value (the longest); the others are
  kept with 'superseded_by'. Each place records its 'role' (residence,
  incident or None) from the words around it. Dates contained in a longer
  date are dropped from ``dates`` the same way.
- Aadhaar safety: an Aadhaar-like number appears in the output only
  masked. Any other mention overlapping one is dropped, ``incident`` (the
  transcript wording) is masked, and every other string is masked before
  the result is returned.

Known limitation (unchanged): person_names, locations and dates are
de-duplicated by exact string, so two people with the same name become one
person_names entry (raw_entities keeps every span).
"""

from datetime import date
from typing import Any, Dict, List, Optional

from services.complaint_values import location_role
from services.extraction import rules
from services.extraction.ner import MODEL_TYPE_CATEGORY, convert_numpy_types, pretrained_ner

_REGEX_CATEGORY = {'PER': 'person_names', 'LOC': 'locations', 'DATE': 'dates'}

# The extractor this module is. Every result carries it as
# ``extractor_version`` and services/entity_store stores it with the result
# (entities.extractor_version), so a stored extraction says which extractor
# made it. Change it whenever the meaning of the result changes; field
# assembly (services/assemble.py) reads only the versions it supports.
EXTRACTOR_VERSION = 'c10-v1'


def _unique(items: List[str]) -> List[str]:
    return list(dict.fromkeys(items))


def _category(entry: Dict[str, Any]) -> Optional[str]:
    entity_type = entry.get('entity_group', entry.get('entity', ''))
    if entry.get('source') == 'model':
        return MODEL_TYPE_CATEGORY.get(entity_type)
    return _REGEX_CATEGORY.get(entity_type)


def _drop_overlapping(spans: List[Dict[str, Any]], contained_only: bool) -> List[Dict[str, Any]]:
    """Keep the longest of overlapping spans (earliest on a tie). With
    contained_only, only spans inside a kept span are dropped."""
    kept: List[Dict[str, Any]] = []
    for span in sorted(spans, key=lambda s: (-(s['end'] - s['start']), s['start'])):
        def clashes(k):
            if contained_only:
                return k['start'] <= span['start'] and span['end'] <= k['end']
            return span['start'] < k['end'] and k['start'] < span['end']
        if not any(clashes(k) for k in kept):
            kept.append(span)
    return sorted(kept, key=lambda s: (s['start'], s['end']))


def _merged_values(text: str, raw_entities: List[Dict[str, Any]], category: str,
                   contained_only: bool) -> List[str]:
    """The values of one category from its usable spans (rule output and
    promoted model output); see the module docstring."""
    spans = []
    for entry in raw_entities:
        if _category(entry) != category:
            continue
        if entry.get('source') == 'model' and not entry.get('promoted'):
            continue
        if category == 'locations' and rules.is_bare_generic(entry['word']):
            entry['rejected'] = 'generic place word without a name or number'
            continue
        spans.append(entry)

    kept = _drop_overlapping(spans, contained_only)
    kept_ids = {id(k) for k in kept}
    for entry in spans:
        if id(entry) not in kept_ids:
            winner = next(k for k in kept if k['start'] < entry['end'] and entry['start'] < k['end'])
            entry['superseded_by'] = winner['word']
    if category == 'locations':
        for entry in kept:
            entry['role'] = location_role(text, entry['start'], entry['end'])
    return _unique([entry['word'] for entry in kept])


def _without_aadhaar_overlap(entries: List[Dict[str, Any]],
                             aadhaar: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Entries that do not overlap an Aadhaar-like number (any other reading
    of those digits, as a phone, amount, place or model entity, would carry
    them unmasked)."""
    def overlaps(entry):
        start, end = entry.get('start'), entry.get('end')
        if not isinstance(start, int) or not isinstance(end, int):
            return False
        return any(a['start'] < end and start < a['end'] for a in aadhaar)
    return [entry for entry in entries if not overlaps(entry)]


def _mask_strings(value: Any) -> Any:
    """Every string in ``value`` (recursively) with Aadhaar-like numbers masked."""
    if isinstance(value, str):
        return rules.mask_aadhaar_in_text(value)
    if isinstance(value, dict):
        return {key: _mask_strings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_strings(item) for item in value]
    return value


def _final_aadhaar_guard(result: Dict[str, Any]) -> Dict[str, Any]:
    """
    Last line of defence before the result leaves the service. A mention
    (offsets + word) whose word still contains an Aadhaar-like number is
    dropped, not altered, so the offset convention holds for every mention
    returned; list values containing one are dropped; every other string is
    masked.
    """
    kept = []
    for entry in result['raw_entities']:
        has_span = isinstance(entry.get('start'), int) and isinstance(entry.get('word'), str)
        if has_span and entry.get('entity_group') != 'AADHAAR' and rules.contains_aadhaar(entry['word']):
            continue
        kept.append(_mask_strings(entry))
    result['raw_entities'] = kept
    for key in ('person_names', 'locations', 'dates'):
        result[key] = [v for v in result[key] if not rules.contains_aadhaar(v)]
    result['incident'] = rules.mask_aadhaar_in_text(result['incident'])
    return result


class ExtractionService:
    """Rules + pretrained NER over one transcript version."""

    async def extract_entities(self, text: str, language: str = 'en',
                               recording_date: Optional[date] = None) -> Dict[str, Any]:
        """
        Extract mentions from ``text`` (the stored transcript, unchanged).

        ``language`` selects the Hindi place and name patterns ('hi').
        ``recording_date`` is the calendar date the recording was made;
        relative dates are inferred against it and only against it (None:
        they stay unresolved). Returns the result contract described in the
        module docstring.
        """
        text = text or ''

        aadhaar = rules.find_aadhaar_numbers(text)
        model_entries = _without_aadhaar_overlap(pretrained_ner.find(text, language), aadhaar)
        rule_entries = _without_aadhaar_overlap(
            rules.find_person_names(text, language)
            + rules.find_locations(text, language)
            + rules.find_dates_and_times(text, recording_date)
            + rules.find_amounts(text)
            + rules.find_phone_numbers(text)
            + rules.find_vehicle_registrations(text),
            aadhaar)
        raw_entities = (model_entries + rule_entries + aadhaar
                        + rules.find_amount_review_warnings(text))

        person_names = [e['word'] for e in model_entries
                        if e.get('promoted') and _category(e) == 'person_names']
        person_names += [e['word'] for e in rule_entries if e['entity_group'] == 'PER']

        result = {
            'person_names': _unique(person_names),
            'locations': _merged_values(text, raw_entities, 'locations', contained_only=False),
            'dates': _merged_values(text, raw_entities, 'dates', contained_only=True),
            # The complainant's own words, verbatim (trimmed), with
            # Aadhaar-like numbers masked: never summarised or cleaned.
            'incident': text.strip(),
            'raw_entities': raw_entities,
        }
        result = convert_numpy_types(_final_aadhaar_guard(result))
        result['extractor_version'] = EXTRACTOR_VERSION
        return result


extraction_service = ExtractionService()
