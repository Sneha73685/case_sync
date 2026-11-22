"""
D3: approval status, approver and approval time on an approved FIR's PDF.

- ``fir_drafts.approved_at`` (0008_approval_time) is the server time (naive
  UTC) of the transition to APPROVED. Only that transition writes it; it is
  NULL for drafts that are not approved and for drafts approved before it was
  recorded. The API returns it as UTC with "Z".
- The PDF of a draft whose own status is APPROVED has an approval block right
  after the Case ID line (Status, Approved by, Approved at; "Not recorded"
  when a value is missing) and omits a line of the draft text only when it is
  exactly one of the template draft notices. Every other status gives the
  draft document unchanged. The case status never decides this.
- Generating a PDF reads the draft and changes nothing stored.

The checks read the document structure the renderer builds and build real
PDFs into the temporary PDF directory of the test run. All data is synthetic.
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from reportlab.platypus import Paragraph

from conftest import TEST_OFFICER_LABEL, officer_label
from core.timeutils import utc_now
from models.models import Case, CaseStatusEnum, FIRDraft
from schemas.schemas import FIRDraftResponse
from services.fir_service import fir_service
from services.pdf_service import DRAFT_NOTICE_LINES, FONT_BOLD, FONT_REGULAR, pdf_service

CASE_ID = "11111111-2222-3333-4444-555555555555"
EN_NOTICE = "DRAFT - SYSTEM-GENERATED FROM AUDIO TRANSCRIPT. REQUIRES OFFICER VERIFICATION."
HI_NOTICE = "प्रारूप - ऑडियो प्रतिलेख से प्रणाली द्वारा निर्मित। अधिकारी द्वारा सत्यापन आवश्यक।"
APPROVED_AT = datetime(2026, 11, 20, 4, 30, 15)  # naive UTC, as stored
APPROVED_AT_TEXT = "2026-11-20 04:30:15 UTC"
ENTITIES = {
    "person_names": ["Asha Verma"],
    "locations": ["Lakeview Market"],
    "dates": ["12/03/2026"],
    "incident": "Synthetic incident statement.",
}
HI_ENTITIES = {
    "person_names": ["कृष्णा त्रिपाठी"],
    "locations": ["लेकव्यू बाज़ार"],
    "dates": [],
    "incident": "मेरा फ़ोन चोरी हो गया। Synthetic statement.",
}


# ------------------------------------------------------------------ helpers

def draft(language="en", incident="Synthetic incident statement."):
    return fir_service.generate_fir_draft(
        case_id=CASE_ID,
        entities={"person_names": [], "locations": [], "dates": [], "incident": incident},
        language=language,
    )


def elements(content, language="en", **approval):
    return pdf_service._build_pdf_elements(content, CASE_ID, language, **approval)


def paragraphs(content, language="en", **approval):
    return [e for e in elements(content, language, **approval) if isinstance(e, Paragraph)]


def fingerprint(content, language="en", **approval):
    """The document structure: each element's type, and each paragraph's style and markup."""
    return [
        (type(e).__name__, e.style.name, e.text) if isinstance(e, Paragraph) else (type(e).__name__,)
        for e in elements(content, language, **approval)
    ]


def lines_of(paragraph):
    """Plain text of each line of a paragraph (its markup split at <br/>)."""
    return [Paragraph(part, paragraph.style).getPlainText() for part in paragraph.text.split("<br/>")]


def approval_block(content, language="en", **approval):
    """Lines of the paragraph right after the Case ID line, or None if it is not an approval block."""
    paras = paragraphs(content, language, **approval)
    index = next(i for i, p in enumerate(paras) if p.getPlainText().startswith("Case ID:"))
    following = paras[index + 1]
    lines = lines_of(following)
    return lines if lines[0].startswith("Status:") else None


def all_text(content, language="en", **approval):
    return "\n".join(p.getPlainText() for p in paragraphs(content, language, **approval))


def body_lines(content, language="en", **approval):
    """Every printed line of the draft text (body paragraphs, split at <br/>)."""
    out = []
    for p in paragraphs(content, language, **approval):
        if p.style.name in ("FIRBody", "SectionHeader"):
            out.extend(lines_of(p))
    return out


def approved(approved_by="Inspector Synthetic", approved_at=APPROVED_AT):
    return {"status": CaseStatusEnum.APPROVED, "approved_by": approved_by, "approved_at": approved_at}


def build_pdf(content, language="en", **approval):
    path = Path(pdf_service.generate_pdf(content, CASE_ID, language, **approval))
    try:
        data = path.read_bytes()
    finally:
        path.unlink()
    assert data.startswith(b"%PDF")
    return data


# Officers acting through the API in these tests, each a separate signed-in
# officer (conftest.officer_client). The server records the signed-in
# officer as "Name (BADGE)" (L(name)); the officer_name sent in the request
# body is ignored. Status changes made without one of these names are made
# by the default test officer.
BADGES = {
    "Synthetic Reviewer": "AP-REVIEWER",
    "Synthetic Approver": "AP-APPROVER",
    "Synthetic Rejecter": "AP-REJECTER",
    "Second Reviewer": "AP-REVIEWER-2",
    "समीक्षक": "AP-HI-REVIEWER",
    "निरीक्षक कृष्णा": "AP-HI-APPROVER",
}
_officer_client = None


def L(name):
    """The label the server records for the officer called ``name``."""
    return officer_label(BADGES[name], name)


@pytest.fixture(autouse=True)
def _acting_officers(officer_client):
    global _officer_client
    _officer_client = officer_client
    yield
    _officer_client = None


def set_status(client, case_id, status, officer_name="Synthetic Officer", notes=None):
    acting = client
    if officer_name in BADGES:
        acting = _officer_client(BADGES[officer_name], officer_name)
    body = {"status": status, "officer_name": officer_name}
    if notes is not None:
        body["notes"] = notes
    return acting.put(f"/api/review/status/{case_id}", json=body)


def draft_row(db, case_id):
    db.expire_all()
    return db.query(FIRDraft).filter(FIRDraft.case_id == case_id).one()


def case_row(db, case_id):
    db.expire_all()
    return db.query(Case).filter(Case.id == case_id).one()


def stored(db, case_id):
    """Every stored column of the case and its draft."""
    case, fir = case_row(db, case_id), draft_row(db, case_id)
    return (
        {c.name: getattr(case, c.key) for c in Case.__table__.columns},
        {c.name: getattr(fir, c.key) for c in FIRDraft.__table__.columns},
    )


@pytest.fixture()
def drafted(client, make_case):
    case = make_case(entities=ENTITIES)
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    return case


@pytest.fixture()
def reviewed(client, drafted):
    assert set_status(client, drafted.id, "REVIEWED", "Synthetic Reviewer").status_code == 200
    return drafted


@pytest.fixture()
def approved_case(client, reviewed):
    assert set_status(client, reviewed.id, "APPROVED", "Synthetic Approver").status_code == 200
    return reviewed


@pytest.fixture()
def captured(monkeypatch):
    """Records the arguments and built elements of every PDF generated through the service."""
    calls = []
    original_generate = pdf_service.generate_pdf
    original_build = pdf_service._build_pdf_elements

    def generate(*args, **kwargs):
        calls.append({"args": args, "kwargs": kwargs})
        return original_generate(*args, **kwargs)

    def build(*args, **kwargs):
        result = original_build(*args, **kwargs)
        calls[-1]["elements"] = list(result)  # doc.build consumes the list it is given
        return result

    monkeypatch.setattr(pdf_service, "generate_pdf", generate)
    monkeypatch.setattr(pdf_service, "_build_pdf_elements", build)
    return calls


def block_from(elements_list):
    paras = [e for e in elements_list if isinstance(e, Paragraph)]
    index = next(i for i, p in enumerate(paras) if p.getPlainText().startswith("Case ID:"))
    lines = lines_of(paras[index + 1])
    return lines if lines[0].startswith("Status:") else None


def text_from(elements_list):
    return "\n".join(e.getPlainText() for e in elements_list if isinstance(e, Paragraph))


# ============================================================ template notice lines

def test_notice_lines_are_exactly_the_template_lines():
    """DRAFT_NOTICE_LINES must follow services/fir_service.py character for character."""
    assert DRAFT_NOTICE_LINES == {EN_NOTICE, HI_NOTICE}
    assert EN_NOTICE in fir_service.english_template.split("\n")
    assert HI_NOTICE in fir_service.hindi_template.split("\n")
    assert EN_NOTICE in draft("en").split("\n")
    assert HI_NOTICE in draft("hi").split("\n")


# ============================================================ approval time: lifecycle

def test_approval_sets_approved_at_in_naive_utc(client, db, reviewed):
    before = utc_now()
    response = set_status(client, reviewed.id, "APPROVED", "Synthetic Approver")
    after = utc_now()

    assert response.status_code == 200
    fir = draft_row(db, reviewed.id)
    assert fir.approved_at is not None
    assert fir.approved_at.tzinfo is None  # stored as naive UTC (D1)
    assert before <= fir.approved_at <= after
    assert fir.approved_by == L("Synthetic Approver")
    assert fir.reviewed_by == L("Synthetic Reviewer")  # the review the approval rests on is kept


def test_approval_without_an_officer_name_records_the_time_and_the_signed_in_officer(
        client, db, reviewed, test_officer_id):
    """No name in the request: the approver is still the signed-in officer."""
    assert set_status(client, reviewed.id, "APPROVED", officer_name=None).status_code == 200

    fir = draft_row(db, reviewed.id)
    assert fir.approved_at is not None
    assert fir.approved_by == TEST_OFFICER_LABEL
    assert fir.approved_by_officer_id == test_officer_id


def test_api_returns_approved_at_as_utc_with_z(client, db, approved_case):
    body = client.get(f"/api/fir/draft/{approved_case.id}").json()
    stored_value = draft_row(db, approved_case.id).approved_at

    assert body["approved_at"].endswith("Z")
    parsed = datetime.fromisoformat(body["approved_at"].replace("Z", "+00:00"))
    assert parsed.replace(tzinfo=None) == stored_value  # the same instant, not shifted

    detail = client.get(f"/api/review/case/{approved_case.id}").json()
    assert detail["fir_draft"]["approved_at"] == body["approved_at"]


@pytest.mark.parametrize("mode", ["validation", "serialization"])
def test_approved_at_is_documented_as_date_time(mode):
    prop = FIRDraftResponse.model_json_schema(mode=mode)["properties"]["approved_at"]
    branches = prop.get("anyOf", [prop])
    assert {"type": "string", "format": "date-time"} in branches
    assert {"type": "null"} in branches


def test_unapproved_draft_returns_null(client, drafted):
    assert client.get(f"/api/fir/draft/{drafted.id}").json()["approved_at"] is None


def test_historical_approval_without_a_time_stays_null(client, db, reviewed):
    """A draft approved before the time was recorded: NULL, never filled in from another field."""
    fir = draft_row(db, reviewed.id)
    case = case_row(db, reviewed.id)  # loaded first: case_row expires pending changes
    fir.status = CaseStatusEnum.APPROVED
    fir.approved_by = "Historical Approver"
    case.status = CaseStatusEnum.APPROVED
    db.commit()

    body = client.get(f"/api/fir/draft/{reviewed.id}").json()
    assert body["approved_at"] is None
    assert body["status"] == "APPROVED"
    assert client.get(f"/api/pdf/generate/{reviewed.id}").status_code == 200
    assert draft_row(db, reviewed.id).approved_at is None


@pytest.mark.parametrize("path", [
    ["REVIEWED"],
    ["REVIEWED", "DRAFT"],
    ["REVIEWED", "REJECTED"],
    ["REVIEWED", "REJECTED", "DRAFT"],
    ["REVIEWED", "REJECTED", "DRAFT", "REVIEWED"],
])
def test_other_transitions_never_set_approved_at(client, db, drafted, path):
    for status in path:
        assert set_status(client, drafted.id, status, notes="Synthetic note.").status_code == 200
        assert draft_row(db, drafted.id).approved_at is None, status


def test_refused_approval_sets_nothing(client, db, drafted):
    """DRAFT cannot go straight to APPROVED: refused, and no time is recorded."""
    assert set_status(client, drafted.id, "APPROVED").status_code == 400
    fir = draft_row(db, drafted.id)
    assert (fir.approved_at, fir.approved_by) == (None, None)


def test_approval_after_an_earlier_rejection_records_this_approval(client, db, reviewed):
    assert set_status(client, reviewed.id, "REJECTED", "Synthetic Rejecter", "Synthetic reason.").status_code == 200
    assert set_status(client, reviewed.id, "DRAFT").status_code == 200
    assert set_status(client, reviewed.id, "REVIEWED", "Second Reviewer").status_code == 200
    before = utc_now()
    assert set_status(client, reviewed.id, "APPROVED", "Synthetic Approver").status_code == 200

    fir = draft_row(db, reviewed.id)
    assert fir.approved_at >= before
    assert (fir.approved_by, fir.reviewed_by, fir.rejected_by) == (
        L("Synthetic Approver"), L("Second Reviewer"), L("Synthetic Rejecter"))


def test_later_requests_never_change_approved_at(client, db, approved_case):
    first = draft_row(db, approved_case.id).approved_at
    case_id = approved_case.id

    requests = [
        client.put(f"/api/review/status/{case_id}", json={"status": "APPROVED", "officer_name": "Other"}),
        client.put(f"/api/review/status/{case_id}", json={"status": "DRAFT"}),
        client.put(f"/api/review/edit/{case_id}", json={"content": "Changed.", "officer_notes": "n"}),
        client.put(f"/api/fir/draft/{case_id}", json={"content": "Changed."}),
        client.post(f"/api/fir/regenerate/{case_id}"),
        client.get(f"/api/pdf/generate/{case_id}"),
        client.get(f"/api/fir/draft/{case_id}"),
        client.get(f"/api/review/case/{case_id}"),
    ]

    assert [r.status_code for r in requests[:5]] == [400, 400, 400, 400, 400]
    assert [r.status_code for r in requests[5:]] == [200, 200, 200]
    fir = draft_row(db, case_id)
    assert fir.approved_at == first
    assert fir.approved_by == L("Synthetic Approver")


# ============================================================ approved PDF content

@pytest.mark.parametrize("language", ["en", "hi"])
def test_approved_pdf_shows_status_approver_and_time_after_the_case_id(language):
    content = draft(language)

    block = approval_block(content, language, **approved())

    assert block == [
        "Status: APPROVED",
        "Approved by: Inspector Synthetic",
        f"Approved at: {APPROVED_AT_TEXT}",
    ]
    build_pdf(content, language, **approved())


@pytest.mark.parametrize("language", ["en", "hi"])
def test_approval_block_uses_the_shaped_body_font(language):
    paras = paragraphs(draft(language), language, **approved())
    block = next(p for p in paras if p.getPlainText().startswith("Status:"))

    assert block.style.name == "FIRBody"
    assert block.style.fontName in (FONT_REGULAR, FONT_BOLD)
    assert block.style.shaping


def test_status_may_be_given_as_the_enum_or_its_value():
    content = draft()
    assert approval_block(content, **approved()) == approval_block(
        content, status="APPROVED", approved_by="Inspector Synthetic", approved_at=APPROVED_AT)


@pytest.mark.parametrize("approved_by", [None, "", "   "])
def test_missing_approver_is_not_recorded(approved_by):
    block = approval_block(draft(), **approved(approved_by=approved_by))
    assert block[1] == "Approved by: Not recorded"
    assert block[2] == f"Approved at: {APPROVED_AT_TEXT}"


@pytest.mark.parametrize("language", ["en", "hi"])
def test_missing_approval_time_is_not_recorded_never_the_current_time(language, monkeypatch):
    import importlib
    module = importlib.import_module("services.pdf_service")
    monkeypatch.setattr(module, "utc_now", lambda: datetime(2031, 5, 6, 7, 8, 9))

    block = approval_block(draft(language), language, **approved(approved_at=None))

    assert block == ["Status: APPROVED", "Approved by: Inspector Synthetic", "Approved at: Not recorded"]


def test_both_missing():
    block = approval_block(draft(), **approved(approved_by=None, approved_at=None))
    assert block == ["Status: APPROVED", "Approved by: Not recorded", "Approved at: Not recorded"]


def test_aware_approval_time_is_shown_as_the_same_utc_instant():
    from datetime import timezone
    ist = timezone(timedelta(hours=5, minutes=30))
    aware = datetime(2026, 11, 20, 10, 0, 15, tzinfo=ist)

    block = approval_block(draft(), **approved(approved_at=aware))

    assert block[2] == f"Approved at: {APPROVED_AT_TEXT}"


@pytest.mark.parametrize("approver", [
    "<b>Bold</b> & 'single' \"double\" <br/> <font color='red'>x</font> &amp; &lt;",
    "</para><para>Injected",
    "A > B < C & D",
])
def test_approver_markup_is_printed_not_interpreted(approver):
    content = draft()

    block = approval_block(content, **approved(approved_by=approver))

    assert block[1] == f"Approved by: {approver}"
    assert len(block) == 3  # a <br/> in the name did not add a line
    build_pdf(content, **approved(approved_by=approver))


@pytest.mark.parametrize("language", ["en", "hi"])
def test_devanagari_approver_is_printed_in_full_with_the_bundled_font(language):
    approver = "निरीक्षक कृष्णा त्रिपाठी (Synthetic)"
    content = draft(language)

    block = approval_block(content, language, **approved(approved_by=approver))

    assert block[1] == f"Approved by: {approver}"
    data = build_pdf(content, language, **approved(approved_by=approver))
    assert b"Mukta-Regular" in data


def test_long_approver_is_not_truncated():
    approver = "Synthetic Officer " + "x" * 237  # 255 characters, the column's limit
    assert len(approver) == 255
    assert approval_block(draft(), **approved(approved_by=approver))[1] == f"Approved by: {approver}"


# ============================================================ draft notice suppression

@pytest.mark.parametrize("language,notice", [("en", EN_NOTICE), ("hi", HI_NOTICE)])
def test_approved_pdf_omits_exactly_the_template_notice_line(language, notice):
    content = draft(language, "First sentence.\nSecond sentence with पुलिस and INCIDENT.")

    printed = body_lines(content, language, **approved())
    unapproved = body_lines(content, language)

    block = approval_block(content, language, **approved())

    assert notice not in printed
    assert notice in unapproved
    # Every other line is still printed, in the same order; the only
    # additions are the three lines of the approval block
    assert [line for line in printed if line not in block] == [
        line for line in unapproved if line != notice]
    assert content.count(notice) == 1


def test_the_rest_of_the_draft_is_all_still_printed():
    content = draft("en", "Line one.\nLine two with [brackets] & <markup>.")
    text = all_text(content, **approved())
    flat = " ".join(text.split())

    for line in (l.strip() for l in content.split("\n")):
        if line and not pdf_service._is_rule(line) and line != EN_NOTICE:
            assert " ".join(line.split()) in flat, line
    assert "Entries in [square brackets] are not established facts." in text


@pytest.mark.parametrize("edited", [
    EN_NOTICE.lower(),
    EN_NOTICE + " ",
    " " + EN_NOTICE,
    EN_NOTICE + " Checked by desk officer.",
    "Note: " + EN_NOTICE,
    EN_NOTICE.replace("DRAFT", "Draft"),
    EN_NOTICE[:-1],
    "DRAFT - SYSTEM-GENERATED FROM AUDIO TRANSCRIPT.",
    "DRAFT",
    HI_NOTICE + " (संपादित)",
    HI_NOTICE.replace("।", "."),
])
def test_an_edited_notice_line_is_kept(edited):
    content = draft().replace(EN_NOTICE, edited)
    assert EN_NOTICE not in content.split("\n")

    printed = " ".join(all_text(content, **approved()).split())

    assert " ".join(edited.split()) in printed


def test_notice_text_inside_another_line_is_kept():
    statement = f"The complainant said: {EN_NOTICE} and left."
    content = draft("en", statement)

    printed = " ".join(all_text(content, **approved()).split())

    assert " ".join(statement.split()) in printed


def test_stored_content_string_is_not_modified():
    content = draft()
    copy = str(content)
    elements(content, **approved())
    build_pdf(content, **approved())
    assert content == copy


# ============================================================ unapproved PDFs

@pytest.mark.parametrize("language", ["en", "hi"])
@pytest.mark.parametrize("status", [None, CaseStatusEnum.DRAFT, CaseStatusEnum.REVIEWED,
                                    CaseStatusEnum.REJECTED, "DRAFT", "REVIEWED", "REJECTED"])
def test_unapproved_pdf_is_exactly_the_draft_document(language, status):
    """Same structure as before D3 (no approval arguments), even if approval values are passed."""
    content = draft(language)
    before_d3 = fingerprint(content, language)

    assert fingerprint(content, language, status=status) == before_d3
    assert fingerprint(content, language, status=status, approved_by="Stale Approver",
                       approved_at=APPROVED_AT) == before_d3
    assert approval_block(content, language, status=status, approved_by="Stale Approver",
                          approved_at=APPROVED_AT) is None
    notice = EN_NOTICE if language == "en" else HI_NOTICE
    assert notice in body_lines(content, language, status=status)
    text = all_text(content, language, status=status, approved_by="Stale Approver")
    assert "Approved by" not in text and "Stale Approver" not in text


def test_existing_service_callers_are_unchanged():
    """Positional arguments as before D3 still work and give the draft document."""
    data = build_pdf(draft(), "en")
    assert data.startswith(b"%PDF")
    path = Path(pdf_service.generate_pdf(draft(), CASE_ID, "en", "Synthetic Complainant"))
    path.unlink()


# ============================================================ the download route

def test_route_passes_the_drafts_own_status_and_approval(client, db, approved_case, captured):
    response = client.get(f"/api/pdf/generate/{approved_case.id}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert "attachment" in response.headers["content-disposition"]
    fir = draft_row(db, approved_case.id)
    kwargs = captured[-1]["kwargs"]
    assert kwargs["status"] == CaseStatusEnum.APPROVED
    assert kwargs["approved_by"] == L("Synthetic Approver")
    assert kwargs["approved_at"] == fir.approved_at
    block = block_from(captured[-1]["elements"])
    assert block[0] == "Status: APPROVED"
    assert block[1] == f"Approved by: {L('Synthetic Approver')}"
    assert block[2].endswith(" UTC") and "Not recorded" not in block[2]
    assert EN_NOTICE not in text_from(captured[-1]["elements"])


def test_route_for_a_hindi_approved_case(client, db, make_case, captured):
    case = make_case(language="hi", entities=HI_ENTITIES)
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    assert set_status(client, case.id, "REVIEWED", "समीक्षक").status_code == 200
    assert set_status(client, case.id, "APPROVED", "निरीक्षक कृष्णा").status_code == 200

    response = client.get(f"/api/pdf/generate/{case.id}")

    assert response.status_code == 200
    block = block_from(captured[-1]["elements"])
    assert block[:2] == ["Status: APPROVED", f"Approved by: {L('निरीक्षक कृष्णा')}"]
    assert HI_NOTICE not in text_from(captured[-1]["elements"])


@pytest.mark.parametrize("path", [[], ["REVIEWED"], ["REVIEWED", "REJECTED"]])
def test_route_for_unapproved_drafts_has_no_approval_block(client, drafted, captured, path):
    for status in path:
        assert set_status(client, drafted.id, status, notes="Synthetic note.").status_code == 200

    response = client.get(f"/api/pdf/generate/{drafted.id}")

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF")
    assert block_from(captured[-1]["elements"]) is None
    assert EN_NOTICE in text_from(captured[-1]["elements"])


def test_no_other_attribution_is_used_when_the_approver_is_missing(client, db, reviewed, captured):
    """
    Approved with no approver recorded (as a draft approved before sign-in
    existed may be): reviewer, rejecter and notes are never shown as the
    approver. An approval through the API always records the signed-in
    officer, so the missing approver is set up directly in the database.
    """
    assert set_status(client, reviewed.id, "REJECTED", "Synthetic Rejecter", "Synthetic reason.").status_code == 200
    assert set_status(client, reviewed.id, "DRAFT").status_code == 200
    assert set_status(client, reviewed.id, "REVIEWED", "Synthetic Reviewer").status_code == 200
    assert set_status(client, reviewed.id, "APPROVED", officer_name=None,
                      notes="Approval note by Synthetic Noter.").status_code == 200
    fir = draft_row(db, reviewed.id)
    fir.approved_by, fir.approved_by_officer_id = None, None
    db.commit()

    assert client.get(f"/api/pdf/generate/{reviewed.id}").status_code == 200

    block = block_from(captured[-1]["elements"])
    assert block[1] == "Approved by: Not recorded"
    for name in ("Synthetic Rejecter", "Synthetic Reviewer", "Synthetic Noter", TEST_OFFICER_LABEL):
        assert name not in " ".join(block)


def test_case_approved_but_draft_not_gives_the_draft_document(client, db, drafted, captured):
    case = case_row(db, drafted.id)
    case.status = CaseStatusEnum.APPROVED
    db.commit()

    assert client.get(f"/api/pdf/generate/{drafted.id}").status_code == 200

    assert block_from(captured[-1]["elements"]) is None
    assert EN_NOTICE in text_from(captured[-1]["elements"])
    # Neither status was changed to resolve the disagreement
    assert (case_row(db, drafted.id).status, draft_row(db, drafted.id).status) == (
        CaseStatusEnum.APPROVED, CaseStatusEnum.DRAFT)


def test_draft_approved_is_the_authority_even_if_the_case_disagrees(client, db, approved_case, captured):
    case = case_row(db, approved_case.id)
    case.status = CaseStatusEnum.REVIEWED
    db.commit()

    assert client.get(f"/api/pdf/generate/{approved_case.id}").status_code == 200

    assert block_from(captured[-1]["elements"])[0] == "Status: APPROVED"
    assert (case_row(db, approved_case.id).status, draft_row(db, approved_case.id).status) == (
        CaseStatusEnum.REVIEWED, CaseStatusEnum.APPROVED)


@pytest.mark.parametrize("fixture", ["drafted", "reviewed", "approved_case"])
def test_generating_a_pdf_changes_nothing_stored(client, db, request, fixture):
    case = request.getfixturevalue(fixture)
    before = stored(db, case.id)

    for _ in range(2):
        assert client.get(f"/api/pdf/generate/{case.id}").status_code == 200

    assert stored(db, case.id) == before


def test_generating_a_pdf_never_approves(client, db, reviewed):
    assert client.get(f"/api/pdf/generate/{reviewed.id}").status_code == 200

    fir = draft_row(db, reviewed.id)
    assert (fir.status, fir.approved_by, fir.approved_at) == (CaseStatusEnum.REVIEWED, None, None)
    assert case_row(db, reviewed.id).status == CaseStatusEnum.REVIEWED
