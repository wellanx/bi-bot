"""Tests for @pytest.mark.req(...) extraction and TRACEABILITY.md generation (T-01.2)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from tests.markers import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.generate_traceability import (  # noqa: E402
    collect_req_tests_from_source,
    main,
    render_traceability_markdown,
)


@pytest.mark.req("NFR-002")
class TestTraceabilityGenerator(unittest.TestCase):
    """Verify automatic traceability matrix extraction and check mode."""

    def test_extracts_function_and_class_markers(self) -> None:
        sample = (
            "from tests.markers import pytest\n"
            "@pytest.mark.req('FR-001', 'BR-001')\n"
            "def test_standalone():\n"
            "    pass\n"
            "\n"
            "@pytest.mark.req('ADR-001')\n"
            "class TestSample:\n"
            "    @pytest.mark.req('NFR-005')\n"
            "    def test_method(self):\n"
            "        pass\n"
        )
        result = collect_req_tests_from_source(sample, "tests/sample/test_demo.py")
        self.assertEqual(result["FR-001"], ["tests/sample/test_demo.py::test_standalone"])
        self.assertEqual(result["BR-001"], ["tests/sample/test_demo.py::test_standalone"])
        self.assertEqual(
            result["ADR-001"], ["tests/sample/test_demo.py::TestSample::test_method"]
        )
        self.assertEqual(
            result["NFR-005"], ["tests/sample/test_demo.py::TestSample::test_method"]
        )

    def test_render_is_deterministic_and_marks_covered(self) -> None:
        mapping = {"FR-001": ["tests/unit/test_profile.py::test_rmr"]}
        first = render_traceability_markdown(mapping)
        second = render_traceability_markdown(mapping)
        self.assertEqual(first, second)
        self.assertIn("| **FR-001** |", first)
        self.assertIn("`tests/unit/test_profile.py::test_rmr`", first)
        self.assertIn("| `Covered` |", first)

    def test_check_mode_passes_when_matrix_is_synced(self) -> None:
        self.assertEqual(main(["--check"]), 0)


if __name__ == "__main__":
    unittest.main()
