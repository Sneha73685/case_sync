"""
Officer Authentication Routes

- POST /api/auth/login   badge ID and password; sets the session cookie
- POST /api/auth/logout  ends the current session; clears the cookie
- GET  /api/auth/me      the signed-in officer

There is no registration, password reset or password change endpoint:
officers are provisioned with ``manage_officers.py``. Every failure to sign
in returns the same 401 message, whatever the cause.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from core.auth import (
    LOGIN_FAILED_MESSAGE, authenticate, clear_session_cookie, current_officer,
    set_session_cookie, start_session,
)
from database import get_db
from models.models import Officer, OfficerSession
from schemas.schemas import LoginRequest, OfficerProfile

router = APIRouter()


@router.post("/login", response_model=OfficerProfile)
def login(credentials: LoginRequest, response: Response, db: Session = Depends(get_db)):
    """
    Sign in with a badge ID and password. On success a new session starts
    and its token is set as an HttpOnly cookie. Refused with 401 and one
    generic message for an unknown badge, a wrong password, an inactive
    officer or a locked account.
    """
    officer = authenticate(db, credentials.badge_id, credentials.password)
    if officer is None:
        raise HTTPException(status_code=401, detail=LOGIN_FAILED_MESSAGE)
    token = start_session(db, officer)
    set_session_cookie(response, token)
    response.headers["Cache-Control"] = "no-store"
    return OfficerProfile.model_validate(officer)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    officer: Officer = Depends(current_officer),
    db: Session = Depends(get_db),
):
    """End the current session (it can no longer be used) and clear the cookie."""
    session_id = getattr(request.state, "officer_session_id", None)
    if session_id is not None:
        db.query(OfficerSession).filter(OfficerSession.id == session_id).delete(
            synchronize_session=False
        )
        db.commit()
    clear_session_cookie(response)
    return {"success": True}


@router.get("/me", response_model=OfficerProfile)
def me(response: Response, officer: Officer = Depends(current_officer)):
    """The signed-in officer."""
    response.headers["Cache-Control"] = "no-store"
    return OfficerProfile.model_validate(officer)
