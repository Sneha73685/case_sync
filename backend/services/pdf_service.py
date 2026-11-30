"""
PDF Generation Service
Generates formatted FIR PDF documents using ReportLab.

Hindi and English text:
- All document text is set in Mukta (Regular and Bold), bundled in
  services/fonts/ under the SIL Open Font License. Mukta covers Devanagari
  and Latin, so mixed Hindi-English lines need no second font, and nothing
  depends on a font installed on the machine.
- Devanagari must be shaped (vowel signs reordered, conjuncts formed); a font
  alone prints the letters in the wrong order. ReportLab does this through
  HarfBuzz (the ``uharfbuzz`` package) for styles that enable ``shaping``.
- If a font file or the shaping library is missing, no PDF is produced:
  generation raises PDFRenderingUnavailableError. There is no fallback to a
  font that would print boxes or misordered text.
- Long words, page continuations and the text stored for copying/extraction
  are handled by the D4 layout hooks (services/pdf_layout_compat.py), which
  require ReportLab 4.5.0 and uharfbuzz 0.57.0 exactly. If they cannot be
  installed or verified, generation is refused the same way (HTTP 503); text
  they cannot lay out safely raises LayoutContentError (HTTP 422).
"""

import functools
import logging
import os
import tempfile
import uuid
from datetime import datetime
from typing import Optional
from core.timeutils import format_utc_display, utc_filename_stamp, utc_now
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch, cm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    PageBreak, HRFlowable
)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase import ttfonts as _rl_ttfonts

from core.config import settings
from services.case_files import (
    PDF_TEMP_PREFIX, PDF_TEMP_SUFFIX, find_case_pdfs, pdf_filename_for_case,
)
from services import pdf_layout_compat
from services.pdf_layout_compat import (
    HookAssumptionError, HookIntegrityError, LayoutContentError,
)

logger = logging.getLogger(__name__)

# The section heading lines of the FIR templates (services/fir_service.py),
# exactly as printed there. A test keeps the two in step.
SECTION_HEADINGS = frozenset({
    "COMPLAINANT DETAILS",
    "INCIDENT DETAILS",
    "PROPERTY STOLEN/INVOLVED",
    "WITNESS DETAILS",
    "DECLARATION",
    "FOR POLICE USE ONLY",
    "शिकायतकर्ता का विवरण",
    "घटना का विवरण",
    "चोरी/संबंधित संपत्ति का विवरण",
    "गवाहों का विवरण",
    "घोषणा",
    "केवल पुलिस उपयोग हेतु",
})

# The draft notice line of the FIR templates (services/fir_service.py),
# exactly as printed there. A test keeps the two in step. On an approved
# draft's PDF only, a line of the draft text equal to one of these, character
# for character, is not printed (the approval block replaces it). Any other
# line, including an edited notice, is printed. The stored text is unchanged.
DRAFT_NOTICE_LINES = frozenset({
    "DRAFT - SYSTEM-GENERATED FROM AUDIO TRANSCRIPT. REQUIRES OFFICER VERIFICATION.",
    "प्रारूप - ऑडियो प्रतिलेख से प्रणाली द्वारा निर्मित। अधिकारी द्वारा सत्यापन आवश्यक।",
})

APPROVED_STATUS = "APPROVED"
NOT_RECORDED = "Not recorded"


# OpenType features used when text is shaped. Kerning and standard ligatures
# stay on. Discretionary ligatures are switched off: ReportLab enables them
# by default, and Mukta then joins "st" and "ct" in English words into
# decorative ligatures that do not belong in an official document. Devanagari
# vowel signs and conjuncts do not depend on this feature.
SHAPING_FEATURES = {"kern": True, "liga": True, "dlig": False}

# ReportLab's Paragraph has no setting for the features, so the shaping
# function it calls is bound to them here. The binding is installed together
# with the D4 layout hooks (services/pdf_layout_compat.py: cluster-safe
# long-word splitting, correct ToUnicode text, no re-shaping of
# continuations), in one atomic step: either paragraph.shapeFragWord becomes
# the hooked wrapper around exactly this partial, or nothing is patched and
# PDF generation refuses (readiness_problem, HTTP 503). There is no fallback
# to unhooked ReportLab. Installation never raises here, so the application
# still starts.
CASESYNC_SHAPE_FRAG_WORD = functools.partial(
    _rl_ttfonts.shapeFragWord, features=SHAPING_FEATURES
)
try:
    pdf_layout_compat.install(CASESYNC_SHAPE_FRAG_WORD)
    _LAYOUT_INSTALL_FAILURE: Optional[str] = None
except HookAssumptionError as _install_error:
    _LAYOUT_INSTALL_FAILURE = type(_install_error).reason

# Fixed installation advice (no case data) for a layout-support failure
LAYOUT_SUPPORT_PROBLEM = (
    "The installed PDF layout libraries are not the validated configuration "
    "(reason: {reason}; installed: {installed}; required: reportlab "
    f"{pdf_layout_compat.SUPPORTED_REPORTLAB_VERSION}, uharfbuzz "
    f"{pdf_layout_compat.SUPPORTED_UHARFBUZZ_VERSION}), so Hindi text cannot be "
    "laid out safely. Install the backend requirements (pip install -r requirements.txt)."
)

# Styles that carry document text. Their effective settings are checked
# before generation (no unvalidated hyphenation or URI splitting).
TEXT_STYLE_NAMES = ("FIRTitle", "SectionHeader", "FIRBody", "Footer")

# Bundled fonts: registered name -> file in services/fonts/
FONT_DIR = os.path.join(os.path.dirname(__file__), "fonts")
FONT_REGULAR = "CaseSyncMukta"
FONT_BOLD = "CaseSyncMukta-Bold"
FONT_FILES = {
    FONT_REGULAR: "Mukta-Regular.ttf",
    FONT_BOLD: "Mukta-Bold.ttf",
}


class PDFRenderingUnavailableError(RuntimeError):
    """
    Raised when a PDF cannot be rendered correctly on this installation
    (a bundled font file or the text-shaping library is missing). The
    message says what to install; it contains no case data.
    """


class PDFService:
    """
    PDF generation service for FIR documents.
    Renders Hindi and English content with one shaped font family.
    """

    def __init__(self):
        """Register the bundled fonts, then build the styles that use them."""
        self.output_dir = settings.PDF_OUTPUT_DIR
        self.styles = getSampleStyleSheet()
        self._register_fonts()
        self._setup_styles()
        problem = self.readiness_problem()
        if problem:
            # Start the application anyway (everything else works); PDF
            # generation will refuse until this is fixed.
            logger.error("PDF generation is unavailable: %s", problem)

    def _register_fonts(self):
        """
        Register the bundled Mukta fonts (services/fonts/).

        Only the bundled files are used, so the result is the same on every
        operating system. A missing file is not replaced by another font;
        ensure_ready() reports it.
        """
        for name, filename in FONT_FILES.items():
            path = os.path.join(FONT_DIR, filename)
            if os.path.isfile(path):
                pdfmetrics.registerFont(TTFont(name, path))
        if all(name in pdfmetrics.getRegisteredFontNames() for name in FONT_FILES):
            # Lets inline <b> markup in a paragraph select the bold face
            pdfmetrics.registerFontFamily(
                FONT_REGULAR, normal=FONT_REGULAR, bold=FONT_BOLD,
                italic=FONT_REGULAR, boldItalic=FONT_BOLD
            )

    def readiness_problem(self) -> Optional[str]:
        """
        What stops Hindi and English text from being rendered correctly, or
        None when both bundled fonts are registered and shapable. The text
        is fixed installation advice and contains no case data.
        """
        registered = pdfmetrics.getRegisteredFontNames()
        for name, filename in FONT_FILES.items():
            if name not in registered:
                return (
                    f"The bundled font file services/fonts/{filename} is missing. "
                    "Restore it from the repository."
                )
            if not pdfmetrics.getFont(name).shapable:
                return (
                    "The text-shaping library 'uharfbuzz' is not installed, so Hindi text "
                    "cannot be rendered correctly. Install the backend requirements "
                    "(pip install -r requirements.txt)."
                )
        reason = _LAYOUT_INSTALL_FAILURE
        if reason is None:
            try:
                pdf_layout_compat.verify_installed()
                pdf_layout_compat.check_paragraph_styles(
                    [self.styles[name] for name in TEXT_STYLE_NAMES]
                )
            except (HookAssumptionError, HookIntegrityError) as error:
                reason = type(error).reason
        if reason is not None:
            return LAYOUT_SUPPORT_PROBLEM.format(
                reason=reason, installed=pdf_layout_compat.library_versions()
            )
        return None

    def ensure_ready(self) -> None:
        """Raise PDFRenderingUnavailableError if readiness_problem() reports one."""
        problem = self.readiness_problem()
        if problem:
            raise PDFRenderingUnavailableError(problem)

    def _setup_styles(self):
        """
        Setup custom paragraph styles for FIR documents.

        Every style that carries document text uses the bundled font with
        shaping enabled, whatever the language of the FIR: an English FIR
        can contain Hindi names and a Hindi FIR contains English terms.
        """
        # Title style
        self.styles.add(ParagraphStyle(
            name='FIRTitle',
            parent=self.styles['Heading1'],
            fontSize=16,
            leading=24,
            alignment=1,  # Center
            spaceAfter=20,
            fontName=FONT_BOLD,
            shaping=1
        ))

        # Section header style
        self.styles.add(ParagraphStyle(
            name='SectionHeader',
            parent=self.styles['Heading2'],
            fontSize=12,
            leading=18,
            spaceBefore=15,
            spaceAfter=10,
            fontName=FONT_BOLD,
            textColor=colors.darkblue,
            shaping=1
        ))

        # Body text style (Hindi and English)
        self.styles.add(ParagraphStyle(
            name='FIRBody',
            parent=self.styles['Normal'],
            fontSize=10.5,
            leading=16,
            spaceBefore=5,
            spaceAfter=5,
            fontName=FONT_REGULAR,
            shaping=1
        ))

        # Footer style
        self.styles.add(ParagraphStyle(
            name='Footer',
            parent=self.styles['Normal'],
            fontSize=8,
            alignment=1,
            textColor=colors.grey,
            fontName=FONT_REGULAR,
            shaping=1
        ))

    def generate_pdf(
        self,
        fir_content: str,
        case_id: str,
        language: str,
        complainant_name: Optional[str] = None,
        *,
        status: Optional[str] = None,
        approved_by: Optional[str] = None,
        approved_at: Optional[datetime] = None,
    ) -> str:
        """
        Generate PDF from FIR content.

        Args:
            fir_content: The FIR text content
            case_id: Case identifier
            language: Language code ('hi' or 'en')
            complainant_name: Optional complainant name for filename
            status: The FIR draft's own status. Only "APPROVED" changes the
                document (approval block, template draft notice omitted);
                any other value, or None, gives the draft document.
            approved_by: The draft's stored approver text, printed as stored
            approved_at: The draft's stored approval time (naive UTC)

        The service only reads these values; it never touches the database.

        Returns:
            str: Path to generated PDF file

        Raises:
            PDFRenderingUnavailableError: the installation cannot render
                correctly (font, shaping library or D4 layout support).
            LayoutContentError: the text cannot be laid out safely (for
                example one syllable wider than a line); no file is left.
            HookIntegrityError: an internal layout check failed; no file is left.
        """
        # Refuse before creating any file if the text cannot be rendered correctly
        self.ensure_ready()
        pdf_layout_compat.validate_source_text(fir_content)
        if self._is_approved(status):
            pdf_layout_compat.validate_source_text(approved_by)

        # Ensure output directory exists
        os.makedirs(self.output_dir, exist_ok=True)

        # The PDF is never written to its final path. It is built in a
        # uniquely named temporary file in the same directory (same
        # filesystem, so it can be linked to its final name atomically) and
        # only a complete PDF is given a final name. An existing PDF can therefore never be
        # truncated or overwritten by a generation, successful or not.
        fd, temp_path = tempfile.mkstemp(
            prefix=PDF_TEMP_PREFIX, suffix=PDF_TEMP_SUFFIX, dir=self.output_dir
        )
        os.close(fd)

        try:
            # Create PDF document
            doc = SimpleDocTemplate(
                temp_path,
                pagesize=A4,
                rightMargin=1*cm,
                leftMargin=1*cm,
                topMargin=1.5*cm,
                bottomMargin=1.5*cm
            )

            # Build content elements
            elements = self._build_pdf_elements(
                fir_content, case_id, language,
                status=status, approved_by=approved_by, approved_at=approved_at,
            )

            # Generate PDF. Everything that shapes text or writes fonts runs
            # inside one D4 document context: its private glyph codes exist
            # only for this document and are discarded when it ends.
            try:
                with pdf_layout_compat.document_context():
                    doc.build(elements, onFirstPage=self._add_header_footer, onLaterPages=self._add_header_footer)
            except HookAssumptionError:
                raise PDFRenderingUnavailableError(
                    self.readiness_problem() or "PDF layout support is unavailable."
                ) from None

            filepath = self._finalize_pdf(temp_path, case_id)
        except BaseException:
            # Generation or finalization failed: remove the partial file.
            # Previously generated PDFs have not been touched.
            try:
                os.remove(temp_path)
            except FileNotFoundError:
                pass
            except OSError as cleanup_error:
                logger.error(
                    "Temporary PDF file could not be removed (%s)",
                    type(cleanup_error).__name__
                )
            raise

        logger.info("PDF generated: %s", os.path.basename(filepath))
        return filepath

    def _finalize_pdf(self, temp_path: str, case_id: str) -> str:
        """
        Give a completely generated PDF its final name and return the path.

        The filename carries the complete case UUID so that ownership of the
        file can be established exactly, and a random 128-bit token so that
        it cannot coincide with another generated PDF even when the
        timestamps are identical.

        The final name is created with os.link, which is atomic and fails
        if the name already exists: there is no gap between checking for an
        existing file and taking the name, so an existing PDF can never be
        overwritten, whatever another process does. If the name is taken,
        another token is tried. The temporary name is removed afterwards.
        """
        timestamp = utc_filename_stamp(utc_now())
        for _ in range(10):
            filename = pdf_filename_for_case(case_id, timestamp, uuid.uuid4().hex)
            filepath = os.path.join(self.output_dir, filename)
            try:
                os.link(temp_path, filepath)
            except FileExistsError:
                continue

            try:
                os.unlink(temp_path)
            except OSError:
                # The temporary name could not be removed. Withdraw the final
                # name this call created (and nothing else), so that a failed
                # generation leaves no new PDF; the caller cleans up the
                # temporary file.
                try:
                    os.remove(filepath)
                except OSError as cleanup_error:
                    logger.error(
                        "Final PDF name could not be withdrawn (%s)",
                        type(cleanup_error).__name__
                    )
                raise
            return filepath
        raise RuntimeError("Could not allocate a unique PDF filename")

    @staticmethod
    def _is_approved(status) -> bool:
        """True only for the APPROVED status (a CaseStatusEnum or its value)."""
        return getattr(status, "value", status) == APPROVED_STATUS

    def _approval_block(self, approved_by: Optional[str], approved_at: Optional[datetime]) -> str:
        """
        Markup of the approval block of an approved draft's PDF.

        The approver is printed exactly as stored, escaped so that it is
        never interpreted as markup. A missing value is "Not recorded":
        nothing is taken from any other field, and a missing time is never
        replaced by the current time.
        """
        approver = approved_by if approved_by and approved_by.strip() else None
        approver_text = self._escape_html(approver) if approver is not None else NOT_RECORDED
        time_text = format_utc_display(approved_at) if approved_at is not None else NOT_RECORDED
        return (
            f"<b>Status:</b> {APPROVED_STATUS}<br/>"
            f"<b>Approved by:</b> {approver_text}<br/>"
            f"<b>Approved at:</b> {time_text}"
        )

    def _build_pdf_elements(
        self,
        fir_content: str,
        case_id: str,
        language: str,
        *,
        status: Optional[str] = None,
        approved_by: Optional[str] = None,
        approved_at: Optional[datetime] = None,
    ) -> list:
        """
        Build PDF elements from FIR content.
        Parses the text-based FIR into structured PDF elements.

        For an approved draft only (``status`` APPROVED), an approval block
        follows the Case ID line and a line equal to a template draft notice
        (DRAFT_NOTICE_LINES) is not printed. Any other status gives exactly
        the draft document.
        """
        approved = self._is_approved(status)
        elements = []

        # One body style for both languages (see _setup_styles)
        text_style = 'FIRBody'

        # Add title
        title = "प्रथम सूचना रिपोर्ट (FIR)" if language == 'hi' else "FIRST INFORMATION REPORT (FIR)"
        elements.append(Paragraph(title, self.styles['FIRTitle']))
        elements.append(Spacer(1, 0.3*inch))

        # Add case ID box
        case_info = f"<b>Case ID:</b> {str(case_id)[:8].upper()}"
        elements.append(Paragraph(case_info, self.styles['FIRBody']))

        # Approval block (approved drafts only), in the shaped body font so
        # that a Devanagari approver name renders correctly
        if approved:
            elements.append(Paragraph(
                self._approval_block(approved_by, approved_at), self.styles['FIRBody']
            ))

        elements.append(Spacer(1, 0.2*inch))

        # Add horizontal line
        elements.append(HRFlowable(width="100%", thickness=1, color=colors.darkblue))
        elements.append(Spacer(1, 0.2*inch))

        # Parse and add FIR content sections
        raw_lines = fir_content.split('\n')
        if approved:
            # Exact, whole-line comparison only (see DRAFT_NOTICE_LINES)
            raw_lines = [line for line in raw_lines if line not in DRAFT_NOTICE_LINES]
        lines = [line.strip() for line in raw_lines]
        lines = [line for line in lines if line]
        current_section = []

        def flush_section():
            if current_section:
                elements.append(Paragraph('<br/>'.join(current_section), self.styles[text_style]))
                elements.append(Spacer(1, 0.1*inch))
                current_section.clear()

        for index, line in enumerate(lines):
            # Decorative rule of the template -> horizontal line
            if self._is_rule(line):
                flush_section()
                elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.grey))
                elements.append(Spacer(1, 0.1*inch))
                continue

            # Section heading: decided by the structure of the document, not
            # by the words a line happens to contain (see _is_section_header)
            previous_line = lines[index - 1] if index > 0 else ''
            next_line = lines[index + 1] if index + 1 < len(lines) else ''
            if self._is_section_header(line, previous_line, next_line):
                flush_section()
                elements.append(Paragraph(self._escape_html(line), self.styles['SectionHeader']))
                continue

            # Everything else is text. It is escaped, never interpreted as
            # markup, and never altered or dropped.
            current_section.append(self._escape_html(line))

        # Flush remaining content
        flush_section()

        # Add footer spacer
        elements.append(Spacer(1, 0.5*inch))

        # Add generation notice
        footer_text = f"Generated by CaseSync AI FIR System | {format_utc_display(utc_now())}"
        elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.grey))
        elements.append(Spacer(1, 0.1*inch))
        elements.append(Paragraph(footer_text, self.styles['Footer']))

        return elements

    @staticmethod
    def _is_rule(line: str) -> bool:
        """
        True for a decorative rule of the FIR template: a line made only of
        '=' or only of '-' characters. A line of text that merely starts
        with such characters is text and is printed.
        """
        return len(line) >= 3 and (set(line) == {'='} or set(line) == {'-'})

    def _is_section_header(self, line: str, previous_line: str, next_line: str) -> bool:
        """
        True only for a section heading of the FIR template.

        A heading is one of the exact heading lines of the templates
        (SECTION_HEADINGS) standing on its own between two rules, as the
        templates print it. A line of the complaint is therefore never taken
        for a heading because it contains a word such as INCIDENT, PROPERTY,
        WITNESS, DETAILS, COMPLAINANT or पुलिस.
        """
        return (
            line in SECTION_HEADINGS
            and self._is_rule(previous_line)
            and self._is_rule(next_line)
        )

    def _escape_html(self, text: str) -> str:
        """
        Escape text for a ReportLab Paragraph, which parses its input as
        markup: '&', '<' and '>' are printed as those characters. Nothing
        else is changed (quotes and apostrophes need no escaping there).
        """
        return escape(text)

    def _add_header_footer(self, canvas, doc):
        """Add header and footer to each page."""
        canvas.saveState()

        # Header
        canvas.setFont('Helvetica-Bold', 10)
        canvas.setFillColor(colors.darkblue)
        canvas.drawString(1*cm, A4[1] - 0.8*cm, "CaseSync - AI-Powered FIR Generation System")

        # Page number footer
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.grey)
        page_num = canvas.getPageNumber()
        canvas.drawRightString(A4[0] - 1*cm, 0.8*cm, f"Page {page_num}")

        # Confidential notice
        canvas.drawString(1*cm, 0.8*cm, "CONFIDENTIAL - For Official Use Only")

        canvas.restoreState()

    def get_pdf_path(self, case_id: str) -> Optional[str]:
        """
        Find an existing PDF for a case (most recent first).

        Only files named with the complete case UUID are matched. Legacy
        files named with a shortened ID are never attributed to a case.

        Args:
            case_id: Case identifier (complete UUID)

        Returns:
            Path to PDF if exists, None otherwise
        """
        matches = find_case_pdfs(case_id)
        return matches[-1] if matches else None

    def delete_pdf(self, filepath: str) -> bool:
        """
        Delete a PDF file.

        Args:
            filepath: Path to PDF file

        Returns:
            bool: True if deleted, False otherwise
        """
        try:
            if os.path.exists(filepath):
                os.remove(filepath)
                return True
        except Exception as e:
            logger.error("Error deleting PDF: %s", type(e).__name__)

        return False


# Singleton instance
pdf_service = PDFService()
