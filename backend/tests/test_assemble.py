"""
C11 field assembly (services/assemble.py).

- Golden tests: 10 scripted transcripts (English, Hindi, mixed), through the
  real C10 extraction and the assembly, including a conflict, a missing
  time, Aadhaar privacy, unsupported ownership and roles, separate amounts,
  relative dates, and not_assessed versus not_stated.
- Database tests: stale extraction, timing per transcript kind, the
  officer overlay, and that assembly and re-extraction never change a
  human decision.
- Property test: every extracted or inferred field has evidence whose
  quote equals transcript[start:end], and no Aadhaar-like number is quoted.

All transcripts are synthetic.
"""

import asyncio
import json
from datetime import date, datetime, time, timezone

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from asr_fakes import fake_transcription
from models.models import (
    Case, CasePerson, CasePersonRole, Entity, LanguageEnum, Transcript, TranscriptOrigin,
)
from services import assemble, verify
from services.assemble import FIELD_CATALOGUE, STATUSES, assemble_fields, assemble_from_extraction
from services.entity_store import store_extraction
from services.extraction import extraction_service, rules
from services.transcript_versions import create_correction, get_current_transcript, new_original_transcript

ASSESSED = {spec.field_id for spec in FIELD_CATALOGUE if spec.assessed_by}
OFFICER_ONLY = {spec.field_id for spec in FIELD_CATALOGUE if spec.source in ("B", "C")}


def extract(text, language="en"):
    return asyncio.run(extraction_service.extract_entities(text, language))


def fields_of(result):
    return {f["field_id"]: f for f in result["fields"]}


def assemble_text(text, language="en", **kwargs):
    return assemble_from_extraction(text, extract(text, language)["raw_entities"], **kwargs)


def check_evidence_invariant(text, result):
    protected = verify.protected_spans(text)
    for field in result["fields"]:
        assert field["status"] in STATUSES
        assert field["requires_review"] is True
        if field["status"] in ("extracted", "inferred"):
            assert field["value"] is not None and field["evidence"], field["field_id"]
        for item in field["evidence"] + [c["evidence"] for c in field["candidates"]]:
            assert item["quote"] == text[item["start"]:item["end"]]
            assert not rules.contains_aadhaar(item["quote"])
            assert not verify.overlaps_protected(item["start"], item["end"], protected)
        if field["status"] in ("not_stated", "not_assessed", "conflicting"):
            assert field["value"] is None


# ===================================================================== golden transcripts

GOLDEN = [
    ("01 english, complete", "en",
     "My name is Asha Verma. I live in Sector 15, Noida. On 3 March 2026 at 9:30 PM my phone was "
     "snatched near Lakeview Market. My number is 9876543210. I lost a total of ₹25,000.",
     {"IIF1.06A.INF_NAME": ("extracted", "Asha Verma"),
      "IIF1.06G.INF_ADDRESS": ("extracted", "Sector 15, Noida"),
      "IIF1.05B.OCC_ADDRESS": ("extracted", "Lakeview Market"),
      "IIF1.03A.OCC_DATE_FROM": ("extracted", "2026-03-03"),
      "IIF1.03A.OCC_TIME_FROM": ("extracted", "21:30"),
      "IIF1.06H.INF_TEL_NO": ("extracted", "+919876543210"),
      "IIF1.10.PROPERTY_TOTAL_VALUE": ("extracted", 25000)}),
    ("02 hindi, complete", "hi",
     "मेरा नाम सुमित कुमार है। मैं गांधी नगर में रहता हूं। 22 मार्च 2026 को रात 10 बजे सेक्टर 14 के पास "
     "मेरा फोन छीन लिया गया। मेरा नंबर 98765 43210 है। कुल 15000 रुपये का नुकसान हुआ।",
     {"IIF1.06A.INF_NAME": ("extracted", "सुमित कुमार"),
      "IIF1.06G.INF_ADDRESS": ("extracted", "गांधी नगर"),
      "IIF1.05B.OCC_ADDRESS": ("extracted", "सेक्टर 14"),
      "IIF1.03A.OCC_DATE_FROM": ("extracted", "2026-03-22"),
      "IIF1.03A.OCC_TIME_FROM": ("extracted", "22:00"),
      "IIF1.06H.INF_TEL_NO": ("extracted", "+919876543210"),
      "IIF1.10.PROPERTY_TOTAL_VALUE": ("extracted", 15000)}),
    ("03 mixed hindi-english", "hi",
     "mera naam Ravi Kumar hai. 5 April 2026 को 7:30 PM पर mera bag near Lakeview Market छीना गया। "
     "total ₹ 5000 का नुकसान हुआ।",
     {"IIF1.06A.INF_NAME": ("extracted", "Ravi Kumar"),
      "IIF1.03A.OCC_DATE_FROM": ("extracted", "2026-04-05"),
      "IIF1.03A.OCC_TIME_FROM": ("extracted", "19:30"),
      "IIF1.05B.OCC_ADDRESS": ("extracted", "Lakeview Market"),
      "IIF1.10.PROPERTY_TOTAL_VALUE": ("extracted", 5000),
      "IIF1.06H.INF_TEL_NO": ("not_stated", None)}),
    ("04 conflicting dates", "en",
     "My name is Priya Sharma. It happened on 3 March 2026 near Lakeview Market. "
     "Sorry, it was on 4 March 2026.",
     {"IIF1.03A.OCC_DATE_FROM": ("conflicting", None),
      "IIF1.06A.INF_NAME": ("extracted", "Priya Sharma")}),
    ("05 missing time", "en",
     "My name is Priya Sharma. On 3 March 2026 my bag was taken near Lakeview Market.",
     {"IIF1.03A.OCC_DATE_FROM": ("extracted", "2026-03-03"),
      "IIF1.03A.OCC_TIME_FROM": ("not_stated", None)}),
    ("06 aadhaar privacy", "en",
     "My name is Asha Verma. My Aadhaar number is 2345 6789 0123 and my phone is 9876543210.",
     {"IIF1.06A.INF_NAME": ("extracted", "Asha Verma"),
      "IIF1.06H.INF_TEL_NO": ("extracted", "+919876543210")}),
    ("07 ownership and roles not established", "en",
     "His name is Ramesh Kumar. Mr. Sharma called me from 9876543210 in Delhi.",
     {"IIF1.06A.INF_NAME": ("not_stated", None),
      "IIF1.05B.OCC_ADDRESS": ("not_stated", None),
      "IIF1.06G.INF_ADDRESS": ("not_stated", None),
      "IIF1.06H.INF_TEL_NO": ("extracted", "+919876543210")}),
    ("08 separate amounts", "en",
     "He took ₹500 from me and then ₹700 more.",
     {"IIF1.10.PROPERTY_TOTAL_VALUE": ("not_stated", None)}),
    ("09 relative date and vehicle", "en",
     "Yesterday my bike MH 12 AB 1234 was stolen near Lakeview Market.",
     {"IIF1.03A.OCC_DATE_FROM": ("not_stated", None),
      "IIF1.05B.OCC_ADDRESS": ("extracted", "Lakeview Market")}),
    ("10 nothing stated", "en",
     "I need help.",
     {field_id: ("not_stated", None) for field_id in ASSESSED}),
]


@pytest.mark.parametrize("name, language, text, expected", GOLDEN, ids=[g[0] for g in GOLDEN])
def test_golden(name, language, text, expected):
    result = assemble_text(text, language)
    fields = fields_of(result)
    assert len(fields) == len(FIELD_CATALOGUE)
    for field_id, (status, value) in expected.items():
        assert (fields[field_id]["status"], fields[field_id]["value"]) == (status, value), field_id
    check_evidence_invariant(text, result)
    # Fields no C10 rule looks for are not_assessed, never not_stated
    for field_id, field in fields.items():
        if field_id not in ASSESSED and field_id not in OFFICER_ONLY:
            assert field["status"] == "not_assessed", field_id
        if field_id in OFFICER_ONLY:
            assert (field["status"], field["value"]) == ("officer_entry", None), field_id


def test_golden_conflict_lists_both_values_with_evidence():
    text = GOLDEN[3][2]
    field = fields_of(assemble_text(text))["IIF1.03A.OCC_DATE_FROM"]
    assert [c["value"] for c in field["candidates"]] == ["2026-03-03", "2026-03-04"]
    assert [c["evidence"]["quote"] for c in field["candidates"]] == ["3 March 2026", "4 March 2026"]


def test_golden_the_same_value_twice_is_not_a_conflict():
    text = "My name is Asha Verma. On 3 March 2026 it happened. Yes, on 3 March 2026."
    field = fields_of(assemble_text(text))["IIF1.03A.OCC_DATE_FROM"]
    assert (field["status"], field["value"], len(field["evidence"])) == ("extracted", "2026-03-03", 2)


def test_golden_aadhaar_never_appears_unmasked():
    text = GOLDEN[5][2]
    result = assemble_text(text)
    dumped = json.dumps(result, ensure_ascii=False)
    assert "2345 6789 0123" not in dumped and "23456789" not in dumped
    assert [(u["entity_group"], u["word"], u["reason"]) for u in result["unassigned_mentions"]] == [
        ("AADHAAR", "XXXX XXXX 0123", "masked")]


def test_golden_unsupported_ownership_and_roles():
    result = assemble_text(GOLDEN[6][2])
    phone = fields_of(result)["IIF1.06H.INF_TEL_NO"]
    assert phone["warnings"] == ["phone_owner_unconfirmed"]  # never assigned to anyone
    reasons = {(u["word"], u["reason"]) for u in result["unassigned_mentions"]}
    assert ("Ramesh Kumar", "person_role_not_established") in reasons
    assert ("Sharma", "person_role_not_established") in reasons
    assert ("Delhi", "place_role_not_explicit") in reasons


def test_golden_model_person_labels_never_fill_the_name(monkeypatch):
    from services.extraction.ner import pretrained_ner
    text = "Ramesh Kumar took my phone."
    monkeypatch.setattr(pretrained_ner, "ner_pipeline", lambda t: [
        {"entity_group": "PER", "word": "Ramesh Kumar", "start": 0, "end": 12, "score": 0.99}])
    result = assemble_text(text)
    assert fields_of(result)["IIF1.06A.INF_NAME"]["status"] == "not_stated"
    assert ("Ramesh Kumar", "person_role_not_established") in {
        (u["word"], u["reason"]) for u in result["unassigned_mentions"]}


def test_golden_separate_amounts_are_listed_not_conflicting():
    result = assemble_text(GOLDEN[7][2])
    assert [(u["word"], u["reason"]) for u in result["unassigned_mentions"]] == [
        ("500", "not_a_stated_total"), ("700", "not_a_stated_total")]


def test_golden_relative_date_is_inferred_only_with_a_recording_date():
    text = GOLDEN[8][2]
    without = assemble_text(text)
    assert ("Yesterday", "no_recording_date") in {
        (u["word"], u["reason"]) for u in without["unassigned_mentions"]}
    with_date = fields_of(assemble_text(text, recording_date=date(2026, 11, 20)))["IIF1.03A.OCC_DATE_FROM"]
    assert (with_date["status"], with_date["value"], with_date["origin"]) == (
        "inferred", "2026-11-19", "ai_inferred")
    assert with_date["evidence"][0]["quote"] == "Yesterday"
    vehicle = {(u["entity_group"], u["reason"]) for u in without["unassigned_mentions"]}
    assert ("VEHICLE", "no_iif_field") in vehicle


def test_golden_item_12_is_never_filled_from_the_transcript():
    field = fields_of(assemble_text(GOLDEN[0][2]))["IIF1.12.FIR_CONTENTS"]
    assert (field["status"], field["value"]) == ("officer_entry", None)


def test_stored_entries_with_wrong_words_are_not_trusted():
    text = "My name is Asha Verma."
    raw = [{"entity_group": "PER", "word": "Ravi Kumar", "start": 11, "end": 21, "source": "regex",
            "self_identified": True}]
    result = assemble_from_extraction(text, raw)
    assert fields_of(result)["IIF1.06A.INF_NAME"]["status"] == "not_stated"
    assert result["unassigned_mentions"][0]["reason"] == "evidence_not_verified"


def test_a_stored_value_is_recomputed_not_copied():
    text = "On 3 March 2026 it happened."
    raw = [{"entity_group": "DATE", "kind": "date", "word": "3 March 2026", "start": 3, "end": 15,
            "source": "regex", "normalized": "1999-01-01"}]
    assert fields_of(assemble_from_extraction(text, raw))["IIF1.03A.OCC_DATE_FROM"]["value"] == "2026-03-03"


# ===================================================================== property test

FRAGMENTS = [
    "My name is Asha Verma.", "mera naam Ravi Kumar hai", "मेरा नाम सुमित कुमार है।", "His name is Raju.",
    "I live in Sector 15, Noida.", "near Lakeview Market", "मैं गांधी नगर में रहता हूं", "सेक्टर 14 के पास",
    "on 3 March 2026", "on 4 March 2026", "at 9:30 PM", "रात 10 बजे", "yesterday", "कल", "3 March",
    "9876543210", "+91 98765-43210", "a total of ₹25,000", "₹500", "कुल 15000 रुपये",
    "Aadhaar 2345 6789 0123", "MH 12 AB 1234", "Delhi", ".", ",", "।", "and", "और",
]


@settings(max_examples=150, deadline=None, database=None, suppress_health_check=[HealthCheck.too_slow])
@given(pieces=st.lists(st.one_of(st.sampled_from(FRAGMENTS), st.text(max_size=8)), max_size=10),
       language=st.sampled_from(["en", "hi"]),
       recording_date=st.one_of(st.none(), st.dates(min_value=date(2020, 1, 1), max_value=date(2030, 1, 1))))
def test_property_every_ai_field_has_exact_evidence(pieces, language, recording_date):
    text = " ".join(pieces)
    result = assemble_text(text, language, recording_date=recording_date)
    check_evidence_invariant(text, result)
    assert "2345 6789 0123" not in json.dumps(result, ensure_ascii=False)


# ===================================================================== database: state, timing, overlay

def make_case(db, text, language="en", origin="asr", **case_columns):
    """A case with version 1 (ASR original with segments, or a legacy text) and an extraction."""
    case = Case(language=LanguageEnum(language), **case_columns)
    db.add(case)
    db.flush()
    if origin == "asr":
        db.add(new_original_transcript(case.id, fake_transcription(text, language), "synthetic.wav",
                                       declared_language=language))
    else:
        db.add(Transcript(case_id=case.id, version_number=1, origin=TranscriptOrigin.LEGACY_UNVERSIONED,
                          text=text))
    db.commit()
    run_extraction(db, case.id, language)
    return case.id


def run_extraction(db, case_id, language="en"):
    current = get_current_transcript(db, case_id)
    store_extraction(db, case_id, current.id, extract(current.text, language),
                     datetime.now(timezone.utc).replace(tzinfo=None))
    return current


def human_state(db, case_id):
    """Every human-owned value of a case, as stored."""
    db.expire_all()
    case = db.get(Case, case_id)
    registration = {c: getattr(case, c) for c in (
        "complainant_name", "complainant_address", "complainant_phone", "incident_date", "incident_time",
        "incident_location", "incident_description", "police_station", "district", "official_fir_number")}
    people = sorted((p.name, p.origin, p.confirmed_at, sorted(r.role for r in p.roles))
                    for p in db.query(CasePerson).filter(CasePerson.case_id == case_id))
    transcripts = [(t.id, t.text) for t in db.query(Transcript).filter(Transcript.case_id == case_id)]
    return registration, people, transcripts


SPOKEN = "My name is Asha Verma. On 3 March 2026 at 9:30 PM it happened near Lakeview Market."


def test_assembly_of_a_current_extraction(db):
    case_id = make_case(db, SPOKEN)
    result = assemble_fields(db, case_id)
    assert result["state"] == "ok" and result["source_version_number"] == 1
    text = get_current_transcript(db, case_id).text
    check_evidence_invariant(text, result)
    name = fields_of(result)["IIF1.06A.INF_NAME"]
    assert name["value"] == "Asha Verma"
    # Version 1: word-level times from the stored words
    assert name["evidence"][0]["audio_time"]["precision"] == "word"
    assert 0 <= name["evidence"][0]["audio_time"]["start"] < name["evidence"][0]["audio_time"]["end"]


def test_a_corrected_version_has_segment_times_only(db):
    case_id = make_case(db, SPOKEN)
    current = get_current_transcript(db, case_id)
    create_correction(db, case_id, current.text.replace("Lakeview", "Lakeside"), base_version=1,
                      correction_reason="spelling")
    db.commit()
    run_extraction(db, case_id)
    result = assemble_fields(db, case_id)
    assert result["source_version_number"] == 2
    field = fields_of(result)["IIF1.05B.OCC_ADDRESS"]
    assert field["value"] == "Lakeside Market"
    assert field["evidence"][0]["audio_time"]["precision"] == "segment"


def test_a_legacy_transcript_has_no_audio_time(db):
    case_id = make_case(db, SPOKEN, origin="legacy")
    field = fields_of(assemble_fields(db, case_id))["IIF1.06A.INF_NAME"]
    assert field["value"] == "Asha Verma" and field["evidence"][0]["audio_time"] is None


def test_stale_extraction_is_not_assembled(db):
    case_id = make_case(db, SPOKEN)
    current = get_current_transcript(db, case_id)
    create_correction(db, case_id, current.text + " Extra words.", base_version=1, correction_reason="added")
    db.commit()
    result = assemble_fields(db, case_id)
    assert result["state"] == "stale" and result["fields"] is None
    assert "not extracted from the current transcript version" in result["message"]


def test_unknown_provenance_is_stale_and_other_states(db, make_case):
    legacy = make_case(entities={"person_names": []}, legacy_entities=True)
    assert assemble_fields(db, legacy.id)["state"] == "stale"
    no_extraction = make_case()
    assert assemble_fields(db, no_extraction.id)["state"] == "no_extraction"
    import uuid
    assert assemble_fields(db, uuid.uuid4())["state"] == "case_not_found"


def add_person(db, case_id, name, *roles):
    person = CasePerson(case_id=case_id, name=name, origin="OFFICER_ADDED")
    db.add(person)
    db.flush()
    for role in roles:
        db.add(CasePersonRole(person_id=person.id, role=role))
    db.commit()
    return person


def test_officer_values_are_shown_and_never_overwritten(db):
    case_id = make_case(db, SPOKEN, complainant_name="Asha R. Verma", police_station="Sector 20 PS",
                        district="Gautam Buddh Nagar", incident_date=date(2026, 3, 2),
                        incident_time=time(21, 30), incident_description="Officer's account.")
    add_person(db, case_id, "Raju", "ACCUSED")
    add_person(db, case_id, "Mohan", "WITNESS")
    before = human_state(db, case_id)

    first = assemble_fields(db, case_id)
    assert not db.new and not db.dirty and not db.deleted  # read-only
    run_extraction(db, case_id)                             # re-extraction
    second = assemble_fields(db, case_id)
    assert human_state(db, case_id) == before
    assert first["fields"] == second["fields"]

    fields = fields_of(second)
    assert (fields["IIF1.06A.INF_NAME"]["status"], fields["IIF1.06A.INF_NAME"]["value"]) == (
        "officer_entry", "Asha R. Verma")
    # the AI candidate stays visible beside the officer's value
    assert [c["value"] for c in fields["IIF1.06A.INF_NAME"]["candidates"]] == ["Asha Verma"]
    assert fields["IIF1.03A.OCC_DATE_FROM"]["value"] == "2026-03-02"   # not the transcript's 3 March
    assert fields["IIF1.03A.OCC_TIME_FROM"]["value"] == "21:30"
    assert fields["IIF1.01.POLICE_STATION"]["value"] == "Sector 20 PS"
    assert fields["IIF1.01.DISTRICT"]["value"] == "Gautam Buddh Nagar"
    assert fields["IIF1.12.FIR_CONTENTS"]["value"] == "Officer's account."
    assert fields["IIF1.07.ACCUSED_DETAILS"]["value"] == ["Raju"]       # a witness is not an accused
    assert fields["IIF1.01.FIR_NO"]["value"] is None                    # never generated


def test_a_complainant_role_is_the_name_and_differing_officer_values_conflict(db):
    case_id = make_case(db, SPOKEN)
    add_person(db, case_id, "Asha Verma", "COMPLAINANT")
    name = fields_of(assemble_fields(db, case_id))["IIF1.06A.INF_NAME"]
    assert (name["status"], name["value"], name["origin"]) == ("officer_entry", "Asha Verma", "officer")

    other = make_case(db, SPOKEN, complainant_name="Sunita Rao")
    add_person(db, other, "Asha Verma", "COMPLAINANT")
    name = fields_of(assemble_fields(db, other))["IIF1.06A.INF_NAME"]
    assert (name["status"], name["value"], name["warnings"]) == ("conflicting", None, ["officer_values_differ"])


def test_extraction_alone_never_assigns_a_role(db):
    case_id = make_case(db, SPOKEN)
    assemble_fields(db, case_id)
    assert db.query(CasePersonRole).join(CasePerson).filter(CasePerson.case_id == case_id).count() == 0
    assert db.query(Entity).filter(Entity.case_id == case_id).one().person_names == ["Asha Verma"]


def test_assembly_writes_nothing(db, monkeypatch):
    case_id = make_case(db, SPOKEN, complainant_name="Asha Verma")
    writes = []
    monkeypatch.setattr(type(db), "commit", lambda self: writes.append("commit"))
    monkeypatch.setattr(type(db), "flush", lambda self, *a, **k: writes.append("flush"))
    assemble_fields(db, case_id)
    assert writes == []


def test_entity_list_edits_without_evidence_are_ignored(db):
    """Decision D2: names typed into the entity record are not candidates."""
    case_id = make_case(db, SPOKEN)
    entity = db.query(Entity).filter(Entity.case_id == case_id).one()
    entity.person_names = ["Typed Name"]
    entity.locations = ["Typed Place"]
    db.commit()
    fields = fields_of(assemble_fields(db, case_id))
    assert fields["IIF1.06A.INF_NAME"]["value"] == "Asha Verma"
    assert "Typed" not in json.dumps(fields)


# ===================================================================== C11.1 D2: fuzzy re-anchoring

def entry(group, word, start, end, **extra):
    return {"entity_group": group, "word": word, "start": start, "end": end, "source": "regex",
            "rule": "test", **extra}


def unassigned_reasons(result):
    return [(u["entity_group"], u["reason"]) for u in result["unassigned_mentions"]]


def test_a_near_identical_date_with_another_value_is_not_reanchored():
    text = "It happened on 8 March 2026 near the gate."
    raw = [entry("DATE", "3 March 2026", 15, 27, kind="date")]
    result = assemble_from_extraction(text, raw)
    assert fields_of(result)["IIF1.03A.OCC_DATE_FROM"]["status"] == "not_stated"
    assert unassigned_reasons(result) == [("DATE", "reanchored_value_differs")]


def test_a_near_identical_phone_with_other_digits_is_not_reanchored():
    text = "Call me on 9876543211 please."
    raw = [entry("PHONE", "9876543210", 11, 21)]
    result = assemble_from_extraction(text, raw)
    assert fields_of(result)["IIF1.06H.INF_TEL_NO"]["status"] == "not_stated"
    assert unassigned_reasons(result) == [("PHONE", "reanchored_value_differs")]


def test_duplicate_occurrences_are_not_chosen_between():
    text = "My name is Asha Verma. I said: my name is Asha Verma."
    raw = [entry("PER", "Asha Verma", 23, 33, self_identified=True)]  # points at neither
    result = assemble_from_extraction(text, raw)
    assert fields_of(result)["IIF1.06A.INF_NAME"]["status"] == "not_stated"
    assert unassigned_reasons(result) == [("PER", "evidence_not_verified")]


@pytest.mark.parametrize("start, end", [(None, None), ("15", "27"), (True, 27), (15, None)])
def test_malformed_or_missing_offsets_are_never_candidates(start, end):
    text = "It happened on 3 March 2026."
    result = assemble_from_extraction(text, [entry("DATE", "3 March 2026", start, end, kind="date")])
    assert fields_of(result)["IIF1.03A.OCC_DATE_FROM"]["status"] == "not_stated"
    assert unassigned_reasons(result) == [("DATE", "no_offsets")]


@pytest.mark.parametrize("group, word, shift, field_id, value, extra", [
    ("DATE", "3 March 2026", 2, "IIF1.03A.OCC_DATE_FROM", "2026-03-03", {"kind": "date"}),
    ("PHONE", "98765 43210", -3, "IIF1.06H.INF_TEL_NO", "+919876543210", {}),
    ("PER", "Asha Verma", 4, "IIF1.06A.INF_NAME", "Asha Verma", {"self_identified": True}),
])
def test_legitimate_reanchoring_keeps_an_identical_value(group, word, shift, field_id, value, extra):
    text = "My name is Asha Verma. On 3 March 2026 near Lakeview Market, call 98765 43210."
    start = text.index(word)
    result = assemble_from_extraction(text, [entry(group, word, start + shift, start + shift + len(word),
                                                   **extra)])
    field = fields_of(result)[field_id]
    assert (field["status"], field["value"]) == ("extracted", value)
    evidence = field["evidence"][0]
    assert (evidence["match"], evidence["start"], evidence["quote"]) == ("fuzzy", start, text[start:start + len(word)])
    check_evidence_invariant(text, result)


# ===================================================================== C11.1 D3: Aadhaar in context

def test_a_phone_candidate_on_digits_c10_reads_as_aadhaar_is_refused():
    text = "Mera aadhaar 9876543210 hai"
    result = assemble_from_extraction(text, [entry("PHONE", "9876543210", 13, 23)])
    assert fields_of(result)["IIF1.06H.INF_TEL_NO"]["status"] == "not_stated"
    assert [(u["word"], u["reason"]) for u in result["unassigned_mentions"]] == [
        ("XXXXXX3210", "overlaps_aadhaar")]
    assert "987654" not in json.dumps(result)


AADHAAR_TEXT = "My Aadhaar is 2345 6789 0123 and my phone is 9876543210. Bike MH 12 AB 1234 in Delhi."


def test_partial_aadhaar_digits_in_an_unassigned_mention_are_masked_in_context():
    start = AADHAAR_TEXT.index("6789")
    result = assemble_from_extraction(AADHAAR_TEXT, [entry("AMOUNT", "6789 0123", start, start + 9)])
    assert [(u["word"], u["reason"]) for u in result["unassigned_mentions"]] == [
        ("XXXX 0123", "overlaps_aadhaar")]  # as C10 masks the whole number: last four only
    assert "6789" not in json.dumps(result)


@pytest.mark.parametrize("start, end", [(0, 2), (None, None)])
def test_an_unplaceable_word_never_shows_digits_of_a_protected_number(start, end):
    result = assemble_from_extraction(AADHAAR_TEXT, [entry("AMOUNT", "6789 0123", start, end)])
    assert [u["word"] for u in result["unassigned_mentions"]] == ["XXXX XXXX"]


def test_evidence_overlapping_only_part_of_an_aadhaar_number_is_refused():
    start = AADHAAR_TEXT.index("0123")
    # a place candidate whose span takes in the last group of the number
    result = assemble_from_extraction(AADHAAR_TEXT, [entry("LOC", "0123 and my", start, start + 11)])
    assert result["unassigned_mentions"][0]["reason"] == "overlaps_aadhaar"
    assert "2345" not in json.dumps(result) and "6789" not in json.dumps(result)


def test_ordinary_phone_and_other_text_are_not_masked():
    result = assemble_text(AADHAAR_TEXT)
    fields = fields_of(result)
    assert (fields["IIF1.06H.INF_TEL_NO"]["status"], fields["IIF1.06H.INF_TEL_NO"]["value"]) == (
        "extracted", "+919876543210")
    assert fields["IIF1.06H.INF_TEL_NO"]["evidence"][0]["quote"] == "9876543210"
    words = {u["word"] for u in result["unassigned_mentions"]}
    assert {"XXXX XXXX 0123", "MH 12 AB 1234", "Delhi"} <= words
    dumped = json.dumps(result)
    assert "2345" not in dumped and "6789" not in dumped
    check_evidence_invariant(AADHAAR_TEXT, result)


def test_assembly_leaves_the_stored_transcript_unchanged(db):
    case_id = make_case(db, AADHAAR_TEXT)
    before = [(t.id, t.text) for t in db.query(Transcript).filter(Transcript.case_id == case_id)]
    result = assemble_fields(db, case_id)
    db.expire_all()
    after = [(t.id, t.text) for t in db.query(Transcript).filter(Transcript.case_id == case_id)]
    assert after == before and "2345 6789 0123" in after[0][1]   # never masked in storage
    assert result["state"] == "ok" and "6789" not in json.dumps(result, default=str)


# ===================================================================== C11.1 D1: extractor provenance

from services.entity_store import TranscriptChangedError  # noqa: E402
from services.extraction import EXTRACTOR_VERSION  # noqa: E402

# Mentions in the shape the extractor before C10 stored them: regex entries
# without 'rule', no PHONE, no self_identified, nothing masked
LEGACY_RAW = [{"entity_group": "PER", "word": "Asha Verma", "start": 11, "end": 21, "score": None,
               "source": "regex"}]


def entity_of(db, case_id):
    db.expire_all()
    return db.query(Entity).filter(Entity.case_id == case_id).one()


def make_legacy(db, case_id, raw):
    """What a row stored before 0013_extractor_version holds: no version."""
    entity = entity_of(db, case_id)
    entity.raw_entities, entity.extractor_version = raw, None
    db.commit()


def test_a_c10_result_carries_its_version_and_storing_records_it(db):
    assert extract("I need help.")["extractor_version"] == EXTRACTOR_VERSION == "c10-v1"
    case_id = make_case(db, SPOKEN)
    assert entity_of(db, case_id).extractor_version == EXTRACTOR_VERSION


@pytest.mark.parametrize("raw", [LEGACY_RAW, []], ids=["legacy populated", "legacy empty"])
def test_a_legacy_row_naming_the_current_version_needs_re_extraction(db, raw):
    case_id = make_case(db, SPOKEN, complainant_name="Asha R. Verma")
    add_person(db, case_id, "Raju", "ACCUSED")
    make_legacy(db, case_id, raw)
    before = human_state(db, case_id)

    result = assemble_fields(db, case_id)

    assert result["state"] == "reextract_required" and result["fields"] is None
    assert result["extractor_version"] is None
    assert "earlier or unknown extractor" in result["message"]
    assert not db.new and not db.dirty and not db.deleted
    assert human_state(db, case_id) == before
    assert entity_of(db, case_id).extractor_version is None   # never filled in by assembly


def test_an_unsupported_version_needs_re_extraction(db):
    case_id = make_case(db, SPOKEN)
    entity = entity_of(db, case_id)
    entity.extractor_version = "c9-v7"
    db.commit()
    result = assemble_fields(db, case_id)
    assert (result["state"], result["extractor_version"], result["fields"]) == (
        "reextract_required", "c9-v7", None)


def test_a_current_empty_extraction_assembles_normally(db):
    case_id = make_case(db, "I need help.")
    entity = entity_of(db, case_id)
    assert entity.raw_entities == [] and entity.extractor_version == EXTRACTOR_VERSION
    result = assemble_fields(db, case_id)
    assert result["state"] == "ok"
    fields = fields_of(result)
    assert {fields[f]["status"] for f in ASSESSED} == {"not_stated"}


def test_freshness_is_still_checked_first(db):
    case_id = make_case(db, SPOKEN)
    make_legacy(db, case_id, LEGACY_RAW)
    current = get_current_transcript(db, case_id)
    create_correction(db, case_id, current.text + " More.", base_version=1, correction_reason="added")
    db.commit()
    assert assemble_fields(db, case_id)["state"] == "stale"


def test_re_extraction_replaces_a_legacy_row_and_keeps_human_decisions(db):
    case_id = make_case(db, SPOKEN, complainant_name="Asha R. Verma", incident_date=date(2026, 3, 2))
    add_person(db, case_id, "Asha Verma", "COMPLAINANT")
    make_legacy(db, case_id, LEGACY_RAW)
    before = human_state(db, case_id)
    assert assemble_fields(db, case_id)["state"] == "reextract_required"

    run_extraction(db, case_id)

    assert entity_of(db, case_id).extractor_version == EXTRACTOR_VERSION
    result = assemble_fields(db, case_id)
    assert result["state"] == "ok"
    assert human_state(db, case_id) == before
    name = fields_of(result)["IIF1.06A.INF_NAME"]
    assert (name["status"], name["value"]) == ("conflicting", None)   # two officer values, as before


def test_a_stale_extraction_cannot_mark_a_row_as_current(db):
    case_id = make_case(db, SPOKEN)
    make_legacy(db, case_id, LEGACY_RAW)
    v1 = get_current_transcript(db, case_id)
    extracted = extract(v1.text)                      # made from version 1 ...
    create_correction(db, case_id, v1.text + " More.", base_version=1, correction_reason="added")
    db.commit()                                       # ... which is no longer current

    with pytest.raises(TranscriptChangedError):
        store_extraction(db, case_id, v1.id, extracted, datetime.now(timezone.utc).replace(tzinfo=None))

    entity = entity_of(db, case_id)
    assert (entity.extractor_version, entity.raw_entities, entity.source_transcript_id) == (
        None, LEGACY_RAW, v1.id)
    assert assemble_fields(db, case_id)["state"] == "stale"


def test_a_failed_store_cannot_mark_a_row_as_current(db, monkeypatch):
    import services.entity_store as entity_store
    case_id = make_case(db, SPOKEN)
    make_legacy(db, case_id, LEGACY_RAW)
    current = get_current_transcript(db, case_id)
    extracted = extract(current.text)

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic failure after the flush")
    monkeypatch.setattr(entity_store, "get_current_transcript", broken)
    with pytest.raises(RuntimeError):
        store_extraction(db, case_id, current.id, extracted, datetime.now(timezone.utc).replace(tzinfo=None))

    entity = entity_of(db, case_id)
    assert (entity.extractor_version, entity.raw_entities) == (None, LEGACY_RAW)
    assert assemble_fields(db, case_id)["state"] == "reextract_required"


def test_an_uncommitted_store_that_is_rolled_back_marks_nothing(db):
    """The pipeline's form: commit=False, the caller commits or rolls back."""
    case_id = make_case(db, SPOKEN)
    make_legacy(db, case_id, LEGACY_RAW)
    current = get_current_transcript(db, case_id)
    store_extraction(db, case_id, current.id, extract(current.text),
                     datetime.now(timezone.utc).replace(tzinfo=None), commit=False)
    db.rollback()
    assert entity_of(db, case_id).extractor_version is None


@pytest.mark.parametrize("version", [None, "", 7, "x" * 33])
def test_a_result_that_does_not_name_a_valid_version_clears_it(db, version):
    case_id = make_case(db, SPOKEN)
    current = get_current_transcript(db, case_id)
    unversioned = {**extract(current.text), "extractor_version": version}
    store_extraction(db, case_id, current.id, unversioned, datetime.now(timezone.utc).replace(tzinfo=None))
    assert entity_of(db, case_id).extractor_version is None
    assert assemble_fields(db, case_id)["state"] == "reextract_required"
