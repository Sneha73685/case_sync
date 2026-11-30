"""
Case-level authorisation: which officers may work on a case.

The rule (one rule, applied by the server to every case route):

- A case's officers are its **owner** (the officer who created it, until the
  ownership is transferred) and the officers its owner **assigned** to it
  (table ``case_officers``, 0015_case_officers).
- Only a case's officers can see it or act on it: list it, read it, attach
  or stream its recording, read or correct its transcript, extract, edit
  entities and people, generate or edit the draft, review and decide its
  fields, re-extract, read approval readiness and the hash preview,
  approve, read the snapshot and download its PDF. Reviewing and approving
  need nothing more: every officer of the case may do them (there are no
  roles in CaseSync; see the README's limitations).
- To any other officer the case does not exist: every case route answers
  404 "Case not found", exactly as for an unknown case, before the route
  reads anything else. A case is never revealed by a different answer.
- Only the owner changes who works on the case (assign, unassign, transfer
  ownership); another officer of the case gets 403. Every change is
  audited (case.officer_assigned, case.officer_unassigned,
  case.owner_transferred). An approved case's officers are not changed
  through the API (an approved case is final); an operator can still do it
  with ``manage_officers.py assign-case``, which is audited too.
- There is no administrator role in the API. Administration is done by an
  operator with ``manage_officers.py`` (as officers themselves are), which
  needs direct access to the database.

A case created before 0015 has no officers, so nobody can open it until an
operator assigns it.

``require_case_access`` is a router dependency (main.py): it runs for every
route of a case router whose path has ``{case_id}``, after the signed-in
officer is known. Routes need no check of their own.
"""

from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from core.auth import current_officer
from core.security import normalise_badge_id
from core.timeutils import isoformat_utc, utc_now
from database import get_db
from models.models import CASE_OFFICER_ASSIGNED, CASE_OFFICER_OWNER, Case, CaseOfficer, Officer
from services import audit
from services.case_status import ensure_not_approved

CASE_NOT_FOUND_MESSAGE = "Case not found"
INVALID_CASE_ID_MESSAGE = "Invalid case ID format"
OWNER_ONLY_MESSAGE = (
    "Only the owner of this case can change which officers work on it. Nothing was changed."
)
NO_SUCH_OFFICER_MESSAGE = "No active officer has that badge ID. Nothing was changed."
ALREADY_ASSIGNED_MESSAGE = "That officer already works on this case. Nothing was changed."
NOT_ASSIGNED_MESSAGE = "That officer is not assigned to this case. Nothing was changed."
OWNER_NOT_REMOVABLE_MESSAGE = (
    "The owner cannot be removed from the case. Transfer the ownership instead. Nothing was changed."
)
ALREADY_OWNER_MESSAGE = "That officer already owns this case. Nothing was changed."


def accessible_case_ids(officer: Officer):
    """SELECT of the ids of every case ``officer`` may work on (for IN filters)."""
    return select(CaseOfficer.case_id).where(CaseOfficer.officer_id == officer.id)


def can_access(db: Session, officer: Officer, case_id: UUID) -> bool:
    """True when the case exists and ``officer`` is its owner or assigned to it."""
    return db.query(exists().where(CaseOfficer.case_id == case_id,
                                   CaseOfficer.officer_id == officer.id)).scalar()


def _case_id_of(request: Request) -> Optional[UUID]:
    raw = request.path_params.get("case_id")
    if raw is None:
        return None
    try:
        return UUID(str(raw))
    except ValueError:
        raise HTTPException(status_code=400, detail=INVALID_CASE_ID_MESSAGE)


def require_case_access(request: Request, db: Session = Depends(get_db),
                        officer: Officer = Depends(current_officer)) -> None:
    """
    Router dependency: for a route with ``{case_id}``, 400 for a malformed
    id and 404 "Case not found" unless the signed-in officer may work on
    the case (whether or not it exists). Routes without ``{case_id}`` pass.
    """
    case_id = _case_id_of(request)
    if case_id is not None and not can_access(db, officer, case_id):
        raise HTTPException(status_code=404, detail=CASE_NOT_FOUND_MESSAGE)


def add_owner(db: Session, officer: Officer, case: Case) -> None:
    """Record ``officer`` as the owner of the new ``case`` (the caller commits)."""
    db.add(CaseOfficer(case_id=case.id, officer_id=officer.id, role=CASE_OFFICER_OWNER,
                       assigned_by_officer_id=officer.id, assigned_at=utc_now()))


# ----------------------------------------------------------------- the case's officers

def _rows(db: Session, case_id: UUID) -> List[CaseOfficer]:
    return (db.query(CaseOfficer).filter(CaseOfficer.case_id == case_id)
            .order_by(CaseOfficer.assigned_at, CaseOfficer.id).all())


def _officer_view(row: CaseOfficer) -> Dict[str, Any]:
    officer = row.officer
    return {"id": str(officer.id), "badge_id": officer.badge_id, "label": officer.label,
            "role": row.role, "active": bool(officer.is_active),
            "assigned_at": isoformat_utc(row.assigned_at) if row.assigned_at else None}


def case_officers(db: Session, officer: Officer, case_id: UUID) -> Dict[str, Any]:
    """The case's owner and assigned officers, and whether ``officer`` may change them."""
    rows = _rows(db, case_id)
    owner = next((row for row in rows if row.role == CASE_OFFICER_OWNER), None)
    return {
        "case_id": str(case_id),
        "owner": _officer_view(owner) if owner else None,
        "assigned": [_officer_view(row) for row in rows if row.role == CASE_OFFICER_ASSIGNED],
        "can_manage": owner is not None and owner.officer_id == officer.id,
    }


def _require_owner(db: Session, officer: Officer, case_id: UUID) -> List[CaseOfficer]:
    rows = _rows(db, case_id)
    if not any(row.role == CASE_OFFICER_OWNER and row.officer_id == officer.id for row in rows):
        raise HTTPException(status_code=403, detail=OWNER_ONLY_MESSAGE)
    ensure_not_approved(db, case_id)
    return rows


def find_active_officer(db: Session, badge_id: Any) -> Officer:
    badge = normalise_badge_id(badge_id) if isinstance(badge_id, str) else None
    found = db.query(Officer).filter(Officer.badge_id == badge).first() if badge else None
    if found is None or not found.is_active:
        raise HTTPException(status_code=422, detail=NO_SUCH_OFFICER_MESSAGE)
    return found


def assign(db: Session, officer: Officer, case_id: UUID, badge_id: Any, *, via: str = "api") -> None:
    """Add an assigned officer (owner only through the API); audited; commits."""
    rows = _require_owner(db, officer, case_id) if via == "api" else _rows(db, case_id)
    target = find_active_officer(db, badge_id)
    if any(row.officer_id == target.id for row in rows):
        raise HTTPException(status_code=409, detail=ALREADY_ASSIGNED_MESSAGE)
    db.add(CaseOfficer(case_id=case_id, officer_id=target.id, role=CASE_OFFICER_ASSIGNED,
                       assigned_by_officer_id=officer.id, assigned_at=utc_now()))
    db.flush()
    audit.record(db, officer, "case.officer_assigned", case_id,
                 details={"officer_id": str(target.id), "via": via})
    db.commit()


def unassign(db: Session, officer: Officer, case_id: UUID, officer_id: Any) -> None:
    """Remove an assigned officer (owner only); audited; commits. The owner is never removed."""
    rows = _require_owner(db, officer, case_id)
    try:
        target_id = UUID(str(officer_id))
    except ValueError:
        raise HTTPException(status_code=404, detail=NOT_ASSIGNED_MESSAGE)
    row = next((row for row in rows if row.officer_id == target_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail=NOT_ASSIGNED_MESSAGE)
    if row.role == CASE_OFFICER_OWNER:
        raise HTTPException(status_code=409, detail=OWNER_NOT_REMOVABLE_MESSAGE)
    db.delete(row)
    db.flush()
    audit.record(db, officer, "case.officer_unassigned", case_id,
                 details={"officer_id": str(target_id), "via": "api"})
    db.commit()


def transfer_ownership(db: Session, officer: Officer, case_id: UUID, badge_id: Any, *,
                       via: str = "api") -> None:
    """
    Make the officer with ``badge_id`` the owner; the previous owner no
    longer works on the case (assign them again to keep them). Through the
    API only the owner may; ``via='operator'`` (manage_officers.py) may for
    any case, also one without an owner. Audited; commits.
    """
    rows = _require_owner(db, officer, case_id) if via == "api" else _rows(db, case_id)
    target = find_active_officer(db, badge_id)
    previous = next((row for row in rows if row.role == CASE_OFFICER_OWNER), None)
    if previous is not None and previous.officer_id == target.id:
        raise HTTPException(status_code=409, detail=ALREADY_OWNER_MESSAGE)
    if previous is not None:
        db.delete(previous)
        db.flush()   # the one-owner index holds at every statement
    existing = next((row for row in rows if row.officer_id == target.id), None)
    if existing is not None:
        existing.role = CASE_OFFICER_OWNER
        existing.assigned_by_officer_id = officer.id
        existing.assigned_at = utc_now()
    else:
        db.add(CaseOfficer(case_id=case_id, officer_id=target.id, role=CASE_OFFICER_OWNER,
                           assigned_by_officer_id=officer.id, assigned_at=utc_now()))
    db.flush()
    details = {"officer_id": str(target.id), "via": via}
    if previous is not None:
        details["previous_owner_id"] = str(previous.officer_id)
    audit.record(db, officer, "case.owner_transferred", case_id, details=details)
    db.commit()
