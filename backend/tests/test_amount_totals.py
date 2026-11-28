"""
Amount consistency checks: a stated total against the amounts it is made of
(services/complaint_values.check_amount_totals and the extraction service).

The check only reports. It never corrects an amount, rewrites the
transcript or replaces the stated total, and it compares amounts only when
the statement establishes that they are parts of that total.
Texts are synthetic.
"""

import asyncio

import pytest

from services.complaint_values import check_amount_totals
from services.fir_service import fir_service
from services.extraction import extraction_service

# Modelled on the CS-HI-003 transcript of 2026-11-21 (Hinglish, number words)
HINGLISH_MISMATCH = (
    "मेरे account से पहले चौबीस हज़ार उन्नीस सौ निन्यानवे और फिर पंद्रह हज़ार रुपए debit हो गए. "
    "मेरे पास bank ट्रांजैक्शन अलर्ट है total 3900 rupees मेरा account से चले गए."
)


def only_warning(text):
    (warning,) = check_amount_totals(text)
    return warning


def components(warning):
    return [(c["word"], c["normalized"]) for c in warning["components"]]


# ---------------------------------------------------------------- matching totals

@pytest.mark.parametrize("text", [
    # Hindi number words
    "मेरे account से पहले दस हज़ार और फिर पांच हज़ार रुपए कट गए. कुल पंद्रह हज़ार रुपए कट गए.",
    # Hinglish, digits and words mixed
    "पहले 5000 और फिर तीन हज़ार रुपए debit हुए, total 8000 rupees चले गए.",
    # English, amounts introduced by a currency sign and linked by "then"
    "Rs. 5,000 was debited and then Rs. 3,000 was debited. A total of Rs. 8,000 was debited from my account.",
])
def test_matching_total_gives_no_warning(text):
    assert check_amount_totals(text) == []


# ---------------------------------------------------------------- mismatched totals

def test_mismatched_total_is_reported_with_all_values_as_stated():
    warning = only_warning(HINGLISH_MISMATCH)

    assert warning["warning"] == "amount_total_mismatch"
    assert warning["status"] == "mismatch"
    assert components(warning) == [("चौबीस हज़ार उन्नीस सौ निन्यानवे", 25999), ("पंद्रह हज़ार", 15000)]
    assert warning["calculated_sum"] == 40999
    assert (warning["stated_total"]["word"], warning["stated_total"]["normalized"]) == ("3900", 3900)
    assert warning["discrepancy"] == 3900 - 40999
    assert warning["transaction"] == "outflow"

    # The original wording, as exact spans of the transcript
    assert HINGLISH_MISMATCH[warning["start"]:warning["end"]] == warning["text"]
    assert warning["text"].startswith("चौबीस हज़ार") and warning["text"].endswith("3900")
    for value in warning["components"] + [warning["stated_total"]]:
        assert HINGLISH_MISMATCH[value["start"]:value["end"]] == value["word"]


def test_english_mismatch_with_total_stated_after_the_amount():
    text = "I paid Rs 2000 and then I paid Rs 1000. I paid 3500 rupees in total."
    warning = only_warning(text)
    assert components(warning) == [("2000", 2000), ("1000", 1000)]
    assert warning["calculated_sum"] == 3000
    assert warning["stated_total"]["normalized"] == 3500
    assert warning["discrepancy"] == 500
    assert warning["transaction"] == "payment"


# ---------------------------------------------------------------- multiple debits

def test_three_debits_in_sequence_are_compared_with_the_total():
    text = ("पहले दो हज़ार रुपए कटे. फिर तीन हज़ार रुपए कटे. उसके बाद पंद्रह सौ रुपए कटे. "
            "कुल सात हज़ार रुपए कटे.")
    warning = only_warning(text)
    assert components(warning) == [("दो हज़ार", 2000), ("तीन हज़ार", 3000), ("पंद्रह सौ", 1500)]
    assert warning["calculated_sum"] == 6500
    assert warning["discrepancy"] == 500


def test_three_debits_that_add_up_give_no_warning():
    text = "Rs 1000 was debited, then Rs 2000 was debited, then Rs 500 was debited. Total Rs 3500 was debited."
    assert check_amount_totals(text) == []


# ---------------------------------------------------------------- unrelated amounts

def test_price_and_unrelated_payments_are_not_added_to_the_total():
    text = ("मेरे phone की कीमत 60 हज़ार रुपए थी. मैंने दुकान पर 500 रुपए दिए. "
            "मेरे account से पहले 5000 और फिर 3000 रुपए debit हुए, total 9000 rupees चले गए.")
    warning = only_warning(text)
    assert components(warning) == [("5000", 5000), ("3000", 3000)]  # not 60,000, not 500
    assert warning["calculated_sum"] == 8000
    assert warning["discrepancy"] == 1000


def test_same_kind_of_amount_outside_the_sequence_stops_the_comparison():
    """A debit not linked to the others may or may not be part of the total: not compared."""
    text = ("पहले 5000 और फिर 3000 रुपए कटे. पिछले महीने 2000 रुपए कटे थे. "
            "कुल 9000 रुपए कटे.")
    assert check_amount_totals(text) == []


@pytest.mark.parametrize("text", [
    # One amount and a total: not established as the parts of that total
    "5000 रुपए कटे. कुल 8000 रुपए कटे.",
    # The total is of a different kind of transaction than the amounts
    "पहले 5000 और फिर 3000 रुपए debit हुए. मैंने कुल 9000 रुपए का भुगतान किया था.",
    # The total is a price
    "पहले 5000 और फिर 3000 रुपए कटे. phone की कुल कीमत 9000 रुपए थी.",
    # Two stated totals: which one applies is unclear
    "पहले 5000 और फिर 3000 रुपए कटे. कुल 8000 रुपए कटे. total 9000 rupees कटे.",
])
def test_amounts_not_established_as_parts_of_the_total_are_not_compared(text):
    assert check_amount_totals(text) == []


# ---------------------------------------------------------------- ambiguous numbers

def test_unclear_number_makes_the_check_unverifiable_not_a_mismatch():
    text = "पहले दो तीन हज़ार और फिर पांच हज़ार रुपए कट गए. कुल आठ हज़ार रुपए कट गए."
    warning = only_warning(text)
    assert warning["warning"] == "amount_total_unverifiable"
    assert warning["status"] == "unverifiable"
    assert components(warning) == [("दो तीन हज़ार", None), ("पांच हज़ार", 5000)]
    assert warning["calculated_sum"] is None
    assert warning["discrepancy"] is None
    assert warning["stated_total"]["normalized"] == 8000


def test_unclear_total_makes_the_check_unverifiable():
    text = "पहले 5000 और फिर 3000 रुपए कटे. कुल सात आठ हज़ार रुपए कटे."
    warning = only_warning(text)
    assert warning["status"] == "unverifiable"
    assert warning["stated_total"]["normalized"] is None


def test_approximate_amounts_are_marked():
    text = "पहले 5000 और फिर 3000 रुपए कटे. कुल लगभग 9000 रुपए कटे."
    warning = only_warning(text)
    assert warning["approximate"] is True
    assert warning["stated_total"]["approximate"] is True


# ---------------------------------------------------------------- missing totals

@pytest.mark.parametrize("text", [
    "मेरे account से पहले दस हज़ार और फिर पांच हज़ार रुपए कट गए.",
    "Rs 1000 was debited and then Rs 2000 was debited.",
    "कुछ हुआ और मुझे मदद चाहिए।",
    "",
])
def test_no_stated_total_means_no_comparison(text):
    assert check_amount_totals(text) == []


# ---------------------------------------------------------------- extraction service

def extract(text, language="hi"):
    return asyncio.run(extraction_service.extract_entities(text, language))


def test_warning_is_recorded_in_raw_entities_and_nothing_is_corrected():
    result = extract(HINGLISH_MISMATCH)

    (warning,) = [r for r in result["raw_entities"] if r["entity_group"] == "REVIEW_WARNING"]
    assert warning["warning"] == "amount_total_mismatch"
    assert warning["review"] == "officer_review_required"
    assert warning["source"] == "rule"
    assert HINGLISH_MISMATCH[warning["start"]:warning["end"]] == warning["word"]
    assert (warning["calculated_sum"], warning["stated_total"]["normalized"], warning["discrepancy"]) == (
        40999, 3900, -37099)

    # Amounts, the transcript and the incident statement are left as stated
    amounts = [(r["word"], r["normalized"]) for r in result["raw_entities"] if r["entity_group"] == "AMOUNT"]
    assert amounts == [("चौबीस हज़ार उन्नीस सौ निन्यानवे", 25999), ("पंद्रह हज़ार", 15000), ("3900", 3900)]
    assert result["incident"] == HINGLISH_MISMATCH.strip()


def test_no_warning_entry_when_amounts_agree_or_are_unrelated():
    for text in ("पहले 5000 और फिर 3000 रुपए कटे. कुल 8000 रुपए कटे.",
                 "मेरे phone की कीमत 60 हज़ार रुपए थी."):
        assert not [r for r in extract(text)["raw_entities"] if r["entity_group"] == "REVIEW_WARNING"]


def test_warning_does_not_change_other_values_or_the_draft():
    result = extract(HINGLISH_MISMATCH)
    assert result["person_names"] == [] and result["dates"] == []
    fir = fir_service.generate_fir_draft("0a1b2c3d-0000-4000-8000-000000000003", {
        "person_names": result["person_names"], "locations": result["locations"],
        "dates": result["dates"], "incident": result["incident"]}, "hi")
    assert fir.count(HINGLISH_MISMATCH.strip()) == 1   # statement verbatim, total not replaced
    assert "40999" not in fir and "40,999" not in fir   # no calculated value written into the draft


def test_extraction_endpoint_returns_the_warning(client, make_case):
    case = make_case(language="hi", text=HINGLISH_MISMATCH)
    response = client.post(f"/api/ner/extract/{case.id}")
    assert response.status_code == 200
    raw = response.json()["entities"]["raw_entities"]
    (warning,) = [r for r in raw if r["entity_group"] == "REVIEW_WARNING"]
    assert warning["status"] == "mismatch" and warning["discrepancy"] == -37099
