"""
Snapshot-backed PDF (M5): GET /api/pdf/generate/{case_id} chooses its source.

- A case that is not approved: its FIR draft, headed as a draft
  (routes/pdf.DRAFT_BANNER), never with an approval block.
- A case approved through C12: its immutable FIRSnapshot, after the
  snapshot passes its integrity check, with the approval block, the snapshot
  id and SHA-256. The draft is never read.
- Approved without a valid snapshot (none, or one failing its check):
  refused with 409, nothing rendered, nothing changed.
- A rendering failure leaves the approval and the snapshot as they are.

The D4 renderer (services/pdf_service.generate_pdf) is not changed; these
tests capture what it is given and also read the produced PDFs back.
All data is synthetic, on the isolated test database.
"""

import hashlib
import io
import json
import re

import pytest
from sqlalchemy import text

from models.models import AuditEvent, Case, CaseStatusEnum, FIRDraft, FIRSnapshot
from routes.pdf import DRAFT_BANNER, INVALID_SNAPSHOT_MESSAGE, NO_SNAPSHOT_MESSAGE
from services import field_review, snapshot_document
from services.field_review import build_snapshot_payload, load_context
from services.pdf_service import pdf_service
from test_field_approval import approve, decide_all
from test_fields_api import FULL, NAME, PHONE, make_case

pypdf = pytest.importorskip("pypdf")
STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC")


def pdf_text(content):
    return "".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(content)).pages)


@pytest.fixture()
def captured(monkeypatch):
    """What the route hands the D4 renderer (the renderer itself still runs)."""
    calls = []
    original = pdf_service.generate_pdf

    def generate(*args, **kwargs):
        calls.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(pdf_service, "generate_pdf", generate)
    return calls


def field_approved(db, client, with_draft=False):
    case_id = make_case(db, FULL)
    if with_draft:
        assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    decide_all(client, case_id)
    response = approve(client, case_id)
    assert response.status_code == 201, response.text
    return case_id


def stored(db, case_id):
    db.expire_all()
    case = db.get(Case, case_id)
    draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_id).one_or_none()
    snapshot = db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).one_or_none()
    return (case.status, draft and (draft.content, draft.status),
            snapshot and (snapshot.id, snapshot.payload, snapshot.content_sha256),
            db.query(AuditEvent).filter(AuditEvent.case_id == case_id).count())


# ----------------------------------------------------------------- 1. draft PDF

def test_draft_pdf_still_works_and_is_marked_as_a_draft(client, db, captured):
    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200

    response = client.get(f"/api/pdf/generate/{case_id}")

    assert response.status_code == 200 and response.content.startswith(b"%PDF")
    assert response.headers["x-casesync-document"] == "draft"
    assert "x-casesync-snapshot-id" not in response.headers
    kwargs = captured[-1]
    assert kwargs["status"] == CaseStatusEnum.DRAFT
    assert kwargs["fir_content"].startswith(DRAFT_BANNER.format(status="DRAFT") + "\n")
    body = pdf_text(response.content)
    assert "NOT AN APPROVED FIR" in body
    assert "Approved by" not in body and "Status: APPROVED" not in body


# ----------------------------------------------------------------- 2./3. snapshot PDF

def test_a_field_approved_case_gets_its_snapshot_as_the_pdf(client, db, captured):
    case_id = field_approved(db, client)
    snapshot = client.get(f"/api/fields/{case_id}/snapshot").json()

    response = client.get(f"/api/pdf/generate/{case_id}")

    assert response.status_code == 200 and response.content.startswith(b"%PDF")
    assert response.headers["x-casesync-document"] == "approved-snapshot"
    assert response.headers["x-casesync-snapshot-id"] == snapshot["snapshot_id"]
    assert response.headers["x-casesync-content-sha256"] == snapshot["content_sha256"]
    kwargs = captured[-1]
    assert kwargs["fir_content"] == snapshot_document.render(snapshot)
    assert kwargs["status"] == CaseStatusEnum.APPROVED
    assert kwargs["approved_by"] == snapshot["approved_by"]["label"]
    body = pdf_text(response.content)
    assert re.search(r"Status:\s*APPROVED", body)
    assert snapshot["approved_by"]["label"] in body
    assert snapshot["snapshot_id"] in body and snapshot["content_sha256"] in body
    assert "NOT AN APPROVED FIR" not in body


def test_every_snapshot_value_and_nothing_else_is_printed(client, db):
    case_id = field_approved(db, client)
    snapshot = client.get(f"/api/fields/{case_id}/snapshot").json()
    document = snapshot_document.render(snapshot)

    fields = snapshot["payload"]["fields"]
    assert len(fields) == 51
    for field in fields:
        prefix = f"{field['item']} {field['label']}: "
        line = next(line for line in document.split("\n") if line.startswith(prefix))
        value = line[len(prefix):]
        if field["value"] is None:
            assert value in (snapshot_document.NOT_STATED_TEXT, snapshot_document.NOT_DECIDED_TEXT)
        else:
            assert value == snapshot_document._value_text(field)
    decided = {f["field_id"]: f["value"] for f in fields}
    assert decided[NAME] == "Asha Verma" and f": {decided[NAME]}" in document
    assert decided[PHONE] in document


def test_the_pdf_uses_the_snapshot_even_when_the_draft_differs(client, db, captured):
    """A draft generated before approval, then altered behind the lock: never printed."""
    case_id = field_approved(db, client, with_draft=True)
    db.execute(text("UPDATE fir_drafts SET content = 'MUTATED DRAFT TEXT Zebra Quokka' WHERE case_id = :id"),
               {"id": case_id.hex})
    db.commit()

    response = client.get(f"/api/pdf/generate/{case_id}")

    assert response.status_code == 200
    assert "MUTATED" not in captured[-1]["fir_content"]
    assert "Zebra" not in pdf_text(response.content)
    assert response.headers["x-casesync-document"] == "approved-snapshot"


def test_draft_changes_after_approval_do_not_change_the_approved_pdf(client, db):
    case_id = field_approved(db, client, with_draft=True)
    first = pdf_text(client.get(f"/api/pdf/generate/{case_id}").content)
    # Every route refuses changes to an approved case; a change made behind the lock
    db.execute(text("UPDATE fir_drafts SET content = 'Something else entirely' WHERE case_id = :id"),
               {"id": case_id.hex})
    db.commit()
    second = pdf_text(client.get(f"/api/pdf/generate/{case_id}").content)
    assert STAMP.sub("<t>", first) == STAMP.sub("<t>", second)


def test_repeated_generation_from_one_snapshot_is_consistent(client, db, captured):
    case_id = field_approved(db, client)
    texts = []
    for _ in range(3):
        response = client.get(f"/api/pdf/generate/{case_id}")
        assert response.status_code == 200
        texts.append(STAMP.sub("<generated>", pdf_text(response.content)))
    # Identical input to the renderer every time; the output differs only in
    # the renderer's own generation time (D4)
    assert len({json.dumps(call, default=str, sort_keys=True) for call in captured}) == 1
    assert len(set(texts)) == 1


# ----------------------------------------------------------------- 4./5. refusals

def _store_snapshot(db, case_id, officer_id, *, wrong_hash=False):
    """A snapshot written directly, as approval writes it (optionally with a hash that does not match)."""
    ctx = load_context(db, case_id)
    payload_text = field_review.snapshot_canonical_json(build_snapshot_payload(db, ctx))
    digest = "0" * 64 if wrong_hash else hashlib.sha256(payload_text.encode("utf-8")).hexdigest()
    db.add(FIRSnapshot(case_id=case_id, payload=payload_text, content_sha256=digest,
                       source_transcript_id=ctx.transcript.id, extractor_version=ctx.extractor_version,
                       catalogue_version=field_review.CATALOGUE_VERSION,
                       approved_by_officer_id=officer_id))
    db.commit()


def test_a_snapshot_hash_mismatch_prevents_rendering(client, db, captured, test_officer_id, caplog):
    case_id = make_case(db, FULL)
    decide_all(client, case_id)
    _store_snapshot(db, case_id, test_officer_id, wrong_hash=True)
    before = stored(db, case_id)

    response = client.get(f"/api/pdf/generate/{case_id}")

    assert (response.status_code, response.json()) == (409, {"detail": INVALID_SNAPSHOT_MESSAGE})
    assert captured == []
    assert stored(db, case_id) == before            # approval state untouched
    assert "Asha" not in response.text and "Asha" not in caplog.text


def test_a_snapshot_whose_hash_check_fails_at_read_time_is_refused(client, db, captured, monkeypatch):
    case_id = field_approved(db, client)
    monkeypatch.setattr(field_review, "sha256_text", lambda value: "0" * 64)

    response = client.get(f"/api/pdf/generate/{case_id}")

    assert (response.status_code, response.json()) == (409, {"detail": INVALID_SNAPSHOT_MESSAGE})
    assert captured == []


@pytest.mark.parametrize("draft_approved", [True, False])
def test_an_approved_case_without_a_snapshot_is_refused_never_drafted(client, db, captured, draft_approved):
    from conftest import legacy_approve

    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    legacy_approve(case_id, draft=draft_approved, approved_by="Legacy (L-1)")
    before = stored(db, case_id)

    response = client.get(f"/api/pdf/generate/{case_id}")

    assert (response.status_code, response.json()) == (409, {"detail": NO_SNAPSHOT_MESSAGE})
    assert captured == []
    assert stored(db, case_id) == before


def test_a_field_approved_case_without_a_draft_gets_a_pdf(client, db):
    """M4 found such a case could never have a PDF."""
    case_id = field_approved(db, client)
    assert db.query(FIRDraft).filter(FIRDraft.case_id == case_id).count() == 0
    assert client.get(f"/api/pdf/generate/{case_id}").status_code == 200


# ----------------------------------------------------------------- 6. failures keep the approval

@pytest.mark.parametrize("failure", ["unexpected", "layout"])
def test_a_rendering_failure_preserves_the_approval_and_the_snapshot(client, db, monkeypatch, failure, caplog):
    from services.pdf_layout_compat import LayoutContentError

    case_id = field_approved(db, client)
    before = stored(db, case_id)

    def broken(**kwargs):
        if failure == "layout":
            raise LayoutContentError("synthetic")
        raise RuntimeError("synthetic renderer failure with Asha Verma")

    monkeypatch.setattr(pdf_service, "generate_pdf", broken)
    response = client.get(f"/api/pdf/generate/{case_id}")

    assert response.status_code == (422 if failure == "layout" else 500)
    assert "Asha" not in response.text and "Asha" not in caplog.text
    assert stored(db, case_id) == before
    assert before[0] == CaseStatusEnum.APPROVED
    assert client.get(f"/api/fields/{case_id}/snapshot").status_code == 200
    monkeypatch.undo()
    assert client.get(f"/api/pdf/generate/{case_id}").status_code == 200


def test_generating_the_approved_pdf_writes_nothing(client, db):
    case_id = field_approved(db, client)
    before = stored(db, case_id)
    for _ in range(2):
        assert client.get(f"/api/pdf/generate/{case_id}").status_code == 200
    assert stored(db, case_id) == before
