"""
Password hashing, session tokens and officer field validation.

Only the Python standard library is used (hashlib.scrypt, hmac, secrets).

Password hashes are self-describing text:

    scrypt$<N>$<r>$<p>$<salt, base64>$<derived key, base64>

so that the cost parameters can be raised later without invalidating
existing hashes. A password is never stored, logged or returned. Session
tokens are random; only their SHA-256 hex digest is stored.
"""

import base64
import hashlib
import hmac
import re
import secrets
import unicodedata
from typing import Optional

# Approved cost: N=2^16, r=8, p=1 (64 MiB of memory per hash).
SCRYPT_N = 2 ** 16
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
KEY_BYTES = 32
HASH_SCHEME = "scrypt"

# Accepted when verifying a stored hash. Bounds keep a malformed stored hash
# from requesting an unbounded amount of memory or time.
_MIN_N, _MAX_N = 2 ** 14, 2 ** 20
_MAX_R, _MAX_P = 32, 16

PASSWORD_MIN_LENGTH = 12
# Upper bound on any password the server will hash (login included), so a
# huge request body cannot be used to make hashing expensive.
PASSWORD_MAX_LENGTH = 1024

BADGE_ID_MAX_LENGTH = 32
_BADGE_ID = re.compile(r"[A-Z0-9/._-]{1,32}")

TEXT_FIELD_MAX_LENGTH = 255
# Zero-width non-joiner / joiner: format characters that Devanagari text
# can legitimately contain. Every other format character is refused.
_ALLOWED_FORMAT_CHARACTERS = {"‌", "‍"}
_REFUSED_CATEGORIES = {"Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp"}

SESSION_TOKEN_BYTES = 32


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p,
        maxmem=2 * 128 * n * r + 1024 * 1024, dklen=KEY_BYTES,
    )


def hash_password(password: str) -> str:
    """A new scrypt hash of ``password`` with a fresh random 16-byte salt."""
    if not isinstance(password, str) or not password:
        raise ValueError("A password is required.")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValueError("The password is too long.")
    salt = secrets.token_bytes(SALT_BYTES)
    key = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"{HASH_SCHEME}${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(key)}"


def _parse(stored: str) -> Optional[tuple]:
    try:
        scheme, n, r, p, salt, key = stored.split("$")
        n, r, p = int(n), int(r), int(p)
        salt = base64.b64decode(salt, validate=True)
        key = base64.b64decode(key, validate=True)
    except (AttributeError, ValueError):
        return None
    if scheme != HASH_SCHEME or not (_MIN_N <= n <= _MAX_N) or n & (n - 1):
        return None
    if not (1 <= r <= _MAX_R and 1 <= p <= _MAX_P) or len(salt) < SALT_BYTES or not key:
        return None
    return n, r, p, salt, key


def verify_password(password: str, stored: str) -> bool:
    """
    True only if ``password`` matches the stored hash. A malformed stored
    hash, a non-string or an over-long password is a mismatch, never an
    error. The comparison is constant-time (hmac.compare_digest).
    """
    if not isinstance(password, str) or len(password) > PASSWORD_MAX_LENGTH:
        return False
    parsed = _parse(stored)
    if parsed is None:
        return False
    n, r, p, salt, key = parsed
    candidate = _scrypt(password, salt, n, r, p)
    return hmac.compare_digest(candidate, key)


_dummy_hash: Optional[str] = None


def verify_dummy(password: str) -> None:
    """
    Spend the same work as a real verification, against a hash nobody knows
    the password of. Used for unknown badge IDs and locked accounts, so that
    response time does not reveal whether a badge exists.
    """
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password(secrets.token_urlsafe(32))
    verify_password(password if isinstance(password, str) else "", _dummy_hash)


def password_problem(password: str, badge_id: Optional[str] = None) -> Optional[str]:
    """Why ``password`` is not acceptable for a new officer password, or None."""
    if not isinstance(password, str) or len(password) < PASSWORD_MIN_LENGTH:
        return f"The password must be at least {PASSWORD_MIN_LENGTH} characters long."
    if len(password) > PASSWORD_MAX_LENGTH:
        return f"The password must be at most {PASSWORD_MAX_LENGTH} characters long."
    if password.strip() != password:
        return "The password must not start or end with a space."
    if badge_id and password.strip().upper() == badge_id.strip().upper():
        return "The password must not be the badge ID."
    if len(set(password)) < 4:
        return "The password must not repeat only a few characters."
    return None


def normalise_badge_id(value: str) -> Optional[str]:
    """
    The stored form of a badge ID (trimmed, upper case), or None if it is
    not a valid badge ID: 1-32 characters from A-Z, 0-9, "/", ".", "_", "-".
    """
    if not isinstance(value, str):
        return None
    badge = value.strip().upper()
    return badge if _BADGE_ID.fullmatch(badge) else None


def clean_text_field(value: str, label: str) -> str:
    """
    A trimmed officer name or police station, or ValueError. Plain text
    only: no control, format (except ZWNJ/ZWJ), private-use, surrogate,
    unassigned or line/paragraph separator characters, so the value is safe
    to print in a PDF and to show in the interface.
    """
    if not isinstance(value, str):
        raise ValueError(f"{label} is required.")
    text = unicodedata.normalize("NFC", value).strip()
    if not text:
        raise ValueError(f"{label} is required.")
    if len(text) > TEXT_FIELD_MAX_LENGTH:
        raise ValueError(f"{label} must be at most {TEXT_FIELD_MAX_LENGTH} characters long.")
    for character in text:
        if character in _ALLOWED_FORMAT_CHARACTERS:
            continue
        if unicodedata.category(character) in _REFUSED_CATEGORIES:
            raise ValueError(f"{label} contains a character that is not allowed.")
    return text


def new_session_token() -> str:
    """A new random session token (256 bits, URL-safe text)."""
    return secrets.token_urlsafe(SESSION_TOKEN_BYTES)


def hash_session_token(token: str) -> str:
    """The SHA-256 hex digest under which a session token is stored."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
