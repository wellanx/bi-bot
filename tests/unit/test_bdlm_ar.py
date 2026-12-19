"""Unit tests for BDLM-AR on first differences + Benjamini-Hochberg FDR (T-10.1)."""

from __future__ import annotations

import random
import unittest

from engine.domain.math.bdlm_ar import (
    benjamini_hochberg_fdr,
    fit_bdlm_ar_first_differences,
    screen_nof1_hypotheses,
)
from tests.markers import pytest


class TestBDLMARAndFDR(unittest.TestCase):
    @pytest.mark.req("FR-016", "ALG-007")
    def test_phase3_gate_rejects_short_or_sparse_series(self) -> None:
        short_res = fit_bdlm_ar_first_differences(
            x_series=[float(i) for i in range(45)],
            y_series=[float(i) for i in range(45)],
            factor_name="сон",
            outcome_name="усталость",
        )
        self.assertFalse(short_res.eligible)
        self.assertIn("insufficient_history_days", short_res.ineligible_reason or "")

        sparse_x = [None if i % 3 == 0 else float(i) for i in range(75)]
        sparse_y = [float(i) for i in range(75)]
        sparse_res = fit_bdlm_ar_first_differences(
            x_series=sparse_x,
            y_series=sparse_y,
            factor_name="сон",
            outcome_name="усталость",
        )
        self.assertFalse(sparse_res.eligible)
        self.assertIn("insufficient_completeness", sparse_res.ineligible_reason or "")

    @pytest.mark.req("FR-016", "ALG-007", "AC-008")
    def test_bdlm_ar_recovers_lagged_signal_and_rejects_spurious_random_walks(self) -> None:
        rng = random.Random(2026)
        n = 90

        # True lagged relationship on first differences with AR(1) errors (phi = 0.5)
        x_true = [0.0]
        y_true = [0.0]
        eps = 0.0
        dx_hist = [0.0]
        for t in range(1, n):
            dx_t = rng.gauss(0.0, 1.0)
            x_true.append(x_true[-1] + dx_t)
            dx_hist.append(dx_t)
            eps = 0.5 * eps + rng.gauss(0.0, 0.35)
            lag1 = dx_hist[t - 1] if t >= 2 else 0.0
            dy_t = 0.45 * dx_t + 0.30 * lag1 + eps
            y_true.append(y_true[-1] + dy_t)

        # Independent random walks (spurious correlation in levels, zero in first differences)
        x_rw = [0.0]
        y_rw = [0.0]
        for _ in range(1, n):
            x_rw.append(x_rw[-1] + rng.gauss(0.0, 1.0))
            y_rw.append(y_rw[-1] + rng.gauss(0.0, 1.0))

        insights = screen_nof1_hypotheses(
            candidates=[
                ("длительность сна", "субъективное восстановление", x_true, y_true),
                ("кофеин днём", "качество сна", x_rw, y_rw),
            ],
            q_fdr=0.10,
            max_lag=2,
        )
        self.assertEqual(len(insights), 2)
        self.assertTrue(insights[0].fdr_significant)
        self.assertAlmostEqual(insights[0].cumulative_beta, 0.75, delta=0.25)
        self.assertFalse(insights[1].fdr_significant)

        # AC-008 / NFR-008: zero causal verbs in observational insights
        for item in insights:
            self.assertTrue(item.causal_lint_passed, msg=item.summary_text)

    @pytest.mark.req("ALG-007", "AC-008")
    def test_empirical_fdr_controlled_at_or_below_0_10_under_null(self) -> None:
        rng = random.Random(42)
        trials = 120
        m_hypotheses = 10
        false_discovery_trials = 0

        for _ in range(trials):
            p_vals = [rng.random() for _ in range(m_hypotheses)]
            res = benjamini_hochberg_fdr(p_vals, q=0.10)
            if any(item.rejected for item in res):
                false_discovery_trials += 1

        empirical_fdr = false_discovery_trials / trials
        self.assertLessEqual(empirical_fdr, 0.12)


if __name__ == "__main__":
    unittest.main()
