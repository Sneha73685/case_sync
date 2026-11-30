"""
PDF Generation Routes
Handles FIR PDF generation and download.
"""

import logging
import os
from uuid import UUID
from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from typing import Tuple

from database import get_db
from models.models import Case, FIRDraft, FIRSnapshot, Entity, CaseStatusEnum
from schemas.schemas import PDFGenerateResponse
from services import field_review, snapshot_document
from services.field_review import FieldReviewError
from services.pdf_service import pdf_service, PDFRenderingUnavailableError
from services.pdf_layout_compat import HookIntegrityError, LayoutContentError
from services.case_files import find_case_pdfs
from services.case_status import ensure_not_approved, is_approved
from core.errors import describe_error_location, internal_error

logger = logging.getLogger(__name__)

# Fixed reply when the text cannot be laid out safely (D4 layout hooks). It
# never quotes the text: the officer is told what kind of problem to fix.
LAYOUT_REFUSED_MESSAGE = (
    "The PDF was not generated: the FIR text contains a word, syllable or "
    "character sequence that cannot be printed correctly (for example a single "
    "syllable wider than a line, a vowel sign without a consonant, or text in an "
    "unsupported script). Edit the FIR text and try again."
)


router = APIRouter()


# Which document a PDF is (response header X-CaseSync-Document)
APPROVED_DOCUMENT = "approved-snapshot"
DRAFT_DOCUMENT = "draft"

# First line of every draft PDF: a draft is never presented as an approved
# FIR, whatever its text says (the officer may have edited the template's
# own draft notice away).
DRAFT_BANNER = "NOT AN APPROVED FIR - DRAFT FOR OFFICER REVIEW ONLY (draft status: {status})"

NO_SNAPSHOT_MESSAGE = (
    "This case is approved but has no approved FIR snapshot, so an approved FIR PDF "
    "cannot be produced. The FIR draft is never printed in its place. Nothing was changed."
)
INVALID_SNAPSHOT_MESSAGE = (
    "The approved FIR snapshot of this case failed its integrity check, so no PDF was "
    "produced. Nothing was changed; report this to the system administrator."
)


def _render(case_uuid: UUID, **kwargs) -> str:
    """D4 rendering (pdf_service.generate_pdf) with its fixed refusals; returns the path."""
    try:
        return pdf_service.generate_pdf(case_id=str(case_uuid), **kwargs)
    except PDFRenderingUnavailableError:
        # Fixed installation advice (no case data) goes to the server log
        logger.error("PDF generation refused: %s", pdf_service.readiness_problem())
        raise HTTPException(
            status_code=503,
            detail="PDF generation is not available on this server: a required font "
                   "or the text-shaping component is not installed."
        )
    except LayoutContentError as e:
        # The text, not the server, is the problem. Only the reason code is
        # logged (never the text); no file was left behind.
        logger.warning("PDF generation refused: unsupported layout content (%s)", type(e).reason)
        raise HTTPException(status_code=422, detail=LAYOUT_REFUSED_MESSAGE)
    except HookIntegrityError as e:
        # An internal layout check failed: the generic 500, logged once with
        # the reason code and code location only.
        logger.error(
            "PDF generation failed: HookIntegrityError(%s) at %s",
            type(e).reason, describe_error_location(e)
        )
        raise HTTPException(
            status_code=500, detail="PDF generation failed due to an internal error."
        )
    except Exception as e:
        raise internal_error(logger, "PDF generation", e)


def _approved_pdf(db: Session, case: Case) -> Tuple[str, dict]:
    """
    The approved FIR, rendered from the case's verified snapshot only. No
    snapshot, or one that fails its check: refused (409), never the draft.
    Nothing is written; a rendering failure leaves the approval as it is.
    """
    snapshot = db.query(FIRSnapshot).filter(FIRSnapshot.case_id == case.id).first()
    if snapshot is None:
        logger.warning("Approved PDF refused: case %s is approved without a snapshot", case.id)
        raise HTTPException(status_code=409, detail=NO_SNAPSHOT_MESSAGE)
    try:
        # Hash, canonical form, case, versions and evidence are checked here
        stored = field_review.stored_snapshot(db, case.id)
    except FieldReviewError:
        # Logged by stored_snapshot (ids only)
        raise HTTPException(status_code=409, detail=INVALID_SNAPSHOT_MESSAGE)
    approver = stored.get("approved_by") or {}
    path = _render(
        case.id,
        fir_content=snapshot_document.render(stored),
        language=case.language.value,
        status=CaseStatusEnum.APPROVED,
        approved_by=approver.get("label"),
        approved_at=snapshot.approved_at,
    )
    return path, {"X-CaseSync-Document": APPROVED_DOCUMENT,
                  "X-CaseSync-Snapshot-Id": stored["snapshot_id"],
                  "X-CaseSync-Content-SHA256": stored["content_sha256"]}


def _draft_pdf(db: Session, case: Case) -> Tuple[str, dict]:
    """The FIR draft of a case that is not approved, marked as a draft."""
    fir_draft = db.query(FIRDraft).filter(FIRDraft.case_id == case.id).first()
    if not fir_draft:
        raise HTTPException(
            status_code=404,
            detail="FIR draft not found. Please generate FIR first."
        )

    # Get complainant name from entities (for filename)
    entity = db.query(Entity).filter(Entity.case_id == case.id).first()
    complainant_name = None
    if entity and entity.person_names:
        complainant_name = entity.person_names[0]

    status = getattr(fir_draft.status, "value", fir_draft.status)
    path = _render(
        case.id,
        fir_content=DRAFT_BANNER.format(status=status) + "\n" + fir_draft.content,
        language=case.language.value,
        complainant_name=complainant_name,
        # Never APPROVED here: the case is not approved (and no draft is
        # approved any more), so D4 prints the draft document
        status=fir_draft.status,
        approved_by=fir_draft.approved_by,
        approved_at=fir_draft.approved_at,
    )
    return path, {"X-CaseSync-Document": DRAFT_DOCUMENT}


@router.get("/generate/{case_id}")
async def generate_pdf(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Generate and download the FIR PDF. Which document it is depends on
    whether the case is approved (services/case_status.is_approved), never
    on the draft:

    - **Approved case**: the approved FIR, rendered from its immutable
      snapshot (fir_snapshots) after the snapshot passes its integrity
      check (hash, canonical form, case, versions, evidence), with the
      approval block (approver and time from the snapshot) and the
      snapshot's id and SHA-256. The draft is never read. Refused with 409
      when the case has no snapshot (an approval made before field
      approval) or the snapshot fails its check; nothing falls back to the
      draft. Header ``X-CaseSync-Document: approved-snapshot`` and
      ``X-CaseSync-Snapshot-Id``.
    - **Any other case**: the FIR draft, headed "NOT AN APPROVED FIR - DRAFT
      ..." (DRAFT_BANNER) and without an approval block. 404 without a
      draft. Header ``X-CaseSync-Document: draft``.

    Generating a PDF writes nothing to the database: it never approves a
    case or changes any record, and a rendering failure leaves an approval
    and its snapshot as they are.
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Get case
    case = db.query(Case).filter(Case.id == case_uuid).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    if is_approved(db, case_uuid):
        pdf_path, headers = _approved_pdf(db, case)
    else:
        pdf_path, headers = _draft_pdf(db, case)

    # Return PDF file
    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=500, detail="PDF file not found after generation")

    filename = os.path.basename(pdf_path)

    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        filename=filename,
        headers={
            "Content-Disposition": f"attachment; filename={filename}",
            **headers,
        }
    )


@router.get("/preview/{case_id}", response_model=PDFGenerateResponse)
async def preview_pdf_info(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Get PDF generation preview info without actually generating.
    Useful for checking if PDF can be generated.

    Args:
        case_id: UUID of the case

    Returns:
        PDF generation status info
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    # Get case
    case = db.query(Case).filter(Case.id == case_uuid).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    # Get FIR draft
    fir_draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_uuid).first()
    if not fir_draft:
        raise HTTPException(
            status_code=404,
            detail="FIR draft not found. Please generate FIR first."
        )

    # Check for existing PDF (ownership established by the full case ID only)
    existing_pdfs = find_case_pdfs(case_uuid)
    existing_pdf = existing_pdfs[-1] if existing_pdfs else None

    return PDFGenerateResponse(
        success=True,
        case_id=case_uuid,
        filename=os.path.basename(existing_pdf) if existing_pdf else "Not generated",
        message="PDF can be generated" if not existing_pdf else "PDF already exists"
    )


def _case_for_pdf_change(db: Session, case_uuid: UUID) -> Case:
    """
    Checks shared by every route that deletes or replaces a stored PDF. They
    run before any file is touched: the case must exist and must not be
    approved (an approved FIR is final, as in the FIR edit/regenerate routes).
    """
    case = db.query(Case).filter(Case.id == case_uuid).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    ensure_not_approved(db, case_uuid)

    return case


@router.post("/regenerate/{case_id}")
async def regenerate_pdf(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Regenerate PDF (replaces existing).

    Nothing is deleted unless the case exists, is not approved, has an FIR
    draft and the new PDF has been generated successfully.

    Args:
        case_id: UUID of the case

    Returns:
        New PDF file download
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    _case_for_pdf_change(db, case_uuid)

    fir_draft = db.query(FIRDraft).filter(FIRDraft.case_id == case_uuid).first()
    if not fir_draft:
        raise HTTPException(
            status_code=404,
            detail="FIR draft not found. Please generate FIR first."
        )

    # PDFs named with this case's complete ID, as they are before regeneration
    previous_pdfs = find_case_pdfs(case_uuid)

    # Generate the new PDF first: if this fails, the existing PDFs remain
    response = await generate_pdf(case_id, db)

    # Only now remove the PDFs the new one replaces
    new_pdf = os.path.abspath(str(response.path))
    for previous_pdf in previous_pdfs:
        if os.path.abspath(previous_pdf) != new_pdf:
            pdf_service.delete_pdf(previous_pdf)

    return response


@router.delete("/{case_id}")
async def delete_pdf(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Delete generated PDF file.

    Args:
        case_id: UUID of the case
    """
    try:
        case_uuid = UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid case ID format")

    _case_for_pdf_change(db, case_uuid)

    # Find and delete the PDFs named with this case's complete ID
    existing_pdfs = find_case_pdfs(case_uuid)

    if not existing_pdfs:
        raise HTTPException(status_code=404, detail="PDF not found")

    success = all([pdf_service.delete_pdf(path) for path in existing_pdfs])

    if not success:
        raise HTTPException(status_code=500, detail="Failed to delete PDF")

    return {"success": True, "message": "PDF deleted successfully"}
