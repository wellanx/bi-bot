"""Unit tests for Step/Exponential Taper and 4-Week Strength Peaking Preset (T-09.4)."""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime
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
from engine.domain.services.peaking_taper import (
    PeakingSetPrescription,
    TaperProfile,
    build_four_week_strength_peaking_preset,
    build_taper_plan,
    compute_kpsh_and_uoi,
)
from engine.domain.services.training_planner import generate_starting_plan
from tests.markers import pytest


class TestPeakingAndTaper(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.catalog = load_canonical_catalog()
        self.profile = AthleteProfile(
            athlete_id=uuid4(),
            age_years=29,
            sex=BiologicalSex.MALE,
            height_cm=180.0,
            weight_kg=84.0,
            training_experience_months=42,
            training_goal=TrainingGoal.STRENGTH,
            nutrition_goal=NutritionGoal.MAINTENANCE_RECOMP,
            nutrition_mode=NutritionMode.FULL,
            weekly_frequency=4,
            recorded_at=datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
            timezone="Europe/Moscow",
        )
        self.base_plan = generate_starting_plan(self.profile, self.catalog, self.cfg)
        self.e1rm = {
            "barbell_back_squat": 180.0,
            "barbell_bench_press": 130.0,
            "conventional_deadlift": 220.0,
        }

    @pytest.mark.req("FR-012", "DT-002")
    def test_kpsh_and_uoi_exact_weighted_calculation(self) -> None:
        prescriptions = [
            PeakingSetPrescription("barbell_back_squat", sets=4, reps=4, intensity_pct_1rm=80.0),
            PeakingSetPrescription("barbell_back_squat", sets=2, reps=2, intensity_pct_1rm=90.0),
        ]
        kpsh, uoi = compute_kpsh_and_uoi(prescriptions)
        self.assertEqual(kpsh, 20)
        # (16*80 + 4*90) / 20 = 1640 / 20 = 82.0
        self.assertAlmostEqual(uoi, 82.0, places=2)

    @pytest.mark.req("FR-012")
    def test_step_and_exponential_taper_preserve_intensity_and_frequency(self) -> None:
        meet = date(2026, 9, 20)
        for prof in (TaperProfile.STEP, TaperProfile.EXPONENTIAL):
            taper = build_taper_plan(
                base_plan=self.base_plan,
                target_meet_date=meet,
                e1rm_by_lift=self.e1rm,
                duration_days=9,
                profile=prof,
                volume_reduction_pct=0.50,
                maintained_intensity_pct_1rm=87.5,
            )
            self.assertEqual(taper.start_date, date(2026, 9, 11))
            self.assertGreaterEqual(taper.retained_frequency_ratio, 0.80)
            self.assertGreater(taper.total_kpsh, 0)
            # Final 2 days before meet must have no sessions
            for sess in taper.sessions:
                self.assertGreaterEqual(sess.days_out, 2)

        with self.assertRaises(ValueError):
            build_taper_plan(self.base_plan, meet, duration_days=5)
        with self.assertRaises(ValueError):
            build_taper_plan(self.base_plan, meet, volume_reduction_pct=0.25)
        with self.assertRaises(ValueError):
            build_taper_plan(self.base_plan, meet, maintained_intensity_pct_1rm=75.0)

    @pytest.mark.req("FR-012", "DT-002")
    def test_four_week_strength_peaking_preset_tapers_kpsh_and_elevates_uoi(self) -> None:
        meet = date(2026, 10, 18)
        preset = build_four_week_strength_peaking_preset(
            e1rm_by_lift=self.e1rm,
            target_meet_date=meet,
            weekly_frequency=3,
            weight_increment_kg=2.5,
        )
        self.assertEqual(len(preset.weeks), 4)
        self.assertEqual(preset.start_date, date(2026, 9, 20))

        w1, w2, w3, w4 = preset.weeks
        # Monotonic KPSH volume reduction across the 4-week peaking block
        self.assertGreater(w1.weekly_kpsh, w2.weekly_kpsh)
        self.assertGreater(w2.weekly_kpsh, w3.weekly_kpsh)
        self.assertGreater(w3.weekly_kpsh, w4.weekly_kpsh)

        # Intensity rises into Week 3 realization and stays >= 85% in Week 4 taper
        self.assertLess(w1.weekly_uoi_pct_1rm, w2.weekly_uoi_pct_1rm)
        self.assertLess(w2.weekly_uoi_pct_1rm, w3.weekly_uoi_pct_1rm)
        self.assertGreaterEqual(w4.weekly_uoi_pct_1rm, 85.0)

        # Taper cuts volume by >= 50% vs Week 1
        self.assertGreaterEqual(preset.taper_volume_reduction_vs_week1_pct, 50.0)

        # All prescribed weights are rounded to 2.5 kg increments
        for w in preset.weeks:
            for s in w.sessions:
                for p in s.prescriptions:
                    self.assertIsNotNone(p.target_weight_kg)
                    assert p.target_weight_kg is not None
                    self.assertAlmostEqual(p.target_weight_kg % 2.5, 0.0, places=6)


if __name__ == "__main__":
    unittest.main()
