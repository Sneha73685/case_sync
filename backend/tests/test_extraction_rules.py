"""
C10 rule tests (services/extraction/rules.py): positive and negative
fixtures per rule, the offset convention, relative dates against the
recording date, and Aadhaar masking through the whole extraction.

Fixture transcripts are synthetic. Aadhaar-like numbers in them are made up.
"""

import asyncio
import json
import logging
from datetime import date, datetime

import pytest

from services.extraction import extraction_service, rules


def words(found):
    return [m["word"] for m in found]


def assert_offsets(text, found):
    """The offset convention of rules.py, for every mention."""
    for m in found:
        assert isinstance(m["start"], int) and isinstance(m["end"], int)
        assert 0 <= m["start"] < m["end"] <= len(text)
        if m.get("masked"):
            assert m["word"] == rules.mask_digits(text[m["start"]:m["end"]])
        else:
            assert text[m["start"]:m["end"]] == m["word"]


def extract(text, language="en", recording_date=None):
    return asyncio.run(extraction_service.extract_entities(text, language, recording_date))


# ===================================================================== 1. Phone numbers

@pytest.mark.parametrize("text, expected, normalized", [
    ("Call me on 9876543210 please.", "9876543210", "+919876543210"),
    ("मेरा नंबर 98765 43210 है।", "98765 43210", "+919876543210"),
    ("number +91 98765-43210", "+91 98765-43210", "+919876543210"),
    ("number +919876543210.", "+919876543210", "+919876543210"),
    ("number 91 9876543210 hai", "91 9876543210", "+919876543210"),
    ("call 09876543210", "09876543210", "+919876543210"),
    ("office 011-2345 6789", "011-2345 6789", "01123456789"),
    ("मेरा नंबर ९८७६५४३२१० है", "९८७६५४३२१०", "+919876543210"),
    ("phone: 987 654 3210", "987 654 3210", "+919876543210"),
])
def test_phone_positive(text, expected, normalized):
    found = rules.find_phone_numbers(text)
    assert words(found) == [expected]
    assert found[0]["normalized"] == normalized
    assert_offsets(text, found)


@pytest.mark.parametrize("text", [
    "The amount was 5432109876 rupees",          # first digit 1-5: not a mobile
    "pin 123456 and code 98765",                  # too short
    "account 98765432101234",                     # 14 digits: not cut out of it
    "id ABC9876543210",                           # glued to letters
    "on 12-05-2024 at 10:30",                     # a date and a time
    "919876543210",                               # 12 digits without + : Aadhaar-like
    "number 00 1234 5678",                        # 0 + 0: no STD code
    "",
])
def test_phone_negative(text):
    assert rules.find_phone_numbers(text) == []


# ===================================================================== 2. Vehicle registrations

@pytest.mark.parametrize("text, expected, normalized", [
    ("The car MH 12 AB 1234 hit me", "MH 12 AB 1234", "MH12AB1234"),
    ("bike DL3CAB1234 was stolen", "DL3CAB1234", "DL3CAB1234"),
    ("गाड़ी UP-16-BT-4521 थी।", "UP-16-BT-4521", "UP16BT4521"),
    ("scooter hr26dk8337 nikla", "hr26dk8337", "HR26DK8337"),
    ("old car MH 12 1234", "MH 12 1234", "MH121234"),
    ("new car 22 BH 1234 AA", "22 BH 1234 AA", "22BH1234AA"),
    ("truck DL 1C AA 1", "DL 1C AA 1", "DL1CAA1"),
])
def test_vehicle_positive(text, expected, normalized):
    found = rules.find_vehicle_registrations(text)
    assert words(found) == [expected]
    assert found[0]["normalized"] == normalized
    assert_offsets(text, found)


@pytest.mark.parametrize("text", [
    "I went up 16 a 3 times",                     # lower case, number under 4 digits
    "as 12 a 5",                                  # same
    "XX 12 AB 1234",                              # not a state code
    "MH 12",                                      # no number
    "Sector 15 AB 1234",                          # not a state code
    "mh 12 1234",                                 # old form must be upper case
    "एमएच बारह एबी 1234",                         # Devanagari letters: not recognised
])
def test_vehicle_negative(text):
    assert rules.find_vehicle_registrations(text) == []


# ===================================================================== 3. Amounts

@pytest.mark.parametrize("text, expected, value", [
    ("He took ₹5,000 from me", "5,000", 5000),
    ("he took Rs. 2500", "2500", 2500),
    ("I lost 25000 rupees", "25000", 25000),
    ("उसने साठ हज़ार रुपए लिए", "साठ हज़ार", 60000),
    ("कीमत डेढ़ लाख रुपये थी", "डेढ़ लाख", 150000),
    ("usne pachas hazaar rupaye liye", "pachas hazaar", 50000),
    ("do lakh rupaye gaye", "do lakh", 200000),
    ("5 hazaar rupaiye", "5 hazaar", 5000),
    ("500 rupaye", "500", 500),
])
def test_amount_positive(text, expected, value):
    found = rules.find_amounts(text)
    assert words(found) == [expected]
    assert found[0]["normalized"] == value and found[0]["review"] is None
    assert found[0]["currency"] == "INR"
    assert_offsets(text, found)


def test_amount_approximate_is_recorded():
    (amount,) = rules.find_amounts("lagbhag 5 hazaar rupaye")
    assert amount["approximate"] is True
    (amount,) = rules.find_amounts("लगभग 25000 रुपये")
    assert amount["approximate"] is True


@pytest.mark.parametrize("text", [
    "I have 5000 friends",                        # no currency
    "do kaam jaldi",                              # "do" is a word here
    "uske saath 3 log the",                       # "saath" = with
    "Sector 15 market",
    "दो तीन लोग थे",
])
def test_amount_negative(text):
    assert rules.find_amounts(text) == []


def test_amount_not_read_when_an_english_number_word_precedes_it():
    """"five thousand rupees" is not read as 1000 (the old reading)."""
    (amount,) = rules.find_amounts("He took five thousand rupees")
    assert amount["normalized"] is None and amount["review"] == "unclear_number"


def test_amount_two_numbers_in_a_row_are_not_one_value():
    (amount,) = rules.find_amounts("do teen hazaar rupaye")  # "two or three thousand"
    assert amount["normalized"] is None and amount["review"] == "unclear_number"


# ===================================================================== 4. Absolute dates and times

@pytest.mark.parametrize("text, expected", [
    ("On 3 March 2026 at 9:30 PM it happened", ["3 March 2026", "9:30 PM"]),
    ("यह 22 मार्च 2026 को हुआ", ["22 मार्च 2026"]),
    ("रात 10 बजे की बात है", ["रात 10 बजे"]),
    ("on 12/05/2026", ["12/05/2026"]),
    ("शाम साढ़े सात बजे", ["शाम साढ़े सात बजे"]),
])
def test_absolute_dates_and_times_positive(text, expected):
    found = rules.find_dates_and_times(text)
    assert words(found) == expected
    assert all(m["kind"] != "relative" for m in found)
    assert_offsets(text, found)


@pytest.mark.parametrize("text", [
    "I have 3 brothers",
    "May I come in",
    "मार्च करते हुए लोग",
    "room 930",
])
def test_absolute_dates_and_times_negative(text):
    assert rules.find_dates_and_times(text) == []


# ===================================================================== 5. Relative dates

RECORDED = date(2026, 11, 20)


@pytest.mark.parametrize("text, expected, inferred", [
    ("It happened yesterday at the market", "yesterday", "2026-11-19"),
    ("It happened the day before yesterday", "the day before yesterday", "2026-11-18"),
    ("कल मेरा फोन छीन लिया गया।", "कल", "2026-11-19"),
    ("परसों वह आया था", "परसों", "2026-11-18"),
    ("kal mera phone chori ho gaya", "kal", "2026-11-19"),
    ("बीती रात चोरी हुई", "बीती रात", "2026-11-19"),
])
def test_relative_dates_are_inferred_against_the_recording_date(text, expected, inferred):
    found = [m for m in rules.find_dates_and_times(text, RECORDED) if m["kind"] == "relative"]
    assert words(found) == [expected]
    assert found[0]["inferred_date"] == inferred
    assert found[0]["inferred_from"] == "recording_date"
    assert found[0]["normalized"] is None  # inferred, not stated
    assert_offsets(text, found)


def test_relative_dates_without_a_recording_date_stay_unresolved():
    (found,) = rules.find_dates_and_times("It happened yesterday", None)
    assert found["inferred_date"] is None and found["inferred_from"] is None
    assert found["relative_days"] == -1
    assert found["inference_review"] == "no_recording_date"


def test_the_system_date_is_never_used(monkeypatch):
    """No call reads today's date: the result depends only on the recording date."""
    a = rules.find_dates_and_times("yesterday", date(2020, 1, 1))[0]["inferred_date"]
    b = rules.find_dates_and_times("yesterday", date(2031, 6, 15))[0]["inferred_date"]
    assert (a, b) == ("2019-12-31", "2031-06-14")


def test_a_datetime_is_refused_as_recording_date():
    """A UTC timestamp is not a calendar date: the caller must decide the date."""
    with pytest.raises(TypeError):
        rules.find_dates_and_times("yesterday", datetime(2026, 11, 20, 23, 30))


@pytest.mark.parametrize("text, review", [
    ("कल मैं थाने आऊंगा", "future_reference"),       # tomorrow
    ("kal main aaunga", "future_reference"),
    ("कल की बात", "direction_unclear"),               # no verb
    ("कल वह आया था और कल फिर आएगा", "direction_unclear"),
])
def test_kal_is_not_resolved_when_its_direction_is_not_past(text, review):
    first = [m for m in rules.find_dates_and_times(text, RECORDED) if m["kind"] == "relative"][0]
    assert first["inferred_date"] is None
    assert first["inference_review"] == review


def test_night_references_are_flagged_for_midnight():
    (found,) = rules.find_dates_and_times("last night", RECORDED)
    assert found["inferred_date"] == "2026-11-19"
    assert found["inference_review"] == "night_may_cross_midnight"


@pytest.mark.parametrize("text", ["kalpana came", "Kalka ji mandir", "the parsonage", "today"])
def test_relative_negative(text):
    assert [m for m in rules.find_dates_and_times(text, RECORDED) if m["kind"] == "relative"] == []


# ===================================================================== 6. Complainant name

@pytest.mark.parametrize("text, expected", [
    ("My name is Asha Verma. I live in Delhi.", "Asha Verma"),
    ("Sir, myself Ramesh Kumar from Noida", "Ramesh Kumar"),
    ("I am Priya Sharma and my phone was stolen", "Priya Sharma"),
    ("Hello, this is Arjun Mehta speaking", "Arjun Mehta"),
    ("मेरा नाम सुमित कुमार है।", "सुमित कुमार"),
    ("मेरा नाम है राम प्रसाद, मैं यहां रहता हूं", "राम प्रसाद"),
    ("मैं सीमा देवी बोल रही हूं", "सीमा देवी"),
    ("mera naam Ravi Kumar hai", "Ravi Kumar"),
])
def test_complainant_name_positive(text, expected):
    found = rules.find_complainant_names(text)
    assert words(found) == [expected]
    assert found[0]["entity_group"] == "PER" and found[0]["self_identified"] is True
    assert_offsets(text, found)


@pytest.mark.parametrize("text", [
    "His name is Ramesh Kumar",                   # someone else
    "The thief's name is Raju",
    "उसका नाम राजू है",                            # someone else
    "मैं परेशान हूं",                               # "I am worried": no name rule
    "I am going to the market",                   # not capitalised
    "I am Indian",                                # a word, not a name
    "I am Very worried",
    "my name is",                                 # nothing stated
    "Mr. Sharma took my bag",                     # a name, but not the speaker's
])
def test_complainant_name_negative(text):
    assert rules.find_complainant_names(text) == []


def test_third_party_names_are_names_but_not_self_identified():
    found = rules.find_person_names("His name is Ramesh Kumar. Mr. Sharma saw it.", "en")
    assert words(found) == ["Ramesh Kumar", "Sharma"]
    assert not any(m.get("self_identified") for m in found)


def test_self_identification_sets_no_role_or_case_field():
    result = extract("My name is Asha Verma.")
    (entry,) = [e for e in result["raw_entities"] if e["entity_group"] == "PER"]
    assert entry["self_identified"] is True
    assert not {"role", "complainant_name", "confirmed"} & set(entry)
    assert result["person_names"] == ["Asha Verma"]


# ===================================================================== 7. Aadhaar-like numbers

@pytest.mark.parametrize("text, digits, masked", [
    ("Aadhaar 2345 6789 0123 hai", "2345 6789 0123", "XXXX XXXX 0123"),
    ("UID 234567890123.", "234567890123", "XXXXXXXX0123"),
    ("number 2345-6789-0123", "2345-6789-0123", "XXXX-XXXX-0123"),
    ("मेरा आधार नंबर २३४५ ६७८९ ०१२३ है", "२३४५ ६७८९ ०१२३", "XXXX XXXX ०१२३"),
    ("919876543210", "919876543210", "XXXXXXXX3210"),
])
def test_aadhaar_positive_is_masked(text, digits, masked):
    found = rules.find_aadhaar_numbers(text)
    assert len(found) == 1
    entry = found[0]
    assert entry["word"] == masked and entry["masked"] is True
    assert text[entry["start"]:entry["end"]] == digits
    assert digits not in json.dumps(found, ensure_ascii=False)
    assert_offsets(text, found)


def test_aadhaar_after_the_keyword_with_a_wrong_digit_count_is_still_masked():
    text = "my aadhar number is 2345 6789 012"  # 11 digits (an ASR slip)
    (entry,) = rules.find_aadhaar_numbers(text)
    assert entry["word"] == "XXXX XXX9 012"
    assert entry["review"] == "not_12_digits"


@pytest.mark.parametrize("text", [
    "phone 9876543210",                           # 10 digits
    "2345 6789 012",                              # 11 digits, no keyword
    "1234567890123",                              # 13 digits
    "2345 678 90123",                             # not 4-4-4, no keyword
    "aadhaar card is lost",                       # keyword, no number
    "aadhaar 2024",                               # keyword, short number
])
def test_aadhaar_negative(text):
    assert rules.find_aadhaar_numbers(text) == []


def test_mask_aadhaar_in_text_keeps_length_and_everything_else():
    text = "आधार 2345 6789 0123, phone 9876543210"
    masked = rules.mask_aadhaar_in_text(text)
    assert masked == "आधार XXXX XXXX 0123, phone 9876543210"
    assert len(masked) == len(text)


AADHAAR_TEXT = ("मेरा नाम सुमित कुमार है। मेरा आधार 2345 6789 0123 है और ₹ 2345 6789 0123 भी। "
                "My Aadhaar number 234567890123 was on the card at House No 234567890123.")


def test_aadhaar_never_leaves_the_extraction_unmasked(caplog):
    caplog.set_level(logging.DEBUG)
    result = extract(AADHAAR_TEXT, "hi")
    dumped = json.dumps(result, ensure_ascii=False)
    for full in ("2345 6789 0123", "234567890123", "23456789"):
        assert full not in dumped
        assert full not in caplog.text
    groups = [e["entity_group"] for e in result["raw_entities"] if "start" in e]
    assert groups.count("AADHAAR") == 4
    # No other reading of those digits (amount, phone, place) is kept
    for entry in result["raw_entities"]:
        if entry["entity_group"] != "AADHAAR" and "start" in entry:
            for aadhaar in (e for e in result["raw_entities"] if e["entity_group"] == "AADHAAR"):
                assert entry["end"] <= aadhaar["start"] or aadhaar["end"] <= entry["start"]
    assert "XXXX XXXX 0123" in result["incident"]
    assert len(result["incident"]) == len(AADHAAR_TEXT.strip())


def test_aadhaar_inside_a_model_entity_is_not_kept(monkeypatch):
    from services.extraction.ner import pretrained_ner
    text = "Card 2345 6789 0123 found"
    monkeypatch.setattr(pretrained_ner, "ner_pipeline", lambda t: [
        {"entity_group": "MISC", "word": "Card 2345", "start": 0, "end": 9, "score": 0.99}])
    result = extract(text)
    assert "2345" not in json.dumps([e for e in result["raw_entities"] if e["source"] == "model"])
    assert [e["entity_group"] for e in result["raw_entities"]] == ["AADHAAR"]


# ===================================================================== Through the service

def test_new_mentions_are_recorded_in_raw_entities_only():
    text = ("My name is Asha Verma. Call 9876543210. The car MH 12 AB 1234 took ₹5,000 "
            "yesterday near Lake Road in Delhi.")
    result = extract(text, recording_date=RECORDED)
    groups = {e["entity_group"] for e in result["raw_entities"]}
    assert {"PER", "PHONE", "VEHICLE", "AMOUNT", "DATE", "LOC"} <= groups
    assert result["person_names"] == ["Asha Verma"]
    assert "yesterday" in result["dates"]
    for value in ("9876543210", "MH 12 AB 1234", "5,000"):
        assert value not in result["person_names"] + result["locations"] + result["dates"]
    (relative,) = [e for e in result["raw_entities"] if e.get("kind") == "relative"]
    assert relative["inferred_date"] == "2026-11-19"
    assert_offsets(text, [e for e in result["raw_entities"] if "start" in e])


def test_the_transcript_is_not_changed_and_nothing_is_filled_in():
    text = "  Something happened and I need help.  "
    result = extract(text)
    assert result["incident"] == text.strip()
    assert (result["person_names"], result["locations"], result["dates"], result["raw_entities"]) == (
        [], [], [], [])
