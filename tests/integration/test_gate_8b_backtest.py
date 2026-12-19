"""Integration tests for Gate 8B Expanding-Window Backtesting Harness (T-07.7).

Covers AC-003, AC-004, TR-02.
"""

from __future__ import annotations

import unittest

from tests.markers import pytest
from validation.backtest_8b import (
    generate_benchmark_diaries,
    run_expanding_window_backtest,
)


class TestGate8BBacktest(unittest.TestCase):
    @pytest.mark.req("AC-003", "AC-004", "TR-02")
    def test_expanding_window_backtest_passes_gate_8b_criteria(self) -> None:
        diaries = generate_benchmark_diaries(n_diaries=18, horizon_days=91, seed=2026)
        summary = run_expanding_window_backtest(diaries)
        self.assertTrue(summary.passed, f"Gate 8B failed: {summary}")
        self.assertLessEqual(summary.kalman_mae_28d_kg, 0.45)
        self.assertGreaterEqual(summary.improvement_vs_static_pct, 25.0)
        self.assertLess(summary.false_deload_rate_pct, 15.0)
        self.assertEqual(summary.lookahead_violations, 0)


if __name__ == "__main__":
    unittest.main()
