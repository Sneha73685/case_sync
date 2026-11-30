"""
Entity extraction provenance (Phase 2.3, step 1).

- Extraction reads only the current stored transcript; text supplied by the
  client is refused (422) and nothing runs or changes.
- A stored extraction records the exact transcript version it read
  (source_transcript_id) and when it finished (extracted_at), in the same
  transaction as the entity values.
- A correction made while an extraction runs makes that result stale: it
  is discarded (409) and never overwrites anything.
- A concurrent first extraction that loses the UNIQUE(case_id) race is a
  409, not a 500; other database failures stay generic 500s.
- Entity responses expose source_transcript_id, source_version_number,
  extracted_at and is_stale, computed from stored data only.

Synthetic data only, on the isolated test database.
"""

import threading
from datetime import datetime, timezone
from uuid import UUID

import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError, OperationalError

from models.models import Entity, Transcript

ORIGINAL = "My name is Asha Verma. My bag was taken in Delhi."
CORRECTED = "My name is Rohan Mehta. My phone was taken in Pune."
PROVENANCE_FIELDS = {"source_transcript_id", "source_version_number", "extracted_at", "is_stale"}
ENTITY_FIELDS = {
    "id", "case_id", "person_names", "locations", "dates", "incident", "raw_entities",
    "created_at", "updated_at",
} | PROVENANCE_FIELDS


# --- helpers --------------------------------------------------------------------

def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _extract(client, case_id, **kwargs):
    return client.post(f"/api/ner/extract/{case_id}", **kwargs)


def _correct(client, case_id, text, base_version):
    return client.put(f"/api/upload/transcript/{case_id}",
                      data={"text": text, "base_version": base_version,
                            "reason": "Synthetic correction reason"})


def _version_id(db, case_id, number):
    db.expire_all()
    return db.query(Transcript.id).filter(
        Transcript.case_id == UUID(str(case_id)), Transcript.version_number == number).scalar()


def _entity_rows(db, case_id):
    """Every stored entity row of the case, as plain tuples."""
    db.expire_all()
    rows = db.query(Entity).filter(Entity.case_id == UUID(str(case_id))).all()
    return [
        (str(r.id), r.person_names, r.locations, r.dates, r.incident, r.raw_entities,
         r.source_transcript_id, r.extracted_at, r.created_at, r.updated_at)
        for r in rows
    ]


def _correct_in_another_session(case_id, text, base_version):
    """A correction committed by another request (its own session)."""
    from database import SessionLocal
    from services.transcript_versions import create_correction

    other = SessionLocal()
    try:
        outcome = create_correction(other, case_id, text, base_version)
        assert outcome.status == "created"
    finally:
        other.close()


@pytest.fixture()
def case(make_case):
    return make_case(text=ORIGINAL)


@pytest.fixture()
def counting_extractor(monkeypatch):
    """Wraps the NER service and counts how often it is run."""
    from services.extraction import extraction_service

    real = extraction_service.extract_entities
    calls = []

    async def counted(*args, **kwargs):
        calls.append(kwargs.get("text"))
        return await real(*args, **kwargs)

    monkeypatch.setattr(extraction_service, "extract_entities", counted)
    return calls


@pytest.fixture()
def once_before_flush():
    """
    Run a function once, at the start of the next flush of an application
    session (the extraction's store step), before any SQL of that flush.
    """
    from database import SessionLocal

    registered = []

    def install(action):
        fired = []

        def hook(session, _context, _instances):
            if not fired:
                fired.append(True)
                action()

        event.listen(SessionLocal, "before_flush", hook)
        registered.append(hook)
        return fired

    yield install
    for hook in registered:
        event.remove(SessionLocal, "before_flush", hook)


# --- input validation -------------------------------------------------------------

@pytest.mark.parametrize("text", ["Other text supplied by the client.", "", "   "])
def test_client_supplied_text_is_refused_and_nothing_runs(client, db, case, counting_extractor, text):
    response = _extract(client, case.id, json={"text": text})

    assert response.status_code == 422
    assert "current stored transcript" in response.json()["detail"]
    assert counting_extractor == []
    assert _entity_rows(db, case.id) == []


def test_client_supplied_text_leaves_existing_entities_unchanged(client, db, case, counting_extractor):
    assert _extract(client, case.id).status_code == 200
    before = _entity_rows(db, case.id)
    counting_extractor.clear()

    response = _extract(client, case.id, json={"text": "My name is Somebody Else."})

    assert response.status_code == 422
    assert counting_extractor == []
    assert _entity_rows(db, case.id) == before


@pytest.mark.parametrize("case_id, status", [("not-a-uuid", 400),
                                             ("00000000-0000-4000-8000-000000000000", 404)],
                         ids=["malformed case ID", "unknown case"])
def test_client_supplied_text_is_refused_whatever_the_case_id(client, counting_extractor, case_id, status):
    """The case-officer check (services/case_access.py) answers first; nothing runs."""
    response = _extract(client, case_id, json={"text": "Other text."})

    assert response.status_code == status
    assert counting_extractor == []


def test_refused_text_is_not_echoed_in_the_response(client, case):
    response = _extract(client, case.id, json={"text": "Zubeida Marfatia private words"})

    assert response.status_code == 422
    assert "Zubeida" not in response.text


@pytest.mark.parametrize("kwargs", [{}, {"json": {}}, {"json": {"text": None}}],
                         ids=["no body", "empty body", "null text"])
def test_omitted_or_null_text_uses_the_current_stored_transcript(client, case, counting_extractor, kwargs):
    assert _correct(client, case.id, CORRECTED, 1).status_code == 200

    response = _extract(client, case.id, **kwargs)

    assert response.status_code == 200
    assert counting_extractor == [CORRECTED]
    assert response.json()["entities"]["person_names"] == ["Rohan Mehta"]


# --- provenance -------------------------------------------------------------------

def test_extraction_stores_the_exact_source_version(client, db, case):
    response = _extract(client, case.id)

    assert response.status_code == 200
    [row] = _entity_rows(db, case.id)
    assert row[6] == _version_id(db, case.id, 1)


def test_extraction_after_a_correction_stores_the_corrected_version(client, db, case):
    _correct(client, case.id, CORRECTED, 1)

    body = _extract(client, case.id).json()["entities"]

    v2 = _version_id(db, case.id, 2)
    assert _entity_rows(db, case.id)[0][6] == v2
    assert body["source_transcript_id"] == str(v2)
    assert body["source_version_number"] == 2
    assert body["is_stale"] is False


def test_extracted_at_is_set_by_the_server_in_utc(client, db, case):
    before = _utcnow()
    # A client value is not a field of the request and is never used
    response = _extract(client, case.id, json={"extracted_at": "2001-01-01T00:00:00"})
    after = _utcnow()

    assert response.status_code == 200
    stored = _entity_rows(db, case.id)[0][7]
    assert stored is not None and before <= stored <= after
    # Stored naive UTC; returned as the same instant in ISO 8601 UTC with "Z"
    returned = response.json()["entities"]["extracted_at"]
    assert returned.endswith("Z")
    assert datetime.fromisoformat(returned.replace("Z", "+00:00")) == stored.replace(tzinfo=timezone.utc)


def test_re_extraction_updates_the_provenance_of_the_single_row(client, db, case):
    _extract(client, case.id)
    [first] = _entity_rows(db, case.id)
    _correct(client, case.id, CORRECTED, 1)

    assert _extract(client, case.id).status_code == 200

    [second] = _entity_rows(db, case.id)
    assert second[0] == first[0]
    assert second[6] == _version_id(db, case.id, 2)
    assert second[7] >= first[7]


def test_extraction_response_exposes_current_provenance(client, db, case):
    response = _extract(client, case.id)
    body = response.json()["entities"]

    assert set(body) == ENTITY_FIELDS
    assert body["source_transcript_id"] == str(_version_id(db, case.id, 1))
    assert body["source_version_number"] == 1
    assert body["extracted_at"] is not None
    assert body["is_stale"] is False


def test_every_entity_response_carries_the_same_provenance(client, db, case):
    extracted = _extract(client, case.id).json()["entities"]
    read = client.get(f"/api/ner/entities/{case.id}").json()
    detail = client.get(f"/api/review/case/{case.id}").json()["entities"]
    edited = client.put(f"/api/ner/entities/{case.id}", json={"locations": ["Lakeview Market"]}).json()

    for body in (read, detail, edited):
        assert {k: body[k] for k in PROVENANCE_FIELDS} == {k: extracted[k] for k in PROVENANCE_FIELDS}


def test_officer_edit_does_not_change_the_stored_provenance(client, db, case):
    _extract(client, case.id)
    [before] = _entity_rows(db, case.id)

    client.put(f"/api/ner/entities/{case.id}", json={"person_names": ["Asha V."]})

    [after] = _entity_rows(db, case.id)
    assert after[1] == ["Asha V."]
    assert (after[6], after[7]) == (before[6], before[7])


def test_unknown_provenance_is_reported_as_stale(client, make_case):
    legacy = make_case(text=ORIGINAL, entities={"person_names": ["Asha Verma"]}, legacy_entities=True)

    for body in (client.get(f"/api/ner/entities/{legacy.id}").json(),
                 client.get(f"/api/review/case/{legacy.id}").json()["entities"]):
        assert body["source_transcript_id"] is None
        assert body["source_version_number"] is None
        assert body["extracted_at"] is None
        assert body["is_stale"] is True


def test_provenance_from_an_older_version_is_reported_as_stale(client, db, case):
    _extract(client, case.id)
    v1 = _version_id(db, case.id, 1)
    _correct(client, case.id, CORRECTED, 1)

    for body in (client.get(f"/api/ner/entities/{case.id}").json(),
                 client.get(f"/api/review/case/{case.id}").json()["entities"]):
        assert body["source_transcript_id"] == str(v1)
        assert body["source_version_number"] == 1
        assert body["is_stale"] is True


def test_staleness_is_not_inferred_from_entity_values(client, db, case):
    """Values that happen to match the current text do not make it current."""
    _extract(client, case.id)
    _correct(client, case.id, ORIGINAL + " ", 1)
    client.put(f"/api/ner/entities/{case.id}", json={"incident": ORIGINAL + " "})

    assert client.get(f"/api/ner/entities/{case.id}").json()["is_stale"] is True


# --- extraction versus correction -------------------------------------------------

def _extractor_that_is_overtaken(monkeypatch, case_id, during):
    """An extraction during which ``during()`` happens (another request's work)."""
    from services.extraction import extraction_service

    real = extraction_service.extract_entities

    async def overtaken(*args, **kwargs):
        result = await real(*args, **kwargs)
        during()
        return result

    monkeypatch.setattr(extraction_service, "extract_entities", overtaken)


def test_correction_during_a_first_extraction_discards_the_result(client, db, case, monkeypatch):
    _extractor_that_is_overtaken(
        monkeypatch, case.id, lambda: _correct_in_another_session(case.id, CORRECTED, 1))

    response = _extract(client, case.id)

    assert response.status_code == 409
    assert "changed while the extraction was running" in response.json()["detail"]
    assert ORIGINAL not in response.text
    assert _entity_rows(db, case.id) == []


def test_correction_during_a_re_extraction_leaves_the_stored_entities_unchanged(client, db, case, monkeypatch):
    _correct(client, case.id, CORRECTED, 1)
    assert _extract(client, case.id).status_code == 200
    before = _entity_rows(db, case.id)

    _extractor_that_is_overtaken(
        monkeypatch, case.id, lambda: _correct_in_another_session(case.id, "Third wording.", 2))

    assert _extract(client, case.id).status_code == 409
    assert _entity_rows(db, case.id) == before


def test_a_stale_extraction_never_overwrites_one_from_a_newer_version(client, db, case, monkeypatch):
    """
    This request reads version 1. Meanwhile version 2 is stored and another
    extraction stores its result from version 2. The slow result is discarded.
    """
    from database import SessionLocal

    def newer_correction_and_extraction():
        _correct_in_another_session(case.id, CORRECTED, 1)
        other = SessionLocal()
        try:
            v2 = other.query(Transcript.id).filter(
                Transcript.case_id == case.id, Transcript.version_number == 2).scalar()
            other.add(Entity(case_id=case.id, person_names=["Rohan Mehta"], locations=["Pune"],
                             dates=[], incident=CORRECTED, raw_entities=[],
                             source_transcript_id=v2, extracted_at=_utcnow()))
            other.commit()
        finally:
            other.close()

    _extractor_that_is_overtaken(monkeypatch, case.id, newer_correction_and_extraction)

    assert _extract(client, case.id).status_code == 409
    [row] = _entity_rows(db, case.id)
    assert row[1] == ["Rohan Mehta"] and row[4] == CORRECTED
    assert row[6] == _version_id(db, case.id, 2)
    assert client.get(f"/api/ner/entities/{case.id}").json()["is_stale"] is False


# --- simultaneous first extractions ------------------------------------------------

def test_losing_a_first_extraction_race_is_a_409_and_keeps_the_winner(
        client, db, case, once_before_flush):
    """
    Both requests found no entity row. The other one commits its row first;
    this one's INSERT then violates UNIQUE(case_id).
    """
    from database import SessionLocal

    def other_request_stores_first():
        other = SessionLocal()
        try:
            other.add(Entity(case_id=case.id, person_names=["Winner"], locations=[], dates=[],
                             incident="", raw_entities=[]))
            other.commit()
        finally:
            other.close()

    fired = once_before_flush(other_request_stores_first)

    response = _extract(client, case.id)

    assert fired == [True]
    assert response.status_code == 409
    assert "Another extraction for this case" in response.json()["detail"]
    [row] = _entity_rows(db, case.id)
    assert row[1] == ["Winner"]


def _extraction_result(name):
    return {"person_names": [name], "locations": [], "dates": [], "incident": f"{name} statement.",
            "raw_entities": []}


def test_two_connection_first_extractions_store_one_row_and_refuse_the_other(db, case):
    """
    Two first extractions of one case, each in its own thread, session and
    SQLite connection, run through the real persistence step
    (routes.ner._store_extraction). Requests to the app cannot be made
    concurrent in-process: their store step has no await, so one event loop
    runs them one after the other.

    Sequence, enforced with events:
    1. A looks up the entity row (none), inserts and flushes: A now holds
       the write transaction, uncommitted.
    2. B looks up the entity row: A's row is not committed, so B also finds
       none and inserts. B's flush cannot complete while A holds the lock.
    3. A commits; B's INSERT then violates UNIQUE(entities.case_id).

    Establishes: within the lock timeout, the loser gets a 409 (never a
    500), stores nothing, and the winner's row and provenance are intact.
    Does not cover a lock held longer than the timeout (OperationalError).
    """
    from fastapi import HTTPException

    from database import SessionLocal
    from routes.ner import CONCURRENT_EXTRACTION_MESSAGE, _store_extraction

    case_id = case.id
    source_id = _version_id(db, case_id, 1)
    stamps = {"A": datetime(2026, 11, 18, 10, 0, 0), "B": datetime(2026, 11, 18, 10, 0, 1)}
    a_flushed, a_release, b_flushing, b_done = (threading.Event() for _ in range(4))
    results = {}

    def a_holds_its_transaction(*_):
        a_flushed.set()
        a_release.wait(timeout=10)

    def run(name, hook_name, hook, done=None):
        session = SessionLocal()
        event.listen(session, hook_name, hook)
        try:
            entity = _store_extraction(session, case_id, source_id, _extraction_result(name), stamps[name])
            results[name] = ("stored", str(entity.id))
        except HTTPException as error:
            results[name] = (error.status_code, error.detail)
        except Exception as error:  # reported, so the assertion shows it
            results[name] = (type(error).__name__,)
        finally:
            session.close()
            if done is not None:
                done.set()

    thread_a = threading.Thread(target=run, args=("A", "after_flush", a_holds_its_transaction), daemon=True)
    thread_b = threading.Thread(
        target=run, args=("B", "before_flush", lambda *_: b_flushing.set(), b_done), daemon=True)
    try:
        thread_a.start()
        assert a_flushed.wait(timeout=10), "A did not reach its flush"
        thread_b.start()
        assert b_flushing.wait(timeout=10), "B did not reach its flush"
        # B cannot finish while A holds the write transaction. The wait is
        # bounded and well inside SQLite's 5 s busy timeout.
        assert not b_done.wait(timeout=0.3), "B completed while A held the write lock"
    finally:
        a_release.set()
        thread_a.join(timeout=10)
        thread_b.join(timeout=10)

    assert results["A"][0] == "stored"
    assert results["B"] == (409, CONCURRENT_EXTRACTION_MESSAGE)

    [row] = _entity_rows(db, case_id)
    assert row[0] == results["A"][1]
    assert row[1] == ["A"] and row[4] == "A statement."
    assert (row[6], row[7]) == (source_id, stamps["A"])


def test_correction_cannot_commit_while_the_extraction_holds_the_write_lock(
        client, db, case, monkeypatch):
    """
    A real request extracts while a correction, in another thread, session
    and SQLite connection, tries to commit inside the extraction's write
    transaction (after the entity flush, before the commit).

    Establishes, on SQLite:
    - after the flush the extraction holds the write lock: a further
      connection that does not wait cannot begin a write transaction;
    - the correction, which reached its own flush, does not commit while the
      extraction transaction is open, even though the version check waits
      (bounded) to give it every chance to;
    - the extraction therefore still sees version 1 as current, and stores
      it as its provenance (200);
    - the correction then commits as version 2, and the stored extraction
      is reported stale.
    """
    import sqlite3

    import services.entity_store as entity_store
    from database import SessionLocal, engine
    from services.transcript_versions import create_correction

    db_path = engine.url.database
    case_id = case.id
    observed = {}
    outcome = {}
    correction_flushing, correction_done = threading.Event(), threading.Event()

    def correction():
        session = SessionLocal()
        event.listen(session, "before_flush", lambda *_: correction_flushing.set())
        try:
            outcome["status"] = create_correction(session, case_id, CORRECTED, 1).status
        except Exception as error:  # reported, so the assertion shows it
            outcome["status"] = type(error).__name__
        finally:
            session.close()
            correction_done.set()

    worker = threading.Thread(target=correction, daemon=True)

    def inside_the_extraction_transaction(session, _context):
        # Only the extraction's entity flush, and only once
        if observed or not any(isinstance(o, Entity) for o in [*session.new, *session.dirty]):
            return
        probe = sqlite3.connect(db_path, timeout=0)
        try:
            probe.execute("BEGIN IMMEDIATE")
            observed["probe"] = "write lock acquired"
            probe.rollback()
        except sqlite3.OperationalError as error:
            observed["probe"] = str(error)
        finally:
            probe.close()

        worker.start()
        observed["correction reached its flush"] = correction_flushing.wait(timeout=10)

    # The store step's version check (after its flush; in
    # services/entity_store, shared with the processing pipeline) first waits
    # for the correction. Bounded, well inside SQLite's 5 s busy timeout. The
    # first lookup (choosing the source, in the route, before any flush) is
    # not delayed.
    real_lookup = entity_store.get_current_transcript

    def lookup_after_giving_the_correction_a_chance(session, case_uuid):
        if observed and "correction committed before the check" not in observed:
            observed["correction committed before the check"] = correction_done.wait(timeout=1.0)
        return real_lookup(session, case_uuid)

    monkeypatch.setattr(entity_store, "get_current_transcript", lookup_after_giving_the_correction_a_chance)
    event.listen(SessionLocal, "after_flush", inside_the_extraction_transaction)
    try:
        response = _extract(client, case_id)
    finally:
        event.remove(SessionLocal, "after_flush", inside_the_extraction_transaction)
        worker.join(timeout=10)

    assert observed == {
        "probe": "database is locked",
        "correction reached its flush": True,
        "correction committed before the check": False,
    }
    assert response.status_code == 200
    v1 = _version_id(db, case_id, 1)
    assert response.json()["entities"]["source_transcript_id"] == str(v1)

    assert outcome == {"status": "created"}
    assert _version_id(db, case_id, 2) is not None
    stored = client.get(f"/api/ner/entities/{case_id}").json()
    assert stored["source_transcript_id"] == str(v1)
    assert stored["source_version_number"] == 1
    assert stored["is_stale"] is True


def test_integrity_error_while_updating_an_existing_row_is_not_a_conflict(
        client, db, case, once_before_flush):
    """An existing row means this request was updating: no race to report."""
    assert _extract(client, case.id).status_code == 200
    before = _entity_rows(db, case.id)

    def unexpected():
        raise IntegrityError("synthetic", None, Exception("synthetic"))

    once_before_flush(unexpected)

    response = _extract(client, case.id)

    assert response.status_code == 500
    assert response.json() == {"detail": "Entity extraction failed due to an internal error."}
    assert _entity_rows(db, case.id) == before


def test_other_integrity_errors_are_not_reported_as_conflicts(client, db, case, once_before_flush, caplog):
    def unexpected():
        raise IntegrityError("synthetic", None, Exception("Zubeida Marfatia"))

    once_before_flush(unexpected)

    response = _extract(client, case.id)

    assert response.status_code == 500
    assert response.json() == {"detail": "Entity extraction failed due to an internal error."}
    assert "Zubeida" not in response.text + caplog.text
    assert _entity_rows(db, case.id) == []


@pytest.mark.parametrize("error", [
    lambda: OperationalError("synthetic", None, Exception("database is locked")),
    lambda: RuntimeError("synthetic"),
], ids=["database error", "other error"])
def test_failed_store_leaves_existing_entities_unchanged(client, db, case, once_before_flush, error):
    assert _extract(client, case.id).status_code == 200
    before = _entity_rows(db, case.id)

    def fail():
        raise error()

    once_before_flush(fail)

    response = _extract(client, case.id)

    assert response.status_code == 500
    assert _entity_rows(db, case.id) == before
    # The request's session was rolled back: the next extraction works
    assert _extract(client, case.id).status_code == 200


def test_failed_extraction_leaves_existing_entities_unchanged(client, db, case, monkeypatch):
    from services.extraction import extraction_service

    assert _extract(client, case.id).status_code == 200
    before = _entity_rows(db, case.id)

    async def failing(*args, **kwargs):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(extraction_service, "extract_entities", failing)

    assert _extract(client, case.id).status_code == 500
    assert _entity_rows(db, case.id) == before
