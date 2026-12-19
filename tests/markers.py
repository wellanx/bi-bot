"""Pytest-compatible requirement marker shim.

Uses the real ``pytest`` module when installed; falls back to a lightweight
decorator shim when running under stdlib ``unittest`` without ``pytest``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

try:
    import pytest as _real_pytest

    pytest: Any = _real_pytest
except ModuleNotFoundError:  # pragma: no cover - fallback when pytest is absent

    class _MarkNamespace:
        def req(self, *req_ids: str) -> Callable[[F], F]:
            def _decorator(obj: F) -> F:
                existing: tuple[str, ...] = getattr(obj, "_req_ids", ())
                setattr(obj, "_req_ids", existing + tuple(req_ids))
                return obj

            return _decorator

    class _PytestShim:
        mark = _MarkNamespace()

    pytest = _PytestShim()

__all__ = ["pytest"]
