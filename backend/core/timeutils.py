"""
UTC time helpers: the single timestamp convention of CaseSync.

- Storage: every DateTime column holds a *naive* UTC value (SQLite keeps no
  offset). ``utc_now()`` produces that value; ``to_naive_utc()`` turns any
  datetime into it without shifting the instant.
- API: every instant is serialised as ISO 8601 UTC with a ``Z`` suffix
  (``isoformat_utc()``, used by ``schemas.UtcDatetime``). A naive value is
  read as UTC, never as local time; an aware value is converted to UTC.
- Text produced by the server (draft generation line, PDF footer, officer
  note stamps) uses ``format_utc_display()``, which always says "UTC".
- File names use ``utc_filename_stamp()``.

None of these reads the server's local timezone. Officer-entered incident
dates and times are wall-clock values, not instants, and are never passed
through these helpers.
"""

from datetime import datetime, timezone
from typing import Optional


def utc_now() -> datetime:
    """The current time as naive UTC, the storage convention.

    Replaces the deprecated ``datetime.utcnow()``; the value is identical.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_naive_utc(value: datetime) -> datetime:
    """Normalise a datetime for storage: naive UTC, same instant.

    A naive value is already UTC by convention and is returned unchanged
    (it is never treated as local time). An aware value is converted to UTC
    first, then its offset is dropped.
    """
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def as_utc(value: datetime) -> datetime:
    """The same instant as an aware UTC datetime (naive input is UTC)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def isoformat_utc(value: Optional[datetime]) -> Optional[str]:
    """ISO 8601 UTC text with a ``Z`` suffix, e.g. ``2026-11-20T04:30:00Z``.

    Microseconds are kept when present. ``None`` stays ``None``.
    """
    if value is None:
        return None
    return as_utc(value).isoformat().replace("+00:00", "Z")


def format_utc_display(value: Optional[datetime] = None, *, seconds: bool = True) -> str:
    """Human-readable UTC time that names its zone, e.g. ``2026-11-20 04:30:00 UTC``.

    Defaults to the current time. With ``seconds=False`` the seconds are left
    out (``2026-11-20 04:30 UTC``).
    """
    moment = as_utc(value if value is not None else utc_now())
    pattern = "%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M"
    return f"{moment.strftime(pattern)} UTC"


def utc_filename_stamp(value: Optional[datetime] = None) -> str:
    """``YYYYMMDD_HHMMSS`` in UTC for file names (defaults to now)."""
    moment = as_utc(value if value is not None else utc_now())
    return moment.strftime("%Y%m%d_%H%M%S")
