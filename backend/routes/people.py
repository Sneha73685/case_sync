"""
Case People Routes
People associated with a case, the roles an officer assigns to them, and
officer confirmation against the current transcript version.

- A person is EXTRACTED (imported from the stored extraction's person
  names, recording the transcript version that extraction read) or
  OFFICER_ADDED (typed in by an officer). The server sets the origin.
- Only an officer assigns roles. Nothing assigns one automatically.
- Confirmation is always against the current transcript version, chosen by
  the server. It becomes stale, without being erased, when the transcript
  is corrected. The label is unauthenticated free text.
- An approved case is final: every change is refused with 400. Reading
  stays possible.
- Role changes (assigning, removing, and the roles a deleted person held)
  are made by the signed-in officer and audited (services/audit.py:
  person.role_assigned / person.role_removed, with the person's id and the
  role only), in the same transaction as the change.

Every write is flushed first (on SQLite this takes the database write
lock) and the approval state, and where it matters the current transcript
version, are checked again inside that transaction before the commit.
"""

import logging
from core.timeutils import utc_now
from typing import Callable, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from core.auth import current_officer
from core.errors import internal_error
from database import get_db
from models.models import Case, CasePerson, CasePersonRole, Entity, Officer, PersonOrigin, Transcript
from schemas.schemas import (
    PERSON_NAME_MAX_LENGTH, PeopleImportRequest, PeopleImportResponse, PeopleListResponse,
    PersonConfirmRequest, PersonCreate, PersonResponse, PersonRoleAssignment, PersonRoleEnum,
    PersonUpdate, clean_text,
)
from services.case_people import (
    classify_extracted_names, current_transcript_id, people_query, person_response,
)
from services import audit
from services.case_status import APPROVED_CASE_MESSAGE, ensure_not_approved, is_approved
from services.entity_provenance import is_stale_source

logger = logging.getLogger(__name__)

router = APIRouter()

STALE_ENTITIES_MESSAGE = (
    "The extracted information was not extracted from the current transcript version "
    "(or its source is unknown). Re-extract it from the current transcript, then import "
    "the people. Nothing was changed."
)
TRANSCRIPT_CHANGED_MESSAGE = (
    "The transcript was changed while this request was being stored. Nothing was "
    "changed. Reload the case and try again."
)
EXTRACTED_NAME_MESSAGE = (
    "The name of an extracted person is the name the extraction found and cannot be "
    "changed. Add the person under the correct name instead. Nothing was changed."
)


# --- helpers -----------------------------------------------------------------------

def _parse_uuid(value: str, what: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid {what} ID format")


def _require_case(db: Session, case_id: str) -> UUID:
    case_uuid = _parse_uuid(case_id, "case")
    if db.query(Case.id).filter(Case.id == case_uuid).first() is None:
        raise HTTPException(status_code=404, detail="Case not found")
    return case_uuid


def _find_person(db: Session, case_uuid: UUID, person_uuid: UUID) -> Optional[CasePerson]:
    return (
        db.query(CasePerson)
        .options(selectinload(CasePerson.roles))
        .filter(CasePerson.id == person_uuid, CasePerson.case_id == case_uuid)
        .first()
    )


def _require_person(db: Session, case_uuid: UUID, person_id: str) -> CasePerson:
    """The person, only if it belongs to this case (404 otherwise)."""
    person = _find_person(db, case_uuid, _parse_uuid(person_id, "person"))
    if person is None:
        raise HTTPException(status_code=404, detail="Person not found for this case")
    return person


def _commit_checked(db: Session, case_uuid: UUID, operation: str,
                    expected_transcript_id: Optional[UUID] = None,
                    on_integrity_error: Optional[Callable[[], None]] = None,
                    before_commit: Optional[Callable[[], None]] = None) -> None:
    """
    Flush, check again inside the write transaction, then commit; or roll
    back everything. 400 if the case was approved meanwhile; 409 if
    ``expected_transcript_id`` is given and is no longer the current
    version. ``before_commit`` (the audit events of the change) runs after
    those checks, in the same transaction: if it fails, nothing is stored.
    An integrity error is passed to ``on_integrity_error`` (which may raise
    a specific HTTP error) after the rollback, else it is a 500.
    """
    try:
        db.flush()
        if is_approved(db, case_uuid):
            db.rollback()
            raise HTTPException(status_code=400, detail=APPROVED_CASE_MESSAGE)
        if (expected_transcript_id is not None
                and current_transcript_id(db, case_uuid) != expected_transcript_id):
            db.rollback()
            raise HTTPException(status_code=409, detail=TRANSCRIPT_CHANGED_MESSAGE)
        if before_commit is not None:
            before_commit()
        db.commit()
    except HTTPException:
        raise
    except IntegrityError as e:
        db.rollback()
        if on_integrity_error is not None:
            on_integrity_error()
        raise internal_error(logger, operation, e)
    except Exception as e:
        db.rollback()
        raise internal_error(logger, operation, e)


def _case_gone(db: Session, case_uuid: UUID) -> None:
    if db.query(Case.id).filter(Case.id == case_uuid).first() is None:
        raise HTTPException(status_code=404, detail="Case not found")


def _respond(db: Session, case_uuid: UUID, person_uuid: UUID) -> PersonResponse:
    person = _find_person(db, case_uuid, person_uuid)
    if person is None:  # deleted by another request after this one committed
        raise HTTPException(status_code=404, detail="Person not found for this case")
    return person_response(person, current_transcript_id(db, case_uuid))


# --- people of a case ----------------------------------------------------------------

@router.get("/{case_id}", response_model=PeopleListResponse)
async def list_people(case_id: str, db: Session = Depends(get_db)):
    """All people of a case, oldest first, with roles, provenance and confirmation."""
    case_uuid = _require_case(db, case_id)
    current_id = current_transcript_id(db, case_uuid)
    return PeopleListResponse(
        case_id=case_uuid,
        current_transcript_id=current_id,
        people=[person_response(p, current_id) for p in people_query(db, case_uuid)],
    )


@router.post("/{case_id}", response_model=PersonResponse, status_code=201)
async def add_person(case_id: str, person: PersonCreate, db: Session = Depends(get_db)):
    """
    Add a person an officer entered. Origin is always OFFICER_ADDED; there
    is no extraction source, no confirmation and no role. Only ``name`` is
    accepted (422 for anything else, or an invalid name).
    """
    case_uuid = _require_case(db, case_id)
    ensure_not_approved(db, case_uuid)

    created = CasePerson(case_id=case_uuid, name=person.name,
                         origin=PersonOrigin.OFFICER_ADDED.value)
    db.add(created)
    _commit_checked(db, case_uuid, "Adding a person",
                    on_integrity_error=lambda: _case_gone(db, case_uuid))
    return _respond(db, case_uuid, created.id)


@router.post("/{case_id}/import", response_model=PeopleImportResponse)
async def import_extracted_people(
    case_id: str,
    request: Optional[PeopleImportRequest] = None,
    db: Session = Depends(get_db)
):
    """
    Create EXTRACTED people from the stored extraction's person names.

    - Names come only from the stored extraction (no request input; any
      field is refused with 422).
    - The extraction must be from the current transcript version (409
      otherwise: re-extract first). Each person records that version.
    - EXTRACTED means produced by the AI extraction. An entry is imported
      only when an AI-produced person-name span in the stored
      ``raw_entities`` (regex output, or promoted model output) lies in the
      source transcript version and has exactly that text. Each backed name
      backs one entry (the extraction lists each name once). An entry an
      officer typed or changed through PUT /api/ner/entities is not backed:
      it is counted in ``unverified_count`` and nothing is created for it
      (add that person with the officer-added operation instead).
    - One person per imported entry, in order. Nothing decides that two
      people are one person. The extraction itself already lists identical
      names once (services/extraction/service.py, known limitation): two people
      with the same name cannot both be imported as EXTRACTED.
    - No role and no confirmation is set.
    - Idempotent per transcript version: once EXTRACTED people exist for the
      current version, nothing is created and they are returned with
      ``already_imported`` = true. People from older versions and
      officer-added people are never changed or removed; older extracted
      people are reported stale.
    - Entries that are not a usable name are skipped and counted.
    - ``skipped_count`` and ``unverified_count`` describe the stored
      extraction's entries as they are now, also when ``already_imported``.
    """
    case_uuid = _require_case(db, case_id)
    ensure_not_approved(db, case_uuid)

    entity = db.query(Entity).filter(Entity.case_id == case_uuid).first()
    if entity is None:
        raise HTTPException(status_code=404,
                            detail="Entities not found. Please run entity extraction first.")
    source_id = entity.source_transcript_id
    if is_stale_source(db, case_uuid, source_id):
        raise HTTPException(status_code=409, detail=STALE_ENTITIES_MESSAGE)
    entries = list(entity.person_names or [])
    source_text = db.query(Transcript.text).filter(
        Transcript.id == source_id, Transcript.case_id == case_uuid).scalar() or ""
    names, skipped, unverified = classify_extracted_names(
        entries, entity.raw_entities, source_text,
        lambda entry: clean_text(entry, PERSON_NAME_MAX_LENGTH, required=True))

    def from_this_source():
        return people_query(db, case_uuid).filter(
            CasePerson.origin == PersonOrigin.EXTRACTED.value,
            CasePerson.extracted_from_transcript_id == source_id,
        ).all()

    def result(already: bool, created: int) -> PeopleImportResponse:
        current_id = current_transcript_id(db, case_uuid)
        return PeopleImportResponse(
            success=True, case_id=case_uuid, source_transcript_id=source_id,
            already_imported=already, created_count=created, skipped_count=skipped,
            unverified_count=unverified,
            people=[person_response(p, current_id) for p in from_this_source()],
        )

    if from_this_source():
        return result(already=True, created=0)

    new_people = [CasePerson(case_id=case_uuid, name=name, origin=PersonOrigin.EXTRACTED.value,
                             extracted_from_transcript_id=source_id) for name in names]
    db.add_all(new_people)
    try:
        db.flush()
        # Inside the write transaction: another import of this version that
        # committed first wins, and this one stores nothing.
        concurrent = db.query(CasePerson.id).filter(
            CasePerson.case_id == case_uuid,
            CasePerson.origin == PersonOrigin.EXTRACTED.value,
            CasePerson.extracted_from_transcript_id == source_id,
            CasePerson.id.notin_([p.id for p in new_people]),
        ).first() is not None
    except Exception as e:
        db.rollback()
        raise internal_error(logger, "Importing extracted people", e)
    if concurrent:
        db.rollback()
        return result(already=True, created=0)

    _commit_checked(db, case_uuid, "Importing extracted people",
                    expected_transcript_id=source_id,
                    on_integrity_error=lambda: _case_gone(db, case_uuid))
    return result(already=False, created=len(new_people))


# --- one person --------------------------------------------------------------------

@router.get("/{case_id}/{person_id}", response_model=PersonResponse)
async def get_person(case_id: str, person_id: str, db: Session = Depends(get_db)):
    case_uuid = _require_case(db, case_id)
    person = _require_person(db, case_uuid, person_id)
    return person_response(person, current_transcript_id(db, case_uuid))


@router.put("/{case_id}/{person_id}", response_model=PersonResponse)
async def update_person(case_id: str, person_id: str, update: PersonUpdate,
                        db: Session = Depends(get_db)):
    """
    Change the display name of an OFFICER_ADDED person (409 for an
    EXTRACTED person, whose name is part of its provenance). A confirmation
    was of the earlier name, so changing the name clears it; roles are kept.
    The same name changes nothing.
    """
    case_uuid = _require_case(db, case_id)
    ensure_not_approved(db, case_uuid)
    person = _require_person(db, case_uuid, person_id)

    if update.name != person.name:
        if person.origin != PersonOrigin.OFFICER_ADDED.value:
            raise HTTPException(status_code=409, detail=EXTRACTED_NAME_MESSAGE)
        person.name = update.name
        person.confirmed_against_transcript_id = None
        person.confirmed_at = None
        person.confirmed_by_label = None
        _commit_checked(db, case_uuid, "Updating a person")
    return _respond(db, case_uuid, person.id)


@router.delete("/{case_id}/{person_id}")
async def delete_person(case_id: str, person_id: str, db: Session = Depends(get_db),
                        officer: Officer = Depends(current_officer)):
    """
    Delete a person and its roles. Transcript versions are not affected.
    Each role the person held is audited as removed by the signed-in officer.
    """
    case_uuid = _require_case(db, case_id)
    ensure_not_approved(db, case_uuid)
    person = _require_person(db, case_uuid, person_id)
    person_uuid, roles = person.id, sorted(r.role for r in person.roles)

    db.delete(person)
    _commit_checked(db, case_uuid, "Deleting a person",
                    before_commit=lambda: [_audit_role(db, officer, "person.role_removed", case_uuid,
                                                       person_uuid, role) for role in roles])
    return {"success": True, "message": "Person deleted successfully"}


# --- roles -------------------------------------------------------------------------

def _audit_role(db: Session, officer: Officer, action: str, case_uuid: UUID,
                person_uuid: UUID, role: str) -> None:
    """The audit event of one role change: the person's id and the role, never a name."""
    audit.record(db, officer, action, case_uuid,
                 details={"person_id": str(person_uuid), "role": role})


@router.post("/{case_id}/{person_id}/roles", response_model=PersonResponse, status_code=201)
async def assign_role(case_id: str, person_id: str, assignment: PersonRoleAssignment,
                      db: Session = Depends(get_db), officer: Officer = Depends(current_officer)):
    """
    Assign a role, as the signed-in officer, audited (person.role_assigned).
    409 if the person already holds it (nothing is duplicated).
    """
    case_uuid = _require_case(db, case_id)
    ensure_not_approved(db, case_uuid)
    person = _require_person(db, case_uuid, person_id)
    role = assignment.role.value
    duplicate = HTTPException(status_code=409,
                              detail=f"The person already has the role {role}. Nothing was changed.")

    if any(r.role == role for r in person.roles):
        raise duplicate

    # Captured now: after a rollback the ORM object is expired, and reading
    # it again fails if another request has deleted the person.
    person_uuid = person.id

    def explain_conflict():
        if _find_person(db, case_uuid, person_uuid) is None:
            raise HTTPException(status_code=404, detail="Person not found for this case")
        if db.query(CasePersonRole.id).filter(
                CasePersonRole.person_id == person_uuid, CasePersonRole.role == role).first():
            raise duplicate

    db.add(CasePersonRole(person_id=person_uuid, role=role))
    _commit_checked(db, case_uuid, "Assigning a role", on_integrity_error=explain_conflict,
                    before_commit=lambda: _audit_role(db, officer, "person.role_assigned",
                                                      case_uuid, person_uuid, role))
    return _respond(db, case_uuid, person_uuid)


@router.delete("/{case_id}/{person_id}/roles/{role}", response_model=PersonResponse)
async def remove_role(case_id: str, person_id: str, role: PersonRoleEnum,
                      db: Session = Depends(get_db), officer: Officer = Depends(current_officer)):
    """
    Remove a role, as the signed-in officer, audited (person.role_removed).
    404 if the person does not have it.
    """
    case_uuid = _require_case(db, case_id)
    ensure_not_approved(db, case_uuid)
    person = _require_person(db, case_uuid, person_id)

    assigned = next((r for r in person.roles if r.role == role.value), None)
    if assigned is None:
        raise HTTPException(status_code=404, detail=f"The person does not have the role {role.value}")
    person_uuid = person.id
    person.roles.remove(assigned)
    _commit_checked(db, case_uuid, "Removing a role",
                    before_commit=lambda: _audit_role(db, officer, "person.role_removed",
                                                      case_uuid, person_uuid, role.value))
    return _respond(db, case_uuid, person_uuid)


# --- confirmation ------------------------------------------------------------------

@router.post("/{case_id}/{person_id}/confirm", response_model=PersonResponse)
async def confirm_person(case_id: str, person_id: str,
                         request: Optional[PersonConfirmRequest] = None,
                         db: Session = Depends(get_db)):
    """
    Record an officer's explicit confirmation of the person against the
    CURRENT transcript version, chosen by the server (a version cannot be
    supplied). The time is the server's clock, UTC. The optional label is
    free text recorded as unauthenticated. Re-confirming replaces the
    earlier confirmation. Roles are not changed.

    404 without a transcript. 409, storing nothing, if the transcript is
    corrected before the confirmation is stored.
    """
    case_uuid = _require_case(db, case_id)
    ensure_not_approved(db, case_uuid)
    person = _require_person(db, case_uuid, person_id)

    current_id = current_transcript_id(db, case_uuid)
    if current_id is None:
        raise HTTPException(status_code=404, detail="Transcript not found for this case")

    person.confirmed_against_transcript_id = current_id
    person.confirmed_at = utc_now()
    person.confirmed_by_label = request.confirmed_by_label if request else None
    person_uuid = person.id
    _commit_checked(db, case_uuid, "Confirming a person", expected_transcript_id=current_id)
    return _respond(db, case_uuid, person_uuid)
