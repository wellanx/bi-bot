"""Unit tests for domain DTOs, RMR/BMI, and daily grid without interpolation (T-02.1)."""

from __future__ import annotations

import dataclasses
import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    CardioModality,
    CardioSessionObs,
    DailyBodyweightObs,
    DailyNutritionObs,
    DailyRecoverySubjectiveObs,
    DataSourceEpoch,
    DataSourceEpochDomain,
    ExperienceStratum,
    NutritionGoal,
    NutritionMode,
    TrainingGoal,
    WorkoutSessionObs,
    WorkoutSetObs,
    build_daily_grid,
    calculate_bmi,
    calculate_rmr_mifflin_st_jeor,
    compute_completeness,
    derive_profile_metrics,
)
from tests.markers import pytest


def _utc(year: int = 2026, month: int = 12, day: int = 18) -> datetime:
    return datetime(year, month, day, 8, 0, tzinfo=UTC)


class TestProfileAndMetrics(unittest.TestCase):
    @pytest.mark.req("FR-001")
    def test_rmr_mifflin_st_jeor_and_bmi(self) -> None:
        # Male: 10*80 + 6.25*180 - 5*30 + 5 = 800 + 1125 - 150 + 5 = 1780
        self.assertAlmostEqual(
            calculate_rmr_mifflin_st_jeor(80.0, 180.0, 30, BiologicalSex.MALE), 1780.0
        )
        # Female: 10*60 + 6.25*165 - 5*28 - 161 = 600 + 1031.25 - 140 - 161 = 1330.25
        self.assertAlmostEqual(
            calculate_rmr_mifflin_st_jeor(60.0, 165.0, 28, BiologicalSex.FEMALE), 1330.25
        )
        self.assertAlmostEqual(calculate_bmi(80.0, 180.0), 80.0 / 3.24, places=4)

    @pytest.mark.req("FR-001")
    def test_profile_stratification_and_reduced_precision_flags(self) -> None:
        profile = AthleteProfile(
            athlete_id=uuid4(),
            age_years=54,
            sex=BiologicalSex.FEMALE,
            height_cm=168.0,
            weight_kg=64.0,
            training_experience_months=6,
            training_goal=TrainingGoal.HYPERTROPHY,
            nutrition_goal=NutritionGoal.MAINTENANCE_RECOMP,
            nutrition_mode=NutritionMode.BASIC,
            weekly_frequency=3,
            recorded_at=_utc(),
            is_elite=True,
        )
        metrics = derive_profile_metrics(profile)
        self.assertEqual(metrics.experience_stratum, ExperienceStratum.NOVICE)
        self.assertIn("female_population_prior_bias", metrics.reduced_precision_flags)
        self.assertIn("age_over_50_reduced_precision", metrics.reduced_precision_flags)
        self.assertIn("elite_athlete_reduced_precision", metrics.reduced_precision_flags)

        # Immutable DTO check
        with self.assertRaises(dataclasses.FrozenInstanceError):
            profile.weight_kg = 70.0  # type: ignore[misc]

    @pytest.mark.req("FR-001")
    def test_invalid_profile_bounds_rejected(self) -> None:
        with self.assertRaises(ValueError):
            AthleteProfile(
                athlete_id=uuid4(),
                age_years=30,
                sex=BiologicalSex.MALE,
                height_cm=180.0,
                weight_kg=80.0,
                training_experience_months=24,
                training_goal=TrainingGoal.STRENGTH,
                nutrition_goal=NutritionGoal.FAT_LOSS,
                nutrition_mode=NutritionMode.FULL,
                weekly_frequency=6,  # out of [2, 5]
                recorded_at=_utc(),
            )


class TestRawObservationsAndConstraints(unittest.TestCase):
    @pytest.mark.req("FR-002")
    def test_workout_set_and_session_validation(self) -> None:
        aid = uuid4()
        sid = uuid4()
        s = WorkoutSetObs(
            set_id=uuid4(),
            session_id=sid,
            athlete_id=aid,
            obs_date=date(2026, 12, 18),
            recorded_at=_utc(),
            exercise_code="barbell_back_squat",
            set_order=1,
            external_weight_kg=120.0,
            reps=5,
            rir=2.0,
            is_key_set=True,
        )
        session = WorkoutSessionObs(
            session_id=sid,
            athlete_id=aid,
            obs_date=date(2026, 12, 18),
            recorded_at=_utc(),
            duration_min=65.0,
            sets=(s,),
            srpe=7.5,
            session_time_of_day="evening",
        )
        self.assertEqual(len(session.sets), 1)

        with self.assertRaises(ValueError):
            WorkoutSetObs(
                set_id=uuid4(),
                session_id=sid,
                athlete_id=aid,
                obs_date=date(2026, 12, 18),
                recorded_at=_utc(),
                exercise_code="barbell_back_squat",
                set_order=1,
                external_weight_kg=-10.0,
                reps=5,
            )

    @pytest.mark.req("FR-003")
    def test_nutrition_basic_vs_full_mode_flags(self) -> None:
        basic = DailyNutritionObs(
            athlete_id=uuid4(),
            obs_date=date(2026, 12, 18),
            recorded_at=_utc(),
            mode=NutritionMode.BASIC,
            calories_kcal=2400.0,
            protein_g=160.0,
        )
        self.assertFalse(basic.fat_floor_check_enabled)
        self.assertFalse(basic.carb_r0_adjustment_enabled)

        full = DailyNutritionObs(
            athlete_id=uuid4(),
            obs_date=date(2026, 12, 18),
            recorded_at=_utc(),
            mode=NutritionMode.FULL,
            calories_kcal=2400.0,
            protein_g=160.0,
            fat_g=70.0,
            carbs_g=280.0,
        )
        self.assertTrue(full.fat_floor_check_enabled)
        self.assertTrue(full.carb_r0_adjustment_enabled)

        with self.assertRaises(ValueError):
            DailyNutritionObs(
                athlete_id=uuid4(),
                obs_date=date(2026, 12, 18),
                recorded_at=_utc(),
                mode=NutritionMode.FULL,
                calories_kcal=2400.0,
                protein_g=160.0,
                fat_g=None,
                carbs_g=280.0,
            )

    @pytest.mark.req("FR-004", "BR-002")
    def test_recovery_scales_and_forbidden_metrics_absent(self) -> None:
        obs = DailyRecoverySubjectiveObs(
            athlete_id=uuid4(),
            obs_date=date(2026, 12, 18),
            recorded_at=_utc(),
            sleep_hours=7.5,
            sleep_quality=4,
            fatigue=2,
            stress=3,
            joint_pain=1,
            doms=4,
        )
        self.assertEqual(obs.sleep_quality, 4)

        with self.assertRaises(ValueError):
            DailyRecoverySubjectiveObs(
                athlete_id=uuid4(),
                obs_date=date(2026, 12, 18),
                recorded_at=_utc(),
                fatigue=6,  # must be 1..5
            )

        with self.assertRaises(ValueError):
            DailyRecoverySubjectiveObs(
                athlete_id=uuid4(),
                obs_date=date(2026, 12, 18),
                recorded_at=_utc(),
                joint_pain=11,  # must be 0..10
            )

        # BR-002: CardioSessionObs and DailyRecoverySubjectiveObs must not expose forbidden fields
        cardio_fields = {f.name for f in dataclasses.fields(CardioSessionObs)}
        recovery_fields = {f.name for f in dataclasses.fields(DailyRecoverySubjectiveObs)}
        for forbidden in (
            "calories",
            "calories_kcal",
            "readiness_score",
            "rem_sleep_min",
            "deep_sleep_min",
            "acwr",
            "bia_body_fat_pct",
        ):
            self.assertNotIn(forbidden, cardio_fields)
            self.assertNotIn(forbidden, recovery_fields)

        cardio = CardioSessionObs(
            session_id=uuid4(),
            athlete_id=uuid4(),
            obs_date=date(2026, 12, 18),
            recorded_at=_utc(),
            modality=CardioModality.CYCLING,
            duration_min=35.0,
            srpe=5.0,
            hours_from_lower_body_strength=6.0,
        )
        self.assertEqual(cardio.modality, CardioModality.CYCLING)

    @pytest.mark.req("FR-005", "BR-003")
    def test_daily_grid_no_hidden_interpolation_and_epochs(self) -> None:
        aid = uuid4()
        d1 = date(2026, 12, 1)
        d3 = date(2026, 12, 3)
        obs1 = DailyBodyweightObs(aid, d1, _utc(2026, 12, 1), 80.0)
        obs3 = DailyBodyweightObs(aid, d3, _utc(2026, 12, 3), 80.4)
        grid = build_daily_grid(d1, d3, {d1: obs1, d3: obs3})
        self.assertEqual(len(grid), 3)
        self.assertIs(grid[0][1], obs1)
        self.assertIsNone(grid[1][1])  # strictly no interpolation on missing day 2
        self.assertIs(grid[2][1], obs3)
        self.assertAlmostEqual(compute_completeness(grid), 2.0 / 3.0)

        epoch = DataSourceEpoch(
            epoch_id=uuid4(),
            athlete_id=aid,
            domain=DataSourceEpochDomain.NUTRITION_TRACKING,
            source_label="kitchen_scale_v1",
            started_on=d1,
            recorded_at=_utc(2026, 12, 1),
        )
        self.assertEqual(epoch.domain, DataSourceEpochDomain.NUTRITION_TRACKING)


if __name__ == "__main__":
    unittest.main()
