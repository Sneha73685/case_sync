"""
Approval routes, the immutable FIR snapshot and the PDF (M4 audit, closed in M5).

One approval path exists (README, "Approval routes and the FIR snapshot";
docs/architecture/field_review_approval.md section 9):

- C12 field approval, POST /api/fields/{case_id}/approve: readiness, hash
  check, immutable snapshot, APPROVED status and audit event in one
  transaction.
- The legacy draft route, PUT /api/review/status/{case_id}, keeps the
  template draft's own DRAFT / REVIEWED / REJECTED workflow but refuses
  APPROVED (M5). The models refuse any approval without a snapshot
  (models.APPROVAL_INVARIANT), whatever code path tries it.

What is verified here:

1. A case approved through C12 refuses every mutating route (the full list
   of tests/test_workflow_rules.py), also after its status column has been
   altered directly in the database: the snapshot alone keeps it final.
2. The legacy route cannot approve or bypass C12, and a case approved by it
   before M5 (conftest.legacy_approve) stays final but gets no PDF.
3. The two invariants M4 recorded as strict xfails, now plain tests: an
   APPROVED case has a snapshot and an approval event, and the PDF of a
   field-approved case is rendered from its snapshot.

All data is synthetic, on the isolated test database (conftest).
"""

import io
import re

import pytest
from sqlalchemy import text

from conftest import legacy_approve
from models.models import ApprovalInvariantError, LanguageEnum
from routes.pdf import NO_SNAPSHOT_MESSAGE
from routes.review import LEGACY_APPROVAL_RETIRED_MESSAGE
from models.models import AuditEvent, Case, CaseStatusEnum, FieldDecision, FIRDraft, FIRSnapshot, Transcript
from services.case_status import APPROVED_CASE_MESSAGE
from test_field_approval import approve, decide_all, preview
from test_fields_api import FULL, make_case
from test_workflow_rules import PROHIBITED_ON_APPROVED

LEGACY_STATUSES = ("DRAFT", "REVIEWED", "APPROVED", "REJECTED")


def set_status(client, case_id, status):
    return client.put(f"/api/review/status/{case_id}", json={"status": status})


def stored_state(db, case_id):
    """Everything approval rests on, to prove a refused request changed nothing."""
    db.expire_all()
    case = db.query(Case).filter(Case.id == case_id).one()
    draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_id).one_or_none()
    snapshot = db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).one_or_none()
    return (
        case.status, case.updated_at,
        [(t.version_number, t.text) for t in db.query(Transcript).filter(Transcript.case_id == case_id)
         .order_by(Transcript.version_number)],
        draft and (draft.content, draft.status, draft.reviewed_by, draft.approved_by, draft.approved_at),
        snapshot and (snapshot.id, snapshot.payload, snapshot.content_sha256),
        db.query(FieldDecision).filter(FieldDecision.case_id == case_id).count(),
        db.query(AuditEvent).filter(AuditEvent.case_id == case_id).count(),
    )


@pytest.fixture()
def field_approved_case(db, client):
    """Approved through C12, with a template draft generated before the approval."""
    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    decide_all(client, case_id)
    response = approve(client, case_id)
    assert response.status_code == 201, response.text
    return case_id


@pytest.fixture()
def legacy_approved_case(db, client):
    """Approved through the legacy draft route before M5, as an older database holds it."""
    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    assert set_status(client, case_id, "REVIEWED").status_code == 200
    legacy_approve(case_id, approved_by="Legacy Approver (LEGACY-1)")
    return case_id


# ======================================================== 1. the C12 snapshot keeps a case final

@pytest.mark.parametrize("operation", sorted(PROHIBITED_ON_APPROVED))
def test_a_field_approved_case_refuses_every_mutating_route(client, db, field_approved_case, operation):
    before = stored_state(db, field_approved_case)
    response = PROHIBITED_ON_APPROVED[operation](client, field_approved_case)
    assert response.status_code == 400, (operation, response.text)
    assert response.json() == {"detail": APPROVED_CASE_MESSAGE}
    assert stored_state(db, field_approved_case) == before


@pytest.mark.parametrize("status", LEGACY_STATUSES)
def test_the_legacy_status_route_cannot_change_a_field_approved_case(client, db, field_approved_case, status):
    before = stored_state(db, field_approved_case)
    assert set_status(client, field_approved_case, status).status_code == 400
    assert stored_state(db, field_approved_case) == before


def test_a_field_approved_case_stays_final_when_its_status_column_is_altered(client, db, field_approved_case):
    """Defence in depth: the snapshot alone locks the case (services/case_status.is_approved)."""
    db.execute(text("UPDATE cases SET status = 'DRAFT' WHERE id = :id"), {"id": field_approved_case.hex})
    db.commit()
    before = stored_state(db, field_approved_case)
    assert before[0] == CaseStatusEnum.DRAFT
    for operation in sorted(PROHIBITED_ON_APPROVED):
        response = PROHIBITED_ON_APPROVED[operation](client, field_approved_case)
        assert response.status_code == 400 and response.json() == {"detail": APPROVED_CASE_MESSAGE}, operation
    state = client.get(f"/api/fields/{field_approved_case}").json()
    assert state["approved"] is True
    assert approve(client, field_approved_case, sha="0" * 64).status_code == 400
    assert stored_state(db, field_approved_case) == before


@pytest.mark.parametrize("status", LEGACY_STATUSES)
def test_the_legacy_status_route_honours_the_snapshot_when_the_status_column_is_altered(
        client, db, field_approved_case, status):
    """Regression: the legacy route checked only cases.status, so with the
    column altered to DRAFT it reviewed and approved the draft of a case
    approved by snapshot (200, draft rewritten). It is now refused."""
    db.execute(text("UPDATE cases SET status = 'DRAFT' WHERE id = :id"), {"id": field_approved_case.hex})
    db.commit()
    before = stored_state(db, field_approved_case)
    response = set_status(client, field_approved_case, status)
    assert response.status_code == 400 and response.json() == {"detail": APPROVED_CASE_MESSAGE}
    assert stored_state(db, field_approved_case) == before


@pytest.mark.parametrize("status", LEGACY_STATUSES)
def test_the_legacy_status_route_honours_an_approved_draft_of_a_case_not_marked_approved(
        client, db, legacy_approved_case, status):
    db.execute(text("UPDATE cases SET status = 'REVIEWED' WHERE id = :id"), {"id": legacy_approved_case.hex})
    db.commit()
    before = stored_state(db, legacy_approved_case)
    response = set_status(client, legacy_approved_case, status)
    assert response.status_code == 400 and response.json() == {"detail": APPROVED_CASE_MESSAGE}
    assert stored_state(db, legacy_approved_case) == before


def test_consistent_legacy_responses_are_unchanged(client, db, legacy_approved_case):
    """An APPROVED case keeps the transition-rule answer it always had."""
    response = set_status(client, legacy_approved_case, "DRAFT")
    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid status transition from APPROVED to DRAFT"}


def test_the_snapshot_and_audit_trail_cannot_be_altered_through_sql(db, field_approved_case):
    snapshot = db.query(FIRSnapshot).filter(FIRSnapshot.case_id == field_approved_case).one()
    event = db.query(AuditEvent).filter(AuditEvent.case_id == field_approved_case,
                                        AuditEvent.action == "approval.approved").one()
    for statement in (f"UPDATE fir_snapshots SET payload = '{{}}' WHERE id = '{snapshot.id.hex}'",
                      f"DELETE FROM fir_snapshots WHERE id = '{snapshot.id.hex}'",
                      f"UPDATE audit_events SET action = 'approval.refused' WHERE id = '{event.id.hex}'",
                      f"DELETE FROM audit_events WHERE id = '{event.id.hex}'",
                      f"DELETE FROM field_decisions WHERE case_id = '{field_approved_case.hex}'",
                      f"UPDATE field_decisions SET value = '\"X\"' WHERE case_id = '{field_approved_case.hex}'"):
        with pytest.raises(Exception) as refused:
            db.execute(text(statement))
            db.flush()
        assert "append-only" in str(refused.value) or "immutable" in str(refused.value) \
            or "cannot be deleted" in str(refused.value), statement
        db.rollback()
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == field_approved_case).one().payload == snapshot.payload


# ======================================================== 2. the legacy route cannot approve

def pdf_text(content):
    pypdf = pytest.importorskip("pypdf")
    return "".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(content)).pages)


def test_the_legacy_route_refuses_approval_and_bypasses_nothing(client, db):
    """Was (M4 KNOWN GAP): a REVIEWED draft alone approved the case, without C12."""
    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    assert set_status(client, case_id, "REVIEWED").status_code == 200
    before = stored_state(db, case_id)

    response = set_status(client, case_id, "APPROVED")

    assert (response.status_code, response.json()) == (400, {"detail": LEGACY_APPROVAL_RETIRED_MESSAGE})
    assert stored_state(db, case_id) == before
    assert preview(client, case_id)["approved"] is False
    # Field approval is still open, and is the only way to approve
    decide_all(client, case_id)
    assert approve(client, case_id).status_code == 201
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).count() == 1


@pytest.mark.parametrize("draft_status", ["DRAFT", "REVIEWED", "REJECTED"])
def test_the_legacy_route_refuses_approval_whatever_the_draft_state(client, db, draft_status):
    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    for step in {"DRAFT": [], "REVIEWED": ["REVIEWED"], "REJECTED": ["REVIEWED", "REJECTED"]}[draft_status]:
        assert set_status(client, case_id, step).status_code == 200
    before = stored_state(db, case_id)

    assert set_status(client, case_id, "APPROVED").status_code == 400
    assert stored_state(db, case_id) == before


def test_the_legacy_route_still_reviews_rejects_and_returns_to_draft(client, db):
    """Its non-approval workflow is kept (the frontend uses it for the draft)."""
    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    for status in ("REVIEWED", "DRAFT", "REVIEWED", "REJECTED", "DRAFT"):
        response = set_status(client, case_id, status)
        assert response.status_code == 200 and response.json()["new_status"] == status


def test_a_case_approved_by_the_legacy_route_stays_final_but_gets_no_pdf(client, db, legacy_approved_case):
    """Approved before M5: final, no snapshot, and never printed from its draft."""
    case_id = legacy_approved_case
    before = stored_state(db, case_id)
    for operation in sorted(PROHIBITED_ON_APPROVED):
        assert PROHIBITED_ON_APPROVED[operation](client, case_id).status_code == 400, operation
    assert approve(client, case_id, sha="0" * 64).json() == {"detail": APPROVED_CASE_MESSAGE}
    assert client.get(f"/api/fields/{case_id}/snapshot").status_code == 404
    pdf = client.get(f"/api/pdf/generate/{case_id}")
    assert (pdf.status_code, pdf.json()) == (409, {"detail": NO_SNAPSHOT_MESSAGE})
    assert stored_state(db, case_id) == before


@pytest.mark.parametrize("target", ["case", "draft"])
def test_the_models_refuse_an_approval_without_a_snapshot(db, target):
    """The domain boundary (models.APPROVAL_INVARIANT): no code path can approve otherwise."""
    case_id = make_case(db, FULL)
    if target == "draft":
        db.add(FIRDraft(case_id=case_id, content="Synthetic draft.", status=CaseStatusEnum.DRAFT))
        db.commit()
        row = db.query(FIRDraft).filter(FIRDraft.case_id == case_id).one()
    else:
        row = db.query(Case).filter(Case.id == case_id).one()
    row.status = CaseStatusEnum.APPROVED
    with pytest.raises(ApprovalInvariantError):
        db.commit()
    db.rollback()
    db.expire_all()
    assert db.query(Case).filter(Case.id == case_id).one().status != CaseStatusEnum.APPROVED
    assert db.query(AuditEvent).filter(AuditEvent.case_id == case_id).count() == 0


def test_a_new_case_cannot_be_created_approved(db):
    db.add(Case(language=LanguageEnum("en"), status=CaseStatusEnum.APPROVED))
    with pytest.raises(ApprovalInvariantError):
        db.commit()
    db.rollback()


def test_pdf_generation_failure_does_not_reverse_an_approval(client, db, field_approved_case, monkeypatch):
    from services.pdf_service import pdf_service

    def broken(**kwargs):
        raise RuntimeError("synthetic renderer failure")
    monkeypatch.setattr(pdf_service, "generate_pdf", broken)
    before = stored_state(db, field_approved_case)
    response = client.get(f"/api/pdf/generate/{field_approved_case}")
    assert response.status_code == 500 and "synthetic" not in response.text
    assert stored_state(db, field_approved_case) == before
    assert client.get(f"/api/fields/{field_approved_case}/snapshot").status_code == 200


# ======================================================== 3. the invariants M4 recorded as strict xfails

def test_every_approved_case_has_a_snapshot_and_an_approval_event(client, db):
    """Was a strict xfail (M4): the legacy route approved without either."""
    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    assert set_status(client, case_id, "REVIEWED").status_code == 200
    assert set_status(client, case_id, "APPROVED").status_code == 400   # the old path
    decide_all(client, case_id)
    assert approve(client, case_id).status_code == 201                  # the only path
    db.expire_all()
    assert db.query(Case).filter(Case.id == case_id).one().status == CaseStatusEnum.APPROVED
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).count() == 1
    assert db.query(AuditEvent).filter(AuditEvent.case_id == case_id,
                                       AuditEvent.action == "approval.approved").count() == 1


def test_the_pdf_of_a_field_approved_case_is_rendered_from_its_snapshot(client, db):
    """Was a strict xfail (M4): no draft meant no PDF, and a draft was printed instead."""
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    assert approve(client, case_id).status_code == 201
    snapshot = client.get(f"/api/fields/{case_id}/snapshot").json()
    pdf = client.get(f"/api/pdf/generate/{case_id}")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["x-casesync-document"] == "approved-snapshot"
    assert pdf.headers["x-casesync-snapshot-id"] == snapshot["snapshot_id"]
    text_ = pdf_text(pdf.content)
    assert snapshot["snapshot_id"] in text_ and snapshot["content_sha256"] in text_
    assert re.search(r"Status:\s*APPROVED", text_)
