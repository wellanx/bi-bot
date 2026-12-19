"""Unit tests for 14-day nutrition adjustment rule D8 (T-05.4)."""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.domain.config import build_default_v1_0_0
from engine.domain.decisions.nutrition_rules import evaluate_d8_nutrition_adjustment
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    NutritionGoal,
    NutritionMode,
    TrainingGoal,
)
from engine.domain.models.state import (
    AutonomyLevel,
    DecisionRuleID,
    EnergyBalanceState,
    NutritionOperationalMode,
)
from engine.domain.services.nutrition_engine import (
    NutritionEvaluationResult,
    compute_nutrition_floors,
)
from tests.markers import pytest


def _profile(goal: NutritionGoal = NutritionGoal.FAT_LOSS) -> AthleteProfile:
    return AthleteProfile(
        athlete_id=uuid4(),
        age_years=30,
        sex=BiologicalSex.MALE,
        height_cm=180.0,
        weight_kg=80.0,
        training_experience_months=24,
        training_goal=TrainingGoal.POWERBUILDING,
        nutrition_goal=goal,
        nutrition_mode=NutritionMode.FULL,
        weekly_frequency=4,
        recorded_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    )


def _eval_result(
    profile: AthleteProfile,
    as_of: date,
    cfg,
    tdee_sigma: float = 100.0,
    weight_obs_14d: int = 12,
    nutrition_obs_14d: int = 13,
    weekly_rate_pct: float = -0.10,
    underreporting: bool = False,
    scale_contradiction: bool = False,
) -> NutritionEvaluationResult:
    eb = EnergyBalanceState(
        as_of_date=as_of,
        weight_kg_mean=80.0,
        apparent_tdee_kcal=2500.0,
        p_ww=0.25,
        p_we=0.0,
        p_ee=tdee_sigma * tdee_sigma,
        forecast_w_14d_kg=79.5,
        forecast_w_28d_kg=79.0,
        scale_contradiction_flag=scale_contradiction,
        underreporting_suspect_flag=underreporting,
    )
    floors = compute_nutrition_floors(profile, 80.0, 2500.0, cfg)
    return NutritionEvaluationResult(
        energy_balance=eb,
        floors=floors,
        active_nutrition_mode=profile.nutrition_mode,
        active_water_shift_context=False,
        carb_jump_dates=(),
        weight_obs_14d=weight_obs_14d,
        nutrition_obs_14d=nutrition_obs_14d,
        weekly_weight_change_pct=weekly_rate_pct,
        calorie_reduction_blocked=(underreporting or scale_contradiction),
        auto_adjustment_frozen=scale_contradiction,
        reds_check_recommended=scale_contradiction,
    )


class TestNutritionRuleD8(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.as_of = date(2026, 5, 20)

    @pytest.mark.req("FR-014", "BR-008")
    def test_sc05_high_sigma_defers_d8_and_br008_clamps_cut(self) -> None:
        prof = _profile(NutritionGoal.FAT_LOSS)

        # SC-05: sigma_E = 210 kcal >= 180 -> DEFER
        ev_high_sigma = _eval_result(prof, self.as_of, self.cfg, tdee_sigma=210.0)
        p_defer = evaluate_d8_nutrition_adjustment(
            prof,
            self.as_of,
            ev_high_sigma,
            NutritionOperationalMode.ACTIVE_ADAPTIVE,
            2100.0,
            160.0,
            65.0,
            self.cfg,
        )
        self.assertIsNotNone(p_defer)
        assert p_defer is not None
        self.assertEqual(p_defer.rule_id, DecisionRuleID.D8)
        self.assertEqual(p_defer.action_code, "DEFER_NUTRITION_ADJUSTMENT")

        # Slow loss (-0.1%/wk) near floor (2000 kcal) -> decrease clamped to BR-008 floor (1958 kcal)
        ev_cut = _eval_result(prof, self.as_of, self.cfg, tdee_sigma=95.0, weekly_rate_pct=-0.10)
        p_cut = evaluate_d8_nutrition_adjustment(
            prof,
            self.as_of,
            ev_cut,
            NutritionOperationalMode.ACTIVE_ADAPTIVE,
            2000.0,
            130.0,
            40.0,
            self.cfg,
        )
        self.assertIsNotNone(p_cut)
        assert p_cut is not None
        self.assertEqual(p_cut.autonomy_level, AutonomyLevel.REQUIRES_CONFIRMATION)
        params = dict(p_cut.parameters)
        self.assertEqual(params["proposed_kcal"], ev_cut.floors.min_calories_kcal)
        self.assertTrue(params["was_clamped_by_br008"])

    @pytest.mark.req("FR-014", "BR-008")
    def test_sc02_on_target_and_sc15_underreporting_block(self) -> None:
        prof = _profile(NutritionGoal.FAT_LOSS)

        # SC-02: -0.65%/wk is inside [-0.80, -0.50] -> HOLD
        ev_ok = _eval_result(prof, self.as_of, self.cfg, tdee_sigma=90.0, weekly_rate_pct=-0.65)
        p_hold = evaluate_d8_nutrition_adjustment(
            prof,
            self.as_of,
            ev_ok,
            NutritionOperationalMode.ACTIVE_ADAPTIVE,
            2150.0,
            160.0,
            65.0,
            self.cfg,
        )
        self.assertIsNotNone(p_hold)
        assert p_hold is not None
        self.assertEqual(p_hold.action_code, "HOLD_CALORIES_ON_TARGET")

        # SC-15: Underreporting suspect blocks calorie cut
        ev_ur = _eval_result(
            prof, self.as_of, self.cfg, tdee_sigma=90.0, weekly_rate_pct=0.0, underreporting=True
        )
        p_ur = evaluate_d8_nutrition_adjustment(
            prof,
            self.as_of,
            ev_ur,
            NutritionOperationalMode.ACTIVE_ADAPTIVE,
            1600.0,
            150.0,
            55.0,
            self.cfg,
        )
        self.assertIsNotNone(p_ur)
        assert p_ur is not None
        self.assertEqual(p_ur.action_code, "BLOCK_CUT_UNDERREPORTING_SUSPECT")


if __name__ == "__main__":
    unittest.main()
