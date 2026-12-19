"""Pytest configuration and custom marker registration (T-01.2)."""

from __future__ import annotations

from typing import Any


def pytest_configure(config: Any) -> None:
    """Register custom requirement traceability marker."""
    config.addinivalue_line(
        "markers",
        "req(*ids): bind test to SRS/ADR/BR/ALG/NFR/AC requirement identifiers",
    )
