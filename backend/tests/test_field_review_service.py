"""
C12 field review service (services/field_review.py): the central
definitions. Candidate IDs, required-field policy, value, reason and
evidence validation, and decision validity. No database needed except where
a FieldDecision object is built in memory. All data is synthetic.
"""

import json
import uuid
from types import SimpleNamespace

import pytest

from services import field_review as fr
from services.assemble import CATALOGUE_BY_ID, FIELD_CATALOGUE
from services.extraction import rules
from services.field_review import FieldReviewError

AADHAAR = "2345 6789 0123"


# ===================================================================== candidate IDs

BASE = dict(field_id="IIF1.06A.INF_NAME", value="Asha Verma", transcript_id=uuid.UUID(int=7),
            transcript_version=1, start=11, end=21, quote="Asha Verma")


def test_candidate_ids_are_deterministic_sha256():
    first = fr.candidate_id(**BASE)
    assert first == fr.candidate_id(**BASE)
    assert len(first) == 64 and set(first) <= set("0123456789abcdef")
    # The transcript id as a UUID or as its text gives the same id
    assert fr.candidate_id(**{**BASE, "transcript_id": str(BASE["transcript_id"])}) == first


@pytest.mark.parametrize("change", [
    {"field_id": "IIF1.06G.INF_ADDRESS"},
    {"value": "Asha Varma"},
    {"value": "asha verma"},
    {"transcript_id": uuid.UUID(int=8)},
    {"transcript_version": 2},
    {"start": 12},
    {"end": 22},
    {"quote": "Asha  Verma"},
])
def test_candidate_ids_change_with_every_part_of_the_candidate(change):
    assert fr.candidate_id(**{**BASE, **change}) != fr.candidate_id(**BASE)


def test_canonical_json_is_order_independent_and_refuses_nan():
    assert fr.canonical_json({"b": 1, "a": "ह"}) == fr.canonical_json({"a": "ह", "b": 1}) == '{"a":"ह","b":1}'
    with pytest.raises(ValueError):
        fr.canonical_json({"a": float("nan")})


# ===================================================================== required-field policy

def test_the_fixed_policy_names_exact_catalogue_fields():
    assert fr.ASSESSED_INFORMANT_FIELDS == (
        "IIF1.03A.OCC_DATE_FROM", "IIF1.03A.OCC_TIME_FROM", "IIF1.05B.OCC_ADDRESS",
        "IIF1.06A.INF_NAME", "IIF1.06G.INF_ADDRESS", "IIF1.06H.INF_TEL_NO",
        "IIF1.10.PROPERTY_TOTAL_VALUE")
    assert set(fr.ALWAYS_REQUIRED_FIELDS) == set(fr.ASSESSED_INFORMANT_FIELDS) | {
        "IIF1.01.DISTRICT", "IIF1.01.POLICE_STATION"}
    assert fr.NEVER_REQUIRED_FIELDS == ("IIF1.01.FIR_NO", "IIF1.01.FIR_DATE")
    assert len(fr.NOT_ASSESSED_INFORMANT_FIELDS) == 14
    assert not set(fr.NOT_ASSESSED_INFORMANT_FIELDS) & set(fr.NOT_STATED_FIELDS)
    assert fr.NOT_STATED_FIELDS == fr.ASSESSED_INFORMANT_FIELDS


def _fields(**overrides):
    fields = {spec.field_id: {"candidates": [], "status": "not_assessed"} for spec in FIELD_CATALOGUE}
    for field_id, field in overrides.items():
        fields[field_id.replace("__", ".")] = field
    return fields


def test_required_fields_without_assembly_are_the_fixed_set_in_catalogue_order():
    required = fr.required_field_ids(None)
    assert set(required) == set(fr.ALWAYS_REQUIRED_FIELDS)
    order = [spec.field_id for spec in FIELD_CATALOGUE]
    assert required == sorted(required, key=order.index)


def test_candidates_and_conflicts_make_a_field_required_except_fir_no_and_date():
    fields = _fields()
    fields["IIF1.06F.INF_OCCUPATION"] = {"candidates": [{"value": "x"}], "status": "extracted"}
    fields["IIF1.07.ACCUSED_DETAILS"] = {"candidates": [], "status": "conflicting"}
    fields["IIF1.01.FIR_NO"] = {"candidates": [{"value": "1"}], "status": "conflicting"}
    fields["IIF1.01.FIR_DATE"] = {"candidates": [], "status": "conflicting"}
    required = set(fr.required_field_ids(fields))
    assert {"IIF1.06F.INF_OCCUPATION", "IIF1.07.ACCUSED_DETAILS"} <= required
    assert not required & {"IIF1.01.FIR_NO", "IIF1.01.FIR_DATE"}
    # Not-assessed informant fields without candidates and optional police fields are not required
    assert not required & (set(fr.NOT_ASSESSED_INFORMANT_FIELDS)
                           - {"IIF1.07.ACCUSED_DETAILS", "IIF1.06F.INF_OCCUPATION"})
    assert "IIF1.13.2.IO_NAME" not in required


def test_every_catalogue_field_has_a_section_and_type():
    for spec in FIELD_CATALOGUE:
        assert fr.section_of(spec.item) in fr.SECTION_TITLES
        assert fr.field_type(spec.field_id) in (
            "text", "names", "date", "time", "datetime", "year", "date_or_year", "amount", "phone")
    assert fr.section_of("13/14") == "13" and fr.section_of("3(a)") == "3"


# ===================================================================== value validation

@pytest.mark.parametrize("field_id, value, stored", [
    ("IIF1.03A.OCC_DATE_FROM", "2026-03-03", "2026-03-03"),
    ("IIF1.03A.OCC_TIME_FROM", "00:00", "00:00"),
    ("IIF1.03A.OCC_TIME_FROM", "23:59", "23:59"),
    ("IIF1.10.PROPERTY_TOTAL_VALUE", 15000, 15000),
    ("IIF1.10.PROPERTY_TOTAL_VALUE", 15000.0, 15000),
    ("IIF1.10.PROPERTY_TOTAL_VALUE", 99.5, 99.5),
    ("IIF1.06H.INF_TEL_NO", "9876543210", "+919876543210"),
    ("IIF1.06H.INF_TEL_NO", "+91 98765-43210", "+919876543210"),
    ("IIF1.06H.INF_TEL_NO", "0120 4567890", "+911204567890"),
    # +91 and ten digits is twelve digits, as an Aadhaar number is: still a valid phone
    ("IIF1.06H.INF_TEL_NO", "+919876543210", "+919876543210"),
    ("IIF1.06A.INF_NAME", "  आशा वर्मा ", "आशा वर्मा"),
    ("IIF1.07.ACCUSED_DETAILS", ["Raju", " Mohan "], ["Raju", "Mohan"]),
    ("IIF1.01.YEAR", 2026, "2026"),
    ("IIF1.06C.INF_DOB_YEAR", "1990-05-01", "1990-05-01"),
    ("IIF1.15.COURT_DESPATCH_DATETIME", "2026-03-04T10:00", "2026-03-04T10:00"),
])
def test_valid_values_are_normalised(field_id, value, stored):
    assert fr.validate_value(field_id, value) == stored


@pytest.mark.parametrize("field_id, value", [
    ("IIF1.03A.OCC_DATE_FROM", "2026-02-30"),
    ("IIF1.03A.OCC_DATE_FROM", "3 March 2026"),
    ("IIF1.03A.OCC_DATE_FROM", 20260303),
    ("IIF1.03A.OCC_TIME_FROM", "24:00"),
    ("IIF1.03A.OCC_TIME_FROM", "9:30"),
    ("IIF1.03A.OCC_TIME_FROM", "21:30:00"),
    ("IIF1.10.PROPERTY_TOTAL_VALUE", 0),
    ("IIF1.10.PROPERTY_TOTAL_VALUE", -5),
    ("IIF1.10.PROPERTY_TOTAL_VALUE", "15000"),
    ("IIF1.10.PROPERTY_TOTAL_VALUE", True),
    ("IIF1.10.PROPERTY_TOTAL_VALUE", float("inf")),
    ("IIF1.06H.INF_TEL_NO", "98765"),
    ("IIF1.06H.INF_TEL_NO", "98765432101"),
    ("IIF1.06H.INF_TEL_NO", 9876543210),
    ("IIF1.06A.INF_NAME", "   "),
    ("IIF1.06A.INF_NAME", 42),
    ("IIF1.06A.INF_NAME", {"name": "x"}),
    ("IIF1.06A.INF_NAME", "x" * 2001),
    ("IIF1.07.ACCUSED_DETAILS", []),
    ("IIF1.01.YEAR", "1850"),
])
def test_invalid_values_are_refused(field_id, value):
    with pytest.raises(FieldReviewError) as raised:
        fr.validate_value(field_id, value)
    assert raised.value.status_code == 422


@pytest.mark.parametrize("field_id, value", [
    ("IIF1.06A.INF_NAME", f"Asha {AADHAAR}"),
    ("IIF1.06G.INF_ADDRESS", "Aadhaar 234567890123 house"),
    ("IIF1.07.ACCUSED_DETAILS", ["Raju", f"Mohan {AADHAAR}"]),
    ("IIF1.10.PROPERTY_TOTAL_VALUE", 234567890123),
])
def test_aadhaar_like_values_are_always_refused_without_echoing_them(field_id, value):
    with pytest.raises(FieldReviewError) as raised:
        fr.validate_value(field_id, value)
    assert raised.value.status_code == 422 and "Aadhaar" in raised.value.detail
    assert "6789" not in raised.value.detail and "234567890123" not in raised.value.detail


def test_reasons():
    assert fr.validate_reason(None, required=False) is None
    assert fr.validate_reason("  ", required=False) is None
    assert fr.validate_reason(" checked ", required=True) == "checked"
    for reason, required in ((None, True), ("   ", True), (7, False), ("x" * 2001, False),
                             (f"Aadhaar {AADHAAR}", False)):
        with pytest.raises(FieldReviewError):
            fr.validate_reason(reason, required)


# ===================================================================== evidence validation

TEXT = "My name is Asha Verma. My Aadhaar is 2345 6789 0123 and मेरा फ़ोन 9876543210 है।"


def test_evidence_must_be_the_exact_slice():
    assert fr.validate_evidence(TEXT, {"start": 11, "end": 21, "quote": "Asha Verma"}) == {
        "start": 11, "end": 21, "quote": "Asha Verma"}
    devanagari = TEXT.index("मेरा")
    assert fr.validate_evidence(TEXT, {"start": devanagari, "end": devanagari + 4, "quote": "मेरा"})


@pytest.mark.parametrize("evidence", [
    {"start": 11, "end": 21, "quote": "asha verma"},          # not exact
    {"start": 12, "end": 22, "quote": "Asha Verma"},          # wrong offsets
    {"start": 21, "end": 11, "quote": ""},
    {"start": 11, "end": 11, "quote": ""},
    {"start": -1, "end": 2, "quote": "My"},
    {"start": 0, "end": len(TEXT) + 1, "quote": TEXT},
    {"start": "11", "end": 21, "quote": "Asha Verma"},
    {"start": 11.0, "end": 21, "quote": "Asha Verma"},
    {"start": True, "end": 21, "quote": "Asha Verma"},
    {"start": 10, "end": 21, "quote": " Asha Verma"},         # surrounding whitespace
    {"start": 11, "end": 21},
    "Asha Verma",
])
def test_invalid_evidence_is_refused(evidence):
    with pytest.raises(FieldReviewError) as raised:
        fr.validate_evidence(TEXT, evidence)
    assert raised.value.status_code == 422


@pytest.mark.parametrize("start, end", [
    (TEXT.index("2345"), TEXT.index("2345") + 14),            # the whole number
    (TEXT.index("6789"), TEXT.index("6789") + 4),             # one group of it
    (TEXT.index("0123"), TEXT.index("0123") + 8),             # partial overlap
    (TEXT.index("Aadhaar"), TEXT.index("2345") + 1),          # one digit of it
])
def test_evidence_touching_an_aadhaar_like_number_is_refused(start, end):
    with pytest.raises(FieldReviewError) as raised:
        fr.validate_evidence(TEXT, {"start": start, "end": end, "quote": TEXT[start:end]})
    assert "Aadhaar" in raised.value.detail and "6789" not in raised.value.detail


# ===================================================================== decision validity

V1, V2 = uuid.UUID(int=1), uuid.UUID(int=2)


def _decision(**kwargs):
    values = dict(source_transcript_id=V1, value="x", evidence=None)
    values.update(kwargs)
    return SimpleNamespace(**values)


@pytest.mark.parametrize("decision, current, expected", [
    (_decision(evidence={"start": 0, "end": 1, "quote": "x"}), V1, ("current", None)),
    (_decision(evidence={"start": 0, "end": 1, "quote": "x"}), V2, ("needs_review", "transcript_changed")),
    (_decision(value=None), V2, ("needs_review", "transcript_changed")),     # not stated
    (_decision(value=None), V1, ("current", None)),
    (_decision(value="Synthetic District"), V2, ("current", None)),          # no evidence
    (_decision(value=["Raju"]), V2, ("current", None)),
])
def test_decision_validity(decision, current, expected):
    assert fr.decision_validity(decision, current) == expected


def test_changed_ai_candidates_are_informational():
    decision = _decision(ai_field={"candidates": [{"candidate_id": "a" * 64}]})
    assert not fr.ai_candidates_changed(decision, {"candidates": [{"candidate_id": "a" * 64}]})
    assert fr.ai_candidates_changed(decision, {"candidates": [{"candidate_id": "b" * 64}]})
    assert not fr.ai_candidates_changed(decision, None)


# ===================================================================== stored AI field

# A SHA-256 hex digest with twelve decimal digits in a row, as an Aadhaar number has
DIGIT_RUN_ID = "621523838687b3904" + "e" * 34 + "f1712c3bf561c"


def _assembled(candidate_id, value="Asha Verma", officer=()):
    return {
        "field_id": "IIF1.06A.INF_NAME", "status": "extracted", "value": value,
        "origin": "ai_extracted", "warnings": [],
        "candidates": [{
            "candidate_id": candidate_id, "value": value, "origin": "ai_extracted", "warnings": [],
            "evidence": {"quote": value, "start": 11, "end": 11 + len(value), "match": "exact",
                         "score": 1.0, "audio_time": None},
        }],
        "officer_values": [{"value": v, "source": "registration"} for v in officer],
    }


def test_a_stored_ai_field_keeps_candidate_ids_exactly():
    assert len(DIGIT_RUN_ID) == 64 and fr._CANDIDATE_ID.fullmatch(DIGIT_RUN_ID)
    assert rules.mask_aadhaar_in_text(DIGIT_RUN_ID) != DIGIT_RUN_ID   # the mask alone would change it
    field = _assembled(DIGIT_RUN_ID)
    stored = fr._stored_ai_field(field)
    assert stored["candidates"][0]["candidate_id"] == DIGIT_RUN_ID
    assert stored["candidates"][0]["evidence"] == field["candidates"][0]["evidence"]
    # Through JSON, as the column keeps it: not a change of the AI candidates
    decision = _decision(ai_field=json.loads(json.dumps(stored)))
    assert not fr.ai_candidates_changed(decision, field)
    assert fr.ai_candidates_changed(decision, _assembled("e" * 64))


def test_a_stored_ai_field_still_masks_aadhaar_like_content():
    field = _assembled(DIGIT_RUN_ID, value=f"Asha {AADHAAR}", officer=[f"Aadhaar {AADHAAR}"])
    stored = fr._stored_ai_field(field)
    masked = "Asha XXXX XXXX 0123"
    assert stored["value"] == stored["candidates"][0]["value"] == masked
    assert stored["candidates"][0]["evidence"]["quote"] == masked
    assert stored["officer_values"] == [{"value": "Aadhaar XXXX XXXX 0123", "source": "registration"}]
    assert AADHAAR not in json.dumps(stored) and "6789" not in json.dumps(stored)
    assert stored["candidates"][0]["candidate_id"] == DIGIT_RUN_ID
    # Only a well-formed digest is kept as it is; anything else is masked as content
    assert fr._stored_ai_field(_assembled("234567890123"))["candidates"][0]["candidate_id"] == "XXXXXXXX0123"


def test_catalogue_version_is_a_valid_snapshot_value():
    assert 1 <= len(fr.CATALOGUE_VERSION) <= 32
    assert set(CATALOGUE_BY_ID) == {spec.field_id for spec in FIELD_CATALOGUE}


@pytest.mark.parametrize("value", [AADHAAR, "234567890123", "2345-6789-0123", "919876543210"])
def test_a_twelve_digit_number_is_never_a_valid_phone(value):
    with pytest.raises(FieldReviewError) as raised:
        fr.validate_value("IIF1.06H.INF_TEL_NO", value)
    assert raised.value.status_code == 422 and "6789" not in raised.value.detail


def test_only_a_stored_phone_value_on_the_phone_field_escapes_the_twelve_digit_rule():
    assert not fr._value_holds_aadhaar("IIF1.06H.INF_TEL_NO", "+919876543210")
    assert fr._value_holds_aadhaar("IIF1.06H.INF_TEL_NO", "234567890123")
    assert fr._value_holds_aadhaar("IIF1.06A.INF_NAME", "+919876543210")
