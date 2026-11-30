"""
End-to-end FIR workflow through the public HTTP API, C12 approval path.

One case is driven from registration to the immutable FIR snapshot:

  register -> upload a real WAV (real ffprobe check, real ffmpeg conversion)
  -> background processing (speech-to-text fails once with asr_timeout,
     then a retry succeeds) -> transcript v1 -> C10 extraction -> C11
  assembly -> C12 decisions -> transcript correction (v2) -> re-extraction
  -> needs_review / reconfirm -> every required field decided -> approval
  preview hash -> a refused stale hash -> approval -> snapshot (hash
  verified) -> audit trail -> post-approval immutability -> the approved
  PDF rendered from the snapshot (M5) and its retrieval -> a second officer:
  not assigned (the case does not exist for them), then assigned by the
  owner (audited), reading the approved case and its PDF but changing
  nothing -> the legacy draft route refusing approval of another case.

Mocked boundary (the only one): the speech-to-text engine
(tests/asr_fakes.install_fake_asr). Its transcription is built by the real
services/asr/assembly.py. Everything else is the application's own code:
upload intake and storage, ffprobe/ffmpeg, the pipeline and its state
machine, C10 extraction (rules only: conftest disables the NER model, whose
real-model behaviour is tests/test_ner_golden_integration.py), C11
verification and assembly, C12 field review and approval, the audit log,
the snapshot and the PDF routes.

The PDF of a field-approved case is rendered from its verified snapshot
(routes/pdf.py; the M4 gap recorded as a strict xfail is closed, see
tests/test_approval_route_security.py and tests/test_snapshot_pdf.py).

Synthetic, fictional data only, on the isolated test database and folders.
"""

import hashlib
import json
import os
import shutil
import subprocess
from uuid import UUID

import pytest

from conftest import INTAKE_FORM
from core.config import settings
from models.models import AuditEvent, FieldDecision, FIRSnapshot
from services.asr.errors import AsrTimeoutError
from test_field_approval import decide_all, preview
from test_fields_api import NAME, PHONE, TIME, decide, field_of, state_of

FFMPEG, FFPROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")
pytestmark = [
    pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg/ffprobe not installed"),
    pytest.mark.real_audio_check, pytest.mark.real_audio_conversion,
]

REGISTRATION = {"complainant_name": "Asha Verma", "police_station": "Lakeview P.S."}
SPOKEN = ("My name is Asha Verma. My phone number is 9876543210. On 3 March 2026 at 9:30 PM my "
          "phone was stolen near Lakeview Market.")
CORRECTED = ("Statement recorded. My name is Asha Verma. My phone number is 9876543210. On 3 March "
             "2026 at 10:15 PM my phone was stolen near Lakeview Market.")
APPROVED = "This case is approved and can no longer be changed."


@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    """A real 2-second WAV tone, made by ffmpeg."""
    path = tmp_path_factory.mktemp("e2e-audio") / "statement.wav"
    subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=2", str(path)], check=True, timeout=120)
    return path.read_bytes()


@pytest.fixture()
def speech(monkeypatch):
    """The mocked engine: a timeout on the first call, then the statement."""
    from asr_fakes import install_fake_asr

    calls = []

    async def transcribe(path, language=None):
        assert os.path.isfile(path) and path.endswith(".wav")
        calls.append((path, language))
        if len(calls) == 1:
            raise AsrTimeoutError()
        return SPOKEN
    install_fake_asr(monkeypatch, transcribe)
    return calls


def _audits(db, case_id):
    db.expire_all()
    return [e.action for e in db.query(AuditEvent).filter(AuditEvent.case_id == UUID(str(case_id)))
            .order_by(AuditEvent.occurred_at, AuditEvent.id)]


def _evidence_is_exact(state, text):
    for section in state["sections"]:
        for field in section["fields"]:
            for item in [c["evidence"] for c in field["candidates"]]:
                assert text[item["start"]:item["end"]] == item["quote"], (field["field_id"], item)


def test_e2e_registration_to_immutable_snapshot(client, db, speech, recording, test_officer_id,
                                                officer_client):
    # --- Registration and upload: the stored recording is exactly the bytes sent
    registered = client.post("/api/review/cases", json=REGISTRATION)
    assert registered.status_code == 201
    case_id = registered.json()["id"]
    cid = UUID(case_id)
    upload = client.post(f"/api/upload/audio/{case_id}", data=INTAKE_FORM,
                         files={"file": ("statement.wav", recording, "audio/wav")})
    assert upload.status_code == 202 and upload.json()["processing_status"] == "queued"
    detail = client.get(f"/api/review/case/{case_id}").json()["case"]
    assert detail["audio_sha256"] == hashlib.sha256(recording).hexdigest()
    stored = os.path.join(settings.UPLOAD_DIR, f"{case_id}.wav")
    assert open(stored, "rb").read() == recording
    assert 1.9 <= detail["audio_duration_seconds"] <= 2.1

    # --- Processing: the engine timed out; nothing was transcribed; retry succeeds
    status = client.get(f"/api/cases/{case_id}/processing").json()
    assert (status["processing_status"], status["processing_error_code"]) == ("failed", "asr_timeout")
    assert client.get(f"/api/upload/transcript/{case_id}").status_code == 404
    assert client.post(f"/api/cases/{case_id}/retry").status_code == 202
    assert client.get(f"/api/cases/{case_id}/processing").json()["processing_status"] == "ready"
    assert len(speech) == 2 and speech[1][1] == "en"
    assert client.post(f"/api/cases/{case_id}/retry").status_code == 409   # only a failed case

    v1 = client.get(f"/api/upload/transcript/{case_id}").json()
    assert (v1["text"], v1["version_number"], v1["case_id"]) == (SPOKEN, 1, case_id)

    # --- C10/C11: fields with candidates whose evidence is exact v1 text
    state = state_of(client, case_id)
    assert state["state"] == "ok" and state["transcript_id"] == v1["id"] and state["transcript_version"] == 1
    _evidence_is_exact(state, SPOKEN)
    name = field_of(state, NAME)["candidates"][0]
    assert (name["value"], name["evidence"]["quote"]) == ("Asha Verma", "Asha Verma")
    time_v1 = field_of(state, TIME)["candidates"][0]
    assert time_v1["value"] == "21:30"

    # --- C12 decision on v1; a stale expected_revision is refused and writes nothing
    accepted = decide(client, case_id, NAME, "accept", state, candidate_id=name["candidate_id"])
    assert accepted.status_code == 201, accepted.text
    stale = decide(client, case_id, NAME, "accept", state, candidate_id=name["candidate_id"])
    assert stale.status_code == 409
    assert db.query(FieldDecision).filter(FieldDecision.case_id == cid).count() == 1

    # --- Transcript correction (v2): extraction is stale until re-extracted
    corrected = client.put(f"/api/upload/transcript/{case_id}", data={
        "text": CORRECTED, "base_version": 1, "author_label": "Synthetic Desk 1",
        "reason": "The time was misheard."})
    assert corrected.status_code == 200 and corrected.json()["version_number"] == 2
    v2_id = corrected.json()["id"]
    assert state_of(client, case_id)["state"] != "ok"
    reextracted = client.post(f"/api/fields/{case_id}/reextract")
    assert reextracted.status_code == 200, reextracted.text
    state = state_of(client, case_id)
    assert state["state"] == "ok" and state["transcript_id"] == v2_id and state["transcript_version"] == 2
    _evidence_is_exact(state, CORRECTED)
    time_v2 = field_of(state, TIME)["candidates"][0]
    assert time_v2["value"] == "22:15" and time_v2["candidate_id"] != time_v1["candidate_id"]
    # The v1 decision is kept, but flagged; it blocks approval until reconfirmed
    name_field = field_of(state, NAME)
    assert name_field["decision"]["validity"] == "needs_review"
    assert NAME in {u["field_id"] for u in state["approval"]["undecided"]}
    start = CORRECTED.index("Asha Verma")
    reconfirmed = decide(client, case_id, NAME, "reconfirm", state,
                         evidence={"start": start, "end": start + 10, "quote": "Asha Verma"})
    assert reconfirmed.status_code == 201, reconfirmed.text

    # --- Approval readiness: blocked until every required field is decided
    blocked = preview(client, case_id)
    assert blocked["ready"] is False and blocked["blocked_by"]
    early = client.post(f"/api/fields/{case_id}/approve",
                        json={"content_sha256": blocked["content_sha256"] or "0" * 64})
    assert early.status_code == 422, early.text           # not ready: names the blocking fields
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == cid).first() is None
    decide_all(client, case_id)
    ready = preview(client, case_id)
    assert ready["ready"] is True and not ready["blocked_by"]

    # A hash that is not the reviewed content is refused (and audited once)
    wrong = client.post(f"/api/fields/{case_id}/approve", json={"content_sha256": "0" * 64})
    assert wrong.status_code == 409
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == cid).first() is None

    # --- Approval: snapshot, status and audit event together
    approved = client.post(f"/api/fields/{case_id}/approve", json={"content_sha256": ready["content_sha256"]})
    assert approved.status_code == 201, approved.text
    body = approved.json()
    assert body["content_sha256"] == ready["content_sha256"]
    assert body["approved_by"]["id"] == str(test_officer_id)

    snapshot = client.get(f"/api/fields/{case_id}/snapshot")
    assert snapshot.status_code == 200
    row = db.query(FIRSnapshot).filter(FIRSnapshot.case_id == cid).one()
    assert hashlib.sha256(row.payload.encode("utf-8")).hexdigest() == row.content_sha256 == ready["content_sha256"]
    payload = json.loads(row.payload)
    assert payload["transcript"]["id"] == v2_id and payload["transcript"]["version_number"] == 2
    assert payload["transcript"]["text_sha256"] == hashlib.sha256(CORRECTED.encode("utf-8")).hexdigest()
    fields = {f["field_id"]: f for f in payload["fields"]}
    assert len(fields) == 51
    assert fields[NAME]["value"] == "Asha Verma" and fields[NAME]["decision"]["action"] == "reconfirm"
    assert fields[TIME]["value"] == "22:15"
    for field in fields.values():
        if field["evidence"]:
            assert CORRECTED[field["evidence"]["start"]:field["evidence"]["end"]] == field["evidence"]["quote"]
    assert client.get(f"/api/review/case/{case_id}").json()["case"]["status"] == "APPROVED"

    # --- Audit trail: one event per decision, the re-extraction, the refusals, the approval
    actions = _audits(db, case_id)
    decisions = db.query(FieldDecision).filter(FieldDecision.case_id == cid).count()
    assert sum(a.startswith("field.") for a in actions) == decisions
    assert actions.count("extraction.rerun") == 1
    assert actions.count("approval.approved") == 1 and actions[-1] == "approval.approved"
    assert actions.count("approval.refused") == 2          # not ready, then the wrong hash
    audit_text = json.dumps([e.details for e in db.query(AuditEvent).filter(AuditEvent.case_id == cid)])
    for secret in ("Asha Verma", "9876543210", "Lakeview"):
        assert secret not in audit_text

    # --- After approval nothing the snapshot rests on can change
    state = state_of(client, case_id)
    assert decide(client, case_id, TIME, "not_stated", state).status_code == 400
    assert client.post(f"/api/fields/{case_id}/reextract").status_code == 400
    assert client.put(f"/api/upload/transcript/{case_id}", data={
        "text": "Changed.", "base_version": 2, "author_label": "X", "reason": "late"}).status_code == 400
    # The legacy draft route has no draft to act on here (C12 approval does not create one)
    assert client.put(f"/api/review/status/{case_id}", json={"status": "DRAFT"}).status_code == 404
    assert client.post(f"/api/fields/{case_id}/approve",
                       json={"content_sha256": ready["content_sha256"]}).json() == {"detail": APPROVED}
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 400
    assert client.delete(f"/api/review/case/{case_id}").status_code == 400
    assert client.post(f"/api/cases/{case_id}/retry").status_code == 400
    db.expire_all()
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == cid).one().payload == row.payload
    assert client.get(f"/api/fields/{case_id}/snapshot").json() == snapshot.json()
    assert _audits(db, case_id) == actions                  # refused changes are not audited as changes

    # --- The approved PDF: rendered from the verified snapshot, never a draft
    pdf = client.get(f"/api/pdf/generate/{case_id}")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["x-casesync-document"] == "approved-snapshot"
    assert pdf.headers["x-casesync-snapshot-id"] == snapshot.json()["snapshot_id"]
    assert pdf.headers["x-casesync-content-sha256"] == row.content_sha256
    filename = pdf.headers["content-disposition"].split("filename=")[1]
    stored_pdf = os.path.join(settings.PDF_OUTPUT_DIR, filename)
    assert open(stored_pdf, "rb").read() == pdf.content     # the retrieved file is the generated one
    pypdf = pytest.importorskip("pypdf")
    import io
    pdf_text = "".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf.content)).pages)
    assert row.content_sha256 in pdf_text and "22:15" in pdf_text and "Asha Verma" in pdf_text
    assert "NOT AN APPROVED FIR" not in pdf_text
    assert _audits(db, case_id) == actions                  # generating a PDF writes nothing

    # --- A second officer: the case does not exist for them until assigned
    second = officer_client("E2E-SECOND", "Second Officer")
    for method, url in (("GET", f"/api/review/case/{case_id}"), ("GET", f"/api/fields/{case_id}"),
                        ("GET", f"/api/pdf/generate/{case_id}"),
                        ("POST", f"/api/fields/{case_id}/reextract")):
        response = second.request(method, url)
        assert (response.status_code, response.json()) == (404, {"detail": "Case not found"}), url
    assert case_id not in {c["id"] for c in second.get("/api/review/cases").json()["cases"]}
    # The owner cannot assign anyone to an approved case through the API (final);
    # an operator does it (manage_officers.py assign-case), audited
    assert client.post(f"/api/cases/{case_id}/officers",
                       json={"badge_id": "E2E-SECOND"}).status_code == 400
    import manage_officers
    assert manage_officers.main(["assign-case", "--case", case_id, "--owner", "E2E-SECOND",
                                 "--authorised-by", "TEST-0001"]) == 0
    assert _audits(db, case_id)[-1] == "case.owner_transferred"
    assert client.get(f"/api/review/case/{case_id}").status_code == 404   # the previous owner
    assert second.get(f"/api/fields/{case_id}/snapshot").json() == snapshot.json()
    assert second.get(f"/api/pdf/generate/{case_id}").status_code == 200
    late = second.post(f"/api/fields/{case_id}/approve", json={"content_sha256": ready["content_sha256"]})
    assert late.json() == {"detail": APPROVED}
    db.expire_all()
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == cid).one().payload == row.payload


def test_e2e_the_legacy_draft_route_cannot_approve(client, db):
    """The frontend's former approval path: refused; field approval is the only one."""
    from test_fields_api import FULL, make_case

    case_id = make_case(db, FULL)
    assert client.post(f"/api/fir/generate/{case_id}").status_code == 200
    assert client.put(f"/api/review/status/{case_id}", json={"status": "REVIEWED"}).status_code == 200
    refused = client.put(f"/api/review/status/{case_id}", json={"status": "APPROVED"})
    assert refused.status_code == 400
    assert db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case_id).first() is None
    assert client.get(f"/api/review/case/{case_id}").json()["case"]["status"] == "REVIEWED"
    assert _audits(db, case_id) == []
