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

from database import get_db
from models.models import Case, FIRDraft, Entity, CaseStatusEnum
from schemas.schemas import PDFGenerateResponse
from services.pdf_service import pdf_service, PDFRenderingUnavailableError
from services.pdf_layout_compat import HookIntegrityError, LayoutContentError
from services.case_files import find_case_pdfs
from services.case_status import ensure_not_approved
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


@router.get("/generate/{case_id}")
async def generate_pdf(
    case_id: str,
    db: Session = Depends(get_db)
):
    """
    Generate and download FIR PDF.

    Args:
        case_id: UUID of the case

    Returns:
        PDF file download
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

    # Get complainant name from entities (for filename)
    entity = db.query(Entity).filter(Entity.case_id == case_uuid).first()
    complainant_name = None
    if entity and entity.person_names:
        complainant_name = entity.person_names[0]

    # Generate PDF. The draft's own status decides whether this is the
    # approved document (never the case status), and the approval values are
    # passed exactly as stored. Nothing here writes to the database:
    # generating a PDF never approves a draft or changes any record.
    try:
        pdf_path = pdf_service.generate_pdf(
            fir_content=fir_draft.content,
            case_id=str(case_uuid),
            language=case.language.value,
            complainant_name=complainant_name,
            status=fir_draft.status,
            approved_by=fir_draft.approved_by,
            approved_at=fir_draft.approved_at,
        )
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

    # Return PDF file
    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=500, detail="PDF file not found after generation")

    filename = os.path.basename(pdf_path)

    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        filename=filename,
        headers={
            "Content-Disposition": f"attachment; filename={filename}"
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
