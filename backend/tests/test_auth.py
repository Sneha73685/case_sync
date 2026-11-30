"""
Officer authentication (core/security.py, core/auth.py, routes/auth.py).

Everything runs on the isolated test database with synthetic officers and
passwords that exist only for this test run.
"""

import hashlib
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_OFFICER_BADGE, TEST_ORIGIN, create_officer
from core import auth, security
from core.auth import (
    AUTH_REQUIRED_MESSAGE, LOGIN_FAILED_MESSAGE, ORIGIN_REFUSED_MESSAGE, SESSION_COOKIE,
)
from core.config import settings
from core.timeutils import utc_now
from models.models import Officer, OfficerSession

PASSWORD = "synthetic-auth-password-7"


def _badge():
    return f"AUTH-{uuid.uuid4().hex[:10].upper()}"


@pytest.fixture()
def officer():
    """A new active synthetic officer: (badge, officer id)."""
    badge = _badge()
    return badge, create_officer(badge, PASSWORD, name="Auth Officer", station="Auth Station")


def _login(test_client, badge, password=PASSWORD):
    return test_client.post("/api/auth/login", json={"badge_id": badge, "password": password})


def _fresh_client(**headers):
    from main import app

    return TestClient(app, raise_server_exceptions=False, headers={"Origin": TEST_ORIGIN, **headers})


def _officer_row(db, officer_id):
    db.expire_all()
    return db.query(Officer).filter(Officer.id == officer_id).one()


def _signed_in_twelve_hours_ago(session):
    """Move a session to just past its absolute limit (still recently active)."""
    now = utc_now()
    session.created_at = now - timedelta(hours=settings.SESSION_MAX_HOURS, seconds=1)
    session.expires_at = now - timedelta(seconds=1)


def _sessions(db, officer_id):
    db.expire_all()
    return db.query(OfficerSession).filter(OfficerSession.officer_id == officer_id).all()


# ============================================================ password hashing

def test_password_hash_format_and_parameters():
    stored = security.hash_password(PASSWORD)
    scheme, n, r, p, salt, key = stored.split("$")

    assert (scheme, n, r, p) == ("scrypt", "65536", "8", "1")
    import base64
    assert len(base64.b64decode(salt)) == 16
    assert len(base64.b64decode(key)) == 32
    assert PASSWORD not in stored


def test_password_verification():
    stored = security.hash_password(PASSWORD)

    assert security.verify_password(PASSWORD, stored)
    assert not security.verify_password(PASSWORD + "x", stored)
    assert not security.verify_password("", stored)
    assert not security.verify_password(None, stored)


def test_each_hash_has_its_own_salt():
    assert security.hash_password(PASSWORD) != security.hash_password(PASSWORD)


@pytest.mark.parametrize("stored", [
    "", "plain", "scrypt$65536$8$1$bad", "bcrypt$65536$8$1$c2FsdA==$a2V5",
    "scrypt$3$8$1$c2FsdHNhbHRzYWx0c2FsdA==$a2V5",          # N not a power of two
    "scrypt$1073741824$8$1$c2FsdHNhbHRzYWx0c2FsdA==$a2V5",  # N far beyond the bound
    "scrypt$65536$8$1$c2FsdA==$a2V5",                       # salt too short
])
def test_malformed_stored_hashes_never_verify(stored):
    assert security.verify_password(PASSWORD, stored) is False


def test_verification_uses_a_constant_time_comparison(monkeypatch):
    calls = []
    real = security.hmac.compare_digest
    monkeypatch.setattr(security.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))

    security.verify_password(PASSWORD, security.hash_password(PASSWORD))

    assert calls == [1]


def test_over_long_passwords_are_neither_hashed_nor_verified():
    with pytest.raises(ValueError):
        security.hash_password("x" * (security.PASSWORD_MAX_LENGTH + 1))
    assert not security.verify_password("x" * (security.PASSWORD_MAX_LENGTH + 1),
                                        security.hash_password(PASSWORD))


@pytest.mark.parametrize("raw, stored", [
    (" ab-12 ", "AB-12"), ("mh/1234", "MH/1234"), ("a.b_c-d", "A.B_C-D"),
    ("", None), ("has space", None), ("x" * 33, None), ("ÄB", None), ("ab;drop", None),
])
def test_badge_id_normalisation(raw, stored):
    assert security.normalise_badge_id(raw) == stored


def test_session_tokens_are_random_and_stored_as_sha256():
    token = security.new_session_token()
    assert len(token) >= 43 and token != security.new_session_token()
    assert security.hash_session_token(token) == hashlib.sha256(token.encode()).hexdigest()


# ============================================================ login

def test_valid_login_returns_the_profile_and_sets_a_secure_cookie(db, officer, anon_client):
    badge, officer_id = officer

    response = _login(anon_client, badge)

    assert response.status_code == 200
    assert response.json() == {"id": str(officer_id), "badge_id": badge, "name": "Auth Officer",
                               "police_station": "Auth Station"}
    assert "password" not in response.text and "scrypt" not in response.text
    assert response.headers["cache-control"] == "no-store"
    cookie = response.headers["set-cookie"]
    attributes = [part.strip().lower() for part in cookie.split(";")]
    assert attributes[0].startswith(f"{SESSION_COOKIE}=")
    assert "httponly" in attributes
    assert "samesite=strict" in attributes
    assert "path=/api" in attributes
    assert f"max-age={settings.SESSION_MAX_HOURS * 3600}" in attributes
    assert "secure" not in attributes  # SESSION_COOKIE_SECURE is false in development

    row = _officer_row(db, officer_id)
    assert row.last_login_at is not None and row.failed_login_count == 0


def test_the_secure_attribute_follows_the_setting(officer, anon_client, monkeypatch):
    monkeypatch.setattr(settings, "SESSION_COOKIE_SECURE", True)
    response = _login(anon_client, officer[0])

    assert response.status_code == 200
    assert "secure" in [part.strip().lower() for part in response.headers["set-cookie"].split(";")]


def test_only_the_hash_of_the_session_token_is_stored(db, officer, anon_client):
    badge, officer_id = officer
    token = _login(anon_client, badge).cookies[SESSION_COOKIE]

    stored = [session.token_hash for session in _sessions(db, officer_id)]
    assert stored == [hashlib.sha256(token.encode()).hexdigest()]
    assert token not in stored


def test_badge_ids_are_matched_case_insensitively(officer, anon_client):
    assert _login(anon_client, f"  {officer[0].lower()} ").status_code == 200


@pytest.mark.parametrize("case", ["wrong password", "unknown badge", "invalid badge", "inactive"])
def test_every_failed_login_gives_the_same_answer(db, officer, anon_client, case):
    badge, officer_id = officer
    if case == "inactive":
        row = _officer_row(db, officer_id)
        row.is_active = False
        db.commit()
    credentials = {
        "wrong password": (badge, PASSWORD + "-wrong"),
        "unknown badge": (_badge(), PASSWORD),
        "invalid badge": ("not a badge!", PASSWORD),
        "inactive": (badge, PASSWORD),  # the right password
    }[case]

    response = _login(anon_client, *credentials)

    assert response.status_code == 401
    assert response.json() == {"detail": LOGIN_FAILED_MESSAGE}
    assert "set-cookie" not in response.headers
    assert anon_client.get("/api/auth/me").status_code == 401


def test_unknown_badges_cost_a_password_verification(anon_client, monkeypatch):
    """Timing must not reveal whether a badge exists: a dummy hash is verified."""
    calls = []
    monkeypatch.setattr(auth, "verify_dummy", lambda password: calls.append(password))

    assert _login(anon_client, _badge()).status_code == 401
    assert calls == [PASSWORD]


@pytest.mark.parametrize("body", [
    {}, {"badge_id": "X"}, {"password": "x"}, {"badge_id": "", "password": "x"},
    {"badge_id": "X", "password": "x" * 1025},
])
def test_malformed_login_requests_are_refused_before_hashing(anon_client, body, monkeypatch):
    monkeypatch.setattr(security, "_scrypt", lambda *a, **k: pytest.fail("hashed"))
    assert anon_client.post("/api/auth/login", json=body).status_code == 422


# ============================================================ lockout

def test_five_consecutive_failures_lock_the_account_for_fifteen_minutes(db, officer, anon_client):
    badge, officer_id = officer
    for attempt in range(1, 5):
        assert _login(anon_client, badge, "wrong-password-x").status_code == 401
        assert _officer_row(db, officer_id).failed_login_count == attempt
    before = utc_now()
    assert _login(anon_client, badge, "wrong-password-x").status_code == 401

    row = _officer_row(db, officer_id)
    assert row.locked_until is not None
    assert before + timedelta(minutes=15) <= row.locked_until <= utc_now() + timedelta(minutes=15)

    # While locked, even the right password is refused, with the same message
    response = _login(anon_client, badge)
    assert (response.status_code, response.json()) == (401, {"detail": LOGIN_FAILED_MESSAGE})
    assert _sessions(db, officer_id) == []


def test_a_locked_account_can_sign_in_again_after_the_lockout(db, officer, anon_client):
    badge, officer_id = officer
    for _ in range(5):
        _login(anon_client, badge, "wrong-password-x")
    row = _officer_row(db, officer_id)
    row.locked_until = utc_now() - timedelta(seconds=1)  # the 15 minutes have passed
    db.commit()

    assert _login(anon_client, badge).status_code == 200
    row = _officer_row(db, officer_id)
    assert (row.locked_until, row.failed_login_count) == (None, 0)


def test_after_a_lockout_a_new_count_of_five_starts(db, officer, anon_client):
    badge, officer_id = officer
    for _ in range(5):
        _login(anon_client, badge, "wrong-password-x")
    row = _officer_row(db, officer_id)
    row.locked_until = utc_now() - timedelta(seconds=1)
    db.commit()

    assert _login(anon_client, badge, "wrong-password-x").status_code == 401
    row = _officer_row(db, officer_id)
    assert (row.locked_until, row.failed_login_count) == (None, 1)


def test_a_successful_login_resets_the_failure_count(db, officer, anon_client):
    badge, officer_id = officer
    for _ in range(4):
        _login(anon_client, badge, "wrong-password-x")
    assert _login(anon_client, badge).status_code == 200
    assert _officer_row(db, officer_id).failed_login_count == 0
    for _ in range(4):
        _login(anon_client, badge, "wrong-password-x")
    assert _officer_row(db, officer_id).locked_until is None


# ============================================================ session lifecycle

def test_me_requires_a_session_and_returns_the_signed_in_officer(officer, anon_client):
    assert anon_client.get("/api/auth/me").status_code == 401
    _login(anon_client, officer[0])

    response = anon_client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json()["badge_id"] == officer[0]
    assert response.headers["cache-control"] == "no-store"


def test_logout_invalidates_the_session(db, officer, anon_client):
    badge, officer_id = officer
    token = _login(anon_client, badge).cookies[SESSION_COOKIE]

    response = anon_client.post("/api/auth/logout")

    assert response.status_code == 200
    assert f'{SESSION_COOKIE}=""' in response.headers["set-cookie"]
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert _sessions(db, officer_id) == []
    # The old token no longer works, even when presented again
    with _fresh_client(Cookie=f"{SESSION_COOKIE}={token}") as replay:
        assert replay.get("/api/auth/me").status_code == 401


def test_logout_ends_only_the_current_session(db, officer):
    badge, officer_id = officer
    with _fresh_client() as first, _fresh_client() as second:
        _login(first, badge)
        _login(second, badge)
        assert len(_sessions(db, officer_id)) == 2

        assert first.post("/api/auth/logout").status_code == 200

        assert first.get("/api/auth/me").status_code == 401
        assert second.get("/api/auth/me").status_code == 200


def test_an_idle_session_expires(db, officer, anon_client):
    badge, officer_id = officer
    _login(anon_client, badge)
    session = _sessions(db, officer_id)[0]
    session.last_seen_at = utc_now() - timedelta(minutes=settings.SESSION_IDLE_MINUTES, seconds=1)
    db.commit()

    response = anon_client.get("/api/auth/me")

    assert (response.status_code, response.json()) == (401, {"detail": AUTH_REQUIRED_MESSAGE})
    assert "max-age=0" in response.headers["set-cookie"].lower()  # the cookie is cleared
    assert _sessions(db, officer_id) == []


def test_activity_keeps_a_session_alive_until_the_absolute_limit(db, officer, anon_client):
    badge, officer_id = officer
    _login(anon_client, badge)
    session = _sessions(db, officer_id)[0]
    session.last_seen_at = utc_now() - timedelta(minutes=settings.SESSION_IDLE_MINUTES - 1)
    db.commit()

    assert anon_client.get("/api/auth/me").status_code == 200
    refreshed = _sessions(db, officer_id)[0]
    assert refreshed.last_seen_at >= utc_now() - timedelta(seconds=5)  # activity was recorded

    _signed_in_twelve_hours_ago(refreshed)
    db.commit()
    assert anon_client.get("/api/auth/me").status_code == 401
    assert _sessions(db, officer_id) == []


def test_sessions_are_created_with_the_configured_limits(db, officer, anon_client):
    badge, officer_id = officer
    _login(anon_client, badge)
    session = _sessions(db, officer_id)[0]

    assert session.expires_at - session.created_at == timedelta(hours=settings.SESSION_MAX_HOURS)
    assert settings.SESSION_IDLE_MINUTES == 30 and settings.SESSION_MAX_HOURS == 12


def test_last_seen_is_not_written_on_every_request(db, officer, anon_client):
    badge, officer_id = officer
    _login(anon_client, badge)
    first = _sessions(db, officer_id)[0].last_seen_at

    for _ in range(3):
        assert anon_client.get("/api/auth/me").status_code == 200

    assert _sessions(db, officer_id)[0].last_seen_at == first


def test_ended_sessions_are_removed_at_the_next_login(db, officer):
    badge, officer_id = officer
    with _fresh_client() as old:
        _login(old, badge)
    _signed_in_twelve_hours_ago(_sessions(db, officer_id)[0])
    db.commit()

    with _fresh_client() as new:
        _login(new, badge)

    assert len(_sessions(db, officer_id)) == 1


def test_deactivating_an_officer_ends_their_session_immediately(db, officer, anon_client):
    badge, officer_id = officer
    _login(anon_client, badge)
    assert anon_client.get("/api/review/stats").status_code == 200

    row = _officer_row(db, officer_id)
    row.is_active = False  # even before manage_officers.py deletes the sessions
    db.commit()

    assert anon_client.get("/api/review/stats").status_code == 401
    assert _sessions(db, officer_id) == []


@pytest.mark.parametrize("cookie", ["forged-token", "", "x" * 300])
def test_unknown_or_malformed_tokens_are_refused(cookie):
    with _fresh_client(Cookie=f"{SESSION_COOKIE}={cookie}") as forged:
        assert forged.get("/api/review/stats").status_code == 401


# ============================================================ origin check

@pytest.mark.parametrize("method, path", [
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/review/cases"),
    ("PUT", f"/api/review/status/{uuid.uuid4()}"),
    ("PATCH", f"/api/review/case/{uuid.uuid4()}"),
    ("DELETE", f"/api/review/case/{uuid.uuid4()}"),
])
@pytest.mark.parametrize("origin", [None, "http://evil.example", "http://localhost:8000",
                                    "http://localhost:3000", "null"])
def test_state_changing_requests_from_other_origins_are_refused(client, method, path, origin):
    """Refused before authentication or validation, even with a valid session."""
    headers = {"Origin": origin} if origin else {}
    if origin is None:
        # The signed-in client sends the allowed Origin by default; remove it
        request = client.build_request(method, path, json={})
        request.headers.pop("origin", None)
        response = client.send(request)
    else:
        response = client.request(method, path, json={}, headers=headers)

    assert response.status_code == 403
    assert response.json() == {"detail": ORIGIN_REFUSED_MESSAGE}


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://localhost:5174"])
def test_the_configured_frontend_origins_are_allowed(officer, origin):
    with _fresh_client(Origin=origin) as browser:
        assert _login(browser, officer[0]).status_code == 200
        assert browser.post("/api/review/cases", json={
            "police_station": "Synthetic P.S.", "complainant_name": "Synthetic Person"}
        ).status_code == 201


def test_safe_requests_need_no_origin(client):
    request = client.build_request("GET", "/api/review/stats")
    request.headers.pop("origin", None)
    assert client.send(request).status_code == 200


# ============================================================ route protection

def _api_routes():
    import fastapi.routing
    from main import app

    flatten = getattr(fastapi.routing, "iter_route_contexts", None)
    routes = set()
    for route in (flatten(app.routes) if flatten else app.routes):
        path = getattr(route, "path", None) or ""
        if path.startswith("/api/"):
            for method in (getattr(route, "methods", None) or set()) - {"HEAD", "OPTIONS"}:
                routes.add((method, path))
    return sorted(routes)


PUBLIC_API_ROUTES = {("POST", "/api/auth/login")}


def test_the_route_list_is_complete():
    routes = _api_routes()
    assert len(routes) >= 30
    assert PUBLIC_API_ROUTES <= set(routes)
    assert {path.split("/")[2] for _, path in routes} == {
        "auth", "cases", "upload", "ner", "fir", "review", "pdf", "people", "fields"}


@pytest.mark.parametrize("method, path", [r for r in _api_routes() if r not in PUBLIC_API_ROUTES])
def test_every_application_api_route_requires_a_signed_in_officer(anon_client, method, path):
    url = path.format(case_id=uuid.uuid4(), person_id=uuid.uuid4(), role="WITNESS", officer_id=uuid.uuid4())

    response = anon_client.request(method, url, json={"content": "x", "status": "REVIEWED"})

    assert response.status_code == 401, f"{method} {path}"
    assert response.json() == {"detail": AUTH_REQUIRED_MESSAGE}


def test_unauthenticated_requests_change_nothing(db, anon_client):
    from models.models import Case

    before = db.query(Case).count()
    response = anon_client.post("/api/review/cases", json={
        "police_station": "Synthetic P.S.", "complainant_name": "Synthetic Person"})

    assert response.status_code == 401
    db.expire_all()
    assert db.query(Case).count() == before


def test_authenticated_requests_reach_the_application(client):
    assert client.get("/api/review/stats").status_code == 200
    assert client.get("/api/review/cases").status_code == 200
    assert client.get("/api/auth/me").json()["badge_id"] == TEST_OFFICER_BADGE


def test_health_and_root_stay_public(anon_client):
    assert anon_client.get("/health").status_code == 200
    root = anon_client.get("/")
    assert root.status_code == 200 and root.json()["documentation"] is None


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_documentation_is_not_served_without_debug(anon_client, path):
    assert settings.DEBUG is False
    assert anon_client.get(path).status_code == 404


def test_there_is_no_registration_or_password_endpoint():
    paths = {path for _, path in _api_routes() if path.startswith("/api/auth/")}
    assert paths == {"/api/auth/login", "/api/auth/logout", "/api/auth/me"}
