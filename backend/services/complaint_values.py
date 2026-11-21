"""
Grounded reading of dates, times, amounts and place roles in a complaint.

Used by the extraction service (to find and annotate values) and by the FIR
draft service (to render them). Pure functions: no model, no I/O.

Correctness rules (the same as for every other extracted value):
- Every value found is a span of the source text. Its original wording is
  kept; a normalized reading is added beside it, never in its place.
- Nothing is guessed. A relative date ("कल", "yesterday") is not converted. A
  numeric date with two possible day/month readings, a two-digit year, a
  time without morning/evening, or a number phrase that cannot be read
  unambiguously gets no normalized value and a review reason for the officer.
- A place gets a role (residence or place of occurrence) only from an
  explicit cue next to it. Without one, or with cues for both roles, its role
  is None: undetermined, for the officer to confirm.

Supported forms (deliberately limited; anything else is simply not read):
- Hindi number words in Devanagari (0-99, सौ, हज़ार, लाख, करोड़, डेढ़, ढाई,
  साढ़े, सवा, पौने), with or without nukta and chandrabindu; digits.
- Month names in Latin script and in Devanagari.
- Dates: "18 November 2026", "अठारह November दो हज़ार छब्बीस", "22 मार्च
  2026", "the 19th of November", "November 19, 2026", "11/19/2026".
- Times: "8:15 PM", "08:15PM", "8 pm", "9:30 in the evening", "8 o'clock",
  "शाम करीब साढ़े सात बजे", "रात दो बजे", "सात बजकर दस मिनट".
- Relative dates: yesterday, day before yesterday, last night, कल, परसों,
  बीती रात, पिछली रात.
- Amounts: a number followed by रुपए/रुपये/rupees/Rs/₹ or preceded by
  Rs/₹/INR, including "X और फिर Y रुपए" (both X and Y are amounts).
"""

import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------- folding

_DEV = "ऀ-ॿ"
_NUKTA = "़"
# Precomposed nukta letters -> base letter (the nukta itself is dropped)
_PRECOMPOSED_NUKTA = {
    "क़": "क", "ख़": "ख", "ग़": "ग", "ज़": "ज",
    "ड़": "ड", "ढ़": "ढ", "फ़": "फ", "य़": "य",
}
_BASE_TO_PRECOMPOSED = {base: pre for pre, base in _PRECOMPOSED_NUKTA.items()}
_CHANDRABINDU, _ANUSVARA = "ँ", "ं"


def fold(word: str) -> str:
    """Spelling-insensitive key: no nukta, chandrabindu as anusvara, lower case."""
    word = "".join(_PRECOMPOSED_NUKTA.get(c, c) for c in word)
    return word.replace(_NUKTA, "").replace(_CHANDRABINDU, _ANUSVARA).lower()


def _flex(word: str) -> str:
    """Regex for a word that tolerates nukta/chandrabindu spelling variants."""
    out = []
    for c in fold(word):
        if c in _BASE_TO_PRECOMPOSED:
            out.append(f"(?:{c}{_NUKTA}?|{_BASE_TO_PRECOMPOSED[c]})")
        elif c == _ANUSVARA:
            out.append(f"[{_CHANDRABINDU}{_ANUSVARA}]")
        else:
            out.append(re.escape(c))
    return "".join(out)


def _alternation(words) -> str:
    """Longest-first alternation of flexible word patterns."""
    return "|".join(_flex(w) for w in sorted(set(words), key=len, reverse=True))


# Word boundaries that also treat Devanagari vowel signs as word characters
_LB = rf"(?<![\w{_DEV}])"
_RB = rf"(?![\w{_DEV}])"

# ---------------------------------------------------------------- numbers

_UNIT_WORDS = {
    0: "शून्य", 1: "एक", 2: "दो", 3: "तीन", 4: "चार", 5: "पांच पाँच", 6: "छह छः छे",
    7: "सात", 8: "आठ", 9: "नौ", 10: "दस", 11: "ग्यारह", 12: "बारह", 13: "तेरह",
    14: "चौदह", 15: "पंद्रह पन्द्रह", 16: "सोलह", 17: "सत्रह", 18: "अठारह अट्ठारह",
    19: "उन्नीस", 20: "बीस", 21: "इक्कीस", 22: "बाईस", 23: "तेईस", 24: "चौबीस",
    25: "पच्चीस", 26: "छब्बीस", 27: "सत्ताईस", 28: "अट्ठाईस अठाईस", 29: "उनतीस",
    30: "तीस", 31: "इकतीस इकत्तीस", 32: "बत्तीस", 33: "तैंतीस तेंतीस", 34: "चौंतीस",
    35: "पैंतीस", 36: "छत्तीस", 37: "सैंतीस", 38: "अड़तीस", 39: "उनतालीस उनचालीस",
    40: "चालीस", 41: "इकतालीस", 42: "बयालीस", 43: "तैंतालीस", 44: "चौवालीस चवालीस",
    45: "पैंतालीस", 46: "छियालीस", 47: "सैंतालीस", 48: "अड़तालीस", 49: "उनचास",
    50: "पचास", 51: "इक्यावन", 52: "बावन", 53: "तिरपन तिरेपन", 54: "चौवन चव्वन",
    55: "पचपन", 56: "छप्पन", 57: "सत्तावन", 58: "अट्ठावन अठावन", 59: "उनसठ",
    60: "साठ", 61: "इकसठ", 62: "बासठ", 63: "तिरसठ", 64: "चौंसठ", 65: "पैंसठ",
    66: "छियासठ", 67: "सड़सठ सरसठ", 68: "अड़सठ", 69: "उनहत्तर", 70: "सत्तर",
    71: "इकहत्तर", 72: "बहत्तर", 73: "तिहत्तर", 74: "चौहत्तर", 75: "पचहत्तर",
    76: "छिहत्तर", 77: "सतहत्तर", 78: "अठहत्तर", 79: "उन्यासी उनासी", 80: "अस्सी",
    81: "इक्यासी", 82: "बयासी", 83: "तिरासी", 84: "चौरासी", 85: "पचासी",
    86: "छियासी", 87: "सत्तासी", 88: "अट्ठासी", 89: "नवासी", 90: "नब्बे",
    91: "इक्यानवे इक्यानबे", 92: "बानवे बानबे", 93: "तिरानवे तिरानबे",
    94: "चौरानवे चौरानबे", 95: "पचानवे पंचानबे पचानबे", 96: "छियानवे छियानबे",
    97: "सत्तानवे सत्तानबे", 98: "अट्ठानवे अट्ठानबे", 99: "निन्यानवे निन्यानबे",
}
_UNITS: Dict[str, float] = {fold(w): v for v, ws in _UNIT_WORDS.items() for w in ws.split()}
_UNITS.update({fold("डेढ़"): 1.5, fold("ढाई"): 2.5})
_MODIFIERS = {fold("साढ़े"): 0.5, fold("सवा"): 0.25, fold("पौने"): -0.25}
_MULTIPLIERS = {
    fold("सौ"): 100, fold("हज़ार"): 1000, fold("लाख"): 100000, fold("करोड़"): 10 ** 7,
    "hundred": 100, "thousand": 1000, "lakh": 100000, "lakhs": 100000,
    "crore": 10 ** 7, "crores": 10 ** 7,
}

_DEVANAGARI_NUMBER_WORDS = [w for w in list(_UNITS) + list(_MODIFIERS) + list(_MULTIPLIERS)
                            if re.search(f"[{_DEV}]", w)]
_NUMBER_WORD = rf"(?:{_alternation(_DEVANAGARI_NUMBER_WORDS)}|(?i:hundred|thousand|lakhs?|crores?))"
_UNIT_WORD = _alternation([w for w in _UNITS if re.search(f"[{_DEV}]", w)])
_DIGITS = r"\d{1,3}(?:,\d{2,3})+|\d+(?:\.\d+)?"
_NUM_TOKEN = rf"{_LB}(?:{_DIGITS}|{_NUMBER_WORD}){_RB}"
NUMBER_PHRASE = rf"{_NUM_TOKEN}(?:\s+{_NUM_TOKEN})*"
_HAS_NUMBER_WORD = re.compile(rf"{_LB}{_NUMBER_WORD}{_RB}")


def parse_number(phrase: str) -> Optional[float]:
    """
    Value of a number phrase ("चौबीस हज़ार उन्नीस सौ निन्यानवे" = 25999,
    "साढ़े सात" = 7.5, "60 हज़ार" = 60000), or None when it cannot be read
    unambiguously ("दो तीन": two or three; a dangling "साढ़े").
    """
    total, current, modifier, previous = 0.0, None, None, None
    for token in phrase.split():
        key = fold(token)
        if re.fullmatch(_DIGITS, token):
            kind, value = "unit", float(token.replace(",", ""))
        elif key in _UNITS:
            kind, value = "unit", _UNITS[key]
        elif key in _MODIFIERS:
            if modifier is not None or previous == "unit":
                return None
            modifier, previous = _MODIFIERS[key], "modifier"
            continue
        elif key in _MULTIPLIERS:
            kind, value = "multiplier", _MULTIPLIERS[key]
        else:
            return None

        if kind == "unit":
            if previous == "unit":
                return None  # two numbers in a row: an approximation, not one value
            if modifier is not None:
                value, modifier = value + modifier, None
            current = (current or 0) + value
        else:
            if modifier is not None:
                return None
            base = current if current is not None else 1
            if value == 100:
                current = base * 100
            else:
                total, current = total + base * value, None
        previous = kind
    if modifier is not None or previous is None:
        return None
    return total + (current or 0)


def _as_number(value: float):
    return int(value) if float(value).is_integer() else value

# ---------------------------------------------------------------- dates

_MONTHS_LATIN = ["january", "february", "march", "april", "may", "june", "july",
                 "august", "september", "october", "november", "december"]
_MONTHS_DEVANAGARI = {
    1: "जनवरी", 2: "फरवरी फ़रवरी", 3: "मार्च", 4: "अप्रैल अप्रेल", 5: "मई", 6: "जून",
    7: "जुलाई", 8: "अगस्त", 9: "सितंबर सितम्बर", 10: "अक्टूबर अक्तूबर",
    11: "नवंबर नवम्बर", 12: "दिसंबर दिसम्बर",
}
_MONTH_NUMBER = {name: i + 1 for i, name in enumerate(_MONTHS_LATIN)}
_MONTH_NUMBER.update({fold(w): m for m, ws in _MONTHS_DEVANAGARI.items() for w in ws.split()})
_MONTH = (rf"(?:(?i:{'|'.join(_MONTHS_LATIN)})|"
          rf"{_alternation([w for ws in _MONTHS_DEVANAGARI.values() for w in ws.split()])})")

MONTH_NAMES = {
    "en": [m.capitalize() for m in _MONTHS_LATIN],
    "hi": ["जनवरी", "फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त",
           "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
}

_DAY = rf"{_LB}(?:\d{{1,2}}(?:st|nd|rd|th)?|{_UNIT_WORD}){_RB}"
_DATE_DMY = re.compile(
    rf"(?:{_LB}(?i:the)\s+)?(?P<day>{_DAY})\s+(?:(?i:of)\s+)?(?P<month>{_MONTH}){_RB}"
    rf"(?:\s*,?\s*(?P<year>{NUMBER_PHRASE}))?")
_DATE_MDY = re.compile(
    rf"{_LB}(?P<month>{_MONTH})\s+(?:(?i:the)\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?{_RB}"
    rf"(?:\s*,?\s*(?P<year>\d{{4}}){_RB})?")
_DATE_NUMERIC = re.compile(rf"{_LB}(?P<a>\d{{1,2}})([/-])(?P<b>\d{{1,2}})\2(?P<y>\d{{4}}|\d{{2}}){_RB}")

# ---------------------------------------------------------------- times

_PERIOD_HI = _alternation(["सुबह", "सवेरे", "दोपहर", "शाम", "रात"])
_APPROX = rf"(?:{_alternation(['करीब', 'लगभग', 'तकरीबन', 'तक़रीबन'])}|(?i:approximately|approx\.?|around|about))"
_TIME_HI = re.compile(
    rf"(?:{_LB}(?P<p1>{_PERIOD_HI})\s+(?:(?:को|के)\s+)?)?(?:{_LB}{_APPROX}\s+)?"
    rf"(?P<num>{_LB}\d{{1,2}}:\d{{2}}|{NUMBER_PHRASE})\s+"
    rf"(?:{_flex('बजकर')}\s+(?P<min>{NUMBER_PHRASE})\s+{_flex('मिनट')}|{_flex('बजे')}){_RB}"
    rf"(?:\s+(?P<p2>{_PERIOD_HI}){_RB})?")
_CONTEXT_EN = r"(?i:in\s+the\s+(?:morning|afternoon|evening)|at\s+night)"
_AMPM = r"(?i:a\.m\.|p\.m\.|am|pm)"
_TIME_CLOCK = re.compile(
    rf"(?<![\w{_DEV}:])(?P<h>\d{{1,2}}):(?P<m>\d{{2}})(?:\s*(?P<ampm>{_AMPM}))?{_RB}"
    rf"(?:\s+(?P<ctx>{_CONTEXT_EN}))?")
# The lookbehind excludes ':' and '.', so "15PM" inside "08:15PM" is not a time
_TIME_AMPM = re.compile(
    rf"(?<![\w{_DEV}:.])(?P<h>\d{{1,2}})\s*(?P<ampm>{_AMPM}){_RB}(?:\s+(?P<ctx>{_CONTEXT_EN}))?")
_TIME_OCLOCK = re.compile(
    rf"(?<![\w{_DEV}:.])(?P<h>\d{{1,2}})\s+(?i:o'?clock){_RB}(?:\s+(?P<ctx>{_CONTEXT_EN}))?")

_RELATIVE = re.compile(
    rf"(?i:{_LB}(?:the\s+)?(?:day\s+before\s+yesterday|yesterday|last\s+night){_RB})|"
    rf"{_LB}(?:{_flex('परसों')}|{_flex('बीती')}\s+{_flex('रात')}|{_flex('पिछली')}\s+{_flex('रात')}|{_flex('कल')}){_RB}")

# ---------------------------------------------------------------- reading values


def _year(phrase: Optional[str]) -> Tuple[Optional[int], bool]:
    """(year, ok). ok is False for a phrase that is not a plausible year."""
    if not phrase:
        return None, True
    value = parse_number(phrase)
    if value is None or not float(value).is_integer() or not 1900 <= value <= 2100:
        return None, False
    return int(value), True


def _day(token: str) -> Optional[int]:
    token = re.sub(r"(?:st|nd|rd|th)$", "", token)
    value = parse_number(token)
    if value is None or not float(value).is_integer():
        return None
    return int(value)


def _date_reading(day: Optional[int], month: int, year: Optional[int]) -> Dict[str, Any]:
    """Normalized reading of a calendar date; invalid dates are flagged, not repaired."""
    if day is None:
        return {"normalized": None, "review": "invalid"}
    try:
        date(year or 2000, month, day)  # 2000 is a leap year: 29 February is allowed without a year
    except ValueError:
        return {"normalized": None, "review": "invalid"}
    if year is None:
        return {"normalized": None, "review": "year_not_stated", "reading": {"day": day, "month": month}}
    return {"normalized": f"{year:04d}-{month:02d}-{day:02d}", "review": None,
            "reading": {"day": day, "month": month, "year": year}}


def _time_reading(hour: float, minute: int, meridiem: Optional[str]) -> Dict[str, Any]:
    """
    Normalized 24-hour reading. meridiem is 'am', 'pm', a Hindi period word
    (folded) or None. Without one, a 1-12 hour is ambiguous and not converted.
    """
    if not float(hour).is_integer():
        fraction = hour - int(hour)
        if minute or fraction not in (0.25, 0.5, 0.75):
            return {"normalized": None, "review": "invalid"}
        hour, minute = int(hour), int(fraction * 60)
    hour = int(hour)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return {"normalized": None, "review": "invalid"}

    if meridiem in ("am", "pm"):
        if not 1 <= hour <= 12:
            return {"normalized": None, "review": "invalid"}
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    elif meridiem:  # Hindi period of day
        if hour > 12:
            pass  # already 24-hour
        elif meridiem in (fold("सुबह"), fold("सवेरे")):
            hour = 0 if hour == 12 else hour
        elif meridiem == fold("दोपहर"):
            hour = hour if hour == 12 else hour + 12
        elif meridiem == fold("शाम"):
            hour = hour if hour == 12 else hour + 12
        elif meridiem == fold("रात"):
            # "रात दो बजे" is 02:00; "रात नौ बजे" is 21:00; "रात बारह बजे" is midnight
            hour = 0 if hour == 12 else (hour if hour <= 4 else hour + 12)
    elif 1 <= hour <= 12:
        return {"normalized": None, "review": "am_pm_not_stated",
                "reading": {"hour": hour, "minute": minute}}
    return {"normalized": f"{hour:02d}:{minute:02d}", "review": None,
            "reading": {"hour": hour, "minute": minute}}


def _english_meridiem(ampm: Optional[str], context: Optional[str]) -> Optional[str]:
    if ampm:
        return "am" if ampm.lower().startswith("a") else "pm"
    if context:
        context = context.lower()
        return "am" if "morning" in context else "pm"
    return None


def _span(match: re.Match, kind: str, reading: Dict[str, Any], end: Optional[int] = None) -> Dict[str, Any]:
    start, stop = match.start(), (end if end is not None else match.end())
    text = match.string[start:stop]
    numeric_date = kind == "date" and _DATE_NUMERIC.fullmatch(text) is not None
    return {
        "start": start, "end": stop, "text": text, "kind": kind,
        "normalized": reading.get("normalized"),
        "review": reading.get("review"),
        "reading": reading.get("reading"),
        # Worth showing the reading beside the original wording: it is in
        # words, numeric (day/month order), or needs the officer's attention
        "annotate": bool(reading.get("review") or numeric_date or _HAS_NUMBER_WORD.search(text)),
    }


def find_temporal_spans(text: str) -> List[Dict[str, Any]]:
    """
    Every date, time and relative-date expression in text, as source spans
    with a normalized reading (or a review reason). Spans contained in a
    longer span are dropped; partly overlapping spans are both kept.
    """
    text = text or ""
    spans: List[Dict[str, Any]] = []

    for m in _RELATIVE.finditer(text):
        spans.append(_span(m, "relative", {"normalized": None, "review": "relative"}))

    for m in _DATE_NUMERIC.finditer(text):
        a, b, y = int(m.group("a")), int(m.group("b")), m.group("y")
        if len(y) == 2:
            reading = {"normalized": None, "review": "two_digit_year"}
        elif a > 12 and b <= 12:
            reading = _date_reading(a, b, int(y))           # day/month
        elif b > 12 and a <= 12:
            reading = _date_reading(b, a, int(y))           # month/day: the only valid reading
        elif a == b:
            reading = _date_reading(a, a, int(y))
        elif a <= 12 and b <= 12:
            reading = {"normalized": None, "review": "day_month_order"}
        else:
            reading = {"normalized": None, "review": "invalid"}
        spans.append(_span(m, "date", reading))

    for pattern in (_DATE_DMY, _DATE_MDY):
        for m in pattern.finditer(text):
            month = _MONTH_NUMBER[fold(m.group("month"))]
            year, ok = _year(m.group("year"))
            end = m.end() if ok else m.end("month")  # not a year: not part of the date
            spans.append(_span(m, "date", _date_reading(_day(m.group("day")), month, year), end))

    for m in _TIME_HI.finditer(text):
        num = m.group("num")
        if ":" in num:
            hour, minute = float(num.split(":")[0]), int(num.split(":")[1])
        else:
            hour, minute = parse_number(num), 0
            if m.group("min"):
                extra = parse_number(m.group("min"))
                minute = int(extra) if extra is not None and float(extra).is_integer() else -1
        period = m.group("p1") or m.group("p2")
        if hour is None or minute < 0:
            reading = {"normalized": None, "review": "invalid"}
        else:
            reading = _time_reading(hour, minute, fold(period) if period else None)
        spans.append(_span(m, "time", reading))

    for m in _TIME_CLOCK.finditer(text):
        hour, minute = int(m.group("h")), int(m.group("m"))
        meridiem = _english_meridiem(m.group("ampm"), m.group("ctx"))
        spans.append(_span(m, "time", _time_reading(hour, minute, meridiem)))

    for pattern in (_TIME_AMPM, _TIME_OCLOCK):
        for m in pattern.finditer(text):
            meridiem = _english_meridiem(m.groupdict().get("ampm"), m.group("ctx"))
            spans.append(_span(m, "time", _time_reading(int(m.group("h")), 0, meridiem)))

    return _drop_contained(spans)


def _drop_contained(spans: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop exact duplicates and spans inside a longer span; order by position."""
    kept: List[Dict[str, Any]] = []
    for span in sorted(spans, key=lambda s: (-(s["end"] - s["start"]), s["start"])):
        if any(k["start"] <= span["start"] and span["end"] <= k["end"] for k in kept):
            continue
        kept.append(span)
    return sorted(kept, key=lambda s: (s["start"], s["end"]))


def normalize_temporal(value: str) -> Optional[Dict[str, Any]]:
    """
    Reading of a single stored date/time value (an entry of ``dates``), or
    None when the whole value is not a recognised expression (for example an
    officer's free-text edit).
    """
    value = (value or "").strip()
    for span in find_temporal_spans(value):
        if span["start"] == 0 and span["end"] == len(value):
            return span
    return None

# ---------------------------------------------------------------- amounts

_CURRENCY_AFTER = (rf"(?:{_alternation(['रुपए', 'रुपये', 'रुपया', 'रुपयों', 'रूपए', 'रूपये'])}"
                   rf"|(?i:rupees?|rs\.?|inr)|₹)")
_CURRENCY_BEFORE = r"(?:₹|(?i:rs\.?|inr)(?=\s*\d)|रु\.?)"
_AND_THEN = rf"\s+(?:{_flex('और')}|(?i:and))(?:\s+(?:{_flex('फिर')}|(?i:then)))?\s+"
_AMOUNT_AFTER = re.compile(
    rf"(?P<chain>{NUMBER_PHRASE}(?:{_AND_THEN}{NUMBER_PHRASE})*)\s*{_CURRENCY_AFTER}(?![\w{_DEV}])")
_AMOUNT_BEFORE = re.compile(rf"(?<![\w{_DEV}]){_CURRENCY_BEFORE}\s*(?P<num>{NUMBER_PHRASE})")
_APPROX_BEFORE = re.compile(rf"(?:{_APPROX})\s*$")


def find_amounts(text: str) -> List[Dict[str, Any]]:
    """
    Money amounts stated with a currency word or sign, as source spans of the
    number with its value in rupees (None when the number is unclear).

    Amounts coordinated under one currency word ("X और फिर Y रुपए") share a
    'chain' number; any other amount has chain None.
    """
    text = text or ""
    found: Dict[Tuple[int, int], Dict[str, Any]] = {}

    def add(start: int, end: int, chain: Optional[int] = None):
        if (start, end) in found:
            return
        phrase = text[start:end]
        value = parse_number(phrase)
        found[(start, end)] = {
            "start": start, "end": end, "text": phrase, "kind": "amount", "currency": "INR",
            "normalized": _as_number(value) if value is not None else None,
            "review": None if value is not None else "unclear_number",
            "approximate": bool(_APPROX_BEFORE.search(text[max(0, start - 20):start])),
            "chain": chain,
        }

    for index, m in enumerate(_AMOUNT_AFTER.finditer(text)):
        parts = list(re.finditer(NUMBER_PHRASE, m.group("chain")))
        for part in parts:
            add(m.start("chain") + part.start(), m.start("chain") + part.end(),
                index if len(parts) > 1 else None)
    for m in _AMOUNT_BEFORE.finditer(text):
        add(m.start("num"), m.end("num"))
    return [found[key] for key in sorted(found)]


# ---------------------------------------------------------------- amount totals

_TOTAL_BEFORE = re.compile(
    rf"(?:(?i:\btotal|\boverall|\baltogether)|{_flex('कुल')}|{_flex('टोटल')})"
    rf"(?:\s+(?:(?i:of|amount)|{_flex('मिलाकर')}|मिला\s+कर|{_flex('रकम')}|{_flex('राशि')}))?"
    rf"(?:\s+{_APPROX})?\s*(?:(?:₹|(?i:rs\.?|inr)|रु\.?)\s*)?$")
_TOTAL_AFTER = re.compile(rf"^\s*(?:{_CURRENCY_AFTER})?\s*(?i:in\s+total|altogether)\b")

# What happened to the money, read from the words around an amount
_TRANSACTION_CUES = {
    "outflow": re.compile(
        rf"(?i:\b(?:debit(?:ed)?|deduct(?:ed)?|withdrawn|withdrew|transferred|stolen|lost|gone)\b)"
        rf"|डेबिट|ट्रांसफर|कट(?:े|ा|ी|\s+गए|\s+गया|\s+गई)(?![\w{_DEV}])|{_flex('निकल')}"
        rf"|चले\s+गए|चला\s+गया|चली\s+गई|{_flex('उड़ा')}|गायब"),
    "payment": re.compile(
        rf"(?i:\b(?:paid|pay|payment)\b)|{_flex('भुगतान')}"
        rf"|(?<![\w{_DEV}])(?:दिए|दिये|दिया|दी)(?![\w{_DEV}])"),
    # Price or value of an item: never part of a transaction total
    "value": re.compile(
        rf"(?i:\b(?:price|priced|worth|costs?|value|valued)\b)|{_flex('कीमत')}|मूल्य|{_flex('दाम')}"),
}
_SEQUENCE_BEFORE = re.compile(
    rf"(?:(?i:\b(?:then|again|another|second|third|next|later|after\s+that)\b)"
    rf"|{_flex('फिर')}|{_flex('दोबारा')}|दूसरी|तीसरी|(?:उसके|इसके)\s+बाद)")


def _clause_window(text: str, start: int, end: int, left: int, right: int) -> Tuple[str, str]:
    """Words before and after a span, not crossing a sentence end."""
    before = text[max(0, start - left):start]
    cut = [m.end() for m in _CLAUSE_END.finditer(before)]
    before = before[cut[-1]:] if cut else before
    after = text[end:end + right]
    stop = _CLAUSE_END.search(after)
    return before, (after[:stop.start()] if stop else after)


def _transaction(text: str, start: int, end: int) -> Optional[str]:
    """The kind of transaction around a span; None if unclear or mixed."""
    before, after = _clause_window(text, start, end, 25, 45)
    kinds = {kind for kind, cue in _TRANSACTION_CUES.items() if cue.search(before) or cue.search(after)}
    if "value" in kinds:
        return "value"
    return kinds.pop() if len(kinds) == 1 else None


def _is_total(text: str, amount: Dict[str, Any]) -> bool:
    before, after = _clause_window(text, amount["start"], amount["end"], 30, 30)
    return bool(_TOTAL_BEFORE.search(before) or _TOTAL_AFTER.match(after))


def _units(amounts: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Amounts grouped into coordinated chains; any other amount is a unit of its own."""
    units: List[List[Dict[str, Any]]] = []
    for amount in amounts:
        if amount["chain"] is not None and units and units[-1][0]["chain"] == amount["chain"]:
            units[-1].append(amount)
        else:
            units.append([amount])
    return units


def check_amount_totals(text: str) -> List[Dict[str, Any]]:
    """
    Compare an explicitly stated total with the individual amounts it is the
    total of, and return a review warning when they cannot be confirmed to
    agree. Nothing is corrected: the warning only reports the values as stated.

    The amounts are compared only when the statement establishes that they
    are parts of that total. That means all of these:
    - exactly one amount is marked as a total ("total", "कुल", "in total");
    - the total and at least two other amounts describe the same kind of
      transaction (money leaving the account, or payments made);
    - those amounts are linked as one sequence: coordinated under one
      currency word ("X और फिर Y रुपए"), or each later one introduced by a
      sequence word (फिर, then, again, another...).
    Amounts described as a price or value never count. Otherwise (no total,
    several totals, other amounts of the same kind outside the sequence)
    nothing is compared and no warning is made.

    Returns [] when the amounts agree. Otherwise one warning: 'mismatch' (the
    sum differs from the total) or 'unverifiable' (a number in the
    comparison could not be read unambiguously).
    """
    text = text or ""
    amounts = find_amounts(text)
    totals = [a for a in amounts if _is_total(text, a)]
    if len(totals) != 1:
        return []
    total = totals[0]

    # A coordinated chain shares one verb: read its transaction from the whole chain
    kinds: Dict[int, Optional[str]] = {}
    for unit in _units(amounts):
        kind = _transaction(text, unit[0]["start"], unit[-1]["end"])
        for amount in unit:
            kinds[id(amount)] = kind

    kind = kinds[id(total)]
    if kind in (None, "value"):
        return []
    parts = [a for a in amounts if a is not total and kinds[id(a)] == kind]
    if len(parts) < 2:
        return []
    units = _units(parts)
    if len(units) > 1:
        for unit in units[1:]:
            before, _ = _clause_window(text, unit[0]["start"], unit[0]["end"], 35, 0)
            if not _SEQUENCE_BEFORE.search(before):
                return []  # not established as one sequence: do not add them up

    values = [a["normalized"] for a in parts]
    unreadable = total["normalized"] is None or any(v is None for v in values)
    calculated = None if unreadable else _as_number(sum(values))
    if not unreadable and abs(calculated - total["normalized"]) < 0.005:
        return []

    start = min(a["start"] for a in parts + [total])
    end = max(a["end"] for a in parts + [total])

    def described(a):
        return {"word": a["text"], "start": a["start"], "end": a["end"], "normalized": a["normalized"],
                "approximate": a["approximate"]}

    return [{
        "warning": "amount_total_unverifiable" if unreadable else "amount_total_mismatch",
        "status": "unverifiable" if unreadable else "mismatch",
        "start": start, "end": end, "text": text[start:end],
        "transaction": kind,
        "components": [described(a) for a in parts],
        "calculated_sum": calculated,
        "stated_total": described(total),
        "discrepancy": None if unreadable else _as_number(total["normalized"] - calculated),
        "approximate": any(a["approximate"] for a in parts + [total]),
        "currency": "INR",
    }]

# ---------------------------------------------------------------- location roles

_CLAUSE_END = re.compile(r"[.!?।\n]")
_RESIDENCE_BEFORE_EN = re.compile(
    r"(?i)\b(?:(?:i|we)\s+(?:live|reside|stay|am\s+living|am\s+staying|have\s+been\s+living)"
    r"|resident\s+of|my\s+(?:home|house|residence|address|flat)\s+is)"
    r"\s+(?:(?:in|at|on|near)\s+)?(?:the\s+)?(?:\S+\s+){0,4}$")
_OCCURRENCE_BEFORE_EN = re.compile(
    r"(?i)\b(?:near|outside|opposite|behind|beside|in\s+front\s+of|next\s+to|close\s+to"
    r"|(?:happened|occurred|took\s+place)\s+(?:in|at|near|on))\s+(?:the\s+)?$")
_RESIDENCE_BEFORE_HI = re.compile(rf"(?:{_LB}(?:मैं|हम)|मेरा\s+(?:घर|पता))\s+(?:\S+\s+){{0,5}}$")
_RESIDENCE_AFTER_HI = re.compile(
    r"^\s*(?:\S+\s+){0,4}?(?:में|पर)\s+(?:रहता|रहती|रहते|रह\s+(?:रहा|रही|रहे))(?![\wऀ-ॿ])")
_HOME_AFTER_HI = re.compile(
    r"^\s*(?:\S+\s+){0,3}?(?:(?:का|की|के)\s+निवासी|में\s+(?:है|हैं))(?![\wऀ-ॿ])")
_OCCURRENCE_AFTER_HI = re.compile(
    rf"^\s*(?:के|की)\s+(?:पास|बाहर|सामने|{_flex('नज़दीक')}|निकट|पीछे)(?![\w{_DEV}])")

RESIDENCE, OCCURRENCE = "residence", "incident"


def _clause_context(text: str, start: int, end: int, width: int = 80) -> Tuple[str, str]:
    left = text[max(0, start - width):start]
    cut = [m.end() for m in _CLAUSE_END.finditer(left)]
    left = left[cut[-1]:] if cut else left
    right = text[end:end + width]
    stop = _CLAUSE_END.search(right)
    return left, (right[:stop.start()] if stop else right)


def location_role(text: str, start: int, end: int) -> Optional[str]:
    """
    Role of the place at text[start:end] from the cue next to it: RESIDENCE
    ("I live in X", "मैं X में रहती हूं", "X का निवासी"), OCCURRENCE ("near X",
    "X के पास") or None when there is no cue or there are cues for both.
    """
    left, right = _clause_context(text, start, end)
    residence = bool(
        _RESIDENCE_BEFORE_EN.search(left)
        or (_RESIDENCE_BEFORE_HI.search(left) and _RESIDENCE_AFTER_HI.match(right))
        or (re.search(r"मेरा\s+घर\s+(?:\S+\s+){0,3}$", left) and _HOME_AFTER_HI.match(right))
        or re.match(r"^\s*(?:\S+\s+){0,3}?(?:का|की|के)\s+निवासी", right)
    )
    occurrence = bool(_OCCURRENCE_BEFORE_EN.search(left) or _OCCURRENCE_AFTER_HI.match(right))
    if residence == occurrence:
        return None
    return RESIDENCE if residence else OCCURRENCE


def occurrences(text: str, value: str) -> List[Tuple[int, int]]:
    """Positions of value in text as a whole word sequence (not inside a word)."""
    if not value:
        return []
    pattern = re.compile(rf"{_LB}{re.escape(value)}{_RB}")
    return [(m.start(), m.end()) for m in pattern.finditer(text or "")]


def resolve_role(text: str, value: str) -> Optional[str]:
    """
    Role of a place value over all its occurrences in text: the one role
    its cues point to, or None when none do or they disagree.
    """
    roles = {location_role(text, s, e) for s, e in occurrences(text, value)} - {None}
    return roles.pop() if len(roles) == 1 else None
