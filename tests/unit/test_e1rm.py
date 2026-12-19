"""Unit tests for ALG-002 piecewise e1RM +/- sigma and inverse-variance smoothing (T-03.2)."""

from __future__ import annotations

import math
import unittest

from engine.domain.config import build_default_v1_0_0
from engine.domain.math.e1rm import E1RMEstimate, estimate_set_e1rm, inverse_variance_smooth_e1rm
from engine.domain.models.observations import QCStatus
from tests.markers import pytest


@pytest.mark.req("FR-007", "BR-004")
class TestE1RMALG002(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()

    def test_true_1rm_and_piecewise_epley_formula(self) -> None:
        # r_tot = 1 (1 rep @ RIR 0) -> e1RM == W_eff
        single = estimate_set_e1rm(150.0, reps=1, rir=0.0, is_anchor=True, config=self.cfg)
        self.assertIsNotNone(single)
        assert single is not None
        self.assertAlmostEqual(single.mean_kg, 150.0)
        expected_sigma_single = (150.0 / 30.0) * 0.25
        self.assertAlmostEqual(single.sigma_kg, expected_sigma_single, places=6)

        # 5 reps @ RIR 2 -> r_tot = 7 -> 100 * (1 + 7/30)
        five_at_2 = estimate_set_e1rm(100.0, reps=5, rir=2.0, is_anchor=True, config=self.cfg)
        self.assertIsNotNone(five_at_2)
        assert five_at_2 is not None
        expected_mean = 100.0 * (1.0 + 7.0 / 30.0)
        expected_var = ((100.0 / 30.0) * 1.45) ** 2 + (0.02 * 4 * expected_mean) ** 2
        self.assertAlmostEqual(five_at_2.mean_kg, expected_mean, places=6)
        self.assertAlmostEqual(five_at_2.sigma_kg, math.sqrt(expected_var), places=6)

    def test_br004_validity_boundaries_and_sc11(self) -> None:
        # Non-anchor excluded
        self.assertIsNone(
            estimate_set_e1rm(100.0, reps=5, rir=2.0, is_anchor=False, config=self.cfg)
        )
        # SC-11: 15 reps excluded (>10 reps)
        self.assertIsNone(
            estimate_set_e1rm(100.0, reps=15, rir=1.0, is_anchor=True, config=self.cfg)
        )
        # RIR > 3 excluded
        self.assertIsNone(
            estimate_set_e1rm(100.0, reps=5, rir=4.0, is_anchor=True, config=self.cfg)
        )
        # r_tot > 12 (e.g. 10 reps @ RIR 3 => r_tot = 13) excluded
        self.assertIsNone(
            estimate_set_e1rm(100.0, reps=10, rir=3.0, is_anchor=True, config=self.cfg)
        )
        # 10 reps @ RIR 2 => r_tot = 12 allowed
        self.assertIsNotNone(
            estimate_set_e1rm(100.0, reps=10, rir=2.0, is_anchor=True, config=self.cfg)
        )
        # Missing RIR or quarantined excluded
        self.assertIsNone(
            estimate_set_e1rm(100.0, reps=5, rir=None, is_anchor=True, config=self.cfg)
        )
        self.assertIsNone(
            estimate_set_e1rm(
                100.0,
                reps=5,
                rir=2.0,
                is_anchor=True,
                config=self.cfg,
                qc_status=QCStatus.QUARANTINED_OUTLIER,
            )
        )

    def test_inverse_variance_smoothing_weights_precise_sets_higher(self) -> None:
        precise = E1RMEstimate(mean_kg=140.0, sigma_kg=2.0, r_total=3.0)
        noisy = E1RMEstimate(mean_kg=160.0, sigma_kg=10.0, r_total=10.0)
        smoothed = inverse_variance_smooth_e1rm([precise, noisy])
        self.assertIsNotNone(smoothed)
        assert smoothed is not None
        # Weight of precise is 25x weight of noisy -> mean much closer to 140
        self.assertLess(smoothed.mean_kg, 142.0)
        self.assertLess(smoothed.sigma_kg, precise.sigma_kg)
        self.assertIsNone(inverse_variance_smooth_e1rm([]))


if __name__ == "__main__":
    unittest.main()
