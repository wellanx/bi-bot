"""Unit tests for baselines (EWMA, Mifflin x PAL) and validation metrics (T-03.6)."""

from __future__ import annotations

import math
import random
import unittest

from engine.domain.config import build_default_v1_0_0
from engine.domain.math.kalman_energy import init_kalman_state, kalman_daily_step
from engine.domain.models.observations import BiologicalSex
from tests.markers import pytest
from validation.baselines import ewma_tdee_series, static_mifflin_pal_tdee
from validation.metrics import (
    ci_coverage,
    gaussian_crps,
    jitter,
    mae,
    mean_gaussian_crps,
    rmse,
)


@pytest.mark.req("FR-014")
class TestBaselinesAndMetrics(unittest.TestCase):
    def test_metrics_exact_values(self) -> None:
        self.assertAlmostEqual(mae([10.0, 20.0], [12.0, 18.0]), 2.0)
        self.assertAlmostEqual(rmse([10.0, 20.0], [13.0, 16.0]), math.sqrt(12.5))
        self.assertAlmostEqual(jitter([100.0, 110.0, 105.0]), 7.5)
        self.assertAlmostEqual(ci_coverage([10.0, 20.0], [10.0, 10.0], [1.0, 1.0]), 0.5)

        # CRPS at exact mean with sigma=1 equals (2/sqrt(2pi) - 1/sqrt(pi)) ~ 0.233695
        crps_zero = gaussian_crps(0.0, 0.0, 1.0)
        self.assertAlmostEqual(
            crps_zero, 2.0 / math.sqrt(2.0 * math.pi) - 1.0 / math.sqrt(math.pi), places=6
        )
        # CRPS worsens as point error increases
        self.assertGreater(gaussian_crps(3.0, 0.0, 1.0), crps_zero)
        self.assertAlmostEqual(mean_gaussian_crps([0.0, 0.0], [0.0, 0.0], [1.0, 1.0]), crps_zero)

    def test_static_mifflin_pal_and_ewma_vs_kalman_jitter(self) -> None:
        static_tdee = static_mifflin_pal_tdee(80.0, 180.0, 30, BiologicalSex.MALE, pal=1.55)
        self.assertAlmostEqual(static_tdee, 1780.0 * 1.55, places=4)

        rng = random.Random(7)
        cfg = build_default_v1_0_0()
        true_w = 80.0
        true_tdee = 2800.0
        intakes: list[float | None] = []
        weights: list[float | None] = []
        kalman_tdee: list[float] = []
        state = init_kalman_state(80.0, 2600.0)

        for _ in range(90):
            intake = 2300.0
            true_w += (intake - true_tdee) / 7700.0
            obs_w = true_w + rng.gauss(0.0, 0.50)
            intakes.append(intake)
            weights.append(obs_w)
            state = kalman_daily_step(state, intake, obs_w, cfg).state
            kalman_tdee.append(state.apparent_tdee_kcal)

        ewma_tdee = ewma_tdee_series(intakes, weights, initial_tdee_prior_kcal=2600.0)
        # Kalman should have lower daily jitter than EWMA finite-difference on noisy weights
        self.assertLess(jitter(kalman_tdee[30:]), jitter(ewma_tdee[30:]))


if __name__ == "__main__":
    unittest.main()
