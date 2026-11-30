"""
Case-level authorisation (M5, services/case_access.py, 0015_case_officers).

A case's officers are its owner and the officers the owner assigned. Only
they can reach the case through any route; to every other officer it does
not exist (404 "Case not found", exactly as an unknown case). Only the owner
changes who works on the case; every change is audited. An operator assigns
cases with manage_officers.py assign-case.

Officers here are synthetic and signed in through the real session cookie
(conftest.officer_client). Cases inserted by tests are owned by the default
test officer (conftest); cases created through the API by their creator.
"""

import json
import uuid

import pytest

from conftest import TEST_OFFICER_BADGE, TEST_OFFICER_PASSWORD, create_officer
from models.models import AuditEvent, Case, CaseOfficer, FIRSnapshot
from services.case_access import OWNER_ONLY_MESSAGE
from test_field_approval import approve, decide_all, preview
from test_fields_api import FULL, make_case
from test_upload_intake import scheduled, speech  # noqa: F401  (fixtures)

NOT_FOUND = {"detail": "Case not found"}
REGISTRATION = {"complainant_name": "Synthetic Complainant", "police_station": "Synthetic PS"}


def officers_of(db, case_id):
    db.expire_all()
    return sorted((row.role, str(row.officer_id)) for row in
                  db.query(CaseOfficer).filter(CaseOfficer.case_id == case_id))


def me(client):
    return client.get("/api/auth/me").json()["id"]


def everything(db, case_id):
    """What an outsider's request must never change."""
    db.expire_all()
    case = db.get(Case, case_id)
    return (case.status, case.updated_at, officers_of(db, case_id),
            db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).count(),
            db.query(AuditEvent).filter(AuditEvent.case_id == case_id).count())


def case_routes(client):
    """Every API route that names a case: (method, path)."""
    schema = client.app.openapi()
    return sorted((method.upper(), path) for path, operations in schema["paths"].items()
                  for method in operations if "{case_id}" in path)


def call(acting, method, path, case_id):
    url = path.format(case_id=case_id, person_id=uuid.uuid4(), role="WITNESS", officer_id=uuid.uuid4())
    body = {"content": "x", "status": "REVIEWED", "badge_id": TEST_OFFICER_BADGE, "name": "X",
            "field_id": "IIF1.06A.INF_NAME", "action": "accept", "content_sha256": "0" * 64,
            "source_transcript_id": str(uuid.uuid4()), "expected_revision": None}
    return acting.request(method, url, json=body)


# ----------------------------------------------------------------- creation and owner access

def test_the_creator_owns_a_registered_case_and_can_use_it(client, db, test_officer_id):
    response = client.post("/api/review/cases", json=REGISTRATION)
    assert response.status_code == 201
    case_id = uuid.UUID(response.json()["id"])

    assert officers_of(db, case_id) == [("owner", str(test_officer_id))]
    assert client.get(f"/api/review/case/{case_id}").status_code == 200
    assert str(case_id) in {c["id"] for c in client.get("/api/review/cases", params={"limit": 100})
                            .json()["cases"]}
    body = client.get(f"/api/cases/{case_id}/officers").json()
    assert body["owner"]["id"] == str(test_officer_id) and body["assigned"] == []
    assert body["can_manage"] is True
    # Creating a case is not an assignment change: no audit event
    assert db.query(AuditEvent).filter(AuditEvent.case_id == case_id).count() == 0


def test_an_audio_first_case_is_owned_by_its_uploader(officer_client, db, speech, scheduled):
    from conftest import INTAKE_FORM
    uploader = officer_client("ACC-UPLOADER")
    response = uploader.post("/api/upload/audio", data=INTAKE_FORM,
                             files={"file": ("statement.wav", b"RIFF synthetic", "audio/wav")})
    assert response.status_code == 202, response.text
    case_id = uuid.UUID(response.json()["case_id"])
    assert officers_of(db, case_id) == [("owner", me(uploader))]


# ----------------------------------------------------------------- outsiders

def test_every_case_route_hides_a_case_from_an_unassigned_officer(client, officer_client, db):
    outsider = officer_client("ACC-OUTSIDER")
    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    before = everything(db, case_id)
    routes = case_routes(client)
    assert len(routes) >= 40

    for method, path in routes:
        response = call(outsider, method, path, case_id)
        # Indistinguishable from a case that does not exist
        unknown = call(outsider, method, path, uuid.uuid4())
        assert response.status_code == unknown.status_code == 404, (method, path)
        assert response.content == unknown.content, (method, path)
        if method != "HEAD":
            assert response.json() == NOT_FOUND, (method, path)

    assert everything(db, case_id) == before


def test_another_officers_cases_are_not_listed_or_counted(client, officer_client, db):
    other = officer_client("ACC-LISTER")
    stats_before = other.get("/api/review/stats").json()
    case_id = make_case(db, FULL)  # the default test officer's case

    listed = {c["id"] for c in other.get("/api/review/cases", params={"limit": 100}).json()["cases"]}
    assert str(case_id) not in listed
    assert other.get("/api/review/stats").json() == stats_before
    assert str(case_id) in {c["id"] for c in client.get("/api/review/cases", params={"limit": 100})
                            .json()["cases"]}


def test_an_unassigned_officer_cannot_approve(client, officer_client, db):
    outsider = officer_client("ACC-NOAPPROVE")
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    sha = preview(client, case_id)["content_sha256"]
    before = everything(db, case_id)

    response = outsider.post(f"/api/fields/{case_id}/approve", json={"content_sha256": sha})
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert outsider.get(f"/api/fields/{case_id}/approval").status_code == 404
    assert everything(db, case_id) == before
    # The case's own officer still can
    assert approve(client, case_id).status_code == 201


def test_an_unassigned_officer_cannot_download_the_pdf(client, officer_client, db):
    outsider = officer_client("ACC-NOPDF")
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    assert approve(client, case_id).status_code == 201

    response = outsider.get(f"/api/pdf/generate/{case_id}")
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert b"%PDF" not in response.content
    assert client.get(f"/api/pdf/generate/{case_id}").status_code == 200


def test_a_case_without_officers_is_reachable_by_nobody(client, db):
    """A case created before 0015 has no row until an operator assigns it."""
    case_id = make_case(db, FULL)
    db.query(CaseOfficer).filter(CaseOfficer.case_id == case_id).delete()
    db.commit()
    assert client.get(f"/api/review/case/{case_id}").json() == NOT_FOUND
    assert str(case_id) not in {c["id"] for c in client.get("/api/review/cases", params={"limit": 100})
                                .json()["cases"]}


# ----------------------------------------------------------------- assignment

def test_an_assigned_officer_can_review_decide_and_approve(client, officer_client, db):
    helper = officer_client("ACC-HELPER", "Helping Officer")
    case_id = make_case(db, FULL)
    assert helper.get(f"/api/fields/{case_id}").status_code == 404

    response = client.post(f"/api/cases/{case_id}/officers", json={"badge_id": "acc-helper"})
    assert response.status_code == 201, response.text
    assert [o["badge_id"] for o in response.json()["assigned"]] == ["ACC-HELPER"]

    assert helper.get(f"/api/fields/{case_id}").status_code == 200
    decide_all(helper, case_id)
    approved = approve(helper, case_id)
    assert approved.status_code == 201
    assert approved.json()["approved_by"]["label"] == "Helping Officer (ACC-HELPER)"
    assert helper.get(f"/api/pdf/generate/{case_id}").status_code == 200
    assert helper.get(f"/api/cases/{case_id}/officers").json()["can_manage"] is False

    [event] = db.query(AuditEvent).filter(AuditEvent.case_id == case_id,
                                          AuditEvent.action == "case.officer_assigned").all()
    assert event.officer_id == uuid.UUID(me(client))
    assert event.details == {"officer_id": me(helper), "via": "api"}


def test_only_the_owner_changes_who_works_on_the_case(client, officer_client, db):
    assigned = officer_client("ACC-MEMBER")
    officer_client("ACC-THIRD")
    case_id = make_case(db, FULL)
    assert client.post(f"/api/cases/{case_id}/officers", json={"badge_id": "ACC-MEMBER"}).status_code == 201
    before = everything(db, case_id)

    for method, path, body in (
            ("POST", f"/api/cases/{case_id}/officers", {"badge_id": "ACC-THIRD"}),
            ("DELETE", f"/api/cases/{case_id}/officers/{me(client)}", None),
            ("POST", f"/api/cases/{case_id}/owner", {"badge_id": "ACC-MEMBER"})):
        response = assigned.request(method, path, json=body)
        assert (response.status_code, response.json()) == (403, {"detail": OWNER_ONLY_MESSAGE}), path

    assert everything(db, case_id) == before


def test_removing_an_assignment_removes_access_and_is_audited(client, officer_client, db):
    member = officer_client("ACC-REMOVED")
    case_id = make_case(db, FULL)
    client.post(f"/api/cases/{case_id}/officers", json={"badge_id": "ACC-REMOVED"})
    assert member.get(f"/api/review/case/{case_id}").status_code == 200

    response = client.delete(f"/api/cases/{case_id}/officers/{me(member)}")
    assert response.status_code == 200 and response.json()["assigned"] == []

    assert member.get(f"/api/review/case/{case_id}").json() == NOT_FOUND
    actions = [e.action for e in db.query(AuditEvent).filter(AuditEvent.case_id == case_id)
               .order_by(AuditEvent.occurred_at)]
    assert actions == ["case.officer_assigned", "case.officer_unassigned"]


def test_the_owner_cannot_be_removed_only_transferred(client, db):
    case_id = make_case(db, FULL)
    response = client.delete(f"/api/cases/{case_id}/officers/{me(client)}")
    assert response.status_code == 409
    assert client.get(f"/api/review/case/{case_id}").status_code == 200


@pytest.mark.parametrize("badge", ["NO-SUCH-BADGE", "ACC-INACTIVE", "not a badge!"])
def test_only_an_active_officer_can_be_assigned(client, db, badge):
    if badge == "ACC-INACTIVE":
        create_officer(badge, TEST_OFFICER_PASSWORD, active=False)
    case_id = make_case(db, FULL)
    before = everything(db, case_id)
    response = client.post(f"/api/cases/{case_id}/officers", json={"badge_id": badge})
    assert response.status_code == 422
    assert badge not in response.text
    assert everything(db, case_id) == before


def test_access_follows_a_transfer_of_ownership(client, officer_client, db):
    successor = officer_client("ACC-SUCCESSOR")
    case_id = make_case(db, FULL)
    previous = me(client)

    response = client.post(f"/api/cases/{case_id}/owner", json={"badge_id": "ACC-SUCCESSOR"})
    assert response.status_code == 200

    assert client.get(f"/api/review/case/{case_id}").json() == NOT_FOUND
    assert successor.get(f"/api/review/case/{case_id}").status_code == 200
    assert successor.get(f"/api/cases/{case_id}/officers").json()["can_manage"] is True
    assert officers_of(db, case_id) == [("owner", me(successor))]
    [event] = db.query(AuditEvent).filter(AuditEvent.case_id == case_id).all()
    assert (event.action, event.officer_id) == ("case.owner_transferred", uuid.UUID(previous))
    assert event.details == {"officer_id": me(successor), "previous_owner_id": previous, "via": "api"}
    # The new owner can hand it back
    assert successor.post(f"/api/cases/{case_id}/owner",
                          json={"badge_id": TEST_OFFICER_BADGE}).status_code == 200
    assert client.get(f"/api/review/case/{case_id}").status_code == 200


def test_assignment_is_not_changed_once_the_case_is_approved(client, officer_client, db):
    officer_client("ACC-LATE")
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    assert approve(client, case_id).status_code == 201
    before = everything(db, case_id)
    for response in (client.post(f"/api/cases/{case_id}/officers", json={"badge_id": "ACC-LATE"}),
                     client.post(f"/api/cases/{case_id}/owner", json={"badge_id": "ACC-LATE"})):
        assert response.status_code == 400
    assert everything(db, case_id) == before


def test_assignment_audit_holds_ids_only(client, officer_client, db):
    officer_client("ACC-PRIVACY", "Private Name Person")
    case_id = make_case(db, FULL)
    client.post(f"/api/cases/{case_id}/officers", json={"badge_id": "ACC-PRIVACY"})
    stored = json.dumps([e.details for e in db.query(AuditEvent).filter(AuditEvent.case_id == case_id)])
    assert "Private Name Person" not in stored and "ACC-PRIVACY" not in stored


# ----------------------------------------------------------------- operator (manage_officers.py)

def test_the_operator_assigns_an_unowned_case_and_it_is_audited(client, officer_client, db, capsys):
    import manage_officers

    new_owner = officer_client("ACC-OPOWNER")
    case_id = make_case(db, FULL)
    db.query(CaseOfficer).filter(CaseOfficer.case_id == case_id).delete()
    db.commit()

    code = manage_officers.main(["assign-case", "--case", str(case_id), "--owner", "acc-opowner",
                                 "--authorised-by", TEST_OFFICER_BADGE])
    assert code == 0, capsys.readouterr().err
    assert officers_of(db, case_id) == [("owner", me(new_owner))]
    assert new_owner.get(f"/api/review/case/{case_id}").status_code == 200
    [event] = db.query(AuditEvent).filter(AuditEvent.case_id == case_id).all()
    assert event.action == "case.owner_transferred" and event.details["via"] == "operator"
    assert event.officer_id == uuid.UUID(me(client))


def test_the_operator_refuses_an_unknown_case_or_inactive_officers(db, capsys):
    import manage_officers

    create_officer("ACC-OPINACTIVE", TEST_OFFICER_PASSWORD, active=False)
    case_id = make_case(db, FULL)
    before = officers_of(db, case_id)
    for argv in (["--case", str(uuid.uuid4()), "--owner", TEST_OFFICER_BADGE],
                 ["--case", str(case_id), "--owner", "ACC-OPINACTIVE"],
                 ["--case", "not-a-uuid", "--owner", TEST_OFFICER_BADGE]):
        assert manage_officers.main(["assign-case", *argv, "--authorised-by", TEST_OFFICER_BADGE]) == 1
    assert officers_of(db, case_id) == before
