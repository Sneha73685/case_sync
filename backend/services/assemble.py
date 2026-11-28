"""
Field assembly (C11): the IIF-I fields of a case, each with a status, a
value and the evidence for it, assembled at READ time.

    assemble_fields(db, case_id) -> {'state', 'fields', 'unassigned_mentions', ...}

Read-only by design (decision D1): nothing is stored and no human-owned
value (registration columns, people and roles, entity records) is ever
written, so re-running extraction or assembly cannot overwrite a human
decision. Decisions made per field belong to C12.

Statuses
--------
extracted       one supported value found in the transcript, with evidence
inferred        one supported value inferred from the transcript (a relative
                date against an explicitly supplied recording date), with evidence
conflicting     two or more genuinely different supported values; no value
not_stated      the field is assessed by the extraction and nothing supports it
not_assessed    no extraction rule looks for this informant field: nothing is
                claimed about what the informant said
officer_entry   an officer must supply the value (police-record and legal
                fields), or an officer already has: a registration value, or a
                person an officer gave a role. Its value is that entry or None

Every 'extracted' or 'inferred' field has evidence whose quote equals
transcript[start:end] (services/verify.py). Values are recomputed from that
evidence, never copied from the stored extraction. No field is approved:
``requires_review`` is always true.

Mapping of C10 mentions (decision D4)
-------------------------------------
- PER marked self_identified (the self-identification rule) -> INF_NAME.
  A model or honorific PER never fills a field.
- PHONE -> INF_TEL_NO, always with the warning 'phone_owner_unconfirmed'.
- LOC whose surrounding words give an explicit role -> OCC_ADDRESS
  ('incident') or INF_ADDRESS ('residence').
- DATE: a readable absolute date -> OCC_DATE_FROM; a readable time ->
  OCC_TIME_FROM; a relative date -> OCC_DATE_FROM ('inferred') only when a
  recording date is supplied (none is stored today).
- AMOUNT stated as a total -> PROPERTY_TOTAL_VALUE. Separate amounts are
  not a conflict: they are listed, unassigned.
- VEHICLE, AADHAAR, ORG and anything else: no field.
A mention that is not a field candidate is listed in ``unassigned_mentions``
with the reason; an Aadhaar-like number only in its masked form.

Aadhaar protection (C11.1): the Aadhaar-like numbers of the WHOLE
transcript (the C10 rule, judged in context) are protected. A mention
touching one is never a candidate ('overlaps_aadhaar'), no evidence
touches one, and an unassigned mention's word never shows its digits.

Fuzzy re-anchoring (C11.1): a span found only by the fuzzy search fills a
field only when it says what the candidate said (verify.meaning_kept:
the same words for names, places and relative dates; the same value and
digits for phones, dates, times and amounts); otherwise the mention is
unassigned ('reanchored_value_differs'). Two plausible passages: no
evidence ('evidence_not_verified').

Officer overlay
---------------
Registration columns entered by an officer (cases.*) and the roles an
officer assigned (case_person_roles) are shown as the field's value with
status 'officer_entry' and origin 'officer'; the AI candidates stay listed
beside them. Two different officer values for one field are 'conflicting'.

Extractor provenance (C11.1)
----------------------------
A stored extraction is assembled only when ``entities.extractor_version``
is a supported version (SUPPORTED_EXTRACTOR_VERSIONS). A NULL version
(every row stored before 0013_extractor_version, including rows of the
extractor before C10, which did not look for phone numbers or
self-identified names and did not mask Aadhaar-like numbers) gives the
state 'reextract_required': re-extraction stores a new, versioned result.
Nothing is assembled from such a row, and nothing is written.

Known risk left for C12 (decision D2): names, places and dates an officer
typed into the entity record (PUT /api/ner/entities) carry no evidence and
are ignored here; re-running extraction (POST /api/ner/extract) still
replaces that record, edits included. C12 retires routes/ner.py.
"""

import re
import unicodedata
from datetime import date, timedelta
from typing import Any, Dict, List, NamedTuple, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from models.models import (
    Case, CasePerson, Entity, PersonRole, Transcript, TranscriptOrigin, TranscriptSegment,
)
from services import verify
from services.complaint_values import location_role, OCCURRENCE, RESIDENCE
from services.entity_provenance import is_stale_source
from services.extraction import EXTRACTOR_VERSION, rules
from services.transcript_workspace import version_segments

STATUSES = ('extracted', 'inferred', 'conflicting', 'not_stated', 'not_assessed', 'officer_entry')

STALE_EXTRACTION_MESSAGE = (
    "The extracted information was not extracted from the current transcript version "
    "(or its source is unknown). Re-extract it from the current transcript, then assemble "
    "the fields. Nothing was changed."
)

# Extractors whose stored result assembly can read (entities.extractor_version).
# NULL (every row stored before 0013_extractor_version, including rows of the
# extractor before C10) and any other value: re-extraction required.
SUPPORTED_EXTRACTOR_VERSIONS = frozenset({EXTRACTOR_VERSION})

REEXTRACTION_REQUIRED_MESSAGE = (
    "The extracted information was produced by an earlier or unknown extractor, which did "
    "not look for everything the fields are assembled from. Re-extract it from the current "
    "transcript, then assemble the fields. Nothing was changed."
)


class FieldSpec(NamedTuple):
    field_id: str
    item: str
    label: str
    source: str              # A informant; B police record; C officer legal/procedural
    assessed_by: Optional[str] = None   # the C10 mapping that fills it (class A only)


# IIF-I items 1 to 15 (docs/architecture/iif_i_field_specification.md, section 3).
# Left out: the signatures and the R.O.A.C. mark (physical acts, not data)
# and the 19 physical-description fields of the attachment to item 7.
FIELD_CATALOGUE = (
    FieldSpec('IIF1.01.DISTRICT', '1', 'District', 'B'),
    FieldSpec('IIF1.01.POLICE_STATION', '1', 'Police Station', 'B'),
    FieldSpec('IIF1.01.YEAR', '1', 'Year', 'B'),
    FieldSpec('IIF1.01.FIR_NO', '1', 'FIR No.', 'B'),
    FieldSpec('IIF1.01.FIR_DATE', '1', 'Dated', 'B'),
    FieldSpec('IIF1.02.ACT', '2', 'Act', 'C'),
    FieldSpec('IIF1.02.SECTIONS', '2', 'Sections', 'C'),
    FieldSpec('IIF1.02.OTHER_ACTS_SECTIONS', '2', 'Other Acts & Sections', 'C'),
    FieldSpec('IIF1.03A.OCC_DAY', '3(a)', 'Day of occurrence', 'A'),
    FieldSpec('IIF1.03A.OCC_DATE_FROM', '3(a)', 'Date from', 'A', 'date'),
    FieldSpec('IIF1.03A.OCC_DATE_TO', '3(a)', 'Date to', 'A'),
    FieldSpec('IIF1.03A.OCC_TIME_PERIOD', '3(a)', 'Time period', 'A'),
    FieldSpec('IIF1.03A.OCC_TIME_FROM', '3(a)', 'Time from', 'A', 'time'),
    FieldSpec('IIF1.03A.OCC_TIME_TO', '3(a)', 'Time to', 'A'),
    FieldSpec('IIF1.03B.INFO_RECEIVED_DATE', '3(b)', 'Information received at P.S.: Date', 'B'),
    FieldSpec('IIF1.03B.INFO_RECEIVED_TIME', '3(b)', 'Information received at P.S.: Time', 'B'),
    FieldSpec('IIF1.03C.GD_ENTRY_NO', '3(c)', 'General Diary entry no.', 'B'),
    FieldSpec('IIF1.03C.GD_TIME', '3(c)', 'General Diary time', 'B'),
    FieldSpec('IIF1.04.INFO_TYPE', '4', 'Type of information', 'B'),
    FieldSpec('IIF1.05A.DIRECTION_DISTANCE', '5(a)', 'Direction and distance from P.S.', 'B'),
    FieldSpec('IIF1.05A.BEAT_NO', '5(a)', 'Beat No.', 'B'),
    FieldSpec('IIF1.05B.OCC_ADDRESS', '5(b)', 'Address of place of occurrence', 'A', 'incident_place'),
    FieldSpec('IIF1.05C.OUTSIDE_PS_NAME', '5(c)', 'Name of P.S. (if outside limits)', 'C'),
    FieldSpec('IIF1.05C.OUTSIDE_DISTRICT', '5(c)', 'District (if outside limits)', 'C'),
    FieldSpec('IIF1.06A.INF_NAME', '6(a)', 'Name of complainant/informant', 'A', 'self_identified_name'),
    FieldSpec('IIF1.06B.INF_RELATIVE_NAME', '6(b)', "Father's/Husband's name", 'A'),
    FieldSpec('IIF1.06C.INF_DOB_YEAR', '6(c)', 'Date/Year of birth', 'A'),
    FieldSpec('IIF1.06D.INF_NATIONALITY', '6(d)', 'Nationality', 'A'),
    FieldSpec('IIF1.06E.INF_PASSPORT_NO', '6(e)', 'Passport No.', 'A'),
    FieldSpec('IIF1.06E.INF_PASSPORT_ISSUE_DATE', '6(e)', 'Passport date of issue', 'A'),
    FieldSpec('IIF1.06E.INF_PASSPORT_ISSUE_PLACE', '6(e)', 'Passport place of issue', 'A'),
    FieldSpec('IIF1.06F.INF_OCCUPATION', '6(f)', 'Occupation', 'A'),
    FieldSpec('IIF1.06G.INF_ADDRESS', '6(g)', 'Address of complainant/informant', 'A', 'residence_place'),
    FieldSpec('IIF1.06H.INF_TEL_NO', '6(h)', 'Telephone No.', 'A', 'phone'),
    FieldSpec('IIF1.07.ACCUSED_DETAILS', '7', 'Details of known/suspected/unknown accused', 'A'),
    FieldSpec('IIF1.08.DELAY_REASONS', '8', 'Reasons for delay in reporting', 'A'),
    FieldSpec('IIF1.09.PROPERTY_PARTICULARS', '9', 'Particulars of properties stolen/involved', 'A'),
    FieldSpec('IIF1.10.PROPERTY_TOTAL_VALUE', '10', 'Total value of property stolen/involved', 'A',
              'total_amount'),
    FieldSpec('IIF1.11.INQUEST_UD_NO', '11', 'Inquest report / U.D. case No.', 'B'),
    # Item 12 is a human-prepared account: no AI value, ever (ADR-FIR-001)
    FieldSpec('IIF1.12.FIR_CONTENTS', '12', 'F.I.R. contents', 'C'),
    FieldSpec('IIF1.13.ACTION_TAKEN', '13', 'Action taken', 'C'),
    FieldSpec('IIF1.13.2.IO_NAME', '13(2)', 'Name of I.O.', 'C'),
    FieldSpec('IIF1.13.2.IO_RANK', '13(2)', 'Rank of I.O.', 'C'),
    FieldSpec('IIF1.13.2.IO_NO', '13(2)', 'No. of I.O.', 'C'),
    FieldSpec('IIF1.13.3.REFUSAL_REASON', '13(3)', 'Refused investigation due to', 'C'),
    FieldSpec('IIF1.13.4.TRANSFER_PS', '13(4)', 'Transferred to P.S.', 'C'),
    FieldSpec('IIF1.13.4.TRANSFER_DISTRICT', '13(4)', 'Transferred to district', 'C'),
    FieldSpec('IIF1.13.OIC_NAME', '13/14', 'Name of officer in charge', 'B'),
    FieldSpec('IIF1.13.OIC_RANK', '13/14', 'Rank of officer in charge', 'B'),
    FieldSpec('IIF1.13.OIC_NO', '13/14', 'No. of officer in charge', 'B'),
    FieldSpec('IIF1.15.COURT_DESPATCH_DATETIME', '15', 'Date and time of despatch to the court', 'B'),
)
CATALOGUE_BY_ID = {spec.field_id: spec for spec in FIELD_CATALOGUE}
_FIELD_FOR_MAPPING = {spec.assessed_by: spec.field_id for spec in FIELD_CATALOGUE if spec.assessed_by}
# A relative date fills the date field too, as 'inferred'
_FIELD_FOR_MAPPING['relative_date'] = 'IIF1.03A.OCC_DATE_FROM'


# ===================================================================== candidates from mentions

def _mapping_for(entry: Dict[str, Any], text: str) -> tuple:
    """(mapping name, None) for a field candidate, or (None, reason) for an unassigned mention."""
    group = entry.get('entity_group', entry.get('entity'))
    source = entry.get('source')
    if entry.get('superseded_by') is not None or entry.get('rejected') is not None:
        return None, 'superseded'
    if source == 'model' and not entry.get('promoted'):
        return None, 'model_not_promoted'
    if group == 'PER':
        if source == 'regex' and entry.get('self_identified') is True:
            return 'self_identified_name', None
        return None, 'person_role_not_established'
    if group == 'PHONE':
        return 'phone', None
    if group == 'LOC':
        role = location_role(text, entry['start'], entry['end'])
        if role == OCCURRENCE:
            return 'incident_place', None
        if role == RESIDENCE:
            return 'residence_place', None
        return None, 'place_role_not_explicit'
    if group == 'DATE':
        kind = entry.get('kind')
        if kind == 'date':
            return 'date', None
        if kind == 'time':
            return 'time', None
        if kind == 'relative':
            return 'relative_date', None
        return None, 'unsupported_date_kind'
    if group == 'AMOUNT':
        return 'total_amount', None
    return None, 'no_iif_field'


def _recompute(mapping: str, text: str, start: int, end: int, context: Dict[str, Any]) -> Dict[str, Any]:
    if mapping == 'self_identified_name':
        return verify.recompute_self_identified_name(text, start, end)
    if mapping == 'phone':
        return verify.recompute_phone(text, start, end)
    if mapping == 'incident_place':
        return verify.recompute_place(text, start, end, OCCURRENCE)
    if mapping == 'residence_place':
        return verify.recompute_place(text, start, end, RESIDENCE)
    if mapping == 'date':
        return verify.recompute_date(text, start, end, context['upload_date'])
    if mapping == 'time':
        return verify.recompute_time(text, start, end)
    if mapping == 'relative_date':
        return verify.recompute_relative_date(text, start, end, context['recording_date'],
                                              context['upload_date'])
    if mapping == 'total_amount':
        return verify.recompute_total_amount(text, start, end)
    raise ValueError(mapping)


# How meaning_kept() compares a fuzzy re-anchored span with its candidate
_MEANING_KIND = {
    'self_identified_name': 'text', 'incident_place': 'text', 'residence_place': 'text',
    'relative_date': 'text', 'phone': 'phone', 'date': 'date', 'time': 'time',
    'total_amount': 'amount',
}


def _comparable(value: Any) -> Any:
    """Two values are the same value when equal after NFC, case and spacing."""
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFC", value).casefold().split())
    return value


class _Transcript(NamedTuple):
    """The transcript with its Aadhaar protection, computed once per assembly."""
    text: str
    protected: List[tuple]   # verify.protected_spans(text)
    masked: str              # the text with those numbers masked (same length)


def _safe_word(entry: Dict[str, Any], transcript: _Transcript) -> Optional[str]:
    """
    The word of an unassigned mention, with no digit of an Aadhaar-like
    number of the transcript in it. A word that is the transcript at its
    offsets (or a masked mention) is shown as the MASKED transcript there:
    the masking is judged in context, so part of a number is masked too,
    and other text is shown as it is. Any other word (wrong offsets, none)
    cannot be placed: it is masked by itself, and when the transcript holds
    an Aadhaar-like number every digit in it is replaced, since its digits
    may be part of that number.
    """
    word, start, end = entry.get('word'), entry.get('start'), entry.get('end')
    if not isinstance(word, str):
        return None
    text = transcript.text
    if (type(start) is int and type(end) is int and 0 <= start < end <= len(text)
            and (entry.get('masked') or verify.nfc(text[start:end]) == verify.nfc(word))):
        return transcript.masked[start:end]
    word = rules.mask_aadhaar_in_text(word)
    if transcript.protected:
        word = re.sub(r"\d", "X", word)
    return word


def _unassigned(entry: Dict[str, Any], reason: str, transcript: _Transcript) -> Dict[str, Any]:
    return {'entity_group': entry.get('entity_group', entry.get('entity')),
            'word': _safe_word(entry, transcript),
            'start': entry.get('start'), 'end': entry.get('end'),
            'masked': bool(entry.get('masked')), 'reason': reason}


# ===================================================================== timing

def _timing(db: Session, case_id: UUID, transcript: Transcript) -> Dict[str, Any]:
    """Word times for the ASR original; segment times for a corrected version; none otherwise."""
    if transcript.origin == TranscriptOrigin.ASR_ORIGINAL:
        rows = (db.query(TranscriptSegment).filter(TranscriptSegment.transcript_id == transcript.id)
                .order_by(TranscriptSegment.segment_index).all())
        words = [w for row in rows for w in (row.words_json or [])]
        segments = version_segments(db, case_id, transcript.version_number) or []
        return {'words': words, 'segments': segments}
    if transcript.origin == TranscriptOrigin.HUMAN_CORRECTION:
        return {'words': [], 'segments': version_segments(db, case_id, transcript.version_number) or []}
    return {'words': [], 'segments': []}


# ===================================================================== officer overlay

def _officer_values(db: Session, case: Case) -> Dict[str, List[Dict[str, Any]]]:
    """Values an officer entered, per field: registration columns and assigned roles."""
    values: Dict[str, List[Dict[str, Any]]] = {}

    def add(field_id: str, value: Any, source: str):
        if value is None or (isinstance(value, str) and not value.strip()):
            return
        values.setdefault(field_id, []).append({'value': value, 'source': source})

    add('IIF1.01.DISTRICT', case.district, 'registration')
    add('IIF1.01.POLICE_STATION', case.police_station, 'registration')
    add('IIF1.01.FIR_NO', case.official_fir_number, 'registration')
    add('IIF1.06A.INF_NAME', case.complainant_name, 'registration')
    add('IIF1.06G.INF_ADDRESS', case.complainant_address, 'registration')
    add('IIF1.06H.INF_TEL_NO', case.complainant_phone, 'registration')
    add('IIF1.03A.OCC_DATE_FROM', case.incident_date.isoformat() if case.incident_date else None,
        'registration')
    add('IIF1.03A.OCC_TIME_FROM', case.incident_time.strftime('%H:%M') if case.incident_time else None,
        'registration')
    add('IIF1.05B.OCC_ADDRESS', case.incident_location, 'registration')
    add('IIF1.12.FIR_CONTENTS', case.incident_description, 'registration')

    people = db.query(CasePerson).filter(CasePerson.case_id == case.id).order_by(
        CasePerson.created_at, CasePerson.id).all()
    for person in people:
        roles = {r.role for r in person.roles}
        if PersonRole.COMPLAINANT.value in roles:
            add('IIF1.06A.INF_NAME', person.name, 'person_role:COMPLAINANT')
        for role in (PersonRole.ACCUSED.value, PersonRole.SUSPECT.value):
            if role in roles:
                add('IIF1.07.ACCUSED_DETAILS', person.name, f'person_role:{role}')
    return values


def _distinct(items: List[Dict[str, Any]]) -> List[Any]:
    seen, out = set(), []
    for item in items:
        key = _comparable(item['value'])
        if key not in seen:
            seen.add(key)
            out.append(item['value'])
    return out


# ===================================================================== assembly

def _field(spec: FieldSpec, status: str, value: Any = None, origin: Optional[str] = None,
           evidence: Optional[List[Dict[str, Any]]] = None, candidates: Optional[List[Dict[str, Any]]] = None,
           officer_values: Optional[List[Dict[str, Any]]] = None,
           warnings: Optional[List[str]] = None) -> Dict[str, Any]:
    return {
        'field_id': spec.field_id, 'item': spec.item, 'label': spec.label, 'source_class': spec.source,
        'status': status, 'value': value, 'origin': origin,
        'evidence': evidence or [], 'candidates': candidates or [],
        'officer_values': officer_values or [], 'warnings': sorted(set(warnings or [])),
        'requires_review': True,
    }


def assemble_from_extraction(text: str, raw_entities: Any, *,
                             officer_values: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                             timing: Optional[Dict[str, Any]] = None,
                             recording_date: Optional[date] = None,
                             upload_date: Optional[date] = None) -> Dict[str, Any]:
    """
    The fields from one extraction of ``text`` (pure: no database).
    ``officer_values`` per field id, as _officer_values() reads them;
    ``timing`` as _timing() returns it; ``upload_date`` the latest date the
    upload can have locally (after-upload warnings only).
    """
    context = {'recording_date': recording_date, 'upload_date': upload_date}
    timing = timing or {'words': [], 'segments': []}
    protected = verify.protected_spans(text)
    transcript = _Transcript(text, protected, rules.mask_aadhaar_in_text(text))

    by_field: Dict[str, List[Dict[str, Any]]] = {}
    unassigned: List[Dict[str, Any]] = []
    for entry in raw_entities if isinstance(raw_entities, list) else []:
        if not isinstance(entry, dict) or 'start' not in entry:
            continue
        if entry.get('masked'):
            unassigned.append(_unassigned(entry, 'masked', transcript))
            continue
        offsets_ok = type(entry.get('start')) is int and type(entry.get('end')) is int
        if offsets_ok and verify.overlaps_protected(entry['start'], entry['end'], protected):
            # Digits C10 reads as (part of) an Aadhaar-like number in context
            unassigned.append(_unassigned(entry, 'overlaps_aadhaar', transcript))
            continue
        mapping, reason = _mapping_for(entry, text) if offsets_ok else (None, 'no_offsets')
        if mapping is None:
            unassigned.append(_unassigned(entry, reason, transcript))
            continue
        evidence = verify.verify_span(text, entry.get('word'), entry.get('start'), entry.get('end'),
                                      protected=protected)
        if evidence is None:
            unassigned.append(_unassigned(entry, 'evidence_not_verified', transcript))
            continue
        result = _recompute(mapping, text, evidence['start'], evidence['end'], context)
        if result['value'] is None:
            unassigned.append(_unassigned(entry, result['rejected'], transcript))
            continue
        if evidence['match'] == 'fuzzy' and not verify.meaning_kept(
                _MEANING_KIND[mapping], entry.get('word'), evidence['quote'], result['value']):
            # Re-anchoring may move a span, never change what it says
            unassigned.append(_unassigned(entry, 'reanchored_value_differs', transcript))
            continue
        evidence['audio_time'] = verify.audio_time(evidence['start'], evidence['end'], **timing)
        by_field.setdefault(_FIELD_FOR_MAPPING[mapping], []).append({
            'value': result['value'], 'evidence': evidence, 'warnings': result['warnings'],
            'origin': 'ai_inferred' if mapping == 'relative_date' else 'ai_extracted',
        })

    officer = officer_values or {}
    fields = []
    for spec in FIELD_CATALOGUE:
        candidates = by_field.get(spec.field_id, [])
        entered = officer.get(spec.field_id, [])
        if entered:
            distinct = _distinct(entered)
            many = spec.field_id == 'IIF1.07.ACCUSED_DETAILS'  # one entry per accused
            if len(distinct) == 1 or many:
                fields.append(_field(spec, 'officer_entry', distinct if many else distinct[0], 'officer',
                                     candidates=candidates, officer_values=entered))
            else:
                fields.append(_field(spec, 'conflicting', candidates=candidates,
                                     officer_values=entered, warnings=['officer_values_differ']))
            continue
        if spec.source in ('B', 'C'):
            fields.append(_field(spec, 'officer_entry'))
            continue
        if spec.assessed_by is None:
            fields.append(_field(spec, 'not_assessed'))
            continue
        distinct = _distinct(candidates)
        warnings = [w for c in candidates for w in c['warnings']]
        if not distinct:
            fields.append(_field(spec, 'not_stated'))
        elif len(distinct) > 1:
            fields.append(_field(spec, 'conflicting', candidates=candidates, warnings=warnings))
        else:
            origin = 'ai_extracted' if any(c['origin'] == 'ai_extracted' for c in candidates) else 'ai_inferred'
            used = [c for c in candidates if c['origin'] == origin]
            fields.append(_field(spec, 'extracted' if origin == 'ai_extracted' else 'inferred',
                                 used[0]['value'], origin, evidence=[c['evidence'] for c in used],
                                 candidates=candidates, warnings=warnings))
    return {'fields': fields, 'unassigned_mentions': unassigned}


def assemble_fields(db: Session, case_id: UUID, *, recording_date: Optional[date] = None) -> Dict[str, Any]:
    """
    The fields of ``case_id`` from its stored extraction, read-only.

    ``state``: 'ok'; 'case_not_found'; 'no_extraction'; 'stale' when the
    extraction was not made from the current transcript version (as the FIR
    routes refuse with 409); or 'reextract_required' when it was, but by an
    extractor assembly does not support (``extractor_version`` NULL or not
    in SUPPORTED_EXTRACTOR_VERSIONS). Both of the last two carry a
    ``message``. Only 'ok' has fields.
    ``recording_date`` is an explicitly known calendar date of the
    recording; without it relative dates are never inferred.
    """
    case = db.get(Case, case_id)
    if case is None:
        return {'state': 'case_not_found', 'fields': None}
    entity = db.query(Entity).filter(Entity.case_id == case_id).first()
    if entity is None:
        return {'state': 'no_extraction', 'fields': None}
    if is_stale_source(db, case_id, entity.source_transcript_id):
        return {'state': 'stale', 'message': STALE_EXTRACTION_MESSAGE, 'fields': None}
    if entity.extractor_version not in SUPPORTED_EXTRACTOR_VERSIONS:
        # Its empty fields would claim the informant did not state what that
        # extractor never looked for (phone numbers, self-identified names)
        return {'state': 'reextract_required', 'message': REEXTRACTION_REQUIRED_MESSAGE,
                'extractor_version': entity.extractor_version, 'fields': None}

    transcript = db.get(Transcript, entity.source_transcript_id)
    uploaded = case.recording_consent_at or case.created_at
    assembled = assemble_from_extraction(
        transcript.text, entity.raw_entities,
        officer_values=_officer_values(db, case),
        timing=_timing(db, case_id, transcript),
        recording_date=recording_date,
        # Stored in UTC; an Indian date can be one day later than the UTC
        # date, so only a date beyond that is after the upload for certain.
        upload_date=verify.to_date(uploaded) + timedelta(days=1) if uploaded else None,
    )
    return {
        'state': 'ok', 'case_id': str(case_id),
        'source_transcript_id': str(transcript.id), 'source_version_number': transcript.version_number,
        **assembled,
    }
