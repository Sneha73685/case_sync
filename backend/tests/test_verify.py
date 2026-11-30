"""
C11 evidence verification (services/verify.py): span verification (exact,
NFC, RapidFuzz >= 90 re-anchoring), value recomputation with range checks,
and audio times from existing timestamps. Synthetic text only.
"""

import unicodedata
from datetime import date

import pytest
from hypothesis import given, settings, strategies as st

from services import verify
from services.transcript_workspace import Segment

TEXT = "My name is Asha Verma. It happened near Lakeview Market on 3 March 2026."


def assert_slice(text, evidence):
    assert evidence["quote"] == text[evidence["start"]:evidence["end"]]


# ===================================================================== verify_span

def test_exact_match_at_the_offsets():
    start = TEXT.index("Asha Verma")
    evidence = verify.verify_span(TEXT, "Asha Verma", start, start + 10)
    assert (evidence["match"], evidence["score"], evidence["quote"]) == ("exact", 100.0, "Asha Verma")


def test_nfc_match_quotes_the_transcript_not_the_candidate():
    decomposed = "\u0928\u093c\u0940"   # न + nukta + ी (NFC composes न + nukta into ऩ)
    composed = unicodedata.normalize("NFC", decomposed)
    assert decomposed != composed
    text = f"मेरा {decomposed} छीना गया"
    start = text.index(decomposed)
    evidence = verify.verify_span(text, composed, start, start + len(decomposed))
    assert evidence["match"] == "nfc"
    assert evidence["quote"] == decomposed  # the transcript's own characters
    assert_slice(text, evidence)


def test_fuzzy_reanchors_shifted_offsets():
    start = TEXT.index("Lakeview Market")
    evidence = verify.verify_span(TEXT, "Lakeview Market", start + 3, start + 18)
    assert evidence["match"] == "fuzzy" and evidence["score"] >= 90
    assert evidence["quote"] == "Lakeview Market"
    assert_slice(TEXT, evidence)


def test_fuzzy_accepts_a_near_spelling_and_quotes_the_transcript():
    start = TEXT.index("Lakeview Market")
    evidence = verify.verify_span(TEXT, "Lakeveiw Market", start, start + 15)
    assert evidence["match"] == "fuzzy" and evidence["score"] >= 90
    assert evidence["quote"] == "Lakeview Market"


def test_fuzzy_never_cuts_a_word():
    text = "We were near Lakeviewmarket gate"
    evidence = verify.verify_span(text, "Lakeview", None, None)
    # "Lakeview" alone is not a whole word here; widened, it no longer scores 90
    assert evidence is None


@pytest.mark.parametrize("quote", ["Ravi Kumar", "Lakeside Mall", "", "   ", None, 42])
def test_unsupported_quotes_are_rejected(quote):
    assert verify.verify_span(TEXT, quote, 0, 10) is None


def test_offsets_out_of_range_fall_back_to_a_search_of_the_whole_text():
    evidence = verify.verify_span(TEXT, "Asha Verma", 500, 510)
    assert evidence["quote"] == "Asha Verma" and evidence["match"] == "fuzzy"


@pytest.mark.parametrize("bad", [(True, 5), (3, 3), (-1, 4), ("0", "4")])
def test_malformed_offsets_are_not_trusted(bad):
    evidence = verify.verify_span(TEXT, "My name", *bad)
    assert evidence is None or evidence["quote"] == "My name"


def test_a_quote_with_an_unmasked_aadhaar_number_is_never_accepted():
    text = "My Aadhaar is 2345 6789 0123 and I live in Delhi."
    start = text.index("2345")
    assert verify.verify_span(text, "2345 6789 0123", start, start + 14) is None
    # nor by widening a nearby quote over it
    assert verify.verify_span(text, "Aadhaar is 2345 6789 0123", 3, 28) is None


@settings(max_examples=300, deadline=None, database=None)
@given(text=st.text(min_size=1, max_size=60), data=st.data())
def test_property_evidence_is_always_an_exact_slice(text, data):
    start = data.draw(st.integers(min_value=-5, max_value=len(text) + 5))
    end = data.draw(st.integers(min_value=-5, max_value=len(text) + 5))
    quote = data.draw(st.one_of(st.text(max_size=20), st.just(text[max(0, start):max(0, end)])))
    evidence = verify.verify_span(text, quote, start, end)
    if evidence is not None:
        assert_slice(text, evidence)
        assert evidence["quote"].strip() == evidence["quote"] != ""
        assert evidence["score"] >= verify.FUZZY_THRESHOLD


# ===================================================================== recompute + range checks

def span(text, part):
    start = text.index(part)
    return text, start, start + len(part)


def test_name_only_where_self_identification_finds_it():
    assert verify.recompute_self_identified_name(*span(TEXT, "Asha Verma"))["value"] == "Asha Verma"
    other = "His name is Ravi Kumar."
    assert verify.recompute_self_identified_name(*span(other, "Ravi Kumar"))["rejected"] == "not_self_identified"


@pytest.mark.parametrize("text, part, value", [
    ("call 9876543210", "9876543210", "+919876543210"),
    ("call +91 98765-43210", "+91 98765-43210", "+919876543210"),
    ("office 011-2345 6789", "011-2345 6789", "01123456789"),
])
def test_phone_is_recomputed_with_ten_national_digits(text, part, value):
    result = verify.recompute_phone(*span(text, part))
    assert result["value"] == value and "phone_owner_unconfirmed" in result["warnings"]


@pytest.mark.parametrize("text, part", [("pin 98765", "98765"), ("id 5432109876", "5432109876")])
def test_non_phone_numbers_are_rejected(text, part):
    assert verify.recompute_phone(*span(text, part))["value"] is None


def test_place_needs_its_explicit_role():
    assert verify.recompute_place(*span(TEXT, "Lakeview Market"), "incident")["value"] == "Lakeview Market"
    assert verify.recompute_place(*span(TEXT, "Lakeview Market"), "residence")["rejected"] == "role_not_explicit"
    plain = "Delhi is big."
    assert verify.recompute_place(*span(plain, "Delhi"), "incident")["rejected"] == "role_not_explicit"


@pytest.mark.parametrize("text, part, expected", [
    ("on 3 March 2026", "3 March 2026", "2026-03-03"),
    ("22 मार्च 2026 को", "22 मार्च 2026", "2026-03-22"),
])
def test_dates_are_recomputed(text, part, expected):
    assert verify.recompute_date(*span(text, part))["value"] == expected


@pytest.mark.parametrize("text, part, reason", [
    ("on 31 February 2026", "31 February 2026", "invalid"),
    ("on 3 March", "3 March", "year_not_stated"),
    ("on 12/05/2026", "12/05/2026", "day_month_order"),
    ("at 9:30 PM", "9:30 PM", "not_a_date"),
])
def test_impossible_or_unclear_dates_are_rejected_not_repaired(text, part, reason):
    assert verify.recompute_date(*span(text, part)) == {"value": None, "rejected": reason}


def test_a_date_after_the_upload_is_only_a_warning():
    result = verify.recompute_date(*span("on 3 March 2027", "3 March 2027"), upload_date=date(2026, 11, 21))
    assert result == {"value": "2027-03-03", "warnings": ["after_upload_date"]}
    result = verify.recompute_date(*span("on 3 March 2026", "3 March 2026"), upload_date=date(2026, 11, 21))
    assert result["warnings"] == []


@pytest.mark.parametrize("text, part, expected", [
    ("at 9:30 PM", "9:30 PM", "21:30"), ("रात 10 बजे", "रात 10 बजे", "22:00"), ("at 00:15", "00:15", "00:15"),
])
def test_times_are_recomputed(text, part, expected):
    assert verify.recompute_time(*span(text, part))["value"] == expected


@pytest.mark.parametrize("text, part", [("at 25:30", "25:30"), ("at 9:75", "9:75"), ("10 बजे", "10 बजे")])
def test_impossible_or_unclear_times_are_rejected(text, part):
    result = verify.recompute_time(*span(text, part)) if part in text else None
    assert result is None or result["value"] is None


def test_relative_dates_need_an_explicit_recording_date():
    text, s, e = span("It happened yesterday.", "yesterday")
    assert verify.recompute_relative_date(text, s, e, None)["rejected"] == "no_recording_date"
    assert verify.recompute_relative_date(text, s, e, date(2026, 11, 20))["value"] == "2026-11-19"


@pytest.mark.parametrize("text, part, value", [
    ("I lost a total of ₹25,000.", "25,000", 25000),
    ("कुल 15000 रुपये का नुकसान हुआ", "15000", 15000),
])
def test_total_amounts_are_recomputed(text, part, value):
    assert verify.recompute_total_amount(*span(text, part))["value"] == value


@pytest.mark.parametrize("text, part, reason", [
    ("He took ₹500 from me.", "500", "not_a_stated_total"),
    ("a total of ₹0", "0", "amount_not_positive"),
    ("five thousand rupees in total", "thousand", "unclear_number"),
    ("a total of 500 people", "500", "not_an_amount"),
])
def test_other_amounts_are_rejected(text, part, reason):
    assert verify.recompute_total_amount(*span(text, part)) == {"value": None, "rejected": reason}


# ===================================================================== audio times

WORDS = [
    {"text": "My", "char_start": 0, "char_end": 2, "start": 0.0, "end": 0.3},
    {"text": "name", "char_start": 3, "char_end": 7, "start": 0.3, "end": 0.6},
    {"text": "Asha", "char_start": 11, "char_end": 15, "start": 0.9, "end": 1.2},
    {"text": "Verma.", "char_start": 16, "char_end": 22, "start": 1.2, "end": 1.5},
]
SEGMENTS = [Segment(index=0, start=0.0, end=1.5, char_start=0, char_end=22, text=TEXT[:22]),
            Segment(index=1, start=1.5, end=4.0, char_start=23, char_end=len(TEXT), text=TEXT[23:])]


def test_word_times_for_the_asr_original():
    assert verify.audio_time(11, 21, words=WORDS, segments=SEGMENTS) == {
        "start": 0.9, "end": 1.5, "precision": "word"}


def test_segment_times_when_there_are_no_word_times():
    assert verify.audio_time(40, 55, words=[], segments=SEGMENTS) == {
        "start": 1.5, "end": 4.0, "precision": "segment"}


def test_no_time_without_timestamps():
    assert verify.audio_time(11, 21) is None
    assert verify.audio_time(11, 21, words=[{"char_start": 11, "char_end": 15, "start": None, "end": 1}]) is None


# ===================================================================== C11.1 D2: ambiguity and meaning

def test_duplicate_occurrences_without_offsets_are_ambiguous():
    text = "Lakeview Market is where I live. It happened near Lakeview Market."
    assert verify.verify_span(text, "Lakeview Market") is None
    assert verify.verify_span(text, "Lakeview Market", None, None) is None


def test_a_near_identical_passage_is_a_second_plausible_occurrence():
    text = "It was on 3 March 2026, or on 8 March 2026."
    assert verify.verify_span(text, "3 March 2026") is None


def test_duplicates_inside_the_search_window_are_ambiguous():
    text = "near Lakeview Market and Lakeview Market again"
    # offsets point nowhere useful, both occurrences are within the window
    assert verify.verify_span(text, "Lakeview Market", 19, 34) is None


def test_exact_offsets_win_over_a_duplicate():
    text = "Lakeview Market is where I live. It happened near Lakeview Market."
    start = text.rindex("Lakeview Market")
    evidence = verify.verify_span(text, "Lakeview Market", start, start + 15)
    assert (evidence["match"], evidence["start"]) == ("exact", start)


def test_missing_offsets_with_a_single_occurrence_are_reanchored():
    evidence = verify.verify_span(TEXT, "Lakeview Market", None, None)
    assert evidence["match"] == "fuzzy" and evidence["quote"] == "Lakeview Market"
    assert_slice(TEXT, evidence)


@pytest.mark.parametrize("kind, candidate, text, part, value", [
    ("date", "3 March 2026", "It was on 8 March 2026.", "8 March 2026", "2026-03-08"),
    ("phone", "9876543210", "call 9876543211 now", "9876543211", "+919876543211"),
    ("time", "9:30 PM", "at 9:35 PM", "9:35 PM", "21:35"),
    ("amount", "25,000", "a total of ₹25,500", "25,500", 25500),
    ("text", "Sector 14", "near Sector 15", "Sector 15", "Sector 15"),
])
def test_a_value_change_is_never_meaning_kept(kind, candidate, text, part, value):
    assert verify.meaning_kept(kind, candidate, part, value) is False


@pytest.mark.parametrize("kind, candidate, quote, value", [
    ("date", "3 March 2026", "3 March 2026", "2026-03-03"),
    ("phone", "98765 43210", "98765-43210", "+919876543210"),
    ("time", "9:30 pm", "9:30 PM", "21:30"),
    ("amount", "25,000", "25,000", 25000),
    ("text", "lakeview  market", "Lakeview Market", "Lakeview Market"),
])
def test_the_same_value_is_meaning_kept(kind, candidate, quote, value):
    assert verify.meaning_kept(kind, candidate, quote, value) is True


def test_an_unreadable_candidate_cannot_keep_its_meaning():
    assert verify.meaning_kept("date", "sometime in March", "3 March 2026", "2026-03-03") is False
    assert verify.meaning_kept("text", None, "Lakeview Market", "Lakeview Market") is False


# ===================================================================== C11.1 D3: Aadhaar in context

AADHAAR_TEXT = "My Aadhaar is 2345 6789 0123 and my phone is 9876543210."


def test_protected_spans_are_the_c10_numbers_of_the_whole_transcript():
    start = AADHAAR_TEXT.index("2345")
    assert verify.protected_spans(AADHAAR_TEXT) == [(start, start + 14)]
    keyword = "Mera aadhaar 9876543210 hai"
    assert verify.protected_spans(keyword) == [(13, 23)]


def test_evidence_overlapping_part_of_an_aadhaar_number_is_refused():
    start = AADHAAR_TEXT.index("6789")
    assert verify.verify_span(AADHAAR_TEXT, "6789 0123", start, start + 9) is None
    assert verify.verify_span(AADHAAR_TEXT, "is 2345", start - 8, start - 1) is None
    assert verify.verify_span(AADHAAR_TEXT, "0123 and", start + 5, start + 13) is None


def test_phone_digits_that_are_aadhaar_in_context_are_refused():
    assert verify.verify_span("Mera aadhaar 9876543210 hai", "9876543210", 13, 23) is None


def test_an_ordinary_phone_next_to_an_aadhaar_number_is_still_evidence():
    start = AADHAAR_TEXT.index("9876543210")
    evidence = verify.verify_span(AADHAAR_TEXT, "9876543210", start, start + 10)
    assert evidence["match"] == "exact" and evidence["quote"] == "9876543210"


def test_verification_never_changes_the_transcript():
    text = str(AADHAAR_TEXT)
    verify.protected_spans(text)
    verify.verify_span(text, "6789 0123", 19, 28)
    assert text == AADHAAR_TEXT
