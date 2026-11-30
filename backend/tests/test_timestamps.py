"""
D1 — timestamp correctness.

The convention under test (core/timeutils.py):
- the database stores naive UTC;
- the API returns every instant as ISO 8601 UTC with a "Z" suffix, for the
  same instant as the stored value (a naive value is UTC, an aware value is
  converted, nothing is shifted twice);
- text the server writes (draft generation line, PDF footer, officer note
  stamps) is UTC and says "UTC";
- PDF file names carry a UTC stamp;
- none of this depends on the server process's local timezone;
- officer-entered incident dates and times are never converted.

Every database here is the temporary test database (conftest.py).
"""

import importlib
import os
import sys
import time
import typing
from datetime import date, datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel, PlainSerializer

from core.timeutils import (
    as_utc, format_utc_display, isoformat_utc, to_naive_utc, utc_filename_stamp, utc_now,
)

IST = timezone(timedelta(hours=5, minutes=30))
NEW_YORK_WINTER = timezone(timedelta(hours=-5))
FIXED = datetime(2026, 11, 20, 4, 30, 5)                 # naive UTC = 10:00:05 IST
ENTITIES = {"person_names": ["Asha Verma"], "locations": ["Lakeview Market"],
            "dates": [], "incident": "A synthetic statement."}
PROCESS_ZONES = ["UTC", "Asia/Kolkata", "America/New_York"]


def module(name):
    """The module itself (services/__init__.py re-exports instances under the same names)."""
    return sys.modules.get(name) or importlib.import_module(name)


def parse_api_instant(value: str) -> datetime:
    """An API instant must end in "Z"; returned as an aware UTC datetime."""
    assert isinstance(value, str) and value.endswith("Z"), value
    parsed = datetime.fromisoformat(value[:-1] + "+00:00")   # Python 3.10 has no "Z" support
    assert parsed.utcoffset() == timedelta(0)
    return parsed


def same_instant(api_value: str, stored: datetime) -> bool:
    assert stored.tzinfo is None, "storage convention: naive UTC"
    return parse_api_instant(api_value) == stored.replace(tzinfo=timezone.utc)


@pytest.fixture(params=PROCESS_ZONES)
def process_tz(request):
    """Run the test with the server process in a given local timezone."""
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is not available on this platform")
    previous = os.environ.get("TZ")
    os.environ["TZ"] = request.param
    time.tzset()
    try:
        yield request.param
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


# ============================================================ helpers (unit)

def test_utc_now_is_naive_utc(process_tz):
    before = datetime.now(timezone.utc).replace(tzinfo=None)
    value = utc_now()
    after = datetime.now(timezone.utc).replace(tzinfo=None)
    assert value.tzinfo is None
    assert before <= value <= after


def test_to_naive_utc_keeps_the_instant():
    assert to_naive_utc(FIXED) == FIXED                                     # naive is UTC: unchanged
    assert to_naive_utc(FIXED.replace(tzinfo=timezone.utc)) == FIXED
    assert to_naive_utc(datetime(2026, 11, 20, 10, 0, 5, tzinfo=IST)) == FIXED
    assert to_naive_utc(datetime(2026, 11, 19, 23, 30, 5, tzinfo=NEW_YORK_WINTER)) == FIXED
    assert to_naive_utc(datetime(2026, 11, 20, 10, 0, 5, tzinfo=IST)).tzinfo is None


def test_as_utc_reads_naive_as_utc_and_converts_aware():
    assert as_utc(FIXED) == datetime(2026, 11, 20, 4, 30, 5, tzinfo=timezone.utc)
    assert as_utc(datetime(2026, 11, 20, 10, 0, 5, tzinfo=IST)).hour == 4


@pytest.mark.parametrize("value", [
    FIXED,
    FIXED.replace(tzinfo=timezone.utc),
    datetime(2026, 11, 20, 10, 0, 5, tzinfo=IST),
    datetime(2026, 11, 19, 23, 30, 5, tzinfo=NEW_YORK_WINTER),
])
def test_isoformat_utc_is_the_same_instant_with_z(value):
    assert isoformat_utc(value) == "2026-11-20T04:30:05Z"


def test_isoformat_utc_keeps_microseconds_and_none():
    assert isoformat_utc(FIXED.replace(microsecond=123456)) == "2026-11-20T04:30:05.123456Z"
    assert isoformat_utc(None) is None


def test_display_and_filename_formats_name_utc(process_tz):
    assert format_utc_display(FIXED) == "2026-11-20 04:30:05 UTC"
    assert format_utc_display(FIXED, seconds=False) == "2026-11-20 04:30 UTC"
    assert format_utc_display(datetime(2026, 11, 20, 10, 0, 5, tzinfo=IST)) == "2026-11-20 04:30:05 UTC"
    assert utc_filename_stamp(FIXED) == "20261120_043005"
    assert utc_filename_stamp(datetime(2026, 11, 20, 10, 0, 5, tzinfo=IST)) == "20261120_043005"


# ============================================================ schemas

def _datetime_fields_without_utc_serializer():
    """Every response field typed as datetime must use schemas.UtcDatetime."""
    schemas = module("schemas.schemas")

    def walk(annotation):
        """(contains datetime, has a PlainSerializer) for an annotation tree."""
        if annotation is datetime:
            return True, False
        found_dt, found_ser = False, False
        for item in getattr(annotation, "__metadata__", ()):
            found_ser = found_ser or isinstance(item, PlainSerializer)
        for arg in typing.get_args(annotation):
            if isinstance(arg, PlainSerializer):
                found_ser = True
                continue
            dt, ser = walk(arg)
            found_dt, found_ser = found_dt or dt, found_ser or ser
        return found_dt, found_ser

    missing = []
    for name, cls in vars(schemas).items():
        if not (isinstance(cls, type) and issubclass(cls, BaseModel)) or cls is BaseModel:
            continue
        for field_name, field in cls.model_fields.items():
            has_dt, has_ser = walk(field.annotation)
            has_ser = has_ser or any(isinstance(m, PlainSerializer) for m in field.metadata)
            if has_dt and not has_ser:
                missing.append(f"{name}.{field_name}")
    return missing


def test_every_datetime_field_in_the_schemas_serialises_as_utc():
    assert _datetime_fields_without_utc_serializer() == []


def test_schema_serialises_naive_and_aware_as_the_same_utc_instant():
    schemas = module("schemas.schemas")
    base = {"id": uuid4(), "case_id": uuid4(), "name": "Asha Verma", "origin": "OFFICER_ADDED",
            "is_stale": False, "created_at": FIXED, "updated_at": FIXED}
    naive = schemas.PersonResponse(**base, confirmed_at=FIXED)
    aware = schemas.PersonResponse(**{**base, "created_at": datetime(2026, 11, 20, 10, 0, 5, tzinfo=IST),
                                      "updated_at": FIXED.replace(tzinfo=timezone.utc)},
                                   confirmed_at=datetime(2026, 11, 19, 23, 30, 5, tzinfo=NEW_YORK_WINTER))
    for model in (naive, aware):
        dumped = model.model_dump(mode="json")
        assert dumped["created_at"] == dumped["updated_at"] == dumped["confirmed_at"] == "2026-11-20T04:30:05Z"
    # Python-mode dumps keep datetimes (only JSON output is text)
    assert isinstance(naive.model_dump()["created_at"], datetime)
    assert schemas.PersonResponse(**base).model_dump(mode="json")["confirmed_at"] is None


def test_incident_date_and_time_are_not_instants():
    schemas = module("schemas.schemas")
    fields = schemas.CaseResponse.model_fields
    assert fields["incident_date"].annotation == typing.Optional[date]
    assert fields["incident_time"].annotation == typing.Optional[clock_time]


def _datetime_response_fields(own_only=False):
    """(model name, field name) of every datetime-typed field in the schemas module.

    Inherited fields are included (CaseListItem inherits CaseResponse's), since
    each model has its own JSON Schema; ``own_only`` keeps only declarations.
    """
    schemas = module("schemas.schemas")

    def has_datetime(annotation):
        return annotation is datetime or any(has_datetime(a) for a in typing.get_args(annotation))

    return [(name, field_name)
            for name, cls in vars(schemas).items()
            if isinstance(cls, type) and issubclass(cls, BaseModel) and cls is not BaseModel
            for field_name, field in cls.model_fields.items()
            if has_datetime(field.annotation)
            and (not own_only or field_name in vars(cls).get("__annotations__", {}))]


def _is_date_time_string(schema):
    """True for {"type": "string", "format": "date-time"}, alone or as an anyOf branch (Optional)."""
    branches = schema.get("anyOf", [schema])
    return any(b.get("type") == "string" and b.get("format") == "date-time" for b in branches)


@pytest.mark.parametrize("mode", ["validation", "serialization"])
def test_json_schema_keeps_the_date_time_format(mode):
    """The "Z" serializer must not turn response instants into plain strings in the JSON Schema."""
    schemas = module("schemas.schemas")
    fields = _datetime_response_fields()
    # every response instant, found by type, not by a hand-kept list: 17 declared
    # fields (processing_updated_at added by 0010_processing_status, on
    # CaseResponse and on ProcessingStatusResponse; recording_consent_at
    # added by 0011_upload_intake on CaseResponse), plus the 5 that
    # CaseListItem inherits from CaseResponse
    assert len(_datetime_response_fields(own_only=True)) == 17
    assert len(fields) == 22
    plain = [f"{name}.{field}" for name, field in fields
             if not _is_date_time_string(getattr(schemas, name).model_json_schema(mode=mode)["properties"][field])]
    assert plain == []


def test_openapi_documents_response_instants_as_date_time(client):
    """The OpenAPI schema (served at /openapi.json when DEBUG is true) keeps format "date-time"."""
    components = client.app.openapi()["components"]["schemas"]
    for name, field in _datetime_response_fields():
        # FastAPI names output schemas "<Model>-Output" only when they differ from the input ones
        documented = [components[key] for key in (name, f"{name}-Output") if key in components]
        assert documented, f"{name} is not in the OpenAPI document"
        for schema in documented:
            assert _is_date_time_string(schema["properties"][field]), f"{name}.{field}"


# ============================================================ endpoints

def _rows(db, model, **filters):
    db.expire_all()
    return db.query(model).filter_by(**filters).all()


def test_registration_and_case_endpoints_return_utc_z(client, db, process_tz):
    from models.models import Case

    response = client.post("/api/review/cases", json={
        "complainant_name": "Asha Verma", "police_station": "Lakeview P.S.",
        "incident_date": "2026-11-19", "incident_time": "23:30",
    })
    assert response.status_code == 201
    body = response.json()
    stored = _rows(db, Case, id=UUID(body["id"]))[0]
    for field in ("created_at", "updated_at", "registered_at"):
        assert same_instant(body[field], getattr(stored, field)), field

    # Officer-entered wall-clock values are returned exactly as entered
    assert body["incident_date"] == "2026-11-19"
    assert body["incident_time"] == "23:30:00"
    assert stored.incident_date == date(2026, 11, 19)

    listed = client.get("/api/review/cases").json()["cases"]
    item = next(c for c in listed if c["id"] == body["id"])
    assert item["created_at"] == body["created_at"] and item["registered_at"] == body["registered_at"]

    detail = client.get(f"/api/review/case/{body['id']}").json()
    assert detail["case"]["updated_at"] == body["updated_at"]


def test_transcript_entities_and_draft_endpoints_return_utc_z(client, db, make_case):
    from models.models import Entity, FIRDraft, Transcript

    case = make_case(entities=ENTITIES)
    transcript = _rows(db, Transcript, case_id=case.id)[0]
    entity = _rows(db, Entity, case_id=case.id)[0]

    current = client.get(f"/api/upload/transcript/{case.id}").json()
    assert same_instant(current["created_at"], transcript.created_at)
    versions = client.get(f"/api/upload/transcript/{case.id}/versions").json()["versions"]
    assert same_instant(versions[0]["created_at"], transcript.created_at)

    entities = client.get(f"/api/ner/entities/{case.id}").json()
    for field in ("created_at", "updated_at", "extracted_at"):
        assert same_instant(entities[field], getattr(entity, field)), field

    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    draft_row = _rows(db, FIRDraft, case_id=case.id)[0]
    draft = client.get(f"/api/fir/draft/{case.id}").json()
    for field in ("created_at", "updated_at"):
        assert same_instant(draft[field], getattr(draft_row, field)), field

    review = client.put(f"/api/review/status/{case.id}",
                        json={"status": "REVIEWED", "officer_name": "Officer"}).json()
    draft_row = _rows(db, FIRDraft, case_id=case.id)[0]
    assert same_instant(review["updated_at"], draft_row.updated_at)

    detail = client.get(f"/api/review/case/{case.id}").json()
    assert same_instant(detail["transcript"]["created_at"], transcript.created_at)
    assert same_instant(detail["entities"]["extracted_at"], entity.extracted_at)
    assert same_instant(detail["fir_draft"]["updated_at"], draft_row.updated_at)


def test_people_endpoints_return_utc_z(client, db, make_case):
    from models.models import CasePerson

    case = make_case(entities=ENTITIES)
    added = client.post(f"/api/people/{case.id}", json={"name": "Ravi Kumar"})
    assert added.status_code == 201
    person_id = added.json()["id"]
    confirmed = client.post(f"/api/people/{case.id}/{person_id}/confirm", json={}).json()
    row = _rows(db, CasePerson, id=UUID(person_id))[0]
    for field in ("created_at", "updated_at", "confirmed_at"):
        assert same_instant(confirmed[field], getattr(row, field)), field
    listed = client.get(f"/api/people/{case.id}").json()["people"]
    assert listed[0]["confirmed_at"] == confirmed["confirmed_at"]


def test_existing_naive_rows_are_read_as_utc_not_shifted(client, db, make_case):
    """A row written before this change (naive UTC) keeps its wall-clock digits plus "Z"."""
    from models.models import Case

    case = make_case()
    stored = _rows(db, Case, id=case.id)[0]
    stored.created_at = datetime(2025, 1, 2, 3, 4, 5)
    db.commit()
    body = client.get(f"/api/review/case/{case.id}").json()
    assert body["case"]["created_at"] == "2025-01-02T03:04:05Z"
    assert _rows(db, Case, id=case.id)[0].created_at == datetime(2025, 1, 2, 3, 4, 5)


# ============================================================ server-written text

@pytest.mark.parametrize("language", ["en", "hi"])
def test_draft_generation_line_is_utc_and_labelled(monkeypatch, process_tz, language):
    fir_module = module("services.fir_service")
    monkeypatch.setattr(fir_module, "utc_now", lambda: FIXED)
    draft = fir_module.fir_service.generate_fir_draft(str(uuid4()), ENTITIES, language)
    assert "2026-11-20 04:30:05 UTC" in draft
    assert "10:00:05" not in draft and "23:30:05" not in draft   # no local-time rendering


def test_pdf_footer_is_utc_and_labelled(monkeypatch, process_tz):
    pdf_module = module("services.pdf_service")
    monkeypatch.setattr(pdf_module, "utc_now", lambda: FIXED)
    elements = pdf_module.pdf_service._build_pdf_elements("Synthetic FIR text", str(uuid4()), "en")
    footers = [getattr(e, "text", "") for e in elements if "Generated by CaseSync" in getattr(e, "text", "")]
    assert footers == ["Generated by CaseSync AI FIR System | 2026-11-20 04:30:05 UTC"]


def test_pdf_filename_uses_a_utc_stamp(monkeypatch, process_tz):
    pdf_module = module("services.pdf_service")
    monkeypatch.setattr(pdf_module, "utc_now", lambda: FIXED)
    case_id = uuid4()
    path = Path(pdf_module.pdf_service.generate_pdf("Synthetic FIR text", str(case_id), "en"))
    try:
        assert path.name.startswith(f"FIR_{case_id}_20261120_043005_")
    finally:
        path.unlink(missing_ok=True)


def test_officer_note_stamp_is_utc_and_earlier_notes_are_kept(client, db, make_case, monkeypatch, process_tz):
    from models.models import FIRDraft

    review_module = module("routes.review")
    case = make_case(entities=ENTITIES)
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    draft = _rows(db, FIRDraft, case_id=case.id)[0]
    draft.officer_notes = "[2026-01-01 12:00] earlier note"      # written before this change
    db.commit()

    monkeypatch.setattr(review_module, "utc_now", lambda: FIXED)
    response = client.put(f"/api/review/edit/{case.id}",
                          json={"content": draft.content, "officer_notes": "checked"})
    assert response.status_code == 200
    notes = _rows(db, FIRDraft, case_id=case.id)[0].officer_notes
    assert notes == "[2026-01-01 12:00] earlier note\n[2026-11-20 04:30 UTC] checked"
