"""Unit tests for ALG-006 robust 2-state Kalman Filter in Joseph form (T-03.5)."""

from __future__ import annotations

import math
import random
import unittest
from datetime import date

from engine.domain.config import build_default_v1_0_0
from engine.domain.math.kalman_energy import (
    forecast_weight_kg,
    init_kalman_state,
    kalman_daily_step,
    to_energy_balance_state,
)
from tests.markers import pytest


@pytest.mark.req("FR-014", "NFR-004")
class TestKalmanEnergyALG006(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()

    def test_converges_to_true_tdee_under_measurement_noise(self) -> None:
        rng = random.Random(42)
        true_w = 80.0
        true_tdee = 2800.0
        intake = 2300.0  # -500 kcal/day deficit

        # Start with biased prior (2500 kcal instead of 2800 kcal)
        state = init_kalman_state(initial_weight_kg=80.0, initial_tdee_prior_kcal=2500.0)
        for _ in range(90):
            true_w += (intake - true_tdee) / 7700.0
            obs_w = true_w + rng.gauss(0.0, 0.45)
            out = kalman_daily_step(state, intake, obs_w, self.cfg)
            state = out.state

        self.assertLess(abs(state.apparent_tdee_kcal - true_tdee), 90.0)
        self.assertLess(abs(state.weight_kg - true_w), 0.35)
        # 95% CI should contain true TDEE
        self.assertLessEqual(abs(state.apparent_tdee_kcal - true_tdee), state.tdee_ci95_half_width_kcal)

    def test_huber_damps_2kg_outlier_sc12_and_context_expands_r0_sc13(self) -> None:
        base_state = init_kalman_state(initial_weight_kg=80.0, initial_tdee_prior_kcal=2600.0)
        # Normal step first to establish correlation p_we
        for _ in range(15):
            base_state = kalman_daily_step(base_state, 2600.0, 80.0, self.cfg).state

        # SC-12: sudden +2.0 kg water spike -> Huber weight < 1.0
        spike_out = kalman_daily_step(base_state, 2600.0, 82.0, self.cfg)
        self.assertIsNotNone(spike_out.huber_weight)
        assert spike_out.huber_weight is not None
        self.assertLess(spike_out.huber_weight, 1.0)
        # Weight estimate should move far less than the +2.0 kg outlier
        self.assertLess(spike_out.state.weight_kg - base_state.weight_kg, 0.7)

        # SC-13: context active (creatine/menstruation) expands R0 from 0.55^2 to 0.85^2
        ctx_out = kalman_daily_step(
            base_state, 2600.0, 80.5, self.cfg, water_shift_context_active=True
        )
        normal_out = kalman_daily_step(
            base_state, 2600.0, 80.5, self.cfg, water_shift_context_active=False
        )
        assert ctx_out.effective_r_var is not None and normal_out.effective_r_var is not None
        self.assertAlmostEqual(ctx_out.effective_r_var, 0.85 * 0.85, places=6)
        self.assertAlmostEqual(normal_out.effective_r_var, 0.55 * 0.55, places=6)
        self.assertLess(
            abs(ctx_out.state.weight_kg - base_state.weight_kg),
            abs(normal_out.state.weight_kg - base_state.weight_kg),
        )

    def test_missing_observations_sc06_widen_uncertainty_and_preserve_psd(self) -> None:
        state = init_kalman_state(initial_weight_kg=80.0, initial_tdee_prior_kcal=2600.0)
        for _ in range(10):
            state = kalman_daily_step(state, 2600.0, 80.0, self.cfg).state
        sigma_before = state.tdee_sigma_kcal

        # 10 consecutive days with missing weight & intermittent missing intake
        for day in range(10):
            intake = None if day % 2 == 0 else 2600.0
            out = kalman_daily_step(state, intake, None, self.cfg)
            self.assertFalse(out.updated_with_weight)
            state = out.state
            self.assertGreater(state.p_ww, 0.0)
            self.assertGreater(state.p_ee, 0.0)
            self.assertGreaterEqual(state.p_ww * state.p_ee - state.p_we * state.p_we, 0.0)

        self.assertGreater(state.tdee_sigma_kcal, sigma_before)

    def test_joseph_form_numerical_stability_tr01_under_extreme_inputs(self) -> None:
        rng = random.Random(1234)
        state = init_kalman_state(initial_weight_kg=75.0, initial_tdee_prior_kcal=2400.0)
        for _ in range(500):
            intake = None if rng.random() < 0.25 else rng.uniform(1200.0, 4500.0)
            obs_w = None if rng.random() < 0.30 else rng.uniform(60.0, 95.0)
            state = kalman_daily_step(
                state,
                intake,
                obs_w,
                self.cfg,
                water_shift_context_active=rng.random() < 0.15,
            ).state
            self.assertTrue(math.isfinite(state.weight_kg))
            self.assertTrue(math.isfinite(state.apparent_tdee_kcal))
            self.assertGreater(state.p_ww, 0.0)
            self.assertGreater(state.p_ee, 0.0)
            self.assertGreater(state.p_ww * state.p_ee - state.p_we * state.p_we, 0.0)

    def test_forecasts_14d_and_28d_and_dto_conversion(self) -> None:
        state = init_kalman_state(initial_weight_kg=80.0, initial_tdee_prior_kcal=2770.0)
        # Deficit of -550 kcal/day -> -550 * 14 / 7700 = -1.0 kg in 14 days, -2.0 kg in 28 days
        w14 = forecast_weight_kg(state, 2220.0, 14, self.cfg)
        w28 = forecast_weight_kg(state, 2220.0, 28, self.cfg)
        self.assertAlmostEqual(w14, 79.0, places=6)
        self.assertAlmostEqual(w28, 78.0, places=6)

        dto = to_energy_balance_state(date(2026, 12, 18), state, 2220.0, self.cfg)
        self.assertAlmostEqual(dto.forecast_w_14d_kg, 79.0, places=6)
        self.assertAlmostEqual(dto.forecast_w_28d_kg, 78.0, places=6)


if __name__ == "__main__":
    unittest.main()
