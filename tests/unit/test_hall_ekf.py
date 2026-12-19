"""Unit tests for Hall-Coupled Extended Kalman Filter (T-09.3)."""

from __future__ import annotations

import math
import unittest
from datetime import date

from engine.domain.config import build_default_v1_0_0
from engine.domain.math.hall_ekf import (
    HallEKFConfig,
    effective_energy_density,
    forecast_hall_ekf_weight_kg,
    hall_ekf_daily_step,
    init_hall_ekf_state,
    to_energy_balance_state_from_ekf,
)
from tests.markers import pytest


class TestHallEKF(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()

    @pytest.mark.req("FR-014", "ALG-006")
    def test_forbes_effective_energy_density_scales_with_fat_mass(self) -> None:
        rho_lean = effective_energy_density(8.0)
        rho_mid = effective_energy_density(16.0)
        rho_high = effective_energy_density(32.0)

        self.assertGreater(rho_lean, 4500.0)
        self.assertLess(rho_lean, rho_mid)
        self.assertLess(rho_mid, rho_high)
        self.assertLess(rho_high, 9400.0)

    @pytest.mark.req("FR-014", "ALG-006", "AC-003")
    def test_ekf_tracks_tdee_and_step_neat_covariate(self) -> None:
        ekf_cfg = HallEKFConfig(reference_steps=8000.0, beta_kcal_per_step=0.04)
        state = init_hall_ekf_state(
            initial_weight_kg=80.0,
            initial_tdee_prior_kcal=2300.0,  # 300 kcal below true e_base=2600
            initial_body_fat_fraction=0.20,
            ekf_config=ekf_cfg,
        )

        # Simulate 56 days where true e_base=2600 and steps shift from 8000 to 13000 (+200 kcal/day NEAT)
        true_fm = 16.0
        true_ffm = 64.0
        true_e_base = 2600.0
        intake = 2500.0

        for day in range(56):
            steps = 8000 if day < 28 else 13000
            e_total = true_e_base + 0.04 * (steps - 8000.0)
            denom = true_fm * 9400.0 + 10.4 * 1800.0
            delta_e = intake - e_total
            true_fm += (true_fm / denom) * delta_e
            true_ffm += (10.4 / denom) * delta_e

            step_out = hall_ekf_daily_step(
                prev=state,
                prev_day_intake_kcal=intake,
                observed_weight_kg=true_fm + true_ffm,
                config=self.cfg,
                prev_day_steps=steps,
                ekf_config=ekf_cfg,
            )
            state = step_out.state

        # Base TDEE should converge close to 2600 despite step jump at day 28
        self.assertAlmostEqual(state.e_base_kcal, true_e_base, delta=80.0)
        # Effective TDEE at 13000 steps should reflect +200 kcal NEAT
        self.assertAlmostEqual(state.effective_tdee_kcal(13000), 2800.0, delta=80.0)
        # Covariance stays symmetric positive-definite
        self.assertGreater(state.p_ww, 0.0)
        self.assertGreater(state.p_ee, 0.0)
        self.assertAlmostEqual(state.p[0][1], state.p[1][0], places=12)
        self.assertAlmostEqual(state.p[0][2], state.p[2][0], places=12)
        self.assertAlmostEqual(state.p[1][2], state.p[2][1], places=12)

    @pytest.mark.req("FR-014", "ALG-006", "TR-01")
    def test_huber_downweights_outlier_and_missing_weight_widens_uncertainty(self) -> None:
        state = init_hall_ekf_state(82.0, 2500.0, initial_body_fat_fraction=0.22)

        # Missing weight widens variance honestly
        miss_out = hall_ekf_daily_step(
            prev=state,
            prev_day_intake_kcal=2500.0,
            observed_weight_kg=None,
            config=self.cfg,
        )
        self.assertFalse(miss_out.updated_with_weight)
        self.assertGreater(miss_out.state.p_ww, state.p_ww)
        self.assertGreater(miss_out.state.p_ee, state.p_ee)

        # +3.5 kg single-day spike triggers Huber downweighting
        spike_out = hall_ekf_daily_step(
            prev=state,
            prev_day_intake_kcal=2500.0,
            observed_weight_kg=85.5,
            config=self.cfg,
        )
        self.assertIsNotNone(spike_out.huber_weight)
        assert spike_out.huber_weight is not None
        self.assertLess(spike_out.huber_weight, 0.6)
        self.assertLess(spike_out.state.weight_kg, 83.5)

    @pytest.mark.req("FR-014", "ALG-006")
    def test_forecast_and_energy_balance_dto_conversion(self) -> None:
        state = init_hall_ekf_state(80.0, 2600.0, initial_body_fat_fraction=0.20)
        w14 = forecast_hall_ekf_weight_kg(state, planned_daily_intake_kcal=2100.0, horizon_days=14)
        w28 = forecast_hall_ekf_weight_kg(state, planned_daily_intake_kcal=2100.0, horizon_days=28)
        self.assertLess(w14, 80.0)
        self.assertLess(w28, w14)

        dto = to_energy_balance_state_from_ekf(
            as_of_date=date(2026, 6, 1),
            ekf_state=state,
            planned_daily_intake_kcal=2100.0,
            planned_daily_steps=10000,
        )
        self.assertAlmostEqual(dto.weight_kg_mean, 80.0, places=6)
        self.assertAlmostEqual(dto.apparent_tdee_kcal, 2680.0, places=6)
        self.assertTrue(math.isfinite(dto.forecast_w_28d_kg))


if __name__ == "__main__":
    unittest.main()
