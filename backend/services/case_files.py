"""
Case File Storage Helpers
Maps a case to the files that belong to it and deletes a case together with
exactly those files.

The database schema has no column for stored file paths, so the link is the
filename itself:

- Uploaded audio is stored as ``<case_id><ext>`` inside UPLOAD_DIR.
- Generated PDFs are named ``FIR_<full case_id>_<timestamp>.pdf``.

Ownership is established by the complete case UUID only. PDFs written by
earlier versions carry just the first eight characters of the case ID
(``FIR_<8 chars>_<timestamp>.pdf``); such a legacy file is attributed to a
case only when the database shows that the case exists and that no other case
shares those eight characters. Otherwise it is left untouched.
"""

import logging
import os
import re
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from core.config import settings

logger = logging.getLogger(__name__)

# Extensions accepted by the upload endpoint
AUDIO_EXTENSIONS = ('.wav', '.mp3', '.m4a', '.webm', '.ogg', '.flac', '.mp4')

# Suffix given to files staged for deletion while the database commit is pending
STAGED_SUFFIX = '.deleting'


def audio_path_for_case(case_id: UUID, extension: str) -> str:
    """Path where the uploaded audio of a case is stored."""
    return os.path.join(settings.UPLOAD_DIR, f"{case_id}{extension.lower()}")


def pdf_filename_for_case(case_id: UUID, timestamp: str) -> str:
    """Filename of a generated PDF: carries the complete case UUID."""
    return f"FIR_{UUID(str(case_id))}_{timestamp}.pdf"


def _legacy_prefix_is_unambiguous(db: Session, case_id: UUID) -> bool:
    """
    True only if the database shows that this case exists and that it is the
    only case whose ID starts with the same eight characters.
    """
    from models.models import Case

    prefix = str(case_id)[:8]
    sharing = [row[0] for row in db.query(Case.id).all() if str(row[0])[:8] == prefix]
    return len(sharing) == 1 and str(sharing[0]) == str(case_id)


def find_case_pdfs(case_id: UUID, db: Optional[Session] = None) -> List[str]:
    """
    Return the generated PDFs that belong to a case.

    Files named with the complete case UUID always belong to it. Legacy files
    named with only the first eight characters are included only when a
    database session is given and ownership is unambiguous (see module
    docstring). Staged ``.deleting`` files are never returned.
    """
    case_id = UUID(str(case_id))
    pdf_dir = settings.PDF_OUTPUT_DIR
    if not os.path.isdir(pdf_dir):
        return []

    stamp = r"_\d{8}_\d{6}\.pdf"
    exact = re.compile(rf"FIR_{case_id}{stamp}")
    legacy = re.compile(rf"FIR_{str(case_id)[:8]}{stamp}")

    names = sorted(os.listdir(pdf_dir))
    owned = [name for name in names if exact.fullmatch(name)]

    # Legacy candidates are only attributed after database verification
    legacy_candidates = [name for name in names if legacy.fullmatch(name)]
    if legacy_candidates and db is not None and _legacy_prefix_is_unambiguous(db, case_id):
        owned = sorted(owned + legacy_candidates)

    paths = [os.path.join(pdf_dir, name) for name in owned]
    return [path for path in paths if os.path.isfile(path)]


def find_case_files(case_id: UUID, db: Optional[Session] = None) -> List[str]:
    """
    Return the existing files that belong to a case (audio and generated PDFs).
    Missing files are simply not listed.
    """
    case_id = UUID(str(case_id))
    files = []

    for ext in AUDIO_EXTENSIONS:
        path = audio_path_for_case(case_id, ext)
        if os.path.isfile(path):
            files.append(path)

    return files + find_case_pdfs(case_id, db)


def _find_stale_staged_files(case_id: UUID) -> List[str]:
    """
    Staged files left behind by an interrupted deletion of this same case.
    Only names carrying the complete case UUID qualify.
    """
    stale = []

    for ext in AUDIO_EXTENSIONS:
        path = audio_path_for_case(case_id, ext) + STAGED_SUFFIX
        if os.path.isfile(path):
            stale.append(path)

    pdf_dir = settings.PDF_OUTPUT_DIR
    if os.path.isdir(pdf_dir):
        pattern = re.compile(rf"FIR_{case_id}_\d{{8}}_\d{{6}}\.pdf{re.escape(STAGED_SUFFIX)}")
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
        for path in find_case_files(case_id, db):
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
    return {"files_deleted": deleted, "files_pending_cleanup": pending}
