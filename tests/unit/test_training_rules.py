"""Unit tests for training decision rules D1, D2, D3, D4, D7 (T-05.2)."""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.domain.catalog import load_canonical_catalog
from engine.domain.config import build_default_v1_0_0
from engine.domain.decisions.training_rules import (
    evaluate_d1_starting_plan,
    evaluate_d2_quarantine_confirmation,
    evaluate_d3_load_autoregulation,
    evaluate_d4_volume_titration,
    evaluate_d7_mesocycle_adaptation,
)
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    NutritionGoal,
    NutritionMode,
    TrainingGoal,
)
from engine.domain.models.state import AutonomyLevel, DecisionRuleID
from engine.domain.services.training_planner import ProgressionScheme
from tests.markers import pytest


def _profile(exp_months: int = 24, goal: NutritionGoal = NutritionGoal.MUSCLE_GAIN) -> AthleteProfile:
    return AthleteProfile(
        athlete_id=uuid4(),
        age_years=28,
        sex=BiologicalSex.MALE,
        height_cm=180.0,
        weight_kg=80.0,
        training_experience_months=exp_months,
        training_goal=TrainingGoal.POWERBUILDING,
        nutrition_goal=goal,
        nutrition_mode=NutritionMode.FULL,
        weekly_frequency=4,
        recorded_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    )


class TestTrainingRulesDT001(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.catalog = load_canonical_catalog()
        self.as_of = date(2026, 5, 10)

    @pytest.mark.req("FR-008", "FR-002")
    def test_d1_starting_plan_and_d2_outlier_confirmation(self) -> None:
        prof = _profile(exp_months=4)
        plan, d1 = evaluate_d1_starting_plan(prof, self.as_of, self.catalog, self.cfg)
        self.assertEqual(d1.rule_id, DecisionRuleID.D1)
        self.assertEqual(d1.autonomy_level, AutonomyLevel.REQUIRES_CONFIRMATION)
        self.assertEqual(len(plan.days), 4)

        d2 = evaluate_d2_quarantine_confirmation(
            athlete_id=prof.athlete_id,
            as_of_date=self.as_of,
            exercise_code="barbell_bench_press",
            observed_value=180.0,
            baseline_median=100.0,
            config=self.cfg,
        )
        self.assertEqual(d2.rule_id, DecisionRuleID.D2)
        self.assertEqual(d2.action_code, "CONFIRM_OUTLIER_OBSERVATION")

    @pytest.mark.req("FR-009", "ALG-003")
    def test_d3_load_autoregulation_limits_missed_reps_and_sc23_sleep_warning(self) -> None:
        aid = uuid4()
        # RIR +3 -> capped at +5%
        p_up = evaluate_d3_load_autoregulation(
            athlete_id=aid,
            as_of_date=self.as_of,
            exercise_code="barbell_back_squat",
            current_weight_kg=100.0,
            scheme=ProgressionScheme.DUP_RIR_AUTOREGULATED,
            is_lower_body=True,
            config=self.cfg,
            observed_rir=5.0,
            target_rir=2.0,
            acute_sleep_deprivation_flag=True,
        )
        self.assertEqual(p_up.autonomy_level, AutonomyLevel.AUTO_TACTICAL)
        params = dict(p_up.parameters)
        self.assertEqual(params["next_weight_kg"], 105.0)
        self.assertTrue(params["acute_sleep_warning"])
        self.assertIn("недосып", p_up.explanation.caveat.lower())

        # Missed 4 reps -> capped at -10% (OQ-006)
        p_miss = evaluate_d3_load_autoregulation(
            athlete_id=aid,
            as_of_date=self.as_of,
            exercise_code="barbell_bench_press",
            current_weight_kg=100.0,
            scheme=ProgressionScheme.DUP_RIR_AUTOREGULATED,
            is_lower_body=False,
            config=self.cfg,
            missed_reps=4,
        )
        self.assertEqual(dict(p_miss.parameters)["next_weight_kg"], 90.0)

        # Novice double progression upper +2.5%
        p_dp = evaluate_d3_load_autoregulation(
            athlete_id=aid,
            as_of_date=self.as_of,
            exercise_code="barbell_bench_press",
            current_weight_kg=80.0,
            scheme=ProgressionScheme.DOUBLE_PROGRESSION,
            is_lower_body=False,
            config=self.cfg,
            achieved_top_of_rep_range=True,
        )
        self.assertEqual(dict(p_dp.parameters)["next_weight_kg"], 82.0)

    @pytest.mark.req("FR-010", "BR-005", "BR-006")
    def test_d4_volume_titration_doms_deficit_block_and_d7_cycle(self) -> None:
        prof = _profile()
        # Repeated DOMS >= 6/10 -> -25% volume
        p_doms = evaluate_d4_volume_titration(
            athlete_id=prof.athlete_id,
            as_of_date=self.as_of,
            muscle_group="quads",
            current_weekly_sets=16.0,
            planned_session_sets=8.0,
            config=self.cfg,
            repeated_high_doms_sessions=2,
        )
        self.assertIsNotNone(p_doms)
        assert p_doms is not None
        self.assertEqual(p_doms.action_code, "DECREASE_VOLUME_DOMS")
        self.assertEqual(dict(p_doms.parameters)["proposed_weekly_sets"], 12.0)

        # Deficit blocks volume increase (BR-006)
        p_def = evaluate_d4_volume_titration(
            athlete_id=prof.athlete_id,
            as_of_date=self.as_of,
            muscle_group="chest",
            current_weekly_sets=12.0,
            planned_session_sets=6.0,
            config=self.cfg,
            stagnation_without_fatigue=True,
            daily_deficit_kcal=600.0,
        )
        self.assertIsNotNone(p_def)
        assert p_def is not None
        self.assertEqual(p_def.action_code, "HOLD_VOLUME_DEFICIT_GUARD")

        # Normal titration up +2 sets respecting caps
        p_up = evaluate_d4_volume_titration(
            athlete_id=prof.athlete_id,
            as_of_date=self.as_of,
            muscle_group="chest",
            current_weekly_sets=12.0,
            planned_session_sets=6.0,
            config=self.cfg,
            stagnation_without_fatigue=True,
        )
        self.assertIsNotNone(p_up)
        assert p_up is not None
        self.assertEqual(p_up.action_code, "TITRATE_UP_VOLUME")
        self.assertEqual(dict(p_up.parameters)["proposed_weekly_sets"], 14.0)

        # D7 triggers on week >= 4
        self.assertIsNone(evaluate_d7_mesocycle_adaptation(prof, self.as_of, 3, 0.9, self.cfg))
        d7 = evaluate_d7_mesocycle_adaptation(prof, self.as_of, 5, 0.9, self.cfg)
        self.assertIsNotNone(d7)
        assert d7 is not None
        self.assertEqual(d7.rule_id, DecisionRuleID.D7)
        self.assertEqual(d7.autonomy_level, AutonomyLevel.REQUIRES_CONFIRMATION)


if __name__ == "__main__":
    unittest.main()
