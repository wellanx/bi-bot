"""Unit tests for M4 Nutrition Engine (T-04.4)."""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from engine.domain.config import build_default_v1_0_0
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    ContextEventObs,
    ContextEventType,
    DailyBodyweightObs,
    DailyNutritionObs,
    NutritionGoal,
    NutritionMode,
    TrainingGoal,
)
from engine.domain.services.nutrition_engine import (
    compute_nutrition_floors,
    detect_water_shift_dates,
    enforce_nutrition_floors,
    evaluate_nutrition_domain_state,
)
from tests.markers import pytest


def _make_profile(
    sex: BiologicalSex = BiologicalSex.MALE,
    weight_kg: float = 80.0,
    height_cm: float = 180.0,
    age_years: int = 30,
    nutrition_goal: NutritionGoal = NutritionGoal.FAT_LOSS,
    nutrition_mode: NutritionMode = NutritionMode.FULL,
) -> AthleteProfile:
    return AthleteProfile(
        athlete_id=uuid4(),
        age_years=age_years,
        sex=sex,
        height_cm=height_cm,
        weight_kg=weight_kg,
        training_experience_months=24,
        training_goal=TrainingGoal.POWERBUILDING,
        nutrition_goal=nutrition_goal,
        nutrition_mode=nutrition_mode,
        weekly_frequency=4,
        recorded_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    )


class TestNutritionEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()

    @pytest.mark.req("FR-003", "BR-008")
    def test_br008_floors_full_vs_basic_mode(self) -> None:
        # Male 80 kg, 180 cm, 30y -> RMR = 1780 kcal; 1.1*RMR = 1958 kcal
        # apparent TDEE = 2500 -> 0.75*2500 = 1875; floor = max(1958, 1500, 1875) = 1958.0
        full_profile = _make_profile(nutrition_mode=NutritionMode.FULL)
        floors_full = compute_nutrition_floors(
            profile=full_profile,
            weight_kg=80.0,
            apparent_tdee_kcal=2500.0,
            config=self.cfg,
            lbm_kg=66.0,
        )
        self.assertAlmostEqual(floors_full.min_calories_kcal, 1958.0, places=1)
        # In deficit: max(1.6*80=128, 2.15*66=141.9) = 141.9
        self.assertAlmostEqual(floors_full.min_protein_g, 141.9, places=1)
        self.assertTrue(floors_full.fat_floor_check_enabled)
        self.assertTrue(floors_full.carb_r0_adjustment_enabled)
        # max(0.65*80=52.0, 0.20*1958/9=43.51) = 52.0
        self.assertAlmostEqual(floors_full.min_fat_g or 0.0, 52.0, places=1)

        clamped = enforce_nutrition_floors(
            proposed_calories_kcal=1600.0,
            proposed_protein_g=120.0,
            proposed_fat_g=35.0,
            floors=floors_full,
        )
        self.assertTrue(clamped.was_clamped)
        self.assertEqual(clamped.calories_kcal, 1958.0)
        self.assertEqual(clamped.protein_g, 141.9)
        self.assertEqual(clamped.fat_g, 52.0)

        # BASIC mode explicitly disables fat floor and carb R0 adjustment (FR-003, DEC-05)
        basic_profile = _make_profile(nutrition_mode=NutritionMode.BASIC)
        floors_basic = compute_nutrition_floors(
            profile=basic_profile,
            weight_kg=80.0,
            apparent_tdee_kcal=2500.0,
            config=self.cfg,
        )
        self.assertFalse(floors_basic.fat_floor_check_enabled)
        self.assertFalse(floors_basic.carb_r0_adjustment_enabled)
        self.assertIsNone(floors_basic.min_fat_g)

    @pytest.mark.req("FR-003", "FR-014")
    def test_carb_jump_activates_3day_water_shift_only_in_full_mode(self) -> None:
        athlete_id = uuid4()
        start = date(2026, 2, 1)
        nutr_full = [
            DailyNutritionObs(
                athlete_id=athlete_id,
                obs_date=start + timedelta(days=i),
                recorded_at=datetime(2026, 2, 1, 20, 0, tzinfo=UTC) + timedelta(days=i),
                mode=NutritionMode.FULL,
                calories_kcal=2200.0 if i != 5 else 2800.0,
                protein_g=160.0,
                fat_g=65.0,
                carbs_g=240.0 if i != 5 else 390.0,  # +150 g jump (SC-12)
            )
            for i in range(8)
        ]
        water_dates, jump_dates = detect_water_shift_dates(
            nutrition_obs=nutr_full,
            context_events=[],
            as_of_date=start + timedelta(days=7),
            config=self.cfg,
        )
        self.assertEqual(jump_dates, (start + timedelta(days=5),))
        self.assertIn(start + timedelta(days=5), water_dates)
        self.assertIn(start + timedelta(days=6), water_dates)
        self.assertIn(start + timedelta(days=7), water_dates)

        # In BASIC mode no carb jump dates are detected
        nutr_basic = [
            DailyNutritionObs(
                athlete_id=athlete_id,
                obs_date=start + timedelta(days=i),
                recorded_at=datetime(2026, 2, 1, 20, 0, tzinfo=UTC) + timedelta(days=i),
                mode=NutritionMode.BASIC,
                calories_kcal=2200.0 if i != 5 else 2800.0,
                protein_g=160.0,
            )
            for i in range(8)
        ]
        water_dates_b, jump_dates_b = detect_water_shift_dates(
            nutrition_obs=nutr_basic,
            context_events=[],
            as_of_date=start + timedelta(days=7),
            config=self.cfg,
        )
        self.assertEqual(jump_dates_b, ())
        self.assertEqual(water_dates_b, frozenset())

    @pytest.mark.req("FR-014", "BR-008")
    def test_sc15_underreporting_suspect_blocks_calorie_reduction(self) -> None:
        profile = _make_profile(nutrition_goal=NutritionGoal.FAT_LOSS)
        start = date(2026, 3, 1)
        bw_obs = []
        nutr_obs = []
        for i in range(14):
            d = start + timedelta(days=i)
            ts = datetime(2026, 3, 1, 8, 0, tzinfo=UTC) + timedelta(days=i)
            # Weight stays flat at ~80.0 kg while reporting 1500 kcal (< 1.1*RMR=1958)
            bw_obs.append(
                DailyBodyweightObs(
                    athlete_id=profile.athlete_id,
                    obs_date=d,
                    recorded_at=ts,
                    weight_kg=80.0 + (0.05 if i % 2 == 0 else -0.05),
                )
            )
            nutr_obs.append(
                DailyNutritionObs(
                    athlete_id=profile.athlete_id,
                    obs_date=d,
                    recorded_at=ts,
                    mode=NutritionMode.FULL,
                    calories_kcal=1500.0,
                    protein_g=150.0,
                    fat_g=55.0,
                    carbs_g=100.0,
                )
            )

        res = evaluate_nutrition_domain_state(
            profile=profile,
            as_of_date=start + timedelta(days=13),
            bodyweight_obs=bw_obs,
            nutrition_obs=nutr_obs,
            context_events=[],
            config=self.cfg,
        )
        self.assertTrue(res.energy_balance.underreporting_suspect_flag)
        self.assertTrue(res.calorie_reduction_blocked)
        self.assertFalse(res.energy_balance.scale_contradiction_flag)

    @pytest.mark.req("FR-014", "BR-008")
    def test_sc16_scale_contradiction_freezes_adjustments_and_flags_reds(self) -> None:
        profile = _make_profile(nutrition_goal=NutritionGoal.MUSCLE_GAIN)
        start = date(2026, 3, 1)
        bw_obs = []
        nutr_obs = []
        for i in range(14):
            d = start + timedelta(days=i)
            ts = datetime(2026, 3, 1, 8, 0, tzinfo=UTC) + timedelta(days=i)
            # Losing ~1.3%/week (~0.15 kg/day) while reporting 3100 kcal surplus
            bw_obs.append(
                DailyBodyweightObs(
                    athlete_id=profile.athlete_id,
                    obs_date=d,
                    recorded_at=ts,
                    weight_kg=80.0 - 0.15 * i,
                )
            )
            nutr_obs.append(
                DailyNutritionObs(
                    athlete_id=profile.athlete_id,
                    obs_date=d,
                    recorded_at=ts,
                    mode=NutritionMode.FULL,
                    calories_kcal=3100.0,
                    protein_g=170.0,
                    fat_g=85.0,
                    carbs_g=415.0,
                )
            )

        res = evaluate_nutrition_domain_state(
            profile=profile,
            as_of_date=start + timedelta(days=13),
            bodyweight_obs=bw_obs,
            nutrition_obs=nutr_obs,
            context_events=[],
            config=self.cfg,
            initial_tdee_prior_kcal=2600.0,
        )
        self.assertTrue(res.energy_balance.scale_contradiction_flag)
        self.assertTrue(res.auto_adjustment_frozen)
        self.assertTrue(res.reds_check_recommended)
        self.assertLess(res.weekly_weight_change_pct or 0.0, -1.0)

    @pytest.mark.req("FR-014", "BR-003")
    def test_nutrition_epoch_switch_widens_tdee_uncertainty_and_ignores_future(self) -> None:
        profile = _make_profile(nutrition_goal=NutritionGoal.MAINTENANCE_RECOMP)
        start = date(2026, 4, 1)
        epoch_a = uuid4()
        epoch_b = uuid4()

        bw_obs = []
        nutr_obs = []
        for i in range(20):
            d = start + timedelta(days=i)
            ts = datetime(2026, 4, 1, 8, 0, tzinfo=UTC) + timedelta(days=i)
            bw_obs.append(
                DailyBodyweightObs(
                    athlete_id=profile.athlete_id,
                    obs_date=d,
                    recorded_at=ts,
                    weight_kg=80.0,
                )
            )
            nutr_obs.append(
                DailyNutritionObs(
                    athlete_id=profile.athlete_id,
                    obs_date=d,
                    recorded_at=ts,
                    mode=NutritionMode.FULL,
                    calories_kcal=2500.0,
                    protein_g=160.0,
                    fat_g=70.0,
                    carbs_g=305.0,
                    epoch_id=epoch_a if i < 14 else epoch_b,
                )
            )

        # Future observation beyond as_of_date must be ignored
        bw_obs.append(
            DailyBodyweightObs(
                athlete_id=profile.athlete_id,
                obs_date=start + timedelta(days=25),
                recorded_at=datetime(2026, 4, 26, 8, 0, tzinfo=UTC),
                weight_kg=95.0,
            )
        )

        res_before_switch = evaluate_nutrition_domain_state(
            profile=profile,
            as_of_date=start + timedelta(days=13),
            bodyweight_obs=bw_obs,
            nutrition_obs=nutr_obs,
            context_events=[
                ContextEventObs(
                    event_id=uuid4(),
                    athlete_id=profile.athlete_id,
                    obs_date=start + timedelta(days=12),
                    recorded_at=datetime(2026, 4, 13, 8, 0, tzinfo=UTC),
                    event_type=ContextEventType.CREATINE_START,
                )
            ],
            config=self.cfg,
        )
        res_after_switch = evaluate_nutrition_domain_state(
            profile=profile,
            as_of_date=start + timedelta(days=14),
            bodyweight_obs=bw_obs,
            nutrition_obs=nutr_obs,
            context_events=[],
            config=self.cfg,
        )
        self.assertTrue(res_before_switch.active_water_shift_context)
        self.assertEqual(res_before_switch.energy_balance.nutrition_epoch_id, epoch_a)
        self.assertEqual(res_after_switch.energy_balance.nutrition_epoch_id, epoch_b)
        self.assertGreater(
            res_after_switch.energy_balance.tdee_sigma_kcal,
            res_before_switch.energy_balance.tdee_sigma_kcal,
        )


if __name__ == "__main__":
    unittest.main()
