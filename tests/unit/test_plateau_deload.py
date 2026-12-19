"""Unit tests for plateau detector D5 and reactive deload D6 (T-05.3)."""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.domain.config import build_default_v1_0_0
from engine.domain.decisions.plateau_deload import (
    evaluate_d5_plateau_detector,
    evaluate_d6_reactive_deload,
)
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    NutritionGoal,
    NutritionMode,
    TrainingGoal,
)
from engine.domain.models.state import (
    AnchorExerciseState,
    ChannelZone,
    DecisionRuleID,
    RecoveryChannelState,
    RecoveryDomainState,
    StrengthDomainState,
)
from tests.markers import pytest


def _profile(exp_months: int = 24) -> AthleteProfile:
    return AthleteProfile(
        athlete_id=uuid4(),
        age_years=30,
        sex=BiologicalSex.MALE,
        height_cm=180.0,
        weight_kg=80.0,
        training_experience_months=exp_months,
        training_goal=TrainingGoal.POWERBUILDING,
        nutrition_goal=NutritionGoal.MAINTENANCE_RECOMP,
        nutrition_mode=NutritionMode.FULL,
        weekly_frequency=4,
        recorded_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    )


def _anchor(
    code: str,
    cusum_neg: float = 0.0,
    weeks_without_progress: int = 0,
    slope: float = 0.5,
) -> AnchorExerciseState:
    return AnchorExerciseState(
        exercise_code=code,
        anchor_series_epoch=uuid4(),
        e1rm_kg=120.0,
        e1rm_sigma_kg=3.0,
        theil_sen_slope_pct_per_week=slope,
        theil_sen_ci90_low=slope - 0.3,
        theil_sen_ci90_high=slope + 0.3,
        cusum_neg=cusum_neg,
        pelt_changepoint_detected=False,
        weeks_without_progress=weeks_without_progress,
        sample_count=10,
    )


def _ch(name: str, zone: ChannelZone, days: int) -> RecoveryChannelState:
    return RecoveryChannelState(
        channel_name=name,
        acute_value=1.0,
        chronic_7d_mean=1.0,
        baseline_median=3.5,
        baseline_mad=0.5,
        modified_z=-2.1 if zone == ChannelZone.RED else 0.0,
        shrinkage_weight=0.6,
        zone=zone,
        consecutive_days_in_zone=days,
    )


class TestPlateauAndDeloadDT002(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.as_of = date(2026, 5, 15)

    @pytest.mark.req("FR-011", "BR-007")
    def test_sc17_two_red_subjective_channels_trigger_deload_while_sc18_single_hrv_does_not(
        self,
    ) -> None:
        aid = uuid4()
        rising_strength = StrengthDomainState(
            as_of_date=self.as_of,
            anchors=(_anchor("barbell_back_squat", cusum_neg=0.0, slope=0.6),),
            accessories=(),
            weekly_muscle_volume=(("quads", 14.0),),
            session_adherence_14d=0.95,
        )

        # SC-18: Single HRV red channel with normal subjective R4 + rising strength -> NO deload
        rec_sc18 = RecoveryDomainState(
            as_of_date=self.as_of,
            channels=(
                _ch("hrv_ln_rmssd", ChannelZone.RED, 6),
                _ch("fatigue", ChannelZone.GREEN, 6),
                _ch("sleep_quality", ChannelZone.GREEN, 6),
            ),
        )
        self.assertIsNone(
            evaluate_d6_reactive_deload(aid, self.as_of, rising_strength, rec_sc18, self.cfg)
        )

        # SC-17: 2 red subjective channels >= 5 days even with rising e1RM -> DELOAD
        rec_sc17 = RecoveryDomainState(
            as_of_date=self.as_of,
            channels=(
                _ch("fatigue", ChannelZone.RED, 6),
                _ch("sleep_quality", ChannelZone.RED, 5),
            ),
        )
        d6 = evaluate_d6_reactive_deload(aid, self.as_of, rising_strength, rec_sc17, self.cfg)
        self.assertIsNotNone(d6)
        assert d6 is not None
        self.assertEqual(d6.rule_id, DecisionRuleID.D6)
        params = dict(d6.parameters)
        self.assertTrue(params["keep_anchors"])
        self.assertTrue(params["block_volume_increase"])
        self.assertTrue(5 <= int(params["duration_days"]) <= 7)

    @pytest.mark.req("FR-011", "BR-005")
    def test_d5_three_branches_and_sc08_pause_and_sc25_rotation(self) -> None:
        prof = _profile(exp_months=24)
        stagnant = _anchor("barbell_bench_press", cusum_neg=0.5, weeks_without_progress=5, slope=0.0)
        green_rec = RecoveryDomainState(
            as_of_date=self.as_of,
            channels=(_ch("fatigue", ChannelZone.GREEN, 7),),
        )

        # SC-08: 10-day pause -> NO false plateau
        self.assertIsNone(
            evaluate_d5_plateau_detector(
                profile=prof,
                as_of_date=self.as_of,
                anchor=stagnant,
                muscle_group="chest",
                weekly_muscle_volume=12.0,
                planned_session_sets=6.0,
                recovery=green_rec,
                session_adherence_14d=0.6,
                days_since_last_workout=10,
                config=self.cfg,
            )
        )

        # Branch 1: Fatigue -> deload
        fatigued_rec = RecoveryDomainState(
            as_of_date=self.as_of,
            channels=(_ch("fatigue", ChannelZone.RED, 4),),
        )
        b1 = evaluate_d5_plateau_detector(
            profile=prof,
            as_of_date=self.as_of,
            anchor=stagnant,
            muscle_group="chest",
            weekly_muscle_volume=12.0,
            planned_session_sets=6.0,
            recovery=fatigued_rec,
            session_adherence_14d=0.9,
            days_since_last_workout=2,
            config=self.cfg,
        )
        self.assertIsNotNone(b1)
        assert b1 is not None
        self.assertEqual(b1.action_code, "PLATEAU_BRANCH_DELOAD")

        # Branch 2: Moderate volume (< 16) -> add volume
        b2 = evaluate_d5_plateau_detector(
            profile=prof,
            as_of_date=self.as_of,
            anchor=stagnant,
            muscle_group="chest",
            weekly_muscle_volume=12.0,
            planned_session_sets=6.0,
            recovery=green_rec,
            session_adherence_14d=0.9,
            days_since_last_workout=2,
            config=self.cfg,
        )
        self.assertIsNotNone(b2)
        assert b2 is not None
        self.assertEqual(b2.action_code, "PLATEAU_BRANCH_ADD_VOLUME")

        # SC-25 (Branch 3): V_{m,w} = 19 and 12 sets/session -> rotation without raising volume
        b3 = evaluate_d5_plateau_detector(
            profile=prof,
            as_of_date=self.as_of,
            anchor=stagnant,
            muscle_group="chest",
            weekly_muscle_volume=19.0,
            planned_session_sets=12.0,
            recovery=green_rec,
            session_adherence_14d=0.9,
            days_since_last_workout=2,
            config=self.cfg,
        )
        self.assertIsNotNone(b3)
        assert b3 is not None
        self.assertEqual(b3.action_code, "PLATEAU_BRANCH_ROTATION")
        self.assertTrue(dict(b3.parameters)["volume_cap_respected"])


if __name__ == "__main__":
    unittest.main()
