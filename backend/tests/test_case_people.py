"""
Case people, officer-assigned roles and confirmation (Phase 2.3, step 3).

- People are EXTRACTED (produced by the AI extraction: a stored name backed
  by an AI-produced person-name span of the exact transcript version
  extracted from) or OFFICER_ADDED. A name an officer typed or changed in
  the entity record is never imported as EXTRACTED.
- Only an officer assigns roles; nothing is assigned automatically.
- Confirmation is always against the current transcript version, chosen by
  the server, and becomes stale (not erased) after a correction.

Synthetic data only, on the isolated test database (tests/conftest.py).
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from conftest import legacy_approve
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from models.models import (
    Case, CasePerson, CasePersonRole, Entity, ImmutablePersonProvenanceError, LanguageEnum,
    PersonRole, Transcript,
)

# The regex extraction (the model is not loaded in tests) finds the people
# introduced by "My name is" and "Mr.": real, AI-backed names.
TRANSCRIPT = "My name is Asha Verma. I saw Mr. Ravi Kumar near Lakeview Market."
CORRECTED = "My name is Asha Verma. I saw Mr. Ravi Kumar and Mr. Mohan Das near the station."
NAMES = ["Asha Verma", "Ravi Kumar"]
ROLES = [role.value for role in PersonRole]
APPROVED_DETAIL = {"detail": "This case is approved and can no longer be changed."}


# --- helpers ---------------------------------------------------------------------------------

def _people(client, case_id):
    return client.get(f"/api/people/{case_id}")


def _import(client, case_id, **kwargs):
    return client.post(f"/api/people/{case_id}/import", **kwargs)


def _add(client, case_id, name="Officer Entered Person", **extra):
    return client.post(f"/api/people/{case_id}", json={"name": name, **extra})


def _person_url(case_id, person_id):
    return f"/api/people/{case_id}/{person_id}"


def _assign(client, case_id, person_id, role):
    return client.post(f"{_person_url(case_id, person_id)}/roles", json={"role": role})


def _confirm(client, case_id, person_id, **body):
    return client.post(f"{_person_url(case_id, person_id)}/confirm", json=body or None)


def _correct(client, case_id, text_, base_version):
    return client.put(f"/api/upload/transcript/{case_id}",
                      data={"text": text_, "base_version": base_version,
                            "reason": "Synthetic correction reason"})


def _version_id(db, case_id, number):
    db.expire_all()
    return db.query(Transcript.id).filter(
        Transcript.case_id == UUID(str(case_id)), Transcript.version_number == number).scalar()


def _stored(db, case_id):
    """Every stored person of the case with its roles, as plain values."""
    db.expire_all()
    people = db.query(CasePerson).filter(CasePerson.case_id == UUID(str(case_id))).order_by(
        CasePerson.created_at, CasePerson.id).all()
    return [(p.id, p.name, p.origin, p.extracted_from_transcript_id,
             p.confirmed_against_transcript_id, p.confirmed_at, p.confirmed_by_label,
             sorted(r.role for r in p.roles)) for p in people]


def _role_rows(db):
    db.expire_all()
    return db.query(CasePersonRole).count()


def _run_in_another_session(action):
    from database import SessionLocal

    other = SessionLocal()
    try:
        action(other)
        other.commit()
    finally:
        other.close()


def _correct_in_another_session(case_id, text_, base_version):
    from services.transcript_versions import create_correction

    def correct(session):
        assert create_correction(session, case_id, text_, base_version).status == "created"

    _run_in_another_session(correct)


class _BeforeFlush:
    """
    Run ``action`` once, at the moment a session is about to write and
    ``condition(session)`` holds: after the route's own checks, before its
    write transaction begins. Removed on exit.
    """

    def __init__(self, condition, action):
        self.condition, self.action, self.fired = condition, action, 0

    def __call__(self, session, _context, _instances):
        if not self.fired and self.condition(session):
            self.fired += 1
            self.action()

    def __enter__(self):
        event.listen(Session, "before_flush", self)
        return self

    def __exit__(self, *exc):
        event.remove(Session, "before_flush", self)


def _extracted_case(client, make_case, text_=TRANSCRIPT):
    """A case whose entities come from the real extraction route (provenance and raw_entities)."""
    created = make_case(text=text_)
    assert client.post(f"/api/ner/extract/{created.id}").status_code == 200
    return created


def _entity(db, case_id):
    db.expire_all()
    return db.query(Entity).filter(Entity.case_id == UUID(str(case_id))).one()


def _span(text_, word, source="regex", entity_group="PER", occurrence=0, **extra):
    """A raw_entities entry for ``word`` at its real offsets in ``text_``."""
    start = -1
    for _ in range(occurrence + 1):
        start = text_.index(word, start + 1)
    return {"entity_group": entity_group, "word": word, "start": start,
            "end": start + len(word), "score": None, "source": source, **extra}


def _store_extraction(db, case_id, person_names, raw_entities):
    """Overwrite the stored extraction's names and spans (provenance kept)."""
    entity = _entity(db, case_id)
    entity.person_names = person_names
    entity.raw_entities = raw_entities
    db.commit()


@pytest.fixture()
def case(client, make_case):
    """Transcript version 1, extracted through the API: two AI-backed names."""
    return _extracted_case(client, make_case)


@pytest.fixture()
def imported(client, case):
    assert _import(client, case.id).status_code == 200
    return case


def _first_person_id(client, case_id):
    return _people(client, case_id).json()["people"][0]["id"]


# --- extracted people --------------------------------------------------------------------------

def test_import_creates_one_extracted_person_per_name_from_the_current_version(client, db, case):
    v1 = str(_version_id(db, case.id, 1))

    response = _import(client, case.id)

    assert response.status_code == 200
    body = response.json()
    assert (body["already_imported"], body["created_count"], body["skipped_count"]) == (False, 2, 0)
    assert body["source_transcript_id"] == v1
    assert sorted(p["name"] for p in body["people"]) == sorted(NAMES)
    for person in body["people"]:
        assert person["origin"] == "EXTRACTED"
        assert person["extracted_from_transcript_id"] == v1
        assert person["roles"] == []  # never assigned automatically
        assert person["confirmed_against_transcript_id"] is None
        assert person["confirmed_at"] is None and person["confirmed_by_label"] is None
        assert person["confirmed_by_identity_assurance"] is None
        assert person["is_confirmation_current"] is False
        assert person["is_stale"] is False
    assert [row[3] for row in _stored(db, case.id)] == [UUID(v1), UUID(v1)]
    assert all(row[7] == [] for row in _stored(db, case.id))


def test_repeated_import_of_the_same_version_creates_nothing(client, db, imported):
    before = _stored(db, imported.id)

    response = _import(client, imported.id)

    assert response.status_code == 200
    body = response.json()
    assert (body["already_imported"], body["created_count"]) == (True, 0)
    assert sorted(p["id"] for p in body["people"]) == sorted(str(row[0]) for row in before)
    assert _stored(db, imported.id) == before


def test_the_stored_extraction_is_ai_backed_regex_output(db, case):
    """The fixture data is real extraction output: the names are regex PER spans."""
    entity = _entity(db, case.id)
    assert entity.person_names == NAMES
    assert [(r["word"], r["source"], r["entity_group"]) for r in entity.raw_entities
            if r["entity_group"] == "PER"] == [(n, "regex", "PER") for n in NAMES]


def test_promoted_model_names_are_imported_as_extracted(client, db, make_case, monkeypatch):
    """Model output through the real extraction route: only promoted PER spans back a name."""
    from services.extraction.ner import NER_MIN_CONFIDENCE, pretrained_ner

    statement = "Asha Verma met Dev Rao at the gate."

    def fake_pipeline(_text):
        return [
            {"entity_group": "PER", "word": "Asha Verma", "start": 0, "end": 10, "score": 0.98},
            {"entity_group": "PER", "word": "Dev Rao", "start": 15, "end": 22,
             "score": NER_MIN_CONFIDENCE - 0.2},  # recorded, not promoted
        ]

    monkeypatch.setattr(pretrained_ner, "ner_pipeline", fake_pipeline)
    modelled = _extracted_case(client, make_case, statement)
    entity = _entity(db, modelled.id)
    assert entity.person_names == ["Asha Verma"]
    assert {r["word"]: r["promoted"] for r in entity.raw_entities if r["source"] == "model"} == {
        "Asha Verma": True, "Dev Rao": False}

    body = _import(client, modelled.id).json()

    assert (body["created_count"], body["unverified_count"], body["skipped_count"]) == (1, 0, 0)
    assert [(p["name"], p["origin"]) for p in body["people"]] == [("Asha Verma", "EXTRACTED")]
    assert body["people"][0]["extracted_from_transcript_id"] == str(_version_id(db, modelled.id, 1))


def test_officer_edited_names_are_not_imported_as_extracted(client, db, case):
    """PUT /api/ner/entities changes person_names, never raw_entities."""
    response = client.put(f"/api/ner/entities/{case.id}",
                          json={"person_names": ["Asha Verma", "Ravi Kumaar", "Meera Iyer"]})
    assert response.status_code == 200
    assert response.json()["is_stale"] is False  # the edit keeps the extraction's provenance

    body = _import(client, case.id).json()

    # Only the unchanged AI name is EXTRACTED; the corrected spelling and the
    # added name are reported, and nothing is created for them.
    assert (body["created_count"], body["unverified_count"], body["skipped_count"]) == (1, 2, 0)
    assert [(p["name"], p["origin"]) for p in body["people"]] == [("Asha Verma", "EXTRACTED")]
    assert [row[1] for row in _stored(db, case.id)] == ["Asha Verma"]
    # The officer adds such a person explicitly
    assert _add(client, case.id, "Meera Iyer").json()["origin"] == "OFFICER_ADDED"


def test_entries_without_a_matching_span_are_unverified(client, db, case):
    """Exact text match only: no trimming, case folding or near matches."""
    _store_extraction(db, case.id, ["asha verma", "Asha", "Ravi Kumar", "Lakeview Market"],
                      _entity(db, case.id).raw_entities)

    body = _import(client, case.id).json()

    assert (body["created_count"], body["unverified_count"]) == (1, 3)
    assert [p["name"] for p in body["people"]] == ["Ravi Kumar"]


@pytest.mark.parametrize("span", [
    dict(source="model", promoted=False),                       # model output not promoted
    dict(source="model"),                                       # model output, no promotion recorded
    dict(source="model", promoted="true"),                      # not exactly True
    dict(source="model", promoted=True, entity_group="LOC"),    # promoted, but not a person
    dict(source="regex", entity_group="LOC"),                   # regex, but not a person
    dict(source="officer"),                                     # not an AI source
    dict(source=None),
    dict(start=1),                                              # offsets do not hold the word
    dict(start=None),
    dict(start=True, end=11),                                   # not integers
], ids=["model not promoted", "model without promotion", "promoted not True", "model LOC",
        "regex LOC", "officer source", "no source", "wrong offsets", "no offsets", "bool offsets"])
def test_unsupported_spans_do_not_back_a_name(client, db, case, span):
    good = _span(TRANSCRIPT, "Asha Verma")
    _store_extraction(db, case.id, ["Asha Verma"], [{**good, **span}])

    body = _import(client, case.id).json()

    assert (body["created_count"], body["unverified_count"]) == (0, 1)
    assert _stored(db, case.id) == []


def test_a_span_from_another_text_does_not_back_a_name(client, db, case):
    """Spans are checked against the source version's text, not just their word."""
    elsewhere = "Witness: Mr. Mohan Das."
    _store_extraction(db, case.id, ["Mohan Das"], [_span(elsewhere, "Mohan Das")])

    assert _import(client, case.id).json()["unverified_count"] == 1
    assert _stored(db, case.id) == []


@pytest.mark.parametrize("names, spans, created, unverified", [
    # one backed name: one entry, however many spans or entries
    (["Asha Verma", "Asha Verma"], [0], 1, 1),
    (["Asha Verma", "Asha Verma"], [0, 1], 1, 1),
    (["Asha Verma"], [0, 1], 1, 0),
    # distinct backed names each back one entry
    (["Asha Verma", "Ravi Kumar", "Asha Verma", "Ravi Kumar"], [0], 2, 2),
], ids=["duplicate entry, one span", "duplicate entry, two mentions", "two mentions, one entry",
        "two names duplicated"])
def test_matching_is_by_multiset_and_invents_no_match(client, db, make_case, names, spans,
                                                      created, unverified):
    """
    The extraction lists each name once, so a backed name backs one entry. A
    repeated entry is reported unverified, never imported twice and never
    merged away silently.
    """
    statement = "My name is Asha Verma. I saw Mr. Ravi Kumar. Later Mr. Asha Verma left."
    repeated = _extracted_case(client, make_case, statement)
    raw = [_span(statement, "Asha Verma", occurrence=i) for i in spans]
    raw.append(_span(statement, "Ravi Kumar"))
    _store_extraction(db, repeated.id, names, raw)

    body = _import(client, repeated.id).json()

    assert (body["created_count"], body["unverified_count"]) == (created, unverified)
    assert len(_stored(db, repeated.id)) == created
    assert len({p["id"] for p in body["people"]}) == created


def test_unusable_and_unverified_entries_are_counted_separately(client, db, case):
    raw = _entity(db, case.id).raw_entities
    _store_extraction(db, case.id, ["Asha Verma", "", "   ", 42, None, "x" * 256, "Bad\nName",
                                    "  Ravi Kumar  ", "Ravi Kumar"], raw)

    body = _import(client, case.id).json()

    # "  Ravi Kumar  " is usable but is not the extracted text: unverified
    assert (body["created_count"], body["skipped_count"], body["unverified_count"]) == (2, 6, 1)
    assert sorted(p["name"] for p in body["people"]) == ["Asha Verma", "Ravi Kumar"]


def test_counts_are_reported_again_on_a_repeated_import(client, db, case):
    client.put(f"/api/ner/entities/{case.id}", json={"person_names": ["Asha Verma", "Meera Iyer", ""]})
    first = _import(client, case.id).json()

    again = _import(client, case.id).json()

    assert (first["created_count"], first["unverified_count"], first["skipped_count"]) == (1, 1, 1)
    assert (again["already_imported"], again["created_count"]) == (True, 0)
    assert (again["unverified_count"], again["skipped_count"]) == (1, 1)
    assert again["people"] == first["people"]


def test_import_of_stale_entities_is_refused_and_creates_nothing(client, db, case):
    assert _correct(client, case.id, CORRECTED, 1).status_code == 200

    response = _import(client, case.id)

    assert response.status_code == 409
    assert "Re-extract" in response.json()["detail"]
    assert _stored(db, case.id) == []


def test_import_of_entities_with_unknown_provenance_is_refused(client, db, make_case):
    legacy = make_case(text=TRANSCRIPT, entities={"person_names": NAMES}, legacy_entities=True)

    assert _import(client, legacy.id).status_code == 409
    assert _stored(db, legacy.id) == []


def test_import_without_entities_is_refused(client, db, make_case):
    bare = make_case(text=TRANSCRIPT)

    assert _import(client, bare.id).status_code == 404
    assert _stored(db, bare.id) == []


@pytest.mark.parametrize("body", [
    {"names": ["Invented Person"]}, {"person_names": ["Invented Person"]}, {"text": "x"},
])
def test_import_accepts_no_client_names(client, db, case, body):
    response = _import(client, case.id, json=body)

    assert response.status_code == 422
    assert _stored(db, case.id) == []


def test_correction_keeps_old_people_which_become_stale_and_re_extraction_keeps_officer_people(
        client, db, imported):
    v1 = _version_id(db, imported.id, 1)
    officer = _add(client, imported.id, "Officer Entered Person").json()
    assert _assign(client, imported.id, officer["id"], "COMPLAINANT").status_code == 201
    extracted = [p for p in _people(client, imported.id).json()["people"] if p["origin"] == "EXTRACTED"]
    assert _assign(client, imported.id, extracted[0]["id"], "WITNESS").status_code == 201
    before = _stored(db, imported.id)

    assert _correct(client, imported.id, CORRECTED, 1).status_code == 200
    assert _stored(db, imported.id) == before  # nothing deleted or changed by the correction

    assert client.post(f"/api/ner/extract/{imported.id}").status_code == 200
    assert _entity(db, imported.id).person_names == ["Asha Verma", "Ravi Kumar", "Mohan Das"]
    reimport = _import(client, imported.id)
    v2 = _version_id(db, imported.id, 2)

    assert reimport.status_code == 200
    assert reimport.json()["already_imported"] is False
    assert reimport.json()["source_transcript_id"] == str(v2)
    assert reimport.json()["created_count"] == 3
    after = _stored(db, imported.id)
    assert len(before) == 3  # two version 1 people and one officer-added person
    assert after[:len(before)] == before  # every earlier person and role is unchanged
    created = after[len(before):]
    assert created, "the version 2 import created no people"
    assert [row[1] for row in created] == ["Asha Verma", "Ravi Kumar", "Mohan Das"]
    assert all(row[2] == "EXTRACTED" and row[3] == v2 for row in created)
    assert all(row[4:] == (None, None, None, []) for row in created)

    people = {p["id"]: p for p in _people(client, imported.id).json()["people"]}
    for row in before:
        person = people[str(row[0])]
        if person["origin"] == "EXTRACTED":
            assert person["extracted_from_transcript_id"] == str(v1)
            assert person["is_stale"] is True
        else:
            assert person["is_stale"] is False
            assert person["roles"] == ["COMPLAINANT"]
    assert people[extracted[0]["id"]]["roles"] == ["WITNESS"]


# --- officer-added people ------------------------------------------------------------------------

def test_officer_added_person_is_created_with_server_set_origin(client, db, case):
    response = _add(client, case.id, "  Meera Iyer  ")

    assert response.status_code == 201
    person = response.json()
    assert person["name"] == "Meera Iyer"
    assert person["origin"] == "OFFICER_ADDED"
    assert person["extracted_from_transcript_id"] is None
    assert person["roles"] == []
    assert person["confirmed_against_transcript_id"] is None and person["confirmed_at"] is None
    assert person["is_confirmation_current"] is False
    assert person["is_stale"] is False
    assert person["case_id"] == str(case.id)
    assert len(_stored(db, case.id)) == 1


@pytest.mark.parametrize("extra", [
    {"origin": "EXTRACTED"},
    {"origin": "OFFICER_ADDED"},
    {"extracted_from_transcript_id": str(uuid4())},
    {"confirmed_against_transcript_id": str(uuid4())},
    {"confirmed_at": "2026-01-01T00:00:00"},
    {"confirmed_by_label": "Desk 4"},
    {"identity_assurance": "AUTHENTICATED"},
    {"roles": ["COMPLAINANT"]},
    {"is_stale": False},
], ids=lambda extra: next(iter(extra)))
def test_client_cannot_supply_origin_provenance_confirmation_or_roles(client, db, case, extra):
    response = _add(client, case.id, "Meera Iyer", **extra)

    assert response.status_code == 422
    assert _stored(db, case.id) == []


@pytest.mark.parametrize("name", ["", "   ", None, 123, "x" * 256, "Line\nBreak", "Tab\tName"])
def test_invalid_names_are_refused(client, db, case, name):
    response = client.post(f"/api/people/{case.id}", json={"name": name})

    assert response.status_code == 422
    assert _stored(db, case.id) == []


def test_name_of_the_maximum_length_is_accepted(client, case):
    assert _add(client, case.id, "x" * 255).status_code == 201


def test_unknown_or_invalid_case_and_person_are_refused(client, case):
    assert _people(client, uuid4()).status_code == 404
    assert _people(client, "not-a-uuid").status_code == 400
    assert _add(client, uuid4()).status_code == 404
    assert client.get(_person_url(case.id, uuid4())).status_code == 404
    assert client.get(_person_url(case.id, "not-a-uuid")).status_code == 400


def test_officer_added_name_can_be_changed_and_its_confirmation_is_cleared(client, db, case):
    person = _add(client, case.id, "Meera Iyer").json()
    _assign(client, case.id, person["id"], "VICTIM")
    assert _confirm(client, case.id, person["id"]).json()["is_confirmation_current"] is True

    response = client.put(_person_url(case.id, person["id"]), json={"name": " Meera R. Iyer "})

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Meera R. Iyer"
    assert body["roles"] == ["VICTIM"]
    assert body["confirmed_against_transcript_id"] is None and body["confirmed_at"] is None
    assert body["is_confirmation_current"] is False


def test_the_same_name_changes_nothing(client, db, case):
    person = _add(client, case.id, "Meera Iyer").json()
    _confirm(client, case.id, person["id"], confirmed_by_label="Desk 4")
    before = _stored(db, case.id)

    response = client.put(_person_url(case.id, person["id"]), json={"name": "Meera Iyer"})

    assert response.status_code == 200
    assert _stored(db, case.id) == before


def test_an_extracted_name_cannot_be_changed(client, db, imported):
    person_id = _first_person_id(client, imported.id)
    before = _stored(db, imported.id)

    response = client.put(_person_url(imported.id, person_id), json={"name": "Someone Else"})

    assert response.status_code == 409
    assert _stored(db, imported.id) == before


@pytest.mark.parametrize("extra", [
    {"origin": "EXTRACTED"}, {"extracted_from_transcript_id": str(uuid4())},
    {"confirmed_against_transcript_id": str(uuid4())}, {"case_id": str(uuid4())},
])
def test_provenance_cannot_be_changed_through_the_update(client, db, case, extra):
    person = _add(client, case.id, "Meera Iyer").json()
    before = _stored(db, case.id)

    response = client.put(_person_url(case.id, person["id"]), json={"name": "Meera Iyer", **extra})

    assert response.status_code == 422
    assert _stored(db, case.id) == before


def test_the_orm_guard_refuses_provenance_changes(db, imported):
    person = db.query(CasePerson).filter(CasePerson.case_id == imported.id).first()

    for change in ({"origin": "OFFICER_ADDED"}, {"extracted_from_transcript_id": None},
                   {"name": "Changed Name"}):
        for attribute, value in change.items():
            setattr(person, attribute, value)
        with pytest.raises(ImmutablePersonProvenanceError):
            db.flush()
        db.rollback()


def test_deleting_a_person_removes_its_roles_and_nothing_else(client, db, imported):
    people = _people(client, imported.id).json()["people"]
    doomed, kept = people[0]["id"], people[1]["id"]
    for role in ("VICTIM", "WITNESS"):
        _assign(client, imported.id, doomed, role)
    _assign(client, imported.id, kept, "ACCUSED")
    roles_before = _role_rows(db)

    response = client.delete(_person_url(imported.id, doomed))

    assert response.status_code == 200
    assert [str(row[0]) for row in _stored(db, imported.id)] == [kept]
    assert _role_rows(db) == roles_before - 2
    assert db.query(Transcript).filter(Transcript.case_id == imported.id).count() == 1
    assert client.get(_person_url(imported.id, doomed)).status_code == 404


# --- roles -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("role", ROLES)
def test_each_allowed_role_can_be_assigned(client, db, imported, role):
    person_id = _first_person_id(client, imported.id)

    response = _assign(client, imported.id, person_id, role)

    assert response.status_code == 201
    assert response.json()["roles"] == [role]


def test_a_person_can_hold_several_roles_listed_in_a_fixed_order(client, imported):
    person_id = _first_person_id(client, imported.id)
    for role in ("WITNESS", "VICTIM", "COMPLAINANT"):
        assert _assign(client, imported.id, person_id, role).status_code == 201

    assert client.get(_person_url(imported.id, person_id)).json()["roles"] == [
        "COMPLAINANT", "VICTIM", "WITNESS"]


def test_a_duplicate_role_is_refused_and_not_stored_twice(client, db, imported):
    person_id = _first_person_id(client, imported.id)
    _assign(client, imported.id, person_id, "WITNESS")
    rows = _role_rows(db)

    response = _assign(client, imported.id, person_id, "WITNESS")

    assert response.status_code == 409
    assert _role_rows(db) == rows


@pytest.mark.parametrize("role", ["witness", "INFORMANT", "", None])
def test_an_invalid_role_is_refused(client, db, imported, role):
    person_id = _first_person_id(client, imported.id)
    rows = _role_rows(db)

    assert _assign(client, imported.id, person_id, role).status_code == 422
    assert client.delete(f"{_person_url(imported.id, person_id)}/roles/INFORMANT").status_code == 422
    assert _role_rows(db) == rows


def test_a_role_can_be_removed(client, db, imported):
    person_id = _first_person_id(client, imported.id)
    _assign(client, imported.id, person_id, "WITNESS")
    _assign(client, imported.id, person_id, "VICTIM")

    response = client.delete(f"{_person_url(imported.id, person_id)}/roles/WITNESS")

    assert response.status_code == 200
    assert response.json()["roles"] == ["VICTIM"]
    assert client.delete(f"{_person_url(imported.id, person_id)}/roles/WITNESS").status_code == 404


def test_a_person_of_another_case_cannot_be_reached(client, db, imported, make_case):
    other = make_case(text=TRANSCRIPT, entities={"person_names": NAMES})
    person_id = _first_person_id(client, imported.id)
    before = _stored(db, imported.id)

    for response in (
        client.get(_person_url(other.id, person_id)),
        client.put(_person_url(other.id, person_id), json={"name": "Moved"}),
        client.delete(_person_url(other.id, person_id)),
        _assign(client, other.id, person_id, "WITNESS"),
        client.delete(f"{_person_url(other.id, person_id)}/roles/WITNESS"),
        _confirm(client, other.id, person_id),
    ):
        assert response.status_code == 404
    assert _stored(db, imported.id) == before


# --- confirmation ----------------------------------------------------------------------------------

def test_confirmation_is_against_the_current_version_with_server_time(client, db, imported):
    person_id = _first_person_id(client, imported.id)
    start = datetime.now(timezone.utc).replace(tzinfo=None)

    response = _confirm(client, imported.id, person_id, confirmed_by_label="  Desk 4  ")

    end = datetime.now(timezone.utc).replace(tzinfo=None)
    assert response.status_code == 200
    body = response.json()
    assert body["confirmed_against_transcript_id"] == str(_version_id(db, imported.id, 1))
    assert body["confirmed_by_label"] == "Desk 4"
    assert body["confirmed_by_identity_assurance"] == "UNAUTHENTICATED"
    assert body["is_confirmation_current"] is True
    assert body["roles"] == []  # confirmation assigns no role
    # API contract: an instant is ISO 8601 UTC with a "Z" suffix
    assert body["confirmed_at"].endswith("Z")
    confirmed_at = datetime.fromisoformat(body["confirmed_at"].replace("Z", "+00:00"))
    assert confirmed_at.utcoffset() == timedelta(0)
    start_utc, end_utc = start.replace(tzinfo=timezone.utc), end.replace(tzinfo=timezone.utc)
    assert start_utc - timedelta(seconds=1) <= confirmed_at <= end_utc + timedelta(seconds=1)


def test_confirmation_without_a_label_records_none(client, imported):
    person_id = _first_person_id(client, imported.id)

    for response in (_confirm(client, imported.id, person_id),
                     _confirm(client, imported.id, person_id, confirmed_by_label="   ")):
        assert response.status_code == 200
        assert response.json()["confirmed_by_label"] is None
        assert response.json()["confirmed_by_identity_assurance"] == "UNAUTHENTICATED"


@pytest.mark.parametrize("field", [
    "confirmed_against_transcript_id", "transcript_id", "base_version", "confirmed_at",
    "identity_assurance", "confirmed_by_identity_assurance",
])
def test_client_cannot_choose_the_version_time_or_identity(client, db, imported, field):
    person_id = _first_person_id(client, imported.id)
    before = _stored(db, imported.id)

    response = _confirm(client, imported.id, person_id, **{field: "anything"})

    assert response.status_code == 422
    assert _stored(db, imported.id) == before


def test_confirmation_without_a_transcript_is_refused(client, db):
    case = Case(language=LanguageEnum.ENGLISH)
    db.add(case)
    db.commit()
    person = _add(client, case.id, "Meera Iyer").json()

    response = _confirm(client, case.id, person["id"])

    assert response.status_code == 404
    assert _stored(db, case.id)[0][4:7] == (None, None, None)


def test_a_correction_makes_the_confirmation_stale_and_reconfirmation_makes_it_current(
        client, db, imported):
    person_id = _first_person_id(client, imported.id)
    _assign(client, imported.id, person_id, "WITNESS")
    first = _confirm(client, imported.id, person_id, confirmed_by_label="Desk 4").json()

    assert _correct(client, imported.id, CORRECTED, 1).status_code == 200

    stale = client.get(_person_url(imported.id, person_id)).json()
    assert stale["is_confirmation_current"] is False
    # The earlier confirmation is kept as it was
    for key in ("confirmed_against_transcript_id", "confirmed_at", "confirmed_by_label"):
        assert stale[key] == first[key]
    assert stale["roles"] == ["WITNESS"]  # roles are independent of confirmation

    again = _confirm(client, imported.id, person_id, confirmed_by_label="Desk 5").json()
    assert again["confirmed_against_transcript_id"] == str(_version_id(db, imported.id, 2))
    assert again["is_confirmation_current"] is True
    assert again["is_stale"] is True  # still extracted from version 1
    assert again["roles"] == ["WITNESS"]


# --- responses ---------------------------------------------------------------------------------------

def test_list_reports_the_current_version_and_every_person(client, db, imported):
    _add(client, imported.id, "Meera Iyer")

    body = _people(client, imported.id).json()

    assert body["case_id"] == str(imported.id)
    assert body["current_transcript_id"] == str(_version_id(db, imported.id, 1))
    assert [p["origin"] for p in body["people"]] == ["EXTRACTED", "EXTRACTED", "OFFICER_ADDED"]
    expected_keys = {
        "id", "case_id", "name", "origin", "extracted_from_transcript_id", "roles",
        "confirmed_against_transcript_id", "confirmed_at", "confirmed_by_label",
        "confirmed_by_identity_assurance", "is_confirmation_current", "is_stale",
        "created_at", "updated_at",
    }
    assert all(set(p) == expected_keys for p in body["people"])


def test_officer_added_people_are_never_reported_stale(client, db, imported):
    person = _add(client, imported.id, "Meera Iyer").json()
    assert _correct(client, imported.id, CORRECTED, 1).status_code == 200

    assert client.get(_person_url(imported.id, person["id"])).json()["is_stale"] is False


def test_responses_contain_no_transcript_text(client, imported):
    person_id = _first_person_id(client, imported.id)
    _confirm(client, imported.id, person_id)

    for response in (_people(client, imported.id), client.get(_person_url(imported.id, person_id)),
                     _import(client, imported.id), _confirm(client, imported.id, person_id)):
        assert response.status_code == 200
        for fragment in ("My name is", "Lakeview Market"):
            assert fragment not in response.text


def test_listing_people_uses_a_fixed_number_of_queries(client, db, make_case):
    from database import engine

    def count_queries(case_id):
        statements = []

        def record(*_args):
            statements.append(True)

        # Any pending once-a-minute session refresh (core/auth.py) happens
        # here, not inside the measured request.
        assert client.get("/api/auth/me").status_code == 200
        event.listen(engine, "before_cursor_execute", record)
        try:
            assert _people(client, case_id).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", record)
        return len(statements)

    small = _extracted_case(client, make_case, "Mr. Person Ax.")
    large = _extracted_case(client, make_case, " ".join(f"Mr. Person {c}x." for c in "ABCDEFGHIJKL"))
    for case_ in (small, large):
        _import(client, case_.id)
        for person in _people(client, case_.id).json()["people"]:
            _assign(client, case_.id, person["id"], "WITNESS")

    assert [len(_people(client, c.id).json()["people"]) for c in (small, large)] == [1, 12]
    # One of them is the session lookup of the signed-in officer (core/auth.py),
    # one the case-officer check (services/case_access.py)
    assert count_queries(large.id) == count_queries(small.id) <= 6


# --- case deletion -------------------------------------------------------------------------------------

def test_deleting_a_case_deletes_its_people_and_roles_only(client, db, imported, make_case):
    other = _extracted_case(client, make_case)
    _import(client, other.id)
    other_before = _stored(db, other.id)
    assert len(other_before) == 2
    person_id = _first_person_id(client, imported.id)
    _assign(client, imported.id, person_id, "VICTIM")
    _confirm(client, imported.id, person_id)
    assert _correct(client, imported.id, CORRECTED, 1).status_code == 200
    _confirm(client, imported.id, person_id)

    response = client.delete(f"/api/review/case/{imported.id}")

    assert response.status_code == 200
    assert _stored(db, imported.id) == []
    assert db.execute(text("SELECT COUNT(*) FROM case_person_roles WHERE person_id = :p"),
                      {"p": UUID(person_id).hex}).scalar() == 0
    assert _stored(db, other.id) == other_before
    assert db.execute(text("PRAGMA foreign_key_check")).fetchall() == []


# --- approval lock -------------------------------------------------------------------------------------

def test_approved_case_people_cannot_be_changed(client, db, imported):
    """Rule 1: an approved case is final. Every people change is refused; reads are not."""
    person_id = _first_person_id(client, imported.id)
    officer = _add(client, imported.id, "Meera Iyer").json()
    _assign(client, imported.id, person_id, "WITNESS")
    assert client.post(f"/api/fir/generate/{imported.id}").status_code == 200
    assert client.put(f"/api/review/status/{imported.id}",
                      json={"status": "REVIEWED", "officer_name": "Officer Synthetic"}).status_code == 200
    legacy_approve(imported.id)  # an approved case (the draft route no longer approves)
    before = _stored(db, imported.id)

    for response in (
        _add(client, imported.id, "Another Person"),
        _import(client, imported.id),
        client.put(_person_url(imported.id, officer["id"]), json={"name": "Renamed"}),
        client.delete(_person_url(imported.id, person_id)),
        _assign(client, imported.id, person_id, "VICTIM"),
        client.delete(f"{_person_url(imported.id, person_id)}/roles/WITNESS"),
        _confirm(client, imported.id, person_id),
    ):
        assert response.status_code == 400
        assert response.json() == APPROVED_DETAIL
    assert _stored(db, imported.id) == before
    assert _people(client, imported.id).status_code == 200
    assert client.get(_person_url(imported.id, person_id)).status_code == 200


# --- concurrency (separate sessions on the file-backed test database) ----------------------------

def _writes(model, predicate=lambda obj: True):
    def condition(session):
        return any(isinstance(obj, model) and predicate(obj)
                   for obj in list(session.new) + list(session.dirty))
    return condition


def test_correction_committed_during_a_confirmation_is_not_confirmed_against(client, db, imported):
    """
    The confirmation reads the current version (1); a correction commits
    version 2 just before the confirmation's write transaction begins. The
    check inside that transaction refuses it: nothing is stored, so no
    confirmation can claim to be current against an old version.
    """
    person_id = _first_person_id(client, imported.id)
    before = _stored(db, imported.id)

    with _BeforeFlush(_writes(CasePerson, lambda p: p.confirmed_at is not None),
                      lambda: _correct_in_another_session(imported.id, CORRECTED, 1)) as hook:
        response = _confirm(client, imported.id, person_id, confirmed_by_label="Desk 4")

    assert hook.fired == 1
    assert response.status_code == 409
    assert _stored(db, imported.id) == before
    assert _version_id(db, imported.id, 2) is not None
    assert client.get(_person_url(imported.id, person_id)).json()["is_confirmation_current"] is False


def test_correction_committed_during_an_import_stores_no_people(client, db, case):
    with _BeforeFlush(_writes(CasePerson),
                      lambda: _correct_in_another_session(case.id, CORRECTED, 1)) as hook:
        response = _import(client, case.id)

    assert hook.fired == 1
    assert response.status_code == 409
    assert _stored(db, case.id) == []


def test_a_concurrent_import_of_the_same_version_wins_and_nothing_is_duplicated(client, db, case):
    """Another import of version 1 commits first; this one stores nothing."""
    v1 = _version_id(db, case.id, 1)
    winner_id = uuid4()

    def other_import():
        _run_in_another_session(lambda s: s.add(CasePerson(
            id=winner_id, case_id=case.id, name="Asha Verma", origin="EXTRACTED",
            extracted_from_transcript_id=v1)))

    with _BeforeFlush(_writes(CasePerson), other_import) as hook:
        response = _import(client, case.id)

    assert hook.fired == 1
    assert response.status_code == 200
    assert response.json()["already_imported"] is True
    assert [row[0] for row in _stored(db, case.id)] == [winner_id]


def test_a_concurrent_duplicate_role_is_refused_and_stored_once(client, db, imported):
    person_id = UUID(_first_person_id(client, imported.id))

    def other_assignment():
        _run_in_another_session(lambda s: s.add(CasePersonRole(person_id=person_id, role="WITNESS")))

    with _BeforeFlush(_writes(CasePersonRole), other_assignment) as hook:
        response = _assign(client, imported.id, person_id, "WITNESS")

    assert hook.fired == 1
    assert response.status_code == 409
    db.expire_all()
    assert db.query(CasePersonRole).filter(CasePersonRole.person_id == person_id).count() == 1


def test_approval_committed_during_a_people_change_is_respected(client, db, imported):
    """
    The route's approval check passes; the case is approved in another
    session just before the write transaction begins. The check inside that
    transaction refuses the change: an approved case stays final.
    """
    person_id = _first_person_id(client, imported.id)
    before = _stored(db, imported.id)

    def approve_elsewhere():
        def approve(session):
            # SQL: the models refuse an approval without a snapshot
            session.execute(text("UPDATE cases SET status = 'APPROVED' WHERE id = :id"),
                            {"id": imported.id.hex})
        _run_in_another_session(approve)

    with _BeforeFlush(_writes(CasePersonRole), approve_elsewhere) as hook:
        response = _assign(client, imported.id, person_id, "WITNESS")

    assert hook.fired == 1
    assert response.status_code == 400
    assert response.json() == APPROVED_DETAIL
    assert _stored(db, imported.id) == before


def test_role_assignment_racing_the_person_s_deletion_answers_404(client, db, imported):
    """
    The role request finds the person; another session deletes the person
    just before the role is written. The insert fails on the foreign key,
    and the conflict is explained without reading the expired ORM object:
    404, no role stored, no internal detail disclosed.
    """
    person_id = UUID(_first_person_id(client, imported.id))

    def delete_elsewhere():
        _run_in_another_session(
            lambda s: s.delete(s.query(CasePerson).filter(CasePerson.id == person_id).one()))

    with _BeforeFlush(_writes(CasePersonRole), delete_elsewhere) as hook:
        response = _assign(client, imported.id, person_id, "WITNESS")

    assert hook.fired == 1
    assert response.status_code == 404
    assert response.json() == {"detail": "Person not found for this case"}
    db.expire_all()
    assert db.query(CasePerson).filter(CasePerson.id == person_id).first() is None
    assert db.query(CasePersonRole).filter(CasePersonRole.person_id == person_id).count() == 0
