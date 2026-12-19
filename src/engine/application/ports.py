"""Boundary ports for I/O and time injection (ADR-001)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """Port for injecting current UTC timestamps and local dates into the application."""

    def now_utc(self) -> datetime:
        """Return the current timezone-aware UTC datetime."""
        ...

    def today_local(self, tz_name: str) -> date:
        """Return the current local calendar date for the given IANA timezone."""
        ...
