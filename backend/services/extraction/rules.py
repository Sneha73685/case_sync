"""
Rule-based extraction (C10).

Every function here reads a transcript and returns MENTIONS: dicts in the
``raw_entities`` format the application already stores

    {'entity_group', 'word', 'start', 'end', 'score': None,
     'source': 'regex', 'rule', ...rule-specific fields}

Offset convention
-----------------
``start`` and ``end`` index the exact transcript text as stored
(``Transcript.text``), with no normalisation: Python ``str`` indices, i.e.
Unicode code points, ``end`` exclusive. For every mention

    text[start:end] == mention['word']

with ONE exception: an Aadhaar-like number (``entity_group`` 'AADHAAR',
``masked`` True) never carries its digits. Its ``word`` is the masked form,
of the same length, with every digit but the last four replaced by 'X':

    mask_digits(text[start:end]) == mention['word']

The frontend counts offsets in code points as well
(frontend/src/utils/entityProvenance.js).

Rules (each with positive and negative fixtures in tests/test_extraction_rules.py)
------------------------------------------------------------------------------
1. Phone numbers ...................... find_phone_numbers
2. Vehicle registrations .............. find_vehicle_registrations
3. Amounts (₹, rupaye, Hindi words) ... find_amounts
4. Absolute dates and times (hi, en) .. find_dates_and_times
5. Relative dates vs recording date ... find_dates_and_times(recording_date=...)
6. Self-identified complainant name ... find_complainant_names
7. Aadhaar-like numbers, masked ....... find_aadhaar_numbers, mask_aadhaar_in_text
plus the place and honorific-name patterns the application already had
(find_locations, find_person_names).

Safety
------
- Nothing is filled in: a rule that does not find its value returns nothing.
- A rule records what the transcript says. A self-identified name is a
  candidate for the reviewer; no rule assigns a role, an identity or any
  case field, and nothing here approves or registers anything.
- Relative dates are inferred ONLY against an explicitly supplied
  recording date, never the system date. Without one they stay unresolved.
"""

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from services.complaint_values import (
    check_amount_totals, find_amounts as _complaint_amounts, find_temporal_spans, fold,
    parse_number,
)

# Devanagari letters, vowel signs and marks, WITHOUT the danda (।, ॥), the
# Devanagari digits and the abbreviation sign: "है।" ends a word at "।".
_DEV = "ऀ-ॣॱ-ॿ"
_LB =rf"(?<![\w{_DEV}])"
_RB = rf"(?![\w{_DEV}])"
# ASCII and Devanagari digits; nothing else counts as a digit here
_DIGIT = "[0-9०-९]"
_NOT_DIGIT_BEFORE = "(?<![0-9०-९])"
_NOT_DIGIT_AFTER = "(?![0-9०-९])"


def _ascii_digits(value: str) -> str:
    """The digits of ``value`` as ASCII ('९८' -> '98'); other characters dropped."""
    out = []
    for ch in value:
        if "0" <= ch <= "9":
            out.append(ch)
        elif "०" <= ch <= "९":
            out.append(chr(ord(ch) - ord("०") + ord("0")))
    return "".join(out)


def mention(group: str, text: str, start: int, end: int, rule: str, **extra) -> Dict[str, Any]:
    """A mention of ``text[start:end]`` (the word is always cut from the text)."""
    return {'entity_group': group, 'word': text[start:end], 'start': start, 'end': end,
            'score': None, 'source': 'regex', 'rule': rule, **extra}


# ===================================================================== 7. Aadhaar

_SEP = r"[ \-]"
# A maximal run of digit groups joined by single spaces or hyphens. The run
# is judged as a whole and masked as a whole, so that no grouping or mix of
# separators ("011-2345 6789 0000-0000-0000") leaves part of a number out.
_DIGIT_GROUP_RUN = re.compile(rf"{_NOT_DIGIT_BEFORE}{_DIGIT}+(?:{_SEP}{_DIGIT}+)*{_NOT_DIGIT_AFTER}")
_AADHAAR_KEYWORD = re.compile(
    rf"(?:(?i:{_LB}(?:aadhaa?r|adhaa?r|uid(?:ai)?)(?:\s*(?:card|no\.?|number|num))?)|आधार)"
    rf"[^0-9०-९\n]{{0,30}}?(?P<num>{_DIGIT}+(?:{_SEP}{_DIGIT}+)*){_NOT_DIGIT_AFTER}")
# A number after the Aadhaar keyword is treated as Aadhaar-like when it has
# at least this many digits (an ASR error may drop or add a digit).
_AADHAAR_KEYWORD_MIN_DIGITS = 8


def mask_digits(value: str) -> str:
    """``value`` with every digit except the last four replaced by 'X'
    (same length; separators kept): '1234 5678 9012' -> 'XXXX XXXX 9012'."""
    total = len(_ascii_digits(value))
    keep_from = total - 4
    out, seen = [], 0
    for ch in value:
        if _ascii_digits(ch):
            out.append(ch if seen >= keep_from else "X")
            seen += 1
        else:
            out.append(ch)
    return "".join(out)


def _aadhaar_spans(text: str) -> List[tuple]:
    """(start, end, digit_count, via) of every Aadhaar-like number, merged."""
    spans = []
    for m in _DIGIT_GROUP_RUN.finditer(text):
        sizes = [len(group) for group in re.split(_SEP, m.group())]
        if 12 in sizes or any(sizes[i:i + 3] == [4, 4, 4] for i in range(len(sizes) - 2)):
            spans.append((m.start(), m.end(), len(_ascii_digits(m.group())), 'format'))
    for m in _AADHAAR_KEYWORD.finditer(text):
        count = len(_ascii_digits(m.group('num')))
        if count >= _AADHAAR_KEYWORD_MIN_DIGITS:
            spans.append((m.start('num'), m.end('num'), count, 'keyword'))
    merged: List[list] = []
    for start, end, count, via in sorted(spans):
        if merged and start < merged[-1][1]:
            last = merged[-1]
            if end > last[1]:
                last[1] = end
                last[2] = len(_ascii_digits(text[last[0]:end]))
            continue
        merged.append([start, end, count, via])
    return [tuple(s) for s in merged]


def find_aadhaar_numbers(text: str) -> List[Dict[str, Any]]:
    """
    Aadhaar-like numbers, MASKED. Recognised: a run of digit groups (joined
    by single spaces or hyphens) containing a 12-digit group or three
    4-digit groups in a row; the WHOLE run is masked, with ``review`` when
    it does not have exactly 12 digits (it may include a neighbouring
    number: over-masking is the safe side). Also any
    number of 8 or more digits following the word Aadhaar/UID/आधार (marked
    with ``review`` when it does not have 12 digits). The first digit is
    not checked, and no checksum is applied: anything that looks like an
    Aadhaar number is masked.

    ``word`` is the masked form; the full number never leaves this function.
    """
    text = text or ""
    found = []
    for start, end, count, via in _aadhaar_spans(text):
        found.append({
            'entity_group': 'AADHAAR', 'word': mask_digits(text[start:end]),
            'start': start, 'end': end, 'score': None, 'source': 'regex',
            'rule': 'aadhaar_like', 'masked': True, 'recognised_by': via,
            'review': None if count == 12 else 'not_12_digits',
        })
    return found


def mask_aadhaar_in_text(text: str) -> str:
    """``text`` with every Aadhaar-like number masked (length unchanged)."""
    text = text or ""
    spans = _aadhaar_spans(text)
    if not spans:
        return text
    out, last = [], 0
    for start, end, _count, _via in spans:
        out.append(text[last:start])
        out.append(mask_digits(text[start:end]))
        last = end
    out.append(text[last:])
    return "".join(out)


def contains_aadhaar(value: str) -> bool:
    return bool(_aadhaar_spans(value or ""))


# ===================================================================== 1. Phone numbers

# A run of digit groups separated by single spaces or hyphens, with an
# optional leading '+'. The run is classified by its digits as a whole, so
# a phone number is never cut out of a longer number.
_DIGIT_RUN = re.compile(
    rf"(?<![\w{_DEV}+])(?:\+\s?)?{_DIGIT}+(?:{_SEP}{_DIGIT}+)*{_RB}")


def _phone_kind(raw: str) -> Optional[tuple]:
    """(kind, normalized) of a digit run that is a phone number, else None."""
    plus = raw.lstrip().startswith("+")
    digits = _ascii_digits(raw)
    first_group = _ascii_digits(re.split(_SEP, raw.lstrip("+ "), maxsplit=1)[0])
    if len(digits) == 10 and digits[0] in "6789":
        return 'mobile', "+91" + digits
    if len(digits) == 12 and digits.startswith("91") and digits[2] in "6789" and (
            plus or first_group == "91"):
        return 'mobile', "+" + digits
    if len(digits) == 11 and digits[0] == "0":
        if digits[1] in "6789":
            return 'mobile', "+91" + digits[1:]
        if digits[1] != "0":
            return 'landline', digits
    return None


def find_phone_numbers(text: str) -> List[Dict[str, Any]]:
    """
    Indian phone numbers: 10-digit mobiles (first digit 6-9), optionally
    with +91 / 91 (as its own group) / 0 in front, and landlines written
    with their STD code (0 + 10 digits). Digits may be grouped with spaces
    or hyphens, and may be Devanagari. ``normalized`` is the number in
    ASCII digits ('+91XXXXXXXXXX' for a mobile).
    """
    text = text or ""
    found = []
    for m in _DIGIT_RUN.finditer(text):
        kind = _phone_kind(m.group())
        if kind is not None:
            found.append(mention('PHONE', text, m.start(), m.end(), 'phone_number',
                                 kind=kind[0], normalized=kind[1]))
    return found


# ===================================================================== 2. Vehicle registrations

_STATE_CODES = (
    "AN AP AR AS BR CG CH DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL "
    "OD OR PB PY RJ SK TG TN TR TS UK UP WB").split()
_STATE = "(?:" + "|".join(_STATE_CODES) + ")"
_VSEP = r"[ \-.]?"
_PLATE_SERIES = re.compile(
    rf"(?<![\w{_DEV}])(?i:{_STATE}){_VSEP}[0-9]{{1,2}}{_VSEP}"
    rf"(?i:[A-Z]{{1,2}}(?:[ \-]?[A-Z]{{1,2}})?){_VSEP}(?P<num>[0-9]{{1,4}}){_RB}")
_PLATE_OLD = re.compile(rf"(?<![\w{_DEV}]){_STATE}{_VSEP}[0-9]{{1,2}}{_VSEP}(?P<num>[0-9]{{4}}){_RB}")
_PLATE_BH = re.compile(
    rf"(?<![\w{_DEV}])[0-9]{{2}}{_VSEP}(?i:BH){_VSEP}(?P<num>[0-9]{{4}}){_VSEP}(?i:[A-Z]{{1,2}}){_RB}")


def find_vehicle_registrations(text: str) -> List[Dict[str, Any]]:
    """
    Indian registration marks in Latin letters: state code (a real one),
    district number, series letters and number ("MH 12 AB 1234",
    "DL3CAB1234", "UP-16-BT-4521"); the older form without series letters
    with a 4-digit number, upper case only ("MH 12 1234"); and the BH
    series ("22 BH 1234 AA"). A plate written in lower case needs a 4-digit
    number, so that words such as "up" or "as" before small numbers are not
    read as plates. Registrations spelled out in Devanagari letters
    ("एमएच बारह") are not recognised. ``normalized`` is upper case without
    separators.
    """
    text = text or ""
    found: Dict[tuple, Dict[str, Any]] = {}
    for pattern in (_PLATE_SERIES, _PLATE_OLD, _PLATE_BH):
        for m in pattern.finditer(text):
            plate = m.group()
            if any(c.islower() for c in plate) and len(m.group('num')) < 4:
                continue
            key = (m.start(), m.end())
            if any(s < m.end() and m.start() < e for s, e in found):
                continue
            found[key] = mention('VEHICLE', text, m.start(), m.end(), 'vehicle_registration',
                                 normalized=re.sub(r"[ \-.]", "", plate).upper())
    return [found[k] for k in sorted(found)]


# ===================================================================== 3. Amounts

_ROMAN_UNITS = {
    'ek': 'एक', 'teen': 'तीन', 'chaar': 'चार', 'char': 'चार', 'paanch': 'पांच', 'panch': 'पांच',
    'chhe': 'छह', 'chhah': 'छह', 'saat': 'सात', 'aath': 'आठ', 'nau': 'नौ', 'das': 'दस',
    'gyarah': 'ग्यारह', 'barah': 'बारह', 'pandrah': 'पंद्रह', 'bees': 'बीस', 'pachees': 'पच्चीस',
    'tees': 'तीस', 'chalis': 'चालीस', 'chaalis': 'चालीस', 'pachas': 'पचास', 'pachaas': 'पचास',
    'sattar': 'सत्तर', 'assi': 'अस्सी', 'nabbe': 'नब्बे', 'dedh': 'डेढ़', 'dhai': 'ढाई',
}
# Also ordinary words ("do" = to do; "saath" = with): numbers only directly
# before a multiplier ("do hazaar", "saath hazaar")
_ROMAN_BEFORE_MULTIPLIER = {'do': 'दो', 'saath': 'साठ'}
_ROMAN_MULTIPLIERS = {
    'sau': 'सौ', 'hazaar': 'हज़ार', 'hazar': 'हज़ार', 'hajar': 'हज़ार', 'hajaar': 'हज़ार',
    'lakh': 'लाख', 'lac': 'लाख', 'crore': 'करोड़', 'karod': 'करोड़', 'karor': 'करोड़',
}
_R_DIGITS = r"[0-9]{1,3}(?:,[0-9]{2,3})+|[0-9]+(?:\.[0-9]+)?"
_R_MULT = "|".join(sorted(_ROMAN_MULTIPLIERS, key=len, reverse=True))
_R_TOKEN = (rf"(?<![\w{_DEV}])(?:{_R_DIGITS}|(?i:{'|'.join(sorted(_ROMAN_UNITS, key=len, reverse=True))}"
            rf"|{_R_MULT}|(?:do|saath)(?=\s+(?:{_R_MULT})(?![A-Za-z])))){_RB}")
_ROMAN_CURRENCY = r"(?i:rupa[iy]?ye|rupaye|rupye|rupay|rupaiya|rupiya|rupaiyaa)"
_ROMAN_AMOUNT = re.compile(rf"(?P<num>{_R_TOKEN}(?:\s+{_R_TOKEN})*)\s*{_ROMAN_CURRENCY}{_RB}")
_APPROX_BEFORE = re.compile(
    r"(?:करीब|क़रीब|लगभग|तकरीबन|तक़रीबन|"
    r"(?i:lagbhag|kareeb|karib|takriban|takreeban|approximately|approx\.?|around|about))\s*$")
_NUMBER_WORD_BEFORE = re.compile(
    r"(?i:\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|"
    r"thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|and|a))\s+$"
    # "do teen hazaar" (two or three thousand): a number word right before
    # the amount makes it an approximation, not one value
    rf"|(?i:(?<![A-Za-z])(?:do|saath|{'|'.join(_ROMAN_UNITS)}))\s+$")


def _roman_value(phrase: str) -> Optional[float]:
    tokens = []
    for token in phrase.split():
        key = token.lower()
        tokens.append(_ROMAN_UNITS.get(key) or _ROMAN_BEFORE_MULTIPLIER.get(key)
                      or _ROMAN_MULTIPLIERS.get(key) or token)
    return parse_number(" ".join(tokens))


def _amount(text: str, start: int, end: int, value: Optional[float], rule: str,
            chain: Optional[int] = None) -> Dict[str, Any]:
    normalized = (int(value) if float(value).is_integer() else value) if value is not None else None
    return mention('AMOUNT', text, start, end, rule,
                   normalized=normalized, currency='INR',
                   approximate=bool(_APPROX_BEFORE.search(text[max(0, start - 20):start])),
                   review=None if normalized is not None else 'unclear_number', chain=chain)


def find_amounts(text: str) -> List[Dict[str, Any]]:
    """
    Money amounts stated with a currency word or sign: ₹ / Rs / INR /
    rupees / रुपए / रुपये (services/complaint_values.find_amounts: digits
    and Devanagari number words, "साठ हज़ार", "डेढ़ लाख") and romanised
    Hindi ("5 hazaar rupaye", "pachas hazaar rupaye", "do lakh rupaye").
    The span is the number; ``normalized`` is its value in rupees, or None
    with ``review`` 'unclear_number' when it cannot be read with certainty
    (including an English number word in front of it, which is not read).
    """
    text = text or ""
    found: Dict[tuple, Dict[str, Any]] = {}
    for span in _complaint_amounts(text):
        entry = _amount(text, span['start'], span['end'], span['normalized'], 'amount',
                        span.get('chain'))
        entry['approximate'] = span['approximate']
        found[(span['start'], span['end'])] = entry
    for m in _ROMAN_AMOUNT.finditer(text):
        start, end = m.span('num')
        if any(s < end and start < e for s, e in found):
            continue
        found[(start, end)] = _amount(text, start, end, _roman_value(m.group('num')),
                                      'amount_romanised')
    for entry in found.values():
        if _NUMBER_WORD_BEFORE.search(text[max(0, entry['start'] - 12):entry['start']]):
            entry['normalized'], entry['review'] = None, 'unclear_number'
    return [found[k] for k in sorted(found)]


def find_amount_review_warnings(text: str) -> List[Dict[str, Any]]:
    """A stated total that its parts do not add up to, for the officer
    (services/complaint_values.check_amount_totals). Nothing is corrected."""
    warnings = []
    for check in check_amount_totals(text or ""):
        fields = {key: value for key, value in check.items() if key != 'text'}
        warnings.append({'entity_group': 'REVIEW_WARNING', 'word': check['text'], 'score': None,
                         'source': 'rule', **fields, 'review': 'officer_review_required'})
    return warnings


# ===================================================================== 4/5. Dates and times

# Romanised relative-date words (the Devanagari and English ones are read by
# services/complaint_values.find_temporal_spans)
_RELATIVE_ROMAN = re.compile(r"(?<![\w])(?i:kal\s+raat|kal|parson|parso)(?![\w])")

# Relative expressions: (days from the recording date, bidirectional, night)
# "कल" and "परसों" mean both yesterday/day before yesterday and
# tomorrow/day after tomorrow: their direction is read from the verb.
_RELATIVE_MEANING = {
    'yesterday': (-1, False, False), 'day before yesterday': (-2, False, False),
    'the day before yesterday': (-2, False, False), 'last night': (-1, False, True),
    fold('बीती रात'): (-1, False, True), fold('पिछली रात'): (-1, False, True),
    fold('कल'): (1, True, False), fold('परसों'): (2, True, False),
    'kal': (1, True, False), 'kal raat': (1, True, True),
    'parson': (2, True, False), 'parso': (2, True, False),
}
_CLAUSE_END = re.compile(r"[.!?।\n]")
_PAST = re.compile(
    rf"{_LB}(?:था|थी|थे|थीं|गया|गई|गयी|गए|गये|लिया|लिये|लिए|दिया|दिये|दिए|हुआ|हुई|हुए|हुये|"
    rf"किया|आया|आई|आए|आये|चुका|चुकी|चुके|"
    rf"(?i:tha|thi|thin|gaya|gayi|gaye|liya|diya|hua|hui|hue|kiya|aaya|aya)){_RB}")
_FUTURE = re.compile(
    rf"[{_DEV}]+(?:ेगा|ेगी|ेंगे|ेंगी|ूंगा|ूँगा|ूंगी|ूँगी|ोगे|ोगी|एगा|एगी|एंगे|ऊंगा|ऊँगा|ऊंगी|ओगे){_RB}"
    rf"|(?i:{_LB}[a-z]+(?:ega|egi|enge|unga|ungi|oge){_RB})")


def _relative_key(word: str) -> str:
    return fold(re.sub(r"\s+", " ", word.strip().lower()))


def _clause(text: str, start: int, end: int) -> str:
    before = text[max(0, start - 80):start]
    ends = list(_CLAUSE_END.finditer(before))
    left = before[ends[-1].end():] if ends else before
    after = text[end:end + 80]
    stop = _CLAUSE_END.search(after)
    return left + " " + (after[:stop.start()] if stop else after)


def resolve_relative(text: str, start: int, end: int,
                     recording_date: Optional[date]) -> Dict[str, Any]:
    """
    The inference for the relative expression ``text[start:end]``:
    ``relative_days`` (negative = before the recording), ``inferred_date``
    (ISO date or None), ``inferred_from`` ('recording_date' or None) and
    ``inference_review`` (why nothing was inferred, or what to check).
    """
    meaning = _RELATIVE_MEANING.get(_relative_key(text[start:end]))
    result = {'relative_days': None, 'inferred_date': None, 'inferred_from': None,
              'inference_review': None}
    if meaning is None:
        result['inference_review'] = 'unknown_relative_expression'
        return result
    days, bidirectional, night = meaning
    if bidirectional:
        clause = _clause(text, start, end)
        past, future = bool(_PAST.search(clause)), bool(_FUTURE.search(clause))
        if past and not future:
            days = -days
        else:
            result['inference_review'] = 'future_reference' if future and not past else 'direction_unclear'
            return result
    result['relative_days'] = days
    if recording_date is None:
        result['inference_review'] = 'no_recording_date'
        return result
    result['inferred_date'] = (recording_date + timedelta(days=days)).isoformat()
    result['inferred_from'] = 'recording_date'
    if night:
        # "last night at 1 AM" may be after midnight, on the recording date
        result['inference_review'] = 'night_may_cross_midnight'
    return result


def find_dates_and_times(text: str, recording_date: Optional[date] = None) -> List[Dict[str, Any]]:
    """
    Absolute dates and times in Hindi and English, with their reading
    (services/complaint_values.find_temporal_spans: ``kind``, ``normalized``
    and ``review``), and relative dates ("yesterday", "कल", "kal",
    "परसों", "बीती रात") with ``kind`` 'relative' and the inference of
    resolve_relative() against ``recording_date``.

    ``recording_date`` is the calendar date the recording was made, as a
    ``date``. It is never replaced by the current date: without it, relative
    dates keep ``inferred_date`` None and ``inference_review``
    'no_recording_date'. A relative date's ``normalized`` stays None: what
    is inferred is kept apart from what was stated.
    """
    if isinstance(recording_date, datetime) or not (recording_date is None or isinstance(recording_date, date)):
        raise TypeError("recording_date must be a datetime.date (the local calendar date) or None")
    text = text or ""
    spans = list(find_temporal_spans(text))
    for m in _RELATIVE_ROMAN.finditer(text):
        if not any(s['start'] < m.end() and m.start() < s['end'] for s in spans):
            spans.append({'start': m.start(), 'end': m.end(), 'kind': 'relative',
                          'normalized': None, 'review': 'relative'})
    found = []
    for span in sorted(spans, key=lambda s: (s['start'], s['end'])):
        entry = mention('DATE', text, span['start'], span['end'],
                        'relative_date' if span['kind'] == 'relative' else 'date_time',
                        kind=span['kind'], normalized=span['normalized'], review=span['review'])
        if span['kind'] == 'relative':
            entry.update(resolve_relative(text, span['start'], span['end'], recording_date))
        found.append(entry)
    return found


# ===================================================================== 6. Complainant name

_EN_NAME_TOKEN = r"[A-Z][a-z]+(?:['\-][A-Z]?[a-z]+)?"
_EN_NOT_A_NAME = {
    "Indian", "Hindu", "Muslim", "Sikh", "Christian", "Not", "Very", "So", "From", "Here", "The",
    "Living", "Working", "Going", "Married", "Unmarried", "Sorry", "Fine", "Okay", "Ok", "Alone",
    "Afraid", "Scared", "Worried", "Calling", "Speaking", "Writing", "Reporting", "Also", "Just",
    "Really", "Now", "Today", "Yesterday", "Sir", "Madam", "Police", "Monday", "Tuesday",
    "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "January", "February", "March",
    "April", "May", "June", "July", "August", "September", "October", "November", "December",
}
_EN_FULL_NAME = rf"{_EN_NAME_TOKEN}(?:\s+{_EN_NAME_TOKEN}){{0,3}}"
_EN_SELF_ID = [
    re.compile(rf"(?<![\w])(?i:my\s+name\s+is|my\s+name's|myself)\s+(?P<name>{_EN_FULL_NAME})"),
    re.compile(rf"(?<![\w])(?i:i\s+am|i'm)\s+(?P<name>{_EN_FULL_NAME})"),
    re.compile(rf"(?<![\w])(?i:this\s+is)\s+(?P<name>{_EN_FULL_NAME})\s+(?i:speaking|calling)(?![\w])"),
]

_HI_STOPWORDS = (
    "के|की|का|में|से|पर|को|एक|उस|इस|वह|यह|वो|ये|और|मैं|मेरे|मेरी|मेरा|हम|पास|किसी|जब|तब|"
    "फिर|तभी|था|थी|थे|है|हैं|हूं|हूँ|ने|भी|तो|कुछ|अपने|अपनी|अपना|उसके|उनके|वाले|वाली|लिए|बाद|"
    "नाम|बोल|रहा|रही|जी"
)
_HI_NAME_TOKEN = rf"(?<![\w{_DEV}])(?!(?:{_HI_STOPWORDS})(?![\w{_DEV}]))(?:[{_DEV}]+|[A-Za-z]+)"
_HI_NAME = rf"{_HI_NAME_TOKEN}(?:\s+{_HI_NAME_TOKEN}){{0,2}}"
_HI_SELF_ID = [
    # मेरा नाम X है
    re.compile(rf"मेरा\s+नाम\s+(?P<name>{_HI_NAME})\s+(?:है|हैं){_RB}"),
    # मेरा नाम है X  (the name must clearly end: punctuation, end, or a function word)
    re.compile(rf"मेरा\s+नाम\s+है\s+(?P<name>{_HI_NAME})"
               rf"(?=\s*(?:[,.।!?]|$)|\s+(?:{_HI_STOPWORDS})(?![\w{_DEV}]))"),
    # मैं X बोल रहा/रही हूं
    re.compile(rf"{_LB}मैं\s+(?P<name>{_HI_NAME})\s+बोल\s+(?:रहा|रही)\s+(?:हूं|हूँ|हु|हुं){_RB}"),
]
_ROMAN_NOT_A_NAME = r"hai|hain|ka|ki|ke|aur|main|mera|meri|naam|hoon|hun|bol|raha|rahi|ji"
_ROMAN_NAME_TOKEN = rf"(?<![\w])(?!(?i:{_ROMAN_NOT_A_NAME})(?![\w]))[A-Za-z]+"
_ROMAN_SELF_ID = re.compile(
    rf"(?<![\w])(?i:mera\s+naam)\s+(?P<name>{_ROMAN_NAME_TOKEN}(?:\s+{_ROMAN_NAME_TOKEN}){{0,2}})"
    rf"\s+(?i:hai)(?![\w])")


def find_complainant_names(text: str) -> List[Dict[str, Any]]:
    """
    A name the SPEAKER states as their own: "my name is X", "myself X",
    "I am X" / "I'm X" (X capitalised, not a word such as "Indian" or a
    month), "this is X speaking", "मेरा नाम X है", "मेरा नाम है X",
    "मैं X बोल रहा/रही हूं", "mera naam X hai". Not "his name is X",
    "उसका नाम X है" or "मैं परेशान हूं".

    The result is a PER mention marked ``self_identified``: a candidate for
    the reviewer. Whether the speaker is the complainant, and the name
    itself, are confirmed by the reviewer; no role or case field is set.
    """
    text = text or ""
    found: Dict[tuple, Dict[str, Any]] = {}

    def add(m: re.Match):
        start, end = m.span('name')
        if (start, end) not in found:
            found[(start, end)] = mention('PER', text, start, end, 'complainant_self_identification',
                                          self_identified=True)

    for pattern in _EN_SELF_ID:
        for m in pattern.finditer(text):
            if m.group('name').split()[0] in _EN_NOT_A_NAME:
                continue
            add(m)
    for pattern in _HI_SELF_ID:
        for m in pattern.finditer(text):
            add(m)
    for m in _ROMAN_SELF_ID.finditer(text):
        add(m)
    return [found[k] for k in sorted(found)]


# ===================================================================== Other names and places
# (the patterns the application already had, unchanged in what they find)

def _collect(group: str, rule: str, patterns: List[str], text: str) -> List[Dict[str, Any]]:
    found = []
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            index = 1 if match.re.groups else 0
            value = match.group(index)
            if not value or len(value.strip()) < 2:
                continue
            found.append(mention(group, text, match.start(index), match.end(index), rule))
    return found


_EN_THIRD_PARTY_NAME = [
    # "his name is X", "the man's name is X": a name, NOT a self-identification
    r"(?<![Mm][Yy]\s)(?i:name is)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)",
    r"(?i:Mr\.|Mrs\.|Ms\.|Shri|Smt\.)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)",
]
_HI_THIRD_PARTY_NAME = [
    r"(?<!मेरा )नाम\s+([^\s]+(?:\s+[^\s]+)?)\s+(?:है|हूं)",
    r"श्री\s+([^\s]+(?:\s+[^\s]+)?)",
    r"श्रीमती\s+([^\s]+(?:\s+[^\s]+)?)",
]


def find_person_names(text: str, language: str) -> List[Dict[str, Any]]:
    """
    Person names, in source order of the rules: the self-identified name
    (find_complainant_names), then names after an honorific or a
    third-party "name is". These carry no role; a self-identified name is
    marked ``self_identified``. A span found by two rules is listed once.
    """
    text = text or ""
    found = find_complainant_names(text)
    english = _collect('PER', 'person_name', _EN_THIRD_PARTY_NAME, text)
    if language == 'hi':
        found += _collect('PER', 'person_name', _HI_THIRD_PARTY_NAME, text)
    found += english
    seen, unique = set(), []
    for entry in found:
        key = (entry['start'], entry['end'])
        if key not in seen:
            seen.add(key)
            unique.append(entry)
    return unique


# Capitalized words that follow a preposition but are not places
_NOT_A_PLACE = (
    r"(?:I|January|February|March|April|May|June|July|August|September|October|November|December"
    r"|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
)
# Generic place words: never a location on their own, only with a name or number
GENERIC_PLACE_WORDS = {
    "sector", "market", "road", "street", "colony", "nagar", "bank", "station", "block",
    "phase", "house", "सेक्टर", "मार्केट", "मार्किट", "बाजार", "बाज़ार", "बैंक", "कॉलोनी",
}
_GENERIC_FOLDED = {fold(w) for w in GENERIC_PLACE_WORDS}
_HI_PLACE_STOPWORDS = (
    "के|की|का|में|से|पर|को|एक|उस|इस|वह|यह|वो|ये|और|मैं|मेरे|मेरी|मेरा|हम|पास|किसी|जब|तब|"
    "फिर|तभी|था|थी|थे|है|हैं|हूं|हूँ|ने|भी|तो|कुछ|अपने|अपनी|अपना|उसके|उनके|वाले|वाली|लिए|बाद"
)
_HI_WORD = rf"(?<![\wऀ-ॿ])(?!(?:{_HI_PLACE_STOPWORDS})(?![\wऀ-ॿ]))[ऀ-ॿ]+"
_HI_TOKEN = rf"(?:{_HI_WORD}|[A-Za-z]+|\d+)"
_HI_PLACE_SUFFIX = "खंड|खण्ड|नगर|विहार|कॉलोनी|मार्ग|चौक|एन्क्लेव"
_HI_MARKET = "मार्केट|मार्किट|बाजार|बाज़ार|market|Market"

_EN_PLACES = [
    rf"\b(?i:near|at|in|from|towards?)\s+(?i:the\s+)?(?!{_NOT_A_PLACE}\b)([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*(?:\s+(?:Market|Nagar|Colony|Sector|Road|Street|Bank|Station))?(?:\s+\d+[A-Z]?\b)?)",
    rf"(?i:Sector)\s+\d+[A-Z]?\b(?:,?\s+(?!{_NOT_A_PLACE}\b)[A-Z][a-z]+)?",
    r"(?i)\b(?:Gurugram|Delhi|Mumbai|Bangalore|Chennai|Kolkata|Hyderabad|Noida|Ghaziabad)\b",
    r"(?i)House\s+No\.?\s*\d+",
]
_HI_PLACES = [
    r"(?:सेक्टर|(?i:sector))\s*\d+",
    r"(?:गांधी नगर|Gandhi Nagar)",
    r"(?:गुरुग्राम|दिल्ली|मुंबई|नोएडा|गाजियाबाद|ग़ाज़ियाबाद)",
    rf"{_HI_WORD}(?:\s+{_HI_WORD})?\s+(?:{_HI_PLACE_SUFFIX})(?:\s+(?:{_HI_MARKET}))?(?![\wऀ-ॿ])",
    rf"{_HI_WORD}(?:\s+{_HI_WORD})?\s+(?:{_HI_MARKET})(?![\wऀ-ॿ])",
    r"(?<![\wऀ-ॿ])[ऀ-ॿ]{2,}(?:नगर|पुरम|विहार|गंज)(?![\wऀ-ॿ])",
    r"बैंक शाखा",
    r"मकान नंबर\s*\d+",
    rf"(?:मैं|हम)\s+({_HI_TOKEN}(?:\s+(?:के\s+)?{_HI_TOKEN}){{0,3}})\s+में\s+(?:रहता|रहती|रहते)(?![\wऀ-ॿ])",
]


def is_bare_generic(value: str) -> bool:
    """True for a value made only of generic place words ("Sector", "Market Road")."""
    words = value.split()
    return bool(words) and all(fold(w) in _GENERIC_FOLDED for w in words)


def find_locations(text: str, language: str) -> List[Dict[str, Any]]:
    """Place mentions (Hindi patterns for Hindi cases, then the English ones).
    Overlaps and roles are resolved by the extraction service."""
    text = text or ""
    found = _collect('LOC', 'location', _HI_PLACES, text) if language == 'hi' else []
    return found + _collect('LOC', 'location', _EN_PLACES, text)
