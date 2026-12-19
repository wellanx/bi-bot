"""Unit tests for Bayesian shrinkage, median/MAD, modified Z, and Theil-Sen 90% CI (T-03.3)."""

from __future__ import annotations

import math
import unittest

from engine.domain.math.robust_stats import (
    bayesian_shrinkage_weight,
    median_and_mad,
    modified_z_score,
    shrunk_estimate,
    theil_sen_slope_ci90,
)
from tests.markers import pytest


@pytest.mark.req("FR-013", "NFR-004")
class TestRobustStats(unittest.TestCase):
    def test_bayesian_shrinkage_monotonicity(self) -> None:
        self.assertAlmostEqual(bayesian_shrinkage_weight(0, 21.0), 0.0)
        self.assertAlmostEqual(bayesian_shrinkage_weight(21, 21.0), 0.5)
        self.assertAlmostEqual(bayesian_shrinkage_weight(63, 21.0), 0.75)
        self.assertAlmostEqual(shrunk_estimate(8.0, 7.0, 21, 21.0), 7.5)

    def test_modified_z_handles_zero_mad_without_nan(self) -> None:
        # Constant baseline -> MAD == 0 -> denominator is epsilon (no division by zero)
        z = modified_z_score(6.0, [7.5, 7.5, 7.5, 7.5, 7.5], epsilon=0.5)
        self.assertIsNotNone(z)
        assert z is not None
        self.assertTrue(math.isfinite(z))
        self.assertAlmostEqual(z, -3.0)

        # Empty baseline -> None
        self.assertIsNone(median_and_mad([]))
        self.assertIsNone(modified_z_score(7.0, [], epsilon=0.5))

    def test_theil_sen_robust_to_outlier_and_ordered_ci90(self) -> None:
        # Clean linear trend y = 100 + 2 * x with one huge outlier
        x = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
        y = [100.0, 102.0, 104.0, 106.0, 108.0, 110.0, 250.0]
        res = theil_sen_slope_ci90(x, y)
        self.assertIsNotNone(res)
        assert res is not None
        self.assertAlmostEqual(res.slope, 2.0, places=5)
        self.assertLessEqual(res.ci90_low, res.slope)
        self.assertLessEqual(res.slope, res.ci90_high)
        self.assertEqual(res.n_points, 7)

        # Too few points -> None
        self.assertIsNone(theil_sen_slope_ci90([1.0], [100.0]))
        # Identical x values -> None (no division by zero)
        self.assertIsNone(theil_sen_slope_ci90([1.0, 1.0], [100.0, 105.0]))


if __name__ == "__main__":
    unittest.main()
