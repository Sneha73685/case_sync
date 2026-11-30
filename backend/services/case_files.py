"""
Case File Storage Helpers
Maps a case to the files that belong to it and deletes a case together with
exactly those files.

The database schema has no column for stored file paths, so the link is the
filename itself:

- Uploaded audio is stored as ``<case_id><ext>`` inside UPLOAD_DIR.
- Its 16 kHz mono WAV copy, made by the background pipeline for
  transcription, is ``<case_id>.16k.wav`` in the same folder. That name is
  never one of the ``<case_id><ext>`` names, so it is never taken for the
  original recording.
- Temporary uploads (``.incoming-*``) and conversions in progress
  (``.converting-*``) are never matched: they belong to no case.
- Generated PDFs are named ``FIR_<full case_id>_<timestamp>_<token>.pdf``,
  where the token is 32 random hex characters that make every generated file
  name unique. PDFs written before the token was introduced are named
  ``FIR_<full case_id>_<timestamp>.pdf`` and are matched as well.
- While a PDF is being generated it is written to
  ``.generating-<random>.tmp`` in the same directory. Such a file is never
  matched by anything in this module: it is not a generated PDF and is not
  attributed to any case.

Ownership is established by the complete case UUID only. PDFs written by
earlier versions carry just the first eight characters of the case ID
(``FIR_<8 chars>_<timestamp>.pdf``). Eight characters cannot prove ownership:
the current database cannot rule out that the file was written for a case
that has since been deleted. Such a legacy file is therefore never attributed
to a case automatically - it is never returned, replaced or deleted by this
module and needs manual review.
"""

import logging
import os
import re
from typing import Any, Dict, List
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import insert
from sqlalchemy.orm import Session

from core.config import settings
from models.models import TranscriptDeletionPermit

logger = logging.getLogger(__name__)

# Extensions accepted by the upload endpoint
AUDIO_EXTENSIONS = ('.wav', '.mp3', '.m4a', '.webm', '.ogg', '.flac', '.mp4')

# Suffix given to files staged for deletion while the database commit is pending
STAGED_SUFFIX = '.deleting'


# Suffix of the converted copy of a case's recording (C7)
CONVERTED_SUFFIX = '.16k.wav'


def audio_path_for_case(case_id: UUID, extension: str) -> str:
    """Path where the uploaded audio of a case is stored."""
    return os.path.join(settings.UPLOAD_DIR, f"{case_id}{extension.lower()}")


def converted_audio_path(case_id: UUID) -> str:
    """Path of the 16 kHz mono WAV copy of a case's recording (services/pipeline.py)."""
    return os.path.join(settings.UPLOAD_DIR, f"{UUID(str(case_id))}{CONVERTED_SUFFIX}")


# Prefix/suffix of the file a PDF is written to while it is being generated
PDF_TEMP_PREFIX = '.generating-'
PDF_TEMP_SUFFIX = '.tmp'


def pdf_filename_for_case(case_id: UUID, timestamp: str, token: str) -> str:
    """
    Filename of a generated PDF: carries the complete case UUID, plus a
    random token (32 hex characters) so that two PDFs generated for the same
    case within the same second still get different names.
    """
    if not re.fullmatch(r"\d{8}_\d{6}", timestamp) or not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("Invalid PDF filename component")
    return f"FIR_{UUID(str(case_id))}_{timestamp}_{token}.pdf"


# "<timestamp>.pdf" as written by earlier versions (legacy prefix files and
# pre-token full-UUID files) ...
_PDF_STAMP = r"_\d{8}_\d{6}\.pdf"
# ... and with the optional uniqueness token of the current format
_PDF_STAMP_TOKEN = r"_\d{8}_\d{6}(?:_[0-9a-f]{32})?\.pdf"


def find_case_pdfs(case_id: UUID) -> List[str]:
    """
    Return the generated PDFs that belong to a case.

    Only files named with the complete case UUID belong to it. Legacy files
    named with the first eight characters only are never returned (see module
    docstring), and neither are staged ``.deleting`` files or the temporary
    files of a generation in progress.
    """
    case_id = UUID(str(case_id))
    pdf_dir = settings.PDF_OUTPUT_DIR
    if not os.path.isdir(pdf_dir):
        return []

    exact = re.compile(rf"FIR_{case_id}{_PDF_STAMP_TOKEN}")
    paths = [
        os.path.join(pdf_dir, name)
        for name in sorted(os.listdir(pdf_dir)) if exact.fullmatch(name)
    ]
    return [path for path in paths if os.path.isfile(path)]


def find_legacy_pdf_candidates(case_id: UUID) -> List[str]:
    """
    Legacy PDFs whose eight-character prefix matches this case ID.

    For reporting only: a match does NOT establish ownership, so callers must
    never delete, replace or serve these files on the strength of it.
    """
    case_id = UUID(str(case_id))
    pdf_dir = settings.PDF_OUTPUT_DIR
    if not os.path.isdir(pdf_dir):
        return []

    legacy = re.compile(rf"FIR_{str(case_id)[:8]}{_PDF_STAMP}")
    paths = [
        os.path.join(pdf_dir, name)
        for name in sorted(os.listdir(pdf_dir)) if legacy.fullmatch(name)
    ]
    return [path for path in paths if os.path.isfile(path)]


def find_case_files(case_id: UUID) -> List[str]:
    """
    Return the existing files that belong to a case (the original audio, its
    converted copy and generated PDFs). Missing files are simply not listed.
    """
    case_id = UUID(str(case_id))
    files = []

    for ext in AUDIO_EXTENSIONS:
        path = audio_path_for_case(case_id, ext)
        if os.path.isfile(path):
            files.append(path)

    converted = converted_audio_path(case_id)
    if os.path.isfile(converted):
        files.append(converted)

    return files + find_case_pdfs(case_id)


def _find_stale_staged_files(case_id: UUID) -> List[str]:
    """
    Staged files left behind by an interrupted deletion of this same case.
    Only names carrying the complete case UUID qualify.
    """
    stale = []

    audio_paths = [audio_path_for_case(case_id, ext) for ext in AUDIO_EXTENSIONS]
    for path in audio_paths + [converted_audio_path(case_id)]:
        path += STAGED_SUFFIX
        if os.path.isfile(path):
            stale.append(path)

    pdf_dir = settings.PDF_OUTPUT_DIR
    if os.path.isdir(pdf_dir):
        pattern = re.compile(rf"FIR_{case_id}{_PDF_STAMP_TOKEN}{re.escape(STAGED_SUFFIX)}")
        for name in sorted(os.listdir(pdf_dir)):
            path = os.path.join(pdf_dir, name)
            if pattern.fullmatch(name) and os.path.isfile(path):
                stale.append(path)

    return stale


def _restore(staged: Dict[str, str]) -> None:
    """Move staged files back to their original names (best effort)."""
    for original, staged_path in staged.items():
        try:
            os.replace(staged_path, original)
        except OSError as e:
            logger.error(
                "Could not restore staged file %s (%s)",
                os.path.basename(staged_path), type(e).__name__
            )


def delete_case_and_files(db: Session, case: Any) -> Dict[str, int]:
    """
    Delete a case (rows cascade to transcript, entities and FIR draft) and the
    files that belong to it.

    The case's transcript versions may be deleted only while their case is
    being deleted: a deletion permit (TranscriptDeletionPermit) is granted
    in the same transaction, just before the case's DELETE, and is removed
    with the case (ON DELETE CASCADE) or rolled back with a failed deletion.

    Order of operations keeps the outcome predictable:
      1. Stage the case's files by renaming them. If that fails, nothing has
         changed and the request fails.
      2. Delete the database rows. If that fails, the staged files are
         restored and the request fails.
      3. Remove the staged files. A failure here cannot be rolled back, so it
         is logged and reported in the result instead of raising.

    Returns:
        Dict with ``files_deleted`` and ``files_pending_cleanup`` counts.
    """
    case_id = case.id
    staged: Dict[str, str] = {}
    # Leftovers of an earlier, interrupted deletion of this same case. They
    # are removed only once the case itself has been deleted.
    stale_staged = _find_stale_staged_files(case_id)

    try:
        for path in find_case_files(case_id):
            staged_path = path + STAGED_SUFFIX
            os.replace(path, staged_path)
            staged[path] = staged_path
    except OSError as e:
        _restore(staged)
        logger.error("Case %s not deleted: could not stage files (%s)", case_id, type(e).__name__)
        raise HTTPException(
            status_code=500,
            detail="Case was not deleted: its files could not be removed. No data was changed."
        )

    try:
        db.execute(insert(TranscriptDeletionPermit.__table__).values(case_id=case_id))
        db.delete(case)
        db.commit()
    except Exception as e:
        db.rollback()
        _restore(staged)
        logger.error("Case %s not deleted: database error (%s)", case_id, type(e).__name__)
        raise HTTPException(
            status_code=500,
            detail="Case was not deleted: database error. No data was changed."
        )

    deleted = 0
    pending = 0
    for staged_path in dict.fromkeys(list(staged.values()) + stale_staged):
        try:
            os.remove(staged_path)
            deleted += 1
        except FileNotFoundError:
            deleted += 1
        except OSError as e:
            pending += 1
            logger.error(
                "Case %s deleted but staged file %s could not be removed (%s)",
                case_id, os.path.basename(staged_path), type(e).__name__
            )

    logger.info(
        "Case %s deleted: files_deleted=%d files_pending_cleanup=%d",
        case_id, deleted, pending
    )
    legacy_left = len(find_legacy_pdf_candidates(case_id))
    if legacy_left:
        logger.warning(
            "Case %s deleted: %d legacy PDF(s) sharing its eight-character prefix "
            "were left untouched (ownership cannot be established; review manually)",
            case_id, legacy_left
        )
    return {"files_deleted": deleted, "files_pending_cleanup": pending}
