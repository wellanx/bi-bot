"""Architectural tests enforcing domain purity and MVP stack invariants.

Covers:
- ADR-001 / NFR-005: src/engine/domain/ must not import infrastructure, interfaces,
  application, ORM/web/bot/network frameworks, or call system clocks directly.
- ADR-002: MVP Docker Compose stack uses PostgreSQL 16 without Redis or Celery.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

from tests.markers import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOMAIN_DIR = REPO_ROOT / "src" / "engine" / "domain"
DOCKER_COMPOSE_PATH = REPO_ROOT / "docker-compose.yml"

FORBIDDEN_TOP_LEVEL_IMPORTS: frozenset[str] = frozenset(
    {
        "aiogram",
        "aiohttp",
        "alembic",
        "asyncpg",
        "celery",
        "fastapi",
        "httpx",
        "psycopg",
        "psycopg2",
        "redis",
        "requests",
        "socket",
        "sqlalchemy",
        "sqlite3",
        "starlette",
        "subprocess",
        "urllib",
        "urllib3",
        "uvicorn",
    }
)

FORBIDDEN_INTERNAL_PREFIXES: tuple[str, ...] = (
    "engine.application",
    "engine.infrastructure",
    "engine.interfaces",
)

FORBIDDEN_CLOCK_CALLS: frozenset[tuple[str, str]] = frozenset(
    {
        ("datetime", "now"),
        ("datetime", "utcnow"),
        ("datetime", "today"),
        ("date", "today"),
        ("time", "time"),
        ("time", "time_ns"),
        ("time", "monotonic"),
        ("time", "monotonic_ns"),
        ("time", "perf_counter"),
        ("time", "perf_counter_ns"),
        ("time", "localtime"),
        ("time", "gmtime"),
    }
)


def check_domain_source(source: str, filename: str, relative_depth: int = 0) -> list[str]:
    """Return a list of architectural violation messages for a domain Python source file.

    Args:
        source: Python source text to inspect.
        filename: Display path for diagnostics.
        relative_depth: Number of subpackages below ``src/engine/domain`` (0 for files
            directly inside ``src/engine/domain/``).
    """
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                top_level = name.split(".", 1)[0]
                if top_level in FORBIDDEN_TOP_LEVEL_IMPORTS:
                    violations.append(
                        f"{filename}:{node.lineno}: forbidden import '{name}' in domain layer"
                    )
                if name.startswith(FORBIDDEN_INTERNAL_PREFIXES):
                    violations.append(
                        f"{filename}:{node.lineno}: forbidden cross-layer import '{name}'"
                    )

        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level > relative_depth + 1:
                violations.append(
                    f"{filename}:{node.lineno}: relative import escapes domain package"
                )
            elif node.level == 0 and module:
                top_level = module.split(".", 1)[0]
                if top_level in FORBIDDEN_TOP_LEVEL_IMPORTS:
                    violations.append(
                        f"{filename}:{node.lineno}: forbidden import from '{module}' in domain"
                    )
                if module.startswith(FORBIDDEN_INTERNAL_PREFIXES):
                    violations.append(
                        f"{filename}:{node.lineno}: forbidden cross-layer import from '{module}'"
                    )
                if module == "engine":
                    for alias in node.names:
                        if alias.name in {"application", "infrastructure", "interfaces"}:
                            violations.append(
                                f"{filename}:{node.lineno}: forbidden cross-layer import "
                                f"'engine.{alias.name}'"
                            )

        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            value = node.func.value
            if isinstance(value, ast.Name) and (value.id, attr) in FORBIDDEN_CLOCK_CALLS:
                violations.append(
                    f"{filename}:{node.lineno}: direct system clock call "
                    f"'{value.id}.{attr}()' is forbidden in domain (use Clock port)"
                )
            elif (
                isinstance(value, ast.Attribute)
                and value.attr == "datetime"
                and (value.attr, attr) in FORBIDDEN_CLOCK_CALLS
            ):
                violations.append(
                    f"{filename}:{node.lineno}: direct system clock call "
                    f"'datetime.{attr}()' is forbidden in domain (use Clock port)"
                )

    return violations


@pytest.mark.req("ADR-001", "NFR-005")
class TestDomainIsolation(unittest.TestCase):
    """Enforce ADR-001, ADR-002, and NFR-005."""

    def test_domain_package_exists_and_has_no_violations(self) -> None:
        self.assertTrue(DOMAIN_DIR.is_dir(), f"Missing domain directory: {DOMAIN_DIR}")
        py_files = sorted(DOMAIN_DIR.rglob("*.py"))
        self.assertGreater(len(py_files), 0, "Expected at least __init__.py in domain/")

        all_violations: list[str] = []
        for py_file in py_files:
            rel_parts = py_file.relative_to(DOMAIN_DIR).parts
            relative_depth = len(rel_parts) - 1
            source = py_file.read_text(encoding="utf-8")
            all_violations.extend(
                check_domain_source(
                    source=source,
                    filename=str(py_file.relative_to(REPO_ROOT)),
                    relative_depth=relative_depth,
                )
            )

        self.assertEqual(
            all_violations,
            [],
            "Domain isolation violations detected:\n" + "\n".join(all_violations),
        )

    def test_checker_rejects_forbidden_framework_and_layer_imports(self) -> None:
        bad_samples = [
            "import sqlalchemy",
            "from fastapi import FastAPI",
            "from aiogram import Router",
            "import httpx",
            "from engine.infrastructure import db",
            "from engine.interfaces import api",
            "from engine.application import ports",
            "from engine import infrastructure",
            "from ..infrastructure import db",
        ]
        for sample in bad_samples:
            with self.subTest(sample=sample):
                violations = check_domain_source(sample, "domain/sample.py", relative_depth=0)
                self.assertGreater(
                    len(violations), 0, f"Checker failed to catch violation: {sample}"
                )

    def test_checker_rejects_direct_system_clock_calls(self) -> None:
        bad_clock_samples = [
            "from datetime import datetime\nx = datetime.now()",
            "from datetime import datetime\nx = datetime.utcnow()",
            "from datetime import date\nx = date.today()",
            "import datetime\nx = datetime.datetime.now()",
            "import time\nx = time.time()",
        ]
        for sample in bad_clock_samples:
            with self.subTest(sample=sample):
                violations = check_domain_source(sample, "domain/clock_bad.py", relative_depth=0)
                self.assertGreater(
                    len(violations), 0, f"Checker failed to catch clock call: {sample}"
                )

    def test_checker_allows_pure_domain_code(self) -> None:
        clean_source = (
            "from __future__ import annotations\n"
            "from dataclasses import dataclass\n"
            "from datetime import date, datetime\n"
            "import math\n"
            "import numpy as np\n"
            "\n"
            "@dataclass(frozen=True)\n"
            "class Sample:\n"
            "    obs_date: date\n"
            "    value: float\n"
        )
        violations = check_domain_source(clean_source, "domain/clean.py", relative_depth=0)
        self.assertEqual(violations, [])

    @pytest.mark.req("ADR-002")
    def test_docker_compose_follows_adr_002(self) -> None:
        self.assertTrue(DOCKER_COMPOSE_PATH.is_file(), "Missing docker-compose.yml")
        content = DOCKER_COMPOSE_PATH.read_text(encoding="utf-8")
        self.assertIn("postgres:16-alpine", content)
        self.assertNotIn("redis", content.lower())
        self.assertNotIn("celery", content.lower())


if __name__ == "__main__":
    unittest.main()
