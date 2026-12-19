"""Unit tests for 3-4 week single-factor N-of-1 micro-experiment wizard (T-10.2)."""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from uuid import uuid4

from engine.domain.models.state import (
    NutritionOperationalMode,
    TrainingOperationalMode,
)
from engine.domain.services.nof1_experiments import (
    Nof1DailyObservation,
    Nof1DesignType,
    Nof1PhaseLabel,
    Nof1Verdict,
    design_nof1_microexperiment,
    evaluate_nof1_experiment,
)
from tests.markers import pytest


class TestNof1MicroExperiments(unittest.TestCase):
    @pytest.mark.req("FR-016", "BR-001")
    def test_design_blocks_during_safety_restriction_and_validates_window(self) -> None:
        with self.assertRaises(ValueError):
            design_nof1_microexperiment(
                experiment_id=uuid4(),
                athlete_id=uuid4(),
                factor_name="кофеин до 14:00",
                baseline_protocol="кофеин до 18:00",
                intervention_protocol="кофеин до 14:00",
                outcome_metric="качество сна",
                expected_direction=1,
                swc_threshold=0.5,
                start_date=date(2026, 11, 1),
                duration_days=28,
                training_mode=TrainingOperationalMode.SAFETY_RESTRICTED,
            )

        with self.assertRaises(ValueError):
            design_nof1_microexperiment(
                experiment_id=uuid4(),
                athlete_id=uuid4(),
                factor_name="углеводы перед тренировкой",
                baseline_protocol="без углеводов",
                intervention_protocol="+40 г углеводов за 60 мин",
                outcome_metric="sRPE",
                expected_direction=-1,
                swc_threshold=0.5,
                start_date=date(2026, 11, 1),
                duration_days=14,  # < 21 days
            )

    @pytest.mark.req("FR-016", "FR-017")
    def test_ab_and_aba_verification_supported_inconclusive_and_not_supported(self) -> None:
        start = date(2026, 11, 1)
        proto = design_nof1_microexperiment(
            experiment_id=uuid4(),
            athlete_id=uuid4(),
            factor_name="ограничение кофеина после 14:00",
            baseline_protocol="обычный режим",
            intervention_protocol="без кофеина после 14:00",
            outcome_metric="качество сна (1-5)",
            expected_direction=1,
            swc_threshold=0.5,
            start_date=start,
            duration_days=28,
            design=Nof1DesignType.ABA,
            washout_days=1,
            held_constant_factors=("калорийность", "объём тренировок"),
            training_mode=TrainingOperationalMode.ACTIVE_ADAPTIVE,
            nutrition_mode=NutritionOperationalMode.ACTIVE_ADAPTIVE,
        )
        self.assertEqual(proto.total_days, 28)
        self.assertEqual(len(proto.phases), 5)  # A, washout, B, washout, A

        # Build observations where B is clearly +1.1 higher than A
        obs_supported: list[Nof1DailyObservation] = []
        obs_confounded: list[Nof1DailyObservation] = []
        obs_null: list[Nof1DailyObservation] = []

        for offset in range(28):
            d = start + timedelta(days=offset)
            in_b = any(
                w.phase == Nof1PhaseLabel.INTERVENTION_B and w.start_date <= d <= w.end_date
                for w in proto.phases
            )
            val_sup = (4.3 if in_b else 3.1) + ((offset % 3) - 1) * 0.1
            obs_supported.append(Nof1DailyObservation(d, val_sup, True))
            obs_confounded.append(
                Nof1DailyObservation(
                    d,
                    val_sup,
                    True,
                    confounder_note="перелёт + смена часового пояса" if offset == 12 else None,
                )
            )
            obs_null.append(Nof1DailyObservation(d, 3.4 + ((offset % 3) - 1) * 0.15, True))

        res_sup = evaluate_nof1_experiment(proto, obs_supported)
        self.assertEqual(res_sup.verdict, Nof1Verdict.SUPPORTED)
        self.assertTrue(res_sup.exceeds_swc)
        self.assertIsNotNone(res_sup.p_value)
        assert res_sup.p_value is not None
        self.assertLess(res_sup.p_value, 0.01)

        res_conf = evaluate_nof1_experiment(proto, obs_confounded)
        self.assertEqual(res_conf.verdict, Nof1Verdict.INCONCLUSIVE)
        self.assertEqual(len(res_conf.confounders_detected), 1)

        res_null = evaluate_nof1_experiment(proto, obs_null)
        self.assertEqual(res_null.verdict, Nof1Verdict.NOT_SUPPORTED)


if __name__ == "__main__":
    unittest.main()
