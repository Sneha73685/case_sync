"""
CaseSync officer provisioning.

The only way to create officers or set their passwords: there is no
registration or password endpoint. Run from backend/ against the database
configured by DATABASE_URL (as the application uses it):

    python manage_officers.py create --badge MH-1234 --name "A. Sharma" --station "Central"
    python manage_officers.py set-password --badge MH-1234
    python manage_officers.py deactivate --badge MH-1234
    python manage_officers.py activate --badge MH-1234
    python manage_officers.py list

Passwords are typed at an interactive prompt (twice, not echoed). They are
never accepted as arguments, environment variables or piped input, and are
never printed or logged. The database must already be at the migration
head: this tool never creates, initialises or migrates a database, and
refuses to run otherwise. Officers are never deleted; deactivating one ends
all of their sessions immediately.
"""

import argparse
import getpass
import sys
from typing import Callable, Optional

from core.security import (
    clean_text_field, hash_password, normalise_badge_id, password_problem,
)
from core.timeutils import utc_now

EXIT_OK = 0
EXIT_ERROR = 1


class ToolError(Exception):
    """A refusal with a message that is safe to print."""


def _stdin_is_interactive() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


def read_new_password(badge_id: str, prompt: Callable[[str], str] = None) -> str:
    """Ask twice for a new password at an interactive prompt."""
    if not _stdin_is_interactive():
        raise ToolError(
            "Passwords must be typed at an interactive terminal. "
            "(With Docker, use `docker compose run --rm -it backend ...`.)"
        )
    prompt = prompt or getpass.getpass
    password = prompt("New password: ")
    problem = password_problem(password, badge_id)
    if problem:
        raise ToolError(problem)
    if prompt("Repeat the password: ") != password:
        raise ToolError("The passwords do not match. Nothing was changed.")
    return password


def _open_database():
    """
    A session on the configured database, after the read-only schema check
    (which refuses a missing file, an unmanaged database or any revision
    other than the head, and never creates or changes anything).
    """
    from database import SchemaRevisionError, SessionLocal, schema_error_message, verify_schema_revision

    try:
        verify_schema_revision()
    except SchemaRevisionError as exc:
        raise ToolError(f"Database schema check failed: {schema_error_message(exc)}") from None
    except Exception as exc:
        # Other messages can carry the database URL; never print them.
        raise ToolError(
            f"Database schema check failed ({type(exc).__name__}). Nothing was changed."
        ) from None
    return SessionLocal()


def _badge(value: str) -> str:
    badge = normalise_badge_id(value)
    if badge is None:
        raise ToolError(
            "Invalid badge ID: use 1-32 characters from A-Z, 0-9, '/', '.', '_' and '-'."
        )
    return badge


def _find(db, badge: str):
    from models.models import Officer

    officer = db.query(Officer).filter(Officer.badge_id == badge).first()
    if officer is None:
        raise ToolError(f"No officer with badge ID {badge}.")
    return officer


def cmd_create(args, prompt=None) -> str:
    from models.models import Officer

    badge = _badge(args.badge)
    try:
        name = clean_text_field(args.name, "Name")
        station = clean_text_field(args.station, "Police station")
    except ValueError as exc:
        raise ToolError(str(exc)) from None
    with _open_database() as db:
        if db.query(Officer).filter(Officer.badge_id == badge).first() is not None:
            raise ToolError(f"An officer with badge ID {badge} already exists. Nothing was changed.")
        password = read_new_password(badge, prompt)
        now = utc_now()
        db.add(Officer(
            badge_id=badge, name=name, police_station=station,
            password_hash=hash_password(password), is_active=True,
            failed_login_count=0, created_at=now, updated_at=now,
        ))
        db.commit()
    return f"Created officer {badge} ({name}, {station}). They can now sign in."


def cmd_set_password(args, prompt=None) -> str:
    from core.auth import end_sessions_of

    badge = _badge(args.badge)
    with _open_database() as db:
        officer = _find(db, badge)
        password = read_new_password(badge, prompt)
        officer.password_hash = hash_password(password)
        officer.failed_login_count = 0
        officer.locked_until = None
        ended = end_sessions_of(db, officer)
        db.commit()
    return f"Password set for {badge}; {ended} session(s) ended, any lockout cleared."


def cmd_deactivate(args, prompt=None) -> str:
    from core.auth import end_sessions_of

    badge = _badge(args.badge)
    with _open_database() as db:
        officer = _find(db, badge)
        officer.is_active = False
        ended = end_sessions_of(db, officer)
        db.commit()
    return f"Deactivated {badge}; {ended} session(s) ended. They can no longer sign in."


def cmd_activate(args, prompt=None) -> str:
    badge = _badge(args.badge)
    with _open_database() as db:
        officer = _find(db, badge)
        officer.is_active = True
        officer.failed_login_count = 0
        officer.locked_until = None
        db.commit()
    return f"Activated {badge}; any lockout cleared. They can sign in again."


def cmd_list(args, prompt=None) -> str:
    from models.models import Officer

    with _open_database() as db:
        officers = db.query(Officer).order_by(Officer.badge_id).all()
        now = utc_now()
        rows = [(
            o.badge_id, o.name, o.police_station,
            "active" if o.is_active else "inactive",
            "locked" if o.locked_until and o.locked_until > now else "",
            o.last_login_at.strftime("%Y-%m-%d %H:%M UTC") if o.last_login_at else "never",
        ) for o in officers]
    if not rows:
        return "No officers. Create one with: python manage_officers.py create --help"
    header = ("BADGE", "NAME", "STATION", "STATUS", "LOCK", "LAST SIGN-IN")
    widths = [max(len(str(r[i])) for r in rows + [header]) for i in range(len(header))]
    lines = ["  ".join(str(v).ljust(w) for v, w in zip(row, widths)).rstrip()
             for row in [header] + rows]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="manage_officers.py",
        description="Create and manage CaseSync officers. Passwords are only ever "
                    "typed at an interactive prompt.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="Create an active officer (prompts for a password)")
    create.add_argument("--badge", required=True, help="Badge ID (stored upper case)")
    create.add_argument("--name", required=True, help="Officer name")
    create.add_argument("--station", required=True, help="Police station")
    create.set_defaults(handler=cmd_create)

    for name, handler, text in (
        ("set-password", cmd_set_password, "Set a new password (prompts); ends all sessions"),
        ("deactivate", cmd_deactivate, "Stop an officer signing in; ends all sessions"),
        ("activate", cmd_activate, "Allow a deactivated officer to sign in again"),
    ):
        command = sub.add_parser(name, help=text)
        command.add_argument("--badge", required=True, help="Badge ID")
        command.set_defaults(handler=handler)

    sub.add_parser("list", help="List officers (never shows passwords or hashes)").set_defaults(
        handler=cmd_list)
    return parser


def main(argv: Optional[list] = None, prompt: Callable[[str], str] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        print(args.handler(args, prompt))
    except ToolError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\nCancelled. Nothing was changed.", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
