"""
Regressions found by the pipeline evaluation of 2026-11-21
(docs/asr-evaluation/pipeline_evaluation_2026-11-21/BASELINE_REPORT.md).

Texts are synthetic, in the form the speech-to-text service produced for
the three evaluation recordings (Hinglish, English, Hindi).
"""

import asyncio
import re

import pytest

from services.fir_service import fir_service
from services.extraction import extraction_service

CASE_ID = "0a1b2c3d-0000-4000-8000-000000000002"

HINGLISH = (
    "मेरा नाम नेहा वर्मा है. मैं नोएडा sector 62 में रहती हूं. मैं अठारह November दो हज़ार "
    "छब्बीस को online एक product order करने की कोशिश कर रही थी. मेरे account से पहले "
    "चौबीस हज़ार उन्नीस सौ निन्यानवे और फिर पंद्रह हज़ार रुपए debit हो गए."
)
ENGLISH = (
    "My name is Arjun Mehta. I live in Sector 15, Noida. On the evening of 11/19/2026 at "
    "approximately 08:15PM. I had an argument with a man near the entrance of my residential society."
)
HINDI = (
    "मेरा नाम रोहित शर्मा है. मैं गाजियाबाद के इंदिरापुरम में रहता हूं. मैं कल यानी बीस November "
    "दो हज़ार छब्बीस को शाम करीब साढ़े सात बजे घर लौट रहा था जब मैं अभय खंड market अभय खंड "
    "market के पास सड़क पर पैदल जा रहा था. उसकी कीमत लगभग 60 हज़ार रुपए थी."
)

MISSING = {"en": "[Not found in complaint]", "hi": "[शिकायत में नहीं मिला]"}
UNRESOLVED = {"en": "[Unresolved - officer to confirm]", "hi": "[अपुष्ट - अधिकारी द्वारा पुष्टि आवश्यक]"}
PLACE_UNDETERMINED = {
    "en": "[Unresolved - places are mentioned in the statement, but none was identified for this field; officer to confirm]",
    "hi": "[अपुष्ट - बयान में स्थान उल्लिखित हैं, पर इस प्रविष्टि के लिए कोई पहचाना नहीं गया; अधिकारी पुष्टि करें]",
}
LABELS = {
    "en": {"date": "(a) Date:", "time": "(b) Time:", "address": "6. ADDRESS:", "place": "(b) Address:"},
    "hi": {"date": "(क) तिथि:", "time": "(ख) समय:", "address": "6. पता:", "place": "(ख) पता:"},
}


def extract(text, language):
    return asyncio.run(extraction_service.extract_entities(text, language))


def draft(text, language, entities=None):
    entities = entities or extract(text, language)
    return fir_service.generate_fir_draft(CASE_ID, {
        "person_names": entities["person_names"], "locations": entities["locations"],
        "dates": entities["dates"], "incident": entities["incident"],
    }, language)


def field(fir, language, name):
    match = re.search(re.escape(LABELS[language][name]) + r"[ \t]*(.*)", fir)
    assert match, name
    return match.group(1).strip()


def raw(result, group):
    return [r for r in result["raw_entities"] if r["entity_group"] == group]


# ---------------------------------------------------------------- B. regex correctness

def test_no_minutes_fragment_is_extracted_as_a_time():
    result = extract(ENGLISH, "en")
    assert result["dates"] == ["11/19/2026", "08:15PM"]
    assert "15PM" not in [r["word"] for r in result["raw_entities"]]


def test_bare_sector_is_not_a_location_and_overlapping_places_are_merged():
    result = extract(ENGLISH, "en")
    assert result["locations"] == ["Sector 15, Noida"]
    assert "Sector" not in result["locations"]
    superseded = {r["word"]: r.get("superseded_by") for r in raw(result, "LOC")}
    assert superseded["Noida"] == "Sector 15, Noida"   # traceable, not lost


@pytest.mark.parametrize("text, language", [
    ("He was standing near the Market.", "en"),
    ("वह बाजार में था और मैं घर पर था", "hi"),
])
def test_generic_place_words_alone_are_not_locations(text, language):
    assert extract(text, language)["locations"] == []


def test_hinglish_place_merged_into_most_informative_span():
    result = extract(HINGLISH, "hi")
    assert result["locations"] == ["नोएडा sector 62"]


def test_ordinary_capitalized_words_after_prepositions_are_not_places():
    result = extract("In November I went out. On Monday at I was told.", "en")
    assert result["locations"] == []


# ---------------------------------------------------------------- A. dates, times, amounts

def test_hinglish_date_and_amounts_are_extracted_with_readings():
    result = extract(HINGLISH, "hi")
    assert result["dates"] == ["अठारह November दो हज़ार छब्बीस"]
    (date,) = raw(result, "DATE")
    assert (date["normalized"], date["review"], date["kind"]) == ("2026-11-18", None, "date")
    assert [(a["word"], a["normalized"]) for a in raw(result, "AMOUNT")] == [
        ("चौबीस हज़ार उन्नीस सौ निन्यानवे", 25999), ("पंद्रह हज़ार", 15000)]


def test_hindi_date_time_and_relative_date_are_extracted():
    result = extract(HINDI, "hi")
    assert result["dates"] == ["कल", "बीस November दो हज़ार छब्बीस", "शाम करीब साढ़े सात बजे"]
    readings = {r["word"]: (r["normalized"], r["review"]) for r in raw(result, "DATE")}
    assert readings == {
        "कल": (None, "relative"),
        "बीस November दो हज़ार छब्बीस": ("2026-11-20", None),
        "शाम करीब साढ़े सात बजे": ("19:30", None),
    }
    assert [(a["normalized"], a["approximate"]) for a in raw(result, "AMOUNT")] == [(60000, True)]


@pytest.mark.parametrize("text, language", [(HINGLISH, "hi"), (ENGLISH, "en"), (HINDI, "hi")])
def test_every_new_value_is_a_span_of_the_source(text, language):
    result = extract(text, language)
    for entry in result["raw_entities"]:
        assert text[entry["start"]:entry["end"]] == entry["word"]
    traced = {r["word"] for r in result["raw_entities"]}
    assert set(result["dates"]) | set(result["locations"]) <= traced


def test_statement_without_dates_has_none():
    result = extract("मेरा नाम सुमित है। मेरा फोन चोरी हो गया।", "hi")
    assert result["dates"] == [] and raw(result, "AMOUNT") == []


# ---------------------------------------------------------------- C. location roles

def test_place_roles_are_recorded_in_raw_entities():
    result = extract(HINDI, "hi")
    roles = {r["word"]: r.get("role") for r in raw(result, "LOC") if "superseded_by" not in r}
    assert roles["गाजियाबाद के इंदिरापुरम"] == "residence"
    assert "incident" in {r.get("role") for r in raw(result, "LOC") if r["word"] == "अभय खंड market"}


def test_residence_and_place_of_occurrence_go_to_separate_fields():
    fir = draft(HINDI, "hi")
    address, place = field(fir, "hi", "address"), field(fir, "hi", "place")
    assert address == f"{UNRESOLVED['hi']} बयान में उल्लिखित: गाजियाबाद के इंदिरापुरम"
    assert place == f"{UNRESOLVED['hi']} बयान में उल्लिखित: अभय खंड market"


@pytest.mark.parametrize("text, language", [(HINGLISH, "hi"), (ENGLISH, "en")])
def test_residence_is_not_copied_into_place_of_occurrence(text, language):
    fir = draft(text, language)
    assert field(fir, language, "address").startswith(UNRESOLVED[language])
    assert field(fir, language, "place") == PLACE_UNDETERMINED[language]


def test_place_without_a_role_cue_fills_neither_field():
    text = "I went to Delhi and then my bag was gone."
    fir = draft(text, "en")
    assert extract(text, "en")["locations"] == ["Delhi"]
    assert field(fir, "en", "address") == PLACE_UNDETERMINED["en"]
    assert field(fir, "en", "place") == PLACE_UNDETERMINED["en"]
    assert "Delhi" not in fir.split("10.")[0]  # not in any field above the statement


def test_no_place_at_all_is_still_missing():
    fir = draft("Someone took my bag.", "en")
    assert field(fir, "en", "address") == MISSING["en"]
    assert field(fir, "en", "place") == MISSING["en"]


# ---------------------------------------------------------------- D. FIR date/time fields

def test_hinglish_date_is_no_longer_reported_missing():
    fir = draft(HINGLISH, "hi")
    assert field(fir, "hi", "date") == (
        f"{UNRESOLVED['hi']} बयान में उल्लिखित: अठारह November दो हज़ार छब्बीस [पढ़ा गया: 18 नवंबर 2026]")
    assert field(fir, "hi", "time") == MISSING["hi"]  # no time is stated


def test_hindi_date_time_and_relative_date_in_draft():
    fir = draft(HINDI, "hi")
    assert field(fir, "hi", "date") == (
        f"{UNRESOLVED['hi']} बयान में उल्लिखित: कल [सापेक्ष तिथि - परिवर्तित नहीं; अधिकारी पुष्टि करें]; "
        "बीस November दो हज़ार छब्बीस [पढ़ा गया: 20 नवंबर 2026]")
    assert field(fir, "hi", "time") == (
        f"{UNRESOLVED['hi']} बयान में उल्लिखित: शाम करीब साढ़े सात बजे [पढ़ा गया: 19:30]")


def test_english_numeric_date_shows_unambiguous_reading_and_no_fragment():
    fir = draft(ENGLISH, "en")
    assert field(fir, "en", "date") == (
        f"{UNRESOLVED['en']} Mentioned in statement: 11/19/2026 [read as 19 November 2026]")
    assert field(fir, "en", "time") == f"{UNRESOLVED['en']} Mentioned in statement: 08:15PM"


@pytest.mark.parametrize("text, expected_date, expected_time", [
    ("It happened on 05/11/2026 around 7:30.",
     "05/11/2026 [day/month order unclear - officer to confirm]",
     "7:30 [read as 7:30; morning/evening not stated - officer to confirm]"),
    ("It happened yesterday.", "yesterday [relative date - not converted; officer to confirm]", None),
    ("It happened on 18 November at 8 pm.", "18 November [read as 18 November; year not stated]", "8 pm"),
])
def test_ambiguous_dates_and_times_are_flagged_in_the_draft(text, expected_date, expected_time):
    fir = draft(text, "en")
    assert field(fir, "en", "date") == f"{UNRESOLVED['en']} Mentioned in statement: {expected_date}"
    if expected_time is None:
        assert field(fir, "en", "time") == MISSING["en"]
    else:
        assert field(fir, "en", "time") == f"{UNRESOLVED['en']} Mentioned in statement: {expected_time}"


def test_officer_edited_free_text_date_is_shown_unchanged():
    entities = {"person_names": [], "locations": [], "dates": ["around Diwali"], "incident": "x"}
    fir = fir_service.generate_fir_draft(CASE_ID, entities, "en")
    assert field(fir, "en", "date") == f"{UNRESOLVED['en']} Mentioned in statement: around Diwali"


def test_amounts_do_not_reach_property_details():
    fir = draft(HINDI, "hi")
    section = fir[fir.index("11. संपत्ति का विवरण"):]
    section = section[:section.index("-" * 80)]
    assert "60" not in section and "हज़ार" not in section


# ---------------------------------------------------------------- end to end (endpoints)

def test_extract_and_generate_endpoints_use_the_new_readings(client, make_case):
    case = make_case(language="hi", text=HINDI)

    response = client.post(f"/api/ner/extract/{case.id}")
    assert response.status_code == 200
    entities = response.json()["entities"]
    assert "शाम करीब साढ़े सात बजे" in entities["dates"]
    assert "अभय खंड market" in entities["locations"]

    response = client.post(f"/api/fir/generate/{case.id}")
    assert response.status_code == 200
    fir = response.json()["fir_content"]
    assert "[पढ़ा गया: 19:30]" in fir
    assert field(fir, "hi", "place").endswith("अभय खंड market")
    assert response.json()["status"] == "DRAFT"   # still requires review and approval
