"""
Storing an extraction result.

One implementation, used by the officer's extraction route
(routes/ner.py, which turns the errors below into HTTP answers) and by the
background processing pipeline (services/pipeline.py).

A result is stored with its provenance (the transcript version it was made
from, when, and which extractor made it), and only if that version is
still the current one.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.models import Entity
from services.transcript_versions import get_current_transcript


class TranscriptChangedError(Exception):
    """The transcript was corrected while the extraction ran. Nothing was stored."""


class ConcurrentExtractionError(Exception):
    """A concurrent first extraction of the case was stored first. Nothing was stored."""


def store_extraction(db: Session, case_id: UUID, source_id: UUID, extracted: dict,
                     extracted_at: datetime, *, commit: bool = True) -> Entity:
    """
    Write ``extracted`` as the case's entity row, made from transcript
    version ``source_id`` at ``extracted_at``.

    The entity row is written (flushed) first and the current version is
    checked afterwards, inside the same transaction. On SQLite the flush
    takes the database write lock, so no correction can be committed
    between the check and the commit: a correction stored at any time
    during the extraction is seen here, and the result is then discarded.

    With ``commit=False`` the caller commits, and can make further changes
    in the same transaction (the pipeline sets the processing status). The
    write lock is then held until that commit.

    On any failure the transaction is rolled back and nothing is stored:
    - TranscriptChangedError when ``source_id`` is no longer current;
    - ConcurrentExtractionError when this call was inserting the case's
      first entity row and a concurrent first extraction stored its row
      first (UNIQUE entities.case_id);
    - any other exception, including any other integrity error, as it is.
    """
    inserting = False
    try:
        entity = db.query(Entity).filter(Entity.case_id == case_id).first()
        inserting = entity is None
        if inserting:
            entity = Entity(case_id=case_id)
            db.add(entity)

        entity.person_names = extracted['person_names']
        entity.locations = extracted['locations']
        entity.dates = extracted['dates']
        entity.incident = extracted['incident']
        entity.raw_entities = extracted.get('raw_entities', [])
        entity.source_transcript_id = source_id
        entity.extracted_at = extracted_at
        # Which extractor made this result, as the result itself says
        # (services/extraction EXTRACTOR_VERSION); a result that does not
        # say clears it. Part of the same flush and commit as everything
        # above, so a refused or rolled-back store marks nothing.
        version = extracted.get('extractor_version')
        entity.extractor_version = version if isinstance(version, str) and 0 < len(version) <= 32 else None

        db.flush()

        current = get_current_transcript(db, case_id)
        if current is None or current.id != source_id:
            raise TranscriptChangedError()

        if commit:
            db.commit()
    except TranscriptChangedError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        # Only the expected conflict is reported as such: this call was
        # inserting the first row and another one has stored the case's row
        # in the meantime. Anything else (an update, or for example the case
        # deleted meanwhile) is not a concurrency conflict.
        if inserting and db.query(Entity.id).filter(Entity.case_id == case_id).first() is not None:
            raise ConcurrentExtractionError() from None
        raise
    except Exception:
        db.rollback()
        raise

    return entity
