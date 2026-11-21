"""
Reading of dates, times, amounts and place roles (services/complaint_values.py).

Examples are synthetic, modelled on the evaluation recordings of 2026-11-21
(docs/asr-evaluation/pipeline_evaluation_2026-11-21): Hindi, Hinglish and
English as the speech-to-text service writes them.
"""

import pytest

from services.complaint_values import (
    OCCURRENCE, RESIDENCE, find_amounts, find_temporal_spans, location_role,
    normalize_temporal, parse_number, resolve_role,
)


# ---------------------------------------------------------------- numbers

@pytest.mark.parametrize("phrase, value", [
    ("अठारह", 18),
    ("दो हज़ार छब्बीस", 2026),
    ("दो हजार छब्बीस", 2026),                     # without nukta
    ("चौबीस हज़ार उन्नीस सौ निन्यानवे", 25999),   # 24,000 + 1,999
    ("पंद्रह हज़ार", 15000),
    ("पाँच", 5), ("पांच", 5),                     # chandrabindu / anusvara
    ("साढ़े सात", 7.5), ("सवा आठ", 8.25), ("पौने नौ", 8.75),
    ("डेढ़ लाख", 150000), ("ढाई हज़ार", 2500),
    ("60 हज़ार", 60000), ("1,50,000", 150000), ("3900", 3900),
    ("15 thousand", 15000),
])
def test_number_phrases_are_read(phrase, value):
    assert parse_number(phrase) == value


@pytest.mark.parametrize("phrase", ["दो तीन", "साढ़े", "बीस पच्चीस हज़ार", "साढ़े हज़ार"])
def test_unclear_number_phrases_are_not_guessed(phrase):
    assert parse_number(phrase) is None


# ---------------------------------------------------------------- dates

@pytest.mark.parametrize("text, normalized", [
    ("अठारह November दो हज़ार छब्बीस", "2026-11-18"),       # Hinglish ASR output
    ("बीस नवंबर दो हज़ार छब्बीस", "2026-11-20"),            # Hindi month name
    ("22 मार्च 2026", "2026-03-22"),
    ("3 March 2026", "2026-03-03"),
    ("the 19th of November 2026", "2026-11-19"),
    ("November 19, 2026", "2026-11-19"),
    ("11/19/2026", "2026-11-19"),   # MM/DD: 19 cannot be a month, the only reading
    ("19/11/2026", "2026-11-19"),   # DD/MM
    ("05/05/2026", "2026-05-05"),   # both readings are the same date
])
def test_dates_are_normalized(text, normalized):
    reading = normalize_temporal(text)
    assert reading["kind"] == "date"
    assert reading["normalized"] == normalized
    assert reading["review"] is None
    assert reading["text"] == text  # original wording is kept


@pytest.mark.parametrize("text, review", [
    ("05/11/2026", "day_month_order"),   # 5 November or May 11: not guessed
    ("19/11/26", "two_digit_year"),
    ("18 November", "year_not_stated"),
    ("अठारह नवंबर", "year_not_stated"),
    ("30 February 2026", "invalid"),
    ("13/14/2026", "invalid"),
])
def test_ambiguous_or_incomplete_dates_are_flagged_not_guessed(text, review):
    reading = normalize_temporal(text)
    assert reading["kind"] == "date"
    assert reading["normalized"] is None
    assert reading["review"] == review


@pytest.mark.parametrize("text", ["कल", "परसों", "बीती रात", "yesterday", "the day before yesterday", "last night"])
def test_relative_dates_are_flagged_and_not_converted(text):
    reading = normalize_temporal(text)
    assert reading["kind"] == "relative"
    assert reading["normalized"] is None
    assert reading["review"] == "relative"


def test_a_relative_and_an_explicit_date_are_both_kept():
    text = "मैं कल यानी बीस November दो हज़ार छब्बीस को घर लौट रहा था"
    spans = find_temporal_spans(text)
    assert [(s["text"], s["normalized"]) for s in spans] == [
        ("कल", None), ("बीस November दो हज़ार छब्बीस", "2026-11-20")]
    for span in spans:
        assert text[span["start"]:span["end"]] == span["text"]


def test_a_following_number_that_is_not_a_year_is_not_taken_as_the_year():
    spans = find_temporal_spans("18 November 5 बजे")
    date = next(s for s in spans if s["kind"] == "date")
    assert date["text"] == "18 November"
    assert date["review"] == "year_not_stated"


# ---------------------------------------------------------------- times

@pytest.mark.parametrize("text, normalized", [
    ("शाम करीब साढ़े सात बजे", "19:30"),
    ("रात दो बजे", "02:00"),
    ("रात नौ बजे", "21:00"),
    ("सुबह 6 बजे", "06:00"),
    ("दोपहर बारह बजे", "12:00"),
    ("सात बजकर दस मिनट शाम", "19:10"),
    ("08:15PM", "20:15"),
    ("8:15 p.m.", "20:15"),
    ("9:30 PM", "21:30"),
    ("8 pm", "20:00"),
    ("12 am", "00:00"),
    ("9:30 in the evening", "21:30"),
    ("21:15", "21:15"),
])
def test_times_are_normalized(text, normalized):
    reading = normalize_temporal(text)
    assert reading["kind"] == "time"
    assert reading["normalized"] == normalized
    assert reading["review"] is None


@pytest.mark.parametrize("text", ["सात बजे", "साढ़े सात बजे", "7:30", "8 o'clock"])
def test_time_without_morning_or_evening_is_flagged(text):
    reading = normalize_temporal(text)
    assert reading["kind"] == "time"
    assert reading["normalized"] is None
    assert reading["review"] == "am_pm_not_stated"


def test_minutes_of_a_clock_time_are_not_a_separate_time():
    """Regression: '15PM' was extracted from '08:15PM'."""
    spans = find_temporal_spans("at approximately 08:15PM. I was returning")
    assert [s["text"] for s in spans] == ["08:15PM"]
    assert [s["text"] for s in find_temporal_spans("at 10:45 pm")] == ["10:45 pm"]


def test_text_without_dates_or_times_has_none():
    for text in ("कुछ हुआ और मुझे मदद चाहिए।", "Something happened and I need help.", ""):
        assert find_temporal_spans(text) == []


def test_number_words_without_month_or_baje_are_not_dates_or_times():
    assert find_temporal_spans("मैंने दो लोग देखे और तीन दुकानें बंद थीं") == []


# ---------------------------------------------------------------- amounts

def test_hinglish_amounts_with_and_without_adjacent_currency_word():
    text = ("मेरे account से पहले चौबीस हज़ार उन्नीस सौ निन्यानवे और फिर पंद्रह हज़ार रुपए "
            "debit हो गए. total 3900 rupees मेरे account से चले गए")
    amounts = find_amounts(text)
    assert [(a["text"], a["normalized"]) for a in amounts] == [
        ("चौबीस हज़ार उन्नीस सौ निन्यानवे", 25999), ("पंद्रह हज़ार", 15000), ("3900", 3900)]
    for amount in amounts:
        assert text[amount["start"]:amount["end"]] == amount["text"]
        assert amount["currency"] == "INR"


@pytest.mark.parametrize("text, value, approximate", [
    ("उसकी कीमत लगभग 60 हज़ार रुपए थी", 60000, True),
    ("He took Rs. 25,000 from me", 25000, False),
    ("₹1,50,000 was transferred", 150000, False),
    ("I lost 500 rupees", 500, False),
])
def test_amounts_are_read(text, value, approximate):
    (amount,) = find_amounts(text)
    assert amount["normalized"] == value
    assert amount["approximate"] is approximate


def test_unclear_amount_is_flagged_and_numbers_without_currency_are_not_amounts():
    (amount,) = find_amounts("दो तीन हज़ार रुपए गए")
    assert amount["normalized"] is None and amount["review"] == "unclear_number"
    assert find_amounts("दो हज़ार छब्बीस को 2 लोग आए") == []


# ---------------------------------------------------------------- location roles

def role_of(text, value):
    start = text.index(value)
    return location_role(text, start, start + len(value))


@pytest.mark.parametrize("text, value, role", [
    # English
    ("My name is Arjun Mehta. I live in Sector 15, Noida.", "Sector 15, Noida", RESIDENCE),
    ("A man took my phone near Lake Road yesterday.", "Lake Road", OCCURRENCE),
    ("It happened at Sector 18 market.", "Sector 18", OCCURRENCE),
    # Hindi
    ("मैं गाजियाबाद के इंदिरापुरम में रहता हूं.", "गाजियाबाद के इंदिरापुरम", RESIDENCE),
    ("मैं अभय खंड market के पास सड़क पर जा रहा था", "अभय खंड market", OCCURRENCE),
    ("मैं रामपुर का निवासी हूं", "रामपुर", RESIDENCE),
    # Hinglish
    ("मैं नोएडा sector 62 में रहती हूं.", "नोएडा sector 62", RESIDENCE),
])
def test_location_role_from_context(text, value, role):
    assert role_of(text, value) == role


@pytest.mark.parametrize("text, value", [
    ("I went to Delhi last week.", "Delhi"),                     # no cue
    ("मैं दिल्ली गया था", "दिल्ली"),                             # no cue
    ("I live near Lake Road.", "Lake Road"),                    # residence and occurrence cues
])
def test_location_role_is_undetermined_without_a_clear_cue(text, value):
    assert role_of(text, value) is None


def test_residence_cue_does_not_reach_across_sentences():
    text = "I live in Noida. The theft happened near Sector 18."
    assert role_of(text, "Sector 18") == OCCURRENCE
    assert role_of(text, "Noida") == RESIDENCE


def test_role_over_repeated_mentions():
    text = "मैं अभय खंड market अभय खंड market के पास सड़क पर पैदल जा रहा था"
    assert resolve_role(text, "अभय खंड market") == OCCURRENCE   # one cued, one neutral
    both = "I live in Noida. It happened near Noida."
    assert resolve_role(both, "Noida") is None                  # conflicting cues
    assert resolve_role("Nothing here.", "Noida") is None        # not in the text
