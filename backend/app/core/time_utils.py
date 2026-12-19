"""Shared UTC time helper returning naive UTC datetimes for SQLite compatibility."""
from __future__ import annotations

from datetime import datetime, timezone


def utcnow_naive() -> datetime:
    """Return current UTC time as a naive datetime without deprecated datetime.utcnow()."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
