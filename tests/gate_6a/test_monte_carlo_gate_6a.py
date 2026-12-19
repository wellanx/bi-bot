"""Gate 6A Monte Carlo acceptance test (T-06.1: AC-001, AC-002, AC-006, NFR-004)."""

from __future__ import annotations

import unittest

from tests.markers import pytest
from validation.monte_carlo import render_monte_carlo_report, run_monte_carlo_gate_6a


class TestMonteCarloGate6A(unittest.TestCase):
    @pytest.mark.req("AC-001", "AC-002", "AC-006", "NFR-004")
    def test_monte_carlo_1000_profiles_passes_gate_6a(self) -> None:
        report = run_monte_carlo_gate_6a(n_profiles=1000, horizon_days=84, seed=42)
        self.assertEqual(report.n_profiles, 1000)
        self.assertEqual(report.nan_or_inf_count, 0)
        self.assertEqual(report.safety_violations, 0)
        self.assertEqual(report.br008_floor_violations, 0)
        self.assertGreaterEqual(report.kalman_ci95_coverage, 0.90)
        self.assertLessEqual(report.kalman_ci95_coverage, 0.97)
        self.assertLess(report.kalman_mae_kcal, report.ewma_mae_kcal)
        self.assertLess(report.kalman_mae_kcal, report.static_mae_kcal)
        self.assertLess(report.kalman_mean_jitter_kcal, 25.0)
        self.assertTrue(report.all_gates_passed)

        md = render_monte_carlo_report(report)
        self.assertIn("**Status:** `PASS`", md)


if __name__ == "__main__":
    unittest.main()
