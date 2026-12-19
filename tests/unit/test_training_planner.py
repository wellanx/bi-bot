"""Unit tests for M3 training planner, deload builder, and deficit block (T-04.2)."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from uuid import uuid4

from engine.domain.catalog import load_canonical_catalog
from engine.domain.config import build_default_v1_0_0
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    NutritionGoal,
    NutritionMode,
    TrainingGoal,
)
from engine.domain.services.training_planner import (
    ProgressionScheme,
    compute_day_fractional_volume,
    generate_deload_plan,
    generate_starting_plan,
    is_volume_increase_blocked_by_deficit,
)
from tests.markers import pytest


def _make_profile(
    exp_months: int,
    goal: TrainingGoal,
    freq: int,
) -> AthleteProfile:
    return AthleteProfile(
        athlete_id=uuid4(),
        age_years=28,
        sex=BiologicalSex.MALE,
        height_cm=180.0,
        weight_kg=80.0,
        training_experience_months=exp_months,
        training_goal=goal,
        nutrition_goal=NutritionGoal.MAINTENANCE_RECOMP,
        nutrition_mode=NutritionMode.FULL,
        weekly_frequency=freq,
        recorded_at=datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
    )


class TestTrainingPlannerM3(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.catalog = load_canonical_catalog()

    @pytest.mark.req("FR-008", "BR-005")
    def test_novice_hypertrophy_plan_sc01_respects_session_cap_and_biarticulars(self) -> None:
        for freq in (2, 3, 4, 5):
            with self.subTest(freq=freq):
                plan = generate_starting_plan(
                    _make_profile(exp_months=3, goal=TrainingGoal.HYPERTROPHY, freq=freq),
                    self.catalog,
                    self.cfg,
                )
                self.assertEqual(plan.progression_scheme, ProgressionScheme.DOUBLE_PROGRESSION)
                self.assertEqual(plan.rir_optional_weeks, 3)
                self.assertEqual(len(plan.days), freq)

                all_codes = {slot.exercise_code for d in plan.days for slot in d.slots}
                # Biarticular direct isolation included for hypertrophy (BR-005)
                self.assertIn("seated_leg_curl", all_codes)
                self.assertIn("overhead_triceps_extension", all_codes)

                # Every session strictly <= 11 fractional sets per muscle
                for d in plan.days:
                    vol = compute_day_fractional_volume(d, self.catalog)
                    for sets_count in vol.values():
                        self.assertLessEqual(sets_count, 11.0)

    @pytest.mark.req("FR-008", "FR-010", "BR-007")
    def test_trained_dup_and_deload_preserves_anchors_without_full_cessation(self) -> None:
        base = generate_starting_plan(
            _make_profile(exp_months=30, goal=TrainingGoal.POWERBUILDING, freq=4),
            self.catalog,
            self.cfg,
        )
        self.assertEqual(base.progression_scheme, ProgressionScheme.DUP_RIR_AUTOREGULATED)
        self.assertEqual(base.rir_optional_weeks, 0)

        deload = generate_deload_plan(base, volume_reduction_pct=0.45, duration_days=6)
        self.assertTrue(deload.is_deload)
        self.assertEqual(deload.deload_duration_days, 6)
        self.assertEqual(len(deload.days), len(base.days))

        base_sets = sum(s.sets for d in base.days for s in d.slots)
        deload_sets = sum(s.sets for d in deload.days for s in d.slots)
        self.assertLess(deload_sets, base_sets)
        self.assertGreater(deload_sets, 0)
        # All anchors preserved during deload (BR-007)
        deload_anchors = {s.exercise_code for d in deload.days for s in d.slots if s.is_anchor}
        for code in base.anchor_codes:
            self.assertIn(code, deload_anchors)

    @pytest.mark.req("BR-006")
    def test_deficit_blocks_volume_increase(self) -> None:
        self.assertTrue(is_volume_increase_blocked_by_deficit(550.0, 0.3))
        self.assertTrue(is_volume_increase_blocked_by_deficit(350.0, 0.65))
        self.assertFalse(is_volume_increase_blocked_by_deficit(300.0, 0.4))


if __name__ == "__main__":
    unittest.main()
