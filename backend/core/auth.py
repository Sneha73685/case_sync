"""
Officer authentication: sign-in, sessions, the current-officer dependency
and the Origin check for state-changing requests.

Sessions are stored in the database (``officer_sessions``) and identified by
a random token carried in an HttpOnly, SameSite=Strict cookie with path
``/api``. Only the token's SHA-256 hash is stored. A session ends at logout,
SESSION_IDLE_MINUTES after the last request, SESSION_MAX_HOURS after sign-in,
or when its officer is deactivated (``manage_officers.py`` deletes the
sessions; this module also refuses any session of an inactive officer).

Sign-in failures are reported with one generic message whatever the cause
(unknown badge, wrong password, inactive officer, locked account). After
LOGIN_MAX_FAILURES consecutive wrong passwords an account is locked for
LOGIN_LOCKOUT_MINUTES.
"""

from datetime import timedelta
from typing import Optional

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session, joinedload

from core.config import settings
from core.security import (
    PASSWORD_MAX_LENGTH, hash_session_token, new_session_token, normalise_badge_id,
    verify_dummy, verify_password,
)
from core.timeutils import utc_now
from database import get_db
from models.models import Officer, OfficerSession

SESSION_COOKIE = "casesync_session"
COOKIE_PATH = "/api"

LOGIN_MAX_FAILURES = 5
LOGIN_LOCKOUT_MINUTES = 15

# last_seen_at is written at most this often, not on every request.
LAST_SEEN_RESOLUTION = timedelta(seconds=60)

LOGIN_FAILED_MESSAGE = "Sign-in failed. Check the badge ID and password."
AUTH_REQUIRED_MESSAGE = "Authentication required. Please sign in."
ORIGIN_REFUSED_MESSAGE = "Request origin not allowed."

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


# ----------------------------------------------------------------- cookies

def _cookie_options() -> dict:
    return {
        "path": COOKIE_PATH,
        "httponly": True,
        "samesite": "strict",
        "secure": settings.SESSION_COOKIE_SECURE,
    }


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE, token, max_age=settings.SESSION_MAX_HOURS * 3600, **_cookie_options()
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, **_cookie_options())


def _clearing_header() -> dict:
    """A Set-Cookie header that removes the session cookie, for error responses."""
    response = Response()
    clear_session_cookie(response)
    return {"set-cookie": response.headers["set-cookie"]}


def _unauthenticated(clear_cookie: bool = False) -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=AUTH_REQUIRED_MESSAGE,
        headers=_clearing_header() if clear_cookie else None,
    )


# ----------------------------------------------------------------- sign-in

def _remove_ended_sessions(db: Session, now) -> None:
    """Delete every session that has passed its absolute or idle limit."""
    idle_cutoff = now - timedelta(minutes=settings.SESSION_IDLE_MINUTES)
    db.query(OfficerSession).filter(
        (OfficerSession.expires_at <= now) | (OfficerSession.last_seen_at <= idle_cutoff)
    ).delete(synchronize_session=False)


def authenticate(db: Session, badge_id: str, password: str) -> Optional[Officer]:
    """
    The officer if ``badge_id`` and ``password`` are correct, the officer is
    active and the account is not locked; otherwise None, for every cause
    alike. A wrong password counts towards the lockout and is committed;
    a success resets the count. Every path performs one scrypt verification,
    so that timing does not reveal whether the badge exists.
    """
    if not isinstance(password, str) or len(password) > PASSWORD_MAX_LENGTH:
        verify_dummy("")
        return None

    badge = normalise_badge_id(badge_id)
    officer = (
        db.query(Officer).filter(Officer.badge_id == badge).first() if badge else None
    )
    if officer is None:
        verify_dummy(password)
        return None

    now = utc_now()
    if officer.locked_until is not None:
        if officer.locked_until > now:
            verify_dummy(password)
            return None
        # The lockout has ended: a fresh count of attempts starts.
        officer.locked_until = None
        officer.failed_login_count = 0

    if not verify_password(password, officer.password_hash):
        officer.failed_login_count = (officer.failed_login_count or 0) + 1
        if officer.failed_login_count >= LOGIN_MAX_FAILURES:
            officer.locked_until = now + timedelta(minutes=LOGIN_LOCKOUT_MINUTES)
            officer.failed_login_count = 0
        db.commit()
        return None

    if not officer.is_active:
        db.commit()  # keeps a lockout reset made above; nothing else changed
        return None

    officer.failed_login_count = 0
    officer.locked_until = None
    officer.last_login_at = now
    db.commit()
    return officer


def start_session(db: Session, officer: Officer) -> str:
    """Create a session for ``officer`` and return its token (stored only as a hash)."""
    now = utc_now()
    _remove_ended_sessions(db, now)
    token = new_session_token()
    db.add(OfficerSession(
        officer_id=officer.id,
        token_hash=hash_session_token(token),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(hours=settings.SESSION_MAX_HOURS),
    ))
    db.commit()
    return token


def end_sessions_of(db: Session, officer: Officer) -> int:
    """Delete every session of ``officer``. The caller commits."""
    return db.query(OfficerSession).filter(
        OfficerSession.officer_id == officer.id
    ).delete(synchronize_session=False)


# ---------------------------------------------------------- current officer

def _session_from_request(request: Request, db: Session) -> Optional[OfficerSession]:
    token = request.cookies.get(SESSION_COOKIE)
    if not token or len(token) > 256:
        return None
    # One query: the session and its officer together.
    return db.query(OfficerSession).options(joinedload(OfficerSession.officer)).filter(
        OfficerSession.token_hash == hash_session_token(token)
    ).first()


def current_officer(request: Request, db: Session = Depends(get_db)) -> Officer:
    """
    FastAPI dependency: the signed-in, active officer, or HTTP 401.

    A session past its absolute or idle limit, or belonging to an inactive
    officer, is deleted and refused, and the response clears the cookie.
    """
    session = _session_from_request(request, db)
    if session is None:
        raise _unauthenticated(clear_cookie=SESSION_COOKIE in request.cookies)

    now = utc_now()
    officer = session.officer
    idle_limit = timedelta(minutes=settings.SESSION_IDLE_MINUTES)
    if (
        now >= session.expires_at
        or now - session.last_seen_at >= idle_limit
        or officer is None
        or not officer.is_active
    ):
        db.delete(session)
        db.commit()
        raise _unauthenticated(clear_cookie=True)

    if now - session.last_seen_at >= LAST_SEEN_RESOLUTION:
        session.last_seen_at = now
        db.commit()

    request.state.officer_session_id = session.id
    return officer


# ------------------------------------------------------------- origin check

def origin_allowed(request: Request) -> bool:
    """
    False for a state-changing request to the API whose Origin header is
    missing or not one of the configured frontend origins. Browsers send
    Origin with every POST/PUT/PATCH/DELETE, same-origin ones included.
    """
    if request.method not in UNSAFE_METHODS or not request.url.path.startswith("/api/"):
        return True
    origin = request.headers.get("origin")
    return origin is not None and origin in settings.CORS_ORIGINS
