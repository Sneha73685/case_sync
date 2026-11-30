"""
C10 offset property tests (Hypothesis).

For any transcript, built from rule-relevant fragments in Hindi, English and
romanised Hindi mixed with arbitrary Unicode text:

- every mention of every rule, and every raw_entities entry of the whole
  extraction that has offsets, satisfies the offset convention of
  services/extraction/rules.py: ``text[start:end] == word`` (an
  Aadhaar-like number: ``mask_digits(text[start:end]) == word``);
- every value of person_names, locations and dates is the word of such a
  mention;
- a planted Aadhaar-like number never appears unmasked in the output;
- the incident statement is the transcript (trimmed) with only digits
  of Aadhaar-like numbers changed.
"""

import asyncio
import json
import os
from datetime import date

from hypothesis import HealthCheck, given, settings, strategies as st

from services.extraction import extraction_service, rules

FRAGMENTS = [
    # names
    "My name is Asha Verma.", "I am Priya Sharma", "myself Ramesh Kumar", "His name is Raju.",
    "Mr. Sharma", "मेरा नाम सुमित कुमार है।", "मैं सीमा देवी बोल रही हूं", "mera naam Ravi hai",
    "उसका नाम राजू है", "श्री मोहन",
    # places
    "near Lake Road in Delhi", "Sector 15, Noida", "सेक्टर 14 में", "मयूर विहार", "अभय खंड market",
    "मैं गांधी नगर में रहता हूं", "House No 12",
    # dates and times
    "on 3 March 2026", "at 9:30 PM", "22 मार्च 2026 को", "रात 10 बजे", "12/05/2026", "yesterday",
    "the day before yesterday", "last night", "कल", "परसों", "बीती रात", "kal", "kal raat",
    "हुआ था", "गया", "आऊंगा", "aaunga", "tha",
    # amounts
    "₹5,000", "Rs. 2500", "25000 rupees", "साठ हज़ार रुपए", "डेढ़ लाख रुपये", "pachas hazaar rupaye",
    "do lakh rupaye", "लगभग", "lagbhag", "five thousand rupees", "do teen hazaar rupaye",
    # phones and vehicles
    "9876543210", "98765 43210", "+91 98765-43210", "011-2345 6789", "९८७६५४३२१०",
    "MH 12 AB 1234", "DL3CAB1234", "up 16 a 3", "22 BH 1234 AA",
    # Aadhaar context
    "Aadhaar", "आधार नंबर", "UID", "919876543210",
    # punctuation and glue
    ".", ",", "।", "\n", "-", "+", ":", "and", "और", "में", "है",
]

DEVANAGARI = st.characters(min_codepoint=0x0900, max_codepoint=0x097F)
ANY_TEXT = st.text(alphabet=st.one_of(DEVANAGARI, st.characters(codec="utf-8")), max_size=12)
PIECE = st.one_of(st.sampled_from(FRAGMENTS), ANY_TEXT, st.from_regex(r"[0-9०-९]{1,6}", fullmatch=True))
SEPARATOR = st.sampled_from([" ", "", "  ", "\n", ", ", "-"])


@st.composite
def transcripts(draw):
    pieces = draw(st.lists(st.tuples(PIECE, SEPARATOR), max_size=14))
    return "".join(piece + sep for piece, sep in pieces)


@st.composite
def aadhaar_numbers(draw):
    digits = draw(st.lists(st.sampled_from("0123456789"), min_size=12, max_size=12))
    digits = "".join(digits)
    sep = draw(st.sampled_from([" ", "-", ""]))
    if draw(st.booleans()):  # Devanagari digits
        digits = "".join(chr(ord("०") + int(d)) for d in digits)
    return sep.join([digits[:4], digits[4:8], digits[8:]])


RECORDING_DATES = st.one_of(st.none(), st.dates(min_value=date(2000, 1, 1), max_value=date(2099, 12, 31)))
RULES = [
    rules.find_phone_numbers, rules.find_vehicle_registrations, rules.find_amounts,
    rules.find_aadhaar_numbers, rules.find_complainant_names,
]
# CASESYNC_HYPOTHESIS_EXAMPLES runs more examples (e.g. 5000) for a deeper check.
# No example database: a run writes nothing into the repository.
PROPERTY_SETTINGS = settings(
    max_examples=int(os.environ.get("CASESYNC_HYPOTHESIS_EXAMPLES", "300")), deadline=None,
    database=None, suppress_health_check=[HealthCheck.too_slow])


def check_offsets(text, entries):
    for entry in entries:
        start, end, word = entry["start"], entry["end"], entry["word"]
        assert type(start) is int and type(end) is int, entry
        assert 0 <= start < end <= len(text), entry
        if entry.get("masked"):
            assert entry["entity_group"] == "AADHAAR"
            assert word == rules.mask_digits(text[start:end]), entry
            assert len(word) == end - start
        else:
            assert text[start:end] == word, entry


@PROPERTY_SETTINGS
@given(text=transcripts(), recording_date=RECORDING_DATES, language=st.sampled_from(["hi", "en"]))
def test_every_rule_mention_satisfies_the_offset_convention(text, recording_date, language):
    for rule in RULES:
        check_offsets(text, rule(text))
    check_offsets(text, rules.find_dates_and_times(text, recording_date))
    check_offsets(text, rules.find_person_names(text, language))
    check_offsets(text, rules.find_locations(text, language))


@PROPERTY_SETTINGS
@given(text=transcripts(), recording_date=RECORDING_DATES, language=st.sampled_from(["hi", "en"]))
def test_every_extracted_mention_satisfies_the_offset_convention(text, recording_date, language):
    result = asyncio.run(extraction_service.extract_entities(text, language, recording_date))

    spans = [e for e in result["raw_entities"] if "start" in e]
    check_offsets(text, spans)
    words = {e["word"] for e in spans if not e.get("masked")}
    for key in ("person_names", "locations", "dates"):
        assert set(result[key]) <= words, key

    # The incident is the transcript; only Aadhaar-like digits are masked
    stripped = text.strip()
    assert len(result["incident"]) == len(stripped)
    for original, shown in zip(stripped, result["incident"]):
        assert shown == original or shown == "X"


@PROPERTY_SETTINGS
@given(before=transcripts(), number=aadhaar_numbers(), after=transcripts(),
       language=st.sampled_from(["hi", "en"]))
def test_a_planted_aadhaar_number_never_leaves_unmasked(before, number, after, language):
    text = f"{before} {number} {after}"
    result = asyncio.run(extraction_service.extract_entities(text, language))
    assert number not in json.dumps(result, ensure_ascii=False)
    assert any(e["entity_group"] == "AADHAAR" and e["start"] <= text.index(number) < e["end"]
               for e in result["raw_entities"] if "start" in e)
    check_offsets(text, [e for e in result["raw_entities"] if "start" in e])
