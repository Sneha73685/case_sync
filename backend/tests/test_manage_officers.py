"""
Officer provisioning CLI (manage_officers.py).

Runs against the isolated test database only. Passwords are synthetic and
supplied through a fake interactive prompt; nothing is read from a terminal.
"""

import uuid

import pytest
from alembic import command
from sqlalchemy import create_engine

import manage_officers
from conftest import TEST_ORIGIN
from core.auth import SESSION_COOKIE
from core.security import verify_password
from migration_support import APPROVAL_TIME, HEAD, config
from models.models import Officer, OfficerSession

PASSWORD = "synthetic-cli-password-4"


def _badge():
    return f"CLI-{uuid.uuid4().hex[:10].upper()}"


def _prompt(*answers):
    answers = list(answers)
    asked = []

    def prompt(text):
        asked.append(text)
        return answers.pop(0)

    prompt.asked = asked
    return prompt


@pytest.fixture(autouse=True)
def interactive(monkeypatch):
    monkeypatch.setattr(manage_officers, "_stdin_is_interactive", lambda: True)


def _run(argv, prompt=None, capsys=None):
    code = manage_officers.main(argv, prompt=prompt)
    out = capsys.readouterr() if capsys else None
    return code, out


def _officer(db, badge):
    db.expire_all()
    return db.query(Officer).filter(Officer.badge_id == badge).first()


def _create(badge, capsys, name="Cli Officer", station="Cli Station"):
    return _run(["create", "--badge", badge, "--name", name, "--station", station],
                _prompt(PASSWORD, PASSWORD), capsys)


# ------------------------------------------------------------------ create

def test_create_stores_an_active_officer_with_a_scrypt_hash(db, capsys):
    badge = _badge()
    code, out = _run(["create", "--badge", f" {badge.lower()} ", "--name", "  Cli Officer ",
                      "--station", "Cli Station"], _prompt(PASSWORD, PASSWORD), capsys)

    assert code == 0
    officer = _officer(db, badge)  # stored upper case and trimmed
    assert (officer.name, officer.police_station, officer.is_active) == ("Cli Officer", "Cli Station", True)
    assert officer.password_hash.startswith("scrypt$65536$8$1$")
    assert verify_password(PASSWORD, officer.password_hash)
    assert PASSWORD not in out.out + out.err
    assert "scrypt" not in out.out + out.err


def test_the_created_officer_can_sign_in(db, capsys, anon_client):
    badge = _badge()
    assert _create(badge, capsys)[0] == 0

    response = anon_client.post("/api/auth/login", json={"badge_id": badge, "password": PASSWORD})
    assert response.status_code == 200


def test_the_password_is_asked_for_twice(capsys):
    prompt = _prompt(PASSWORD, PASSWORD)
    _run(["create", "--badge", _badge(), "--name", "N", "--station", "S"], prompt, capsys)
    assert prompt.asked == ["New password: ", "Repeat the password: "]


def test_mismatched_passwords_create_nothing(db, capsys):
    badge = _badge()
    code, out = _run(["create", "--badge", badge, "--name", "N", "--station", "S"],
                     _prompt(PASSWORD, PASSWORD + "-other"), capsys)

    assert code == 1 and "do not match" in out.err
    assert _officer(db, badge) is None


@pytest.mark.parametrize("password, reason", [
    ("short-pass", "at least 12"),
    ("aaaaaaaaaaaaaaaa", "repeat"),
    (" leading-space-pw", "space"),
])
def test_weak_passwords_are_refused(db, capsys, password, reason):
    badge = _badge()
    code, out = _run(["create", "--badge", badge, "--name", "N", "--station", "S"],
                     _prompt(password, password), capsys)

    assert code == 1 and reason in out.err
    assert password not in out.err
    assert _officer(db, badge) is None


def test_the_password_may_not_be_the_badge_id(db, capsys):
    badge = "CLI-BADGE-AS-PASSWORD"
    code, out = _run(["create", "--badge", badge, "--name", "N", "--station", "S"],
                     _prompt(badge.lower(), badge.lower()), capsys)
    assert code == 1 and "badge ID" in out.err
    assert _officer(db, badge) is None


def test_a_duplicate_badge_is_refused(db, capsys):
    badge = _badge()
    assert _create(badge, capsys)[0] == 0

    code, out = _create(badge, capsys, name="Somebody Else")

    assert code == 1 and "already exists" in out.err
    assert _officer(db, badge).name == "Cli Officer"


@pytest.mark.parametrize("args, message", [
    (["--badge", "bad badge!", "--name", "N", "--station", "S"], "Invalid badge ID"),
    (["--badge", "CLI-X1", "--name", "  ", "--station", "S"], "Name is required"),
    (["--badge", "CLI-X2", "--name", "N‮", "--station", "S"], "not allowed"),
    (["--badge", "CLI-X3", "--name", "N", "--station", "S\x00"], "not allowed"),
])
def test_invalid_officer_details_are_refused_before_any_password_is_asked(db, capsys, args, message):
    prompt = _prompt()
    code, out = _run(["create", *args], prompt, capsys)

    assert code == 1 and message in out.err
    assert prompt.asked == []


def test_hindi_names_are_accepted(db, capsys):
    badge = _badge()
    assert _create(badge, capsys, name="निरीक्षक कृष्णा", station="मुख्य थाना")[0] == 0
    assert _officer(db, badge).name == "निरीक्षक कृष्णा"


@pytest.mark.parametrize("flag", ["--password", "--pass", "-p"])
def test_passwords_are_never_accepted_as_arguments(flag, capsys):
    with pytest.raises(SystemExit):
        manage_officers.main(["create", "--badge", _badge(), "--name", "N", "--station", "S",
                              flag, PASSWORD])


def test_a_non_interactive_terminal_is_refused(db, capsys, monkeypatch):
    monkeypatch.setattr(manage_officers, "_stdin_is_interactive", lambda: False)
    badge = _badge()

    code, out = _run(["create", "--badge", badge, "--name", "N", "--station", "S"],
                     _prompt(PASSWORD, PASSWORD), capsys)

    assert code == 1 and "interactive terminal" in out.err
    assert _officer(db, badge) is None


def test_there_is_no_delete_command():
    commands = manage_officers.build_parser()._subparsers._group_actions[0].choices
    assert set(commands) == {"create", "set-password", "deactivate", "activate", "list", "assign-case"}


# ------------------------------------------------------------------ other commands

def _signed_in_client(badge):
    from fastapi.testclient import TestClient
    from main import app

    test_client = TestClient(app, raise_server_exceptions=False, headers={"Origin": TEST_ORIGIN})
    test_client.__enter__()
    assert test_client.post("/api/auth/login",
                            json={"badge_id": badge, "password": PASSWORD}).status_code == 200
    return test_client


def test_deactivate_ends_every_session_and_blocks_sign_in(db, capsys):
    badge = _badge()
    _create(badge, capsys)
    browser = _signed_in_client(badge)
    try:
        code, out = _run(["deactivate", "--badge", badge], capsys=capsys)

        assert code == 0 and "1 session(s) ended" in out.out
        officer = _officer(db, badge)
        assert officer.is_active is False
        assert db.query(OfficerSession).filter(OfficerSession.officer_id == officer.id).count() == 0
        assert browser.get("/api/review/stats").status_code == 401
        assert browser.post("/api/auth/login",
                            json={"badge_id": badge, "password": PASSWORD}).status_code == 401
    finally:
        browser.__exit__(None, None, None)


def test_activate_allows_sign_in_again_and_clears_a_lockout(db, capsys, anon_client):
    from core.timeutils import utc_now
    from datetime import timedelta

    badge = _badge()
    _create(badge, capsys)
    _run(["deactivate", "--badge", badge], capsys=capsys)
    officer = _officer(db, badge)
    officer.locked_until = utc_now() + timedelta(minutes=10)
    officer.failed_login_count = 3
    db.commit()

    assert _run(["activate", "--badge", badge], capsys=capsys)[0] == 0

    officer = _officer(db, badge)
    assert (officer.is_active, officer.locked_until, officer.failed_login_count) == (True, None, 0)
    assert anon_client.post("/api/auth/login",
                            json={"badge_id": badge, "password": PASSWORD}).status_code == 200


def test_set_password_replaces_the_hash_and_ends_sessions(db, capsys):
    badge = _badge()
    _create(badge, capsys)
    old_hash = _officer(db, badge).password_hash
    browser = _signed_in_client(badge)
    new_password = "another-synthetic-pass-9"
    try:
        code, out = _run(["set-password", "--badge", badge], _prompt(new_password, new_password), capsys)

        assert code == 0 and "1 session(s) ended" in out.out
        officer = _officer(db, badge)
        assert officer.password_hash != old_hash
        assert verify_password(new_password, officer.password_hash)
        assert not verify_password(PASSWORD, officer.password_hash)
        assert browser.cookies.get(SESSION_COOKIE)  # the browser still holds the old token...
        assert browser.get("/api/auth/me").status_code == 401  # ...which no longer works
    finally:
        browser.__exit__(None, None, None)


@pytest.mark.parametrize("command_name", ["set-password", "deactivate", "activate"])
def test_unknown_badges_are_reported(capsys, command_name):
    code, out = _run([command_name, "--badge", _badge()], _prompt(PASSWORD, PASSWORD), capsys)
    assert code == 1 and "No officer with badge ID" in out.err


def test_list_shows_officers_but_never_hashes(db, capsys):
    badge = _badge()
    _create(badge, capsys)

    code, out = _run(["list"], capsys=capsys)

    assert code == 0
    assert badge in out.out and "Cli Officer" in out.out and "active" in out.out
    assert "scrypt" not in out.out and PASSWORD not in out.out


# ------------------------------------------------------------------ database safety

def test_a_missing_database_is_refused_and_not_created(tmp_path, monkeypatch, capsys):
    import database

    missing = tmp_path / "missing.db"
    engine = create_engine(f"sqlite:///{missing}")
    monkeypatch.setattr(database, "engine", engine)
    try:
        code, out = _run(["list"], capsys=capsys)
    finally:
        engine.dispose()

    assert code == 1 and "does not exist" in out.err
    assert not missing.exists()
    assert str(tmp_path) not in out.err  # the location is never printed


def test_a_database_at_an_older_revision_is_refused_and_not_migrated(tmp_path, monkeypatch, capsys):
    import database
    from migration_support import revision

    older = tmp_path / "older.db"
    command.upgrade(config(older), APPROVAL_TIME)
    engine = create_engine(f"sqlite:///{older}")
    monkeypatch.setattr(database, "engine", engine)
    try:
        code, out = _run(["create", "--badge", _badge(), "--name", "N", "--station", "S"],
                         _prompt(PASSWORD, PASSWORD), capsys)
    finally:
        engine.dispose()

    assert code == 1 and f"this code requires {HEAD}" in out.err
    assert revision(older) == [APPROVAL_TIME]
